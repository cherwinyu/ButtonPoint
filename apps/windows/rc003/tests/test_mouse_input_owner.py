import threading
import unittest
from motedeck.mouse_input_owner import InputOwnerRegistry

class OwnerTests(unittest.TestCase):
    def test_external_or_missing_owner_refused(self):
        r=InputOwnerRegistry();self.assertFalse(r.request('activate'))
    def test_activation_release_restart_and_unregister(self):
        r=InputOwnerRegistry();owner=object();events=[]
        def activate():events.append('activate');return True
        def release():events.append('release');return True
        r.register(owner,release,activate)
        self.assertTrue(r.request('activate'));self.assertFalse(r.unregister(owner))
        self.assertTrue(r.request('release'));self.assertTrue(r.request('release'))
        self.assertEqual(events,['activate','release'])
        self.assertTrue(r.request('activate'));self.assertTrue(r.request('release'))
        self.assertTrue(r.unregister(owner));self.assertFalse(r.request('activate'))
    def test_blocked_request_retained_no_thread_fanout(self):
        r=InputOwnerRegistry();owner=object();entered=threading.Event();finish=threading.Event();calls=[]
        def release():calls.append(1);entered.set();finish.wait(2);return True
        r.register(owner,release,lambda:True)
        try:
            self.assertFalse(r.request('release',.01));self.assertTrue(entered.wait(1))
            self.assertFalse(r.request('release',0));self.assertFalse(r.request('activate',0))
            self.assertFalse(r.unregister(owner));self.assertEqual(calls,[1])
            finish.set();self.assertTrue(r.request('release',1));self.assertTrue(r.unregister(owner))
        finally:finish.set()
    def test_failure_keeps_owner_and_retry(self):
        r=InputOwnerRegistry();owner=object();results=iter([False,True])
        r.register(owner,lambda:next(results),lambda:True)
        self.assertFalse(r.request('release'));self.assertFalse(r.unregister(owner));self.assertFalse(r.request('activate'))
        with self.assertRaises(RuntimeError):r.register(object(),lambda:True,lambda:True)
        self.assertTrue(r.request('release'));self.assertTrue(r.unregister(owner))
    def test_exception_and_non_boolean_do_not_ack(self):
        r=InputOwnerRegistry()
        def fail():raise OSError('release failed')
        r.register(object(),fail,lambda:None)
        self.assertFalse(r.request('activate'));self.assertFalse(r.request('release'))

    def test_late_activation_success_and_failure_are_automatically_released(self):
        for result in (False,True):
            with self.subTest(result=result):
                r=InputOwnerRegistry();owner=object();finish=threading.Event();released=threading.Event()
                def activate():finish.wait(2);return result
                def release():released.set();return True
                r.register(owner,release,activate)
                self.assertFalse(r.request('activate',.01))
                finish.set();self.assertTrue(released.wait(1))
                self.assertTrue(r.request('release',1))
                self.assertTrue(r.unregister(owner))

    def test_release_requested_during_activation_cancels_late_success(self):
        r=InputOwnerRegistry();finish=threading.Event();released=threading.Event();entered=threading.Event()
        def activate():entered.set();finish.wait(2);return True
        r.register(object(),lambda:(released.set() or True),activate)
        t=threading.Thread(target=lambda:r.request('activate',1));t.start();self.assertTrue(entered.wait(1))
        self.assertFalse(r.request('release',0))
        finish.set();t.join(1)
        self.assertTrue(released.wait(1));self.assertTrue(r.request('release',1))

    def test_thread_start_failure_does_not_publish_unfinishable_request(self):
        from unittest.mock import patch
        r=InputOwnerRegistry();r.register(object(),lambda:True,lambda:True)
        with patch('threading.Thread.start',side_effect=RuntimeError('no thread')):
            self.assertFalse(r.request('activate'))
        self.assertIsNone(r.pending)
        self.assertTrue(r.request('activate'));self.assertTrue(r.request('release'))

    def test_remote_authority_cannot_be_released_by_local_or_other_controller(self):
        calls=[];r=InputOwnerRegistry();owner=object();lease=object()
        r.register(owner,lambda:calls.append('release') or True,lambda:calls.append('activate') or True,authority=lease)
        self.assertTrue(r.request('activate',authority=lease))
        self.assertFalse(r.request('release'))
        self.assertFalse(r.request('release',authority=object()))
        self.assertFalse(r.request('activate'))
        self.assertEqual(calls,['activate'])
        self.assertTrue(r.request_owner_release(owner))
        self.assertEqual(calls,['activate','release'])
        self.assertTrue(r.unregister(owner))

    def test_rejected_release_cannot_disable_another_authority(self):
        from unittest.mock import patch
        from motedeck import mouse_control,mouse_input_owner
        r=InputOwnerRegistry();owner=object();authority=object()
        r.register(owner,lambda:True,lambda:True,authority=authority)
        with patch.object(mouse_input_owner,'registry',r):
            self.assertTrue(r.request('activate',authority=authority))
            self.assertTrue(mouse_control.set_engine_active(True,authority=authority))
            self.assertFalse(mouse_control.release_input_owner())
            self.assertTrue(mouse_control.is_engine_active())
            self.assertFalse(mouse_control.release_registered_input_owner(object()))
            self.assertTrue(mouse_control.is_engine_active())
            self.assertTrue(mouse_control.release_registered_input_owner(owner))
            self.assertFalse(mouse_control.is_engine_active())

    def test_lost_owner_invalidates_prior_activation_ack(self):
        calls=[];r=InputOwnerRegistry();owner=object()
        r.register(owner,lambda:True,lambda:calls.append('activate') or True)
        self.assertTrue(r.request('activate'))
        self.assertTrue(r.invalidate(owner))
        self.assertFalse(r.request('activate'))
        self.assertEqual(calls,['activate'])
        self.assertTrue(r.request('release'))
        self.assertTrue(r.request('activate'))
        self.assertEqual(calls,['activate','activate'])


    def test_release_gate_and_route_close_are_atomic_against_enable(self):
        from unittest.mock import patch
        from motedeck import mouse_control,mouse_input_owner
        r=InputOwnerRegistry();owner=object();r.register(owner,lambda:True,lambda:True)
        entered=threading.Event();proceed=threading.Event();results=[]
        with patch.object(mouse_input_owner,'registry',r):
            self.assertTrue(r.request('activate'))
            self.assertTrue(mouse_control.set_engine_active(True))
            def before():
                entered.set();proceed.wait(2);mouse_control._deactivate_engine_locked()
            release=threading.Thread(target=lambda:r.request_owner_release(owner,before_release=before))
            release.start()
            self.assertTrue(entered.wait(1))
            enable=threading.Thread(target=lambda:results.append(mouse_control.set_engine_active(True)))
            enable.start()
            proceed.set();release.join(1);enable.join(1)
            self.assertEqual(results,[False])
            self.assertFalse(mouse_control.is_engine_active())
