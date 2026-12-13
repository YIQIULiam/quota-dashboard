"""OpenCode Go quotas, or usage recorded by the local OpenCode client."""

from __future__ import annotations

import json
import os
import sqlite3
import time
from contextlib import closing
from datetime import datetime
from pathlib import Path

from .base import (
    Reading, Source, _read_api, fetch_json, local_path, most_constrained, parse_reset, percent,
)

GO_URL = "https://opencode.ai/inference/go/v1/usage"
_METERS = (("rolling", "5h", "5h 限额"), ("weekly", "week", "周限额"), ("monthly", "month", "月限额"))
_PROVIDERS = {
    "openai": "OpenAI", "anthropic": "Anthropic", "google": "Google",
    "opencode": "OpenCode", "opencode-go": "OpenCode Go", "deepseek": "DeepSeek",
    "github-copilot": "Copilot", "openrouter": "OpenRouter",
}


def default_opencode_path() -> str:
    base = Path(os.getenv("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    # OpenCode resolves a relative override inside its data directory.
    return str(base / "opencode" / (os.getenv("OPENCODE_DB") or "opencode.db"))


def _go_quota(source: Source) -> Reading:
    """https://opencode.ai/docs/console/go/#usage reports percentages consumed."""
    if not source.key.strip():
        raise ValueError("请填写 OpenCode Go 的 API Key")
    raw = _read_api(source)
    try:
        meters = json.loads(raw.decode("utf-8-sig"))["usage"]
        if not isinstance(meters, dict):
            raise ValueError
    except (ValueError, TypeError, KeyError, RecursionError):
        raise ValueError("无法解析 OpenCode Go 额度") from None
    now = time.time()
    readings = []
    for name, period, label in _METERS:
        item = meters.get(name)
        if not isinstance(item, dict) or item.get("status") not in ("ok", "rate-limited"):
            continue
        try:
            used = percent(item.get("percent"))
            reset = parse_reset(item.get("resetsAt"))
        except ValueError:
            continue
        if reset is None or reset > now:
            readings.append(Reading(used, reset, label=label, period=period))
    if not readings:
        raise ValueError("OpenCode Go 没有有效的额度周期")
    return most_constrained(readings)


def _daily_usage(db: sqlite3.Connection, now: datetime) -> Reading:
    # Do not use session totals. A session can span multiple local calendar days.
    # SQL returns dates, counters and allowlisted provider names only.
    tables = {row[0] for row in db.execute(
        "SELECT name FROM sqlite_schema WHERE type='table' AND name IN ('session_message','message')"
    )}
    if "session_message" in tables:  # OpenCode 2
        table = "session_message"
        role = "type='assistant'"
        provider_path = "$.model.providerID"
    elif "message" in tables:  # OpenCode 1
        table = "message"
        role = "json_extract(data, '$.role')='assistant'"
        provider_path = "$.providerID"
    else:
        raise ValueError("无法识别 OpenCode 数据库")

    # Both versions store local creation times as Unix milliseconds. Ignore
    # incomplete/failed events, without treating missing token counts as zero.
    valid = f"""
        FROM {table}
        WHERE time_created BETWEEN ? AND ? AND json_valid(data) AND {role}
          AND json_type(data,'$.tokens.input')='integer'
          AND json_type(data,'$.tokens.output')='integer'
          AND json_extract(data,'$.tokens.input') >= 0
          AND json_extract(data,'$.tokens.output') >= 0
    """
    end = int(now.timestamp() * 1000)
    last = db.execute("SELECT time_created " + valid + " ORDER BY time_created DESC LIMIT 1",
                      (946684800000, end)).fetchone()
    if not last:
        raise ValueError("未找到 OpenCode 的有效用量记录")
    day = datetime.fromtimestamp(last[0] / 1000)
    start = int(day.replace(hour=0, minute=0, second=0, microsecond=0).timestamp() * 1000)
    names = ",".join("?" for _ in _PROVIDERS)
    provider, count = db.execute(f"""
        SELECT CASE WHEN MIN(provider) = MAX(provider) AND MIN(provider) IN ({names})
                    THEN MIN(provider) END,
               SUM(n)
        FROM (
            SELECT COALESCE(json_extract(data, '{provider_path}'), '') AS provider,
                   json_extract(data, '$.tokens.input') + json_extract(data, '$.tokens.output') AS n
            {valid}
        )
    """, (*_PROVIDERS, start, last[0])).fetchone()
    if type(count) is not int:
        raise ValueError("OpenCode 用量记录无效")
    prefix = "今日" if day.date() == now.date() else day.strftime("%Y-%m-%d ")
    label = prefix + "输入与输出"
    if provider:
        label += " · " + _PROVIDERS[provider]
    # Usage is informational. A provider name does not identify a subscription.
    return Reading(None, used=count, unit="tokens", label=label)


def _read_local(path: str) -> Reading:
    file = local_path(path.strip() or default_opencode_path())
    try:
        if file.is_dir():
            file /= "opencode.db"
        if not file.is_file():
            raise ValueError("请指定 OpenCode 的 opencode.db 文件")
        # mode=ro sees active WAL writes. immutable=1 would omit recent usage.
        with closing(sqlite3.connect(file.absolute().as_uri() + "?mode=ro", uri=True, timeout=.5)) as db:
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA trusted_schema=OFF")
            deadline = time.monotonic() + 3
            db.set_progress_handler(lambda: time.monotonic() > deadline, 10000)
            db.execute("BEGIN")
            return _daily_usage(db, datetime.now())
    except (OSError, sqlite3.Error, OverflowError, TypeError):
        raise ValueError("无法读取 OpenCode 用量，请检查数据库和访问权限") from None


def fetch(source: Source) -> Reading:
    if source.mode == "opencode":
        return _read_local(source.path)
    if source.mode == "api" and source.url == GO_URL:
        return _go_quota(source)
    return fetch_json(source)
