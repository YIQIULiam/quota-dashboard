"""Clip a Windows 11 host backdrop brush to the dashboard's physical pixels.

Standard window backdrops ignore SetWindowRgn on layered Qt surfaces. The
Windows.UI.Composition visual is clipped before DWM composites the glass.
Windows samples the desktop internally. This widget never reads screen pixels.
"""

from __future__ import annotations

import atexit
import ctypes as ct
import sys
import weakref
from ctypes import wintypes as wt
from uuid import UUID

from PySide6.QtCore import QObject, QEvent, QTimer
from PySide6.QtWidgets import QApplication, QWidget

P = ct.c_void_p
F = ct.c_float
_DWMWA_USE_HOSTBACKDROPBRUSH = 17
_WS_POPUP = 0x80000000
_WS_EX_GLASS = (
    0x00000080  # WS_EX_TOOLWINDOW
    | 0x00000020  # WS_EX_TRANSPARENT
    | 0x08000000  # WS_EX_NOACTIVATE
    | 0x00200000  # WS_EX_NOREDIRECTIONBITMAP
    | 0x00000008  # WS_EX_TOPMOST
)
_SWP_SHOW_NOACTIVATE = 0x40 | 0x10


class _Vector2(ct.Structure):
    _fields_ = [("x", F), ("y", F)]


class _QueueOptions(ct.Structure):
    _fields_ = [("size", wt.DWORD), ("thread", ct.c_int), ("apartment", ct.c_int)]


def _check(result: int):
    if result < 0:
        raise OSError(f"Windows composition HRESULT {result & 0xffffffff:08x}")


class _Com:
    """Own one reference to an SDK interface, with no binary helper dependency.

    The slots follow Windows.UI.Composition.h and Windows.UI.Composition.Interop.h.
    IUnknown interfaces start at slot 3, IInspectable interfaces at slot 6.
    """

    def __init__(self):
        self.ptr = P()

    def call(self, index, *args, output=False):
        if not self.ptr:
            raise OSError("Missing Windows composition interface")
        result = _Com() if output else None
        if output:
            args += (ct.pointer(result.ptr),)
        vtable = ct.cast(self.ptr, ct.POINTER(ct.POINTER(P)))[0]
        method = ct.WINFUNCTYPE(ct.c_long, P, *map(type, args))(vtable[index])
        _check(method(self.ptr, *args))
        if output and not result.ptr:
            raise OSError("Missing Windows composition result")
        return result

    def query(self, iid):
        guid = (ct.c_ubyte * 16).from_buffer_copy(UUID(iid).bytes_le)
        return self.call(0, ct.cast(guid, P), output=True)

    def release(self):
        if self.ptr:
            self.call(2)  # IUnknown.Release
            self.ptr = P()

    def __del__(self):
        self.release()


