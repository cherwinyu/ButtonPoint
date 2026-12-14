import unittest
import threading

from motedeck.wetype_continuation.commit_witness import (
    EXTENSION, PORT, Witness, receipt_admission,
)


class CommitTests(unittest.TestCase):
    def test_queued_live_cannot_revive_expired_hold(self):
        self.w.last_seen -= 4.1
        self.assertIsNone(self.emit(1, applied=False))
        self.assertTrue(self.w.lost)

    def test_queued_terminal_event_cannot_revive_expired_release(self):
        self.w.released()
        self.w.last_seen -= .75
        self.clip += 1
        self.emit()
        self.assertTrue(self.w.lost)
        self.assertFalse(self.w.committed())

    def test_stale_at_native_release_cannot_authorize_late_paste(self):
        self.w.last_seen -= 2.4
        self.w.released()
        self.assertEqual(self.w.lost_reason, "stale_at_release")
        self.clip += 1
        self.emit()
        self.assertFalse(self.w.committed())

    def setUp(self):
        self.foreground = (1, 2, 3)
        self.clip = 15
        self.ctrl = (2, 4, 1, 3)
        self.w = Witness(self.foreground, lambda:self.foreground, lambda:self.clip, lambda:self.ctrl,
                         hold_key="ralt", hold_stamp=lambda:(1,2))
        self.client = "document-and-editor-0001"
        self.token = self.w.receive({"op":"bind","client":self.client, "holdCode":"AltRight"})["token"]

    def test_only_armed_side_with_unchanged_hardware_can_bind(self):
        stamp = [(3, 14)]
        w = Witness(self.foreground, lambda:self.foreground, lambda:self.clip, lambda:self.ctrl,
                    hold_key="rctrl", hold_stamp=lambda:stamp[0])
        for code in (None,"Space","AltRight","ControlLeft"):
            self.assertIsNone(w.receive(dict(op="bind",client=self.client,holdCode=code)))
        stamp[0] = (3, 15)
        self.assertIsNone(w.receive(dict(op="bind",client=self.client,holdCode="ControlRight")))
        self.assertIsNone(w.client)

    def emit(self, rev=1, applied=True, key=True, token=None):
        return self.w.receive(dict(op="live",client=self.client,token=token or self.token,
            rev=rev,ack=0,applied=applied,pasteKey=key))

    def test_actual_applied_event_requires_release_and_new_clipboard(self):
        self.emit()
        self.assertFalse(self.w.committed())
        self.w.released()
        self.emit(2)
        self.assertFalse(self.w.committed())
        self.clip += 1
        self.emit(3)
        self.assertTrue(self.w.committed())

    def test_hardware_paste_invalidates(self):
        self.w.released()
        self.ctrl = (2,4,3,3)
        self.clip += 1
        self.emit(key=True)
        self.assertFalse(self.w.committed())
        self.assertTrue(self.w.lost)

    def test_injected_paste_with_unchanged_hardware_epoch(self):
        self.w.released()
        self.clip += 1
        self.emit(key=True)
        self.assertTrue(self.w.committed())

    def test_unknown_hardware_source_fails_closed(self):
        self.ctrl = None
        self.w.released()
        self.clip += 1
        self.emit(key=True)
        self.assertFalse(self.w.committed())

    def test_unattributed_paste_shortcut_does_not_qualify(self):
        self.w.released()
        self.clip += 1
        self.emit(key=False)
        self.assertFalse(self.w.committed())

    def test_if_focus_moves_and_returns_receipt_stays_revoked(self):
        self.w.released()
        self.clip += 1
        self.emit()
        self.assertTrue(self.w.committed())
        self.foreground=(7, 2, 3)
        self.assertFalse(self.w.committed())
        self.foreground=self.w.origin
        self.assertFalse(self.w.committed())

    def test_old_token_or_reordered_event_cannot_authorize(self):
        self.w.released()
        self.clip += 1
        self.assertIsNone(self.emit(token="old"))
        self.emit(3, applied=False)
        self.assertIsNone(self.emit(2))
        self.assertFalse(self.w.committed())

    def storage_event(self,rev,check=0,**fields):
        return self.w.receive(dict(op="live",client=self.client,token=self.token,rev=rev,ack=check,**fields))

    def test_only_positive_fresh_edit_progress_blocks_switch(self):
        self.w.released()
        self.storage_event(1)
        self.assertFalse(self.w.writing())
        self.storage_event(2, stage=16)
        self.assertTrue(self.w.writing())
        self.storage_event(3, stage=16 | 64)
        self.assertTrue(self.w.writing())
        self.storage_event(4, stage=16 | 64 | 128)
        self.assertTrue(self.w.writing())
        self.w.edit_stage_at -= .5
        self.storage_event(5, stage=16 | 64 | 128)
        self.assertFalse(self.w.writing())
        self.assertFalse(self.w.committed())

    def test_output_lease_requires_new_echo_and_survives_owner_close(self):
        self.w.last_input = lambda:501
        lease = self.w.retain()
        self.w.released()
        self.w.close()
        self.w.close()
        self.assertIsNone(self.w.retain())
        self.assertFalse(self.w.same_target_fast())
        self.storage_event(1,retainedComposition=True)
        self.assertFalse(self.w.committed())
        t = threading.Timer(.04,lambda:self.storage_event(2,self.w.asked,retainedComposition=True))
        t.start()
        self.assertTrue(lease.output_visible())
        t.join()
        self.w.last_input=lambda:504
        self.assertFalse(lease.output_visible())
        lease.close()
        lease.close()
        self.assertTrue(self.w.lost)
        self.assertFalse(lease.output_visible())

    def test_missing_idle_stamp_unstable_range_or_focus_change_retains_wav(self):
        lease = self.w.retain()
        self.w.last_input = lambda:None
        self.w.released()
        self.storage_event(1,retainedComposition=True)
        self.assertFalse(lease.output_visible())
        self.clip += 1
        self.storage_event(2,applied=True,pasteKey=True,retained=False)
        self.assertTrue(self.w.committed())
        self.assertFalse(lease.output_visible())
        self.storage_event(3,applied=True,pasteKey=True,retained=True)
        self.foreground=(4,5,6)
        self.assertFalse(lease.output_visible())
        lease.close()

    def test_live_challenge_cannot_reuse_earlier_ack(self):
        self.assertFalse(self.w.same_target())
        def echo():
            with self.w.cv:
                check=self.w.asked
            self.w.receive(dict(op="live",client=self.client,token=self.token,rev=1,ack=check))
        timer=threading.Timer(.04,echo)
        timer.start()
        self.assertTrue(self.w.same_target())
        timer.join()

