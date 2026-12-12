"""A quiet four-cell strip, with fixed anchors for changing numbers."""

from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPen

from system_status.monitor import Snapshot
from .art import AMBER, GREEN, MONO, MUTED, RED, RIGHT, SANS, SOFT, TEXT, box, label

HEIGHT = 38


def cell(rect, index):
    # Reserve a little more room for the arrow and fixed-width throughput.
    step = (rect.width() - 16) // 4
    return rect.adjusted(index * step, 0, (index + 1) * step - rect.width() if index < 3 else 0, 0)


def load_color(value, *, memory=False):
    if value is None:
        return MUTED
    if value > 95 and not memory:
        return RED
    return AMBER if value > 85 else TEXT


def latency_color(snapshot: Snapshot):
    if not snapshot.checked:
        return MUTED
    ms = snapshot.latency
    if ms is None or ms > 800:
        return RED
    return GREEN if ms < 300 else AMBER


def speed(rate):
    if rate is None:
        return "—"
    for unit in ("B", "K", "M", "G", "T", "P"):
        if rate < 999.5:
            text = f"{rate:.1f}" if rate < 9.95 and unit != "B" else f"{rate:.0f}"
            return text + unit + "/s"
        rate /= 1000
    return ">999P/s"


def main_rate(snapshot: Snapshot):
    data = snapshot.traffic
    if (data.up or 0) > (data.down or 0):
        return "↑", speed(data.up)
    return "↓", speed(data.down)


def _capacity(used, total):
    if used is None or total is None:
        return "暂无数据"
    return f"{used / 2**30:.1f} GB / {total / 2**30:.1f} GB"


def tooltip(index: int, snapshot: Snapshot) -> str:
    hw, net = snapshot.hardware, snapshot.traffic
    if index == 0:
        return "CPU  ·  正在采样" if hw.cpu is None else f"CPU  ·  总使用率 {hw.cpu:.1f}%"
    if index == 1:
        return "内存  ·  已用 / 总量\n" + _capacity(hw.ram_used, hw.ram_total)
    if index == 2:
        name = hw.gpu_name or "未检测到可用的 NVIDIA 独显"
        temp = "暂无数据" if hw.temperature is None else f"{hw.temperature} °C"
        return f"{name}\n显存  {_capacity(hw.vram_used, hw.vram_total)}\n核心温度  {temp}"
    delay = "正在测速…" if not snapshot.checked else (
        "连接失败" if snapshot.latency is None else f"{snapshot.latency} ms")
    return (f"↓ {speed(net.down)}    ↑ {speed(net.up)}\n{net.source}\n"
            f"api.openai.com  ·  {delay}")


def draw(p: QPainter, rect, snapshot: Snapshot):
    p.save()
    p.translate(rect.topLeft())
    bounds = QRectF(0, 0, rect.width(), rect.height())
    rim = QLinearGradient(0, 0, 0, HEIGHT)
    rim.setColorAt(0, QColor(255, 255, 255, 33))
    rim.setColorAt(1, QColor(255, 255, 255, 10))
    pixel = 1 / p.device().devicePixelRatioF()
    d = pixel / 2
    box(p, bounds.adjusted(d, d, -d, -d), 13, QColor(255, 255, 255, 12))
    p.setBrush(QColor(0, 0, 0, 0))
    p.setPen(QPen(rim, pixel))
    p.drawRoundedRect(bounds.adjusted(d, d, -d, -d), 13, 13)
    hw = snapshot.hardware
    for index, (name, value) in enumerate((("CPU", hw.cpu), ("RAM", hw.ram), ("GPU", hw.gpu))):
        area = cell(bounds, index)
        label(p, area.adjusted(9, 0, -40, 0), name, 11, SOFT, family=SANS, bold=True)
        text = "—" if value is None else f"{value:.0f}%"
        label(p, area.adjusted(35, 0, -8, 0), text, 13, load_color(value, memory=index == 1),
              RIGHT, MONO, True)
        p.setPen(QPen(QColor(255, 255, 255, 26), pixel))
        p.drawLine(QPointF(area.right(), 12), QPointF(area.right(), HEIGHT - 12))
    area = cell(bounds, 3)
    box(p, QRectF(area.x() + 10, HEIGHT / 2 - 3, 6, 6), 3, latency_color(snapshot))
    arrow, amount = main_rate(snapshot)
    label(p, area.adjusted(21, 0, -58, 0), arrow, 14, SOFT, family=MONO)
    label(p, area.adjusted(32, 0, -10, 0), amount, 12, TEXT, RIGHT, MONO, True)
    p.restore()