class _Compositor:
    """One dispatcher and compositor per GUI thread."""

    def __init__(self):
        self.dwm = ct.WinDLL("dwmapi")
        self.dwm.DwmSetWindowAttribute.argtypes = [wt.HWND, wt.DWORD, P, wt.DWORD]
        user = self.user = ct.WinDLL("user32", use_last_error=True)
        user.CreateWindowExW.argtypes = [
            wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ct.c_int, ct.c_int, ct.c_int,
            ct.c_int, wt.HWND, wt.HMENU, wt.HINSTANCE, P,
        ]
        user.CreateWindowExW.restype = wt.HWND
        user.SetWindowPos.argtypes = [
            wt.HWND, wt.HWND, ct.c_int, ct.c_int, ct.c_int, ct.c_int, wt.UINT,
        ]
        user.GetWindowRect.argtypes = [wt.HWND, ct.POINTER(wt.RECT)]
        user.IsWindowVisible.argtypes = [wt.HWND]
        user.DestroyWindow.argtypes = [wt.HWND]
        user.ShowWindow.argtypes = [wt.HWND, ct.c_int]
        core = ct.WinDLL("CoreMessaging")
        core.CreateDispatcherQueueController.argtypes = [_QueueOptions, ct.POINTER(P)]
        self.queue = _Com()
        options = _QueueOptions(ct.sizeof(_QueueOptions), 2, 2)  # CURRENT, STA
        # A dispatcher might already exist (RPC_E_WRONG_THREAD on a second
        # create). RoActivateInstance below checks whether a usable one exists.
        status = core.CreateDispatcherQueueController(options, ct.byref(self.queue.ptr))
        if status & 0xffffffff != 0x8001010e:
            _check(status)
        api = ct.WinDLL("combase")
        api.WindowsCreateString.argtypes = [wt.LPCWSTR, wt.UINT, ct.POINTER(P)]
        api.WindowsDeleteString.argtypes = [P]
        api.RoActivateInstance.argtypes = [P, ct.POINTER(P)]
        name = "Windows.UI.Composition.Compositor"
        hstr = P()
        instance = _Com()
        _check(api.WindowsCreateString(name, len(name), ct.byref(hstr)))
        try:
            _check(api.RoActivateInstance(hstr, ct.byref(instance.ptr)))
        finally:
            api.WindowsDeleteString(hstr)
        self.creator = instance.query("b403ca50-7f8c-4e83-985f-cc45060036d8")  # ICompositor
        self.backdrop = instance.query("c9dd8ef0-6eb1-4e3c-a658-675d9c64d4ab")  # ICompositor3
        self.clips = instance.query("d3483fad-9a12-53ba-bfc8-88b7ff7977c6")  # ICompositor7
        self.desktop = instance.query("29e691fa-4567-4dca-b319-d0f207eb6807")
        instance.release()

    def close(self):
        for name in ("desktop", "clips", "backdrop", "creator", "queue"):
            com = getattr(self, name, None)
            if com is not None:
                com.release()


_ACTIVE_ACRYLICS: weakref.WeakSet[Acrylic] = weakref.WeakSet()


def _shutdown_composition():
    for item in list(_ACTIVE_ACRYLICS):
        item.disable()
    app = QApplication.instance()
    if app is not None and hasattr(app, "_dashboard_compositor"):
        app._dashboard_compositor.close()
        delattr(app, "_dashboard_compositor")


atexit.register(_shutdown_composition)


