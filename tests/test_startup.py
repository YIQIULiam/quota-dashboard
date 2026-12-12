"""All startup tests replace winreg before exercising either public function."""

import sys
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import MagicMock, patch

import startup


class StartupTests(unittest.TestCase):
    def setUp(self):
        self.api = MagicMock()
        self.api.REG_SZ = 1
        self.values = {"OtherApp": ("unchanged", 1)}
        self.api.OpenKey.return_value = nullcontext(self.values)
        self.api.CreateKeyEx.return_value = nullcontext(self.values)

        def read(key, name):
            if name not in key:
                raise FileNotFoundError
            return key[name]

        def write(key, name, reserved, kind, value):
            key[name] = (value, kind)

        def remove(key, name):
            if name not in key:
                raise FileNotFoundError
            del key[name]

        self.api.QueryValueEx.side_effect = read
        self.api.SetValueEx.side_effect = write
        self.api.DeleteValue.side_effect = remove
        self.root = Path.cwd() / "测试 path"
        self.python = self.root / "env" / "python.exe"
        self.pythonw = self.python.with_name("pythonw.exe")
        self.script = self.root / "main.py"
        self.exe = self.root / "dist" / "QuotaDashboard" / "QuotaDashboard.exe"
        self.files = {self.pythonw, self.script}
        for target in [
            patch.object(startup, "winreg", self.api),
            patch.object(startup, "_ROOT", self.root),
            patch.object(sys, "executable", str(self.python)),
            patch.object(sys, "frozen", False, create=True),
            patch.object(Path, "is_file", lambda path: path in self.files),
        ]:
            target.start()
            self.addCleanup(target.stop)

    def test_registry_scope_and_idempotent_removal(self):
        path = r"Software\Microsoft\Windows\CurrentVersion\Run"
        self.assertFalse(startup.is_enabled())
        self.api.OpenKey.assert_called_once_with(
            self.api.HKEY_CURRENT_USER, path, 0, self.api.KEY_QUERY_VALUE
        )
        startup.set_enabled(False)
        self.api.CreateKeyEx.assert_not_called()
        startup.set_enabled(True)
        self.api.CreateKeyEx.assert_called_once_with(
            self.api.HKEY_CURRENT_USER, path, 0, self.api.KEY_SET_VALUE
        )
        self.assertEqual(self.values["QuotaDashboard"], (f'"{self.pythonw}" "{self.script}"', 1))
        self.assertTrue(startup.is_enabled())
        startup.set_enabled(False)
        startup.set_enabled(False)
        self.assertEqual(self.values, {"OtherApp": ("unchanged", 1)})
        self.assertFalse(startup.is_enabled())

    def test_package_preferred_and_stale_entry_repaired(self):
        self.files.add(self.exe)
        self.values["QuotaDashboard"] = ('"old/path/QuotaDashboard.exe"', 1)
        self.assertFalse(startup.is_enabled())
        self.api.SetValueEx.assert_not_called()
        startup.set_enabled(True)
        self.assertEqual(self.values["QuotaDashboard"], (f'"{self.exe}"', 1))
        self.assertTrue(startup.is_enabled())
        self.files.remove(self.exe)
        self.assertFalse(startup.is_enabled())
        startup.set_enabled(True)
        self.assertEqual(self.values["QuotaDashboard"], (f'"{self.pythonw}" "{self.script}"', 1))

    def test_frozen_uses_the_running_executable(self):
        actual = self.root / "Portable copy" / "QuotaDashboard.exe"
        self.files.update({actual, self.exe})
        with patch.object(sys, "frozen", True), patch.object(sys, "executable", str(actual)):
            startup.set_enabled(True)
            self.assertEqual(self.values["QuotaDashboard"], (f'"{actual}"', 1))
            self.assertTrue(startup.is_enabled())
            self.files.remove(actual)
            self.assertFalse(startup.is_enabled())
            with self.assertRaisesRegex(ValueError, "未找到"):
                startup.set_enabled(True)

    def test_missing_registry_key_and_targets(self):
        self.api.OpenKey.side_effect = FileNotFoundError
        self.assertFalse(startup.is_enabled())
        startup.set_enabled(False)
        self.files.clear()
        with self.assertRaisesRegex(ValueError, "未找到"):
            startup.set_enabled(True)
        self.api.CreateKeyEx.assert_not_called()

    def test_oversize_command_rejected_before_writing(self):
        with patch.object(startup, "_commands", return_value=iter(["x" * 261])):
            with self.assertRaisesRegex(ValueError, "260"):
                startup.set_enabled(True)
        self.api.CreateKeyEx.assert_not_called()

    def test_permission_errors_are_localized(self):
        self.api.OpenKey.side_effect = PermissionError("private details")
        self.api.CreateKeyEx.side_effect = PermissionError("private details")
        for operation in (startup.is_enabled, lambda: startup.set_enabled(False),
                          lambda: startup.set_enabled(True)):
            with self.assertRaisesRegex(ValueError, "注册表权限") as error:
                operation()
            self.assertNotIn("private details", str(error.exception))
