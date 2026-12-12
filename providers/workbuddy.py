"""Query an authorized balance service, or read WorkBuddy's UI via UIA3.

Nothing is clicked, focused, or typed. The user opens the balance view in the
official app. Never infer its total from per-session context usage or rewards.
"""

from __future__ import annotations

import ctypes as ct
import math
import os
import re
import time
from contextlib import ExitStack
from datetime import datetime
from dataclasses import replace
from pathlib import Path
from uuid import UUID

from . import balance_cache
from .base import Reading, Source, fetch_json, local_path

_NUMBER = r"(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?"
_TOTAL = re.compile(rf"({_NUMBER})\s*(?:积分)?")
_BALANCE = re.compile(rf"积分余额\s*(?:刷新\s*)?[：:]?\s*({_NUMBER})\s*(?:积分)?")
_BUCKETS = {"套餐基础积分": "基础", "平台奖励积分": "奖励", "购买积分": "购买"}


def _balance(nodes: list[tuple[int, str]]) -> float | None:
    """Use the complete balance field, never an adjacent pack's value."""
    for index, (kind, name) in enumerate(nodes):
        if name == "总剩余积分" and index and nodes[index - 1][0] == 50020:
            match = _TOTAL.fullmatch(nodes[index - 1][1])
        elif kind == 50000:  # Button in the account menu
            match = _BALANCE.fullmatch(name)
        else:
            continue
        if match:
            value = float(match[1].replace(",", ""))
            if math.isfinite(value):
                return value
    return None


def _breakdown(nodes, total):
    """Report only the three current balance components that reconcile to the total."""
    amounts = {}
    for index, (_, name) in enumerate(nodes[:-1]):
        if name in _BUCKETS and nodes[index + 1][0] == 50020:
            match = _TOTAL.fullmatch(nodes[index + 1][1])
            if match:
                amounts[name] = float(match[1].replace(",", ""))
    if len(amounts) == 3 and math.isclose(sum(amounts.values()), total, abs_tol=.001):
        return "  ·  ".join(f"{_BUCKETS[k]} {v:g}" for k, v in amounts.items() if v) or "账户余额"
    return "账户余额"


def _windows() -> list[int]:
    """Enumerate visible top-level WorkBuddy windows, including Settings."""
    user = ct.WinDLL("user32")
    kernel = ct.WinDLL("kernel32")
    kernel.OpenProcess.restype = ct.c_void_p
    found = []

    @ct.WINFUNCTYPE(ct.c_int, ct.c_void_p, ct.c_void_p)
    def visit(hwnd, _):
        window = ct.c_void_p(hwnd)
        cls = ct.create_unicode_buffer(128)
        user.GetClassNameW(window, cls, len(cls))
        if not cls.value.startswith("Chrome_WidgetWin_") or not user.IsWindowVisible(window):
            return 1
        pid = ct.c_uint32()
        user.GetWindowThreadProcessId(window, ct.byref(pid))
        proc = ct.c_void_p(kernel.OpenProcess(0x1000, False, pid))  # QUERY_LIMITED_INFORMATION
        if proc:
            try:
                buf = ct.create_unicode_buffer(1024)
                size = ct.c_uint32(len(buf))
                if kernel.QueryFullProcessImageNameW(proc, 0, buf, ct.byref(size)):
                    if Path(buf.value).name.casefold() == "workbuddy.exe":
                        found.append(hwnd)
            finally:
                kernel.CloseHandle(proc)
        return 1

    user.EnumWindows(visit, 0)
    return found


