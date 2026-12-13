"""Shared types and the file/HTTP JSON contract for provider adapters."""

from __future__ import annotations

import http.client
import json
import math
import os
import time
import unicodedata
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from urllib.parse import SplitResult, urlsplit

_MAX_BYTES = 256 * 1024
_TIMEOUT = 6


@dataclass(frozen=True)
class Source:
    mode: str = "mock"  # mock, file, api, or a provider-specific mode
    path: str = field(default="", repr=False)
    url: str = field(default="", repr=False)
    key: str = field(default="", repr=False)


@dataclass(frozen=True)
class Reading:
    """Percentages are expressed as 0–100, times as UTC Unix seconds."""

    used_pct: float | None
    reset_at: float | None = None
    used: float | None = None
    total: float | None = None
    label: str = ""
    unit: str = ""
    # Certain clients expose only a credit balance. Never infer a total from it.
    remaining: float | None = None
    captured_at: float | None = None
    cached: bool = False
    # Related windows are contextual information, not part of the primary value.
    windows: tuple[Reading, ...] = field(default=(), compare=False, repr=False)
    group: str = field(default="", compare=False)
    period: str = field(default="", compare=False)
    # Some credit packages expire without renewing. The next check is still
    # scheduled at reset_at, but expiry must not be presented as a refill.
    expires: bool = False

    @property
    def usage_only(self) -> bool:
        """A local activity count cannot establish a subscription balance."""
        return (self.used is not None and self.total is None
                and self.used_pct is None and self.remaining is None)

    @property
    def remaining_pct(self) -> float | None:
        """Return remaining percentage without inferring a total from a balance."""
        if self.used_pct is None:
            return None
        # Remove binary floating-point noise around the 10% and 30% thresholds.
        return round(100.0 - self.used_pct, 12)


def most_constrained(windows: list[Reading]) -> Reading:
    """Retain every valid window, including a sole reported window."""
    valid = [w for w in windows if w.used_pct is not None]
    if not valid:
        raise ValueError("没有可用的额度窗口")
    primary = max(valid, key=lambda w: w.used_pct)
    return replace(primary, windows=tuple(valid))


def _number(value: object) -> float:
    if isinstance(value, (float, int)) and not isinstance(value, bool):
        try:
            if math.isfinite(value):
                return float(value)
        except OverflowError:
            pass
    raise ValueError("额度字段必须为有效数字")


def percent(value: object) -> float:
    n = _number(value)
    if not 0 <= n <= 100:
        raise ValueError("百分比应在 0 到 100 之间")
    return n


def parse_reset(value: object) -> float | None:
    if value is None:
        return None
    try:
        if isinstance(value, str):
            dt = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
            if dt.tzinfo is None:
                raise ValueError
            stamp = dt.timestamp()
        else:
            stamp = _number(value)
        if 0 < stamp <= 253402300799:  # Through year 9999, reject JS milliseconds.
            return stamp
    except (ValueError, OSError, OverflowError):
        pass
    raise ValueError("重置时间须为 Unix 秒或带时区的 ISO 8601 时间")


def _short_text(value: object, limit: int) -> str:
    if not isinstance(value, str) or len(value) > limit or any(
        unicodedata.category(c).startswith("C") or c in "\u2028\u2029" for c in value
    ):
        raise ValueError("额度标签或单位无效")
    return value.strip()


def parse_json(raw: bytes) -> Reading:
    """Read one quota window. Accept exactly one representation of usage."""
    if len(raw) > _MAX_BYTES:
        raise ValueError("额度 JSON 超过 256 KB")
    try:
        obj = json.loads(raw.decode("utf-8-sig"))
    except (ValueError, RecursionError):
        raise ValueError("需要有效的 UTF-8 JSON") from None
    if not isinstance(obj, dict):
        raise ValueError("额度 JSON 顶层应为对象")
    counts = "used" in obj or "total" in obj
    if sum((counts, "used_pct" in obj, "remaining_pct" in obj, "remaining" in obj)) != 1:
        raise ValueError("请选择一种额度格式，支持总量、百分比或剩余数量")
    if "remaining" in obj:
        remaining = _number(obj["remaining"])
        if remaining < 0:
            raise ValueError("剩余额度不能小于零")
        return Reading(None, parse_reset(obj.get("reset_at")), remaining=remaining,
                       label=_short_text(obj.get("label", "账户余额"), 32),
                       unit=_short_text(obj.get("unit", ""), 12))
    used = total = None
    if counts:
        used, total = _number(obj.get("used")), _number(obj.get("total"))
        if not 0 <= used <= total or total <= 0:
            raise ValueError("总额应大于零，已用量应在零和总额之间")
        pct = used / total * 100
    elif "used_pct" in obj:
        pct = percent(obj["used_pct"])
    else:
        pct = 100 - percent(obj["remaining_pct"])
    return Reading(
        pct, parse_reset(obj.get("reset_at")), used, total,
        _short_text(obj.get("label", ""), 32), _short_text(obj.get("unit", ""), 12),
    )


