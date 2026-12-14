"""No radio used. Windows-only smoke resolves real Winsock exports, no registration."""
import ctypes as C
import socket
import sys
import threading
import unittest
import uuid
from unittest.mock import Mock, patch

from motedeck.mobile_controller.windows import rfcomm as rf


TEST_PEER = "AA:BB:CC:DD:EE:FF"
TEST_PEER_NUMBER = 0xAABBCCDDEEFF
UNASSIGNED = bytes(6).hex(":")
BROADCAST = bytes([255] * 6).hex(":")


class RecordTests(unittest.TestCase):
    def test_windows_abi_and_record(self):
        wide = C.sizeof(C.c_void_p) == 8
        self.assertEqual(C.sizeof(rf._GUID), 16)
        self.assertEqual(C.sizeof(rf._SockaddrBth), 30)
        self.assertEqual(rf._SockaddrBth.btAddr.offset, 2)
        self.assertEqual(rf._SockaddrBth.port.offset, 26)
        self.assertEqual(C.sizeof(rf._Query), 120 if wide else 60)
        self.assertEqual(C.sizeof(rf._CsAddr), 40 if wide else 24)
        guid = uuid.UUID(rf.SERVICE_UUID)
        lib = Mock()
        lib.WSASetServiceW.return_value = 0
        with patch.object(C, 'WinDLL', return_value=lib, create=True):
            ad = rf._Advertisement(guid, (TEST_PEER.lower(), 27))
        self.assertEqual(bytes(ad.guid), guid.bytes_le)
        self.assertEqual(ad.query.dwSize, C.sizeof(rf._Query))
        self.assertEqual(ad.query.dwNameSpace, 16)
        self.assertEqual(ad.query.dwNumberOfCsAddrs, 1)
        cs = ad.query.lpcsaBuffer.contents
        self.assertEqual((cs.iSocketType, cs.iProtocol), (socket.SOCK_STREAM, 3))
        sa = cs.LocalAddr.lpSockaddr.contents
        self.assertEqual((sa.family, sa.btAddr, sa.port), (32, TEST_PEER_NUMBER, 27))
        ad.change(rf._REGISTER)
        ad.change(rf._DELETE)
        calls = lib.WSASetServiceW.call_args_list
        self.assertEqual([(x.args[1], x.args[2]) for x in calls], [(0, 0), (2, 0)])
        self.assertEqual(C.cast(calls[0].args[0], C.c_void_p).value,
                         C.cast(calls[1].args[0], C.c_void_p).value)
        lib.WSASetServiceW.return_value = -1
        lib.WSAGetLastError.return_value = 10013
        with patch.object(C, 'WinError', side_effect=lambda n: OSError(n, 'sdk error'), create=True):
            with self.assertRaises(OSError) as exc:
                ad.change(rf._REGISTER)
        self.assertEqual(exc.exception.errno, 10013)

    def test_invalid_allocations_rejected_before_dll(self):
        for endpoint in [('not a MAC', 1), (UNASSIGNED, 0),
                         (UNASSIGNED, 31), (UNASSIGNED, True)]:
            with self.subTest(endpoint=endpoint), self.assertRaises(OSError):
                rf._Advertisement(uuid.UUID(rf.SERVICE_UUID), endpoint)

    def test_connected_bluetooth_peer_uses_full_width_socket_and_validates_reply(self):
        conn = Mock()
        handle = (1 << (8 * C.sizeof(C.c_size_t) - 2)) + 7
        conn.fileno.return_value = handle
        lib = Mock()
        for family, length in [(32, 30), (2, 30), (32, 29), (32, 0)]:
            with self.subTest(family=family, length=length):
                def query(sock, addr, size):
                    self.assertEqual(sock, handle)
                    p = C.cast(addr, C.POINTER(rf._SockaddrBth)).contents
                    n = C.cast(size, C.POINTER(C.c_int)).contents
                    self.assertEqual(n.value, C.sizeof(p))
                    p.family, p.btAddr, n.value = family, TEST_PEER_NUMBER, length
                    return 0
                lib.getpeername.side_effect = query
                with patch.object(C, 'WinDLL', return_value=lib, create=True):
                    if (family, length) == (32, 30):
                        self.assertEqual(rf._connected_peer_address(conn), TEST_PEER_NUMBER)
                    else:
                        with self.assertRaises(OSError):
                            rf._connected_peer_address(conn)
                self.assertIs(lib.getpeername.argtypes[0], C.c_size_t)

    @unittest.skipUnless(sys.platform == 'win32', "Windows Winsock required")
    def test_native_peer_lookup_error_is_not_an_identity(self):
        with socket.socket() as unconnected, self.assertRaises(OSError):
            rf._connected_peer_address(unconnected)

    @unittest.skipUnless(sys.platform == 'win32', "Windows SDK DLL required")
    def test_resolve_real_winsock_exports_without_radio_or_advertising(self):
        ad = rf._Advertisement(uuid.UUID(rf.SERVICE_UUID), (UNASSIGNED, 1))
        self.assertTrue(callable(ad.set_service))
        self.assertTrue(callable(ad.get_error))


