"""Speech-to-text engines: Groq (default), Deepgram, local faster-whisper.

API keys come from environment variables only (GROQ_API_KEY, DEEPGRAM_API_KEY).
"""
from __future__ import annotations

import os
import pathlib
import threading
from typing import Callable

import httpx
import numpy as np

from .audio_utils import to_wav_bytes

Transcriber = Callable[[np.ndarray, int], str]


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


MODELS = pathlib.Path("~/.agitalkie/models").expanduser()


def _model_folder(name: str) -> str:
    """The model's folder on this PC; downloads it the first time. A folder path works as a name too.

    Once it's here nothing goes online: given a bare name, faster-whisper asks Hugging Face on every load."""
    if pathlib.Path(name).expanduser().is_dir():
        return str(pathlib.Path(name).expanduser())
    folder = MODELS / name.replace("/", "--")
    if not folder.is_dir():
        from faster_whisper import download_model
        part = folder.with_name(folder.name + ".part")  # a broken download never looks like a finished one
        part.mkdir(parents=True, exist_ok=True)
        download_model(name, output_dir=str(part))
        part.rename(folder)
    return str(folder)


def _find_nvidia_libraries() -> None:
    """Put pip's NVIDIA libraries (nvidia-cublas-cu12) on PATH, where CTranslate2 looks for them."""
    import importlib.util
    spec = importlib.util.find_spec("nvidia")
    for base in (spec.submodule_search_locations or []) if spec else []:
        for folder in pathlib.Path(base).glob("*/bin"):
            if str(folder) not in os.environ.get("PATH", "").split(os.pathsep):
                os.environ["PATH"] = str(folder) + os.pathsep + os.environ.get("PATH", "")


class LocalWhisper:
    """Whisper on this PC (faster-whisper). Nothing you say leaves the computer.

    The model loads once, on load() or the first clip. If loading fails, the next clip tries again."""

    def __init__(self, cfg: dict):
        self.name = cfg.get("model", "large-v3-turbo")
        self.device = cfg.get("device", "auto")        # auto | cuda | cpu
        self.compute_type = cfg.get("compute_type", "auto")
        self.prompt = cfg.get("prompt", "") or None
        self.language = cfg.get("language", "en")
        self.no_speech_max = float(cfg.get("no_speech_max", 0.5))
        self.logprob_min = float(cfg.get("logprob_min", -1.0))
        self.running_on = ""
        self._model = None
        self._lock = threading.Lock()

    def load(self):
        with self._lock:
            if self._model is None:
                self._model = self._load()
            return self._model

    def _load(self):
        try:
            import ctranslate2
            import faster_whisper  # noqa: F401
        except ImportError as e:
            raise STTError("The local engine isn't installed: pip install -r requirements-local.txt") from e
        _find_nvidia_libraries()
        try:
            folder = _model_folder(self.name)
        except Exception as e:
            raise STTError(f"Couldn't get the local model {self.name!r}: {e}") from e
        gpu_error = None
        if self.device == "cuda" or (self.device == "auto" and ctranslate2.get_cuda_device_count() > 0):
            try:
                return self._start(folder, "cuda", "int8_float16")
            except Exception as e:  # e.g. cuBLAS missing, or not enough graphics memory
                if self.device == "cuda":
                    raise STTError(f"The local model can't use the graphics card: {e}") from e
                gpu_error = e
        try:
            model = self._start(folder, "cpu", "int8")
        except Exception as e:
            raise STTError(f"Couldn't start the local model: {e}") from e
        if gpu_error:
            self.running_on += f" (slower: the graphics card didn't work: {gpu_error})"
        return model

    def _start(self, folder: str, device: str, compute_type: str):
        from faster_whisper import WhisperModel
        if self.compute_type != "auto":
            compute_type = self.compute_type
        model = WhisperModel(folder, device=device, compute_type=compute_type)
        # A missing cuBLAS only shows when the model first runs, so run it now (this also warms it up).
        list(model.transcribe(np.zeros(16000, np.float32), language=self.language)[0])
        self.running_on = device
        return model

    def __call__(self, samples, sample_rate) -> str:
        if sample_rate != 16000:
            raise STTError(f"The local engine expects 16 kHz audio, not {sample_rate} Hz")
        segments, _ = self.load().transcribe(samples, language=self.language, initial_prompt=self.prompt,
                                             vad_filter=True)
        return keep_speech([{"text": s.text, "no_speech_prob": s.no_speech_prob, "avg_logprob": s.avg_logprob}
                            for s in segments], self.no_speech_max, self.logprob_min)


def load_now(transcribe: Transcriber) -> str:
    """Load a local model ahead of the first clip. Returns where it runs, or "" for a cloud engine."""
    if isinstance(transcribe, LocalWhisper):
        transcribe.load()
        return transcribe.running_on
    return ""


def make_transcriber(stt_cfg: dict) -> Transcriber:
    engine = stt_cfg.get("engine", "groq")
    shared = {k: v for k, v in stt_cfg.items() if not isinstance(v, dict)}
    sub = {**shared, **stt_cfg.get(engine, {})}
    if engine == "groq":
        return groq_transcriber(sub)
    if engine == "deepgram":
        return deepgram_transcriber(sub)
    if engine == "local":
        return LocalWhisper(sub)
    raise STTError(f"Unknown stt engine {engine!r} (use groq, deepgram or local)")
