"""Worker-side system counters. No polling, driver initialization or threads on import."""

from __future__ import annotations

import ctypes as ct
import sys
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path


@dataclass(frozen=True)
class Hardware:
    """System-wide utilization in percent, sizes in bytes and GPU temperature in °C."""

    cpu: float | None = None
    ram: float | None = None
    ram_used: int | None = None
    ram_total: int | None = None
    gpu: float | None = None
    gpu_name: str = ""
    vram_used: int | None = None
    vram_total: int | None = None
    temperature: int | None = None


def _percent(value: float) -> float | None:
    return float(value) if 0 <= value <= 100 else None


def _sizes(used: int, total: int) -> tuple[int | None, int | None]:
    # Some driver counters use UINT64_MAX for an unavailable value.
    if total > 0 and 0 <= used <= total < (1 << 64) - 1:
        return used, total
    return None, None


class _Utilization(ct.Structure):
    _fields_ = [("gpu", ct.c_uint), ("memory", ct.c_uint)]


class _Memory(ct.Structure):
    # nvmlMemory_t for nvmlDeviceGetMemoryInfo, not the versioned v2 structure.
    _fields_ = [("total", ct.c_uint64), ("free", ct.c_uint64), ("used", ct.c_uint64)]


class _MemoryV2(ct.Structure):
    _fields_ = [
        ("version", ct.c_uint), ("total", ct.c_uint64), ("reserved", ct.c_uint64),
        ("free", ct.c_uint64), ("used", ct.c_uint64),
    ]


def _driver_paths():
    """Use only the OS system directory and NVIDIA's legacy NVSMI directory."""
    system32 = 0x0800  # LOAD_LIBRARY_SEARCH_SYSTEM32
    folder = ct.create_unicode_buffer(32768)
    system = ct.WinDLL("kernel32", winmode=system32).GetSystemDirectoryW
    system.argtypes = [ct.c_wchar_p, ct.c_uint]
    if 0 < system(folder, len(folder)) < len(folder):
        yield Path(folder.value) / "nvml.dll"
    program_files = ct.WinDLL("shell32", winmode=system32).SHGetFolderPathW
    program_files.argtypes = [ct.c_void_p, ct.c_int, ct.c_void_p, ct.c_uint, ct.c_wchar_p]
    if program_files(None, 0x26, None, 0, folder) == 0:  # CSIDL_PROGRAM_FILES
        yield Path(folder.value) / "NVIDIA Corporation" / "NVSMI" / "nvml.dll"


@lru_cache(maxsize=1)
def _library():
    """Reuse the DLL mapping across sessions. NVML initialization is per session."""
    if sys.platform != "win32":
        return None
    for path in _driver_paths():
        try:
            # An absolute path also prevents picking a DLL from the current directory.
            dll = ct.CDLL(str(path), winmode=0x0800)
            dll.nvmlInit_v2.argtypes = []
            dll.nvmlShutdown.argtypes = []
            dll.nvmlDeviceGetCount_v2.argtypes = [ct.POINTER(ct.c_uint)]
            dll.nvmlDeviceGetHandleByIndex_v2.argtypes = [ct.c_uint, ct.POINTER(ct.c_void_p)]
        except (OSError, AttributeError):
            continue
        optional = {
            "nvmlDeviceGetName": [ct.c_char_p, ct.c_uint],
            "nvmlDeviceGetUtilizationRates": [ct.POINTER(_Utilization)],
            "nvmlDeviceGetMemoryInfo": [ct.POINTER(_Memory)],
            "nvmlDeviceGetMemoryInfo_v2": [ct.POINTER(_MemoryV2)],
            "nvmlDeviceGetTemperature": [ct.c_uint, ct.POINTER(ct.c_uint)],
        }
        for name, args in optional.items():
            function = getattr(dll, name, None)
            if function is not None:
                function.argtypes = [ct.c_void_p, *args]
        return dll  # All of these NVML functions return the default C int status.
    raise FileNotFoundError("NVML unavailable")


class _Nvidia:
    """Read the first accessible NVIDIA adapter. Unsupported counters stay absent."""

    def __init__(self):
        try:
            self.dll = _library()
        except (OSError, AttributeError, ct.ArgumentError):
            self.dll = None
        self.device = ct.c_void_p()
        self.name = ""
        self.active = self.dll is not None and self._call("nvmlInit_v2")
        if not self.active:
            return
        count = ct.c_uint()
        if self._call("nvmlDeviceGetCount_v2", ct.byref(count)):
            for index in range(count.value):
                if self._call("nvmlDeviceGetHandleByIndex_v2", index, ct.byref(self.device)) and self.device:
                    buf = ct.create_string_buffer(128)
                    if self._call("nvmlDeviceGetName", self.device, buf, len(buf)):
                        self.name = buf.value.decode("utf-8", errors="replace").strip()
                    return
        self.close()

    def _call(self, name, *args) -> bool:
        try:
            return getattr(self.dll, name)(*args) == 0
        except (OSError, AttributeError, ct.ArgumentError):
            return False

    def counters(self) -> dict:
        if not self.active:
            return {}
        values = {"gpu_name": self.name}
        load, temp = _Utilization(), ct.c_uint()
        if self._call("nvmlDeviceGetUtilizationRates", self.device, ct.byref(load)):
            values["gpu"] = _percent(load.gpu)
        # Prefer the same used counter as nvidia-smi, excluding driver-reserved VRAM.
        memory = _MemoryV2(version=(2 << 24) | ct.sizeof(_MemoryV2))
        if self._call("nvmlDeviceGetMemoryInfo_v2", self.device, ct.byref(memory)):
            values["vram_used"], values["vram_total"] = _sizes(memory.used, memory.total)
        else:
            legacy = _Memory()
            if self._call("nvmlDeviceGetMemoryInfo", self.device, ct.byref(legacy)):
                values["vram_used"], values["vram_total"] = _sizes(legacy.used, legacy.total)
        if self._call("nvmlDeviceGetTemperature", self.device, 0, ct.byref(temp)) and temp.value < 200:
            values["temperature"] = temp.value  # NVML_TEMPERATURE_GPU
        return values

    def close(self):
        if self.active:
            self.active = False
            self._call("nvmlShutdown")


class HardwareSampler:
    """Use one sampler per expanded session, on the same worker thread throughout."""

    def __init__(self):
        self._closed = False
        self._primed = False
        self._gpu = None

    def sample(self) -> Hardware:
        if self._closed:
            return Hardware()
        if self._gpu is None:
            self._gpu = _Nvidia()
        values = self._gpu.counters()
        try:
            import psutil
        except (ImportError, OSError):
            return Hardware(**values)
        try:
            # Avoid the meaningless zero from the first non-blocking psutil call.
            values["cpu"] = _percent(psutil.cpu_percent(interval=None if self._primed else .1))
            self._primed = True
        except (psutil.Error, OSError, ValueError):
            pass
        try:
            mem = psutil.virtual_memory()
            values["ram"] = _percent(mem.percent)
            values["ram_used"], values["ram_total"] = _sizes(mem.used, mem.total)
        except (psutil.Error, OSError, ValueError):
            pass
        return Hardware(**values)

    def close(self) -> None:
        self._closed = True
        if self._gpu is not None:
            self._gpu.close()
            self._gpu = None
