"""OpenCode tests use isolated SQLite fixtures and a simulated Go service."""

import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from providers import opencode
from providers.base import Source


NOW = datetime(2026, 6, 23, 12)


def millis(when):
    return int(when.timestamp() * 1000)


def counters(i, o, provider="openai"):
    return json.dumps({
        "model": {"providerID": provider},
        "tokens": {"input": i, "output": o, "cache": {"read": 100}, "reasoning": 20},
    })


class OpenCodeLocalTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.root / "opencode.db"
        self.db = self.enterContext(closing(sqlite3.connect(self.path)))
        self.db.execute("CREATE TABLE session_message (time_created INTEGER, type TEXT, data TEXT)")
        self.clock = self.enterContext(patch.object(opencode, "datetime", wraps=datetime))
        self.clock.now.return_value = NOW

    def add(self, row, when=NOW, role="assistant"):
        self.db.execute("INSERT INTO session_message VALUES (?, ?, ?)", (millis(when), role, row))
        self.db.commit()

    def read(self, path=None):
        return opencode.fetch(Source("opencode", path=str(path or self.path)))

    def test_same_day_across_sessions_without_cache_reasoning_or_future_events(self):
        start = NOW.replace(hour=0)
        self.add(counters(3000, 500), start - timedelta(milliseconds=1))
        self.add(counters(3000, 500), NOW + timedelta(seconds=1))
        self.add(counters(12, 3), start)
        self.add(counters(30, 2))
        self.add(counters(1000, 100), role="user")
        self.add('{"model": {"providerID": "openai"}}')
        self.add("bad json")
        before = self.path.read_bytes()
        result = self.read(self.root)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual((result.used, result.unit, result.label), (47, "tokens", "今日输入与输出 · OpenAI"))
        self.assertIsNone(result.total)
        self.assertIsNone(result.remaining)
        self.assertIsNone(result.remaining_pct)
        self.assertIsNone(result.reset_at)

    def test_last_active_day_not_mislabeled_as_today_or_as_a_quota(self):
        self.add(counters(100, 3), NOW - timedelta(days=3))
        self.add(counters(8, 4, "private-account"), NOW - timedelta(days=2))
        self.add(counters(10, 20, "private-account"), NOW - timedelta(days=2, hours=2))
        result = self.read()
        self.assertEqual(result.used, 42)
        self.assertIn("2026-06-21", result.label)
        self.assertNotIn("今日", result.label)
        self.assertNotIn("private-account", repr(result))
        self.assertIsNone(result.used_pct)

    def test_no_single_provider_attribution_when_sources_are_mixed(self):
        self.add(counters(100, 25))
        self.add(counters(30, 2, "custom-private"))
        result = self.read()
        self.assertEqual(result.used, 157)
        self.assertEqual(result.label, "今日输入与输出")

    def test_incomplete_counters_are_unknown_but_explicit_zero_is_valid(self):
        for invalid in (True, -12, None, "42", 1.25):
            self.add(counters(invalid, 5))
            self.add(counters(22, invalid))
        with self.assertRaisesRegex(ValueError, "用量记录"):
            self.read()
        self.add(counters(0, 0))
        self.assertEqual(self.read().used, 0)

    def test_legacy_schema_and_active_wal(self):
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("DROP TABLE session_message")
        self.db.execute("CREATE TABLE message(time_created INTEGER, data TEXT)")
        for role in ("assistant", "user"):
            row = {"role": role, "providerID": "google", "tokens": {"input": 40, "output": 2}}
            self.db.execute("INSERT INTO message VALUES (?,?)", (millis(NOW), json.dumps(row)))
        self.db.commit()
        result = self.read()
        self.assertEqual(result.used, 42)
        self.assertIn("Google", result.label)

    def test_missing_or_unrelated_db_never_creates_a_file_or_discloses_its_path(self):
        missing = self.root / "private-path.db"
        with self.assertRaises(ValueError) as err:
            self.read(missing)
        self.assertFalse(missing.exists())
        self.assertNotIn("private-path", str(err.exception))
        missing.write_bytes(b"invalid-private-document")
        with self.assertRaises(ValueError) as err:
            self.read(missing)
        self.assertNotIn("private", str(err.exception))
        self.db.execute("DROP TABLE session_message")
        self.db.commit()
        with self.assertRaisesRegex(ValueError, "数据库"):
            self.read()

    def test_data_home_and_absolute_or_relative_override(self):
        with patch.dict(os.environ, XDG_DATA_HOME=str(self.root), OPENCODE_DB="custom.db"):
            self.assertEqual(Path(opencode.default_opencode_path()), self.root / "opencode" / "custom.db")
            os.environ["OPENCODE_DB"] = str(self.path)
            self.add(counters(3, 7))
            self.assertEqual(opencode.fetch(Source("opencode")).used, 10)


class GoQuotaTests(unittest.TestCase):
    def setUp(self):
        self.read_api = self.enterContext(patch.object(opencode, "_read_api"))
        self.enterContext(patch.object(opencode.time, "time", return_value=NOW.timestamp()))
        self.source = Source("api", url=opencode.GO_URL, key="fake-key")

    def test_three_independent_buckets_and_earliest_constraint(self):
        self.read_api.return_value = json.dumps({"usage": {
            "rolling": {"status": "ok", "percent": 20, "resetsAt": "2026-06-24T10:00:00Z"},
            "weekly": {"status": "rate-limited", "percent": 100, "resetsAt": "2026-06-28T12:00:00Z"},
            "monthly": {"status": "ok", "percent": 66, "resetsAt": "2026-07-01T00:00:00Z"},
        }}).encode()
        result = opencode.fetch(self.source)
        self.assertEqual([(w.period, w.remaining_pct) for w in result.windows],
                         [("5h", 80), ("week", 0), ("month", 34)])
        self.assertEqual(result.period, "week")
        self.assertEqual(result.reset_at, datetime.fromisoformat("2026-06-28T12:00:00+00:00").timestamp())
        self.assertNotIn("fake-key", repr(result))
        self.read_api.assert_called_once_with(self.source)

    def test_expired_invalid_and_missing_values_are_not_invented(self):
        self.read_api.return_value = json.dumps({"usage": {
            "rolling": {"status": "ok", "percent": True},
            "weekly": {"status": "ok", "percent": 90, "resetsAt": "2000-01-01T00:00:00Z"},
            "monthly": {"status": "ok", "percent": 0},
        }}).encode()
        result = opencode.fetch(self.source)
        self.assertEqual(len(result.windows), 1)
        self.assertEqual(result.remaining_pct, 100)
        self.assertIsNone(result.reset_at)
        for raw in (b"fake-key", b'{"usage": {}}', b'{"usage": null}', b"[]", b"{}"):
            self.read_api.return_value = raw
            with self.assertRaises(ValueError) as err:
                opencode.fetch(self.source)
            self.assertNotIn("fake-key", str(err.exception))

    def test_requires_explicit_key_and_exact_url(self):
        with self.assertRaisesRegex(ValueError, "API Key"):
            opencode.fetch(Source("api", url=opencode.GO_URL))
        custom = Source("api", url="https://example.org/inference/go/v1/usage")
        with patch.object(opencode, "fetch_json") as generic:
            opencode.fetch(custom)
            generic.assert_called_once_with(custom)
        self.read_api.assert_not_called()

    def test_standard_json_export_is_supported(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp, "usage.json")
            path.write_text('{"remaining_pct":63}', encoding="utf-8")
            self.assertEqual(opencode.fetch(Source("file", str(path))).remaining_pct, 63)
