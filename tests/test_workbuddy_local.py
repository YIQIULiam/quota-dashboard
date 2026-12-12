"""Offline tests for WorkBuddy UIA data, without opening or controlling a client."""

import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from providers import Source, fetch, Reading
from providers import workbuddy as wb

TEXT, BUTTON = 50020, 50000


class WorkBuddyTests(unittest.TestCase):
    def setUp(self):
        # Synthetic balances must never read or overwrite the operator's snapshot.
        patcher = patch.object(wb.balance_cache, "account", return_value=None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_real_panel_layout_and_placeholders(self):
        def panel(value):
            return [(TEXT, s) for s in (
                "体验版", "-", value, "总剩余积分", "套餐基础积分", "0",
                "平台奖励积分", "0", "购买积分", "0",
            )]

        self.assertEqual(wb._balance(panel("1,205.32")), 1205.32)
        self.assertEqual(wb._balance(panel("0")), 0)
        for value in ["", "--", "-", "获取失败", "10,00", "1.25万", "48%", "0 / 100"]:
            with self.subTest(value=value):
                self.assertIsNone(wb._balance(panel(value)))

    def test_menu_button_requires_exact_label(self):
        for label in ("积分余额 刷新 786.5", "积分余额：786.5 积分", "积分余额 786.5"):
            self.assertEqual(wb._balance([(BUTTON, label)]), 786.5)
        for label in ("积分余额 刷新 获取失败", "获取失败", "购买积分 100", "积分余额 2020-01"):
            self.assertIsNone(wb._balance([(BUTTON, label)]))
        self.assertIsNone(wb._balance([(TEXT, "积分余额 120")]))

    def test_diagnostic_is_recent_and_scoped_to_personal_usage(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "logs", "daemon.log")
            path.parent.mkdir()
            self.assertFalse(wb._recent_unauthorized(tmp))
            stamp = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
            line = '{"timestamp":"' + stamp + '","message":"getPersonalUsage httpStatus=401"}\n'
            path.write_text(line, encoding="utf-8")
            self.assertTrue(wb._recent_unauthorized(tmp))
            path.write_text(line + '{"message":"[DaemonRPC] end auth.getAccountUsage elapsedMs=204"}\n')
            self.assertFalse(wb._recent_unauthorized(tmp))
            path.write_text(line, encoding="utf-8")
            account = Path(tmp, "storage", "skeleton", "account-snapshot.json")
            account.parent.mkdir(parents=True)
            account.write_text("{}")
            import os
            future = datetime.now().timestamp() + 2
            os.utime(account, (future, future))
            self.assertFalse(wb._recent_unauthorized(tmp))
            account.unlink()
            for bad in (line.replace(stamp, "2020-01-01T00:00:00Z"),
                        line.replace("getPersonalUsage", "anotherMethod"),
                        line + line.replace("401", "200")):
                path.write_text(bad, encoding="utf-8")
                self.assertFalse(wb._recent_unauthorized(tmp))

    @unittest.skipUnless(wb.os.name == "nt", "Windows UI Automation")
    @patch.object(wb, "_windows", return_value=[100])
    @patch.object(wb, "_text_nodes")
    @patch.object(wb, "_recent_unauthorized", return_value=True)
    def test_success_precedes_previous_errors_and_does_not_invent_a_total(self, auth, text, windows):
        text.return_value = [(TEXT, "10"), (TEXT, "总剩余积分")]
        item = fetch("workbuddy", Source(mode="workbuddy"))
        self.assertEqual((item.remaining, item.unit, item.label), (10, "积分", "账户余额"))
        self.assertIsNone(item.used_pct)
        self.assertIsNone(item.total)
        self.assertIsNone(item.reset_at)
        auth.assert_not_called()
        text.return_value = [(TEXT, "--"), (TEXT, "总剩余积分")]
        with self.assertRaisesRegex(ValueError, "401"):
            fetch("workbuddy", Source(mode="workbuddy"))
        auth.return_value = False
        with self.assertRaisesRegex(ValueError, "刷新积分"):
            fetch("workbuddy", Source(mode="workbuddy"))
        text.return_value = []
        with self.assertRaisesRegex(ValueError, "套餐与积分"):
            fetch("workbuddy", Source(mode="workbuddy"))
        windows.return_value = []
        with self.assertRaisesRegex(ValueError, "桌面窗口"):
            fetch("workbuddy", Source(mode="workbuddy"))

    @patch.object(wb, "_read_local")
    @patch.object(wb, "fetch_json")
    def test_prioritize_api_and_fallback_when_unavailable(self, request, local):
        src = Source("workbuddy", url="https://example.org/account", key="unit-test")
        request.return_value = Reading(None, remaining=520)
        self.assertEqual(fetch("workbuddy", src).remaining, 520)
        local.assert_not_called()
        self.assertEqual(request.call_args.args[0].mode, "api")
        request.side_effect = ValueError("HTTP 401")
        local.return_value = Reading(None, remaining=300, unit="积分", label="账户余额")
        result = fetch("workbuddy", src)
        self.assertEqual(result.remaining, 300)
        self.assertIn("回退", result.label)
        self.assertNotIn("unit-test", result.label)
        self.assertIsNone(wb.observe_page(src, None))

    def test_breakdown_only_if_reconciled(self):
        nodes = [(TEXT, x) for x in ("375", "总剩余积分", "套餐基础积分", "300", "平台奖励积分",
                                    "75", "购买积分", "0", "积分明细", "套餐基础积分", "已使用 0/300")]
        self.assertIn("奖励 75", wb._breakdown(nodes, 375))
        self.assertEqual(wb._breakdown(nodes, 376), "账户余额")

    @patch.object(wb, "_windows", return_value=[1])
    @patch.object(wb, "_text_nodes", return_value=[])
    @patch.object(wb, "_recent_unauthorized", return_value=False)
    def test_hidden_window_uses_only_valid_cache(self, status, nodes, windows):
        item = Reading(None, remaining=85, cached=True)
        with patch.object(wb.balance_cache, "load", return_value=item):
            self.assertIs(wb.fetch(Source("workbuddy")), item)
            status.return_value = True
            with self.assertRaisesRegex(ValueError, "401"):
                wb.fetch(Source("workbuddy"))
            status.return_value = False
            nodes.return_value = [(TEXT, "--"), (TEXT, "总剩余积分")]
            with self.assertRaisesRegex(ValueError, "刷新积分"):
                wb.fetch(Source("workbuddy"))

    def test_json_adapter_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "usage.json")
            path.write_text('{"used":75,"total":100}', encoding="utf-8")
            item = fetch("workbuddy", Source(mode="file", path=str(path)))
            self.assertEqual(item.used_pct, 75)
