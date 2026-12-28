"""A small on-screen popup that shows what AGI Talkie is doing, for when you can't hear the beeps.

It sits bottom right, above the taskbar, on the screen you're working on. It must never take the focus:
the text goes to the window in front, so the popup is a no-activate, click-through window.
"""
from __future__ import annotations

import ctypes
import queue
import threading
from ctypes import wintypes
from typing import Callable

# state -> (dot colour, text). States not listed here (idle) hide the popup.
MESSAGES = {
    "recording": ("#e5484d", "Recording: speak now"),
    "transcribing": ("#f0aa00", "Transcribing…"),
    "error": ("#b05cff", "That didn't work. Check Recent dictations"),
}
MARGIN = 16
_GWL_EXSTYLE = -20
_EX_STYLE = 0x08000000 | 0x00000080 | 0x00000020  # NOACTIVATE | TOOLWINDOW (not in Alt+Tab) | TRANSPARENT (click-through)
_TOPMOST = wintypes.HWND(-1)
_SHOW = 0x0010 | 0x0040  # SWP_NOACTIVATE | SWP_SHOWWINDOW


class _MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD)]


def corner(work: tuple[int, int, int, int], w: int, h: int) -> tuple[int, int]:
    """Top-left of a w x h popup in the bottom right of the work area (left, top, right, bottom)."""
    return work[2] - w - MARGIN, work[3] - h - MARGIN


class Popup:
    def __init__(self, enabled: bool = True, log: Callable[[str], None] = print):
        self.enabled, self.log = enabled, log
        self.hwnd = 0
        self._q: queue.Queue[str] = queue.Queue()
        threading.Thread(target=self._run, daemon=True).start()

    def show(self, state: str) -> None:
        """Safe from any thread: Tk itself is only touched on the popup's own thread."""
        self._q.put(state if self.enabled else "idle")

    def _run(self) -> None:
        try:
            self._window()
        except Exception as e:  # a missing popup must not stop dictation
            self.log(f"! the on-screen popup isn't available: {e}")

    def _window(self) -> None:
        import tkinter as tk
        u = ctypes.WinDLL("user32")  # own copy: argtypes set here don't affect other modules
        u.GetAncestor.argtypes, u.GetAncestor.restype = [wintypes.HWND, wintypes.UINT], wintypes.HWND
        u.GetForegroundWindow.restype = wintypes.HWND
        u.MonitorFromWindow.argtypes, u.MonitorFromWindow.restype = [wintypes.HWND, wintypes.DWORD], wintypes.HMONITOR
        u.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(_MONITORINFO)]
        u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND] + [ctypes.c_int] * 4 + [wintypes.UINT]
        u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        u.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
        u.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]

        root = tk.Tk()
        root.withdraw()
        root.overrideredirect(True)
        root.attributes("-alpha", 0.95)
        root.configure(bg="#5a5a5a")  # shows as a 1 px border
        box = tk.Frame(root, bg="#1c1c1c", padx=16, pady=10)
        box.pack(padx=1, pady=1)
        dot = tk.Label(box, text="●", bg="#1c1c1c", font=("Segoe UI", 14))
        dot.pack(side="left")
        text = tk.Label(box, bg="#1c1c1c", fg="#fafafa", font=("Segoe UI Semibold", 11))
        text.pack(side="left", padx=(8, 0))
        root.update_idletasks()
        hwnd = u.GetAncestor(root.winfo_id(), 2)  # GA_ROOT
        u.SetWindowLongW(hwnd, _GWL_EXSTYLE, u.GetWindowLongW(hwnd, _GWL_EXSTYLE) | _EX_STYLE)
        # Tk only draws the labels of a window it has shown itself: do that once, off screen.
        root.geometry("+-32000+-32000")
        root.deiconify()
        root.update()
        u.ShowWindow(hwnd, 0)
        self.hwnd = hwnd

        def render(state: str) -> None:
            if state not in MESSAGES:
                u.ShowWindow(hwnd, 0)
                return
            colour, message = MESSAGES[state]
            dot.config(fg=colour)
            text.config(text=message)
            root.update_idletasks()
            w, h = root.winfo_reqwidth(), root.winfo_reqheight()
            info = _MONITORINFO(cbSize=ctypes.sizeof(_MONITORINFO))
            u.GetMonitorInfoW(u.MonitorFromWindow(u.GetForegroundWindow(), 1), ctypes.byref(info))  # 1: or the main one
            r = info.rcWork
            x, y = corner((r.left, r.top, r.right, r.bottom), w, h)
            u.SetWindowPos(hwnd, _TOPMOST, x, y, w, h, _SHOW)

        def poll() -> None:
            state = None
            while not self._q.empty():
                state = self._q.get_nowait()  # only the newest matters
            if state is not None:
                render(state)
            root.after(40, poll)

        poll()
        root.mainloop()
