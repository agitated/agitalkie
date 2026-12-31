"""Put text into the Claude desktop app's message box and press Send, via Windows UI Automation.

Works without bringing Claude to the front. If several sessions are visible (split view),
the box that last had keyboard focus wins, else the first one on screen.
"""
from __future__ import annotations

import datetime as _dt
import pathlib
import threading
import time

import pyperclip
import uiautomation as auto


# The app names its message box differently by screen: "Prompt" in a Code session, and this on a
# project's page. These are tried as well as the configured names.
OTHER_BOX_NAMES = ("Write your prompt to Claude",)
OTHER_SEND_NAMES = ("Send message",)


class DeliveryError(RuntimeError):
    pass


def process_name(pid: int) -> str:
    """'claude.exe' for a process id, lower-case; '' if it can't be read."""
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.windll.kernel32
    k32.OpenProcess.restype = wintypes.HANDLE
    h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(len(buf))
        ok = k32.QueryFullProcessImageNameW(wintypes.HANDLE(h), 0, buf, ctypes.byref(size))
        return buf.value.rsplit("\\", 1)[-1].lower() if ok else ""
    finally:
        k32.CloseHandle(wintypes.HANDLE(h))


class ClaudeComposer:
    def __init__(self, window_name: str = "Claude", box_name: str = "Prompt", send_name: str = "Send"):
        self.window_name, self.box_name, self.send_name = window_name, box_name, send_name
        self._lock = threading.Lock()

    def _is_box(self, c) -> bool:
        return c.ControlTypeName == "EditControl" and c.Name in (self.box_name, *OTHER_BOX_NAMES)

    def _is_send(self, c) -> bool:
        return c.ControlTypeName == "ButtonControl" and c.Name in (self.send_name, *OTHER_SEND_NAMES)

    # -- finding controls -------------------------------------------------
    def _is_claude_title(self, title: str) -> bool:
        # The app titles its window "<session name> — Claude" (it was plain "Claude" before late 2026).
        n = self.window_name
        return title == n or any(title.endswith(f"{sep}{n}") for sep in (" — ", " – ", " - "))

    def _window(self):
        for _ in range(2):  # one retry, in case the window is mid-redraw
            for w in auto.GetRootControl().GetChildren():
                if (w.ClassName == "Chrome_WidgetWin_1" and self._is_claude_title(w.Name)
                        and process_name(w.ProcessId) == "claude.exe"):
                    return w
            time.sleep(0.5)
        raise DeliveryError("Claude desktop window not found. Is the app open?")

    @staticmethod
    def _walk(root, match, max_depth=45):
        found = []
        stack = [(root, 0)]
        while stack:
            c, d = stack.pop()
            if d > max_depth:
                continue
            for ch in c.GetChildren():
                if match(ch):
                    found.append(ch)
                stack.append((ch, d + 1))
        return found

    def _box_and_send(self):
        # No caching: UI Automation objects belong to the thread that made them, and every
        # delivery runs on a fresh worker thread.
        boxes = []
        for attempt in range(2):
            # Chromium builds its accessibility tree lazily: the first look after a while can come back
            # empty or throw, and a second look a moment later finds it.
            try:
                win = self._window()
                boxes = self._walk(win, self._is_box)
                boxes = [b for b in boxes if not b.IsOffscreen]
            except DeliveryError:
                raise
            except Exception:
                boxes = []
            if boxes:
                break
            time.sleep(0.7)
        if not boxes:
            raise DeliveryError("Couldn't find Claude's message box. Is a session open and visible?")
        box = next((b for b in boxes if b.HasKeyboardFocus), boxes[0])
        return win, box

    def _send_button(self, win, box):
        buttons = self._walk(win, self._is_send)
        buttons = [b for b in buttons if not b.IsOffscreen]
        if not buttons:
            return None
        br = box.BoundingRectangle
        bx, by = (br.left + br.right) / 2, (br.top + br.bottom) / 2

        def dist(b):
            r = b.BoundingRectangle
            return ((r.left + r.right) / 2 - bx) ** 2 + ((r.top + r.bottom) / 2 - by) ** 2

        return min(buttons, key=dist)

    # -- actions ----------------------------------------------------------
    def insert(self, text: str) -> None:
        """Append `text` to whatever draft is already in the box (never sends)."""
        with self._lock, auto.UIAutomationInitializerInThread():  # COM must be set up on each thread
            _, box = self._box_and_send()
            vp = box.GetPattern(auto.PatternId.ValuePattern)
            if not vp or vp.IsReadOnly:
                raise DeliveryError("Claude's message box doesn't accept text right now.")
            existing = (vp.Value or "").rstrip()
            new = f"{existing} {text}".strip() if existing else text
            vp.SetValue(new)

    def undo(self, text: str, token=None) -> None:
        """Take `text` (a dictation insert() added) back off the end of the box."""
        with self._lock, auto.UIAutomationInitializerInThread():
            _, box = self._box_and_send()
            vp = box.GetPattern(auto.PatternId.ValuePattern)
            if not vp or vp.IsReadOnly:
                raise DeliveryError("Claude's message box doesn't accept changes right now.")
            current = (vp.Value or "").rstrip()
            if not current.endswith(text):
                raise DeliveryError("That dictation isn't at the end of Claude's box any more (sent or edited).")
            vp.SetValue(current[: len(current) - len(text)].rstrip())

    def send(self) -> None:
        with self._lock, auto.UIAutomationInitializerInThread():
            win, box = self._box_and_send()
            vp = box.GetPattern(auto.PatternId.ValuePattern)
            if vp and not (vp.Value or "").strip():
                raise DeliveryError("Nothing to send: the message box is empty.")
            btn = self._send_button(win, box)
            if btn is None or not btn.IsEnabled:
                raise DeliveryError("Claude's Send button isn't available (is Claude still replying?).")
            ip = btn.GetPattern(auto.PatternId.InvokePattern)
            if not ip:
                raise DeliveryError("Send button can't be pressed through UI Automation.")
            ip.Invoke()


def fallback(text: str, reason: str, log_path: pathlib.Path) -> None:
    """Never lose a transcript: log it and put it on the clipboard."""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    stamp = _dt.datetime.now().isoformat(timespec="seconds")
    with log_path.open("a", encoding="utf-8") as f:
        f.write(f"[{stamp}] UNDELIVERED ({reason})\n{text}\n\n")
    try:
        pyperclip.copy(text)
    except Exception:
        pass