if __name__ == "__main__":
    unittest.main()


def chrome_extension_id_from_key(key: str) -> str:
    import base64
    import hashlib

    digest = hashlib.sha256(base64.b64decode(key)).digest()
    return "".join(chr(ord("a") + (byte >> 4)) + chr(ord("a") + (byte & 0xF)) for byte in digest[:16])


class ReceiptAdmissionTests(unittest.TestCase):
    def _headers(self, **overrides):
        headers = {
            "Host": f"127.0.0.1:{PORT}",
            "Origin": EXTENSION,
            "X-ClickPilot-Witness": "1",
            "Content-Type": "application/json",
        }
        headers.update(overrides)
        return headers

    def test_matching_receipt_headers_are_accepted(self):
        self.assertTrue(receipt_admission("/receipt", self._headers()))

    def test_wrong_path_host_origin_header_or_type_is_rejected(self):
        cases = [
            ("/other", self._headers()),
            ("/receipt", self._headers(Host="127.0.0.1:80")),
            ("/receipt", self._headers(Origin="chrome-extension://aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa")),
            ("/receipt", self._headers(**{"X-ClickPilot-Witness": "0"})),
            ("/receipt", self._headers(**{"Content-Type": "text/plain"})),
        ]
        for path, headers in cases:
            with self.subTest(path=path, headers=headers):
                self.assertFalse(receipt_admission(path, headers))

    def test_packaged_manifest_key_derives_the_witness_extension_id(self):
        import json
        from pathlib import Path

        manifest = json.loads(
            (Path(__file__).resolve().parents[5] / "plugins/WeTypeAutoContinuation/browser_receipt/manifest.json")
            .read_text(encoding="utf-8")
        )
        derived = chrome_extension_id_from_key(manifest["key"])
        self.assertEqual(EXTENSION, "chrome-extension://" + derived)
        self.assertEqual(derived, "gaififabedeiiecobalnafnjffaodoam")
