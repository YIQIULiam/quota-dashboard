"""The native checks operate on a private test window and do not read the screen."""

import ctypes
import sys
import unittest
from ctypes import wintypes
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from ui.acrylic import Acrylic


class AcrylicTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.window = QWidget(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.window.setAttribute(Qt.WA_TranslucentBackground)
        self.window.setAttribute(Qt.WA_ShowWithoutActivating)
        self.window.setGeometry(90, 80, 242, 34)
        self.glass = Acrylic(self.window)
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.hide)
        self.addCleanup(self.glass.disable)

    def test_unavailable_composition_is_a_safe_fallback(self):
        with patch.object(self.glass, "_start", side_effect=OSError) as start:
            self.assertFalse(self.glass.apply(17))
            self.assertFalse(self.glass.apply(24))
            self.assertLessEqual(start.call_count, 1)
        self.assertIsNone(self.glass.hwnd)
        self.glass.disable()

    def test_native_size_position_visibility_and_clip(self):
        if (sys.platform != "win32" or sys.getwindowsversion().build < 22000
                or self.app.platformName() != "windows"):
            self.skipTest("Windows 11 native window required")
        self.assertTrue(self.glass.apply(17))
        user = self.glass.native.user
        host = self.glass.hwnd

        def rect(hwnd):
            bounds = wintypes.RECT()
            self.assertTrue(user.GetWindowRect(hwnd, ctypes.byref(bounds)))
            return bounds.left, bounds.top, bounds.right, bounds.bottom

        self.assertFalse(user.IsWindowVisible(host))
        self.window.show()
        QTest.qWait(25)
        self.assertTrue(user.IsWindowVisible(host))
        for width, height, radius in [(242, 34, 17), (276, 112, 20), (328, 342, 24), (242, 34, 17)]:
            self.window.resize(width, height)
            self.assertTrue(self.glass.apply(radius))
            self.window.move(310 - width // 2, 90)
            self.app.processEvents()
            l, t, r, b = rect(self.window.winId())
            self.assertEqual(rect(host), (l, t, r, b))
            pixels = min(radius * self.window.devicePixelRatioF(), (b - t) / 2)
            self.assertEqual(self.glass.size, (r - l, b - t, pixels))

        self.window.hide()
        self.assertFalse(user.IsWindowVisible(host))
        self.window.show()
        QTest.qWait(25)
        self.assertTrue(user.IsWindowVisible(host))
        self.assertEqual(rect(host), rect(self.window.winId()))
        self.glass.disable()
        self.assertFalse(user.IsWindowVisible(host))
        self.assertIsNone(self.glass.hwnd)
