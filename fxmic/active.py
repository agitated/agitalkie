"""Deliver text to whatever window is in front, and choose between that and Claude.

ActiveWindowTyper pastes at the cursor of the foreground window (Ctrl+V, then puts the clipboard's
text back) and presses a send key for the grey button: Enter by default, or a per-app key such as
Ctrl+Enter for Outlook and Gmail.

TargetRouter picks the destination on every call:
  claude  always Claude's message box (works with Claude in the background)
  active  always the window in front
  auto    Claude's box when Claude is in front, otherwise the window in front
"""
from __future__ import annotations

import ctypes
import time
from ctypes import wintypes
from dataclasses import dataclass

import pyperclip

from .deliver import ClaudeComposer, DeliveryError, process_name

TARGETS = ("claude", "active", "auto")

_VK = {"enter": 0x0D, "return": 0x0D, "tab": 0x09, "backspace": 0x08, "esc": 0x1B, "escape": 0x1B, "space": 0x20,
       "ctrl": 0x11, "control": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B}
_VK.update({f"f{i}": 0x6F + i for i in range(1, 13)})
_MODIFIERS = {0x11, 0x10, 0x12, 0x5B}
# Windows that are never a place to type: the desktop and the taskbar.
_NOT_TYPEABLE = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"}
# In terminals Ctrl+Z isn't undo (in a Linux shell it suspends the running program), so a dictation
# is removed with Backspaces there instead.
TERMINALS = {"windowsterminal.exe", "cmd.exe", "powershell.exe", "pwsh.exe", "conhost.exe", "openconsole.exe",
             "wsl.exe", "mintty.exe", "alacritty.exe", "wezterm-gui.exe", "putty.exe", "kitty.exe"}


def parse_key(spec: str) -> list[int]:
    """'ctrl+enter' -> [VK_CONTROL, VK_RETURN]. 'none' or '' -> [] (grey does nothing)."""
    spec = (spec or "").strip().lower()
    if spec in ("", "none"):
        return []
    vks = []
    for part in spec.replace(" ", "").split("+"):
        if part in _VK:
            vks.append(_VK[part])
        elif len(part) == 1 and part.isalnum():
            vks.append(ord(part.upper()))
        else:
            raise ValueError(f"unknown key {part!r} in {spec!r} (try enter, ctrl+enter, shift+enter or none)")
    if not vks or vks[-1] in _MODIFIERS:
        raise ValueError(f"{spec!r} needs a key after the modifiers, e.g. ctrl+enter")
    return vks


def pick_send_key(rules: dict[str, str], default: str, exe: str, title: str) -> str:
    """Per-app send key. Rules named like 'outlook.exe' match the program; anything else matches
    text in the window title (case-insensitive). Program rules win over title rules."""
    exe, title = exe.lower(), title.lower()
    for name, key in rules.items():
        if name.lower().endswith(".exe") and name.lower() == exe:
            return key
    for name, key in rules.items():
        if not name.lower().endswith(".exe") and name.lower() in title:
            return key
    return default


# -- Windows plumbing --------------------------------------------------------------------------
_user32 = ctypes.windll.user32
_user32.GetForegroundWindow.restype = wintypes.HWND
_user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
_user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
_user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _INPUT(ctypes.Structure):
    class _U(ctypes.Union):
        _fields_ = [("ki", _KEYBDINPUT), ("_pad", ctypes.c_byte * 32)]
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _U)]


_EXTENDED = {0x2D, 0x2E, 0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28}  # ins/del/page/home/end/arrows


def press_keys(vks: list[int]) -> None:
    """Press the keys in order and release them in reverse (a chord like Ctrl+Enter)."""
    if not vks:
        return
    events = []
    for vk in vks:
        events.append((vk, 0x0001 if vk in _EXTENDED else 0))
    for vk in reversed(vks):
        events.append((vk, 0x0002 | (0x0001 if vk in _EXTENDED else 0)))  # KEYEVENTF_KEYUP
    arr = (_INPUT * len(events))()
    for i, (vk, flags) in enumerate(events):
        arr[i].type = 1  # INPUT_KEYBOARD
        arr[i].ki = _KEYBDINPUT(vk, 0, flags, 0, 0)
    _user32.SendInput(len(events), arr, ctypes.sizeof(_INPUT))


