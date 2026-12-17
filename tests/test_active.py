import pytest

from agitalkie import active
from agitalkie.active import Foreground, TargetRouter, parse_key, pick_send_key
from agitalkie.deliver import ClaudeComposer, DeliveryError

RULES = {"outlook.exe": "ctrl+enter", "olk.exe": "ctrl+enter", "- Gmail": "ctrl+enter", "Notes": "none"}


@pytest.mark.parametrize("spec, vks", [
    ("enter", [0x0D]),
    ("Ctrl+Enter", [0x11, 0x0D]),
    ("shift + enter", [0x10, 0x0D]),
    ("ctrl+shift+k", [0x11, 0x10, ord("K")]),
    ("f5", [0x74]),
    ("none", []),
    ("", []),
])
def test_parse_key(spec, vks):
    assert parse_key(spec) == vks


@pytest.mark.parametrize("bad", ["ctrl", "ctrl+", "enterr", "ctrl+banana"])
def test_parse_key_rejects_nonsense(bad):
    with pytest.raises(ValueError):
        parse_key(bad)


@pytest.mark.parametrize("exe, title, want", [
    ("outlook.exe", "Inbox - me@work.com - Outlook", "ctrl+enter"),
    ("OLK.EXE", "Mail", "ctrl+enter"),
    ("chrome.exe", "Inbox (3) - me@gmail.com - Gmail - Google Chrome", "ctrl+enter"),
    ("slack.exe", "general - Slack", "enter"),
    ("chrome.exe", "Gmail tips for beginners - YouTube - Google Chrome", "enter"),  # no "- Gmail"
    ("notepad.exe", "Notes.txt - Notepad", "none"),
])
def test_pick_send_key(exe, title, want):
    assert pick_send_key(RULES, "enter", exe, title) == want


def test_program_rule_beats_title_rule():
    rules = {"Draft": "enter", "outlook.exe": "ctrl+enter"}
    assert pick_send_key(rules, "enter", "outlook.exe", "Draft - Outlook") == "ctrl+enter"


class Fake:
    def __init__(self):
        self.calls = []

    def insert(self, text, window=None):
        self.calls.append(("insert", text))

    def send(self, window=None):
        self.calls.append(("send",))


def router(mode, monkeypatch, fg):
    monkeypatch.setattr(active, "foreground", lambda: fg)
    claude, typer = Fake(), Fake()
    claude._is_claude_title = ClaudeComposer()._is_claude_title
    return TargetRouter(mode, claude, typer), claude, typer


CLAUDE_FG = Foreground(1, "claude.exe", "EP2350 mic setup — Claude", "Chrome_WidgetWin_1")
SLACK_FG = Foreground(2, "slack.exe", "general - Slack", "Chrome_WidgetWin_1")


@pytest.mark.parametrize("mode, fg, want", [
    ("claude", SLACK_FG, "claude"),
    ("active", CLAUDE_FG, "active"),
    ("auto", CLAUDE_FG, "claude"),
    ("auto", SLACK_FG, "active"),
    ("auto", Foreground(3, "chrome.exe", "Chat - Claude - Google Chrome", "Chrome_WidgetWin_1"), "active"),
])
def test_router_picks_target(mode, fg, want, monkeypatch):
    r, claude, typer = router(mode, monkeypatch, fg)
    r.insert("hi")
    r.send()
    hit, miss = (claude, typer) if want == "claude" else (typer, claude)
    assert hit.calls == [("insert", "hi"), ("send",)]
    assert miss.calls == []


class UndoFake(Fake):
    def __init__(self, fail=False):
        super().__init__()
        self.fail = fail

    def insert(self, text, window=None):
        super().insert(text)
        return f"token-{text}"

    def undo(self, text, token):
        if self.fail:
            raise DeliveryError("wrong window")
        self.calls.append(("undo", text, token))


def undo_router(monkeypatch, fg=SLACK_FG, typer=None):
    now = [100.0]
    monkeypatch.setattr(active, "foreground", lambda: fg)
    claude, typer = UndoFake(), typer or UndoFake()
    claude._is_claude_title = ClaudeComposer()._is_claude_title
    return TargetRouter("auto", claude, typer, undo_window_s=60, clock=lambda: now[0]), claude, typer, now


def test_undo_takes_back_newest_first_from_the_target_it_went_to(monkeypatch):
    r, claude, typer, now = undo_router(monkeypatch)
    r.insert("one")
    monkeypatch.setattr(active, "foreground", lambda: CLAUDE_FG)
    r.insert("two")
    assert r.undo() == "two" and claude.calls[-1] == ("undo", "two", "token-two")
    assert r.undo() == "one" and typer.calls[-1] == ("undo", "one", "token-one")
    with pytest.raises(DeliveryError):
        r.undo()


