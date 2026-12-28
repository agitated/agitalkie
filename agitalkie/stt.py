"""Speech-to-text engines: Groq (default), Deepgram, local faster-whisper.

API keys come from environment variables only (GROQ_API_KEY, DEEPGRAM_API_KEY).
"""
from __future__ import annotations

import os
from typing import Callable

import httpx

from .audio_utils import to_wav_bytes

Transcriber = Callable[["np.ndarray", int], str]  # noqa: F821


class STTError(RuntimeError):
    pass


def _key(var: str) -> str:
    from .keys import get_key
    key = get_key(var)
    if not key:
        raise STTError(f"{var} is not set. Add it in AGI Talkie Settings (API keys).")
    return key


def _is_caption(text: str) -> bool:
    """Whisper writes sounds it hears as captions: "BELL RINGS", "[Music]", "(clicking)"."""
    t = text.strip()
    if not t:
        return True
    if t[0] in "[(*♪" and t[-1] in "])*♪":
        return True
    if not any(c.isalnum() for c in t):
        return True  # "." or "..." from a clip of noise ("3" is speech: Whisper writes spoken numbers as digits)
    letters = [c for c in t if c.isalpha()]
    return len(letters) >= 4 and not any(c.islower() for c in letters)


def keep_speech(segments: list[dict], no_speech_max: float = 0.5, logprob_min: float = -1.0) -> str:
    """Join Whisper segments, leaving out the ones that are really noise (lever clicks, marker tones).

    A segment goes if Whisper thinks it probably isn't speech and wasn't confident about the words,
    or if it's a sound caption."""
    kept = []
    for s in segments:
        text = (s.get("text") or "").strip()
        noise = (s.get("no_speech_prob", 0.0) > no_speech_max and s.get("avg_logprob", 0.0) < logprob_min)
        if text and not noise and not _is_caption(text):
            kept.append(text)
    return " ".join(kept).strip()


def groq_transcriber(cfg: dict) -> Transcriber:
    model = cfg.get("model", "whisper-large-v3-turbo")
    prompt = cfg.get("prompt", "")
    language = cfg.get("language", "en")
    timeout = float(cfg.get("timeout_s", 20))
    no_speech_max = float(cfg.get("no_speech_max", 0.5))
    logprob_min = float(cfg.get("logprob_min", -1.0))

    def transcribe(samples, sample_rate) -> str:
        files = {"file": ("clip.wav", to_wav_bytes(samples, sample_rate), "audio/wav")}
        data = {"model": model, "language": language, "temperature": "0", "response_format": "verbose_json"}
        if prompt:
            data["prompt"] = prompt
        r = httpx.post(
            "https://api.groq.com/openai/v1/audio/transcriptions",
            headers={"Authorization": f"Bearer {_key('GROQ_API_KEY')}"},
            data=data, files=files, timeout=timeout,
        )
        if r.status_code != 200:
            raise STTError(f"Groq HTTP {r.status_code}: {r.text[:300]}")
        body = r.json()
        if not body.get("segments"):
            return "" if _is_caption(body.get("text") or "") else (body.get("text") or "").strip()
        return keep_speech(body["segments"], no_speech_max, logprob_min)

    return transcribe


def deepgram_transcriber(cfg: dict) -> Transcriber:
    model = cfg.get("model", "nova-3")
    language = cfg.get("language", "en")
    keyterms = list(cfg.get("keyterms", []))
    timeout = float(cfg.get("timeout_s", 20))

    def transcribe(samples, sample_rate) -> str:
        # Repeat keyterm once per term; Deepgram silently ignores comma lists.
        params = [("model", model), ("language", language), ("smart_format", "true")]
        params += [("keyterm", t) for t in keyterms]
        r = httpx.post(
            "https://api.deepgram.com/v1/listen",
            params=params,
            headers={"Authorization": f"Token {_key('DEEPGRAM_API_KEY')}", "Content-Type": "audio/wav"},
            content=to_wav_bytes(samples, sample_rate), timeout=timeout,
        )
        if r.status_code != 200:
            raise STTError(f"Deepgram HTTP {r.status_code}: {r.text[:300]}")
        alts = r.json()["results"]["channels"][0]["alternatives"]
        return (alts[0].get("transcript") if alts else "").strip()

    return transcribe


def local_transcriber(cfg: dict) -> Transcriber:
    try:
        from faster_whisper import WhisperModel  # optional: pip install faster-whisper
    except ImportError as e:
        raise STTError("Local engine needs faster-whisper: pip install faster-whisper") from e
    model = WhisperModel(cfg.get("model", "small.en"), device=cfg.get("device", "auto"),
                         compute_type=cfg.get("compute_type", "default"))
    prompt = cfg.get("prompt", "") or None
    language = cfg.get("language", "en")

    def transcribe(samples, sample_rate) -> str:
        assert sample_rate == 16000, "faster-whisper expects 16 kHz"
        segments, _ = model.transcribe(samples, language=language, initial_prompt=prompt, vad_filter=True)
        return " ".join(s.text.strip() for s in segments).strip()

    return transcribe


def make_transcriber(stt_cfg: dict) -> Transcriber:
    engine = stt_cfg.get("engine", "groq")
    shared = {k: v for k, v in stt_cfg.items() if not isinstance(v, dict)}
    sub = {**shared, **stt_cfg.get(engine, {})}
    if engine == "groq":
        return groq_transcriber(sub)
    if engine == "deepgram":
        return deepgram_transcriber(sub)
    if engine == "local":
        return local_transcriber(sub)
    raise STTError(f"Unknown stt engine {engine!r} (use groq, deepgram or local)")
