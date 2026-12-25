"""Host-owned device authorizations and versioned, isolated layout profiles."""
import copy
import json
import os
import re
import tempfile
import threading
from pathlib import Path

from .protocol import load_actions

_ADDR = re.compile(r"[0-9A-F]{12}")
_STATES = {"pending", "approved", "paused", "revoked"}


def device_key(value):
    if not isinstance(value, str) or not _ADDR.fullmatch(value):
        raise ValueError("invalid_device")
    return value


class DeviceRegistry:
    def __init__(self, path: Path, *, actions=None):
        self._lock = threading.RLock()
        self._path = Path(path)
        self._actions = frozenset(load_actions() if actions is None else actions)
        self._pending = set()
        try:
            state = json.loads(self._path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            state = {"schema": 1, "devices": {}}
        if type(state) is not dict or state.get("schema") != 1 or type(state.get("devices")) is not dict:
            raise ValueError("registry_schema")
        self._devices = state["devices"]
        for key, item in self._devices.items():
            device_key(key)
            if (type(item) is not dict or item.get("state") not in _STATES
                    or type(item.get("name")) is not str or type(item.get("revision")) is not int
                    or item["revision"] < 0 or not self._valid_bindings(item.get("bindings"))
                    or type(item.get("authorization_epoch", 0)) is not int
                    or item.get("authorization_epoch", 0) < 0):
                raise ValueError("registry_field")

    def _valid_bindings(self, bindings):
        return isinstance(bindings, dict) and all(
            key in self._actions and isinstance(action, str) and action in self._actions
            and (not key.startswith(("pointer.move.", "keyboard.arrow.")) or action == key)
            for key, action in bindings.items()
        )

    def _change(self, device_id, fn):
        key = device_key(device_id)
        with self._lock:
            candidate = copy.deepcopy(self._devices)
            changed = fn(candidate.get(key))
            candidate[key] = changed
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=self._path.parent, delete=False) as handle:
                name = handle.name
                try:
                    json.dump({"schema":1, "devices":candidate}, handle, ensure_ascii=True)
                    handle.flush()
                    os.fsync(handle.fileno())
                except BaseException:
                    handle.close()
                    os.unlink(name)
                    raise
            try:
                os.replace(name, self._path)
            finally:
                if os.path.exists(name):
                    os.unlink(name)
            self._devices = candidate
            return copy.deepcopy(changed)

    def observe(self, device_id):
        key = device_key(device_id)
        with self._lock:
            if key not in self._devices and len(self._pending) < 32:
                self._pending.add(key)

    def clear_pending(self):
        """Forget transient observations without changing any saved grants."""
        with self._lock:
            self._pending.clear()

    def authorize(self, device_id):
        with self._lock:
            return self._devices.get(device_key(device_id), {}).get("state") == "approved"

    def lease(self, device_id):
        key = device_key(device_id)
        with self._lock:
            item = self._devices.get(key, {})
            if item.get("state") != "approved":
                return None
            return item.get("authorization_epoch", 0)

    def approve(self, device_id, name=None):
        key = device_key(device_id)
        with self._lock:
            if key not in self._pending and key not in self._devices:
                raise PermissionError("device_not_observed")
            def update(item):
                item = item or {"revision":0, "bindings":{}}
                return dict(item, state="approved", name=(name or item.get("name") or key)[:64],
                            authorization_epoch=item.get("authorization_epoch", 0) + 1)
            res = self._change(key, update)
            self._pending.discard(key)
            return res

    def _set_state(self, device_id, previous, status):
        def update(item):
            if not item or item["state"] not in previous:
                raise PermissionError("device_state")
            return dict(item, state=status, authorization_epoch=item.get("authorization_epoch", 0) + 1)
        key = device_key(device_id)
        with self._lock:
            return self._change(key, update)

    def pause(self, device_id):
        return self._set_state(device_id, {"approved"}, "paused")

    def resume(self, device_id):
        return self._set_state(device_id, {"paused"}, "approved")

    def revoke(self, device_id):
        return self._set_state(device_id, {"approved", "paused"}, "revoked")

    def profile(self, device_id):
        with self._lock:
            item = self._devices[device_key(device_id)]
            return {"revision":item["revision"], "bindings":copy.deepcopy(item["bindings"])}

    def update_profile(self, device_id, revision, bindings):
        if type(revision) is not int or not self._valid_bindings(bindings):
            raise ValueError("invalid_profile")
        def update(item):
            if not item or item["state"] != "approved":
                raise PermissionError("device_state")
            if item["revision"] != revision:
                raise ValueError("profile_conflict")
            return dict(item, revision=revision + 1, bindings=copy.deepcopy(bindings))
        self._change(device_id, update)
        return self.profile(device_id)

    def snapshot(self):
        with self._lock:
            return [dict(device_id=k, **{key: copy.deepcopy(val) for key, val in v.items()
                                         if key != "authorization_epoch"})
                    for k,v in sorted(self._devices.items())] + [
                {"device_id":k,"name":k,"state":"pending","revision":0,"bindings":{}}
                for k in sorted(self._pending)]
