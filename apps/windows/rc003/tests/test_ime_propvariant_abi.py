"""Native output-buffer layout checks; no COM or real audio calls."""
import ctypes
import unittest

from motedeck import ime_capture_switch as capture


class PropvariantAbiTests(unittest.TestCase):
    def test_complete_native_union_storage_and_header_offsets(self):
        pointer_bytes = ctypes.sizeof(ctypes.c_void_p)
        self.assertIn(pointer_bytes, (4, 8))
        self.assertEqual(ctypes.sizeof(capture._PROPVARIANT), 24 if pointer_bytes == 8 else 16)
        self.assertEqual(capture._PROPVARIANT.vt.offset, 0)
        self.assertEqual(capture._PROPVARIANT.pwszVal.offset, 8)
        self.assertEqual(capture._PROPVARIANT.value.offset, 8)
        self.assertEqual(ctypes.sizeof(capture._PROPVARIANT_VALUE), 16 if pointer_bytes == 8 else 8)

    def test_propertykey_uses_windows_32_bit_pid_on_all_hosts(self):
        self.assertEqual(ctypes.sizeof(capture._PROPERTYKEY), 20)
        self.assertEqual(capture._PROPERTYKEY.pid.offset, 16)
        key = capture._PROPERTYKEY()
        key.pid = capture.PKEY_DEVICE_FRIENDLY_NAME_PID
        self.assertEqual(key.pid, capture.PKEY_DEVICE_FRIENDLY_NAME_PID)

    def test_full_native_write_does_not_overwrite_adjacent_canary(self):
        class Buffer(ctypes.Structure):
            _fields_ = [('variant', capture._PROPVARIANT), ('canary', ctypes.c_ubyte * 8)]
        buffer = Buffer()
        buffer.canary[:] = [0xA5] * 8
        native_size = 24 if ctypes.sizeof(ctypes.c_void_p) == 8 else 16
        ctypes.memset(ctypes.byref(buffer.variant), 0, native_size)
        self.assertEqual(list(buffer.canary), [0xA5] * 8)

    def test_string_member_still_aliases_native_union_pointer(self):
        value = capture._PROPVARIANT()
        self.assertEqual(value.vt, 0)
        self.assertIsNone(value.pwszVal)
        value.vt = capture.VT_LPWSTR
        value.pwszVal = 0x1234
        self.assertEqual(value.value.pwszVal, 0x1234)
        self.assertEqual(value.vt, capture.VT_LPWSTR)


if __name__ == '__main__':
    unittest.main()
