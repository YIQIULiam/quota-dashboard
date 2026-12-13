"""Resolution-independent drawing helpers for the floating surface and its controls."""

import os
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QFileInfo, QPointF, QRectF, Qt, QSize
from PySide6.QtGui import (
    QColor, QFont, QFontMetricsF, QIcon, QLinearGradient, QPainter,
    QPen, QPixmap, QFontDatabase,
)
from PySide6.QtWidgets import QFileIconProvider

TEXT = "#F5F5F7"
MUTED = "#8E8E93"
SOFT = "#C7C7CC"
ACCENT = "#0A84FF"
GREEN, AMBER, RED = "#30D158", "#FF9F0A", "#FF453A"
SANS = "SF Pro Display"
CJK = "Microsoft YaHei UI"
MONO = "Cascadia Mono"
LEFT, RIGHT, CENTER = Qt.AlignLeft, Qt.AlignRight, Qt.AlignHCenter
NO_PEN = Qt.NoPen


def usage_colors(remaining_pct: float) -> str:
    return RED if remaining_pct <= 10 else AMBER if remaining_pct <= 30 else GREEN


def tint(color: str, a: int) -> QColor:
    c = QColor(color)
    c.setAlpha(a)
    return c


@lru_cache(maxsize=1)
def _families():
    return set(QFontDatabase.families())


@lru_cache(maxsize=80)
def font(size: int, family: str = SANS, bold: bool = False) -> QFont:
    f = QFont()
    names = {
        SANS: [SANS, "Segoe UI Variable Display", "Segoe UI Variable", "Inter", "Segoe UI"],
        MONO: ["SF Mono", MONO, "Consolas"],
        CJK: ["PingFang SC", CJK, "Microsoft YaHei"],
    }[family]
    f.setFamilies([x for x in names if x in _families()] + [CJK])
    if family == MONO:
        f.setFeature(QFont.Tag("tnum"), 1)
        f.setFixedPitch(True)
    f.setPixelSize(size)
    f.setWeight(QFont.DemiBold if bold else QFont.Normal)
    f.setHintingPreference(QFont.PreferNoHinting)
    return f


def prepare_fonts():
    # Resolve Windows font substitution once, before a click starts an animation.
    for face, size, text in ((CJK, 17, "额度监控"), (SANS, 16, "Codex"),
                             (MONO, 25, "36%")):
        QFontMetricsF(font(size, face, True)).horizontalAdvance(text)


def label(p: QPainter, rect: QRectF, value: str, size: int, color=TEXT,
          align=LEFT, family=CJK, bold=False) -> None:
    f = font(size, family, bold)
    p.setFont(f)
    p.setPen(QColor(color))
    value = QFontMetricsF(f).elidedText(value, Qt.ElideRight, rect.width())
    p.drawText(rect, align | Qt.AlignVCenter | Qt.TextSingleLine, value)


def box(p: QPainter, r: QRectF, radius: float, fill, edge=None) -> None:
    p.setBrush(QColor(fill) if isinstance(fill, str) else fill)
    p.setPen(QPen(edge, 1) if edge is not None else NO_PEN)
    p.drawRoundedRect(r, radius, radius)


