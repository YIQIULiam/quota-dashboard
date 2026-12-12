"""Offline tests for the OpenAI HEAD probe. No API credentials or requests."""

import http.client
import ssl
import sys
import unittest
from unittest.mock import call, patch

from system_status import connectivity as probe


class ProxyTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "win32", "Windows registry")
    def test_registry_respects_disabled_and_manual_proxy_but_does_not_bypass_pac(self):
        import winreg

        settings = {"ProxyEnable": 1, "ProxyServer": "127.0.0.1:8123", "ProxyOverride": "<local>"}

        def value(_key, name):
            if name not in settings:
                raise FileNotFoundError
            return settings[name], None

        with patch.object(winreg, "OpenKey"), patch.object(winreg, "QueryValueEx", side_effect=value):
            self.assertEqual(probe._system_proxy(), ("127.0.0.1", 8123))
            settings["ProxyEnable"] = 0
            self.assertIsNone(probe._system_proxy())
            settings["AutoConfigURL"] = "https://proxy.example/pac"
            with self.assertRaises(ValueError):
                probe._system_proxy()

    def test_shared_proxy_and_explicit_https_route(self):
        self.assertEqual(probe._proxy_address("127.0.0.1:7890", "<local>"), ("127.0.0.1", 7890))
        settings = "http=other:80;https=http://[::1]:8080;"
        self.assertEqual(probe._proxy_address(settings, ""), ("::1", 8080))
        self.assertIsNone(probe._proxy_address("http=other:8080", ""))

    def test_windows_bypass_exceptions(self):
        for rule in ("<local>;*.OpenAI.com;", "api.openai.com:443", "api.openai.com"):
            self.assertIsNone(probe._proxy_address("localhost:7890", rule))

    def test_unsupported_proxy_never_falls_back_to_direct(self):
        for address in ("", "socks=localhost:1000", "socks5=localhost:1000", "ftp://example.org", "proxy:70000",
                        "http://name:pass@proxy", "https=socks5://localhost:8080"):
            with self.subTest(address=address), self.assertRaises(ValueError):
                probe._proxy_address(address, "")


class ProbeTests(unittest.TestCase):
    def setUp(self):
        self.route = self.enterContext(patch.object(probe, "_system_proxy", return_value=("localhost", 8123)))
        self.factory = self.enterContext(patch.object(http.client, "HTTPSConnection"))
        self.conn = self.factory.return_value
        self.response = self.conn.getresponse.return_value.__enter__.return_value
        self.response.status = 401
        self.response.getheader.return_value = None
        self.response.headers.get_content_type.return_value = "application/json"

    def test_measure_only_request_after_tunnel_and_tls(self):
        order = []
        self.conn.connect.side_effect = lambda: order.append("connected")
        self.conn.request.side_effect = lambda *a, **kw: order.append("requested")
        clock = iter((10.0, 10.1234))

        def tick():
            order.append("clock")
            return next(clock)

        with patch.object(probe, "perf_counter", side_effect=tick):
            self.assertEqual(probe.measure_latency(), 123)
        self.assertEqual(order, ["connected", "clock", "requested", "clock"])
        self.assertEqual(self.factory.call_args.args, ("localhost", 8123))
        tls = self.factory.call_args.kwargs["context"]
        self.assertEqual(tls.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(tls.check_hostname)
        self.assertGreater(self.factory.call_args.kwargs["timeout"], 0)
        self.assertEqual(self.conn.method_calls[:3], [
            call.set_tunnel("api.openai.com", 443), call.connect(),
            call.request("HEAD", "/v1/models", headers={"Accept": "application/json", "Connection": "close"}),
        ])
        self.conn.close.assert_called_once()

    def test_no_proxy_direct_and_unauthenticated_status_codes(self):
        self.route.return_value = None
        for status in (200, 204, 401, 404, 405):
            self.response.status = status
            self.assertIsInstance(probe.measure_latency(), int)
        self.assertEqual(self.factory.call_args.args, ("api.openai.com", 443))
        self.conn.set_tunnel.assert_not_called()

    def test_do_not_follow_redirects_or_treat_proxy_errors_as_success(self):
        for status in (301, 302, 307, 403, 407, 502, 503, 504):
            self.response.status = status
            with self.subTest(status=status):
                self.assertIsNone(probe.measure_latency())
        self.assertEqual(self.conn.request.call_count, 8)
        self.response.status = 200
        self.response.headers.get_content_type.return_value = "text/html"
        self.assertIsNone(probe.measure_latency())

    def test_network_and_tls_failures_close_without_retry(self):
        for method, error in [
            ("connect", TimeoutError()), ("connect", ssl.SSLCertVerificationError()),
            ("connect", OSError()), ("request", ConnectionError()),
            ("getresponse", http.client.BadStatusLine("invalid")),
        ]:
            self.factory.reset_mock()
            operation = getattr(self.conn, method)
            operation.side_effect = error
            self.assertIsNone(probe.measure_latency())
            operation.side_effect = None
            self.factory.assert_called_once()
            self.conn.close.assert_called_once()

    def test_invalid_system_settings_skip_network(self):
        self.route.side_effect = ValueError("unsupported")
        self.assertIsNone(probe.measure_latency())
        self.factory.assert_not_called()
