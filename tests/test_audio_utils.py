import io
import wave

import numpy as np

from agitalkie.audio_utils import clean_speech, to_wav_bytes
from agitalkie.tones import DEFAULT_TONES, synth_tone

SR = 48000


def band_energy(x, rate, lo, hi):
    spec = np.abs(np.fft.rfft(x)) ** 2
    f = np.fft.rfftfreq(len(x), 1 / rate)
    return spec[(f >= lo) & (f <= hi)].sum()


def test_marker_tones_notched_voice_kept():
    from agitalkie.tones import all_tone_freqs
    t = np.arange(SR) / SR
    voice = 0.2 * np.sin(2 * np.pi * 300 * t) + 0.05 * np.sin(2 * np.pi * 3100 * t)
    mixed = voice.astype(np.float32)
    for pair in DEFAULT_TONES.values():
        mixed = mixed + synth_tone(pair, 1.0, amp=0.2)
    out = clean_speech(mixed, SR, notch_freqs=all_tone_freqs(DEFAULT_TONES))
    assert len(out) == 16000
    voice_e = band_energy(out, 16000, 250, 350)
    for f0 in all_tone_freqs(DEFAULT_TONES):
        assert band_energy(out, 16000, f0 - 30, f0 + 30) < 1e-6 * voice_e
    assert band_energy(out, 16000, 3050, 3150) > 1e-3 * voice_e  # speech between the notches survives


def test_wav_roundtrip():
    data = to_wav_bytes(np.zeros(1600, np.float32), 16000)
    with wave.open(io.BytesIO(data)) as w:
        assert (w.getframerate(), w.getnchannels(), w.getnframes()) == (16000, 1, 1600)
