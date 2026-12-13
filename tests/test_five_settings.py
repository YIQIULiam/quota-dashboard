"""Local-only settings checks. No provider, startup entry or preference file is touched."""

import unittest
from unittest.mock import patch

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QFontMetricsF
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit

import config
from providers import Source
from providers.opencode import GO_URL
from ui.art import SANS, font
from ui.settings import Settings


class FiveSettingsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.save = self.enterContext(patch("ui.settings.config.save"))
        self.enterContext(patch("ui.settings.startup.is_enabled", return_value=False))
        self.enterContext(patch("ui.settings.startup.set_enabled"))
        acrylic = self.enterContext(patch("ui.settings.Acrylic"))
        acrylic.return_value.apply.return_value = False
        # A three-provider draft from the previous version must still open.
        old = {a: Source(a) for a in ("antigravity", "codex", "workbuddy")}
        self.dialog = Settings(config.Preferences(sources=old))
        self.dialog.setAttribute(Qt.WA_DontShowOnScreen)
        self.addCleanup(self.dialog.deleteLater)
        self.addCleanup(self.dialog.hide)
        self.dialog.show()
        self.app.processEvents()

    def select(self, name, mode):
        d = self.dialog
        d.group.button(list(config.NAMES).index(name)).click()
        editor = d.editors[name]
        editor.select.setCurrentIndex(editor.select.findData(mode))
        self.app.processEvents()
        self.assertIs(d.stack.currentWidget(), editor)
        self.assertEqual(editor.select.currentData(), mode)
        return editor

    def test_full_names_fit_and_keyboard_tracks_selection(self):
        d = self.dialog
        names = ["Antigravity", "Codex", "WorkBuddy", "OpenCode", "Qoder"]
        self.assertEqual([t.accessibleName() for t in d.group.buttons()], names)
        metrics = QFontMetricsF(font(13, SANS, True))
        for i, name in enumerate(names):
            tab = d.group.button(i)
            self.assertGreaterEqual(tab.width() - 6, metrics.horizontalAdvance(name))
            self.assertTrue(tab.parentWidget().rect().contains(tab.geometry()))
            QTest.mouseClick(tab, Qt.LeftButton)
            self.assertEqual(d.stack.currentIndex(), i)
            self.assertTrue(tab.isChecked())
        for key, expected in [(Qt.Key_Right, 0), (Qt.Key_End, 4), (Qt.Key_Left, 3), (Qt.Key_Home, 0)]:
            QTest.keyClick(d.group.checkedButton(), key)
            self.assertEqual(d.group.checkedId(), expected)
            self.assertEqual(d.stack.currentIndex(), expected)

    def test_local_file_filters_and_separate_drafts(self):
        for name, filename, pattern in [
                ("opencode", "opencode.db", "*.db"), ("qoder", "qodercli.exe", "qodercli.exe")]:
            with self.subTest(agent=name):
                editor = self.select(name, name)
                self.assertEqual(editor.source(), Source(name))
                self.assertTrue(editor.path.isVisible() and editor.pick.isVisible())
                self.assertFalse(editor.url.isVisible() or editor.key.isVisible())
                path = "C:/Example Folder/" + filename
                with patch("ui.settings.QFileDialog.getOpenFileName", return_value=(path, "")) as pick:
                    editor.pick.click()
                    self.assertIn(pattern, pick.call_args.args[3])
                self.select(name, "file")
                self.assertEqual(editor.path.text(), "")
                editor.path.setText("usage.json")
                self.select(name, "mock")
                self.assertTrue(editor.demo.isVisible())
                self.assertEqual(editor.source(), Source("mock"))
                self.select(name, name)
                self.assertEqual(editor.source(), Source(name, path))
                self.select(name, "file")
                self.assertEqual(editor.source(), Source("file", "usage.json"))
                self.select(name, name)
        self.save.assert_not_called()
        self.dialog.apply()
        self.save.assert_called_once()
        self.assertEqual(list(self.dialog.result_prefs.sources), list(config.NAMES))

    def test_go_address_requires_an_explicit_choice_and_never_carries_another_key(self):
        editor = self.select("opencode", "api")
        self.assertEqual(editor.url.text(), "")
        self.assertEqual(editor.url.placeholderText(), GO_URL)
        self.assertTrue(editor.go.isVisible())
        self.assertEqual(editor.key.echoMode(), QLineEdit.Password)
        editor.url.setText("https://example.com/quota")
        editor.key.setText("example-key")
        editor.go.click()
        self.assertEqual(editor.url.text(), GO_URL)
        self.assertEqual(editor.key.text(), "")
        editor.key.setText("go-test")
        self.assertEqual(editor.source(), Source("api", url=GO_URL, key="go-test"))
        editor.url.setText("https://example.com/another")
        self.assertEqual(editor.key.text(), "")
        self.assertFalse(self.select("qoder", "api").go.isVisible())
        self.save.assert_not_called()

    def test_validation_selects_the_provider_and_waits_for_a_correction(self):
        d = self.dialog
        go = self.select("opencode", "api")
        go.go.click()
        qoder = self.select("qoder", "qoder")
        qoder.path.setText("other.exe")
        d.apply()
        self.assertIs(d.stack.currentWidget(), go)
        self.assertIn("API Key", d.error.text())
        go.key.setText("example")
        d.apply()
        self.assertIs(d.stack.currentWidget(), qoder)
        self.assertIn("qodercli.exe", d.error.text())
        self.save.assert_not_called()
        qoder.path.clear()
        d.apply()
        self.save.assert_called_once()

    def test_short_desktop_reaches_new_form_fields(self):
        d = self.dialog
        with patch.object(d, "screen") as screen:
            screen.return_value.availableGeometry.return_value = QRect(0, 0, 640, 360)
            for name, mode in [("opencode", "api"), ("opencode", "opencode"), ("qoder", "qoder")]:
                editor = self.select(name, mode)
                d._warn("请检查数据源")
                self.app.processEvents()
                self.assertLessEqual(d.height(), 360)
                self.assertTrue(d.rect().contains(d.save_button.geometry()))
                field = editor.key if mode == "api" else editor.path
                d.form.ensureWidgetVisible(field)
                bounds = QRect(field.mapTo(d.form.viewport(), field.rect().topLeft()), field.size())
                self.assertTrue(d.form.viewport().rect().contains(bounds))
                self.assertGreaterEqual(editor.hint.height(), editor.hint.heightForWidth(editor.hint.width()))
