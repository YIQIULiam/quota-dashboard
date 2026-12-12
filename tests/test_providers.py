"""Provider tests use only temporary files, a loopback server and mocked TLS."""

import json
import os
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

from providers import Reading, Source, default_codex_path, fetch, validate_url
from providers.base import parse_json, parse_reset


class ContractTests(unittest.TestCase):
    def test_mock_is_stable_distinct_and_does_not_make_requests(self):
        for agent, pct in (("antigravity", 36), ("codex", 76), ("workbuddy", 93)):
            first = fetch(agent, Source())
            self.assertEqual(first.used_pct, pct)
            self.assertGreater(first.reset_at, time.time())
            self.assertEqual(first, fetch(agent, Source()))

    def test_mock_windows_match_live_metadata_and_select_most_constrained(self):
        for agent, groups in (("antigravity", ["Gemini", "Claude & GPT"]), ("codex", [""])):
            item = fetch(agent, Source())
            self.assertEqual({(w.group, w.period) for w in item.windows},
                             {(g, p) for g in groups for p in ("week", "5h")})
            self.assertEqual(item.remaining_pct, min(w.remaining_pct for w in item.windows))
            self.assertTrue(all(w.reset_at > time.time() for w in item.windows))

    def test_remaining_percent_exact_edges_and_balance_only(self):
        for used, remaining in ((0, 100), (70, 30), (90, 10), (100, 0)):
            self.assertEqual(Reading(used).remaining_pct, remaining)
            self.assertEqual(parse_json(json.dumps({"remaining_pct": remaining}).encode()).remaining_pct,
                             remaining)
        self.assertIsNone(parse_json(b'{"remaining":250}').remaining_pct)
        self.assertEqual(Reading(10, group="Gemini", period="week"), Reading(10))
        self.assertEqual(Reading(90.00000000000001).remaining_pct, 10)
        self.assertEqual(Reading(69.99999999999999).remaining_pct, 30)

    def test_all_file_adapters_and_reset_time(self):
        with tempfile.TemporaryDirectory() as root:
            file = Path(root) / "quota.json"
            obj = {"used": 1, "total": 4, "label": "每日", "unit": "次",
                   "reset_at": "2026-01-01T08:00:00+08:00"}
            file.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8-sig")
            source = Source("file", str(file))
            for agent in ("antigravity", "codex", "workbuddy"):
                self.assertEqual(fetch(agent, source), Reading(25, 1767225600, 1, 4, "每日", "次"))
            self.assertEqual(parse_reset("2026-01-01T00:00:00Z"), 1767225600)
            file.unlink()
            with self.assertRaises(ValueError):
                fetch("codex", source)

    def test_allow_zero_full_and_remaining(self):
        self.assertEqual(parse_json(b'{"used_pct":0}'), Reading(0))
        self.assertEqual(parse_json(b'{"remaining_pct":0}'), Reading(100))
        self.assertEqual(parse_json(b'{"remaining_pct":97.5}'), Reading(2.5))

    def test_malformed_input_safely_rejected(self):
        bad_inputs = [
            b'no json', b'\xff', b'[]', b'{}', b'{"used":1}', b'{"used":1,"total":0}',
            b'{"used":4,"total":3}', b'{"remaining_pct":-1}', b'{"used_pct":101}',
            b'{"used_pct":"100"}', b'{"used_pct":true}', b'{"used_pct":NaN}',
            b'{"used_pct":Infinity}', b'{"used_pct":12,"remaining_pct":12}',
            b'{"used_pct":12,"reset_at":"2026-12-12T10:00"}',
            b'{"used_pct":1,"reset_at":1767225600000}', b'{"used_pct":1,"label":"a\\nb"}',
            b'{"used_pct":1}' + b' ' * 262144,
        ]
        for i, bad in enumerate(bad_inputs):
            with self.subTest(i=i), self.assertRaises(ValueError):
                parse_json(bad)
        with self.assertRaises(ValueError):
            fetch("other", Source())
        with self.assertRaises(ValueError):
            fetch("workbuddy", Source("codex"))


