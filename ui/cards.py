"""Render independent quota windows with one consistent remaining-capacity scale."""

import math
import time
from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFontMetricsF, QPainter

from config import MODES, NAMES
from providers import Reading
from .art import (
    CJK, GREEN, MONO, MUTED, RED, RIGHT, SANS, SOFT, TEXT,
    box, font, glyph, label, paint_agent, progress, usage_colors,
)

GROUPS = ("Gemini", "Claude & GPT")
SINGLE_HEIGHT = 92
DUAL_HEIGHT = 108
GROUP_HEIGHT = 196
COMPACT_HEIGHT = 108
PAIR = ("opencode", "qoder")


@dataclass
class Entry:
    mode: str = "mock"
    reading: Reading | None = None
    error: str = ""

    @property
    def windows(self) -> tuple[Reading, ...]:
        if self.reading is None:
            return ()
        return self.reading.windows or (self.reading,)

    @property
    def pct(self) -> float | None:
        """The capsule and status dot use the least remaining valid window."""
        values = (w.remaining_pct for w in self.windows)
        return min((value for value in values if value is not None), default=None)

    @property
    def has_model_groups(self) -> bool:
        return any(w.group in GROUPS for w in self.windows)

    @property
    def has_rolling_timer(self) -> bool:
        return any(w.period == "5h" and w.reset_at is not None for w in self.windows)

    def describe(self, agent: str) -> str:
        title = f"{NAMES[agent]}  ·  {MODES[self.mode]}"
        if not self.reading:
            return title + "\n" + (self.error or "读取中…")
        r = self.reading
        if r.usage_only:
            return f"{title}\n{r.label}    {activity(r)}\n本地用量，不含缓存和推理 Token\n套餐剩余额度未知"
        if r.remaining is not None:
            lines = [title, f"剩余 {balance(r)}", r.label]
            if r.captured_at:
                stamp = time.strftime("%m-%d %H:%M:%S", time.localtime(r.captured_at))
                lines.append(("上次快照 " if r.cached else "客户端读数 ") + stamp)
            if r.reset_at:
                lines.append(countdown(r.reset_at, expires=r.expires))
            return "\n".join(filter(None, lines))
        rows = [title]
        for window in self.windows:
            if window.remaining_pct is None:
                continue
            amount = "剩余 " + percentage(window.remaining_pct)
            detail = _counts(window)
            if detail:
                amount += f"（{detail}）"
            timer = countdown(window.reset_at, expires=window.expires)
            rows.append("    ".join(filter(None, (window.label, amount, timer))))
        return "\n".join(rows)


def percentage(pct: float) -> str:
    if 0 < pct < .1:
        return "<0.1%"
    if 99.9 < pct < 100:
        return ">99.9%"
    # Avoid rounding a green or amber reading into the next warning band.
    for threshold in (10, 30):
        if pct > threshold and round(pct, 1) == threshold:
            return f">{threshold}%"
    return f"{pct:.1f}".removesuffix(".0") + "%"


def countdown(reset_at: float | None, now: float | None = None, *, expires=False) -> str:
    action = "到期" if expires else "重置"
    if reset_at is None:
        return action + "时间未知"
    delta = math.ceil(reset_at - (time.time() if now is None else now))
    if delta <= 0:
        return "等待更新"
    if delta < 60:
        return f"{delta}s 后{action}"
    minutes = math.ceil(delta / 60)
    h, m = divmod(minutes, 60)
    if h >= 24:
        d, h = divmod(h, 24)
        duration = f"{d}d {h:02}h"
    elif h:
        duration = f"{h}h {m:02}m"
    else:
        duration = f"{m}m"
    return duration + " 后" + action


def _number(x: float) -> str:
    if 0 < x < .01 or x > 1e9:
        return f"{x:.3g}"
    return f"{x:,.2f}".rstrip("0").rstrip(".")


def balance(r: Reading) -> str:
    return f"{_number(r.remaining)} {r.unit}".rstrip() if r.remaining is not None else "—"


def activity(r: Reading) -> str:
    return f"{r.used:,.0f} {r.unit}".strip() if r.usage_only else "—"


def summary(entry: Entry) -> str:
    r = entry.reading
    if not r:
        return "获取失败" if entry.error else "读取中"
    if r.usage_only:
        return "用量 " + activity(r)
    return percentage(entry.pct) if entry.pct is not None else balance(r)


def _counts(r: Reading) -> str:
    if r.total is None or r.used is None:
        return ""
    return f"{_number(r.total - r.used)} / {_number(r.total)} {r.unit}".rstrip()


def _period(r: Reading) -> str:
    return {"week": "7 天限额", "5h": "5h 限额", "month": "月限额"}.get(r.period, r.label or "当前周期")