class Acrylic(QObject):
    """Attach once to a frameless Qt window; call apply(radius_in_dips) on each frame."""

    def __init__(self, widget: QWidget):
        super().__init__(widget)
        self.widget = widget
        self.native = None
        self.target = None
        self.visual = None
        self.size = None
        self.position = None
        self.radius = 0
        self.hwnd = None
        self.failed = False
        self.widget.installEventFilter(self)
        self.widget.destroyed.connect(self.disable)
        _ACTIVE_ACRYLICS.add(self)
        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.disable)
            app.aboutToQuit.connect(_shutdown_composition)

    def _start(self):
        app = QApplication.instance()
        if not hasattr(app, "_dashboard_compositor"):
            app._dashboard_compositor = _Compositor()
        self.native = n = app._dashboard_compositor
        # A tool window with no activation, input, focus or redirection bitmap.
        # Composition above Qt's own HWND would obscure the per-pixel alpha layer.
        self.hwnd = n.user.CreateWindowExW(
            _WS_EX_GLASS, "STATIC", None, _WS_POPUP, 0, 0, 1, 1, None, None, None, None,
        )
        if not self.hwnd:
            raise ct.WinError(ct.get_last_error())
        hwnd = wt.HWND(self.hwnd)
        flag = wt.BOOL(1)
        _check(n.dwm.DwmSetWindowAttribute(hwnd, _DWMWA_USE_HOSTBACKDROPBRUSH,
                                           ct.byref(flag), ct.sizeof(flag)))
        # ICompositorDesktopInterop.CreateDesktopWindowTarget
        target = n.desktop.call(3, hwnd, wt.BOOL(0), output=True)
        self.target = target.query("a1bea8ba-d726-4663-8129-6b5e7927ffa6")  # ICompositionTarget
        sprite = n.creator.call(22, output=True)  # CreateSpriteVisual
        host = n.backdrop.call(6, output=True)  # CreateHostBackdropBrush
        brush = host.query("ab0d7608-30c0-40e9-b568-b60a6bd1fb46")  # ICompositionBrush
        sprite.call(7, brush.ptr)  # ISpriteVisual.Brush
        self.visual = sprite.query("117e202d-a859-4c89-873b-c2aa566788e3")  # IVisual
        self.visual.call(11, ct.c_int(1))  # BorderMode.Soft
        self.target.call(7, self.visual.ptr)  # SetRoot

    def apply(self, radius: float) -> bool:
        """False asks the painter to switch to its more opaque, unblurred tint."""
        if (self.failed or sys.platform != "win32" or sys.getwindowsversion().build < 22000
                or QApplication.platformName() != "windows"):
            return False
        self.radius = max(0., radius)
        try:
            if not self.target:
                self._start()
                if self.widget.isVisible():
                    # showEvent can precede the native window becoming visible.
                    QTimer.singleShot(0, self, self._shown)
            self._update()
        except (OSError, AttributeError, ValueError):
            self.failed = True
            self.disable()
            return False
        return True

    def _update(self):
        hwnd = int(self.widget.winId())
        user = self.native.user
        if not user.IsWindowVisible(hwnd):
            user.ShowWindow(self.hwnd, 0)
            self.position = None
            return
        bounds = wt.RECT()
        if not user.GetWindowRect(hwnd, ct.byref(bounds)):
            raise ct.WinError(ct.get_last_error())
        w = bounds.right - bounds.left
        h = bounds.bottom - bounds.top
        if w <= 0 or h <= 0:
            return
        dpr = self.widget.devicePixelRatioF()
        r = min(w * .5, h * .5, self.radius * dpr)
        if self.size != (w, h, r):
            radii = [_Vector2(r, r)] * 4
            # ICompositor7.CreateRectangleClipWithSidesAndRadius, in physical pixels.
            shape = self.native.clips.call(10, F(0), F(0), F(w), F(h), *radii, output=True)
            clip = shape.query("1ccd2a52-cfc7-4ace-9983-146bb8eb6a3c")  # ICompositionClip
            self.visual.call(15, clip.ptr)
            self.visual.call(36, _Vector2(w, h))
            self.size = (w, h, r)
        # Stay one position behind the foreground. A single geometry change can
        # produce both Move and Resize followed by an explicit animation frame.
        pos = hwnd, bounds.left, bounds.top, w, h
        if pos != self.position:
            if not user.SetWindowPos(self.hwnd, *pos, _SWP_SHOW_NOACTIVATE):
                raise ct.WinError(ct.get_last_error())
            self.position = pos

    def eventFilter(self, obj, event):
        if self.hwnd:
            kind = event.type()
            if kind in (QEvent.Move, QEvent.Resize, QEvent.DevicePixelRatioChange):
                self.apply(self.radius)
            elif kind in (QEvent.WindowActivate, QEvent.ZOrderChange):
                self.position = None
                self.apply(self.radius)
            elif kind == QEvent.Hide:
                self.position = None
                self.native.user.ShowWindow(self.hwnd, 0)
            elif kind == QEvent.Show:
                QTimer.singleShot(0, self, self._shown)
        return False

    def _shown(self):
        if self.hwnd:
            self.apply(self.radius)

    def disable(self):
        if self.hwnd:
            if self.target is not None:
                self.target.release()
            if self.visual is not None:
                self.visual.release()
            self.target = self.visual = self.size = self.position = None
            self.native.user.DestroyWindow(self.hwnd)
            self.hwnd = None
