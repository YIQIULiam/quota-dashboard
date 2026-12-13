"""Read Qoder account credits through a short-lived, signed CLI SDK process.

The three daemon v2 frames follow the public qoder-agent-sdk 1.0.18 protocol.
No agent session is opened and no messages, prompts or login material are sent.
https://docs.qoder.com/zh/cli/sdk/cost-usage
"""

from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import threading
import time
from functools import lru_cache
from pathlib import Path

from .base import Reading, Source, fetch_json, local_path, most_constrained, parse_reset, percent

_HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_TIMEOUT = 18
_FRAME_LIMIT = 128 * 1024
_BAD_REPLY = "Qoder CLI 额度响应无效"
_CHECK_LOGIN = "无法查询额度，请检查 Qoder CLI 登录和网络"


def _candidates():
    local = os.environ.get("LOCALAPPDATA")
    if local:
        winget = Path(local) / "Microsoft" / "WinGet"
        yield winget / "Links" / "qodercli.exe"
        yield from (winget / "Packages").glob("Alibaba.QoderCLI_*/qodercli.exe")
    yield Path.home() / ".qoder" / "bin" / "qodercli.exe"
    yield Path.home() / ".local" / "bin" / "qodercli.exe"
    on_path = shutil.which("qodercli.exe")
    if on_path:
        yield Path(on_path)


def _executable(path: str) -> Path:
    explicit = bool(path.strip())
    for file in [local_path(path)] if explicit else _candidates():
        if not file.is_absolute() or file.drive.startswith("\\\\") or file.name.lower() != "qodercli.exe":
            continue
        try:
            resolved = file.resolve(strict=True)
            if (not resolved.drive.startswith("\\\\") and resolved.name.lower() == "qodercli.exe"
                    and resolved.is_file() and (explicit or resolved.parent != Path.cwd().resolve())):
                return resolved
        except (RuntimeError, OSError):
            continue
    raise ValueError("未找到 Qoder CLI，请指定 qodercli.exe 完整路径")


