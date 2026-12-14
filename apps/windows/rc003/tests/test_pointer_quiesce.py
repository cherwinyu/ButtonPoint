"""Portable concurrency tests. No Windows input is sent."""
import threading
import unittest
from motedeck.remote_pointer import RemotePointerController


class Timer:
    def __init__(self, delay, fn):
        self.fn = fn
    def start(self): pass
    def cancel(self): pass


class QuiesceTests(unittest.TestCase):
    def pointer(self, move=lambda *_:None, arrow=lambda *_:None, window=0.0):
        return RemotePointerController(move=move, arrow=arrow, enabled=lambda:True,
                                       speeds=lambda:(1000,1000,0),
                                       double_click_seconds=lambda:window, timer_factory=Timer)

    def blocked(self, is_arrow):
        entered, finish = threading.Event(), threading.Event()
        calls = []
        def emit(*a):
            entered.set()
            finish.wait(2)
            calls.append(a)
        p = self.pointer(move=emit, arrow=emit, window=.2 if is_arrow else 0.0)
        p.press('left')
        if is_arrow:
            p.release('left')
            p.press('left')
            fn = lambda:p.release('left')
        else:
            fn = p._tick_timer.fn
        t = threading.Thread(target=fn)
        t.start()
        try:
            self.assertTrue(entered.wait(1))
            self.assertFalse(p.quiesce(.01))
            self.assertFalse(p.resume())
            p.press('right')
            self.assertFalse(p.is_busy())
        finally:
            finish.set()
            t.join(1)
        self.assertTrue(p.quiesce(.2))
        self.assertEqual(len(calls),1)
        self.assertTrue(p.resume())
        # An up edge from the discarded epoch is not a fresh single press.
        p.release('right')
        self.assertFalse(p.is_busy())
        p.press('right')
        self.assertTrue(p.is_busy())
        self.assertTrue(p.quiesce())
    def test_move_completion_is_required(self): self.blocked(False)
    def test_arrow_completion_is_required(self): self.blocked(True)

    def test_pre_dispatch_old_epoch_is_rejected_after_reactivation(self):
        calls=[]
        p=self.pointer(move=lambda *a:calls.append(a))
        original=p._dispatch
        entered, resume=threading.Event(),threading.Event()
        def delayed(*args):
            entered.set()
            resume.wait(2)
            original(*args)
        p._dispatch=delayed
        p.press('right')
        old=p._tick_timer.fn
        t=threading.Thread(target=old)
        t.start()
        try:
            self.assertTrue(entered.wait(1))
            self.assertTrue(p.quiesce())
            self.assertTrue(p.resume())
            p.press('left')
        finally:
            resume.set()
            t.join(1)
        old()
        self.assertEqual([],calls)
        p._tick_timer.fn()
        self.assertEqual(1,len(calls))
        self.assertLess(calls[0][0],0)

    def test_busy_gesture_lock_times_out_and_stays_closed(self):
        p=self.pointer(); entered=threading.Event(); release=threading.Event()
        def lock():
            with p._lock:
                entered.set()
                release.wait(2)
        t=threading.Thread(target=lock);t.start()
        try:
            self.assertTrue(entered.wait(1))
            self.assertFalse(p.quiesce(.01))
            self.assertFalse(p.resume())
        finally:
            release.set();t.join(1)
        self.assertTrue(p.quiesce())
        self.assertTrue(p.resume())
