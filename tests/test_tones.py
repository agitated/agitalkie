import numpy as np
import pytest

from agitalkie.tones import DEFAULT_TONES, ToneDetector, synth_tone

SR = 48000


def speech_like(seconds, amp=0.3, seed=0):
    """Band-limited noise below 4 kHz plus a few harmonics: stands in for a voice."""
    rng = np.random.default_rng(seed)
    n = int(seconds * SR)
    spec = np.fft.rfft(rng.standard_normal(n))
    freqs = np.fft.rfftfreq(n, 1 / SR)
    spec[freqs > 4000] = 0
    x = np.fft.irfft(spec, n)
    t = np.arange(n) / SR
    x = x / np.max(np.abs(x)) + np.sin(2 * np.pi * 180 * t) + 0.5 * np.sin(2 * np.pi * 360 * t)
    return (amp * x / np.max(np.abs(x))).astype(np.float32)


def silence(seconds):
    return np.zeros(int(seconds * SR), dtype=np.float32)


@pytest.mark.parametrize("name", list(DEFAULT_TONES))
def test_each_tone_fires_once(name):
    det = ToneDetector(sample_rate=SR)
    audio = np.concatenate([silence(0.1), synth_tone(DEFAULT_TONES[name], 0.06), silence(0.1)])
    events = det.feed(audio)
    assert [e for e, _ in events] == [name]


def test_full_gesture_sequence_in_chunks():
    det = ToneDetector(sample_rate=SR)
    audio = np.concatenate([
        silence(0.2),
        synth_tone(DEFAULT_TONES["press"], 0.05),
        speech_like(1.5),
        synth_tone(DEFAULT_TONES["release"], 0.05),
        silence(0.3),
        synth_tone(DEFAULT_TONES["play"], 0.05),
        silence(0.2),
    ])
    events = []
    for i in range(0, len(audio), 1024):  # odd chunk size, like a real stream
        events += det.feed(audio[i:i + 1024])
    assert [e for e, _ in events] == ["press", "release", "play"]


def test_speech_alone_never_fires():
    det = ToneDetector(sample_rate=SR)
    assert det.feed(speech_like(5.0, seed=3)) == []


def hiss(seconds, lo=3000, hi=8000, amp=0.3, seed=1):
    """Band-limited noise like an 's' or 'sh': energy right in the marker band, but no pure tones."""
    rng = np.random.default_rng(seed)
    n = int(seconds * SR)
    spec = np.fft.rfft(rng.standard_normal(n))
    f = np.fft.rfftfreq(n, 1 / SR)
    spec[(f < lo) | (f > hi)] = 0
    x = np.fft.irfft(spec, n)
    return (amp * x / np.max(np.abs(x))).astype(np.float32)


@pytest.mark.parametrize("name", list(DEFAULT_TONES))
def test_marker_survives_loud_talking(name):
    det = ToneDetector(sample_rate=SR)
    mix = speech_like(0.3, amp=0.6) + np.concatenate([
        np.zeros(int(0.1 * SR), np.float32), synth_tone(DEFAULT_TONES[name], 0.12, amp=0.05),
        np.zeros(int(0.3 * SR) - int(0.1 * SR) - int(0.12 * SR), np.float32)])
    assert [e for e, _ in det.feed(mix)] == [name]


def test_hiss_in_marker_band_never_fires():
    det = ToneDetector(sample_rate=SR)
    assert det.feed(hiss(5.0)) == []
    assert det.feed(speech_like(3.0, seed=5) + hiss(3.0, amp=0.2, seed=6)) == []


def test_single_tone_is_not_a_pair():
    det = ToneDetector(sample_rate=SR)
    t = np.arange(int(0.1 * SR)) / SR
    one = (0.1 * np.sin(2 * np.pi * DEFAULT_TONES["press"][0] * t)).astype(np.float32)
    assert det.feed(one) == []


def test_long_tone_fires_only_once():
    det = ToneDetector(sample_rate=SR)
    events = det.feed(synth_tone(DEFAULT_TONES["press"], 0.5))
    assert len(events) == 1


def test_too_short_blip_is_ignored():
    det = ToneDetector(sample_rate=SR, min_blocks=3)
    events = det.feed(np.concatenate([silence(0.05), synth_tone(DEFAULT_TONES["press"], 0.008), silence(0.05)]))
    assert events == []


def test_works_at_44100():
    det = ToneDetector(sample_rate=44100, block_size=441)
    events = det.feed(synth_tone(DEFAULT_TONES["release"], 0.06, sample_rate=44100))
    assert [e for e, _ in events] == ["release"]