@lru_cache(maxsize=4)
def _verify(exe: Path, identity: tuple[int, int, int]) -> None:
    # Cache successful verification for this file version only.
    shell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    script = (
        "$ErrorActionPreference='Stop'; "
        r'Import-Module "$PSHOME\Modules\Microsoft.PowerShell.Security\Microsoft.PowerShell.Security.psd1"; '
        "$s=Get-AuthenticodeSignature -LiteralPath $env:QUOTA_CLI_PATH; "
        "$p=[System.Diagnostics.FileVersionInfo]::GetVersionInfo($env:QUOTA_CLI_PATH); "
        "if ($s.Status -eq 'Valid' -and $p.ProductName -eq 'Qoder CLI' -and "
        r"$s.SignerCertificate.Subject -match '(^|,\s*)O=BRIGHT ZENITH PRIVATE LIMITED(,|$)') "
        "{ exit 0 } else { exit 1 }"
    )
    try:
        result = subprocess.run(
            [str(shell), "-NoProfile", "-NonInteractive", "-Command", script],
            env={**os.environ, "QUOTA_CLI_PATH": str(exe)}, cwd=shell.parent,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=_HIDDEN, shell=False, timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError("无法验证 Qoder CLI 签名，请检查 Windows PowerShell") from None
    if result.returncode:
        raise ValueError("Qoder CLI 未通过官方签名验证")


def _identity(exe: Path) -> tuple[int, int, int]:
    stat = exe.stat()
    return stat.st_ino, stat.st_size, stat.st_mtime_ns


def _send(proc, name: str, **params) -> None:
    frame = {"type": "control_request", "request_id": name, "request": {"type": "daemon." + name, **params}}
    proc.stdin.write((json.dumps(frame) + "\n").encode("utf-8"))
    proc.stdin.flush()


def _response(proc, name: str) -> dict:
    for _ in range(8):
        line = proc.stdout.readline(_FRAME_LIMIT + 1)
        if not line or len(line) > _FRAME_LIMIT:
            break
        try:
            frame = json.loads(line)
        except (ValueError, RecursionError):
            break
        if not isinstance(frame, dict):
            break
        if frame.get("type") == "keep_alive":
            continue
        reply = frame.get("response")
        if (frame.get("type") != "control_response" or not isinstance(reply, dict)
                or reply.get("request_id") != name):
            break
        if reply.get("subtype") != "success":
            raise ValueError(_CHECK_LOGIN)
        result = reply.get("response")
        if isinstance(result, dict):
            return result
        break
    raise ValueError(_BAD_REPLY)


def _read_usage(proc) -> dict:
    # The CLI manages its own login. Do not open, enumerate or resume sessions.
    _send(proc, "initialize", daemon_protocol_version=2, sdk_version="1.0.18",
          capabilities=["multi_session_v2"], auth={"type": "qodercli"})
    init = _response(proc, "initialize")
    capabilities = init.get("capabilities")
    if (init.get("daemon_protocol_version") != 2 or not isinstance(capabilities, list)
            or "daemon_queries_v1" not in capabilities):
        raise ValueError("当前 Qoder CLI 不支持额度查询，请更新 CLI")
    _send(proc, "get_usage_info")
    usage = _response(proc, "get_usage_info").get("usage")
    if not isinstance(usage, dict):
        raise ValueError(_CHECK_LOGIN)
    return usage


def _query(exe: Path) -> dict:
    try:
        checked = _identity(exe)
        _verify(exe, checked)
        if checked != _identity(exe):
            raise ValueError("Qoder CLI 已更换，请重新刷新")
        with subprocess.Popen(
            [str(exe), "--sdk"], cwd=exe.parent, shell=False, creationflags=_HIDDEN,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        ) as proc:
            # Bound blocking pipe reads on Windows, including a silent or hung CLI.
            timed_out = threading.Event()

            def interrupt():
                timed_out.set()
                proc.kill()

            timer = threading.Timer(_TIMEOUT, interrupt)
            timer.daemon = True
            timer.start()
            try:
                return _read_usage(proc)
            except (OSError, ValueError):
                if timed_out.is_set():
                    raise ValueError("Qoder CLI 查询超时，请检查网络") from None
                raise
            finally:
                timer.cancel()
                try:
                    if proc.poll() is None:
                        _send(proc, "shutdown")
                        proc.stdin.close()
                        proc.wait(timeout=2)
                except (OSError, subprocess.TimeoutExpired):
                    proc.kill()
    except OSError:
        raise ValueError("无法运行 Qoder CLI，请检查安装路径和版本") from None


def _number(value) -> float | None:
    if type(value) in (int, float) and 0 <= value <= 1e18:
        return float(value)
    return None


def _bucket(data: object, label: str, expiry: float | None = None) -> Reading | None:
    if not isinstance(data, dict) or data.get("available") is False:
        return None
    total = _number(data.get("total", data.get("cap")))
    used, left = _number(data.get("used")), _number(data.get("remaining"))
    unit = "Credits" if str(data.get("unit", "credits")).lower() in ("credit", "credits") else ""
    if total == 0:
        return None
    if total is not None and (left is not None or used is not None):
        if used is None:
            used = total - left
        if not 0 <= used <= total or (left is not None and not math.isclose(used + left, total, abs_tol=1e-6)):
            return None
        pct = used / total * 100  # The service may round percentage to whole points.
    else:
        pct = _number(data.get("percentage"))
        if pct is None or pct > 100:
            if left is None:
                return None
            return Reading(None, expiry, label=label, unit=unit, remaining=left,
                           group=label, expires=expiry is not None)
        used = total = None
    return Reading(pct, expiry, used, total, label, unit, group=label, expires=expiry is not None)


def _parse(usage: dict) -> Reading:
    # expiresAt is the plan expiry in Unix milliseconds, not an add-on renewal.
    stamp = _number(usage.get("expiresAt"))
    expiry = parse_reset(stamp / 1000) if stamp else None
    expired = expiry is not None and expiry <= time.time()
    buckets = [
        _bucket(usage.get("userQuota"), "套餐", expiry) if not expired else None,
        _bucket(usage.get("addOnQuota"), "加购"),
        _bucket(usage.get("orgResourcePackage"), "组织"),
    ]
    windows = [w for w in buckets if w and w.used_pct is not None]
    if windows:
        return most_constrained(windows)
    if expired:
        raise ValueError("Qoder 套餐已到期，请核对当前额度")
    if "totalUsagePercentage" in usage:
        return Reading(percent(usage["totalUsagePercentage"]), expiry, label="账户总额", expires=bool(expiry))
    for bucket in buckets:
        if bucket is not None:
            return bucket
    raise ValueError("Qoder CLI 未返回账户额度，请检查登录状态")


def fetch(source: Source) -> Reading:
    if source.mode == "qoder":
        return _parse(_query(_executable(source.path)))
    return fetch_json(source)
