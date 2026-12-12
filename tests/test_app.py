"""Smoke tests for real Qt widgets, isolated from user settings and data."""

import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QPoint, QRect, QSize, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import config
from config import NAMES, Preferences
from monitor import Monitor
from providers import Reading, Source, fetch
from ui.art import AMBER, GREEN, RED, usage_colors
from providers.base import most_constrained
from ui.cards import Entry, balance, countdown, percentage
from ui.dashboard import Dashboard, GUTTER, MINI
from ui.settings import Settings


class PersistenceTests(unittest.TestCase):
    def test_source_repr_omits_paths_urls_and_credentials(self):
        value = Source("api", path="private-folder", url="https://example.org/test", key="test-value")
        self.assertEqual(repr(value), "Source(mode='api')")

    def test_defaults_position_and_file(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            prefs, warning = config.load(root)
            self.assertEqual((prefs.minutes, warning), (5, ""))
            self.assertEqual({a: s.mode for a, s in prefs.sources.items()}, {a: a for a in NAMES})
            prefs.sources["codex"] = Source("codex")
            prefs.sources["workbuddy"] = Source("file", "work.json")
            config.save(prefs, root)
            config.save_position(-420, 194, root)
            self.assertEqual(config.load_position(root), (-420, 194))
            self.assertEqual(config.load(root), (prefs, ""))

    @unittest.skipUnless(sys.platform == "win32", "Windows DPAPI")
    def test_api_encrypted_and_tampering_does_not_enable_demo(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            prefs = Preferences(15)
            src = Source("api", url="https://example.org/usage", key="test-credential")
            prefs.sources["antigravity"] = src
            config.save(prefs, root)
            file = root / "settings.json"
            raw = file.read_text(encoding="utf-8")
            self.assertNotIn(src.key, raw)
            self.assertNotIn(src.url, raw)
            self.assertEqual(config.load(root), (prefs, ""))
            doc = json.loads(raw)
            doc["sources"]["antigravity"]["connection"] = "broken"
            file.write_text(json.dumps(doc), encoding="utf-8")
            after, warning = config.load(root)
            self.assertIn("Antigravity", warning)
            self.assertEqual(after.sources["antigravity"], Source("api"))

    def test_quota_boundaries_and_reset(self):
        for value, band in ((0, RED), (10, RED), (10.01, AMBER),
                            (30, AMBER), (30.01, GREEN), (100, GREEN)):
            self.assertEqual(usage_colors(value), band)
        self.assertEqual(percentage(30.01), ">30%")
        self.assertEqual(percentage(10.01), ">10%")
        self.assertEqual(percentage(0), "0%")
        self.assertEqual(percentage(100), "100%")
        self.assertEqual(countdown(15600, 0), "4h 20m 后重置")
        self.assertEqual(countdown(3, 2), "1s 后重置")
        self.assertEqual(countdown(0, 1), "等待更新")
        self.assertEqual(countdown(None), "重置时间未知")

    def test_balance_and_alternate_windows(self):
        credit = Reading(None, remaining=0, label="账户余额", unit="积分")
        entry = Entry("workbuddy", credit)
        self.assertIsNone(entry.pct)
        self.assertEqual(balance(credit), "0 积分")
        self.assertNotIn("%", entry.describe("workbuddy"))
        self.assertIn("剩余 0 积分", entry.describe("workbuddy"))
        first, second = Reading(29, label="Claude & GPT · 周"), Reading(7, label="Gemini · 5h")
        selected = most_constrained([first, second])
        self.assertEqual(selected.remaining_pct, 71)
        detail = Entry("antigravity", selected).describe("antigravity")
        self.assertIn("Gemini · 5h", detail)
        self.assertIn("剩余 71%", detail)
        self.assertIn("剩余 93%", detail)
        self.assertNotIn("已用", detail)


class QtTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyle("Fusion")
        cls.app.setQuitOnLastWindowClosed(False)

    def wait_for(self, check):
        deadline = time.monotonic() + 3
        while not check() and time.monotonic() < deadline:
            QTest.qWait(20)
        self.assertTrue(check())

    def test_refresh_ignores_obsolete_results(self):
        release = threading.Event()
        started = threading.Event()

        def read(agent, src):
            if agent == "codex" and src.mode == "mock":
                started.set()
                release.wait(3)
                return Reading(99)
            if agent == "workbuddy":
                raise ValueError("数据不可用")
            return Reading(45)

        m = Monitor(Preferences(sources={a: Source("mock") for a in NAMES}), reader=read)
        self.addCleanup(m.close)
        self.addCleanup(release.set)
        m.refresh()
        self.wait_for(started.is_set)
        self.wait_for(lambda: m.entries["antigravity"].pct == 55)
        new = Preferences(1)
        new.sources["codex"] = Source("codex")
        m.configure(new)
        m.refresh()
        release.set()
        self.wait_for(lambda: bool(m.last_checked))
        QTest.qWait(40)
        self.assertEqual(m._poll.interval(), 60000)
        self.assertEqual(m.entries["codex"].pct, 55)
        self.assertEqual(m.entries["workbuddy"].error, "数据不可用")
        self.assertIsNone(m.entries["workbuddy"].pct)

    def test_expired_reading_is_not_reported_as_current(self):
        m = Monitor(Preferences(), reader=lambda *_: Reading(25, reset_at=time.time() - 3600))
        self.addCleanup(m.close)
        m.refresh()
        self.wait_for(lambda: bool(m.last_checked))
        self.assertTrue(all(e.error and e.pct is None for e in m.entries.values()))

    def test_screen_corners_expand_collapse_and_drag(self):
        self.assertEqual(MINI.height(), 34)
        self.assertEqual(GUTTER, 0)
        area = self.app.primaryScreen().availableGeometry()
        for x in (area.left(), area.right() + 1 - MINI.width()):
            for y in (area.top(), area.bottom() + 1 - MINI.height()):
                w = Dashboard((x, y))
                w.set_expanded(True, animate=False)
                w.entries = {a: Entry("mock", fetch(a, Source())) for a in NAMES}
                origin = w.pos() + QPoint(GUTTER, GUTTER)
                self.assertTrue(area.contains(QRect(origin, w.panel_size)))
                self.assertTrue(w.rect().contains(w.hide_button.geometry()))
                self.assertGreater(w.hide_button.y(), w._rects["workbuddy"].bottom())
                w.set_expanded(False, animate=False)
                self.assertEqual(w.pos() + QPoint(GUTTER, GUTTER), QPoint(x, y))
                w.deleteLater()
        w = Dashboard((area.x() + 60, area.y() + 60))
        self.addCleanup(w.deleteLater)
        self.addCleanup(w.hide)
        w.show()
        self.app.processEvents()
        moves = []
        w.moved.connect(lambda x, y: moves.append((x, y)))
        QTest.mousePress(w, Qt.LeftButton, pos=QPoint(30, 24))
        QTest.mouseMove(w, QPoint(65, 42))
        QTest.mouseRelease(w, Qt.LeftButton, pos=QPoint(30, 24))
        self.assertEqual(len(moves), 1)
        self.assertFalse(w.expanded)
        QTest.mouseClick(w, Qt.LeftButton)
        self.wait_for(w.refresh.isVisible)
        self.assertTrue(w.expanded)
        self.assertTrue(w.windowFlags() & Qt.WindowStaysOnTopHint)
        self.assertTrue(w.windowFlags() & Qt.FramelessWindowHint)
        QTest.mouseClick(w.collapse, Qt.LeftButton)
        self.wait_for(lambda: w.size() == MINI + QSize(2 * GUTTER, 2 * GUTTER))

    def test_settings_preserve_distinct_fields_and_validate(self):
        prefs = Preferences()
        prefs.sources["codex"] = Source("codex", path="custom-folder")
        s = Settings(prefs)
        self.addCleanup(s.deleteLater)
        self.addCleanup(s.hide)
        s.show()
        self.assertEqual(s.editors["antigravity"].select.currentData(), "antigravity")
        self.assertEqual(s.editors["workbuddy"].select.currentData(), "workbuddy")
        editor = s.editors["codex"]
        editor.select.setCurrentIndex(editor.select.findData("file"))
        self.assertEqual(editor.path.text(), "")
        with patch("config.save") as save:
            s.apply()
            save.assert_not_called()
            self.assertTrue(s.error.isVisible())
            self.assertIs(s.stack.currentWidget(), editor)
            editor.select.setCurrentIndex(editor.select.findData("codex"))
            self.assertEqual(editor.path.text(), "custom-folder")
            s.minutes.setValue(12)
            s.apply()
            save.assert_called_once()
            self.assertEqual(s.result_prefs.minutes, 12)
            self.assertEqual(list(s.result_prefs.sources), list(NAMES))
