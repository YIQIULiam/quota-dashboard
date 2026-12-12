"""End-to-end settings behavior using isolated registry and filesystem stubs."""
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch, call

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import config
import startup
from monitor import Monitor
from providers import Reading, Source
from providers.base import parse_json
from providers import balance_cache
from ui.cards import Entry
from ui.settings import Settings


class SnapshotTests(unittest.TestCase):
    def test_remaining_only_contract(self):
        self.assertEqual(parse_json(b'{"remaining":0}').remaining, 0)
        for invalid in (b'{"remaining":-1}', b'{"remaining":null}', b'{"remaining":true}',
                        b'{"remaining":1, "used_pct":66}'):
            with self.assertRaises(ValueError):
                parse_json(invalid)

    @unittest.skipUnless(sys.platform == "win32", "Windows DPAPI")
    def test_encrypted_per_account_snapshot_and_expiry(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp, "tmp.snapshot")
            with patch.object(balance_cache, "FILE", cache):
                reading = Reading(None, remaining=720, unit="积分", captured_at=time.time(), label="账户余额")
                balance_cache.store("first-test-id", reading)
                self.assertNotIn(b"first-test-id", cache.read_bytes())
                self.assertIsNone(balance_cache.load("other"))
                self.assertIsNone(balance_cache.load(None))
                result = balance_cache.load("first-test-id")
                self.assertEqual(result.remaining, 720)
                self.assertTrue(result.cached)
                self.assertIn("快照", Entry("workbuddy", result).describe("workbuddy"))
                with patch("providers.balance_cache.time.time", return_value=reading.captured_at + 86401):
                    self.assertIsNone(balance_cache.load("first-test-id"))
                cache.write_bytes(b"malformed")
                self.assertIsNone(balance_cache.load("first-test-id"))

    @unittest.skipUnless(sys.platform == "win32", "Windows DPAPI")
    def test_workbuddy_connection_and_credentials_are_private(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = config.Preferences()
            p.sources["workbuddy"] = Source("workbuddy", url="https://example.com/balance", key="secret-test")
            root = Path(tmp)
            config.save(p, root)
            self.assertEqual(config.load(root), (p, ""))
            self.assertNotIn("secret-test", (root / "settings.json").read_text())
            self.assertNotIn("example.com", (root / "settings.json").read_text())


class ToggleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.prefs = config.Preferences()
        with patch.object(startup, "is_enabled", return_value=False):
            self.dialog = Settings(self.prefs)
        self.addCleanup(self.dialog.deleteLater)
        self.addCleanup(self.dialog.hide)

    @patch.object(startup, "set_enabled")
    def test_cancel_writes_nothing(self, set_enabled):
        self.dialog.startup_switch.click()
        self.dialog.reject()
        set_enabled.assert_not_called()

    @patch.object(config, "save")
    @patch.object(startup, "set_enabled")
    def test_switch_on_save(self, set_enabled, save):
        self.dialog.show()
        QTest.mouseClick(self.dialog.startup_switch, Qt.LeftButton)
        QTest.qWait(180)
        set_enabled.assert_not_called()
        self.dialog.apply()
        set_enabled.assert_called_once_with(True)
        save.assert_called_once()

    @patch.object(config, "save", side_effect=OSError)
    @patch.object(startup, "set_enabled")
    def test_rollback_if_preferences_fail(self, set_enabled, save):
        self.dialog.startup_switch.click()
        self.dialog.apply()
        self.assertEqual(set_enabled.call_args_list, [call(True), call(False)])
        self.assertTrue(self.dialog.error.text())

    def test_watcher_avoids_duplicate_api_calls(self):
        m = Monitor(self.prefs)
        self.addCleanup(m.close)
        self.assertTrue(m._watch.isActive())
        self.prefs.sources["workbuddy"] = Source("workbuddy", url="https://example.com/test")
        m.configure(self.prefs)
        self.assertFalse(m._watch.isActive())
