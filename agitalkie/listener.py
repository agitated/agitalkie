"""Is the tray listener running, and start it if not. Used by the listener and the Settings window."""
from __future__ import annotations

import ctypes
import pathlib
import subprocess
import sys

MUTEX = "Local\\agitalkie-listener"  # held by the listener for as long as it runs
SETTINGS_MUTEX = "Local\\agitalkie-settings"  # held while a Settings window is open
ROOT = pathlib.Path(__file__).resolve().parent.parent
_held = []


def claim(name: str | None = None) -> bool:
    """Take a mutex (the listener's by default) until this process exits. False if another process has it."""
    k32 = ctypes.windll.kernel32
    k32.CreateMutexW.restype = ctypes.c_void_p
    h = k32.CreateMutexW(None, False, name or MUTEX)
    if k32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
        k32.CloseHandle(ctypes.c_void_p(h))  # or our handle would keep it taken after its owner exits
        return False
    _held.append(h)
    return True


def is_running(name: str | None = None) -> bool:
    """Does any process hold this mutex (the listener's by default)?"""
    k32 = ctypes.windll.kernel32
    k32.OpenMutexW.restype = ctypes.c_void_p
    h = k32.OpenMutexW(0x00100000, False, name or MUTEX)  # SYNCHRONIZE; only opens, never creates
    if h:
        k32.CloseHandle(ctypes.c_void_p(h))
    return bool(h)


def start(config_path: pathlib.Path) -> None:
    """Start the listener with no console window, so it outlives whatever started it."""
    # Don't redirect its output: with no stdout at all it knows to write ~/.agitalkie/agitalkie.log.
    exe = pathlib.Path(sys.executable).with_name("pythonw.exe")
    subprocess.Popen([str(exe), "-m", "agitalkie", "--config", str(pathlib.Path(config_path).resolve())],
                     cwd=str(ROOT), creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)
