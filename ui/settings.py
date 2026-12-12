"""Source selection is staged until the user explicitly applies the changes."""

from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QPoint, QRectF, Qt, QVariantAnimation
from PySide6.QtGui import QFontMetricsF, QPainter
from PySide6.QtWidgets import (
    QAbstractButton, QAbstractSpinBox, QButtonGroup, QComboBox, QDialog, QFileDialog, QHBoxLayout,
    QLabel, QLineEdit, QPushButton, QScrollArea, QSizePolicy, QSpinBox, QStackedWidget, QVBoxLayout,
    QWidget,
)

import config
import startup
from config import MODES, NAMES, SPECIAL, Preferences, check_source
from providers import Source, default_codex_path
from .art import ACCENT, GREEN, MUTED, SANS, TEXT, box, font, glyph, label, paint_agent, surface, tint
from .dashboard import Control, bounded
from .acrylic import Acrylic

STYLE = """
QLabel, QComboBox, QSpinBox, QLineEdit, QPushButton {
    font: 13px "Microsoft YaHei UI"; color:#F5F5F7; background:transparent;
}
QLabel#title { font-size:19px; font-weight:bold; }
QLabel#hint { font-size:12px; color:#c7c7cc; }
QLabel#error { font-size:12px; color:#FF9F89; }
QLabel#note { font-size:13px; background:rgba(255,255,255,13); border-radius:14px;
    padding:14px; color:#d1d1d6; }
QComboBox, QLineEdit, QSpinBox {
    background:rgba(0,0,0,49); border:1px solid rgba(255,255,255,24);
    padding:0 11px; border-radius:11px; selection-background-color:#0A84FF;
}
QComboBox:focus, QLineEdit:focus, QSpinBox:focus {border:1px solid #66ABFF;}
QComboBox::drop-down { border:none; width:30px; }
QComboBox::down-arrow { image:none; }
QComboBox QAbstractItemView {
    font:13px "Microsoft YaHei UI"; color:#F5F5F7; background:#2c2c2e;
    border:1px solid #49494c; selection-background-color:#0A84FF;
    selection-color:white; outline:0px; padding:4px;
}
QComboBox QAbstractItemView::item { min-height:30px; padding-left:6px; }
QPushButton {background:rgba(255,255,255,22); border:0; border-radius:12px; padding:0 12px;}
QPushButton:hover {background:rgba(255,255,255,36);}
QPushButton:pressed {background:rgba(255,255,255,15);}
QPushButton:focus {border:1px solid #66ABFF;}
QPushButton#save {background:#F5F5F7; border-radius:18px; color:#1C1C1E; font-weight:bold;}
QPushButton#save:hover {background:white;}
QPushButton#step {font:18px "Segoe UI Variable"; padding:0; border-radius:18px;}
QSpinBox {font:14px "Cascadia Mono"; padding:0;}
QScrollArea {border:0; background:transparent;}
QScrollBar:vertical {width:8px; background:transparent;}
QScrollBar::handle:vertical {background:rgba(255,255,255,78); border-radius:4px; min-height:28px;}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {height:0;}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {background:transparent;}
"""


def action(text, handler, width=None, name=""):
    button = QPushButton(text)
    button.setAutoDefault(False)
    button.setObjectName(name)
    button.setFixedHeight(36)
    if width:
        button.setFixedWidth(width)
    button.clicked.connect(handler)
    button.setCursor(Qt.PointingHandCursor)
    return button


def note(text, name="hint"):
    widget = QLabel(text)
    widget.setObjectName(name)
    widget.setTextFormat(Qt.PlainText)
    widget.setWordWrap(True)
    return widget


def field(placeholder, value=""):
    edit = QLineEdit(value)
    edit.setPlaceholderText(placeholder)
    edit.setFixedHeight(38)
    return edit


class Select(QComboBox):
    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        glyph(p, "collapse", QRectF(self.width() - 29, 11, 16, 16), MUTED, 180)
        p.end()

    def wheelEvent(self, event):
        event.ignore()


