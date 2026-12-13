"""Status strip rendering and power management, with no driver or network use."""

import threading
import time
import unittest
from dataclasses import replace
from unittest.mock import patch

from PySide6.QtCore import QEvent, QRect, Qt
from PySide6.QtGui import QHelpEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from config import NAMES
from providers import Source, fetch
from system_status.monitor import Hardware, Snapshot, SystemMonitor, Traffic
from ui import status
from ui.art import AMBER, GREEN, MUTED, RED, TEXT
from ui.cards import Entry
from ui.dashboard import Dashboard, GAP, MINI


GIB = 1024 ** 3
DATA = Snapshot(Hardware(10, 62.5, 10 * GIB, 16 * GIB, 24, "GPU name", GIB, 4 * GIB, 51),
                Traffic(1_400_000, 120_000, "Mihomo /traffic"), 300, True)


class StatusFormatTests(unittest.TestCase):
    def test_thresholds(self):
        for value, color in [(None, MUTED), (85, TEXT), (85.1, AMBER), (95, AMBER), (95.1, RED)]:
            self.assertEqual(status.load_color(value), color)
        self.assertEqual(status.load_color(100, memory=True), AMBER)
        self.assertEqual(status.latency_color(Snapshot()), MUTED)
        for ms, color in [(None, RED), (299, GREEN), (300, AMBER), (800, AMBER), (801, RED)]:
            self.assertEqual(status.latency_color(replace(DATA, latency=ms)), color)

    def test_rate_direction_and_compact_units(self):
        for rate, text in [(None, "—"), (0, "0B/s"), (123, "123B/s"), (1000, "1.0K/s"),
                           (999_999, "1.0M/s"), (1_400_000, "1.4M/s"), (845_000_000, "845M/s")]:
            self.assertEqual(status.speed(rate), text)
        self.assertEqual(status.main_rate(DATA), ("↓", "1.4M/s"))
        upload = replace(DATA, traffic=Traffic(12, 3200))
        self.assertEqual(status.main_rate(upload), ("↑", "3.2K/s"))

    def test_details_include_units_source_and_failure_state(self):
        self.assertIn("10.0 GB / 16.0 GB", status.tooltip(1, DATA))
        for part in ("GPU name", "1.0 GB / 4.0 GB", "51 °C"):
            self.assertIn(part, status.tooltip(2, DATA))
        for part in ("↓ 1.4M/s", "↑ 120K/s", "Mihomo /traffic", "300 ms", "api.openai.com"):
            self.assertIn(part, status.tooltip(3, DATA))
        self.assertIn("正在测速", status.tooltip(3, Snapshot()))
        self.assertIn("连接失败", status.tooltip(3, replace(DATA, latency=None)))


class SystemWidgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.w = Dashboard()
        self.w.setAttribute(Qt.WA_ShowWithoutActivating)
        self.w.entries = {a: Entry("mock", fetch(a, Source())) for a in NAMES}
        self.addCleanup(self.w.deleteLater)
        self.addCleanup(self.w.hide)

    def wait_for(self, condition):
        end = time.monotonic() + 3
        while not condition() and time.monotonic() < end:
            QTest.qWait(10)
        self.assertTrue(condition())

    def test_strip_only_moves_footer_and_each_cell_has_a_distinct_tooltip(self):
        w = self.w
        w.set_expanded(True, animate=False)
        w.set_status_data(DATA)
        original = w._rects.copy()
        footer_y = w.hide_button.y()
        rect = QRect(w._status_rect)
        self.assertEqual(rect.height(), 38)
        self.assertEqual(rect.width(), original["workbuddy"].width())
        self.assertEqual(rect.top() - max(r.bottom() for r in original.values()) + w._max_scroll,
                         GAP + 1)
        self.assertGreater(footer_y, rect.bottom())
        self.assertTrue(w.rect().contains(w.hide_button.geometry()))
        with patch("ui.dashboard.QToolTip") as tip:
            for i, snippet in enumerate(("CPU", "16.0 GB", "GPU name", "Mihomo /traffic")):
                cell = status.cell(rect, i)
                p = cell.center()
                w.event(QHelpEvent(QEvent.ToolTip, p, w.mapToGlobal(p)))
                self.assertIn(snippet, tip.showText.call_args.args[1])
                self.assertEqual(tip.showText.call_args.args[-1], cell)
        scroll = w._max_scroll
        w.set_status_enabled(False)
        self.assertTrue(w._status_rect.isEmpty())
        self.assertEqual(original, w._rects)
        self.assertEqual(footer_y - w.hide_button.y() + scroll - w._max_scroll, GAP + status.HEIGHT)
        w.set_expanded(False, animate=False)
        w.set_status_enabled(True)
        self.assertEqual(w.size(), MINI)

    def test_worker_lifecycle_ignores_old_results_and_never_polls_hidden(self):
        monitor = SystemMonitor()
        self.addCleanup(monitor.close)
        w = self.w
        w.statusActivityChanged.connect(monitor.set_active)
        monitor.changed.connect(w.set_status_data)
        calls = []
        with patch.object(monitor, "_launch", side_effect=lambda *args: calls.append(args)):
            monitor.set_enabled(True)
            w.show()
            self.app.processEvents()
            self.assertEqual([c[0] for c in calls], ["latency"])
            self.assertEqual(monitor._timer.interval(), 60_000)
            self.assertEqual(monitor.HARDWARE_INTERVAL, 1.5)
            monitor._check_latency()
            self.assertEqual(len(calls), 1)
            monitor._receive(calls[0][2], "latency", 212)
            w.set_expanded(True, animate=False)
            first = monitor._session
            self.assertEqual([c[0] for c in calls[1:]], ["hardware", "traffic"])
            monitor._receive(first, "hardware", DATA.hardware)
            self.assertEqual(w._status_data.hardware.cpu, 10)
            w.hide()
            self.assertTrue(first.is_set())
            self.assertIsNone(monitor._session)
            self.assertIsNone(w._status_data.hardware.cpu)
            self.assertEqual(w._status_data.latency, 212)
            w.show()
            self.app.processEvents()
            second = monitor._session
            self.assertIsNotNone(second)
            self.assertIsNot(first, second)
            monitor._receive(first, "traffic", DATA.traffic)
            self.assertIsNone(w._status_data.traffic.down)
            self.assertEqual(len(calls), 5)
            w.set_expanded(False)
            self.assertTrue(second.is_set())  # No need to wait for the animation.
            self.assertTrue(monitor._timer.isActive())
            monitor._check_latency()
            old_probe = monitor._probe
            monitor.set_enabled(False)
            monitor._receive(old_probe, "latency", 1)
            self.assertEqual(w._status_data, Snapshot())
            self.assertFalse(monitor._timer.isActive())
            w.set_expanded(True, animate=False)
            self.assertIsNone(monitor._session)

    def test_real_worker_threads_close_on_disable_without_touching_the_gui_thread(self):
        workers = {}
        finished = threading.Event()
        def latency():
            workers["probe"] = threading.get_ident()
            return 345

        def traffic(stop):
            workers["traffic"] = threading.get_ident()
            yield DATA.traffic
            stop.wait(3)
            finished.set()

        class Sampler:
            def sample(self):
                workers["hardware"] = threading.get_ident()
                return DATA.hardware

            def close(self):
                workers["close"] = threading.get_ident()

        with (patch("system_status.monitor.HardwareSampler", Sampler),
              patch("system_status.monitor.samples", traffic),
              patch("system_status.monitor.measure_latency", latency)):
            m = SystemMonitor()
            try:
                m.set_enabled(True)
                m.set_active(True)
                self.wait_for(lambda: m.snapshot == replace(DATA, latency=345))
            finally:
                m.close()
            self.wait_for(lambda: "close" in workers and finished.is_set())
        self.assertNotIn(threading.get_ident(), workers.values())
        self.assertEqual(workers["hardware"], workers["close"])