def _text_nodes(hwnd: int) -> list[tuple[int, str]]:
    """Use the Windows UIAutomationCore type library directly.

    Chromium's native UIA provider requires UIA3. The legacy .NET wrapper
    exposes empty panes on some builds. Vtable indices below are from
    UIAutomationClient.h. Cache the two required properties in one query.
    """
    ole = ct.OleDLL("ole32")
    auto = ct.WinDLL("oleaut32")
    ole.CoUninitialize.restype = None
    auto.SysFreeString.restype = None
    ptr = ct.c_void_p

    def call(obj, slot, *args):
        table = ct.cast(obj, ct.POINTER(ct.POINTER(ptr))).contents
        fn = ct.WINFUNCTYPE(ct.HRESULT, ptr, *(type(arg) for arg in args))(table[slot])
        fn(obj, *args)

    with ExitStack() as stack:
        try:
            ole.CoInitializeEx(None, 0)  # MTA for the provider's worker thread
        except OSError as exc:
            if getattr(exc, "winerror", None) != -2147417850:  # already STA
                raise
        else:
            stack.callback(ole.CoUninitialize)

        def obtain(parent, slot, *args):
            child = ptr()
            call(parent, slot, *args, ct.pointer(child))
            if not child:
                raise OSError
            stack.callback(call, child, 2)  # IUnknown.Release
            return child

        # CUIAutomation8 / IUIAutomation
        clsid = UUID("e22ad333-b25f-460c-83d0-0581107395c9").bytes_le
        iid = UUID("30cbe57d-d9d0-452a-ab13-7ac5ac4825ee").bytes_le
        client = ptr()
        ole.CoCreateInstance(clsid, None, 1, iid, ct.byref(client))
        stack.callback(call, client, 2)
        root = obtain(client, 6, ptr(hwnd))  # ElementFromHandle
        cache = obtain(client, 20)           # CreateCacheRequest
        for prop in (30003, 30005):         # ControlType, Name
            call(cache, 3, ct.c_long(prop))
        condition = obtain(client, 21)       # CreateTrueCondition
        items = obtain(root, 8, ct.c_long(4), condition, cache)  # FindAllBuildCache, Descendants
        count = ct.c_long()
        call(items, 3, ct.pointer(count))   # IUIAutomationElementArray.Length
        nodes = []
        for i in range(min(count.value, 4096)):
            item = ptr()
            call(items, 4, ct.c_long(i), ct.pointer(item))  # GetElement
            try:
                kind = ct.c_long()
                call(item, 53, ct.pointer(kind))  # CachedControlType
                if kind.value not in (50000, 50020):  # Button, Text
                    continue
                name = ptr()
                call(item, 55, ct.pointer(name))  # CachedName
                if name:
                    try:
                        value = ct.wstring_at(name).strip()
                        # Only retain the short labels/numbers used by this adapter.
                        if len(value) > 64 or not (
                            value.startswith("积分余额") or value == "总剩余积分" or value in _BUCKETS
                            or _TOTAL.fullmatch(value)
                        ):
                            value = ""
                        nodes.append((kind.value, value))
                    finally:
                        auto.SysFreeString(name)
            finally:
                call(item, 2)
        return nodes


def _recent_unauthorized(path: str) -> bool:
    """Diagnose a recent native balance-query failure; no log text leaves here."""
    base = local_path(path) if path.strip() else Path.home() / ".workbuddy"
    try:
        with (base / "logs" / "daemon.log").open("rb") as log:
            log.seek(max(0, log.seek(0, os.SEEK_END) - 512 * 1024))
            for line in reversed(log.read(512 * 1024).splitlines()):
                # A later completed account query supersedes errors from an old session.
                if b"getAccountUsage" in line and b"end" in line and b"401" not in line:
                    return False
                if b"getPersonalUsage" not in line:
                    continue
                stamp = re.search(rb'"timestamp"\s*:\s*"([0-9T:.\-]+Z)"', line)
                if stamp and b"httpStatus=401" in line:
                    when = datetime.fromisoformat(stamp[1].decode().replace("Z", "+00:00"))
                    account_file = base / "storage" / "skeleton" / "account-snapshot.json"
                    if account_file.is_file() and account_file.stat().st_mtime > when.timestamp():
                        return False
                    return 0 <= time.time() - when.timestamp() < 3600
                break
    except (OSError, ValueError, OverflowError):
        pass
    return False