def surface(p: QPainter, w: int, h: int, radius: float, glass: bool) -> None:
    """Tint only. The pixels underneath come from Windows' live host backdrop."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    box(p, QRectF(0, 0, w, h), radius, QColor(20, 20, 23, 218 if glass else 255))
    rim = QLinearGradient(0, 0, 0, h)
    rim.setColorAt(0, QColor(255, 255, 255, 46))
    rim.setColorAt(1, QColor(255, 255, 255, 15))
    pen = QPen(rim, 1)
    pen.setCosmetic(True)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    delta = .5 / p.device().devicePixelRatioF()
    p.drawRoundedRect(QRectF(delta, delta, w - 2*delta, h - 2*delta),
                      radius - delta, radius - delta)
    p.restore()


def progress(p: QPainter, r: QRectF, pct: float | None, failed=False) -> None:
    """Both fill length and color encode remaining capacity."""
    radius = r.height() / 2
    # At exactly zero the empty track itself carries the warning.
    box(p, r, radius, tint(RED, 104) if pct == 0 else QColor(255, 255, 255, 26))
    if pct is None:
        if failed:
            p.setPen(QPen(QColor(MUTED), 1.6, Qt.DotLine, Qt.RoundCap))
            p.drawLine(r.center() - QPointF(5, 0), r.center() + QPointF(5, 0))
        return
    if pct > 0:
        length = max(1.5, r.width() * pct / 100)
        box(p, QRectF(r.left(), r.top(), length, r.height()),
            min(radius, length / 2), usage_colors(pct))


def mark(p: QPainter, r: QRectF) -> None:
    p.save()
    p.translate(r.topLeft())
    p.scale(r.width()/24, r.height()/24)
    for x, y, h in ((2, 11, 9), (10, 4, 16), (18, 8, 12)):
        box(p, QRectF(x, y, 4.6, h), 2.3, TEXT)
    p.restore()


def app_icon() -> QIcon:
    icon = QIcon()
    for n in (16, 24, 32, 48, 64, 128, 256):
        pm = QPixmap(n, n)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        p.scale(n / 32, n / 32)
        box(p, QRectF(0, 0, 32, 32), 8, "#1C1C1E")
        mark(p, QRectF(3, 3, 26, 26))
        p.end()
        icon.addPixmap(pm)
    return icon


def _stroke(p: QPainter, color, width: float) -> None:
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(QColor(color), width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))


def glyph(p: QPainter, name: str, r: QRectF, color=MUTED, angle=0.) -> None:
    p.save()
    p.translate(r.center())
    p.rotate(angle)
    p.scale(r.width() / 24, r.height() / 24)
    p.translate(-12, -12)
    _stroke(p, color, 1.7)
    pt = QPointF
    if name == "clock":
        p.drawEllipse(pt(12, 12), 9, 9)
        p.drawPolyline([pt(12, 6.7), pt(12, 12.4), pt(15.4, 14.1)])
    elif name == "refresh":
        p.drawArc(QRectF(3.5, 4, 17, 17), 48*16, 298*16)
        p.drawPolyline([pt(18, 1.5), pt(18.4, 6.6), pt(13.1, 6.9)])
    elif name == "settings":
        for y, x in ((6, 14.8), (12, 8.2), (18, 15.8)):
            p.drawLine(pt(2.7, y), pt(x-2.2, y))
            p.drawEllipse(pt(x, y), 2.2, 2.2)
            p.drawLine(pt(x+2.2, y), pt(21.3, y))
    elif name == "hide":
        p.drawRoundedRect(QRectF(1.5, 6, 21, 12), 6, 6)
        p.drawLine(pt(8, 12), pt(16, 12))
    elif name == "collapse":
        p.drawPolyline([pt(5, 15), pt(12, 8), pt(19, 15)])
    elif name == "close":
        p.drawLine(pt(6, 6), pt(18, 18))
        p.drawLine(pt(6, 18), pt(18, 6))
    elif name == "pulse":
        p.drawPolyline([pt(2, 12), pt(6, 12), pt(9, 5), pt(14, 19), pt(17, 12), pt(22, 12)])
    elif name == "error":
        p.drawEllipse(pt(12, 12), 9, 9)
        p.drawLine(pt(12, 7), pt(12, 13))
        p.drawPoint(pt(12, 16.5))
    p.restore()


def _fallback(agent: str) -> QIcon:
    """Small original vector symbols for machines without the native icons."""
    pm = QPixmap(128, 128)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(4, 4)
    g = QLinearGradient(4, 0, 27, 32)
    if agent == "codex":
        g.setColorAt(0, QColor("#93dfff"))
        g.setColorAt(.5, QColor("#448cfc"))
        g.setColorAt(1, QColor("#615ae8"))
        box(p, QRectF(1, 1, 30, 30), 9, g)
        _stroke(p, "#ffffff", 2.6)
        p.drawPolyline([QPointF(8.5, 10), QPointF(14, 15.5), QPointF(8.5, 21)])
        p.drawLine(QPointF(16.8, 21), QPointF(23.5, 21))
    elif agent == "antigravity":
        for y, c in ((0, "#ffb933"), (.4, "#fa6776"), (.65, "#56afff"), (1, "#516dff")):
            g.setColorAt(y, QColor(c))
        p.setPen(QPen(g, 5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawPolyline([QPointF(3.5, 27), QPointF(16, 5), QPointF(28.5, 27)])
        p.drawLine(QPointF(12.5, 21), QPointF(19.5, 21))
    elif agent == "opencode":
        box(p, QRectF(1, 1, 30, 30), 9, "#E9E9EC")
        box(p, QRectF(8, 6, 16, 20), 2, "#242426")
        box(p, QRectF(12, 10, 8, 12), 1, "#B9B9BF")
        box(p, QRectF(12, 10, 8, 6), 1, "#FAFAFC")
    elif agent == "qoder":
        g.setColorAt(0, QColor("#63E5AD"))
        g.setColorAt(1, QColor("#1DB68A"))
        box(p, QRectF(1, 1, 30, 30), 10, g)
        _stroke(p, "#102D28", 3.1)
        p.drawEllipse(QPointF(15, 15), 8, 8)
        p.drawLine(QPointF(17, 17), QPointF(24, 24))
    else:
        g.setColorAt(0, QColor("#24d8b8"))
        g.setColorAt(1, QColor("#17ae7d"))
        box(p, QRectF(1, 1, 30, 30), 10, g)
        _stroke(p, "#ffffff", 2.4)
        p.drawRoundedRect(QRectF(6, 10, 20, 14), 6, 6)
        p.drawLine(16, 10, 16, 6)
        for x in (12, 20):
            p.drawLine(x, 16, x, 18)
    p.end()
    return QIcon(pm)


@lru_cache(maxsize=8)
def agent_icon(agent: str) -> QIcon:
    executable = {
        "antigravity": "Antigravity/Antigravity.exe",
        "workbuddy": "WorkBuddy/WorkBuddy.exe",
        "opencode": "ai.opencode.desktop/OpenCode.exe",
        "qoder": "Qoder IDE/Qoder IDE.exe",
    }.get(agent)
    if executable and os.environ.get("LOCALAPPDATA"):
        path = Path(os.environ["LOCALAPPDATA"]) / "Programs" / executable
        if path.is_file():
            icon = QFileIconProvider().icon(QFileInfo(str(path)))
            if not icon.isNull():
                return icon
    return _fallback(agent)


@lru_cache(maxsize=8)
def _agent_pixmap(agent: str) -> QPixmap:
    # Extracting an installed application's icon crosses into the Windows Shell.
    return agent_icon(agent).pixmap(QSize(96, 96), 1.0)


def paint_agent(p: QPainter, agent: str, r: QRectF) -> None:
    p.setRenderHint(QPainter.SmoothPixmapTransform)
    pm = _agent_pixmap(agent)
    p.drawPixmap(r, pm, QRectF(pm.rect()))
