"""Turn a recorded line-in clip into clean 16 kHz mono speech for speech-to-text."""
from __future__ import annotations

import io
import wave

import numpy as np


def clean_speech(samples: np.ndarray, sample_rate: int, cutoff_hz: float = 7500.0, out_rate: int = 16000,
                 notch_freqs: list[float] = (), notch_width_hz: float = 60.0) -> np.ndarray:
    """Notch out the marker tones, remove everything above `cutoff_hz`, and resample to `out_rate`."""
    x = samples.astype(np.float64)
    if len(x) == 0:
        return x.astype(np.float32)
    x = x - np.mean(x)
    n_out = int(round(len(x) * out_rate / sample_rate))
    spec = np.fft.rfft(x)
    freqs = np.fft.rfftfreq(len(x), 1 / sample_rate)
    spec[freqs > min(cutoff_hz, out_rate / 2)] = 0
    for f0 in notch_freqs:  # a few 120 Hz-wide holes in speech are inaudible to the recogniser
        spec[np.abs(freqs - f0) <= notch_width_hz] = 0
    # Band-limited FFT resample: keep the low bins, inverse at the new length.
    n_bins_out = n_out // 2 + 1
    spec_out = np.zeros(n_bins_out, dtype=complex)
    keep = min(n_bins_out, len(spec))
    spec_out[:keep] = spec[:keep]
    y = np.fft.irfft(spec_out, n_out) * (n_out / len(x))
    peak = np.max(np.abs(y)) if len(y) else 0.0
    if peak > 1e-6:
        y = y * min(0.9 / peak, 20.0)  # normalise; the line out may be turned well down
    return y.astype(np.float32)


def to_wav_bytes(samples: np.ndarray, sample_rate: int) -> bytes:
    pcm = (np.clip(samples, -1.0, 1.0) * 32767).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(pcm.tobytes())
    return buf.getvalue()


def voiced_seconds(samples: np.ndarray, sample_rate: int, floor_dbfs: float = -45.0, frame_s: float = 0.03) -> float:
    """How long the clip has sound in the voice range (250-3500 Hz) above `floor_dbfs`.

    Run it on clean_speech() output: with the marker tones notched out, a squeeze with nothing said
    measures ~0 s (lever clicks are too short), while speech measures most of its length."""
    n = int(sample_rate * frame_s)
    frames = len(samples) // n
    if frames == 0:
        return 0.0
    x = samples[: frames * n].astype(np.float64).reshape(frames, n) * np.hanning(n)
    spec = np.abs(np.fft.rfft(x, axis=1)) * 2 / n
    f = np.fft.rfftfreq(n, 1 / sample_rate)
    band = (f >= 250) & (f <= 3500)
    level = 20 * np.log10(np.sqrt(np.sum(spec[:, band] ** 2, axis=1)) + 1e-12)
    return float(np.sum(level > floor_dbfs) * frame_s)


def rms_dbfs(samples: np.ndarray) -> float:
    if len(samples) == 0:
        return -120.0
    r = float(np.sqrt(np.mean(samples.astype(np.float64) ** 2)))
    return 20 * np.log10(max(r, 1e-6))
