"""Preferences and window position are saved separately, outside the checkout."""

import json
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from native import protect, unprotect
from providers import Source, validate_url
from providers.opencode import GO_URL

NAMES = {
    "antigravity": "Antigravity", "codex": "Codex", "workbuddy": "WorkBuddy",
    "opencode": "OpenCode", "qoder": "Qoder",
}
MODES = {
    "mock": "演示数据", "agy": "Antigravity CLI", "codex": "Codex 本地会话",
    "antigravity": "Antigravity 自动检测", "workbuddy": "WorkBuddy 静默刷新",
    "opencode": "OpenCode 本地用量", "qoder": "Qoder CLI",
    "file": "本地 JSON 文件", "api": "自定义 API",
}
SPECIAL = {name: name for name in NAMES}
DATA_DIR = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "QuotaDashboard"


@dataclass
class Preferences:
    minutes: int = 5
    sources: dict[str, Source] = field(default_factory=lambda: {a: Source(a) for a in NAMES})
    show_system_status: bool = True


def check_source(agent: str, src: Source) -> None:
    if (src.mode not in ("mock", "file", "api") and src.mode != SPECIAL.get(agent)
            and (agent, src.mode) != ("antigravity", "agy")):
        raise ValueError("请选择有效的数据源")
    if src.mode == "api" or (src.mode == "workbuddy" and (src.url or src.key)):
        validate_url(src.url, src.key)
    if agent == "opencode" and src.mode == "api" and src.url == GO_URL and not src.key.strip():
        raise ValueError("请填写 OpenCode Go 的 API Key")
    if src.mode == "qoder" and src.path and Path(src.path).name.lower() != "qodercli.exe":
        raise ValueError("请指定 qodercli.exe，或留空自动查找")
    if src.mode == "file" and not src.path.strip():
        raise ValueError("请选择额度 JSON 文件")
    if src.mode in ("agy", "antigravity") and src.path and Path(src.path).name.lower() != "agy.exe":
        raise ValueError("请指定 agy.exe，或留空自动查找")


def _write(path: Path, obj: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", delete=False, dir=path.parent) as f:
        tmp = Path(f.name)
    try:
        tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def save(prefs: Preferences, directory: Path = DATA_DIR) -> None:
    sources = {}
    for agent, src in prefs.sources.items():
        check_source(agent, src)
        data = {"mode": src.mode}
        if src.mode == "api" or (src.mode == "workbuddy" and src.url):
            # Bind the endpoint and its bearer secret together, protecting both.
            data["connection"] = protect(json.dumps([src.url, src.key], ensure_ascii=False))
        elif src.mode != "mock":
            data["path"] = src.path
        sources[agent] = data
    _write(directory / "settings.json", {
        "minutes": prefs.minutes,
        "sources": sources,
        "show_system_status": prefs.show_system_status,
    })


def load(directory: Path = DATA_DIR) -> tuple[Preferences, str]:
    prefs = Preferences()
    path = directory / "settings.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        minutes = data["minutes"]
        if type(minutes) is not int or not 1 <= minutes <= 1440 or not isinstance(data["sources"], dict):
            raise ValueError
    except FileNotFoundError:
        return prefs, ""
    except (OSError, ValueError, KeyError, TypeError):
        return prefs, "无法读取设置，已使用默认的本机数据源。请检查 settings.json。"
    prefs.minutes = minutes
    # Preserve the other settings when upgrading or repairing a malformed flag.
    if isinstance(data.get("show_system_status"), bool):
        prefs.show_system_status = data["show_system_status"]
    errors = []
    for agent, name in NAMES.items():
        # Older installations only stored the providers available at the time.
        # Retain the new providers' local defaults without rewriting saved secrets.
        if agent not in data["sources"] and agent in ("opencode", "qoder"):
            continue
        try:
            entry = data["sources"][agent]
            mode = entry["mode"]
            if not isinstance(mode, str) or mode not in MODES:
                raise ValueError
            if mode == "api" or (mode == "workbuddy" and "connection" in entry):
                url, key = json.loads(unprotect(entry["connection"]))
                if not isinstance(url, str) or not isinstance(key, str):
                    raise ValueError
                source = Source(mode, url=url, key=key)
            else:
                path_value = entry.get("path", "")
                if not isinstance(path_value, str):
                    raise ValueError
                source = Source(mode, path=path_value)
            check_source(agent, source)
            prefs.sources[agent] = source
        except (KeyError, TypeError, ValueError):
            # Show a failure, never plausible mock usage for a broken connection.
            prefs.sources[agent] = Source("api")
            errors.append(name)
    return prefs, ("、".join(errors) + " 的设置无效，请重新配置数据源。" if errors else "")


def save_position(x: int, y: int, directory: Path = DATA_DIR) -> None:
    _write(directory / "position.json", {"x": x, "y": y})


def load_position(directory: Path = DATA_DIR) -> tuple[int, int] | None:
    try:
        data = json.loads((directory / "position.json").read_text(encoding="utf-8"))
        return int(data["x"]), int(data["y"])
    except (OSError, KeyError, TypeError, ValueError, OverflowError):
        return None
