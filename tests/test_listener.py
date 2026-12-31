from types import SimpleNamespace

import pytest

from agitalkie import listener, settings


@pytest.mark.parametrize("at_open, at_close, starts", [
    (True, True, False),    # normal: it's already in the tray
    (False, False, True),   # Settings opened on its own: closing leaves the app in the tray
    (True, False, False),   # the user chose Quit while the window was open: respect that
    (False, True, False),   # started meanwhile
])
def test_closing_settings_leaves_the_listener_in_the_tray(monkeypatch, at_open, at_close, starts):
    started = []
    monkeypatch.setattr(listener, "is_running", lambda: at_close)
    monkeypatch.setattr(listener, "start", started.append)
    app = SimpleNamespace(start_on_close=not at_open, path="config.toml", _stop_meter=lambda: None,
                          root=SimpleNamespace(destroy=lambda: None))
    settings.SettingsApp.close(app)
    assert bool(started) is starts


def test_is_running_sees_the_mutex(monkeypatch):
    monkeypatch.setattr(listener, "MUTEX", "Local\\agitalkie-test")
    assert not listener.is_running()
    assert listener.claim()
    assert listener.is_running()
    assert not listener.claim()


def test_second_settings_shows_the_open_window_instead(monkeypatch):
    opened, looks = [], iter([False, True])  # the first window hasn't appeared at the first look
    monkeypatch.setattr(listener, "claim", lambda name: False)
    monkeypatch.setattr(settings, "_show_open_window", lambda: next(looks))
    monkeypatch.setattr(settings, "SettingsApp", opened.append)
    settings.run_settings("config.toml")
    assert not opened
