"""Bounded HTTP transport for the local Mihomo Windows controller pipe."""

import ctypes
import io
import re
import time
from ctypes import wintypes
from threading import Event


def valid_pipe(name: str) -> bool:
    # Never open a remote named pipe, filesystem path or service management pipe.
    return bool(re.fullmatch(r"\\\\\.\\pipe\\(?:verge-mihomo|mihomo|clash|flclash)[\w.-]*",
                             name, re.IGNORECASE)) and "service" not in name.lower()


class Pipe(io.RawIOBase):
    def __init__(self, name: str, allowed: set[int], stop: Event):
        import _winapi as win

        super().__init__()
        self._handle = None
        self._stop = stop
        if not valid_pipe(name):
            raise ValueError("Invalid local controller name")
        # SECURITY_SQOS_PRESENT | SECURITY_ANONYMOUS. No user impersonation.
        self._handle = win.CreateFile(
            name, win.GENERIC_READ | win.GENERIC_WRITE, 0, 0, win.OPEN_EXISTING,
            win.FILE_FLAG_OVERLAPPED | 0x00100000, 0,
        )
        owner = wintypes.DWORD()
        if not ctypes.windll.kernel32.GetNamedPipeServerProcessId(
                wintypes.HANDLE(self._handle), ctypes.byref(owner)) or owner.value not in allowed:
            self.close()
            raise OSError("Unexpected local controller process")

    def _transfer(self, op, status):
        import _winapi as win

        if status == win.ERROR_IO_PENDING:
            deadline = time.monotonic() + 2.6
            while not self._stop.is_set() and time.monotonic() < deadline:
                if win.WaitForSingleObject(op.event, 100) == win.WAIT_OBJECT_0:
                    break
            else:
                op.cancel()
        count, err = op.GetOverlappedResult(True)
        if err:
            raise OSError("Controller pipe unavailable")
        return count

    def sendall(self, data: bytes):
        import _winapi as win

        if self._transfer(*win.WriteFile(self._handle, data, True)) != len(data):
            raise OSError("Incomplete controller request")

    def readable(self):
        return True

    def readinto(self, target):
        import _winapi as win

        op, status = win.ReadFile(self._handle, len(target), True)
        count = self._transfer(op, status)
        target[:count] = op.getbuffer()
        return count

    def makefile(self, mode):
        return io.BufferedReader(self, buffer_size=4096)

    def close(self):
        if self._handle is not None:
            import _winapi as win
            win.CloseHandle(self._handle)
            self._handle = None
        super().close()
