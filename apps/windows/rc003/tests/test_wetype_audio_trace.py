import tempfile
from pathlib import Path
import unittest
import xml.etree.ElementTree as ET

from scripts import wetype_audio_trace as trace


CABLE = "{0.0.1.00000000}.{ed84877d-1fae-47e9-a91f-98851b0d89b7}"
PHYSICAL = "{0.0.1.00000000}.{8990bde9-6f24-4a0a-91af-e23fdb220416}"
PLAYBACK = "{0.0.0.00000000}.{4dc4ab8e-14eb-45f5-bcfe-48201186869b}"


def add_event(root, task, second, *, pid=10, client="private-id", endpoint=None, hr=None):
    event = ET.SubElement(root, "Event")
    system = ET.SubElement(event, "System")
    ET.SubElement(system, "Provider", Guid=f"{{{trace.AUDIO_PROVIDER}}}")
    ET.SubElement(system, "Execution", ProcessID=str(pid))
    ET.SubElement(system, "TimeCreated", SystemTime=f"2026-11-20T08:09:{second:02}.1234567+07:59")
    ET.SubElement(ET.SubElement(event, "RenderingInfo"), "Task").text = task
    data = ET.SubElement(event, "EventData")
    for name, value in (("AudioClientGuidId", client), ("EndpointId", endpoint), ("HResult", hr)):
        if value is not None:
            ET.SubElement(data, "Data", Name=name).text = value


class WeTypeAudioTraceTest(unittest.TestCase):
    def parse(self, root):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "trace.xml"
            ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)
            return trace.read_events(path, {10: "wetype_update.exe", 20: "wetype_server.exe"}, CABLE)

    def test_matches_out_of_order_events_by_process_and_client(self):
        root = ET.Element("Events")
        add_event(root, "AudioClientStart", 8, hr="0x88890004")
        add_event(root, "AudioClientStart", 9, pid=20, hr="0")
        add_event(root, "AudioClientInitialize", 2, endpoint=CABLE, hr=" 0 ")
        add_event(root, "AudioClientInitialize", 5, pid=20, endpoint=PHYSICAL, hr="0")
        add_event(root, "FirstPacket", 10, pid=20)

        rows = self.parse(root)
        self.assertEqual([row["endpoint"] for row in rows],
                         ["virtual_cable", "other_capture", "virtual_cable", "other_capture", "other_capture"])
        self.assertEqual([row["stream_ref"] for row in rows], [1, 2, 1, 2, 2])
        self.assertEqual(rows[2]["hresult"], "0x88890004")
        self.assertIn("08:09:08.123456", rows[2]["time"])
        self.assertNotIn("private-id", str(rows))
        self.assertNotIn(PHYSICAL, str(rows))

    def test_keeps_unresolved_start_and_initialize_failure_and_ignores_playback(self):
        root = ET.Element("Events")
        add_event(root, "AudioClientStart", 1)
        add_event(root, "AudioClientInitialize", 2, endpoint=PLAYBACK, hr="0")
        add_event(root, "AudioClientStart", 3, hr="0")
        add_event(root, "AudioClientInitialize", 4, pid=99, endpoint=CABLE, hr="0")
        add_event(root, "AudioClientInitialize", 5, hr="-2147024809")

        rows = self.parse(root)
        self.assertEqual(len(rows), 2)
        self.assertEqual((rows[0]["stage"], rows[0]["endpoint"], rows[0]["stream_ref"]),
                         ("start", "unknown", None))
        self.assertEqual((rows[1]["stage"], rows[1]["endpoint"], rows[1]["hresult"]),
                         ("initialize", "unknown", "0x80070057"))


if __name__ == "__main__":
    unittest.main()
