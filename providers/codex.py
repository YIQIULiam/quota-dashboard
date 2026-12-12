"""Read only Codex token_count snapshots, never infer quotas from token totals."""

from __future__ import annotations

import heapq
import json
import os
import time
from collections.abc import Iterator
from pathlib import Path

from .base import Reading, Source, fetch_json, local_path, most_constrained, parse_reset, percent

_TAIL_BYTES = 2 * 1024 * 1024
_MAX_FILES = 20


def default_codex_path() -> str:
    home = os.environ.get("CODEX_HOME") or str(Path.home() / ".codex")
    return str(Path(home) / "sessions")


def _logs(root: Path) -> Iterator[tuple[float, Path]]:
    # Restrict traversal to Codex's YYYY/MM/DD layout even if given a drive root.
    for directory, children, files in os.walk(root):
        folder = Path(directory)
        depth = len(folder.relative_to(root).parts)
        children[:] = [name for name in children
                       if depth < 3 and name.isdigit() and len(name) in (2, 4)]
        for filename in files:
            if not filename.lower().endswith(".jsonl"):
                continue
            path = folder / filename
            try:
                yield path.stat().st_mtime, path
            except OSError:
                continue


def _recent(root: Path) -> list[tuple[float, Path]]:
    try:
        if root.is_file() and root.suffix.lower() == ".jsonl":
            return [(root.stat().st_mtime, root)]
        if root.is_dir():
            return heapq.nlargest(_MAX_FILES, _logs(root))
    except OSError:
        pass
    raise ValueError("请指定 Codex sessions 目录或 .jsonl 文件")


def _snapshot(path: Path, modified: float) -> tuple[float, dict] | None:
    # A rollout can be many megabytes, and its last line may still be in flight.
    try:
        with path.open("rb") as stream:
            size = stream.seek(0, os.SEEK_END)
            stream.seek(max(0, size - _TAIL_BYTES))
            lines = stream.read(_TAIL_BYTES).splitlines()
    except OSError:
        return None

    for line in reversed(lines):
        if b'"rate_limits"' not in line or b'"token_count"' not in line:
            continue
        try:
            event = json.loads(line)
            if not isinstance(event, dict) or event.get("type") != "event_msg":
                continue
            payload = event.get("payload")
            if not isinstance(payload, dict) or payload.get("type") != "token_count":
                continue
            limits = payload.get("rate_limits")
            if not isinstance(limits, dict) or limits.get("limit_id") not in (None, "codex"):
                continue  # Do not mix model-specific quotas into the main quota.
            if not (limits.get("primary") or limits.get("secondary")):
                continue
            return parse_reset(event.get("timestamp")) or modified, limits
        except (ValueError, RecursionError):
            continue
    return None


def _label(minutes: object, name: str) -> str:
    if type(minutes) is not int or not 0 < minutes <= 525600:
        return "主窗口" if name == "primary" else "副窗口"
    if minutes % 1440 == 0:
        return f"{minutes // 1440} 天"
    if minutes % 60 == 0:
        return f"{minutes // 60} 小时"
    return f"{minutes} 分钟"


def read_sessions(path: str) -> Reading:
    root = local_path(path.strip() or default_codex_path())
    # Compare event timestamps, not just file mtimes (resumed sessions can be older).
    latest = None
    for modified, file in _recent(root):
        if latest and modified < latest[0]:
            break
        snapshot = _snapshot(file, modified)
        if snapshot and (not latest or snapshot[0] > latest[0]):
            latest = snapshot
    if not latest:
        raise ValueError("未找到 Codex 额度快照，请先完成一次对话")

    captured, limits = latest
    now = time.time()
    cached = now - captured > 15 * 60
    windows = []
    expired = False
    for name in ("primary", "secondary"):
        window = limits.get(name)
        if not isinstance(window, dict):
            continue
        try:
            used = percent(window.get("used_percent"))
            reset = parse_reset(window.get("resets_at"))
        except ValueError:
            continue
        if reset is not None and reset <= now:
            expired = True
            continue
        # Weekly-only plans can report 10080 minutes in the primary slot.
        minutes = window.get("window_minutes")
        period = {300: "5h", 10080: "week"}.get(minutes, "") if type(minutes) is int else ""
        label = _label(minutes, name)
        if cached:
            label += " · 快照"
        windows.append(Reading(used, reset, label=label, period=period, cached=cached))
    if not windows:
        if expired:
            raise ValueError("Codex 额度快照已过期，请完成一次新对话")
        raise ValueError("Codex 额度快照格式无法识别")
    # Surface the most constrained live window and its matching reset time.
    return most_constrained(windows)


def fetch(source: Source) -> Reading:
    if source.mode == "codex":
        return read_sessions(source.path)
    return fetch_json(source)