def card_height(agent: str, entry: Entry) -> int:
    if agent in PAIR and len(entry.windows) > 1:
        return 54 + 39 * len(entry.windows)
    if agent == "antigravity" and entry.has_model_groups:
        # When neither rolling window has started the row ends at its bars.
        return GROUP_HEIGHT if entry.has_rolling_timer else GROUP_HEIGHT - 22
    if agent == "codex" and len(entry.windows) > 1:
        return DUAL_HEIGHT
    return SINGLE_HEIGHT


def _timer(p: QPainter, x: float, y: float, window: Reading, *, right=False):
    value = countdown(window.reset_at, expires=window.expires)
    duration, _, suffix = value.rpartition(" ")
    n = QFontMetricsF(font(12, MONO)).horizontalAdvance(duration) + 5 if duration else 0
    width = QFontMetricsF(font(12, CJK)).horizontalAdvance(suffix) + 2
    if right:
        x -= width + n + 17
    glyph(p, "clock", QRectF(x, y + 3.5, 13, 13), SOFT)
    if duration:
        label(p, QRectF(x + 17, y, n, 20), duration, 12, SOFT, family=MONO)
    label(p, QRectF(x + 17 + n, y, width, 20), suffix, 12, SOFT)


def _amount(p: QPainter, right: float, center: float, pct: float, size: int):
    value = percentage(pct)
    width = QFontMetricsF(font(size, MONO, True)).horizontalAdvance(value) + 2
    label(p, QRectF(right - width - 32, center - 12, 27, 24), "剩余", 12, SOFT, RIGHT)
    color = usage_colors(pct) if pct <= 30 else TEXT
    label(p, QRectF(right - width, center - 14, width, 28), value, size, color, RIGHT, MONO, True)


def _metric(p: QPainter, x: float, y: float, width: float, title: str,
            window: Reading | None, show_timer=True):
    """One cell. The label, value, fill and clock all refer to the same window."""
    pct = window.remaining_pct if window else None
    label(p, QRectF(x, y, 56, 22), title, 12, SOFT)
    if pct is None:
        label(p, QRectF(x + width - 25, y, 25, 22), "—", 14, MUTED, RIGHT)
    else:
        _amount(p, x + width, y + 11, pct, 15)
    progress(p, QRectF(x, y + 26, width, 4), pct)
    if show_timer and window:
        _timer(p, x, y + 34, window)


def _header(p: QPainter, agent: str, entry: Entry, mixed: bool):
    r, pct = entry.reading, entry.pct
    if r:
        color = usage_colors(pct) if pct is not None else GREEN
        status = "额度紧张" if pct is not None and pct <= 30 else ""
        if r.cached:
            color, status = (color if pct is not None else MUTED), "快照"
    else:
        color, status = (RED, "获取失败") if entry.error else (MUTED, "读取中")
    if mixed and entry.mode == "mock":
        status = "演示"
    paint_agent(p, agent, QRectF(16, 13, 24, 24))
    name = NAMES[agent]
    n = QFontMetricsF(font(16, SANS, True)).horizontalAdvance(name)
    label(p, QRectF(50, 9, n + 3, 32), name, 16, TEXT, family=SANS, bold=True)
    dot = 50 + n + 11
    p.setBrush(QColor(color))
    p.setPen(Qt.NoPen)
    p.drawEllipse(QPointF(dot, 25), 2.55, 2.55)
    if status:
        label(p, QRectF(dot + 7, 14, 56, 22), status, 11, SOFT)


