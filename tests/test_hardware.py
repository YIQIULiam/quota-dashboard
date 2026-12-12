"""Deterministic hardware tests using synthetic psutil and NVML counters."""

import ctypes as ct
import sys
import unittest
from dataclasses import FrozenInstanceError
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from system_status import hardware
from system_status.hardware import Hardware, HardwareSampler


class HardwareTests(unittest.TestCase):
    def setUp(self):
        self.system = SimpleNamespace(
            Error=RuntimeError,
            cpu_percent=Mock(return_value=21.5),
            virtual_memory=Mock(return_value=SimpleNamespace(percent=25., used=2**32, total=2**34)),
        )
        self.dll = Mock()
        self.dll.nvmlInit_v2.return_value = 0
        self.dll.nvmlShutdown.return_value = 0
        self.dll.nvmlDeviceGetCount_v2.side_effect = self.count
        self.dll.nvmlDeviceGetHandleByIndex_v2.side_effect = self.device
        self.dll.nvmlDeviceGetName.side_effect = self.name
        self.dll.nvmlDeviceGetMemoryInfo.side_effect = self.memory
        self.dll.nvmlDeviceGetMemoryInfo_v2.return_value = 3  # Simulate an older driver.
        self.dll.nvmlDeviceGetUtilizationRates.side_effect = self.utilization
        self.dll.nvmlDeviceGetTemperature.side_effect = self.temperature
        self.loader = Mock(return_value=self.dll)
        for replacement in (
            patch.dict(sys.modules, psutil=self.system),
            patch.object(hardware, "_library", self.loader),
        ):
            replacement.start()
            self.addCleanup(replacement.stop)
        self.sampler = HardwareSampler()
        self.addCleanup(self.sampler.close)

    @staticmethod
    def count(out):
        ct.cast(out, ct.POINTER(ct.c_uint))[0] = 2
        return 0

    @staticmethod
    def device(index, out):
        if index == 0:
            return 4  # First GPU unavailable, use the second device.
        ct.cast(out, ct.POINTER(ct.c_void_p))[0] = 12345
        return 0

    @staticmethod
    def name(device, buf, size):
        buf.value = b"NVIDIA Test GPU"
        return 0

    @staticmethod
    def memory(device, out):
        memory = ct.cast(out, ct.POINTER(hardware._Memory)).contents
        memory.total = 2**35
        memory.used = 2**33
        return 0

    @staticmethod
    def utilization(device, out):
        load = ct.cast(out, ct.POINTER(hardware._Utilization)).contents
        load.gpu = 0  # Idle is a legitimate reading.
        load.memory = 45
        return 0

    @staticmethod
    def temperature(device, sensor, out):
        ct.cast(out, ct.POINTER(ct.c_uint))[0] = 57
        return 0

    def test_fields_bytes_and_session_lifetime(self):
        self.loader.assert_not_called()
        value = self.sampler.sample()
        self.assertEqual(value, Hardware(21.5, 25., 2**32, 2**34, 0., "NVIDIA Test GPU",
                                         2**33, 2**35, 57))
        with self.assertRaises(FrozenInstanceError):
            value.cpu = 2
        self.sampler.sample()
        self.assertEqual(self.system.cpu_percent.call_args_list, [call(interval=.1), call(interval=None)])
        self.dll.nvmlInit_v2.assert_called_once()
        self.assertEqual(self.dll.nvmlDeviceGetHandleByIndex_v2.call_count, 2)
        self.dll.nvmlDeviceGetName.assert_called_once()
        self.sampler.close()
        self.sampler.close()
        self.dll.nvmlShutdown.assert_called_once()
        self.assertEqual(self.sampler.sample(), Hardware())
        self.loader.assert_called_once()

    def test_missing_driver_preserves_cpu_and_memory(self):
        self.loader.side_effect = FileNotFoundError
        self.assertEqual(self.sampler.sample(), Hardware(21.5, 25., 2**32, 2**34))
        self.sampler.close()
        self.dll.nvmlShutdown.assert_not_called()

    def test_v2_used_memory_excludes_driver_reservation(self):
        def read_v2(device, out):
            memory = ct.cast(out, ct.POINTER(hardware._MemoryV2)).contents
            self.assertEqual(memory.version, (2 << 24) | ct.sizeof(hardware._MemoryV2))
            memory.total = 4096 * 2**20
            memory.reserved = 161 * 2**20
            memory.used = 914 * 2**20
            return 0

        self.dll.nvmlDeviceGetMemoryInfo_v2.side_effect = read_v2
        value = self.sampler.sample()
        self.assertEqual(value.vram_used, 914 * 2**20)
        self.assertEqual(value.vram_total, 4096 * 2**20)
        self.dll.nvmlDeviceGetMemoryInfo.assert_not_called()

    def test_no_device_releases_initialized_driver(self):
        self.dll.nvmlDeviceGetCount_v2.side_effect = None
        self.dll.nvmlDeviceGetCount_v2.return_value = 0  # Zero reported devices.
        self.assertIsNone(self.sampler.sample().gpu)
        self.dll.nvmlShutdown.assert_called_once()
        self.sampler.close()
        self.dll.nvmlShutdown.assert_called_once()

    def test_init_failure_requires_no_shutdown(self):
        self.dll.nvmlInit_v2.return_value = 9
        self.assertEqual(self.sampler.sample().gpu_name, "")
        self.sampler.close()
        self.dll.nvmlShutdown.assert_not_called()

    def test_independent_sensor_failures_do_not_reuse_old_values(self):
        self.sampler.sample()
        self.dll.nvmlDeviceGetTemperature.side_effect = OSError
        self.dll.nvmlDeviceGetMemoryInfo.side_effect = lambda *_: 3
        self.system.cpu_percent.side_effect = OSError
        value = self.sampler.sample()
        self.assertIsNone(value.cpu)
        self.assertEqual(value.ram, 25.)
        self.assertEqual(value.gpu, 0.)
        self.assertIsNone(value.temperature)
        self.assertIsNone(value.vram_used)
        self.assertIsNone(value.vram_total)

    def test_invalid_values_are_unavailable(self):
        self.system.cpu_percent.return_value = float("nan")
        self.system.virtual_memory.return_value = SimpleNamespace(percent=102., used=21, total=20)
        self.assertIsNone(self.sampler.sample().cpu)
        self.assertIsNone(self.sampler.sample().ram)
        self.assertEqual(hardware._sizes(100, 2**64 - 1), (None, None))
        self.assertEqual(hardware._sizes(0, 0), (None, None))
        self.assertEqual(hardware._sizes(0, 1024), (0, 1024))
