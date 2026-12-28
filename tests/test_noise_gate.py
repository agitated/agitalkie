import numpy as np

from agitalkie.audio_utils import clean_speech, voiced_seconds
from agitalkie.controller import Controller, Settings
from agitalkie.stt import keep_speech
from agitalkie.tones import DEFAULT_TONES, all_tone_freqs, synth_tone

SR = 48000


def clicks_and_markers(seconds=1.5):
    """What a squeeze with nothing said sounds like: marker tones, a few lever clicks, hiss."""
    rng = np.random.default_rng(1)
    x = rng.normal(0, 0.0005, int(seconds * SR)).astype(np.float32)
    x[:len(synth_tone(DEFAULT_TONES["press"], 0.12))] += synth_tone(DEFAULT_TONES["press"], 0.12)
    for at in (0.3, 0.7, 1.1):  # 5 ms clicks
        i = int(at * SR)
        x[i:i + 240] += rng.normal(0, 0.3, 240).astype(np.float32) * np.hanning(240).astype(np.float32)
    tail = synth_tone(DEFAULT_TONES["release"], 0.12)
    x[-len(tail):] += tail
    return x


def speech_like(seconds=1.5, amp=0.05):
    t = np.arange(int(seconds * SR)) / SR
    env = 0.6 + 0.4 * np.sin(2 * np.pi * 3 * t)  # syllable-ish loudness changes
    return (amp * env * (np.sin(2 * np.pi * 180 * t) + 0.5 * np.sin(2 * np.pi * 900 * t))).astype(np.float32)


def test_clicks_and_markers_are_not_voice_but_quiet_speech_is():
    notch = tuple(all_tone_freqs(DEFAULT_TONES))
    noise = clean_speech(clicks_and_markers(), SR, notch_freqs=notch)
    speech = clean_speech(speech_like(amp=0.01), SR, notch_freqs=notch)  # quiet: -40 dBFS-ish
    assert voiced_seconds(noise, 16000) < 0.2
    assert voiced_seconds(speech, 16000) > 1.0


def test_controller_never_sends_noise_to_speech_to_text():
    calls = []
    c = Controller(Settings(sample_rate=SR, notch_freqs=tuple(all_tone_freqs(DEFAULT_TONES))),
                   lambda x, r: calls.append(1) or "BELL RINGS", type("C", (), {"insert": lambda s, t: None})(),
                   log=lambda m: None, run_async=lambda fn: fn())
    c.event("press"); c.audio(clicks_and_markers()); c.event("release")
    assert calls == []


def test_caption_segments_are_dropped():
    segs = [{"text": " BELL RINGS"}, {"text": " [Music]"}, {"text": " Send it to Dana."}, {"text": " ."}]
    assert keep_speech(segs) == "Send it to Dana."
    assert keep_speech([{"text": " API"}]) == "API"  # short acronyms aren't captions


def test_spoken_numbers_are_kept():
    # Whisper writes a spoken "three" as "3": no letters, but it isn't noise
    for said in ("3", "2026", "3.5", "50%"):
        assert keep_speech([{"text": f" {said}"}]) == said
    assert keep_speech([{"text": " ..."}, {"text": " -"}]) == ""
