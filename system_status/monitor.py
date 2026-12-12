"""Lifecycle of the optional strip. Workers never access a Qt widget."""

import threading
from contextlib import closing
from dataclasses import dataclass, replace

from PySide6.QtCore import QObject, QTimer, Qt, Signal, Slot

from .connectivity import measure_latency
from .hardware import Hardware, HardwareSampler
from .traffic import Traffic, samples


@dataclass(frozen=True)
class Snapshot:
    hardware: Hardware = Hardware()
    traffic: Traffic = Traffic()
    latency: int | None = None
    checked: bool = False


class SystemMonitor(QObject):
    changed = Signal(object)
    _result = Signal(object, str, object)
    HARDWARE_INTERVAL = 1.5

    def __init__(self, parent=None):
        super().__init__(parent)
        self.snapshot = Snapshot()
        self._enabled = False
        self._session = None
        self._probe = None
        self._result.connect(self._receive, Qt.QueuedConnection)
        self._timer = QTimer(self, interval=60_000)
        self._timer.setTimerType(Qt.PreciseTimer)
        self._timer.timeout.connect(self._check_latency)

    def set_enabled(self, enabled: bool):
        if self._enabled == enabled:
            return
        self._enabled = enabled
        if enabled:
            self._timer.start()
            self._check_latency()
        else:
            self._timer.stop()
            self.set_active(False)
            if self._probe is not None:
                self._probe.set()
                self._probe = None
            self.snapshot = Snapshot()
            self.changed.emit(self.snapshot)

    @Slot(bool)
    def set_active(self, visible: bool):
        active = visible and self._enabled
        if active == (self._session is not None):
            return
        if active:
            self._session = threading.Event()
            self._launch("hardware", self._hardware, self._session)
            self._launch("traffic", self._traffic, self._session)
        else:
            self._session.set()
            self._session = None
            self.snapshot = replace(self.snapshot, hardware=Hardware(), traffic=Traffic())
            self.changed.emit(self.snapshot)

    @staticmethod
    def _launch(name, worker, token):
        threading.Thread(target=worker, args=(token,), daemon=True, name="status-" + name).start()

    def _check_latency(self):
        if self._enabled and self._probe is None:
            self._probe = threading.Event()
            self._launch("latency", self._latency, self._probe)

    def _post(self, token, key, value):
        if token.is_set():
            return
        try:
            self._result.emit(token, key, value)
        except RuntimeError:  # The owner was destroyed during application shutdown.
            token.set()

    def _latency(self, token):
        try:
            delay = measure_latency()
        except Exception:
            delay = None
        self._post(token, "latency", delay)

    def _hardware(self, stop):
        with closing(HardwareSampler()) as sampler:
            while not stop.is_set():
                try:
                    reading = sampler.sample()
                except Exception:
                    reading = Hardware()
                self._post(stop, "hardware", reading)
                stop.wait(self.HARDWARE_INTERVAL)

    def _traffic(self, stop):
        while not stop.is_set():
            try:
                with closing(samples(stop)) as stream:
                    for value in stream:
                        if stop.is_set():
                            return
                        self._post(stop, "traffic", value)
            except Exception:  # Do not log connection details or controller credentials.
                self._post(stop, "traffic", Traffic(source="流量暂不可用"))
            stop.wait(1.5)

    @Slot(object, str, object)
    def _receive(self, token, key, value):
        if key == "latency" and token is self._probe:
            self._probe = None
            self.snapshot = replace(self.snapshot, latency=value, checked=True)
        elif key in ("hardware", "traffic") and token is self._session:
            self.snapshot = replace(self.snapshot, **{key: value})
        else:
            return  # Late result from a collapsed, hidden or disabled strip.
        self.changed.emit(self.snapshot)

    def close(self):
        self.set_enabled(False)
