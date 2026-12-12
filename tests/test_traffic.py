"""Offline controller, Windows pipe and interface tests. No live I/O."""

import ctypes
import io
import sys
import unittest
from threading import Event
from types import SimpleNamespace as NS
from unittest.mock import MagicMock, Mock, patch

from system_status import pipe, traffic
from system_status.traffic import Endpoint, Traffic


LIVE = r"\\.\pipe\verge-mihomo-running"
SECRET = "fake-test-value"


def channel(response: bytes):
    """Socket-like transport for the real HTTPResponse parser."""
    sock = Mock()
    sock.makefile.return_value = io.BufferedReader(io.BytesIO(response))
    sock.getpeername.return_value = ("127.0.0.1", 9090)
    sock.getsockname.return_value = ("127.0.0.1", 50000)
    return sock


class ControllerTests(unittest.TestCase):
    def test_live_verge_pipe_replaces_stale_yaml_before_loopback(self):
        config = Mock()
        config.open.return_value = io.BytesIO(
            b"\xef\xbb\xbfexternal-controller: '127.0.0.1:9090' # loopback\n"
            b"external-controller-pipe: '\\\\.\\pipe\\verge-mihomo-stale'\n"
            b"secret: 'fake-test-value'\nproxies:\n  - name: example\n    secret: ignored\n"
        )
        listed = ["unrelated", "verge-mihomo-service", "verge-mihomo-running"]
        os = NS(name="nt", listdir=Mock(return_value=listed))
        with patch.object(traffic, "_configs", return_value=[config]), patch.object(traffic, "os", os):
            endpoints = list(traffic._endpoints())
        self.assertEqual(endpoints, [Endpoint(pipe=LIVE), Endpoint(port=9090, secret=SECRET)])
        self.assertNotIn(SECRET, repr(endpoints))
        self.assertNotIn("verge-mihomo-running", repr(endpoints))

    def test_controller_discovery_ignores_remote_or_out_of_range_ports(self):
        configs = [{"external-controller": addr} for addr in
                   ("example.invalid:9090", "192.0.2.1:9090", ":0", "localhost:65536", "0.0.0.0:9091")]
        with patch.object(traffic, "_configs", return_value=configs), \
                patch.object(traffic, "_settings", side_effect=lambda cfg: cfg), \
                patch.object(traffic, "os", NS(name="nt", listdir=Mock(side_effect=OSError))):
            self.assertEqual(list(traffic._endpoints()), [Endpoint(port=9091)])

    def test_chunked_pipe_stream_is_reused_and_closed_on_stop(self):
        records = [b'{"up":1,"down":0}\n', b'{"down":1024,"up":32.5}\n']
        data = b"".join(b"%x\r\n%s\r\n" % (len(row), row) for row in records)
        sock = channel(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n" + data + b"0\r\n\r\n")
        stop = Event()
        with patch.object(traffic, "Pipe", return_value=sock) as factory, \
                patch.object(stop, "wait", return_value=False):
            rows = traffic._stream(Endpoint(pipe=LIVE, secret=SECRET), {41}, stop, "Mihomo")
            first, second = next(rows), next(rows)
            self.assertEqual((first.down, first.up, second.down, second.up), (0, 1, 1024, 32.5))
            self.assertIn("命名管道", first.source)
            stop.set()
            self.assertEqual(list(rows), [])
        factory.assert_called_once_with(LIVE, {41}, stop)
        sock.sendall.assert_called_once()
        request = sock.sendall.call_args.args[0]
        self.assertTrue(request.startswith(b"GET /traffic HTTP/1.1\r\n"))
        self.assertNotIn(b"Authorization", request)
        self.assertNotIn(SECRET.encode(), request)
        sock.close.assert_called_once()

    def test_tcp_secret_requires_verified_connected_peer(self):
        sock = channel(b'HTTP/1.1 200 OK\r\n\r\n{"down":7,"up":5}\n')
        server, client = sock.getpeername(), sock.getsockname()
        owner = NS(pid=41, laddr=server, raddr=client)
        other = NS(pid=42, laddr=server, raddr=client)
        wrong_socket = NS(pid=41, laddr=server, raddr=("127.0.0.1", 50001))
        endpoint = Endpoint(port=9090, secret=SECRET)
        with patch.object(traffic.socket, "create_connection", return_value=sock) as connect, \
                patch.object(traffic.psutil, "net_connections") as connections:
            connections.return_value = [other, wrong_socket]
            with self.assertRaises(OSError) as err:
                next(traffic._stream(endpoint, {41}, Event(), "Clash"))
            self.assertNotIn(SECRET, str(err.exception))
            sock.sendall.assert_not_called()
            sock.close.assert_called_once()
            connections.return_value = [owner]
            stream = traffic._stream(endpoint, {41}, Event(), "Clash")
            self.addCleanup(stream.close)
            reading = next(stream)
            self.assertEqual((reading.down, reading.up), (7, 5))
            self.assertNotIn(SECRET, repr(reading))
            self.assertEqual(connect.call_args.args[0], server)
            self.assertIn(b"Authorization: Bearer fake-test-value\r\n", sock.sendall.call_args.args[0])

    def test_reject_malformed_headers_and_redirects_without_exposing_details(self):
        sock = channel(b"HTTP/1.1 302 Found\r\nLocation: https://example.invalid/\r\n\r\n")
        with patch.object(traffic, "_local_socket", return_value=sock):
            with self.assertRaises(ValueError) as err:
                endpoint = Endpoint(port=9090, secret=SECRET + "\r\nX-Test: unsafe")
                next(traffic._stream(endpoint, {41}, Event(), "Clash"))
            self.assertNotIn(SECRET, str(err.exception))
            sock.sendall.assert_not_called()
            with self.assertRaises(OSError) as err:
                next(traffic._stream(Endpoint(port=9090, secret=SECRET), {41}, Event(), "Clash"))
            self.assertNotIn(SECRET, str(err.exception))
            sock.sendall.assert_called_once()
            self.assertEqual(sock.close.call_count, 2)

    def test_only_complete_bounded_nonnegative_rate_pairs(self):
        for line in (b"[]\n", b"{}\n", b'{"up":1,"down":0}', b'{"down":2}\n',
                     b'{"up":true,"down":0}\n', b'{"up":-1,"down":2}\n',
                     b'{"up":"0","down":2}\n', b'{"up":0,"down":NaN}\n',
                     b'{"up":0,"down":9223372036854775808}\n',
                     b'[' * 1600 + b']' * 1600 + b'\n',
                     b'{"up":1,"down":2}' + b" " * 4096 + b"\n"):
            with self.subTest(line=line[:40]), self.assertRaises(ValueError):
                traffic._rates(line, "test")


class PipeTests(unittest.TestCase):
    def setUp(self):
        self.win = MagicMock(GENERIC_READ=1, GENERIC_WRITE=2, FILE_FLAG_OVERLAPPED=4,
                             ERROR_IO_PENDING=997, WAIT_OBJECT_0=0, OPEN_EXISTING=3)
        self.win.CreateFile.return_value = 77
        self.enterContext(patch.dict(sys.modules, {"_winapi": self.win}))
        self.pid = 41

        def read_owner(handle, out):
            ctypes.cast(out, ctypes.POINTER(pipe.wintypes.DWORD))[0] = self.pid
            return 1

        api = NS(kernel32=NS(GetNamedPipeServerProcessId=read_owner))
        self.enterContext(patch.object(pipe.ctypes, "windll", api, create=True))
        self.stop = Event()

    def test_reject_remote_service_and_unverified_pipes(self):
        for name in (r"\\host\pipe\mihomo", r"C:\mihomo", LIVE + r"\child",
                     LIVE + "-service", r"\\.\pipe\other"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                pipe.Pipe(name, {41}, self.stop)
        self.win.CreateFile.assert_not_called()
        with self.assertRaises(OSError):
            pipe.Pipe(LIVE, {42}, self.stop)
        self.win.CloseHandle.assert_called_once_with(77)
        self.win.WriteFile.assert_not_called()

    def test_pipe_read_and_incomplete_write(self):
        op = Mock()
        op.GetOverlappedResult.return_value = (3, 0)
        op.getbuffer.return_value = b"abc"
        self.win.ReadFile.return_value = (op, 997)
        self.win.WriteFile.return_value = (op, 0)
        self.win.WaitForSingleObject.return_value = 0
        with pipe.Pipe(LIVE, {41}, self.stop) as channel:
            target = bytearray(5)
            self.assertEqual(channel.readinto(target), 3)
            self.assertEqual(target, b"abc\0\0")
            with self.assertRaises(OSError):
                channel.sendall(b"abcd")
        op.cancel.assert_not_called()
        channel.close()
        self.win.CloseHandle.assert_called_once_with(77)

    def test_pending_operation_cancelled_by_stop_or_deadline(self):
        for stopped in (True, False):
            with self.subTest(stopped=stopped), pipe.Pipe(LIVE, {41}, self.stop) as channel:
                if stopped:
                    self.stop.set()
                else:
                    self.stop.clear()
                op = Mock()
                op.GetOverlappedResult.return_value = (0, 995)
                clock = NS(monotonic=Mock(side_effect=[0, 10]))
                with patch.object(pipe, "time", clock), self.assertRaises(OSError):
                    channel._transfer(op, 997)
                op.cancel.assert_called_once()
                self.win.WaitForSingleObject.assert_not_called()


class InterfaceTests(unittest.TestCase):
    def setUp(self):
        self.clock = NS(monotonic=Mock(return_value=1))
        self.enterContext(patch.object(traffic, "time", self.clock))
        self.route = self.enterContext(patch.object(traffic.socket, "socket"))
        self.route.return_value.__enter__.return_value.getsockname.return_value = ("192.0.2.9", 0)
        self.enterContext(patch.object(traffic.psutil, "net_if_addrs",
                                       return_value={"Wi-Fi": [NS(address="192.0.2.9")]}))
        self.stats = {name: NS(isup=True) for name in ("lo", "Ethernet", "Wi-Fi", "Meta")}
        self.counts = {name: NS(bytes_recv=100, bytes_sent=200) for name in self.stats}
        self.enterContext(patch.object(traffic.psutil, "net_if_stats", return_value=self.stats))
        self.io = self.enterContext(patch.object(traffic.psutil, "net_io_counters", return_value=self.counts))
        self.rates = traffic.InterfaceRates()

    def test_tun_wins_then_default_route_restarts_baseline(self):
        self.assertIsNone(self.rates.sample().down)
        self.clock.monotonic.return_value = 3
        self.counts["Meta"] = NS(bytes_recv=300, bytes_sent=250)
        self.assertEqual(self.rates.sample(), Traffic(100, 25, "TUN · Meta"))
        self.route.assert_not_called()
        self.stats["Meta"].isup = False
        self.assertIsNone(self.rates.sample().down)
        self.clock.monotonic.return_value = 4
        self.counts["Wi-Fi"] = NS(bytes_recv=114, bytes_sent=200)
        rate = self.rates.sample()
        self.assertEqual((rate.down, rate.up), (14, 0))
        self.assertIn("Wi-Fi", rate.source)
        self.io.assert_called_with(pernic=True, nowrap=False)

    def test_counter_reset_same_timestamp_and_interface_loss(self):
        self.rates.sample()
        self.assertIsNone(self.rates.sample().down)
        self.clock.monotonic.return_value = 2
        self.counts["Meta"] = NS(bytes_recv=99, bytes_sent=220)
        self.assertIsNone(self.rates.sample().up)
        self.clock.monotonic.return_value = 3
        self.assertEqual(self.rates.sample(), Traffic(0, 0, "TUN · Meta"))
        self.stats.clear()
        self.stats["lo"] = NS(isup=True)
        self.assertIsNone(self.rates.sample().down)
        self.stats["Meta"] = NS(isup=True)
        self.clock.monotonic.return_value = 4
        self.assertIsNone(self.rates.sample().down)

    def test_fallback_to_physical_interface_when_route_unavailable(self):
        self.route.side_effect = OSError
        self.assertEqual(traffic._primary(["vEthernet", "VMware", "Ethernet"]), "Ethernet")
        self.assertIsNone(traffic._primary(["VirtualBox adapter"]))

    def test_controller_failure_uses_counters_until_stopped(self):
        stop = Event()
        processes = [NS(pid=40, info={"name": "clash-verge.exe"}),
                     NS(pid=41, info={"name": "verge-mihomo.exe"})]
        endpoint = Endpoint(pipe=LIVE)
        with patch.object(traffic.psutil, "process_iter", return_value=processes) as discover, \
                patch.object(traffic, "_endpoints", return_value=[endpoint]), \
                patch.object(traffic, "_stream", side_effect=OSError) as stream:
            rows = traffic.samples(stop)
            self.assertIn("TUN", next(rows).source)
            stream.assert_called_once_with(endpoint, {41}, stop, "Clash Verge · Mihomo")
            stop.set()
            self.assertEqual(list(rows), [])
            self.assertEqual(list(traffic.samples(stop)), [])
            discover.assert_called_once()