class ApiTests(unittest.TestCase):
    def test_url_policy_and_no_secret_in_errors(self):
        validate_url("https://example.org:8443/quota", "ok")
        validate_url("http://[::1]:8080/quota")
        validate_url("http://localhost:8080/quota")
        for url, key in (
            ("https://example.org", "private\r\nX: bogus"),
            ("http://127.0.0.1", "private"),
            ("http://example.org", ""),
            ("https://example.org:65537", ""),
            ("https://private@host", ""),
            ("https://[::1]evil.com", ""),
            ("https://example.org\\@host", ""),
            ("file:///tmp/private", ""), ("", ""),
        ):
            with self.assertRaises(ValueError) as err:
                validate_url(url, key)
            self.assertNotIn("private", str(err.exception))
        self.assertNotIn("private", repr(Source("api", url="https://private", key="private")))

    def test_local_api_no_redirects(self):
        paths = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                paths.append(self.path)
                if self.path == "/redirect":
                    self.send_response(302)
                    self.send_header("Location", "/another")
                    self.end_headers()
                else:
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b'{"used_pct":79.5}')

            def log_message(self, *args):
                pass

        with HTTPServer(("127.0.0.1", 0), Handler) as server:
            worker = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
            worker.start()
            try:
                url = f"http://127.0.0.1:{server.server_port}"
                result = fetch("workbuddy", Source("api", url=url + "/quota?agent=wb"))
                self.assertEqual(result, Reading(79.5))
                with self.assertRaisesRegex(ValueError, "302"):
                    fetch("workbuddy", Source("api", url=url + "/redirect"))
                self.assertEqual(paths, ["/quota?agent=wb", "/redirect"])
            finally:
                server.shutdown()
                worker.join()

    @patch("http.client.HTTPSConnection")
    def test_tls_bearer_and_redacted_failure(self, connect):
        client = connect.return_value
        response = client.getresponse.return_value.__enter__.return_value
        response.status = 200
        response.read1.side_effect = [b'{"used_pct":50}', b""]
        source = Source("api", url="https://example.org/quota", key="private")
        self.assertEqual(fetch("antigravity", source), Reading(50))
        self.assertEqual(client.request.call_args.kwargs["headers"]["Authorization"], "Bearer private")
        client.request.side_effect = OSError("private")
        with self.assertRaises(ValueError) as err:
            fetch("antigravity", source)
        self.assertNotIn("private", str(err.exception))
        self.assertTrue(client.close.called)


class CodexTests(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.home = Path(home.name)
        self.root = self.home / "sessions"
        self.day = self.root / "2026" / "01" / "01"
        self.day.mkdir(parents=True)
        self.log = self.day / "rollout-test.jsonl"
        self.now = int(time.time())
        self.source = Source("codex", str(self.root))

    def event(self, p=34, s=72, age=10, limit_id="codex", expired=False):
        def window(pct, minutes):
            return None if pct is None else {
                "used_percent": pct, "window_minutes": minutes,
                "resets_at": self.now - 1 if expired else self.now + minutes * 60,
            }
        limits = {"limit_id": limit_id, "primary": window(p, 300), "secondary": window(s, 10080)}
        return json.dumps({"type": "event_msg", "timestamp": self.now - age,
                           "payload": {"type": "token_count", "rate_limits": limits}}) + "\n"

    def test_auto_discovery_selects_most_used_window_from_latest_event(self):
        self.log.write_text(self.event(99, 18, age=1200) + self.event() +
                            self.event(95, 2, limit_id="other") + '{"unfinished":')
        with patch.dict(os.environ, CODEX_HOME=str(self.home)):
            self.assertEqual(Path(default_codex_path()), self.root)
            expected = Reading(72, self.now + 604800, label="7 天")
            self.assertEqual(fetch("codex", Source("codex")), expected)
            self.assertEqual(fetch("codex", Source("codex", str(self.log))), expected)
            item = fetch("codex", self.source)
            self.assertEqual([(w.period, w.remaining_pct) for w in item.windows], [("5h", 66), ("week", 28)])
            self.assertEqual(item.period, "week")

    def test_weekly_only_primary_keeps_one_window_and_no_invented_five_hour_value(self):
        event = json.loads(self.event(55, None))
        event["payload"]["rate_limits"]["primary"]["window_minutes"] = 10080
        self.log.write_text(json.dumps(event))
        item = fetch("codex", self.source)
        self.assertEqual([(w.period, w.remaining_pct) for w in item.windows], [("week", 45)])
        self.assertEqual((item.group, item.period), ("", "week"))

    def test_unknown_period_is_not_inferred_from_slot(self):
        event = json.loads(self.event(36, 44))
        limits = event["payload"]["rate_limits"]
        limits["primary"].pop("window_minutes")
        limits["secondary"]["window_minutes"] = 300
        self.log.write_text(json.dumps(event))
        item = fetch("codex", self.source)
        self.assertEqual([(w.period, w.remaining_pct) for w in item.windows], [("", 64), ("5h", 56)])

    def test_snapshot_time_beats_mtime_and_stale_is_labelled(self):
        self.log.write_text(self.event(80.25, None, age=1000, limit_id=None))
        (self.day / "rollout-later.jsonl").write_text(self.event(20, 7, age=1500))
        self.assertEqual(fetch("codex", self.source),
                         Reading(80.25, self.now + 18000, label="5 小时 · 快照", cached=True))

    def test_expired_window_is_not_presented_as_live(self):
        event = json.loads(self.event(93, 50))
        event["payload"]["rate_limits"]["primary"]["resets_at"] = self.now - 200
        self.log.write_text(json.dumps(event))
        self.assertEqual(fetch("codex", self.source).used_pct, 50)
        self.log.write_text(self.event() + self.event(expired=True))
        with self.assertRaisesRegex(ValueError, "过期"):
            fetch("codex", self.source)

    def test_no_quota_from_token_totals_or_session_text(self):
        self.log.write_text('{"type":"event_msg","payload":{"type":"token_count","info":{"total_tokens":420}}}\n'
                            '{"type":"response_item","payload":{"type":"token_count","rate_limits":"private"}}')
        with self.assertRaises(ValueError) as err:
            fetch("codex", self.source)
        self.assertNotIn("private", str(err.exception))


if __name__ == "__main__":
    unittest.main()
