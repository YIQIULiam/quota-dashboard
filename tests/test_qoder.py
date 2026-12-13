"""Synthetic quota and SDK frames. No CLI, local accounts or network requests."""

import io
import json
import subprocess
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from providers import Reading, Source
from providers import qoder


def response(name, data):
    payload = {"request_id": name, "subtype": "success", "response": data}
    return json.dumps({"type": "control_response", "response": payload}).encode() + b"\n"


class QoderUsageTests(unittest.TestCase):
    def test_precise_plan_counts_and_expiry(self):
        result = qoder._parse({
            "userQuota": {"total": 120, "used": 7, "remaining": 113, "unit": "credits", "percentage": 6},
            "totalUsagePercentage": 6, "expiresAt": 4102444800000,
        })
        self.assertEqual((result.used, result.total, result.unit), (7, 120, "Credits"))
        self.assertAlmostEqual(result.remaining_pct, 113 / 120 * 100)
        self.assertEqual((result.label, result.reset_at, result.expires), ("套餐", 4102444800, True))

    def test_separate_buckets_do_not_share_end_dates(self):
        result = qoder._parse({
            "userQuota": {"total": 500, "remaining": 80},
            "addOnQuota": {"total": 200, "used": 180},
            "orgResourcePackage": {"cap": 900, "remaining": 450, "available": True},
            "expiresAt": 4102444800000,
        })
        self.assertEqual([(w.group, w.remaining_pct) for w in result.windows],
                         [("套餐", 16), ("加购", 10), ("组织", 50)])
        self.assertEqual(result.label, "加购")
        self.assertTrue(result.windows[0].expires)
        for window in result.windows[1:]:
            self.assertIsNone(window.reset_at)
            self.assertFalse(window.expires)

    def test_percentage_and_balance_only(self):
        for n in (0, 55.5, 100):
            result = qoder._parse({"totalUsagePercentage": n})
            self.assertEqual(result.used_pct, n)
            self.assertEqual(result.label, "账户总额")
            self.assertIsNone(result.total)
        result = qoder._parse({"userQuota": {"remaining": 0}})
        self.assertIsNone(result.used_pct)
        self.assertEqual(result.remaining, 0)

    def test_no_fabricated_usage_or_session_fallback(self):
        for data in (
            {}, {"session": {"total_credits": 4}}, {"totalUsagePercentage": False},
            {"userQuota": {"total": 0, "used": 0}},
            {"userQuota": {"total": 100, "used": 10, "remaining": 80}},
            {"userQuota": {"total": 100, "remaining": 101}},
            {"addOnQuota": {"remaining": float("inf")}},
            {"orgResourcePackage": {"cap": 999, "remaining": 999, "available": False}},
        ):
            with self.subTest(data=data), self.assertRaises(ValueError):
                qoder._parse(data)

    def test_expired_plan_does_not_mask_live_add_on(self):
        data = {"expiresAt": 946684800000, "totalUsagePercentage": 32, "userQuota": {"percentage": 40}}
        with self.assertRaisesRegex(ValueError, "到期"):
            qoder._parse(data)
        data["addOnQuota"] = {"total": 80, "remaining": 50}
        self.assertEqual(qoder._parse(data).label, "加购")


