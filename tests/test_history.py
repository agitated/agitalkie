import numpy as np

from agitalkie.history import History


def clip(seconds=0.5, rate=16000):
    t = np.arange(int(seconds * rate)) / rate
    return (0.3 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)


def test_keeps_newest_and_deletes_old_recordings(tmp_path):
    h = History(tmp_path, keep=3)
    for i in range(5):
        h.add(clip(), 16000, f"dictation {i}", None)
    assert [e.text for e in h.entries] == ["dictation 4", "dictation 3", "dictation 2"]
    assert len(list(tmp_path.glob("*.wav"))) == 3


def test_survives_a_restart_and_audio_round_trips(tmp_path):
    h = History(tmp_path, keep=5)
    e = h.add(clip(), 16000, None, "network down")
    again = History(tmp_path, keep=5)
    assert again.entries[0].text is None and again.entries[0].error == "network down"
    assert "try again" in again.entries[0].label()
    audio, rate = again.audio(again.entries[0])
    assert rate == 16000 and len(audio) == 8000 and np.max(np.abs(audio - clip())) < 1e-3
    again.set_text(again.entries[0], "fixed", None)
    assert History(tmp_path).entries[0].text == "fixed"
    assert e.wav == again.entries[0].wav


def test_keep_zero_saves_nothing_and_clear_empties(tmp_path):
    assert History(tmp_path / "off", keep=0).add(clip(), 16000, "x", None) is None
    assert not (tmp_path / "off").exists()
    h = History(tmp_path, keep=5)
    h.add(clip(), 16000, "a long dictation " * 10, None)
    assert h.entries[0].label().endswith("…")
    h.clear()
    assert h.entries == [] and not list(tmp_path.glob("*.wav"))
