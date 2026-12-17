"""API keys live in Windows user environment variables (HKCU\\Environment), never in config files."""
from __future__ import annotations

import os
import winreg


def get_key(name: str) -> str:
    """Process environment first, then the saved user variable (so a key saved after startup still works)."""
    v = os.environ.get(name, "").strip()
    if v:
        return v
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
            return str(winreg.QueryValueEx(k, name)[0]).strip()
    except OSError:
        return ""


def set_key(name: str, value: str) -> None:
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_SET_VALUE) as k:
        if value:
            winreg.SetValueEx(k, name, 0, winreg.REG_SZ, value)
        else:
            try:
                winreg.DeleteValue(k, name)
            except OSError:
                pass
    os.environ.pop(name, None)
    if value:
        os.environ[name] = value
    _broadcast_env_change()


def _broadcast_env_change() -> None:
    import ctypes
    HWND_BROADCAST, WM_SETTINGCHANGE, SMTO_ABORTIFHUNG = 0xFFFF, 0x001A, 0x0002
    ctypes.windll.user32.SendMessageTimeoutW(HWND_BROADCAST, WM_SETTINGCHANGE, 0, "Environment",
                                             SMTO_ABORTIFHUNG, 2000, None)
