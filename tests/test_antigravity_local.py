"""Exercise native discovery and CLI protocol selection without real accounts."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from providers import Source, fetch
from providers.agy import _check_signature, _executable, _verify
from providers.antigravity import read_windows
from tests.test_agy import response


class LocalAntigravityTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.exe = self.home / ".gemini" / "bin" / "agy.exe"
        self.exe.parent.mkdir(parents=True)
        self.exe.touch()
        self.addCleanup(_verify.cache_clear)

    def test_discovery_without_path_environment(self):
        with patch.object(Path, "home", return_value=self.home), \
                patch.dict(os.environ, LOCALAPPDATA=str(self.home)), \
                patch("providers.agy.shutil.which", return_value=None):
            self.assertEqual(_executable(""), self.exe.resolve())
            private = self.home / "QuotaDashboard" / "bin" / "agy.exe"
            private.parent.mkdir(parents=True)
            private.touch()
            self.assertEqual(_executable(""), private.resolve())
            self.assertEqual(_executable(str(self.exe)), self.exe.resolve())

    @patch("providers.agy.subprocess.run")
    def test_unverified_executable_is_never_started(self, run):
        run.return_value = subprocess.CompletedProcess([], 1)
        with self.assertRaisesRegex(ValueError, "签名"):
            fetch("antigravity", Source("antigravity", str(self.exe)))
        self.assertEqual(run.call_count, 1)
        self.assertEqual(Path(run.call_args.args[0][0]).name, "powershell.exe")
        self.assertNotIn(str(self.exe), run.call_args.args[0][-1])

    @patch("providers.agy.subprocess.run")
    def test_signature_cache_follows_file_changes(self, run):
        run.return_value = subprocess.CompletedProcess([], 0)
        _check_signature(self.exe)
        _check_signature(self.exe)
        self.assertEqual(run.call_count, 1)
        self.exe.write_bytes(b"Updated")
        _check_signature(self.exe)
        self.assertEqual(run.call_count, 2)

    @patch("providers.agy._check_signature", return_value=(1, 1, 1))
    @patch("providers.agy._query")
    def test_read_only_command_for_older_versions(self, query, _):
        for version in [b"1.1.11", b"v1.5.19", b"1.5.21"]:
            query.side_effect = [version, response(
                {"id": "gemini-5h", "window": "5h", "remaining_fraction": 0.95},
                {"id": "3p-weekly", "window": "weekly", "remaining_fraction": 0.5},
            )]
            windows = read_windows(str(self.exe))
            self.assertEqual([w.used_pct for w in windows], [5, 50])
            self.assertEqual([(w.group, w.period) for w in windows],
                             [("Gemini", "5h"), ("Claude & GPT", "week")])
            self.assertEqual(query.call_args.args[1:], ("-p", "/usage", "--output-format", "json"))

    @patch("providers.agy._check_signature", return_value=(1, 1, 1))
    @patch("providers.agy._query")
    def test_auto_mode_new_cli_and_unknown_version(self, query, _):
        source = Source("antigravity", path=str(self.exe))
        query.side_effect = [b"1.5.30", response({"id": "gemini-5h", "remaining_fraction": 0.5})]
        result = fetch("antigravity", source)
        self.assertEqual(result.used_pct, 50)
        self.assertEqual(len(result.windows), 1)
        self.assertEqual((result.group, result.period), ("Gemini", "5h"))
        self.assertEqual(query.call_args.args[1:], ("usage", "--json"))
        query.reset_mock()
        query.side_effect = [b"unknown"]
        with self.assertRaisesRegex(ValueError, "1.1.11"):
            fetch("antigravity", source)
        query.assert_called_once()

    @patch("providers.agy._check_signature", side_effect=[(1, 1, 1), (2, 2, 2)])
    @patch("providers.agy._query", return_value=b"1.5.30")
    def test_auto_update_between_checks_aborts_safely(self, query, _):
        with self.assertRaisesRegex(ValueError, "更换"):
            read_windows(str(self.exe))
        query.assert_called_once()
