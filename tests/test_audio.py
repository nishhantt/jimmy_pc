from __future__ import annotations

import numpy as np

from jimmy.services import audio


class _FakeConfig:
    def get(self, key: str, default=None):
        return default


class _FakeClock:
    """Monotonic-ish clock that advances on every read, so the loop terminates."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        self.now += 0.02
        return self.now


class _FakeStream:
    """Quiet for the noise-calibration window, then loud speech-like input."""

    def __init__(self, *args, **kwargs) -> None:
        self.reads = 0

    def __enter__(self) -> "_FakeStream":
        return self

    def __exit__(self, *exc) -> bool:
        return False

    def read(self, frames: int):
        self.reads += 1
        amplitude = 0.001 if self.reads < 50 else 0.3
        return np.full((frames, 1), amplitude, dtype=np.float32), False


def test_record_captures_audio_without_hardware(monkeypatch) -> None:
    """Regression: _record must not depend on a name defined only in record()."""
    clock = _FakeClock()
    monkeypatch.setattr(audio.time, "time", clock)
    monkeypatch.setattr(audio.sd, "query_devices", lambda: [])
    monkeypatch.setattr(audio.sd, "InputStream", _FakeStream)
    monkeypatch.setattr(audio, "_capture_rate", lambda device: audio.SAMPLE_RATE)

    recorder = audio.Recorder(_FakeConfig())
    levels: list[float] = []
    result = recorder.record(
        max_seconds=0.4,
        silence_ms=100,
        wait_seconds=2.0,
        on_level=levels.append,
    )

    assert isinstance(result, np.ndarray)
    assert result.dtype == np.float32
    assert result.ndim == 1
    assert len(result) > 0
    assert levels and levels[-1] == 0.0


class _FakeVolume:
    def __init__(self, muted: bool = False, level: float = 0.8) -> None:
        self.muted = muted
        self.level = level
        self.set_mute_calls = 0

    def GetMute(self) -> bool:
        return self.muted

    def SetMute(self, value, _context=None) -> None:
        self.muted = bool(value)
        self.set_mute_calls += 1

    def GetMasterVolumeLevelScalar(self) -> float:
        return self.level

    def SetMasterVolumeLevelScalar(self, value, _context=None) -> None:
        self.level = float(value)


def _patch_endpoint(monkeypatch, volume: _FakeVolume) -> None:
    monkeypatch.setattr(audio, "_default_mic_volume", lambda: volume)
    monkeypatch.setattr(
        audio.sd,
        "query_devices",
        lambda **kwargs: {"name": "Test Microphone"},
    )


def test_input_status_reports_muted_endpoint(monkeypatch) -> None:
    volume = _FakeVolume(muted=True, level=0.9)
    _patch_endpoint(monkeypatch, volume)

    status = audio.input_status()

    assert status["available"] is True
    assert status["name"] == "Test Microphone"
    assert status["muted"] is True


def test_ensure_input_ready_unmutes_a_muted_microphone(monkeypatch) -> None:
    volume = _FakeVolume(muted=True, level=0.0)
    _patch_endpoint(monkeypatch, volume)

    status = audio.ensure_input_ready()

    assert volume.muted is False
    assert volume.set_mute_calls == 1
    assert volume.level >= 0.85
    assert status["repaired"] is True
    assert status["muted"] is False


def test_ensure_input_ready_leaves_a_healthy_microphone_alone(monkeypatch) -> None:
    volume = _FakeVolume(muted=False, level=0.7)
    _patch_endpoint(monkeypatch, volume)

    status = audio.ensure_input_ready()

    assert volume.set_mute_calls == 0
    assert status["repaired"] is False
    assert status["muted"] is False


def test_resample_preserves_pipeline_block_size() -> None:
    block = np.ones(1200, dtype=np.float32)
    result = audio._resample(block, audio.BLOCK)

    assert result.shape == (audio.BLOCK,)
    assert result.dtype == np.float32


def test_record_resamples_from_native_sample_rate(monkeypatch) -> None:
    clock = _FakeClock()
    monkeypatch.setattr(audio.time, "time", clock)
    monkeypatch.setattr(audio.sd, "query_devices", lambda: [])
    monkeypatch.setattr(audio.sd, "InputStream", _FakeStream)
    monkeypatch.setattr(audio, "_capture_rate", lambda device: 48000)

    result = audio.Recorder(_FakeConfig()).record(
        max_seconds=0.4,
        silence_ms=100,
        wait_seconds=2.0,
    )

    assert len(result) > 0
    assert result.ndim == 1
