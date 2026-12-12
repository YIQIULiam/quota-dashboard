"""Asynchronous data collection kept independent of the tray and dashboard UI."""

import math
import threading
import time
from dataclasses import replace

from PySide6.QtCore import QObject, QTimer, Qt, Signal, Slot

from config import NAMES, Preferences
from providers import Source, fetch
from providers.workbuddy import foreground_client, observe_page
from ui.cards import Entry


def _current(entry: Entry, now: float) -> Entry:
    """Remove expired windows without inventing a value for the new period."""
    reading = entry.reading
    if reading is None:
        return entry
    live = tuple(w for w in reading.windows if w.reset_at is None or w.reset_at > now)
    if reading.reset_at is not None and reading.reset_at <= now:
        if not live:
            return Entry(entry.mode, error="该周期已结束，请更新额度数据")
        # The most constrained window may have rolled over before its siblings.
        reading = max(live, key=lambda w: w.used_pct if w.used_pct is not None else -1)
    elif len(live) == len(reading.windows):
        return entry
    return Entry(entry.mode, replace(reading, windows=live))


class Monitor(QObject):
    changed = Signal()
    busyChanged = Signal(bool)
    _result = Signal(int, str, object)
    _observation = Signal(int, object)

    def __init__(self, prefs: Preferences, parent=None, reader=fetch):
        super().__init__(parent)
        self.entries = {}
        self.last_checked = ""
        self._reader = reader
        self._serial = 0
        self._pending = set()
        self._closed = False
        self._result.connect(self._receive, Qt.QueuedConnection)
        self._observation.connect(self._observed, Qt.QueuedConnection)
        self._sampling = False
        self._watch = QTimer(self, interval=2500)
        self._watch.timeout.connect(self._sample)
        self._poll = QTimer(self)
        self._poll.timeout.connect(self.refresh)
        self._timeout = QTimer(self, singleShot=True, interval=41000)
        self._timeout.timeout.connect(self._expire)
        self._next_reset = QTimer(self, singleShot=True)
        self._next_reset.setTimerType(Qt.PreciseTimer)
        self._next_reset.timeout.connect(self.refresh)
        self.configure(prefs)

    def configure(self, prefs: Preferences):
        # A settings change invalidates in-flight results, including mock readings.
        self.prefs = prefs
        self._serial += 1
        self._pending.clear()
        self._timeout.stop()
        self._next_reset.stop()
        self._reset_pending = False
        self.last_checked = ""
        self.entries = {agent: Entry(src.mode) for agent, src in prefs.sources.items()}
        self._poll.start(prefs.minutes * 60_000)
        self._watch.stop()
        source = prefs.sources["workbuddy"]
        if self._reader is fetch and source.mode == "workbuddy" and not source.url:
            self._watch.start()
        self.changed.emit()

    def _sample(self):
        if self._closed or self._sampling or "workbuddy" in self._pending or not foreground_client():
            return
        self._sampling = True
        args = self._serial, self.prefs.sources["workbuddy"], self.entries["workbuddy"].reading
        threading.Thread(target=self._observe, args=args, name="quota-visible-balance", daemon=True).start()

    def _observe(self, serial, source, previous):
        value = None
        try:
            value = observe_page(source, previous)
        finally:
            if not self._closed:
                try:
                    self._observation.emit(serial, value)
                except RuntimeError:
                    pass

    @Slot(int, object)
    def _observed(self, serial, value):
        self._sampling = False
        if self._closed or serial != self._serial or value is None:
            return
        previous = self.entries["workbuddy"].reading
        if previous == value and previous.windows == value.windows:
            return
        self.entries["workbuddy"] = _current(Entry("workbuddy", value), time.time())
        self._schedule_reset()
        self.changed.emit()

    def _schedule_reset(self):
        # Keep this timer armed during a batch: one provider may take much longer
        # than the remaining time on a window that is already visible.
        deadline = min((w.reset_at for e in self.entries.values() if e.reading
                        for w in (e.reading, *e.reading.windows) if w.reset_at is not None),
                       default=None)
        if deadline is None:
            self._next_reset.stop()
            return
        delay = math.ceil((deadline - time.time()) * 1000)
        # QTimer accepts signed 32-bit milliseconds. Polling also re-evaluates
        # distant deadlines, and a precise timer avoids firing before a reset.
        self._next_reset.start(max(1, min(delay, 2_147_483_647)))

    @Slot()
    def refresh(self):
        if self._closed:
            return
        now = time.time()
        expired = False
        for agent, entry in self.entries.items():
            current = _current(entry, now)
            if current is not entry:
                self.entries[agent] = current
                expired = True
        self._schedule_reset()
        if expired:
            self.changed.emit()
        if self._pending:
            # Coalesce resets during an active request into one follow-up batch.
            self._reset_pending |= expired
            return
        self._reset_pending = False
        self._serial += 1
        self._pending = set(NAMES)
        self._timeout.start()
        self.busyChanged.emit(True)
        for agent, src in self.prefs.sources.items():
            threading.Thread(target=self._read, args=(self._serial, agent, src),
                             name=f"quota-{agent}", daemon=True).start()

    def _read(self, serial: int, agent: str, source: Source):
        try:
            reading = self._reader(agent, source)
            entry = _current(Entry(source.mode, reading), time.time())
        except ValueError as exc:
            entry = Entry(source.mode, error=str(exc) or "数据格式错误")
        except Exception:
            # Library exceptions can contain signed URLs or response content.
            entry = Entry(source.mode, error="读取失败，请检查数据源设置")
        if not self._closed:
            try:
                self._result.emit(serial, agent, entry)
            except RuntimeError:
                pass  # Qt has finished shutting down.

    @Slot(int, str, object)
    def _receive(self, serial, agent, entry):
        if self._closed or serial != self._serial or agent not in self._pending:
            return
        # A worker can finish just before a deadline and deliver just after it.
        self.entries[agent] = _current(entry, time.time())
        self._pending.remove(agent)
        self._schedule_reset()
        if not self._pending:
            self._timeout.stop()
            self.last_checked = time.strftime("%H:%M:%S")
            self.busyChanged.emit(False)
        self.changed.emit()
        if not self._pending and self._reset_pending:
            self.refresh()

    def _expire(self):
        for agent in list(self._pending):
            self._receive(self._serial, agent, Entry(self.prefs.sources[agent].mode, error="数据源响应超时"))

    def close(self):
        self._closed = True
        for timer in (self._poll, self._timeout, self._next_reset, self._watch):
            timer.stop()
