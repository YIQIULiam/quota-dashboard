"""System status preferences with isolated files, window rendering and registry."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QRect, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import config
from providers import Source
from ui.settings import Settings


class StatusConfigTests(unittest.TestCase):
    def test_legacy_and_invalid_flags_preserve_the_other_fields(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.assertTrue(config.load(root)[0].show_system_status)
            sources = {name: Source("mock") for name in config.NAMES}
            original = config.Preferences(12, sources)
            config.save(original, root)
            path = root / "settings.json"
            data = json.loads(path.read_text(encoding="utf-8"))
            del data["show_system_status"]
            for extra in ({}, {"show_system_status": "false"}, {"show_system_status": 0}):
                path.write_text(json.dumps(data | extra), encoding="utf-8")
                self.assertEqual(config.load(root), (original, ""))

    def test_toggle_survives_restart(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for state in (False, True):
                prefs = config.Preferences(show_system_status=state)
                config.save(prefs, root)
                loaded, error = config.load(root)
                self.assertFalse(error)
                self.assertIs(loaded.show_system_status, state)


class StatusSwitchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.save = self.enterContext(patch("ui.settings.config.save"))
        self.startup = self.enterContext(patch("ui.settings.startup.set_enabled"))
        self.enterContext(patch("ui.settings.startup.is_enabled", return_value=True))
        acrylic = self.enterContext(patch("ui.settings.Acrylic"))
        acrylic.return_value.apply.return_value = False
        self.prefs = config.Preferences(show_system_status=False)
        self.dialog = Settings(self.prefs)
        self.dialog.setAttribute(Qt.WA_DontShowOnScreen)
        self.addCleanup(self.dialog.deleteLater)
        self.addCleanup(self.dialog.hide)
        self.dialog.show()
        self.app.processEvents()

    def test_keyboard_toggle_applies_only_on_save(self):
        switch = self.dialog.status_switch
        self.assertEqual(switch.accessibleName(), "显示底部系统状态条")
        self.assertFalse(switch.isChecked())
        QTest.keyClick(switch, Qt.Key_Space)
        self.assertTrue(switch.isChecked())
        self.assertTrue(self.dialog.startup_switch.isChecked())
        self.assertFalse(self.prefs.show_system_status)
        self.save.assert_not_called()
        self.dialog.apply()
        self.save.assert_called_once_with(self.dialog.result_prefs)
        self.assertTrue(self.dialog.result_prefs.show_system_status)
        self.startup.assert_not_called()

    def test_cancel_and_save_failure_leave_previous_state(self):
        self.dialog.status_switch.click()
        self.save.side_effect = OSError
        self.dialog.apply()
        self.assertTrue(self.dialog.error.isVisible())
        self.assertIs(self.dialog.result_prefs, self.prefs)
        self.dialog.reject()
        self.assertFalse(self.prefs.show_system_status)
        self.save.assert_called_once()
        self.startup.assert_not_called()

    def test_short_desktop_can_reach_fields_and_footer(self):
        dialog = self.dialog
        with patch.object(dialog, "screen") as screen:
            screen.return_value.availableGeometry.return_value = QRect(0, 0, 910, 465)
            dialog.group.button(2).click()  # WorkBuddy has the tallest form.
            dialog._warn("请检查地址")
            self.app.processEvents()
            self.assertLessEqual(dialog.height(), 465)
            self.assertGreater(dialog.form.verticalScrollBar().maximum(), 0)
            self.assertTrue(dialog.rect().contains(dialog.save_button.geometry()))
            self.assertTrue(dialog.rect().contains(dialog.status_switch.geometry()))
            self.assertLess(dialog.startup_switch.geometry().bottom(), dialog.status_switch.y())
            self.assertLess(dialog.form.geometry().bottom(), dialog.save_button.y())
            self.assertGreaterEqual(dialog.stack.height(), dialog.stack.heightForWidth(dialog.stack.width()))