def _read_local(path: str, *, live_only=False, previous: Reading | None = None) -> Reading:
    if os.name != "nt":
        raise ValueError("WorkBuddy 窗口读取仅支持 Windows")
    base = local_path(path) if path.strip() else Path.home() / ".workbuddy"
    owner = balance_cache.account(base)
    windows = _windows()
    missing = False
    for hwnd in windows:
        try:
            nodes = _text_nodes(hwnd)
        except (ValueError, OSError):
            continue
        value = _balance(nodes)
        if value is not None:
            label = _breakdown(nodes, value)
            if (previous and not previous.cached and previous.remaining == value
                    and previous.label == label and previous.captured_at is not None
                    and time.time() - previous.captured_at < 60):
                return previous
            reading = Reading(None, remaining=value, unit="积分", label=label,
                              captured_at=time.time())
            if owner and balance_cache.account(base) == owner:
                balance_cache.store(owner, reading)
            return reading
        missing |= any(name == "总剩余积分" or name.startswith("积分余额") for _, name in nodes)
    if live_only:
        raise ValueError("客户端暂未显示余额")
    if _recent_unauthorized(path):
        raise ValueError("WorkBuddy 查询返回 401，请在客户端重新登录")
    if missing:
        raise ValueError("WorkBuddy 未显示有效余额，请在客户端刷新积分")
    saved = balance_cache.load(owner)
    if saved:
        return saved
    if not windows:
        raise ValueError("请先打开 WorkBuddy 桌面窗口")
    raise ValueError("请打开 WorkBuddy 的「套餐与积分」页")


def foreground_client() -> bool:
    """Cheap foreground check. Never activate/restore a window or send input."""
    if os.name != "nt":
        return False
    user, kernel = ct.WinDLL("user32"), ct.WinDLL("kernel32")
    user.GetForegroundWindow.restype = ct.c_void_p
    hwnd = ct.c_void_p(user.GetForegroundWindow())
    if not hwnd:
        return False
    cls = ct.create_unicode_buffer(80)
    user.GetClassNameW(hwnd, cls, len(cls))
    if not cls.value.startswith("Chrome_WidgetWin_"):
        return False
    pid = ct.c_uint32()
    user.GetWindowThreadProcessId(hwnd, ct.byref(pid))
    kernel.OpenProcess.restype = ct.c_void_p
    process = ct.c_void_p(kernel.OpenProcess(0x1000, False, pid))
    if not process:
        return False
    try:
        buf = ct.create_unicode_buffer(1024)
        size = ct.c_uint32(len(buf))
        return bool(kernel.QueryFullProcessImageNameW(process, 0, buf, ct.byref(size))
                    and Path(buf.value).name.casefold() == "workbuddy.exe")
    finally:
        kernel.CloseHandle(process)


def observe_page(source: Source, previous: Reading | None) -> Reading | None:
    """Capture a briefly opened menu between full polls, without network calls."""
    if source.mode != "workbuddy" or source.url or not foreground_client():
        return None
    try:
        return _read_local(source.path, live_only=True, previous=previous)
    except (OSError, ValueError):
        return None


def fetch(source: Source) -> Reading:
    if source.mode == "workbuddy":
        if source.url:
            try:
                value = fetch_json(replace(source, mode="api"))
                if value.reset_at is not None and value.reset_at <= time.time():
                    raise ValueError("余额接口返回了过期数据")
                return replace(value, unit=value.unit or "积分", label=value.label or "余额接口")
            except ValueError as error:
                try:
                    local = _read_local(source.path)
                except ValueError as local_error:
                    raise ValueError(f"{error} · {local_error}") from None
                return replace(local, label="客户端回退 · " + local.label)
        return _read_local(source.path)
    return fetch_json(source)
