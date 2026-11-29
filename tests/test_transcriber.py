import os
import subprocess
import sys
import types
import wave

import pytest

from conftest import FFMPEG, needs_ffmpeg
from utils import transcribe_cli


class FakeModel:
    def __init__(self, name, device, compute_type):
        self.device = device

    def transcribe(self, audio, language=None, word_timestamps=False):
        word = types.SimpleNamespace(start=0.0, end=0.5, word=" hi")
        segment = types.SimpleNamespace(start=0.0, end=0.5, words=[word])
        return iter([segment]), types.SimpleNamespace(duration=0.5)


@pytest.fixture
def fake_whisper(monkeypatch):
    module = types.ModuleType("faster_whisper")
    module.WhisperModel = FakeModel
    monkeypatch.setitem(sys.modules, "faster_whisper", module)
    return module


def test_cuda_failure_falls_back_to_cpu(monkeypatch, fake_whisper):
    def broken(model_name):
        raise RuntimeError("Library cublas64_12.dll is not found or cannot be loaded")
    monkeypatch.setattr(transcribe_cli, "probe_cuda", broken)
    model, device = transcribe_cli.load_model("tiny", "auto")
    assert device == "cpu" and model.device == "cpu"


def test_cpu_setting_never_touches_cuda(monkeypatch, fake_whisper):
    monkeypatch.setattr(transcribe_cli, "probe_cuda", lambda name: pytest.fail("CUDA probed"))
    assert transcribe_cli.load_model("tiny", "cpu")[1] == "cpu"


def test_failure_mid_file_on_gpu_is_redone_on_cpu(monkeypatch, fake_whisper, tmp_path, capsys):
    class FlakyGpuModel(FakeModel):
        def transcribe(self, *a, **k):
            raise RuntimeError("CUDA out of memory")
    monkeypatch.setattr(transcribe_cli, "probe_cuda", lambda name: FlakyGpuModel(name, "cuda", "float16"))
    srt = tmp_path / "out.srt"
    code = transcribe_cli.main(["--transcribe-worker", "--audio", str(tmp_path / "a.mp3"), "--srt", str(srt),
                                "--model", "tiny"])
    assert code == 0
    assert "hi" in srt.read_text(encoding="utf-8")
    assert "DEVICE cpu" in capsys.readouterr().err


def test_read_wav_samples(tmp_path):
    path = tmp_path / "a.wav"
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(16000)
        handle.writeframes((b"\x00\x40") * 1600)
    samples = transcribe_cli.read_wav_samples(str(path))
    assert samples.shape == (1600,) and abs(float(samples[0]) - 0.5) < 1e-6


@pytest.mark.skipif(not os.environ.get("REELSMAKER_WHISPER_TEST"),
                    reason="downloads the tiny model; set REELSMAKER_WHISPER_TEST=1")
def test_real_tiny_model(tmp_path):
    import numpy
    path = tmp_path / "silence.wav"
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(16000)
        handle.writeframes(numpy.zeros(16000, dtype=numpy.int16).tobytes())
    code = transcribe_cli.main(["--transcribe-worker", "--audio", str(path), "--srt", str(tmp_path / "s.srt"),
                                "--model", "tiny", "--language", "en"])
    assert code == 0


@needs_ffmpeg
def test_pyav_still_decodes_for_faster_whisper(tmp_path):
    # The fallback for audio I cannot read as plain WAV; PyAV 19 broke it.
    path = str(tmp_path / "tone.m4a")
    subprocess.run([FFMPEG, "-v", "error", "-f", "lavfi", "-i", "sine=duration=1", path], check=True)
    # In its own process: ctranslate2 and Qt do not share one well.
    code = "import sys; from faster_whisper.audio import decode_audio; print(len(decode_audio(sys.argv[1])))"
    out = subprocess.run([sys.executable, "-c", code, path], capture_output=True, text=True, check=True).stdout
    assert 15000 < int(out) < 18000
