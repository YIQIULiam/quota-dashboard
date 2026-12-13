"""Exercise the actual Qt rendering paths with local, deterministic samples."""

import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QEvent, QRectF, Qt
from PySide6.QtGui import QHelpEvent, QImage, QPainter
from PySide6.QtWidgets import QApplication

from config import NAMES
from main import Controller
from providers import Reading, Source, fetch
from providers.base import most_constrained, parse_json
from ui import art, cards
from ui.cards import Entry
from ui.dashboard import Dashboard


class CardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def draw(self, name, entry):
        image = QImage(328, cards.card_height(name, entry), QImage.Format_ARGB32)
        image.fill(Qt.transparent)
        painter = QPainter(image)
        try:
            with (patch("ui.cards.label", wraps=art.label) as labels,
                  patch("ui.cards.progress", wraps=art.progress) as bars,
                  patch("ui.cards.time.time", return_value=1000)):
                cards.card(painter, name, entry, image.width(), False)
            return ([call.args[2] for call in labels.call_args_list],
                    [call.args[2] for call in bars.call_args_list])
        finally:
            painter.end()

    def test_four_independent_windows_have_matching_labels_fills_and_resets(self):
        # Supply the buckets out of order, with the lowest quota on a 5h window.
        reading = most_constrained([
            Reading(94, 4600, group="Claude & GPT", period="5h"),
            Reading(29, 87400, group="Gemini", period="week"),
            Reading(70, 173800, group="Claude & GPT", period="week"),
            Reading(0, group="Gemini", period="5h"),
        ])
        entry = Entry("antigravity", reading)
        text, bars = self.draw("antigravity", entry)
        self.assertEqual(entry.pct, 6)
        self.assertEqual(bars, [71, 100, 30, 6])
        self.assertEqual([s for s in text if "%" in s], ["71%", "100%", "30%", "6%"])
        self.assertEqual([s for s in text if s.endswith(("h", "m"))],
                         ["1d 00h", "2d 00h", "1h 00m"])
        for title in ("Gemini", "Claude & GPT"):
            self.assertEqual(text.count(title), 1)
        for title in ("周限额", "5h 限额"):
            self.assertEqual(text.count(title), 2)
        self.assertEqual(text.count("剩余"), 4)
        self.assertNotIn("已用", "".join(text))
        self.assertNotIn("第三方", "".join(text))

    def test_partial_antigravity_never_fills_missing_windows(self):
        entry = Entry("antigravity", most_constrained([
            Reading(100, 4600, group="Gemini", period="week"),
            Reading(0, group="Claude & GPT", period="5h"),
        ]))
        text, bars = self.draw("antigravity", entry)
        self.assertEqual(entry.pct, 0)
        self.assertEqual(bars, [0, None, None, 100])
        self.assertEqual(text.count("—"), 2)
        self.assertEqual(text.count("后重置"), 1)

    def test_codex_orders_both_periods_or_draws_one_full_width(self):
        week = Reading(84, 173800, label="7 天", period="week")
        hours = Reading(25, 4600, label="5 小时", period="5h")
        text, bars = self.draw("codex", Entry("codex", most_constrained([week, hours])))
        self.assertLess(text.index("5h 限额"), text.index("7 天限额"))
        self.assertEqual(bars, [75, 16])
        self.assertEqual([s for s in text if "%" in s], ["75%", "16%"])
        self.assertEqual(text.count("后重置"), 2)
        text, bars = self.draw("codex", Entry("codex", most_constrained([week])))
        self.assertEqual(bars, [16])
        self.assertIn("7 天限额", text)
        self.assertNotIn("5h 限额", text)
        self.assertIn("剩余", text)
        self.assertIn("16%", text)

    def test_counts_show_available_units_and_balance_does_not_invent_percentage(self):
        entry = Entry("file", parse_json(b'{"used":42,"total":120}'))
        text, bars = self.draw("workbuddy", entry)
        self.assertIn("78 / 120", text)
        self.assertEqual(bars, [65])
        self.assertIn("剩余 65%（78 / 120）", entry.describe("workbuddy"))
        balance = Entry("workbuddy", Reading(None, remaining=375, unit="积分"))
        text, bars = self.draw("workbuddy", balance)
        self.assertIn("375 积分", text)
        self.assertFalse(bars)
        self.assertNotIn("%", "".join(text))

    def test_capsule_uses_the_minimum_even_when_aggregate_differs(self):
        w = Dashboard()
        self.addCleanup(w.deleteLater)
        entries = {a: Entry("mock", fetch(a, Source())) for a in NAMES}
        entries["antigravity"] = Entry("antigravity", Reading(
            2, windows=tuple(Reading(value) for value in (5, 70, 2, 90))))
        w.entries = entries
        image = QImage(w.size(), QImage.Format_ARGB32)
        image.fill(Qt.transparent)
        painter = QPainter(image)
        try:
            with patch("ui.dashboard.progress", wraps=art.progress) as bars:
                w._mini(painter)
        finally:
            painter.end()
        self.assertEqual([call.args[2] for call in bars.call_args_list], [10, 24, 7, 62])

    def test_fill_color_and_pixel_length_encode_the_same_remaining_percentage(self):
        for value, expected in ((10, art.RED), (30, art.AMBER), (71, art.GREEN)):
            image = QImage(100, 4, QImage.Format_ARGB32)
            image.fill(Qt.transparent)
            painter = QPainter(image)
            art.progress(painter, QRectF(0, 0, 100, 4), value)
            painter.end()
            self.assertEqual(image.pixelColor(value - 1, 2).name().upper(), expected)
            self.assertEqual(image.pixelColor(value, 2).alpha(), 26)

    def test_hover_targets_follow_resized_rows_and_exclude_gaps(self):
        w = Dashboard()
        self.addCleanup(w.deleteLater)
        w.set_expanded(True, animate=False)
        w.entries = {a: Entry("mock", fetch(a, Source())) for a in NAMES}
        with patch("ui.dashboard.QToolTip") as tip:
            for name, rect in w._rects.items():
                w._scroll_by(rect.bottom() - w._content.bottom() - w._scroll)
                target = rect.bottomRight()
                target.setY(target.y() - w._scroll)
                w.event(QHelpEvent(QEvent.ToolTip, target, target))
                text = tip.showText.call_args.args[1]
                self.assertIn(NAMES[name], text)
                self.assertNotIn("已用", text)
                if name == "opencode":
                    self.assertIn("今日输入与输出", text)
                    self.assertNotIn("%", text)
                else:
                    self.assertEqual(text.count("剩余"), len(w.entries[name].windows))
                tip.hideText.reset_mock()
                target.setX(3)
                w.event(QHelpEvent(QEvent.ToolTip, target, target))
                tip.hideText.assert_called_once()

    def test_tray_labels_the_minimum_as_remaining(self):
        controller = Mock()
        controller.monitor.entries = {
            "codex": Entry("codex", most_constrained([Reading(76), Reading(12)])),
            "workbuddy": Entry("workbuddy", Reading(None, remaining=375, unit="积分")),
        }
        Controller._changed(controller)
        tooltip = controller.tray.setToolTip.call_args.args[0]
        self.assertIn("剩余额度", tooltip)
        self.assertIn("24%", tooltip)
        self.assertIn("375 积分", tooltip)
        self.assertNotIn("已用", tooltip)
