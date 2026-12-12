"""Windows integrations used by Quota Dashboard. No admin privileges required."""

from __future__ import annotations

import base64
import ctypes as ct
import sys
from ctypes import wintypes as wt

from PySide6.QtCore import QAbstractNativeEventFilter, QCoreApplication, QObject, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QMenu, QSystemTrayIcon


class _DataBlob(ct.Structure):
    _fields_ = [("size", wt.DWORD), ("data", ct.POINTER(wt.BYTE))]


_WINDOWS = sys.platform == "win32"
if _WINDOWS:
    _crypt32 = ct.WinDLL("crypt32")
    _kernel32 = ct.WinDLL("kernel32")
    _user32 = ct.WinDLL("user32")
    _blob_ptr = ct.POINTER(_DataBlob)
    _crypt32.CryptProtectData.argtypes = [
        _blob_ptr, wt.LPCWSTR, _blob_ptr, ct.c_void_p, ct.c_void_p, wt.DWORD, _blob_ptr
    ]
    _crypt32.CryptUnprotectData.argtypes = [
        _blob_ptr, ct.POINTER(wt.LPWSTR), _blob_ptr, ct.c_void_p, ct.c_void_p, wt.DWORD, _blob_ptr
    ]
    _crypt32.CryptProtectData.restype = wt.BOOL
    _crypt32.CryptUnprotectData.restype = wt.BOOL
    _kernel32.LocalFree.argtypes = [wt.HLOCAL]
    _kernel32.LocalFree.restype = wt.HLOCAL
    _user32.RegisterHotKey.argtypes = [wt.HWND, ct.c_int, wt.UINT, wt.UINT]
    _user32.RegisterHotKey.restype = wt.BOOL
    _user32.UnregisterHotKey.argtypes = [wt.HWND, ct.c_int]
    _user32.UnregisterHotKey.restype = wt.BOOL


def _dpapi(data: bytes, *, encrypt: bool) -> bytes:
    if not _WINDOWS:
        raise ValueError("API Key 存储需要 Windows 数据保护服务")
    function = _crypt32.CryptProtectData if encrypt else _crypt32.CryptUnprotectData
    buffer = (wt.BYTE * len(data)).from_buffer_copy(data)
    src = _DataBlob(len(data), buffer)
    dst = _DataBlob()
    # User scope only. Forbid interactive prompts in this background application.
    ui_forbidden = 0x01
    try:
        ok = function(ct.byref(src), None, None, None, None, ui_forbidden, ct.byref(dst))
        if not ok or not dst.data:
            raise ValueError("Windows 数据保护服务调用失败")
        return ct.string_at(dst.data, dst.size)
    finally:
        ct.memset(buffer, 0, len(data))
        if dst.data:
            ct.memset(dst.data, 0, dst.size)
            _kernel32.LocalFree(dst.data)


def protect(value: str) -> str:
    """Return a base64 DPAPI blob for the current Windows user."""
    if value == "":
        return ""
    try:
        return base64.b64encode(_dpapi(value.encode("utf-8"), encrypt=True)).decode("ascii")
    except (AttributeError, ValueError, OSError):
        raise ValueError("无法用 Windows 加密 API Key，未保存密钥") from None


def unprotect(blob: str) -> str:
    """Read a DPAPI blob. Never interpret invalid ciphertext as a literal key."""
    if blob == "":
        return ""
    try:
        data = base64.b64decode(blob, validate=True)
        return _dpapi(data, encrypt=False).decode("utf-8")
    except (TypeError, ValueError, OSError):
        raise ValueError("当前 Windows 用户无法解密 API Key，请重新输入") from None


_HOTKEY_ID = 0x5144
_WM_HOTKEY = 0x0312
_MODIFIERS = 0x0002 | 0x0004 | 0x4000  # MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT


class _HotkeyFilter(QAbstractNativeEventFilter):
    def __init__(self, activated):
        super().__init__()
        self._activated = activated
        self.registered = False

    def nativeEventFilter(self, event_type, message):
        # Qt 6.10 also dispatches thread messages as windows_generic_MSG.
        if self.registered and event_type in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
            msg = wt.MSG.from_address(int(message))
            if msg.message == _WM_HOTKEY and not msg.hWnd and msg.wParam == _HOTKEY_ID:
                self._activated.emit()
                return True
        return False

    def remove(self):
        if self.registered:
            self.registered = False
            _user32.UnregisterHotKey(None, _HOTKEY_ID)
            app = QCoreApplication.instance()
            if app is not None:
                app.removeNativeEventFilter(self)


class GlobalHotkey(QObject):
    """Register Ctrl+Shift+Q on the GUI thread, independent of window visibility."""

    activated = Signal()

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._filter = _HotkeyFilter(self.activated)
        self.destroyed.connect(self._filter.remove)
        app = QCoreApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.unregister)

    def register(self) -> bool:
        app = QCoreApplication.instance()
        if not _WINDOWS or app is None:
            return False
        if not self._filter.registered:
            if not _user32.RegisterHotKey(None, _HOTKEY_ID, _MODIFIERS, ord("Q")):
                return False
            self._filter.registered = True
            app.installNativeEventFilter(self._filter)
        return True

    def unregister(self):
        self._filter.remove()


class Tray(QSystemTrayIcon):
    """Single click toggles the dashboard. Right click opens the action menu."""

    toggleRequested = Signal()
    settingsRequested = Signal()
    refreshRequested = Signal()
    quitRequested = Signal()

    def __init__(self, icon: QIcon, parent: QObject | None = None):
        super().__init__(icon, parent)
        self.setToolTip("Quota Dashboard")
        # QSystemTrayIcon does not take ownership of its menu.
        self._menu = QMenu()
        self._menu.setStyleSheet("""
            QMenu {
                background: #232325; color: #F5F5F7; padding: 5px;
                border: 1px solid #424245; font: 13px "Microsoft YaHei UI";
            }
            QMenu::item { padding: 7px 24px 7px 14px; border-radius: 5px; }
            QMenu::item:selected { background: #414142; color: #FFFFFF; }
            QMenu::separator { height: 1px; background: #39393B; margin: 5px 9px; }
        """)
        self._menu.addAction("显示 / 隐藏悬浮窗").triggered.connect(self.toggleRequested)
        self._menu.addAction("立即刷新").triggered.connect(self.refreshRequested)
        self._menu.addAction("设置").triggered.connect(self.settingsRequested)
        self._menu.addSeparator()
        self._menu.addAction("退出").triggered.connect(self.quitRequested)
        self.setContextMenu(self._menu)
        self.activated.connect(self._on_activate)

    def _on_activate(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.toggleRequested.emit()

    @staticmethod
    def isAvailable() -> bool:
        return QSystemTrayIcon.isSystemTrayAvailable()
