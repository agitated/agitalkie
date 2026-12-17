"""Push-to-talk state machine. No audio devices, network or UI in here, so it can be tested.

press   -> start recording, and note where the text should go (composer.capture)
release -> transcribe in the background, deliver the text (Claude's box or a window; send if auto_send)
cancel  -> while recording (shake, or the white button): throw the recording away
           otherwise (white button): undo, i.e. drop a transcription still in flight, else remove the
           last dictation (composer.undo)
play    -> send what's in the box (waits for a transcription still in flight)
"""
from __future__ import annotations

import threading
from dataclasses import dataclass
from enum import Enum
from typing import Callable, Protocol

import numpy as np

from .audio_utils import clean_speech, rms_dbfs, voiced_seconds


class State(str, Enum):
    IDLE = "idle"
    RECORDING = "recording"
    TRANSCRIBING = "transcribing"
    ERROR = "error"


class Composer(Protocol):
    def insert(self, text: str) -> None: ...
    def send(self) -> None: ...
    def undo(self) -> str: ...   # remove the last dictation; returns its text


@dataclass
class Settings:
    sample_rate: int = 48000
    auto_send: bool = False
    max_record_s: float = 120.0
    min_record_s: float = 0.3
    silence_dbfs: float = -55.0       # clips quieter than this are treated as "nothing said"
    stt_rate: int = 16000
    notch_freqs: tuple[float, ...] = ()   # marker tone frequencies, removed before speech-to-text
    min_voiced_s: float = 0.2         # less voice-range sound than this: nothing was said (don't let Whisper guess)


