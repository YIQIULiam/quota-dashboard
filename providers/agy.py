"""Antigravity CLI quota query. Never pass prompts or credentials to the CLI."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from functools import lru_cache
from pathlib import Path

from .base import Reading, local_path, most_constrained, parse_reset


def _candidates():
    local = os.environ.get("LOCALAPPDATA")
    if local:
        yield Path(local) / "QuotaDashboard" / "bin" / "agy.exe"
    yield Path.home() / ".gemini" / "bin" / "agy.exe"
    if local:
        yield Path(local) / "agy" / "bin" / "agy.exe"
    on_path = shutil.which("agy.exe")
    if on_path:
        yield Path(on_path)


def _executable(path: str) -> Path:
    explicit = bool(path.strip())
    for file in [local_path(path)] if explicit else _candidates():
        if not file.is_absolute() or file.drive.startswith("\\\\") or file.name.casefold() != "agy.exe":
            continue
        try:
            resolved = file.resolve(strict=True)
            if (not resolved.drive.startswith("\\\\") and resolved.name.casefold() == "agy.exe"
                    and resolved.is_file() and (explicit or resolved.parent != Path.cwd().resolve())):
                return resolved
        except (RuntimeError, OSError):
            continue
    raise ValueError("未找到本机 agy.exe，请指定完整路径")


@lru_cache(maxsize=8)
def _verify(exe: Path, file_id: int, size: int, modified_ns: int) -> None:
    # Successful checks are cached only for the same file version. No shell
    # interpolation of user paths, no signing result or private data in output.
    shell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    check = (
        "$ErrorActionPreference='Stop'; "
        # An inherited PowerShell 7 module path may shadow Windows PowerShell.
        r'Import-Module "$PSHOME\Modules\Microsoft.PowerShell.Security\Microsoft.PowerShell.Security.psd1"; '
        "$s=Get-AuthenticodeSignature -LiteralPath $env:QUOTA_AGY_FILE; "
        "if ($s.Status -eq 'Valid' -and $s.SignerCertificate.Subject -match '(^|,\\s*)O=Google LLC(,|$)') "
        "{ exit 0 } else { exit 1 }"
    )
    try:
        result = subprocess.run(
            [str(shell), "-NoProfile", "-NonInteractive", "-Command", check],
            env={**os.environ, "QUOTA_AGY_FILE": str(exe)}, shell=False, timeout=10,
            cwd=shell.parent, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError("无法验证 agy.exe 数字签名，请检查 Windows PowerShell") from None
    if result.returncode:
        raise ValueError("agy.exe 未通过 Google 数字签名验证")


def _check_signature(exe: Path) -> tuple[int, int, int]:
    try:
        stat = exe.stat()
    except OSError:
        raise ValueError("请检查 agy.exe 的安装路径") from None
    identity = (stat.st_ino, stat.st_size, stat.st_mtime_ns)
    _verify(exe, *identity)
    return identity


def _query(exe: Path, *args: str) -> bytes:
    try:
        result = subprocess.run(
            [str(exe), *args], cwd=exe.parent, shell=False,
            timeout=4 if args == ("--version",) else 25,
            env={**os.environ, "AGY_CLI_DISABLE_AUTO_UPDATE": "true"},
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired:
        raise ValueError("Antigravity CLI 超时，请检查登录和网络") from None
    except OSError:
        raise ValueError("无法运行 agy.exe，请检查路径和权限") from None
    if result.returncode:
        raise ValueError("请检查 agy 版本、账号登录和网络")
    if len(result.stdout) > 256 * 1024:
        raise ValueError("Antigravity CLI 输出过大")
    return result.stdout


def _window(bucket: dict, now: float) -> Reading | None:
    left = bucket.get("remaining_fraction")
    if type(left) not in (int, float) or not 0 <= left <= 1:
        return None
    # Unused windows can carry the Unix epoch as a placeholder.
    stamp = bucket.get("reset_time")
    try:
        reset = None if stamp == "1970-01-01T00:00:00Z" else parse_reset(stamp)
    except ValueError:
        return None
    if reset is not None and reset <= now:
        return None
    prefix, _, suffix = str(bucket.get("id", "")).partition("-")
    group = {"gemini": "Gemini", "3p": "Claude & GPT"}.get(prefix, "")
    window = str(bucket.get("window") or suffix)
    period = {"5h": "5h", "weekly": "week"}.get(window, "")
    label = group or "模型组"
    if period:
        label += " · " + ("周" if period == "week" else "5h")
    return Reading(round(100 - left * 100, 12), reset, label=label, group=group, period=period)


def _parse_windows(raw: bytes) -> list[Reading]:
    try:
        payload = json.loads(raw.decode("utf-8-sig"))
        if payload.get("status", "SUCCESS") != "SUCCESS":
            raise ValueError
        groups = payload["command"]["data"]["groups"]
        if not isinstance(groups, list):
            raise ValueError
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        raise ValueError("无法解析 agy usage 的额度数据") from None

    now = time.time()
    windows = []
    for group in groups:
        if not isinstance(group, dict) or not isinstance(group.get("buckets"), list):
            continue
        for bucket in group["buckets"]:
            if isinstance(bucket, dict):
                reading = _window(bucket, now)
                if reading:
                    windows.append(reading)
    if not windows:
        raise ValueError("agy 未返回有效的百分比额度")
    return windows


def _parse(raw: bytes) -> Reading:
    return most_constrained(_parse_windows(raw))


def read_windows(path: str = "") -> list[Reading]:
    exe = _executable(path)
    checked = _check_signature(exe)
    version = re.search(rb"\b[vV]?(\d{1,4})\.(\d{1,4})\.(\d{1,4})\b", _query(exe, "--version"))
    current = tuple(map(int, version.groups())) if version else ()
    if current < (1, 1, 11):
        raise ValueError("需要 Antigravity CLI 1.1.11 或更新版本")
    # Starting with 1.1.11, /usage is a built-in read-only command in print
    # mode. Earlier clients could send it to the model. Never run it on those.
    args = ("usage", "--json") if current >= (1, 5, 22) else ("-p", "/usage", "--output-format", "json")
    if _check_signature(exe) != checked:
        raise ValueError("agy.exe 已更换，请重新刷新")
    return _parse_windows(_query(exe, *args))


def fetch_agy(path: str = "") -> Reading:
    # Preserve each bucket for the card while selecting the minimum for the capsule.
    return most_constrained(read_windows(path))