@dataclass
class Foreground:
    hwnd: int
    exe: str
    title: str
    cls: str


def foreground() -> Foreground:
    hwnd = _user32.GetForegroundWindow()
    if not hwnd:
        return Foreground(0, "", "", "")
    pid = wintypes.DWORD()
    _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    title = ctypes.create_unicode_buffer(512)
    _user32.GetWindowTextW(hwnd, title, 512)
    cls = ctypes.create_unicode_buffer(256)
    _user32.GetClassNameW(hwnd, cls, 256)
    return Foreground(int(hwnd), process_name(pid.value), title.value, cls.value)


def activate(win: Foreground, wait_s: float = 1.0) -> None:
    """Bring `win` to the front (Windows only lets the foreground app do that, so borrow its input queue)."""
    u, k32 = _user32, ctypes.windll.kernel32
    hwnd = wintypes.HWND(win.hwnd)
    if not u.IsWindow(hwnd):
        raise DeliveryError(f"The window you started in ({win.title or win.exe}) has closed.")
    if u.IsIconic(hwnd):
        u.ShowWindow(hwnd, 9)  # SW_RESTORE
    here = k32.GetCurrentThreadId()
    front_thread = u.GetWindowThreadProcessId(u.GetForegroundWindow(), None)
    attached = bool(front_thread and front_thread != here and u.AttachThreadInput(here, front_thread, True))
    try:
        u.BringWindowToTop(hwnd)
        u.SetForegroundWindow(hwnd)
    finally:
        if attached:
            u.AttachThreadInput(here, front_thread, False)
    deadline = time.time() + wait_s
    while time.time() < deadline:
        if u.GetForegroundWindow() == win.hwnd:
            time.sleep(0.15)  # let the app put its cursor back in the text box
            return
        time.sleep(0.03)
    raise DeliveryError(f"Windows wouldn't switch back to {win.title or win.exe}.")


def _modifiers_down() -> bool:
    return any(_user32.GetAsyncKeyState(vk) & 0x8000 for vk in (0x10, 0x11, 0x12, 0x5B, 0x5C))


# -- delivery ----------------------------------------------------------------------------------
class ActiveWindowTyper:
    def __init__(self, send_key: str = "enter", send_keys: dict[str, str] | None = None,
                 trailing_space: bool = True, paste_settle_s: float = 0.35):
        parse_key(send_key)  # fail early on a bad setting
        for k in (send_keys or {}).values():
            parse_key(k)
        self.send_key, self.send_keys = send_key, dict(send_keys or {})
        self.trailing_space, self.paste_settle_s = trailing_space, paste_settle_s

    def _target(self, window: Foreground | None = None) -> Foreground:
        """The window to type into: `window` (brought back to the front if needed), else the one in front."""
        if window is not None and window.hwnd and foreground().hwnd != window.hwnd:
            activate(window)
        fg = foreground()
        if not fg.hwnd or fg.cls in _NOT_TYPEABLE:
            raise DeliveryError("No window in front to type into. Click where the text should go first.")
        if window is not None and window.hwnd and fg.hwnd != window.hwnd:
            raise DeliveryError(f"Couldn't get back to {window.title or window.exe}.")
        return fg

    def _wait_for_modifiers(self) -> None:
        # A held Ctrl/Alt/Shift would turn our Ctrl+V or Enter into a different shortcut.
        deadline = time.time() + 1.0
        while _modifiers_down() and time.time() < deadline:
            time.sleep(0.05)

    def insert(self, text: str, window: Foreground | None = None) -> Foreground:
        """Paste at the cursor of `window` (or the window in front). Returns the window used (undo needs it)."""
        fg = self._target(window)
        self._wait_for_modifiers()
        if self.trailing_space:
            text += " "  # so the next dictation doesn't run into this one
        try:
            before = pyperclip.paste()
        except Exception:
            before = None
        pyperclip.copy(text)
        press_keys([_VK["ctrl"], ord("V")])
        time.sleep(self.paste_settle_s)  # the app reads the clipboard after the keystroke, not during it
        if before is not None:
            try:
                if pyperclip.paste() == text:  # only if nothing else changed it meanwhile
                    pyperclip.copy(before)
            except Exception:
                pass
        return fg

    def undo(self, text: str, token: Foreground) -> None:
        """Remove a dictation insert() pasted into `token`'s window: Ctrl+Z, or Backspaces in a terminal."""
        if token is None:
            raise DeliveryError("Don't know which window that dictation went into.")
        fg = self._target(token)
        self._wait_for_modifiers()
        if fg.exe in TERMINALS:
            n = len(text) + (1 if self.trailing_space else 0)
            for _ in range(n):
                press_keys([_VK["backspace"]])
        else:
            press_keys([_VK["ctrl"], ord("Z")])
        time.sleep(0.2)  # keystrokes go to whatever is in front when they're processed: don't switch yet

    def key_for(self, fg: Foreground) -> str:
        return pick_send_key(self.send_keys, self.send_key, fg.exe, fg.title)

    def send(self, window: Foreground | None = None) -> None:
        fg = self._target(window)
        key = self.key_for(fg)
        if not parse_key(key):
            raise DeliveryError(f"Grey is set to do nothing in {fg.exe or 'this window'}.")
        self._wait_for_modifiers()
        press_keys(parse_key(key))
        time.sleep(0.2)  # as in undo: let the window take the keystroke before anything switches