def local_path(value: str) -> Path:
    expanded = os.path.expandvars(os.path.expanduser(value.strip()))
    if not expanded or "\x00" in expanded or expanded.startswith(("\\\\", "//")):
        raise ValueError("请填写本机路径")
    return Path(expanded)


def _read_file(path: str) -> bytes:
    file = local_path(path)
    try:
        if not file.is_file():
            raise ValueError("未找到额度 JSON 文件")
        with file.open("rb") as stream:
            return stream.read(_MAX_BYTES + 1)
    except OSError:
        raise ValueError("无法读取额度文件，请检查路径和权限") from None


def _endpoint(url: str, key: str) -> SplitResult:
    try:
        if not url.isascii() or "\\" in url or any(ord(c) <= 32 or ord(c) == 127 for c in url):
            raise ValueError
        parts = urlsplit(url)
        host = parts.hostname
        if not host or parts.username is not None or parts.fragment or parts.port == 0 or "%" in host:
            raise ValueError
        authority = f"[{host}]" if ":" in host else host
        if parts.port:
            authority += f":{parts.port}"
        if parts.netloc.lower() != authority:
            raise ValueError
    except ValueError:
        raise ValueError("请输入有效的 API 地址，不要内嵌凭据") from None
    if parts.scheme == "http" and parts.hostname in {"127.0.0.1", "localhost", "::1"}:
        if key:
            raise ValueError("发送 API Key 必须使用 HTTPS")
    elif parts.scheme != "https":
        raise ValueError("请使用 HTTPS 或本机回环 HTTP 地址")
    if len(key) > 4096 or any(not 33 <= ord(c) <= 126 for c in key):
        raise ValueError("API Key 格式无效")
    return parts


def validate_url(url: str, key: str = "") -> None:
    """Validate the URL and key without opening a network connection."""
    _endpoint(url, key)


def _read_api(source: Source) -> bytes:
    parts = _endpoint(source.url, source.key)
    host = parts.hostname
    headers = {"Accept": "application/json"}
    if source.key:
        headers["Authorization"] = f"Bearer {source.key}"
    # http.client performs no redirects or proxy lookups. HTTPS verifies TLS by default.
    if parts.scheme == "https":
        conn = http.client.HTTPSConnection(host, parts.port, timeout=_TIMEOUT)
    else:
        conn = http.client.HTTPConnection("127.0.0.1" if host == "localhost" else host,
                                          parts.port, timeout=_TIMEOUT)
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query
    try:
        deadline = time.monotonic() + _TIMEOUT
        conn.request("GET", path, headers=headers)
        with conn.getresponse() as response:
            if not 200 <= response.status < 300:
                raise ValueError(f"额度接口返回 HTTP {response.status}") from None
            data = bytearray()
            while len(data) <= _MAX_BYTES:
                if time.monotonic() > deadline:
                    raise TimeoutError
                block = response.read1(min(65536, _MAX_BYTES + 1 - len(data)))
                if not block:
                    break
                data.extend(block)
            return bytes(data)
    except TimeoutError:
        raise ValueError("额度接口请求超时") from None
    except (OSError, http.client.HTTPException, UnicodeError):
        raise ValueError("额度接口连接失败，请检查地址和网络") from None
    finally:
        conn.close()


def fetch_json(source: Source) -> Reading:
    if source.mode == "file":
        return parse_json(_read_file(source.path))
    if source.mode == "api":
        return parse_json(_read_api(source))
    raise ValueError("不支持此数据源")
