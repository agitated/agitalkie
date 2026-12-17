"""Recent dictations: the last few transcripts, and the recordings they came from.

Kept in ~/.agitalkie/recent/ (index.json + one WAV per recording) so a dictation that went to the wrong
place, or never got transcribed (network down), can be copied or transcribed again from the tray menu.
"""
from __future__ import annotations

import datetime as _dt
import io
import json
import pathlib
import threading
import wave
from dataclasses import asdict, dataclass

import numpy as np

from .audio_utils import to_wav_bytes


@dataclass
class Entry:
    id: str
    when: str               # local time, "HH:MM"
    text: str | None        # None: speech-to-text failed (or heard no words)
    error: str | None
    wav: str                # file name inside the history folder

    def label(self, width: int = 48) -> str:
        if self.text:
            t = " ".join(self.text.split())
            return f"{self.when}  {t if len(t) <= width else t[:width - 1] + '…'}"
        return f"{self.when}  (not transcribed: click to try again)"


class History:
    def __init__(self, folder: pathlib.Path, keep: int = 10):
        self.folder, self.keep = pathlib.Path(folder), keep
        self._lock = threading.Lock()
        self.entries: list[Entry] = []  # newest first
        try:
            raw = json.loads((self.folder / "index.json").read_text(encoding="utf-8"))
            self.entries = [Entry(**e) for e in raw][:keep]
        except (OSError, ValueError, TypeError):
            pass

    def add(self, audio: np.ndarray, rate: int, text: str | None, error: str | None) -> Entry | None:
        if self.keep <= 0:
            return None
        now = _dt.datetime.now()
        with self._lock:
            # Windows' clock ticks every ~15 ms, so two quick recordings can share a timestamp: make it unique.
            stem, n, taken = now.strftime("%Y%m%d-%H%M%S-%f"), 0, {x.id for x in self.entries}
            while (f"{stem}-{n}" if n else stem) in taken:
                n += 1
            eid = f"{stem}-{n}" if n else stem
            e = Entry(id=eid, when=now.strftime("%H:%M"), text=text, error=error, wav=f"{eid}.wav")
            self.folder.mkdir(parents=True, exist_ok=True)
            (self.folder / e.wav).write_bytes(to_wav_bytes(audio, rate))
            self.entries.insert(0, e)
            for old in self.entries[self.keep:]:
                (self.folder / old.wav).unlink(missing_ok=True)
            del self.entries[self.keep:]
            self._save()
        return e

    def audio(self, e: Entry) -> tuple[np.ndarray, int]:
        with wave.open(io.BytesIO((self.folder / e.wav).read_bytes())) as w:
            rate = w.getframerate()
            x = np.frombuffer(w.readframes(w.getnframes()), "<i2").astype(np.float32) / 32767
        return x, rate

    def set_text(self, e: Entry, text: str | None, error: str | None) -> None:
        with self._lock:
            e.text, e.error = text, error
            self._save()

    def clear(self) -> None:
        with self._lock:
            for e in self.entries:
                (self.folder / e.wav).unlink(missing_ok=True)
            self.entries = []
            self._save()

    def _save(self) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        (self.folder / "index.json").write_text(json.dumps([asdict(e) for e in self.entries], indent=1),
                                                encoding="utf-8")