def test_undo_expires_and_send_clears_history(monkeypatch):
    r, _, _, now = undo_router(monkeypatch)
    r.insert("old")
    now[0] += 61
    with pytest.raises(DeliveryError, match="Nothing recent"):
        r.undo()
    r.insert("new")
    r.send()
    with pytest.raises(DeliveryError, match="Already sent"):
        r.undo()


def test_failed_undo_can_be_retried(monkeypatch):
    typer = UndoFake(fail=True)
    r, _, _, _ = undo_router(monkeypatch, typer=typer)
    r.insert("keep me")
    with pytest.raises(DeliveryError):
        r.undo()
    typer.fail = False
    assert r.undo() == "keep me"


class TokenTyper(UndoFake):
    def insert(self, text, window=None):
        self.calls.append(("insert", text, window))
        return window or "front"

    def send(self, window=None):
        self.calls.append(("send", window))


def test_capture_and_deliver_to_start_window_and_grey_follows(monkeypatch):
    typer = TokenTyper()
    r, claude, _, now = undo_router(monkeypatch, fg=SLACK_FG, typer=typer)
    where = r.capture()                      # squeezed in Slack
    assert where == ("active", SLACK_FG)
    monkeypatch.setattr(active, "foreground", lambda: Foreground(8, "olk.exe", "Calendar", "x"))
    r.insert("hello", where)                 # ready while the calendar is in front
    assert typer.calls[-1] == ("insert", "hello", SLACK_FG)
    r.send()                                 # grey goes back to Slack too
    assert typer.calls[-1] == ("send", SLACK_FG)


def test_capture_in_auto_with_claude_in_front_and_follow_off(monkeypatch):
    r, claude, typer, _ = undo_router(monkeypatch, fg=CLAUDE_FG)
    assert r.capture() == ("claude", None)
    r.insert("hi", ("claude", None))
    assert claude.calls == [("insert", "hi")] and typer.calls == []
    r.follow_start = False
    assert r.capture() is None
    monkeypatch.setattr(active, "foreground", lambda: Foreground(9, "explorer.exe", "", "Progman"))
    r.follow_start = True
    assert r.capture() is None               # the desktop: decide at paste time


def test_typer_undo_uses_backspace_in_terminals_and_checks_window(monkeypatch):
    pressed = []
    typer = active.ActiveWindowTyper()
    monkeypatch.setattr(active, "press_keys", pressed.append)
    monkeypatch.setattr(active, "_modifiers_down", lambda: False)
    term = Foreground(7, "windowsterminal.exe", "PowerShell", "CASCADIA_HOSTING_WINDOW_CLASS")
    monkeypatch.setattr(active, "foreground", lambda: term)
    typer.undo("ls", term)
    assert pressed == [[0x08]] * 3  # "ls" + the trailing space
    pressed.clear()
    monkeypatch.setattr(active, "foreground", lambda: SLACK_FG)
    typer.undo("hi", SLACK_FG)
    assert pressed == [[0x11, ord("Z")]]
    activated = []
    monkeypatch.setattr(active, "activate", lambda w: (activated.append(w),
                                                       monkeypatch.setattr(active, "foreground", lambda: w)))
    pressed.clear()
    typer.undo("ls", term)                   # terminal not in front: brought back first, then Backspaces
    assert activated == [term] and pressed == [[0x08]] * 3


def test_router_rejects_unknown_mode():
    with pytest.raises(ValueError):
        TargetRouter("everywhere", Fake(), Fake())


def test_typer_refuses_desktop_and_none_key(monkeypatch):
    typer = active.ActiveWindowTyper(send_keys={"Notes": "none"})
    monkeypatch.setattr(active, "press_keys", lambda vks: pytest.fail("must not press keys"))
    monkeypatch.setattr(active, "foreground", lambda: Foreground(9, "explorer.exe", "", "Progman"))
    with pytest.raises(DeliveryError):
        typer.insert("hello")
    monkeypatch.setattr(active, "foreground", lambda: Foreground(9, "notepad.exe", "Notes.txt - Notepad", "Notepad"))
    with pytest.raises(DeliveryError):
        typer.send()


def test_typer_sends_per_app_key(monkeypatch):
    pressed = []
    typer = active.ActiveWindowTyper(send_keys=RULES)
    monkeypatch.setattr(active, "press_keys", pressed.append)
    monkeypatch.setattr(active, "_modifiers_down", lambda: False)
    monkeypatch.setattr(active, "foreground", lambda: Foreground(5, "outlook.exe", "Re: hi - Outlook", "rctrl_renwnd32"))
    typer.send()
    monkeypatch.setattr(active, "foreground", lambda: SLACK_FG)
    typer.send()
    assert pressed == [[0x11, 0x0D], [0x0D]]
