"""The local engine's own logic, with a stand-in for faster-whisper: no model, graphics card or network needed."""
import sys
import types

import numpy as np
import pytest

from agitalkie import stt

CLIP = np.zeros(16000, np.float32)


def seg(text, no_speech=0.0, logprob=-0.2):
    return types.SimpleNamespace(text=text, no_speech_prob=no_speech, avg_logprob=logprob)


@pytest.fixture
def fake(monkeypatch, tmp_path):
    """A fake faster-whisper. state: what it hears, whether there's a card, whether the card works, what was started."""
    st = types.SimpleNamespace(hears=[], gpus=1, gpu_works=True, started=[], downloads=[])

    class Model:
        def __init__(self, folder, device, compute_type):
            self.device = device
            st.started.append((device, compute_type))

        def transcribe(self, samples, **kw):
            if self.device == "cuda" and not st.gpu_works:
                raise RuntimeError("Library cublas64_12.dll is not found or cannot be loaded")
            return iter(st.hears), None

    def download_model(name, output_dir):
        st.downloads.append(name)

    monkeypatch.setitem(sys.modules, "faster_whisper",
                        types.SimpleNamespace(WhisperModel=Model, download_model=download_model))
    monkeypatch.setitem(sys.modules, "ctranslate2", types.SimpleNamespace(get_cuda_device_count=lambda: st.gpus))
    monkeypatch.setattr(stt, "MODELS", tmp_path)
    return st


def local(**cfg):
    return stt.make_transcriber({"engine": "local", "local": cfg})


def test_invented_captions_are_dropped_like_groqs(fake):
    fake.hears = [seg(" BELL RINGS"), seg(" Send it."), seg(" [Music]"), seg(" Tch, tch.", no_speech=0.9, logprob=-1.5)]
    assert local()(CLIP, 16000) == "Send it."


def test_uses_the_card_when_there_is_one_and_loads_once(fake):
    t = local()
    t(CLIP, 16000), t(CLIP, 16000)
    assert fake.started == [("cuda", "int8_float16")]
    assert stt.load_now(t) == "cuda"


def test_auto_falls_back_to_the_processor_and_says_why(fake):
    fake.gpu_works = False
    assert "cublas" in stt.load_now(local())
    assert fake.started == [("cuda", "int8_float16"), ("cpu", "int8")]


def test_no_card_means_processor(fake):
    fake.gpus = 0
    assert stt.load_now(local()) == "cpu"


def test_asking_for_the_card_reports_the_failure_and_tries_again_next_time(fake):
    fake.gpu_works = False
    t = local(device="cuda")
    with pytest.raises(stt.STTError, match="graphics card"):
        t(CLIP, 16000)
    fake.gpu_works = True
    assert t(CLIP, 16000) == ""


def test_model_downloads_once(fake):
    stt.load_now(local()), stt.load_now(local())
    assert fake.downloads == ["large-v3-turbo"]


def test_a_broken_download_is_not_taken_for_a_model(fake, monkeypatch):
    def broken(name, output_dir):
        raise OSError("connection lost")
    monkeypatch.setattr(sys.modules["faster_whisper"], "download_model", broken)
    for _ in range(2):
        with pytest.raises(stt.STTError, match="connection lost"):
            stt.load_now(local())


def test_cloud_engines_have_nothing_to_load():
    assert stt.load_now(stt.make_transcriber({"engine": "groq"})) == ""


def test_not_installed_says_what_to_install(monkeypatch):
    monkeypatch.setitem(sys.modules, "ctranslate2", None)
    with pytest.raises(stt.STTError, match="requirements-local.txt"):
        stt.load_now(local())
