"""A single resizable translucent top-level window, anchored to the mini view."""

from __future__ import annotations

import html

from PySide6.QtCore import (
    QAbstractAnimation, QEasingCurve, QEvent, QPoint, QRect, QRectF, QSize, Qt,
    QTimer, QVariantAnimation, Signal,
)
from PySide6.QtGui import QCursor, QGuiApplication, QPainter, QPainterPath
from PySide6.QtWidgets import QAbstractButton, QApplication, QToolTip, QWidget

from config import NAMES
from system_status.monitor import Snapshot
from . import status
from .art import (
    CJK, MONO, SOFT, TEXT, box, glyph, label,
    paint_agent, prepare_fonts, progress, surface, tint,
)
from .acrylic import Acrylic
from .cards import COMPACT_HEIGHT, PAIR, Entry, card, card_height, compact_card

GUTTER = 0
MINI_STEP = 56
MINI = QSize(16 + MINI_STEP * len(NAMES), 34)
HEADER, GAP, FOOTER = 58, 10, 50
PANEL_WIDTH = 360


def card_rects(entries: dict[str, Entry]) -> dict[str, QRect]:
    """Painting and hover targets share the same variable-height layout."""
    top = HEADER
    rects = {}
    pair = all(a in entries and len(entries[a].windows) <= 1 for a in PAIR)
    half = (PANEL_WIDTH - 32 - GAP) // 2
    for agent, entry in entries.items():
        if pair and agent in PAIR:
            if agent == PAIR[0]:
                rects[PAIR[0]] = QRect(16, top, half, COMPACT_HEIGHT)
                rects[PAIR[1]] = QRect(16 + half + GAP, top, half, COMPACT_HEIGHT)
                top += COMPACT_HEIGHT + GAP
            continue
        height = card_height(agent, entry)
        rects[agent] = QRect(16, top, PANEL_WIDTH - 32, height)
        top += height + GAP
    return rects


def bounded(point: QPoint, size: QSize, area: QRect) -> QPoint:
    return QPoint(max(area.x(), min(point.x(), area.right() - size.width() + 1)),
                  max(area.y(), min(point.y(), area.bottom() - size.height() + 1)))


