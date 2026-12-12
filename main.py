"""Windows entry point. Start with run.cmd or python main.py."""

from __future__ import annotations

import hashlib
import sys
import time

from PySide6.QtCore import QObject, QPoint, QTimer, Qt
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMessageBox

import config
from config import NAMES
from monitor import Monitor
from native import GlobalHotkey, Tray
from system_status.monitor import SystemMonitor
from ui.art import app_icon
from ui.cards import balance, percentage
from ui.dashboard import Dashboard
from ui.settings import Settings


class Controller(QObject):
    def __init__(self, app: QApplication):
        super().__init__(app)
        self.app = app
        self.settings = None
        self._reshow_settings = False
        prefs, warning = config.load()
        self.window = Dashboard(config.load_position(), show_system_status=prefs.show_system_status)
        self.system = SystemMonitor(self)
        self.system.changed.connect(self.window.set_status_data)
        self.window.statusActivityChanged.connect(self.system.set_active)
        self.system.set_enabled(prefs.show_system_status)
        self.tray = Tray(app.windowIcon(), self)
        self.hotkey = GlobalHotkey(self)
        self.monitor = Monitor(prefs, self)
        self.monitor.changed.connect(self._changed)
        self.monitor.busyChanged.connect(self._busy)
        self.window.refreshRequested.connect(self.monitor.refresh)
        self.window.settingsRequested.connect(self.open_settings)
        self.window.hideRequested.connect(self.hide)
        self.window.moved.connect(self._save_position)
        self.window.menuRequested.connect(self._menu)
        self.tray.toggleRequested.connect(self.toggle)
        self.tray.settingsRequested.connect(self.open_settings)
        self.tray.refreshRequested.connect(self.monitor.refresh)
        self.tray.quitRequested.connect(app.quit)
        self.hotkey.activated.connect(self.toggle)
        self.hotkey_ok = self.hotkey.register()
        self.window.set_hotkey(self.hotkey_ok, self.tray.isAvailable())
        self.clock = QTimer(self, interval=1000)
        self.clock.timeout.connect(self._tick)
        self.clock.start()
        self._minimum_spin = QTimer(self, singleShot=True)
        self._minimum_spin.timeout.connect(lambda: self.window.set_busy(False))
        self._tick_at = time.time()
        app.aboutToQuit.connect(self.stop)
        app.screenRemoved.connect(lambda _: self.window.reposition())
        for screen in app.screens():
            screen.availableGeometryChanged.connect(self.window.reposition)
        app.screenAdded.connect(lambda screen: screen.availableGeometryChanged.connect(self.window.reposition))
        self.tray.show()
        self.window.show()
        self._changed()
        self.monitor.refresh()
        if warning:
            QTimer.singleShot(150, lambda: QMessageBox.warning(self.window, "设置读取失败", warning))

    def _tick(self):
        now = time.time()
        if now - self._tick_at > 30 or now < self._tick_at - 2:
            self.monitor.refresh()  # Resume from sleep or a large clock change.
        self._tick_at = now
        if self.window.expanded and self.window.isVisible():
            self.window.update()

    def _busy(self, value):
        if value:
            self._minimum_spin.stop()
            self._start = time.monotonic()
            self.window.set_busy(True)
        else:
            remaining = round(490 - (time.monotonic() - self._start) * 1000)
            self._minimum_spin.start(max(0, remaining))

    def _changed(self):
        self.window.entries = self.monitor.entries
        self.window.last_checked = self.monitor.last_checked
        lines = ["Quota Dashboard  ·  剩余额度"]
        for agent, entry in self.monitor.entries.items():
            result = percentage(entry.pct) if entry.pct is not None else ("获取失败" if entry.error else "读取中")
            if entry.reading and entry.pct is None:
                result = balance(entry.reading) + ("（快照）" if entry.reading.cached else "")
            suffix = "（演示）" if entry.mode == "mock" else ""
            lines.append(f"{NAMES[agent]}   {result}{suffix}")
        self.tray.setToolTip("\n".join(lines))
        self.window.update()

    def _menu(self, pos: QPoint):
        self.tray.contextMenu().popup(pos)

    def _save_position(self, x: int, y: int):
        try:
            config.save_position(x, y)
        except OSError:
            self.tray.showMessage("Quota Dashboard", "未能保存悬浮窗位置，请检查目录权限。")

    def show(self):
        self.window.reposition()
        self.window.show()
        self.window.raise_()
        if self.settings and self._reshow_settings:
            self.settings.show()
            self.settings.raise_()
        self._reshow_settings = False

    def hide(self):
        if not (self.tray.isAvailable() or self.hotkey_ok):
            self._menu(self.window.geometry().center())
            return
        if self.settings and self.settings.isVisible():
            self._reshow_settings = True
            self.settings.hide()
        self.window.hide()

    def toggle(self):
        if self.window.isVisible():
            self.hide()
        else:
            self.show()

    def open_settings(self):
        if not self.window.isVisible():
            self.show()
        if self.settings is None:
            self.settings = Settings(self.monitor.prefs, self.window, self.hotkey_ok)
            self.settings.place(self.window)
            self.settings.finished.connect(self._settings_done)
        self.settings.show()
        self.settings.raise_()
        self.settings.activateWindow()

    def _settings_done(self, result):
        dialog, self.settings = self.settings, None
        if result == Settings.Accepted:
            self.system.set_enabled(dialog.result_prefs.show_system_status)
            self.window.set_status_enabled(dialog.result_prefs.show_system_status)
            self.monitor.configure(dialog.result_prefs)
            self.monitor.refresh()
            self.window.set_expanded(True)
        dialog.deleteLater()

    def stop(self):
        self.system.close()
        self.monitor.close()
        self.hotkey.unregister()
        self.tray.hide()
        self.window.hide()


def single_instance(app: QApplication) -> QLocalServer | None:
    """Re-running the launcher reveals the existing widget, even if hidden."""
    user_id = hashlib.sha256(str(config.DATA_DIR).encode()).hexdigest()[:16]
    name = f"QuotaDashboard-{user_id}"
    socket = QLocalSocket()
    socket.connectToServer(name)
    if socket.waitForConnected(250):
        socket.disconnectFromServer()
        return None
    server = QLocalServer(app)
    server.setSocketOptions(QLocalServer.UserAccessOption)
    if not server.listen(name):
        return None
    return server


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("Quota Dashboard")
    app.setStyle("Fusion")
    app.setQuitOnLastWindowClosed(False)
    app.setStyleSheet("""
        QToolTip { background:#262628; color:#F5F5F7; border:1px solid #454548;
                   padding:6px; font:12px "Microsoft YaHei UI"; }
    """)
    server = single_instance(app)
    if server is None:
        return 0
    app.setWindowIcon(app_icon())
    controller = Controller(app)

    def reveal():
        while server.hasPendingConnections():
            server.nextPendingConnection().deleteLater()
        controller.show()

    server.newConnection.connect(reveal)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
