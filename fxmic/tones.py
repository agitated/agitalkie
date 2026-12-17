"""Detect the EP-2350 marker tones (dual tones) in an audio stream.

fx-mic-claude used 12-18.5 kHz tones. This EP-2350's audio path only carries up to about 7 kHz
(higher tones fold down and get filtered: measured 2026-12-16), so the markers here sit in 4-6.8 kHz,
eight frequencies 400 Hz apart, two per event, no frequency shared:

  press   4.0 + 5.6 kHz   (orange lever squeezed)
  release 4.4 + 6.0 kHz   (orange lever let go)
  cancel  4.8 + 6.4 kHz   (shake while squeezed)
  play    5.2 + 6.8 kHz   (grey button)

The pair is judged against energy above `band_low_hz`, so talking (mostly below 3 kHz) doesn't hide a marker.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

DEFAULT_TONES: dict[str, tuple[float, float]] = {
    "press": (4000.0, 5600.0),
    "release": (4400.0, 6000.0),
    "cancel": (4800.0, 6400.0),
    "play": (5200.0, 6800.0),
}


def tone_basis(freqs: list[float], n: int, sample_rate: int) -> np.ndarray:
    """Complex correlation rows at each exact frequency (a Goertzel without bin rounding)."""
    t = np.arange(n) / sample_rate
    return np.exp(-2j * np.pi * np.outer(np.asarray(freqs, dtype=float), t))


def bin_amplitudes(block: np.ndarray, basis: np.ndarray) -> np.ndarray:
    """Estimated sinusoid amplitude (0..1 full scale) at each basis frequency."""
    return 2.0 * np.abs(basis @ block) / len(block)


def all_tone_freqs(tones: dict[str, tuple[float, float]]) -> list[float]:
    return [f for pair in tones.values() for f in pair]


@dataclass
class ToneDetector:
    sample_rate: int = 48000
    block_size: int = 480              # 10 ms at 48 kHz: 100 Hz resolution for tones 400 Hz apart
    min_blocks: int = 3                # tone must last this many consecutive blocks (markers are 120 ms)
    min_amplitude: float = 0.003       # each tone of the pair must reach this level
    min_fraction: float = 0.5          # pair must carry this share of the energy above band_low_hz
    max_imbalance_db: float = 12.0     # the two tones must be within this of each other
    refractory_s: float = 0.25         # ignore the same event again for this long
    band_low_hz: float = 3000.0
    tones: dict[str, tuple[float, float]] = field(default_factory=lambda: dict(DEFAULT_TONES))

    def __post_init__(self) -> None:
        self._buf = np.zeros(0, dtype=np.float32)
        self._run: dict[str, int] = {name: 0 for name in self.tones}
        self._last_fire: dict[str, float] = {name: -1e9 for name in self.tones}
        self._t = 0.0  # seconds of audio consumed
        self.last_levels: dict[str, tuple[float, float, float]] = {}
        self._names = list(self.tones)
        self._basis = tone_basis(all_tone_freqs(self.tones), self.block_size, self.sample_rate)
        freqs = np.fft.rfftfreq(self.block_size, 1 / self.sample_rate)
        self._band = (freqs >= self.band_low_hz) & (freqs < self.sample_rate / 2)

    def analyse_block(self, block: np.ndarray) -> str | None:
        """Return the tone name that dominates this block, or None."""
        block = block.astype(np.float64)
        n = len(block)
        spec = np.fft.rfft(block)
        band_energy = 2.0 * float(np.sum(np.abs(spec[self._band]) ** 2)) / (n * n)  # Parseval, one-sided
        if band_energy <= 1e-12:
            return None
        amps = bin_amplitudes(block, self._basis)
        best, best_frac = None, 0.0
        for i, name in enumerate(self._names):
            a1, a2 = float(amps[2 * i]), float(amps[2 * i + 1])
            frac = (a1 * a1 / 2 + a2 * a2 / 2) / band_energy
            self.last_levels[name] = (a1, a2, frac)
            if min(a1, a2) < self.min_amplitude or frac < self.min_fraction:
                continue
            if 20 * np.log10(max(a1, a2) / max(min(a1, a2), 1e-9)) > self.max_imbalance_db:
                continue
            if frac > best_frac:
                best, best_frac = name, frac
        return best

    def feed(self, samples: np.ndarray) -> list[tuple[str, float]]:
        """Feed mono float samples; return [(event, time_s)] for tones that just fired."""
        events: list[tuple[str, float]] = []
        self._buf = np.concatenate([self._buf, samples.astype(np.float32)])
        bs = self.block_size
        while len(self._buf) >= bs:
            block, self._buf = self._buf[:bs], self._buf[bs:]
            hit = self.analyse_block(block)
            self._t += bs / self.sample_rate
            for name in self.tones:
                if name == hit:
                    self._run[name] += 1
                    if self._run[name] == self.min_blocks and self._t - self._last_fire[name] >= self.refractory_s:
                        self._last_fire[name] = self._t
                        events.append((name, self._t))
                else:
                    self._run[name] = 0
        return events


def synth_tone(pair: tuple[float, float], seconds: float, sample_rate: int = 48000, amp: float = 0.1) -> np.ndarray:
    t = np.arange(int(seconds * sample_rate)) / sample_rate
    return (amp * (np.sin(2 * np.pi * pair[0] * t) + np.sin(2 * np.pi * pair[1] * t))).astype(np.float32)