class Controller:
    def __init__(self, settings: Settings, transcribe: Callable[[np.ndarray, int], str], composer: Composer,
                 on_state: Callable[[State], None] = lambda s: None,
                 on_feedback: Callable[[str], None] = lambda kind: None,
                 on_undelivered: Callable[[str, str], None] = lambda text, why: None,
                 on_result: Callable[[np.ndarray, int, str | None, str | None], None] = lambda a, r, t, e: None,
                 log: Callable[[str], None] = print,
                 run_async: Callable[[Callable[[], None]], None] | None = None):
        self.s = settings
        self.transcribe = transcribe
        self.composer = composer
        self.on_state, self.on_feedback, self.on_undelivered, self.log = on_state, on_feedback, on_undelivered, log
        self.on_result = on_result   # every clip sent to speech-to-text: (audio, rate, text, error) for history
        self.run_async = run_async or (lambda fn: threading.Thread(target=fn, daemon=True).start())
        self.state = State.IDLE
        self._chunks: list[np.ndarray] = []
        self._recorded = 0
        self._where = None           # composer.capture() at the squeeze
        self._lock = threading.RLock()
        self._send_after_transcribe = False
        self._drop_pending = False   # shaken while transcribing: discard the text when it arrives
        self._jobs = 0

    def _set(self, st: State) -> None:
        self.state = st
        self.on_state(st)

    # -- audio --------------------------------------------------------------
    def audio(self, samples: np.ndarray) -> None:
        with self._lock:
            if self.state != State.RECORDING:
                return
            self._chunks.append(samples.copy())
            self._recorded += len(samples)
            if self._recorded > self.s.max_record_s * self.s.sample_rate:
                self.log("Recording hit the time limit; transcribing what was captured.")
                self._finish_locked()

    # -- events -------------------------------------------------------------
    def event(self, name: str) -> None:
        handler = {"press": self._press, "release": self._release, "cancel": self._cancel, "play": self._play}.get(name)
        if handler:
            handler()

    def _press(self) -> None:
        with self._lock:
            if self.state == State.RECORDING:
                return
            self._chunks, self._recorded = [], 0
            self._set(State.RECORDING)
        capture = getattr(self.composer, "capture", None)
        try:
            self._where = capture() if capture else None
        except Exception:
            self._where = None
        self.on_feedback("start")
        self.log("● recording")

    def _cancel(self) -> None:
        with self._lock:
            if self.state == State.RECORDING:
                self._chunks, self._recorded = [], 0
                self._set(State.IDLE)
                discard = "recording"
            else:
                discard = None  # the white button with the lever up: undo
        if discard:
            self.on_feedback("cancel")
            self.log(f"✕ {discard} discarded")
            return
        self._undo_or_drop()

    def _undo_or_drop(self) -> None:
        with self._lock:
            if self._jobs > 0:  # the text isn't in yet: drop it when it arrives
                self._drop_pending = True
                self._send_after_transcribe = False
                drop = True
            else:
                drop = False
        if drop:
            self.on_feedback("cancel")
            self.log("✕ transcription discarded")
        else:
            self.run_async(self._undo)

    def _undo(self) -> None:
        undo = getattr(self.composer, "undo", None)
        if undo is None:
            return
        try:
            text = undo()
        except Exception as e:
            self.log(f"! couldn't remove the last dictation: {e}")
            self.on_feedback("error")
            return
        self.on_feedback("cancel")
        self.log(f"↶ removed: {text}")

    def _release(self) -> None:
        with self._lock:
            if self.state != State.RECORDING:
                return
            self._finish_locked()

    def _finish_locked(self) -> None:
        clip = np.concatenate(self._chunks) if self._chunks else np.zeros(0, np.float32)
        self._chunks, self._recorded = [], 0
        where = self._where
        self._jobs += 1
        self._set(State.TRANSCRIBING)
        self.on_feedback("stop")
        self.run_async(lambda: self._transcribe_and_deliver(clip, where))

    def _play(self) -> None:
        with self._lock:
            if self.state == State.RECORDING:
                return  # grey button while talking: ignore
            if self._jobs > 0:
                self._send_after_transcribe = True
                self.log("↗ send queued until transcription finishes")
                return
        self._do_send()

    # -- workers ------------------------------------------------------------
    def _transcribe_and_deliver(self, clip: np.ndarray, where=None) -> None:
        text = ""
        try:
            dur = len(clip) / self.s.sample_rate
            if dur < self.s.min_record_s:
                self.log(f"(too short: {dur:.2f}s, ignored)")
                return
            speech = clean_speech(clip, self.s.sample_rate, out_rate=self.s.stt_rate, notch_freqs=self.s.notch_freqs)
            level = rms_dbfs(clip)
            if level < self.s.silence_dbfs:
                self.log(f"(silent clip at {level:.0f} dBFS, ignored. Is the mic's volume knob up?)")
                return
            voiced = voiced_seconds(speech, self.s.stt_rate)
            if voiced < self.s.min_voiced_s:
                self.log(f"(no speech heard in {dur:.1f} s, ignored)")
                return
            try:
                text = self.transcribe(speech, self.s.stt_rate).strip()
            except Exception as e:
                self.log(f"! speech-to-text failed: {e} (kept under Recent dictations to try again)")
                self._record(speech, None, str(e))
                self.on_feedback("error")
                self._set_error_then_idle()
                return
            self._record(speech, text or None, None)
            if not text:
                self.log("(no words recognised)")
                return
            with self._lock:
                if self._drop_pending:
                    self.log(f"✕ dropped: {text}")
                    text = ""
                    return
            self.log(f"→ {text}")
            try:
                if where is None:
                    self.composer.insert(text)
                else:
                    self.composer.insert(text, where)
            except Exception as e:
                self.log(f"! couldn't deliver the text: {e} (copied to clipboard and logged)")
                self.on_undelivered(text, str(e))
                self.on_feedback("error")
                self._set_error_then_idle()
                return
            if self.s.auto_send:
                with self._lock:
                    self._send_after_transcribe = True
        finally:
            with self._lock:
                self._jobs -= 1
                done = self._jobs == 0
                want_send = done and self._send_after_transcribe
                if done:
                    self._send_after_transcribe = False
                    self._drop_pending = False
                if done and self.state == State.TRANSCRIBING:
                    self._set(State.IDLE)
            if want_send and text:
                self._do_send()

    def _record(self, speech: np.ndarray, text: str | None, error: str | None) -> None:
        try:
            self.on_result(speech, self.s.stt_rate, text, error)
        except Exception as e:  # history is a convenience: never let it break delivery
            self.log(f"! couldn't save to Recent dictations: {e}")

    def _do_send(self) -> None:
        try:
            self.composer.send()
            self.on_feedback("sent")
            self.log("✓ sent")
        except Exception as e:
            self.log(f"! send failed: {e}")
            self.on_feedback("error")

    def _set_error_then_idle(self) -> None:
        with self._lock:
            if self.state != State.RECORDING:
                self._set(State.ERROR)
        t = threading.Timer(2.0, self._clear_error)
        t.daemon = True
        t.start()

    def _clear_error(self) -> None:
        with self._lock:
            if self.state == State.ERROR:
                self._set(State.IDLE)