class QoderProtocolTests(unittest.TestCase):
    def setUp(self):
        self.exe = Path("qodercli.exe")
        self.addCleanup(qoder._verify.cache_clear)

    def test_signed_cli_only_queries_account_without_opening_a_session(self):
        startup = {"daemon_protocol_version": 2, "capabilities": ["multi_session_v2", "daemon_queries_v1"]}
        frames = (response("initialize", startup) + b'{"type":"keep_alive"}\n'
                  + response("get_usage_info", {"usage": {"userQuota": {"used": 4, "total": 20}}}))
        proc = MagicMock()
        proc.stdout = io.BytesIO(frames)
        proc.poll.return_value = None
        with patch.object(qoder, "_executable", return_value=self.exe), \
                patch.object(qoder, "_identity", return_value=(1, 2, 3)), \
                patch.object(qoder, "_verify") as verify, patch.object(subprocess, "Popen") as spawn:
            spawn.return_value.__enter__.return_value = proc
            result = qoder.fetch(Source("qoder"))
        self.assertEqual(result.remaining_pct, 80)
        verify.assert_called_once_with(self.exe, (1, 2, 3))
        self.assertEqual(spawn.call_args.args[0], ["qodercli.exe", "--sdk"])
        self.assertFalse(spawn.call_args.kwargs["shell"])
        self.assertEqual(spawn.call_args.kwargs["stderr"], subprocess.DEVNULL)
        sent = [json.loads(c.args[0]) for c in proc.stdin.write.call_args_list]
        self.assertTrue(all(m["type"] == "control_request" for m in sent))
        self.assertEqual([m["request"]["type"] for m in sent],
                         ["daemon.initialize", "daemon.get_usage_info", "daemon.shutdown"])
        self.assertEqual(sent[0]["request"]["auth"], {"type": "qodercli"})

    def test_failed_verification_or_changing_binary_never_starts(self):
        with patch.object(subprocess, "Popen") as spawn, \
                patch.object(qoder, "_identity", return_value=(1, 2, 3)) as info, \
                patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 1)):
            with self.assertRaisesRegex(ValueError, "签名"):
                qoder._query(self.exe)
            info.side_effect = [(1, 2, 3), (3, 2, 1)]
            with patch.object(qoder, "_verify"), self.assertRaisesRegex(ValueError, "更换"):
                qoder._query(self.exe)
            self.assertEqual(spawn.call_count, 0)

    def test_reject_unrelated_and_malformed_replies_without_echo(self):
        for raw in [b"fake_private", b"[]", response("wrong", {"secret": "fake_private"}),
                    b'{"type":"control_response","response":{"request_id":"x","subtype":"error",'
                    b'"error":"fake_private"}}', b"x" * (qoder._FRAME_LIMIT + 1)]:
            proc = MagicMock(stdout=io.BytesIO(raw))
            with self.assertRaises(ValueError) as err:
                qoder._response(proc, "x")
            self.assertNotIn("fake_private", str(err.exception))

    def test_old_protocol_stops_before_usage_request(self):
        proc = MagicMock(stdout=io.BytesIO(response("initialize", {"daemon_protocol_version": 1})))
        with self.assertRaisesRegex(ValueError, "更新"):
            qoder._read_usage(proc)
        self.assertEqual(proc.stdin.write.call_count, 1)

    def test_silent_cli_times_out_and_stops(self):
        proc = MagicMock()
        killed = threading.Event()
        proc.kill.side_effect = killed.set
        proc.stdout.readline.side_effect = lambda limit: b"" if killed.wait(1) else b"unexpected"
        with patch.object(qoder, "_identity", return_value=(1, 2, 3)), \
                patch.object(qoder, "_verify"), patch.object(qoder, "_TIMEOUT", 0.01), \
                patch.object(subprocess, "Popen") as spawn:
            spawn.return_value.__enter__.return_value = proc
            with self.assertRaisesRegex(ValueError, "超时"):
                qoder._query(self.exe)
        self.assertTrue(killed.is_set())

    def test_relative_or_remote_executable_is_rejected(self):
        for path in ("qodercli.exe", r"\\server\share\qodercli.exe", r"C:\bin\qodercli.cmd"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                qoder._executable(path)

    def test_custom_file_and_api_keep_shared_contract(self):
        with patch.object(qoder, "fetch_json", return_value=Reading(25)) as adapter, \
                patch.object(qoder, "_query") as query:
            for mode in ("file", "api"):
                self.assertEqual(qoder.fetch(Source(mode)), Reading(25))
            self.assertEqual(adapter.call_count, 2)
            query.assert_not_called()