class Control(QAbstractButton):
    def __init__(self, name: str, title: str, parent: QWidget):
        super().__init__(parent)
        self.name = name
        self.setAccessibleName(title)
        self.setToolTip(title)
        self.setFixedSize(30, 30)
        self.setFocusPolicy(Qt.TabFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.hotkey = True
        self.angle = 0.

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        active = self.underMouse() or self.hasFocus()
        if active or self.isDown():
            box(p, QRectF(self.rect()), 15, tint("#FFFFFF", 37 if self.isDown() else 21))
        color = TEXT if active else tint(TEXT, 156)
        if self.name == "hide":
            glyph(p, "hide", QRectF(9, 6.5, 17, 17), color)
            label(p, QRectF(32, 0, 36, 30), "隐藏", 12, color)
            if self.hotkey:
                label(p, QRectF(64, .5, 88, 29), "Ctrl Shift Q", 11, color, family=MONO)
        else:
            glyph(p, self.name, QRectF(6, 6, 18, 18), color, self.angle)
        p.end()

    def enterEvent(self, event):
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.update()
        super().leaveEvent(event)


class Dashboard(QWidget):
    statusActivityChanged = Signal(bool)
    refreshRequested = Signal()
    settingsRequested = Signal()
    hideRequested = Signal()
    moved = Signal(int, int)
    menuRequested = Signal(QPoint)

    def __init__(self, position: tuple[int, int] | None = None, *, show_system_status=True):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint |
                         Qt.NoDropShadowWindowHint)
        prepare_fonts()
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setWindowTitle("Quota Dashboard · 额度监控")
        self.setAccessibleName("额度监控，点击展开，按住拖动")
        self.setCursor(Qt.PointingHandCursor)
        self.last_checked = ""
        self.busy = False
        self._status_enabled = show_system_status
        self._status_hover = None
        self._status_data = Snapshot()
        self._scroll = 0
        self._expanded = False
        self._fraction = 0.
        self._press = None
        self._dragging = False
        self._anchor = self._start_anchor(position)
        self._controls = []
        self.acrylic = Acrylic(self)
        self.glass = False
        self.radius = 17
        self.refresh = self._button("refresh", "立即刷新", 242, self.refreshRequested.emit)
        self.settings = self._button("settings", "数据源与刷新设置", 278, self.settingsRequested.emit)
        self.collapse = self._button("collapse", "收起为胶囊", 314, self.toggle_expanded)
        self.hide_button = self._button("hide", "隐藏到托盘", 201, self.hideRequested.emit)
        self.hide_button.setFixedWidth(153)
        self._animation = QVariantAnimation(self)
        self._animation.setEasingCurve(QEasingCurve.OutExpo)
        self._animation.valueChanged.connect(self._frame)
        self._animation.finished.connect(self._finish)
        self._spinner = QTimer(self, interval=32)
        self._spinner.timeout.connect(self._spin)
        self.entries = {a: Entry() for a in NAMES}

    @property
    def entries(self):
        return self._entries

    @entries.setter
    def entries(self, entries):
        self._entries = entries
        rects = card_rects(entries)
        if rects != getattr(self, "_rects", None):
            self._rects = rects
            self.reposition()
        self.update()

    def _fit_panel(self):
        last = next(reversed(self._rects.values()))
        natural = last.bottom() + 1
        center = self._anchor + QPoint(MINI.width() // 2, MINI.height() // 2)
        screen = QGuiApplication.screenAt(center) or QGuiApplication.primaryScreen()
        available = screen.availableGeometry().height()
        extra = GAP + status.HEIGHT if self._status_enabled else 0
        bottom = min(natural, max(HEADER + 1, available - FOOTER - extra))
        self._content = QRect(0, HEADER, PANEL_WIDTH, bottom - HEADER)
        self._max_scroll = natural - bottom
        self._scroll = min(self._scroll, self._max_scroll)
        self._status_rect = QRect()
        if self._status_enabled:
            self._status_rect = QRect(16, bottom + GAP, PANEL_WIDTH - 32, status.HEIGHT)
            bottom = self._status_rect.bottom() + 1
        self.panel_size = QSize(PANEL_WIDTH, bottom + FOOTER)
        self._place_hide_button()

    def set_status_enabled(self, enabled: bool):
        if self._status_enabled != enabled:
            self._status_enabled = enabled
            self._status_hover = None
            QToolTip.hideText()
            self.reposition()
            self._status_activity()

    def _status_activity(self):
        active = self._status_enabled and self._expanded and self.isVisible() and not self.isMinimized()
        if not active:
            self._status_hover = None
        self.statusActivityChanged.emit(active)

    def showEvent(self, event):
        super().showEvent(event)
        self._status_activity()

    def hideEvent(self, event):
        self._status_hover = None
        self.statusActivityChanged.emit(False)
        super().hideEvent(event)

    def set_status_data(self, data: Snapshot):
        self._status_data = data
        if self._status_enabled and self._expanded and self.isVisible():
            self.update(self._status_rect)
            if self._status_hover is not None and QToolTip.isVisible():
                self._show_status_tip(self._status_hover, QCursor.pos())

    def _show_status_tip(self, index, global_pos):
        target = status.cell(self._status_rect, index)
        if not target.contains(self.mapFromGlobal(global_pos)):
            self._status_hover = None
            return
        self._status_hover = index
        text = html.escape(status.tooltip(index, self._status_data)).replace("\n", "<br>")
        QToolTip.showText(global_pos, f"<qt>{text}</qt>", self, target)

    def _place_hide_button(self):
        self.hide_button.move(PANEL_WIDTH - 16 - self.hide_button.width(), self.panel_size.height() - 40)

    def _button(self, name, tip, x, handler):
        b = Control(name, tip, self)
        b.move(x, 14)
        b.clicked.connect(handler)
        b.hide()
        self._controls.append(b)
        return b

    def set_hotkey(self, available: bool, tray_available: bool):
        self.hide_button.hotkey = available
        self.hide_button.setFixedWidth(153 if available else 69)
        self._place_hide_button()
        self.hide_button.setToolTip("隐藏到托盘" if available else "快捷键注册失败，可用托盘图标呼出")
        self.hide_button.setEnabled(available or tray_available)

    def set_busy(self, busy: bool):
        self.busy = busy
        self.refresh.setEnabled(not busy)
        if busy:
            self._spinner.start()
        else:
            self._spinner.stop()
            self.refresh.angle = 0.
        self.refresh.update()
        self.update()

    def _spin(self):
        self.refresh.angle = (self.refresh.angle + 14) % 360
        self.refresh.update()

    @property
    def expanded(self) -> bool:
        return self._expanded

    @staticmethod
    def _start_anchor(position):
        if position and all(abs(v) < 1_000_000 for v in position):
            point = QPoint(*position)
            screen = QGuiApplication.screenAt(point + QPoint(MINI.width() // 2, MINI.height() // 2))
            if screen:
                return bounded(point, MINI, screen.availableGeometry())
        area = QGuiApplication.primaryScreen().availableGeometry()
        return QPoint(area.right() - MINI.width() - 27, area.top() + 68)

    def _target(self):
        center = self._anchor + QPoint(MINI.width() // 2, MINI.height() // 2)
        screen = QGuiApplication.screenAt(center) or QGuiApplication.primaryScreen()
        area = screen.availableGeometry()
        self._anchor = bounded(self._anchor, MINI, area)
        offset = QPoint(MINI.width() - self.panel_size.width() if center.x() >= area.center().x() else 0,
                        MINI.height() - self.panel_size.height() if center.y() >= area.center().y() else 0)
        return bounded(self._anchor + offset, self.panel_size, area)

    def reposition(self):
        self._fit_panel()
        self._frame(self._fraction)

    def _frame(self, fraction):
        self._fraction = float(fraction)
        target = self._target()
        size = MINI + (self.panel_size - MINI) * self._fraction
        pos = self._anchor + (target - self._anchor) * self._fraction
        self.radius = 17.0 + 7.0 * self._fraction
        self.setGeometry(QRect(pos, size))
        self.glass = self.acrylic.apply(self.radius)
        self.update()

    def _finish(self):
        self._frame(float(self._expanded))
        for control in self._controls:
            control.setVisible(self._expanded)
        self.setCursor(Qt.ArrowCursor if self._expanded else Qt.PointingHandCursor)
        self.setAccessibleName("额度监控详情" if self._expanded else "额度监控，点击展开，按住拖动")

    def toggle_expanded(self):
        self.set_expanded(not self._expanded)

    def set_expanded(self, expanded, animate=True):
        self._animation.stop()
        self._expanded = expanded
        if expanded:
            self._fit_panel()
        self._status_activity()
        QToolTip.hideText()
        for b in self._controls:
            b.hide()
        if animate and self.isVisible() and self._fraction != float(expanded):
            self._animation.setStartValue(self._fraction)
            self._animation.setEndValue(float(expanded))
            self._animation.setDuration(330 if expanded else 260)
            self._animation.start()
        else:
            self._finish()

    def _mini(self, p):
        for i, (agent, entry) in enumerate(self.entries.items()):
            x = 13 + i * MINI_STEP
            paint_agent(p, agent, QRectF(x, 8.5, 17, 17))
            if entry.reading and entry.pct is None:
                # Absolute balances and local activity have no known denominator.
                for t in range(3):
                    box(p, QRectF(x + 22 + 9*t, 15.25, 6, 3.5), 1.75, SOFT)
            else:
                progress(p, QRectF(x + 22, 15.25, 24, 3.5), entry.pct, bool(entry.error))

    def _panel(self, p):
        has_activity = any(e.reading and e.reading.usage_only for e in self.entries.values())
        title = "额度与用量" if has_activity else "剩余额度"
        label(p, QRectF(21, 7, 107, 42), title, 18, TEXT, family=CJK, bold=True)
        demos = sum(e.mode == "mock" for e in self.entries.values())
        if demos:
            label(p, QRectF(122, 10, 76, 37), "演示" if demos == len(self.entries) else "部分演示", 12, SOFT)
        p.save()
        p.setClipRect(self._content, Qt.IntersectClip)
        p.translate(0, -self._scroll)
        for agent, rect in self._rects.items():
            p.save()
            p.translate(rect.topLeft())
            draw = compact_card if rect.width() < PANEL_WIDTH - 32 else card
            draw(p, agent, self.entries[agent], rect.width(), 0 < demos < len(self.entries))
            p.restore()
        p.restore()
        if self._max_scroll:
            view = self._content.height()
            ratio = view / (view + self._max_scroll)
            box(p, QRectF(PANEL_WIDTH - 9, HEADER + self._scroll * ratio, 3, view * ratio),
                1.5, tint(TEXT, 78))
        if self._status_enabled:
            status.draw(p, self._status_rect, self._status_data)
        footer_y = self.panel_size.height() - 40
        if self.busy:
            label(p, QRectF(23, footer_y, 125, 30), "正在刷新…", 12, SOFT)
        else:
            label(p, QRectF(23, footer_y, 51, 30), "检查于", 12, SOFT)
            label(p, QRectF(65, footer_y, 90, 30), self.last_checked or "--:--:--", 12, SOFT, family=MONO)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        surface(p, w, h, self.radius, self.glass)
        mask = QPainterPath()
        mask.addRoundedRect(QRectF(0, 0, w, h), self.radius, self.radius)
        p.setClipPath(mask)
        f = self._fraction
        if f < .46:
            p.save()
            p.setOpacity(max(0., 1 - f / .46))
            p.translate((w - MINI.width()) / 2, (h - MINI.height()) / 2)
            self._mini(p)
            p.restore()
        if f > .2:
            p.setOpacity(min(1., (f - .2) / .72))
            p.translate((w - self.panel_size.width()) / 2, -13 * (1 - f))
            self._panel(p)
        p.end()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            if self._animation.state() == QAbstractAnimation.Running:
                return
            self._press = event.globalPosition().toPoint()
            self._start = self.pos() + QPoint(GUTTER, GUTTER)
            self._dragging = False
        elif event.button() == Qt.RightButton:
            self.menuRequested.emit(event.globalPosition().toPoint())

    def mouseMoveEvent(self, event):
        if self._press is None or not event.buttons() & Qt.LeftButton:
            return
        point = event.globalPosition().toPoint()
        delta = point - self._press
        if not self._dragging and delta.manhattanLength() < QApplication.startDragDistance():
            return
        self._dragging = True
        self.setCursor(Qt.ClosedHandCursor)
        size = self.panel_size if self._expanded else MINI
        screen = QGuiApplication.screenAt(point) or self.screen()
        pos = bounded(self._start + delta, size, screen.availableGeometry())
        self.move(pos - QPoint(GUTTER, GUTTER))
        self._anchor = QPoint(pos)
        if self._expanded:
            center = pos + QPoint(size.width() // 2, size.height() // 2)
            if center.x() >= screen.availableGeometry().center().x():
                self._anchor.setX(pos.x() + size.width() - MINI.width())
            if center.y() >= screen.availableGeometry().center().y():
                self._anchor.setY(pos.y() + size.height() - MINI.height())

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.LeftButton or self._press is None:
            return
        self._press = None
        if self._dragging:
            self._dragging = False
            self.moved.emit(self._anchor.x(), self._anchor.y())
            self.setCursor(Qt.ArrowCursor if self._expanded else Qt.PointingHandCursor)
        else:
            self.toggle_expanded()

    def _scroll_by(self, delta):
        self._scroll = max(0, min(self._max_scroll, self._scroll + delta))
        QToolTip.hideText()
        self.update()

    def wheelEvent(self, event):
        if self._expanded and self._max_scroll:
            self._scroll_by(-event.pixelDelta().y() or -round(event.angleDelta().y() * 0.55))
            event.accept()
        else:
            super().wheelEvent(event)

    def event(self, event):
        if event.type() == QEvent.ToolTip:
            x, y = event.pos().x() - GUTTER, event.pos().y() - GUTTER
            self._status_hover = None
            if self._expanded and self._status_rect.contains(x, y):
                index = next(i for i in range(4) if status.cell(self._status_rect, i).contains(x, y))
                self._show_status_tip(index, event.globalPos())
                return True
            if self._expanded:
                agent = None
                if self._content.contains(x, y):
                    agent = next((a for a, rect in self._rects.items()
                                  if rect.contains(x, y + self._scroll)), None)
            else:
                agent = tuple(self.entries)[min(len(self.entries) - 1, max(0, (x - 8) // MINI_STEP))]
            if agent is not None:
                tip = self.entries[agent].describe(agent)
                if not self._expanded:
                    tip += "\n点击展开  ·  按住拖动"
                text = "<qt>" + html.escape(tip).replace("\n", "<br>") + "</qt>"
                QToolTip.showText(event.globalPos(), text, self)
            else:
                QToolTip.hideText()
            return True
        return super().event(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            if self._expanded:
                self.toggle_expanded()
            else:
                self.hideRequested.emit()
        elif event.key() in (Qt.Key_Space, Qt.Key_Return):
            self.toggle_expanded()
        elif event.key() == Qt.Key_F5:
            self.refreshRequested.emit()
        elif self._expanded and event.key() in (Qt.Key_PageUp, Qt.Key_PageDown):
            self._scroll_by(self._content.height() * (1 if event.key() == Qt.Key_PageDown else -1))
        else:
            super().keyPressEvent(event)

    def closeEvent(self, event):
        event.ignore()
        self.hideRequested.emit()