def compact_card(p: QPainter, agent: str, entry: Entry, width: int, mixed: bool):
    """Two narrow cards keep all five providers within a laptop's work area."""
    box(p, QRectF(0, 0, width, COMPACT_HEIGHT), 16, QColor(255, 255, 255, 13))
    r, pct = entry.reading, entry.pct
    paint_agent(p, agent, QRectF(13, 12, 21, 21))
    label(p, QRectF(41, 9, width - 63, 27), NAMES[agent], 14, TEXT, family=SANS, bold=True)
    color = RED if entry.error else MUTED
    if r:
        color = usage_colors(pct) if pct is not None else (MUTED if r.cached else GREEN)
    box(p, QRectF(width - 19, 20, 5, 5), 2.5, color)
    line = QRectF(14, 41, width - 28, 26)
    caption = QRectF(14, 73, width - 28, 21)
    demo = mixed and entry.mode == "mock"
    if not r:
        message = entry.error or "正在读取…"
        label(p, line, "暂不可用" if entry.error else "读取中", 15, TEXT, bold=True)
        label(p, caption, message, 11, SOFT)
    elif pct is not None:
        amount = percentage(pct)
        n = QFontMetricsF(font(17, MONO, True)).horizontalAdvance(amount) + 2
        caption_width = width - 32 - n
        detail = "剩余"
        if r.total is not None and r.used is not None:
            caption_text = "剩余 " + _number(r.total - r.used)
            if QFontMetricsF(font(12, CJK)).horizontalAdvance(caption_text) < caption_width:
                detail = caption_text
        label(p, QRectF(14, 38, caption_width, 24), detail, 12, SOFT)
        label(p, QRectF(width - n - 14, 36, n, 27), amount, 17,
              usage_colors(pct) if pct <= 30 else TEXT, RIGHT, MONO, True)
        progress(p, QRectF(14, 66, width - 28, 4), pct)
        if demo:
            label(p, caption, "演示 · " + (_counts(r) or _period(r)), 11, SOFT)
        elif r.reset_at:
            _timer(p, 14, 76, r)
        else:
            label(p, caption, _counts(r) or r.label or "重置时间未知", 11, SOFT)
    else:
        value = activity(r) if r.usage_only else balance(r)
        size = 17 if len(value) <= 12 else 14 if len(value) <= 15 else 12
        label(p, line, value, size, TEXT, family=MONO, bold=True)
        note = r.label.split(" · ")[0] if r.usage_only else (r.label or "剩余积分")
        if demo:
            note = "演示 · " + note
        elif r.cached:
            note = "快照 · " + note
        label(p, caption, note, 12, SOFT)


def _windows(p: QPainter, entry: Entry, width: int):
    for i, window in enumerate(entry.windows):
        y = 43 + 39 * i
        label(p, QRectF(16, y, 70, 22), _period(window), 12, SOFT)
        if window.remaining_pct is not None:
            _amount(p, 165, y + 11, window.remaining_pct, 15)
        _timer(p, width - 16, y + 1, window, right=True)
        progress(p, QRectF(16, y + 26, width - 32, 4), window.remaining_pct)


def card(p: QPainter, agent: str, entry: Entry, width: int, mixed: bool) -> None:
    height = card_height(agent, entry)
    box(p, QRectF(0, 0, width, height), 16, QColor(255, 255, 255, 13))
    _header(p, agent, entry, mixed)
    r = entry.reading
    right = width - 16
    column = (width - 32 - 20) / 2
    if not r:
        label(p, QRectF(16, 45, width - 32, 30), entry.error or "正在读取额度…", 12, SOFT)
    elif r.usage_only:
        label(p, QRectF(16, 46, width - 32, 31), activity(r), 16, TEXT, family=MONO, bold=True)
        label(p, QRectF(151, 46, width - 167, 31), r.label, 12, SOFT, RIGHT)
    elif agent in PAIR and len(entry.windows) > 1:
        _windows(p, entry, width)
    elif agent == "antigravity" and entry.has_model_groups:
        buckets = {(w.group, w.period): w for w in entry.windows}
        for i, group in enumerate(GROUPS):
            x = 16 + i * (column + 20)
            label(p, QRectF(x, 44, column, 22), group, 14, TEXT, family=SANS, bold=True)
            _metric(p, x, 70, column, "周限额", buckets.get((group, "week")))
            _metric(p, x, 130, column, "5h 限额", buckets.get((group, "5h")),
                    show_timer=entry.has_rolling_timer)
    elif agent == "codex" and len(entry.windows) > 1:
        windows = sorted(entry.windows, key=lambda w: {"5h": 0, "week": 1}.get(w.period, 2))
        for i, window in enumerate(windows):
            _metric(p, 16 + i * (column + 20), 42, column, _period(window), window)
    elif r.remaining is not None:
        label(p, QRectF(right - 130, 10, 130, 31), balance(r), 17, TEXT, RIGHT, MONO, True)
        if r.captured_at:
            stamp = time.strftime("%m-%d %H:%M" if r.cached else "%H:%M", time.localtime(r.captured_at))
            label(p, QRectF(right - 94, 52, 94, 26), stamp, 11, SOFT, RIGHT, MONO)
        label(p, QRectF(16, 51, width - (132 if r.captured_at else 32), 26),
              r.label or "剩余额度", 12, SOFT)
    elif r.remaining_pct is not None:
        _amount(p, right, 25, r.remaining_pct, 20)
        progress(p, QRectF(16, 48, width - 32, 4), r.remaining_pct)
        counts = _counts(r)
        label(p, QRectF(16, 60, width - 168, 20), counts or _period(r), 12, SOFT,
              family=MONO if counts else CJK)
        _timer(p, right, 60, r, right=True)
