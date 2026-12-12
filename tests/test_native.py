import ctypes
import sys
import unittest
from unittest.mock import Mock, patch

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QSystemTrayIcon

import native


class SecretsTests(unittest.TestCase):
    def test_empty_key_does_not_need_dpapi(self):
        self.assertEqual(native.protect(""), "")
        self.assertEqual(native.unprotect(""), "")

    @unittest.skipUnless(sys.platform == "win32", "Windows DPAPI")
    def test_windows_user_roundtrip(self):
        secret = "sample-key-示例\0后缀"
        blob = native.protect(secret)
        self.assertNotIn("sample-key", blob)
        self.assertEqual(native.unprotect(blob), secret)
        with self.assertRaises(ValueError):
            native.unprotect(blob[8:])

    def test_no_plaintext_fallback(self):
        with self.assertRaises(ValueError) as error:
            native.unprotect("not-a-secret")
        self.assertNotIn("not-a-secret", str(error.exception))
        with patch.object(native, "_WINDOWS", False):
            with self.assertRaises(ValueError):
                native.protect("not-a-secret")


class ShellTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    @unittest.skipUnless(sys.platform == "win32", "Windows hotkey")
    def test_hotkey_dispatch_and_cleanup(self):
        # Keep the user's shortcut untouched. Exercise the real Qt event dispatcher
        # by posting WM_HOTKEY to this test's own thread, without keyboard input.
        with patch.object(native, "_user32") as api:
            hotkey = native.GlobalHotkey()
            hit = Mock()
            hotkey.activated.connect(hit)
            api.RegisterHotKey.return_value = False
            self.assertFalse(hotkey.register())
            api.RegisterHotKey.return_value = True
            self.assertTrue(hotkey.register())
            self.assertTrue(hotkey.register())
            self.assertEqual(api.RegisterHotKey.call_count, 2)
            api.RegisterHotKey.assert_called_with(None, native._HOTKEY_ID, 0x4006, ord("Q"))
            try:
                tid = ctypes.windll.kernel32.GetCurrentThreadId()
                for msg_id in (native._HOTKEY_ID + 1, native._HOTKEY_ID):
                    self.assertTrue(ctypes.windll.user32.PostThreadMessageW(
                        tid, 0x0312, msg_id, (ord("Q") << 16) | 0x06
                    ))
                self.app.processEvents()
                hit.assert_called_once_with()
            finally:
                hotkey.unregister()
                hotkey.unregister()
            api.UnregisterHotKey.assert_called_once_with(None, native._HOTKEY_ID)

    def test_tray_actions_and_left_click(self):
        tray = native.Tray(QIcon())
        toggle, refresh, settings, quit_app = Mock(), Mock(), Mock(), Mock()
        tray.toggleRequested.connect(toggle)
        tray.refreshRequested.connect(refresh)
        tray.settingsRequested.connect(settings)
        tray.quitRequested.connect(quit_app)
        tray.activated.emit(QSystemTrayIcon.ActivationReason.Context)
        toggle.assert_not_called()
        tray.activated.emit(QSystemTrayIcon.ActivationReason.Trigger)
        toggle.assert_called_once_with()
        toggle.reset_mock()
        for action in tray.contextMenu().actions():
            if not action.isSeparator():
                action.trigger()
        for handler in (toggle, refresh, settings, quit_app):
            handler.assert_called_once_with()