class TargetRouter:
    """The Composer the controller talks to: sends each call to Claude or the window in front."""

    def __init__(self, mode: str, claude: ClaudeComposer, active: ActiveWindowTyper,
                 undo_window_s: float = 60.0, clock=time.monotonic, follow_start: bool = True):
        if mode not in TARGETS:
            raise ValueError(f"target mode must be one of {TARGETS}, not {mode!r}")
        self.mode, self.claude, self.active = mode, claude, active
        self.follow_start = follow_start  # text goes to the window in front at the squeeze, not at the paste
        self.undo_window_s, self.clock = undo_window_s, clock
        self.history: list[tuple[object, str, object, float]] = []  # (target, text, token, when), newest last

    def claude_in_front(self) -> bool:
        fg = foreground()
        return fg.exe == "claude.exe" and self.claude._is_claude_title(fg.title)

    def _pick(self):
        if self.mode == "claude":
            return self.claude
        if self.mode == "active":
            return self.active
        return self.claude if self.claude_in_front() else self.active

    def capture(self):
        """Called at the squeeze: remember where this dictation should go."""
        if not self.follow_start or self.mode == "claude":
            return None
        if self.mode == "auto" and self.claude_in_front():
            return ("claude", None)
        fg = foreground()
        if not fg.hwnd or fg.cls in _NOT_TYPEABLE:
            return None  # nothing sensible in front: decide at paste time
        return ("active", fg)

    def insert(self, text: str, where=None) -> None:
        if where is None:
            target = self._pick()
            token = target.insert(text)
        elif where[0] == "claude":
            target = self.claude
            token = target.insert(text)
        else:
            target = self.active
            token = target.insert(text, where[1])
        self.history = self.history[-19:] + [(target, text, token, self.clock())]

    def send(self) -> None:
        # Grey goes where the last dictation went (if it's recent), else to the usual target.
        recent = self.history and self.clock() - self.history[-1][3] <= self.undo_window_s
        if recent and self.history[-1][0] is self.active:
            self.active.send(self.history[-1][2])
        elif recent and self.history[-1][0] is self.claude:
            self.claude.send()
        else:
            self._pick().send()
        self.history.clear()  # sent text can't be taken back
        self.sent_at = self.clock()

    def undo(self) -> str:
        """Remove the most recent dictation, if it was within undo_window_s. Returns its text."""
        if self.history and self.clock() - self.history[-1][3] > self.undo_window_s:
            self.history.clear()  # the newest is too old, so all of them are
        if not self.history and self.clock() - getattr(self, "sent_at", -1e9) <= self.undo_window_s:
            raise DeliveryError("Already sent: undo before pressing grey to remove a dictation.")
        if not self.history:
            raise DeliveryError(f"Nothing recent to remove (undo works for {self.undo_window_s:g} s after a dictation).")
        entry = self.history.pop()
        target, text, token, _ = entry
        try:
            target.undo(text, token)
        except Exception:
            self.history.append(entry)  # e.g. the window wouldn't come to the front: trying again can still work
            raise
        return text

    def describe(self) -> str:
        return {"claude": "Claude", "active": "the window in front",
                "auto": "Claude when it's in front, otherwise the window in front"}[self.mode]
