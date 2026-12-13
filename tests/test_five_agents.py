"""Five-provider upgrade, capsule and small-screen behavior using synthetic readings."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QEvent, QPoint, QRect, Qt
from PySide6.QtGui import QHelpEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import config
from providers import Reading, Source, fetch
from providers.base import most_constrained
from ui.cards import Entry, summary
from ui.dashboard import Dashboard, GAP, MINI, MINI_STEP


class MigrationTests(unittest.TestCase):
    def test_three_agent_config_keeps_user_preferences_and_defaults_to_real_sources(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = {"minutes": 18, "show_system_status": False, "sources": {
                "antigravity": {"mode": "mock"},
                "codex": {"mode": "codex", "path": "custom-sessions"},
                "workbuddy": {"mode": "file", "path": "example.json"},
            }}
            file = root / "settings.json"
            file.write_text(json.dumps(settings), encoding="utf8")
            before = file.read_bytes()
            prefs, warning = config.load(root)
            self.assertEqual(warning, "")
            self.assertEqual(file.read_bytes(), before)
            self.assertEqual((prefs.minutes, prefs.show_system_status), (18, False))
            self.assertEqual(list(prefs.sources), list(config.NAMES))
            self.assertEqual(prefs.sources["codex"].path, "custom-sessions")
            self.assertEqual(prefs.sources["antigravity"].mode, "mock")
            for agent in ("opencode", "qoder"):
                self.assertEqual(prefs.sources[agent], Source(agent))
            config.save(prefs, root)
            self.assertEqual(config.load(root), (prefs, ""))

    def test_activity_does_not_look_like_a_quota_or_zero_percent(self):
        for value in (0, 12486):
            reading = Reading(None, used=value, unit="tokens", label="今日输入与输出")
            entry = Entry("opencode", reading)
            self.assertIsNone(entry.pct)
            self.assertNotIn("%", entry.describe("opencode"))
            self.assertIn(f"{value:,} tokens", summary(entry))
            self.assertIn("用量", summary(entry))

    def test_json_sources_available_for_both_new_agents(self):
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "sample.json"
            file.write_text('{"remaining_pct": 8}', encoding="utf-8")
            for name in ("opencode", "qoder"):
                self.assertEqual(fetch(name, Source("file", path=str(file))).remaining_pct, 8)


class FiveAgentWidgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.w = Dashboard()
        self.addCleanup(self.w.deleteLater)
        self.w.entries = {k: Entry("mock", fetch(k, Source())) for k in config.NAMES}

    def test_capsule_and_paired_row(self):
        w = self.w
        self.assertEqual(w.size(), MINI)
        self.assertEqual(MINI.height(), 34)
        with patch("ui.dashboard.QToolTip") as tip:
            for i, name in enumerate(config.NAMES.values()):
                point = QPoint(8 + i * MINI_STEP + MINI_STEP // 2, 16)
                self.assertTrue(w.rect().contains(point))
                w.event(QHelpEvent(QEvent.ToolTip, point, w.mapToGlobal(point)))
                self.assertIn(name, tip.showText.call_args.args[1])
        w.set_expanded(True, animate=False)
        a, b = w._rects["opencode"], w._rects["qoder"]
        self.assertEqual(a.top(), b.top())
        self.assertEqual(a.width() + b.width() + GAP, w._rects["workbuddy"].width())
        self.assertFalse(a.intersects(b))
        self.assertEqual(w._status_rect.left(), a.left())
        self.assertEqual(w._status_rect.right(), b.right())

    def test_multi_window_and_short_screen_keep_footer_and_hit_testing(self):
        w = self.w
        reading = most_constrained([Reading(value, period=key)
                                    for key, value in (("5h", 30), ("week", 90), ("month", 10))])
        w.entries = {**w.entries, "opencode": Entry("api", reading)}
        with patch("ui.dashboard.QGuiApplication.screenAt") as screen:
            screen.return_value.availableGeometry.return_value = QRect(0, 0, 900, 480)
            w.set_expanded(True, animate=False)
            self.assertEqual(w.entries["opencode"].pct, 10)
            self.assertEqual(w._rects["opencode"].width(), w._status_rect.width())
            self.assertLessEqual(w.height(), 480)
            self.assertGreater(w._max_scroll, 0)
            self.assertTrue(w.rect().contains(w.hide_button.geometry()))
            QTest.keyClick(w, Qt.Key_PageDown)
            self.assertGreater(w._scroll, 0)
            w._scroll_by(9999)
            pt = w._rects["qoder"].center() - QPoint(0, w._scroll)
            self.assertTrue(w._content.contains(pt))
            with patch("ui.dashboard.QToolTip") as tip:
                w.event(QHelpEvent(QEvent.ToolTip, pt, w.mapToGlobal(pt)))
                self.assertIn("Qoder", tip.showText.call_args.args[1])
