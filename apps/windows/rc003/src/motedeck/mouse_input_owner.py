"""Process-local input ownership with retained, bounded acknowledgement waits."""
from __future__ import annotations
import threading
import logging
import json
import os
from dataclasses import dataclass

def _owner_event(event, **fields):
    try:
        logging.getLogger("motedeck.mouse_control").info("mouse_lifecycle %s", json.dumps(
            {"event": event, "app_pid": os.getpid(), **fields}, sort_keys=True))
    except Exception:
        pass  # Diagnostic sinks cannot change cleanup ownership.

@dataclass
class OwnerTicket:
    owner: object
    generation: int
    retired_released: bool = False
    def __getitem__(self, index):
        return (self.owner, self.generation)[index]


class InputOwnerRegistry:
    def __init__(self):
        self.lock=threading.RLock()
        self.owner=None
        self.callbacks={}
        self.pending=None
        self.needs_release=False
        self.generation=0
        self.listeners=set()
        self.authority=None
        self.lost=False
        self._ticket=None

    def register(self, owner, release, activate, *, authority=None):
        with self.lock:
            if self.owner is not None:
                if self.owner is owner:return
                raise RuntimeError('Another in-process mouse input owner is retained')
            self.generation+=1
            self.owner=owner
            self.authority=authority
            self._ticket=OwnerTicket(owner,self.generation)
            self.callbacks={'release':release,'activate':activate}
            listeners=tuple(self.listeners)
            _owner_event('owner_registered', generation=self.generation)
        for listener in listeners:
            try:listener()
            except Exception:
                # Listener failure cannot roll back an already registered
                # real owner or authorize a replacement owner.
                import logging
                logging.getLogger(__name__).exception('Mouse owner-ready notification failed')

    def ticket(self):
        with self.lock:
            return self._ticket

    def ticket_is_current(self, ticket):
        with self.lock:
            return bool(ticket is not None and self.owner is ticket[0] and self.generation==ticket[1])

    def ticket_is_active(self, ticket):
        with self.lock:
            p=self.pending
            return bool(ticket is self._ticket and ticket is not None and not self.lost
                        and not self.needs_release and p and p['action']=='activate'
                        and p['done'].is_set() and p['ok'])

    def release_was_retired(self, ticket):
        with self.lock:
            return isinstance(ticket,OwnerTicket) and ticket.retired_released

    def request_for_ticket(self, action, ticket, timeout=.2, *, before_release=None):
        if ticket is None:return False
        with self.lock:
            if action=='release' and isinstance(ticket,OwnerTicket) and ticket.retired_released:return True
            if self.owner is not ticket[0] or self.generation!=ticket[1]:return False
        return self.request(action, timeout, _expected=ticket, before_release=before_release)

    def invalidate(self, owner):
        with self.lock:
            if self.owner is not owner:return False
            self.lost=True
            self.needs_release=True
            if self.pending and self.pending['action']=='activate' and not self.pending['done'].is_set():
                self.pending['cancel']=True
            return True

    def healthy(self):
        with self.lock:return self.owner is not None and not self.lost

    def owns(self, owner):
        with self.lock:return self.owner is owner

    def mutate_if_authorized(self, callback, *, authority=None, owner=None, ticket=None, require_active=False):
        with self.lock:
            if ticket is not None and (self.owner is not ticket[0] or self.generation!=ticket[1]):return False
            if owner is not None:
                if self.owner is not owner:return False
            elif authority is not self.authority:
                return False
            if require_active and self.owner is not None and not self.ticket_is_active(ticket or self._ticket):return False
            callback()
            return True

    def subscribe(self, listener):
        with self.lock:self.listeners.add(listener)
    def unsubscribe(self, listener):
        with self.lock:self.listeners.discard(listener)
    def available(self):
        with self.lock:return self.owner is not None

    def _new_locked(self, action):
        request={'action':action,'done':threading.Event(),'ok':False,
                 'owner':self.owner,'generation':self.generation,'cancel':False}
        self.pending=request
        return request

    def _valid_locked(self, request):
        return (self.pending is request and self.owner is request['owner']
                and self.generation==request['generation'])

    def _run(self, request):
        while True:
            with self.lock:
                if not self._valid_locked(request):return
                callback=self.callbacks[request['action']]
            _owner_event('owner_request', action=request['action'], generation=request['generation'])
            try:ok=callback() is True
            except Exception:ok=False
            _owner_event('owner_ack', action=request['action'], generation=request['generation'], acknowledged=ok)
            with self.lock:
                if not self._valid_locked(request):
                    request['done'].set();return
                request['ok']=ok
                next_request=None
                if request['action']=='activate' and (request['cancel'] or not ok):
                    # A late/partially successful activation must be unwound,
                    # even if its caller has already timed out and gone away.
                    self.needs_release=True
                    next_request=self._new_locked('release')
                elif request['action']=='release':
                    self.needs_release=not ok
                    if ok:self.lost=False
                request['done'].set()
            if next_request is None:return
            request=next_request

    def _start_locked(self, action):
        previous=self.pending
        request=self._new_locked(action)
        try:
            threading.Thread(target=self._run,args=(request,),name='mouse-input-'+action,daemon=True).start()
        except Exception:
            self.pending=previous
            request['done'].set()
            return None
        return request

    def request_owner_release(self, owner, timeout=.2, *, before_release=None):
        with self.lock:
            if self.owner is not owner:return False
            authority=self.authority
            expected=(self.owner,self.generation)
        return self.request('release', timeout, authority=authority, _expected=expected, before_release=before_release)

    def request(self, action, timeout=.2, *, authority=None, _expected=None, before_release=None):
        if action not in {'activate','release'}:raise ValueError(action)
        with self.lock:
            if self.owner is None or authority is not self.authority:return False
            if _expected is not None and (self.owner is not _expected[0] or self.generation != _expected[1]):return False
            p=self.pending
            if action=='activate' and (self.needs_release or self.lost):return False
            if action=='release':
                self.needs_release=True
                if before_release is not None:before_release()
                if p and p['action']=='activate' and not p['done'].is_set():
                    p['cancel']=True
            if p and not p['done'].is_set():
                if p['action']!=action:return False
                if action=='activate' and self.needs_release:return False
                request=p
            elif p and p['action']==action and p['ok']:
                if action=='release' and self.lost:
                    request=self._start_locked(action)
                    if request is None:return False
                else:
                    if action=='release':self.needs_release=False
                    return True
            else:
                if action=='activate' and self.needs_release:return False
                request=self._start_locked(action)
                if request is None:return False
        finished=request['done'].wait(max(0.0,float(timeout)))
        with self.lock:
            if not finished:
                if action=='activate' and self._valid_locked(request):
                    self.needs_release=True
                    request['cancel']=True
                    # Completion raced the timeout: the worker might already
                    # have returned, so explicitly arrange its cleanup.
                    if request['done'].is_set():self._start_locked('release')
                return False
            return bool(self._valid_locked(request) and request['ok'])

    def unregister(self, owner):
        with self.lock:
            if self.owner is not owner:return self.owner is None
            p=self.pending
            if not p or p['action']!='release' or not p['done'].is_set() or not p['ok']:return False
            _owner_event('owner_retired', generation=self.generation)
            self._ticket.retired_released=True
            self._ticket.owner=None  # Keep only lightweight terminal receipt.
            self._ticket=None
            self.generation+=1
            self.owner=None;self.authority=None;self.callbacks={};self.pending=None;self.needs_release=False;self.lost=False
            return True

registry=InputOwnerRegistry()
