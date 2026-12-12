"""Manage only Quota Dashboard's per-user Windows login registration."""

import sys
from collections.abc import Iterator
from pathlib import Path

if sys.platform == "win32":
    import winreg
else:
    winreg = None


_ROOT = Path(__file__).resolve().parent
_RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
_VALUE = "QuotaDashboard"


def _commands() -> Iterator[str]:
    """Generate known local targets in preference order, ignoring missing files."""
    exe = Path(sys.executable)
    if getattr(sys, "frozen", False):
        if exe.is_absolute() and exe.is_file():
            yield f'"{sys.executable}"'
        return

    packaged = _ROOT / "dist" / "QuotaDashboard" / "QuotaDashboard.exe"
    if packaged.is_file():
        yield f'"{packaged}"'
    pythonw = exe.parent / "pythonw.exe"
    script = _ROOT / "main.py"
    if pythonw.is_absolute() and pythonw.is_file() and script.is_file():
        yield f'"{pythonw}" "{script}"'


def _fits(command: str) -> bool:
    # The Windows Run key supports command lines up to 260 UTF-16 code units.
    return len(command.encode("utf-16-le")) <= 520


def is_enabled() -> bool:
    """Check this installation without following paths supplied by the registry."""
    if winreg is None:
        return False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN, 0, winreg.KEY_QUERY_VALUE) as key:
            value, kind = winreg.QueryValueEx(key, _VALUE)
        if kind != winreg.REG_SZ or not isinstance(value, str):
            return False
        return any(value.casefold() == cmd.casefold() and _fits(cmd) for cmd in _commands())
    except FileNotFoundError:
        return False
    except OSError:
        raise ValueError("无法读取当前用户的 Windows 登录启动项，请检查注册表权限。") from None


def set_enabled(enabled: bool) -> None:
    """Register or repair the command on explicit opt-in, or remove just our value."""
    if winreg is None:
        if enabled:
            raise ValueError("登录时自动启动仅支持 Windows。")
        return
    try:
        if enabled:
            command = next(_commands(), None)
            if not command:
                raise ValueError("未找到可用的程序，请检查安装目录或 Python 环境。")
            if not _fits(command):
                raise ValueError("启动命令超过 Windows 的 260 字符限制，请缩短安装路径。")
            with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, _RUN, 0, winreg.KEY_SET_VALUE) as key:
                winreg.SetValueEx(key, _VALUE, 0, winreg.REG_SZ, command)
        else:
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN, 0, winreg.KEY_SET_VALUE) as key:
                    winreg.DeleteValue(key, _VALUE)
            except FileNotFoundError:
                pass  # The value was already removed, or Run does not exist yet.
    except OSError:
        raise ValueError("无法修改当前用户的 Windows 登录启动项，请检查注册表权限。") from None