class ListenerTests(unittest.TestCase):
    def setUp(self):
        self.sock = Mock()
        self.sock.getsockname.return_value = (UNASSIGNED, 7)
        self.ad = Mock()
        self.create = self.enterContext(patch.object(rf, '_new_listener_socket', return_value=self.sock))
        self.adclass = self.enterContext(patch.object(rf, '_Advertisement', return_value=self.ad))
        self.peer = self.enterContext(patch.object(rf, '_connected_peer_address'))
        self.listener = rf.RFCOMMListener(rf.SERVICE_UUID, accept_timeout=.125)

    def test_creation_order_timeout_and_repeat_calls(self):
        events = Mock()
        events.attach_mock(self.sock, 'sock')
        events.attach_mock(self.ad, 'adv')
        self.assertIs(self.listener.listen().listen(), self.listener)
        self.assertEqual([c[0] for c in events.mock_calls],
                         ['sock.setsockopt', 'sock.setsockopt', 'sock.bind', 'sock.listen',
                          'sock.settimeout', 'sock.getsockname', 'adv.change'])
        opts = [c.args for c in self.sock.setsockopt.call_args_list]
        self.assertEqual(opts, [(3, -2147483647, b'\x01\x00\x00\x00'),
                                (3, 2, b'\x01\x00\x00\x00')])
        self.sock.bind.assert_called_once_with((UNASSIGNED, 0xFFFFFFFF))
        self.sock.settimeout.assert_called_once_with(.125)
        self.adclass.assert_called_once_with(uuid.UUID(rf.SERVICE_UUID), (UNASSIGNED, 7))
        self.sock.accept.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            self.listener.accept()
        self.listener.close()
        self.listener.close()
        self.assertEqual([c[0] for c in events.mock_calls][-2:], ['adv.change', 'sock.close'])
        self.assertEqual([c.args for c in self.ad.change.call_args_list], [(0,), (2,)])
        self.create.assert_called_once()
        with self.assertRaises(OSError):
            self.listener.listen()

    def test_security_option_failure_never_binds_or_registers(self):
        for effects in ([OSError('auth')], [None, OSError('encryption')]):
            with self.subTest(effects=effects):
                self.sock.reset_mock()
                self.sock.setsockopt.side_effect = effects
                with self.assertRaises(OSError):
                    self.listener.listen()
                self.sock.bind.assert_not_called()
                self.ad.change.assert_not_called()
                self.sock.close.assert_called_once()

    def test_failed_registration_closes_and_does_not_delete_another_record(self):
        self.ad.change.side_effect = OSError('duplicate service')
        with self.assertRaises(OSError):
            self.listener.listen()
        self.listener.close()
        self.sock.close.assert_called_once()
        self.ad.change.assert_called_once_with(0)

    def test_failed_deletion_disables_accept_reserves_channel_until_retry(self):
        self.listener.listen()
        self.ad.change.side_effect = [OSError('delete failed'), None]
        with self.assertRaises(OSError):
            self.listener.close()
        self.sock.close.assert_not_called()
        with self.assertRaises(OSError):
            self.listener.accept()
        self.sock.accept.assert_not_called()
        self.listener.close()
        self.listener.close()
        self.sock.close.assert_called_once()

    def test_returns_verified_peer_and_transfers_connection(self):
        self.listener.listen()
        conn = Mock()
        self.sock.accept.return_value = conn, (TEST_PEER.lower(), 7)
        self.peer.return_value = TEST_PEER_NUMBER
        self.assertEqual(self.listener.accept(), (conn, TEST_PEER))
        conn.settimeout.assert_called_once_with(None)
        self.listener.close()
        conn.close.assert_not_called()

    def test_unverified_peer_is_closed(self):
        self.listener.listen()
        for addr, verified in [('localhost', 0), (UNASSIGNED, 0),
                               (BROADCAST, 0),
                               (TEST_PEER, TEST_PEER_NUMBER - 1)]:
            with self.subTest(addr=addr, verified=verified):
                conn = Mock()
                self.sock.accept.return_value = (conn, (addr, 3))
                self.peer.return_value = verified
                with self.assertRaises(OSError):
                    self.listener.accept()
                conn.close.assert_called_once()
        self.peer.side_effect = OSError("Winsock lookup failed")
        conn = Mock()
        self.sock.accept.return_value = conn, (TEST_PEER, 3)
        with self.assertRaises(OSError):
            self.listener.accept()
        conn.close.assert_called_once()
        self.listener.close()

    def test_connection_arriving_during_close_is_not_handed_off(self):
        self.listener.listen()
        entered, proceed = threading.Event(), threading.Event()
        conn = Mock()
        peer = (TEST_PEER, 12)
        self.peer.return_value = TEST_PEER_NUMBER
        def accept():
            entered.set()
            if not proceed.wait(1):
                raise RuntimeError('test barrier timed out')
            return conn, peer
        self.sock.accept.side_effect = accept
        failure = []
        def accepting():
            try:
                self.listener.accept()
            except OSError as error:
                failure.append(error)
        worker = threading.Thread(target=accepting)
        closer = threading.Thread(target=self.listener.close)
        worker.start()
        try:
            self.assertTrue(entered.wait(1))
            closer.start()
            self.assertTrue(self.listener._closing.wait(1))
        finally:
            proceed.set()
            worker.join(2)
            if closer.ident is not None:
                closer.join(2)
        self.assertFalse(worker.is_alive() or closer.is_alive())
        self.assertEqual(len(failure), 1)
        conn.close.assert_called_once()
        self.sock.close.assert_called_once()


if __name__ == '__main__':
    unittest.main()
