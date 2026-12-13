"""Reset scheduling with synthetic snapshots. No client or network access."""

import time
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from config import Preferences
from monitor import Monitor
from providers import Reading
from providers.base import most_constrained
from ui.cards import Entry


class WindowScheduleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.monitor = Monitor(Preferences(5), reader=lambda *_: Reading(17))
        self.addCleanup(self.monitor.close)

    def deliver(self, name, reading):
        m = self.monitor
        m._receive(m._serial, name, Entry("mock", reading))

    def test_earliest_across_siblings_single_and_unknown_resets(self):
        m = self.monitor
        week = Reading(94, 1400, label="week")
        hours = Reading(44, 1030, label="hours")
        with patch("monitor.time.time", return_value=1000), patch("monitor.threading.Thread"):
            m.refresh()
            self.deliver("codex", most_constrained([week, hours]))
            self.assertEqual(m.entries["codex"].pct, 6)  # 94% used in the weekly window.
            self.assertEqual(m._next_reset.timerType(), Qt.PreciseTimer)
            self.assertEqual(m._next_reset.interval(), 30_000)
            self.assertTrue(m._next_reset.isActive())  # Other requests still pending.
            self.deliver("antigravity", Reading(10, 1010))
            self.deliver("workbuddy", Reading(None, remaining=321))
            self.assertEqual(m._next_reset.interval(), 10_000)
            self.assertEqual(m._poll.interval(), 300_000)

    def test_resume_discards_expired_values_before_waiting_for_a_response(self):
        m = self.monitor
        week, hours = Reading(64, 600), Reading(99, 150)
        with patch("monitor.time.time", return_value=100) as clock, patch("monitor.threading.Thread"):
            m.refresh()
            self.deliver("codex", most_constrained([week, hours]))
            self.deliver("antigravity", Reading(71, 150))
            self.deliver("workbuddy", Reading(None, remaining=555))
            self.deliver("opencode", Reading(None, used=1200, unit="tokens"))
            self.deliver("qoder", Reading(11))
            clock.return_value = 150
            m.refresh()
            self.assertEqual(m.entries["codex"].reading.windows, (week,))
            self.assertEqual(m.entries["codex"].pct, 36)
            self.assertIsNone(m.entries["antigravity"].reading)
            self.assertEqual(m.entries["workbuddy"].reading.remaining, 555)
            # A delayed worker still has the old snapshot. It cannot revive it.
            self.deliver("codex", most_constrained([week, hours]))
            self.deliver("antigravity", Reading(71, 150))
            self.deliver("workbuddy", Reading(None, remaining=555))
            self.deliver("opencode", Reading(None, used=1250, unit="tokens"))
            self.deliver("qoder", Reading(12))
            self.assertEqual(m.entries["codex"].pct, 36)
            self.assertEqual(m._next_reset.interval(), 450_000)
            self.assertFalse(m._pending)

    def test_deferred_reset_coalesces_and_does_not_loop_on_stale_snapshots(self):
        m = self.monitor
        old = Reading(22, 202)
        with patch("monitor.time.time", return_value=200) as clock, patch("monitor.threading.Thread"):
            m.refresh()
            self.deliver("codex", old)
            serial = m._serial
            clock.return_value = 205
            m.refresh()
            m.refresh()
            self.assertEqual(m._serial, serial)
            self.assertIsNone(m.entries["codex"].pct)
            self.assertFalse(m._next_reset.isActive())
            self.deliver("antigravity", old)
            self.deliver("workbuddy", old)
            self.deliver("opencode", old)
            self.deliver("qoder", old)
            self.assertEqual(m._serial, serial + 1)
            for name in list(m._pending):
                self.deliver(name, old)
            self.assertFalse(m._pending)
            self.assertFalse(m._next_reset.isActive())
            self.assertTrue(all(e.error for e in m.entries.values()))
            m._receive(serial, "codex", Entry("mock", Reading(77, 300)))
            self.assertFalse(m._next_reset.isActive())

    def test_timer_actually_refreshes_the_less_constrained_window_once(self):
        m = self.monitor
        # Even a stale provider that keeps returning an elapsed secondary
        # must not be polled continuously after the first reset.
        now = time.time()
        live = Reading(90, None)
        snapshot = most_constrained([live, Reading(15, now + .25)])
        calls = []

        def reader(agent, source):
            if agent == "codex":
                calls.append(agent)
                return snapshot
            return Reading(16)

        m._reader = reader
        m.refresh()
        deadline = time.monotonic() + 3
        while (len(calls) < 2 or m._pending) and time.monotonic() < deadline:
            QTest.qWait(15)
        QTest.qWait(60)
        self.assertEqual(len(calls), 2)
        self.assertEqual(m.entries["codex"].reading.windows, (live,))
        self.assertFalse(m._next_reset.isActive())

    def test_reconfigure_cancels_deadline_and_ignores_old_observations(self):
        m = self.monitor
        with patch("monitor.time.time", return_value=500):
            serial = m._serial
            m._observed(serial, Reading(None, reset_at=555, remaining=23))
            self.assertEqual(m._next_reset.interval(), 55_000)
            m.configure(Preferences(1))
            m._observed(serial, Reading(None, reset_at=540, remaining=28))
            self.assertFalse(m._next_reset.isActive())
            self.assertIsNone(m.entries["workbuddy"].reading)