class SettingsSwitch(QAbstractButton):
    """Keyboard-operable toggle. Changes are staged until Save."""
    def __init__(self, name: str, tooltip: str):
        super().__init__()
        self.setAccessibleName(name)
        self.setToolTip(tooltip)
        self.setCheckable(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setFixedSize(48, 28)
        self.setCursor(Qt.PointingHandCursor)
        self.animation = QVariantAnimation(self, duration=140)
        self.animation.setEasingCurve(QEasingCurve.OutCubic)
        self.animation.valueChanged.connect(lambda _: self.update())
        self.toggled.connect(self._slide)

    def _slide(self, state):
        if not self.isVisible():
            return
        self.animation.stop()
        self.animation.setStartValue(0. if state else 1.)
        self.animation.setEndValue(float(state))
        self.animation.start()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if not self.isEnabled():
            p.setOpacity(.4)
        if self.hasFocus():
            box(p, QRectF(.5, .5, 47, 27), 13.5, Qt.NoBrush, tint(ACCENT, 220))
        background = GREEN if self.isChecked() else tint("#FFFFFF", 55 if self.underMouse() else 41)
        box(p, QRectF(2, 2, 44, 24), 12, background)
        fraction = self.animation.currentValue() if self.animation.state() == QVariantAnimation.Running else float(self.isChecked())
        box(p, QRectF(4 + 20 * fraction, 4, 20, 20), 10, "#FFFFFF")
        p.end()


class Tab(QPushButton):
    def __init__(self, agent: str):
        super().__init__()
        self.agent = agent
        self.setAccessibleName(NAMES[agent])
        self.setAutoDefault(False)
        self.setCursor(Qt.PointingHandCursor)
        self.setCheckable(True)
        self.setFixedHeight(40)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        active = self.isChecked()
        edge = tint(TEXT, 54 if self.hasFocus() else 0)
        fill = tint("#FFFFFF", 36 if active else (18 if self.underMouse() else 8))
        box(p, QRectF(.5, .5, self.width()-1, 39), 9, fill, edge)
        name = NAMES[self.agent]
        w = QFontMetricsF(font(13, SANS, True)).horizontalAdvance(name)
        x = (self.width() - w - 25) / 2
        paint_agent(p, self.agent, QRectF(x, 11, 18, 18))
        label(p, QRectF(x + 25, 0, w + 3, 39), name, 13,
              TEXT if active else "#c7c7cc", family=SANS, bold=True)
        p.end()


class SourceEditor(QWidget):
    def __init__(self, agent, src):
        super().__init__()
        self.agent = agent
        self.original = src
        self._paths = {src.mode: src.path}
        self._mode = src.mode
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        layout.addWidget(QLabel("数据来源"))
        self.select = Select()
        self.select.setAccessibleName("数据来源")
        self.select.setFixedHeight(38)
        modes = ["file", "api", "mock"]
        if agent in SPECIAL:
            modes.insert(0, SPECIAL[agent])
            if src.mode == "agy":
                modes.insert(1, "agy")
        for mode in modes:
            self.select.addItem(MODES[mode], mode)
        self.select.setCurrentIndex(max(0, self.select.findData(src.mode)))
        layout.addWidget(self.select)
        layout.addSpacing(4)
        self.prompt = QLabel()
        layout.addWidget(self.prompt)
        path_row = QHBoxLayout()
        self.path = field("", src.path)
        self.path.setAccessibleName("本地路径")
        self.pick = action("浏览", self.choose_file)
        self.folder = action("目录", self.choose_folder)
        path_row.addWidget(self.path, 1)
        path_row.addWidget(self.pick)
        path_row.addWidget(self.folder)
        layout.addLayout(path_row)
        self.url = field("https://example.com/quota", src.url)
        self.url.setAccessibleName("API 地址")
        self.url.setMaxLength(4096)
        self.key = field("可选，仅通过 HTTPS 发送", src.key)
        self.key.setAccessibleName("API Key")
        self.key.setEchoMode(QLineEdit.Password)
        self.key.setMaxLength(4096)
        self.key_label = QLabel("API Key")
        self.url.textEdited.connect(self._endpoint_changed)
        for w in (self.url, self.key_label, self.key):
            layout.addWidget(w)
        self.hint = note("")
        layout.addWidget(self.hint)
        self.demo = note("此工具的额度采用演示数据，系统状态条独立刷新。", "note")
        layout.addWidget(self.demo)
        layout.addStretch(1)
        self.select.currentIndexChanged.connect(self.mode_changed)
        self.mode_changed()

    def _endpoint_changed(self, value):
        # Changing the destination requires re-entering a saved bearer credential.
        if self.original.key and self.key.text() == self.original.key and value != self.original.url:
            self.key.clear()
            self.key.setPlaceholderText("地址已变更，请重新输入密钥")

    def mode_changed(self):
        mode = self.select.currentData()
        self._paths[self._mode] = self.path.text()
        self._mode = mode
        self.path.setText(self._paths.get(mode, ""))
        is_path = mode in ("file", "codex", "agy", "antigravity")
        self.demo.setVisible(mode == "mock")
        for w in (self.key, self.key_label, self.url):
            w.setVisible(mode in ("api", "workbuddy"))
        self.path.setVisible(is_path)
        self.pick.setVisible(is_path)
        self.folder.setVisible(mode == "codex")
        self.prompt.setVisible(mode != "mock")
        self.hint.setVisible(mode != "mock")
        if mode == "mock":
            suggestion = {
                "antigravity": "如已登录 Antigravity CLI，可切换至命令行数据源。",
                "codex": "选择 Codex 本地会话，即可读取最近的额度快照。",
                "workbuddy": "可接入包含积分用量的 JSON 文件或自定义接口。",
            }[self.agent]
            self.demo.setText("此工具使用模拟额度，系统状态条独立刷新。\n\n" + suggestion)
        elif mode == "api":
            self.url.setPlaceholderText("https://example.com/quota")
            self.prompt.setText("API 地址")
            self.hint.setText("GET 请求需返回额度 JSON。密钥以 Bearer 发送，连接信息由 Windows 加密保存。")
        elif mode == "file":
            self.prompt.setText("额度文件")
            self.path.setPlaceholderText(r"C:\Data\usage.json")
            self.hint.setText('示例  {"used": 42, "total": 100, "unit": "次"}\n可添加 reset_at，使用 Unix 秒或带时区的时间。')
        elif mode in ("agy", "antigravity"):
            self.prompt.setText("命令行程序（可选）")
            self.path.setPlaceholderText("自动查找 agy.exe 或填写完整路径")
            self.hint.setText("自动查找 Google 签名的 agy.exe，分组展示周限额和 5h 限额。胶囊显示最低剩余比例。")
        elif mode == "workbuddy":
            self.prompt.setText("已授权的余额接口（可选）")
            self.url.setPlaceholderText("留空时使用 WorkBuddy 客户端")
            self.hint.setText("优先查询已配置的接口，失败时读取客户端积分页或账号菜单。页面不可读时显示带时间的快照。请勿填写登录令牌。")
        elif mode == "codex":
            self.prompt.setText("会话目录或 JSONL 文件（可选）")
            self.path.setPlaceholderText(default_codex_path())
            self.hint.setText("留空时自动读取本机最近的额度快照。各周期分别展示，胶囊显示最低剩余比例。")
        self.pick.setText("文件" if mode == "codex" else "浏览")

    def choose_file(self):
        filters = {"antigravity": "Antigravity CLI (agy.exe)", "agy": "Antigravity CLI (agy.exe)", "codex": "Codex 会话 (*.jsonl)",
                   "file": "额度文件 (*.json);;所有文件 (*)"}
        path, _ = QFileDialog.getOpenFileName(self, "选择文件", "", filters[self._mode])
        if path:
            self.path.setText(path)

    def choose_folder(self):
        path = QFileDialog.getExistingDirectory(self, "选择 sessions 目录", default_codex_path())
        if path:
            self.path.setText(path)

    def source(self):
        mode = self.select.currentData()
        if mode in ("api", "workbuddy"):
            return Source(mode, url=self.url.text().strip(), key=self.key.text().strip())
        return Source(mode, path=self.path.text().strip().strip('"') if mode != "mock" else "")


class EditorStack(QStackedWidget):
    def heightForWidth(self, width):
        # Only the active source needs to fit inside the scrolling viewport.
        page = self.currentWidget()
        return page.layout().heightForWidth(width) if page else 0


class Settings(QDialog):
    def __init__(self, prefs: Preferences, parent=None, hotkey=True):
        super().__init__(parent, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint |
                         Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setWindowTitle("Quota Dashboard · 设置")
        self.setStyleSheet(STYLE)
        self.setFixedWidth(434)
        self.acrylic = Acrylic(self)
        self.glass = False
        self._press = None
        self.result_prefs = prefs
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 23)
        layout.setSpacing(12)
        head = QHBoxLayout()
        title = QLabel("数据与刷新")
        title.setObjectName("title")
        head.addWidget(title)
        head.addStretch()
        close = Control("close", "关闭设置", self)
        close.clicked.connect(self.reject)
        head.addWidget(close)
        layout.addLayout(head)
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(QLabel("自动刷新间隔"))
        row.addStretch()
        self.minutes = QSpinBox()
        self.minutes.setAccessibleName("刷新间隔（分钟）")
        self.minutes.setRange(1, 1440)
        self.minutes.setValue(prefs.minutes)
        self.minutes.setAlignment(Qt.AlignCenter)
        self.minutes.setButtonSymbols(QAbstractSpinBox.NoButtons)
        self.minutes.setFixedSize(58, 36)
        row.addWidget(action("−", self.minutes.stepDown, 36, "step"))
        row.addWidget(self.minutes)
        row.addWidget(action("+", self.minutes.stepUp, 36, "step"))
        row.addSpacing(3)
        row.addWidget(QLabel("分钟"))
        layout.addLayout(row)
        switches = QVBoxLayout()
        switches.setSpacing(6)
        login = QHBoxLayout()
        self.startup_switch = SettingsSwitch("开机自动启动", "登录当前 Windows 用户时自动显示胶囊")
        login.addWidget(QLabel(self.startup_switch.accessibleName()))
        login.addStretch()
        self._startup_before = False
        try:
            self._startup_before = startup.is_enabled()
            self.startup_switch.setChecked(self._startup_before)
        except ValueError as exc:
            self.startup_switch.setEnabled(False)
            self.startup_switch.setToolTip(str(exc))
            login.addWidget(note("启动项不可用"))
        login.addWidget(self.startup_switch)
        switches.addLayout(login)
        status = QHBoxLayout()
        self.status_switch = SettingsSwitch("显示底部系统状态条", "在展开的悬浮窗底部显示系统状态")
        self.status_switch.setChecked(prefs.show_system_status)
        status.addWidget(QLabel(self.status_switch.accessibleName()))
        status.addStretch()
        status.addWidget(self.status_switch)
        switches.addLayout(status)
        layout.addLayout(switches)
        tabs = QHBoxLayout()
        tabs.setSpacing(6)
        self.group = QButtonGroup(self)
        self.stack = EditorStack()
        self.stack.setMinimumHeight(0)
        self.stack.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Ignored)
        self.editors = {}
        for i, (agent, src) in enumerate(prefs.sources.items()):
            tab = Tab(agent)
            self.group.addButton(tab, i)
            tabs.addWidget(tab, 1)
            self.editors[agent] = SourceEditor(agent, src)
            self.stack.addWidget(self.editors[agent])
        self.group.idClicked.connect(self.stack.setCurrentIndex)
        self.group.button(0).setChecked(True)
        layout.addLayout(tabs)
        layout.addSpacing(1)
        # At high scaling on short displays only the form needs to scroll.
        self.form = QScrollArea()
        self.form.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.form.setWidgetResizable(True)
        self.form.setWidget(self.stack)
        self.stack.setAutoFillBackground(False)
        self.form.viewport().setAutoFillBackground(False)
        layout.addWidget(self.form, 1)
        self.error = note("", "error")
        self.error.hide()
        layout.addWidget(self.error)
        foot = QHBoxLayout()
        shortcut = note("隐藏 / 呼出  Ctrl + Shift + Q" if hotkey else "请用托盘显示或隐藏")
        shortcut.setWordWrap(False)
        foot.addWidget(shortcut)
        foot.addStretch()
        foot.addWidget(action("取消", self.reject, 65))
        self.save_button = action("保存并刷新", self.apply, 108, "save")
        foot.addWidget(self.save_button)
        layout.addLayout(foot)
        self._fit()
        self.stack.currentChanged.connect(self._fit)
        for editor in self.editors.values():
            editor.select.currentIndexChanged.connect(self._fit)

    def _fit(self):
        self.error.hide()
        self._resize_form()
        self.form.verticalScrollBar().setValue(0)

    def _resize_form(self, extra=0):
        area = self.screen().availableGeometry()
        mode = self.stack.currentWidget().select.currentData()
        height = {"mock": 474, "api": 580, "workbuddy": 600}.get(mode, 510) + extra
        self.setFixedHeight(min(height, area.height()))
        if self.isVisible():
            self.move(bounded(self.pos(), self.size(), area))

    def _warn(self, text):
        self._fit()
        self.error.setText(text)
        self.error.show()
        self._resize_form(33)

    def apply(self):
        sources = {}
        for i, (agent, editor) in enumerate(self.editors.items()):
            src = editor.source()
            try:
                check_source(agent, src)
            except ValueError as exc:
                self.group.button(i).click()
                self._warn(str(exc))
                return
            sources[agent] = src
        prefs = Preferences(self.minutes.value(), sources, self.status_switch.isChecked())
        target = self.startup_switch.isChecked()
        changed = self.startup_switch.isEnabled() and target != self._startup_before
        run_written = False
        try:
            if changed:
                startup.set_enabled(target)
                run_written = True
            config.save(prefs)
        except (ValueError, OSError) as exc:
            if run_written:
                try:
                    startup.set_enabled(self._startup_before)
                except ValueError:
                    self._startup_before = target
                    self._warn("配置保存失败，但启动项已更改，请检查开关。")
                    return
            self._warn(str(exc) if isinstance(exc, ValueError) else "写入失败，请检查本地目录权限")
            return
        self.result_prefs = prefs
        self.accept()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        surface(p, self.width(), self.height(), 24, self.glass)
        p.end()

    def showEvent(self, event):
        super().showEvent(event)
        self.glass = self.acrylic.apply(24)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._press = event.globalPosition().toPoint() - self.pos()

    def mouseMoveEvent(self, event):
        if self._press is not None and event.buttons() & Qt.LeftButton:
            self.move(event.globalPosition().toPoint() - self._press)

    def mouseReleaseEvent(self, event):
        self._press = None

    def place(self, parent):
        area = parent.screen().availableGeometry()
        r = parent.geometry()
        x = r.x() - self.width() - 12 if r.center().x() >= area.center().x() else r.right() + 13
        self.move(bounded(QPoint(x, r.y()), self.size(), area))
