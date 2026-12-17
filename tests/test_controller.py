import numpy as np

from agitalkie.controller import Controller, Settings, State
from agitalkie.tones import DEFAULT_TONES, ToneDetector, synth_tone

SR = 48000


class FakeComposer:
    def __init__(self, fail_insert=False):
        self.box = ""
        self.sent = []
        self.fail_insert = fail_insert

    def insert(self, text):
        if self.fail_insert:
            raise RuntimeError("no window")
        self.box = f"{self.box} {text}".strip()

    def send(self):
        self.sent.append(self.box)
        self.box = ""

    def undo(self):
        if not self.box:
            raise RuntimeError("nothing to remove")
        head, _, last = self.box.rpartition("hello claude")
        self.box = head.strip()
        return last or "hello claude"


def voice(seconds, amp=0.2):
    t = np.arange(int(seconds * SR)) / SR
    return (amp * np.sin(2 * np.pi * 220 * t)).astype(np.float32)


def make(auto_send=False, transcript="hello claude", fail_insert=False, stt_error=None):
    comp = FakeComposer(fail_insert)
    calls = []
    undelivered = []

    def transcribe(x, rate):
        calls.append((len(x), rate))
        if stt_error:
            raise stt_error
        return transcript

    c = Controller(Settings(sample_rate=SR, auto_send=auto_send), transcribe, comp,
                   on_undelivered=lambda t, w: undelivered.append(t), log=lambda m: None,
                   run_async=lambda fn: fn())
    return c, comp, calls, undelivered


def test_release_puts_text_in_box_without_sending():
    c, comp, calls, _ = make()
    c.event("press"); c.audio(voice(1.0)); c.event("release")
    assert comp.box == "hello claude" and comp.sent == []
    assert calls == [(16000, 16000)]  # 1 s resampled to 16 kHz
    assert c.state == State.IDLE


def test_grey_button_sends():
    c, comp, _, _ = make()
    c.event("press"); c.audio(voice(1.0)); c.event("release"); c.event("play")
    assert comp.sent == ["hello claude"]


def test_auto_send():
    c, comp, _, _ = make(auto_send=True)
    c.event("press"); c.audio(voice(1.0)); c.event("release")
    assert comp.sent == ["hello claude"]


def test_cancel_discards():
    c, comp, calls, _ = make()
    c.event("press"); c.audio(voice(1.0)); c.event("cancel"); c.event("release")
    assert calls == [] and comp.box == ""


def test_white_button_removes_last_dictation():
    c, comp, calls, _ = make()
    for _ in range(2):
        c.event("press"); c.audio(voice(1.0)); c.event("release")
    c.event("cancel")  # white button, lever up
    assert comp.box == "hello claude"
    c.event("cancel")
    assert comp.box == ""
    c.event("cancel")  # nothing left: logged and beeped, no crash
    assert c.state == State.IDLE and len(calls) == 2


def test_white_button_while_transcribing_drops_the_text_and_queued_send():
    pending = []
    comp = FakeComposer()
    c = Controller(Settings(sample_rate=SR), lambda x, r: "oops", comp, log=lambda m: None,
                   run_async=lambda fn: pending.append(fn))
    c.event("press"); c.audio(voice(1.0)); c.event("release")
    c.event("play")                  # grey queued...
    c.event("cancel")                # ...then the white button before the text arrived
    pending.pop()()                  # transcription completes
    assert comp.box == "" and comp.sent == []
    assert c.state == State.IDLE
    c.event("press"); c.audio(voice(1.0)); c.event("release")
    pending.pop()()                  # the next dictation is delivered normally
    assert comp.box == "oops"


def test_text_goes_where_the_squeeze_started():
    class Where(FakeComposer):
        def __init__(self):
            super().__init__()
            self.place, self.got = "slack", []

        def capture(self):
            return self.place

        def insert(self, text, where=None):
            self.got.append(where)
            super().insert(text)

    comp = Where()
    pending = []
    c = Controller(Settings(sample_rate=SR), lambda x, r: "hi", comp, log=lambda m: None,
                   run_async=lambda fn: pending.append(fn))
    c.event("press"); c.audio(voice(1.0))
    comp.place = "calendar"          # clicked elsewhere while talking
    c.event("release")
    pending.pop()()
    assert comp.got == ["slack"]


def test_results_are_kept_for_history_including_failures():
    kept = []
    comp = FakeComposer()
    outcomes = iter(["first", RuntimeError("network down")])

    def stt(x, r):
        o = next(outcomes)
        if isinstance(o, Exception):
            raise o
        return o

    c = Controller(Settings(sample_rate=SR), stt, comp, log=lambda m: None, run_async=lambda fn: fn(),
                   on_result=lambda audio, rate, text, err: kept.append((len(audio), rate, text, err)))
    for _ in range(2):
        c.event("press"); c.audio(voice(1.0)); c.event("release")
    assert kept == [(16000, 16000, "first", None), (16000, 16000, None, "network down")]


def test_audio_outside_recording_is_ignored_and_short_clips_skip_stt():
    c, comp, calls, _ = make()
    c.audio(voice(2.0))
    c.event("press"); c.audio(voice(0.1)); c.event("release")
    assert calls == [] and comp.box == ""


def test_silent_clip_skips_stt():
    c, comp, calls, _ = make()
    c.event("press"); c.audio(np.zeros(SR, np.float32)); c.event("release")
    assert calls == []


def test_two_dictations_append():
    c, comp, _, _ = make()
    for _ in range(2):
        c.event("press"); c.audio(voice(1.0)); c.event("release")
    assert comp.box == "hello claude hello claude"


def test_delivery_failure_goes_to_fallback():
    c, comp, _, undelivered = make(fail_insert=True)
    c.event("press"); c.audio(voice(1.0)); c.event("release")
    assert undelivered == ["hello claude"]
    assert c.state == State.ERROR


def test_stt_failure_sets_error():
    c, comp, _, _ = make(stt_error=RuntimeError("401"))
    c.event("press"); c.audio(voice(1.0)); c.event("release")
    assert c.state == State.ERROR and comp.box == ""


def test_play_while_transcribing_is_queued():
    pending = []
    comp = FakeComposer()
    c = Controller(Settings(sample_rate=SR), lambda x, r: "queued text", comp, log=lambda m: None,
                   run_async=lambda fn: pending.append(fn))
    c.event("press"); c.audio(voice(1.0)); c.event("release")
    c.event("play")              # grey pressed before transcription finished
    assert comp.sent == []
    pending.pop()()              # transcription completes
    assert comp.sent == ["queued text"]


def test_end_to_end_with_tones():
    """Tones and voice in one stream: detector drives controller; tones don't leak into STT audio."""
    c, comp, calls, _ = make()
    det = ToneDetector(sample_rate=SR)
    stream = np.concatenate([
        synth_tone(DEFAULT_TONES["press"], 0.04), voice(1.0),
        synth_tone(DEFAULT_TONES["release"], 0.04), np.zeros(SR // 5, np.float32),
        synth_tone(DEFAULT_TONES["play"], 0.04), np.zeros(SR // 5, np.float32),
    ])
    for i in range(0, len(stream), 960):
        chunk = stream[i:i + 960]
        c.audio(chunk)
        for name, _ in det.feed(chunk):
            c.event(name)
    assert comp.sent == ["hello claude"]
    assert len(calls) == 1
