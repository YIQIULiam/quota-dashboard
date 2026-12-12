"""Exercise real-format CLI responses without contacting a user's account."""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from providers import Source, fetch
from providers.agy import _executable, _parse, fetch_agy


def response(*buckets):
    groups = [{"buckets": [row]} for row in buckets]
    return json.dumps({"status": "SUCCESS", "command": {"name": "usage", "data": {"groups": groups}}}).encode()


class AntigravityTests(unittest.TestCase):
    def test_most_constrained_live_window_keeps_its_own_reset(self):
        usage = _parse(response(
            {"id": "gemini-5h", "window": "5h", "remaining_fraction": 0.9},
            {"id": "3p-weekly", "window": "weekly", "remaining_fraction": 0.17,
             "reset_time": "2100-01-01T00:00:00Z"},
            {"remaining_fraction": 0.01, "reset_time": "2001-01-01T00:00:00Z"},
        ))
        self.assertEqual((usage.used_pct, usage.reset_at, usage.label), (83, 4102444800, "Claude & GPT · 周"))
        self.assertEqual((usage.group, usage.period, usage.remaining_pct), ("Claude & GPT", "week", 17))
        self.assertEqual(len(usage.windows), 2)

    def test_all_periods_and_groups_keep_their_own_remaining_values(self):
        usage = _parse(response(
            {"id": "gemini-weekly", "window": "weekly", "remaining_fraction": 0.612345678901234},
            {"id": "gemini-5h", "window": "5h", "remaining_fraction": 0.3},
            {"id": "3p-weekly", "window": "weekly", "remaining_fraction": 0.1},
            {"id": "3p-5h", "window": "5h", "remaining_fraction": 1},
        ))
        values = {(w.group, w.period): w.remaining_pct for w in usage.windows}
        self.assertEqual(len(values), 4)
        self.assertAlmostEqual(values["Gemini", "week"], 61.2345678901234, places=11)
        self.assertEqual(values["Gemini", "5h"], 30)
        self.assertEqual(values["Claude & GPT", "week"], 10)
        self.assertEqual(values["Claude & GPT", "5h"], 100)
        self.assertEqual(usage.remaining_pct, 10)

    def test_partial_snapshot_uses_explicit_id_without_filling_missing_windows(self):
        usage = _parse(response(
            {"id": "3p-5h", "remaining_fraction": 0.0},
            {"id": "gemini-weekly", "remaining_count": 8},
        ))
        self.assertEqual(len(usage.windows), 1)
        only = usage.windows[0]
        self.assertEqual((only.group, only.period, only.remaining_pct), ("Claude & GPT", "5h", 0))
        self.assertIsNone(only.reset_at)

    def test_full_unused_and_empty_buckets(self):
        full = _parse(response({"remaining_fraction": 1, "reset_time": "1970-01-01T00:00:00Z"}))
        self.assertEqual((full.used_pct, full.reset_at), (0, None))
        self.assertEqual(_parse(response({"remaining_fraction": 0})).used_pct, 100)

    def test_no_fabricated_percentage(self):
        invalid = [response({"remaining_fraction": v}) for v in (True, None, -1, 2, "0.75", float("nan"))]
        invalid += [response({"remaining_count": 50}), response(), b"[]", b"no json", b"\xff"]
        for raw in invalid:
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                _parse(raw)

    @patch("providers.agy._check_signature")
    @patch("providers.agy.subprocess.run")
    def test_trusted_executable_and_fixed_commands(self, run, _):
        with tempfile.TemporaryDirectory() as folder:
            exe = Path(folder, "agy.exe")
            exe.touch()
            run.side_effect = [
                subprocess.CompletedProcess([], 0, b"Antigravity CLI v1.5.22\n"),
                subprocess.CompletedProcess([], 0, response({"remaining_fraction": 0.3})),
            ]
            item = fetch("antigravity", Source(mode="agy", path=str(exe)))
            self.assertEqual(item.used_pct, 70)
            self.assertEqual([c.args[0] for c in run.call_args_list], [
                [str(exe.resolve()), "--version"], [str(exe.resolve()), "usage", "--json"]
            ])
            for call in run.call_args_list:
                self.assertFalse(call.kwargs["shell"])
                self.assertGreater(call.kwargs["timeout"], 0)
                self.assertEqual(call.kwargs["stdin"], subprocess.DEVNULL)
                self.assertEqual(call.kwargs["env"]["AGY_CLI_DISABLE_AUTO_UPDATE"], "true")
            with patch("providers.agy._candidates", return_value=[exe]), \
                    patch.object(Path, "cwd", return_value=exe.parent):
                with self.assertRaises(ValueError):
                    _executable("")

    @patch("providers.agy._check_signature")
    @patch("providers.agy._executable", return_value=Path("agy.exe"))
    @patch("providers.agy.subprocess.run")
    def test_refuse_old_clients_and_redact_errors(self, run, _exe, _check):
        run.return_value = subprocess.CompletedProcess([], 0, b"1.1.10\n")
        with self.assertRaisesRegex(ValueError, "1.1.11"):
            fetch_agy()
        self.assertEqual(run.call_count, 1)
        run.side_effect = subprocess.TimeoutExpired("secret", 8)
        with self.assertRaisesRegex(ValueError, "超时") as error:
            fetch_agy()
        self.assertNotIn("secret", str(error.exception))

    @patch("providers.agy.subprocess.run")
    def test_paths_must_be_local_absolute_executables(self, run):
        for value in ("agy.exe", r"C:\bin\agy.cmd", r"\\host\share\agy.exe", "agy.exe --prompt"):
            with self.subTest(path=value), self.assertRaises(ValueError):
                fetch_agy(value)
        self.assertEqual(run.call_count, 0)
