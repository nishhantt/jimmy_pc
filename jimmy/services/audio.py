"""Microphone capture with simple adaptive endpointing.

The recorder waits for speech, then stops after a short silence.  It runs in a
worker thread (via ``asyncio.to_thread``) so the Qt event loop stays smooth.
"""
from __future__ import annotations

import collections
import logging
import threading
import time

import numpy as np
import sounddevice as sd

from ..config import Config

log = logging.getLogger(__name__)

SAMPLE_RATE = 16000
BLOCK = 400  # 25 ms


def list_input_devices() -> list[tuple[int, str]]:
    devices: list[tuple[int, str]] = []
    try:
        for index, info in enumerate(sd.query_devices()):
            if int(info.get("max_input_channels", 0)) > 0:
                devices.append((index, info.get("name", f"Device {index}")))
    except Exception as exc:
        log.debug("could not enumerate microphones: %s", exc)
    return devices


# ----------------------------------------------------------------------
# Windows capture endpoint helpers
# ----------------------------------------------------------------------
def _default_mic_volume():
    """Return the IAudioEndpointVolume for the default capture device."""
    from ctypes import POINTER, cast

    from comtypes import CLSCTX_ALL
    from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume

    device = AudioUtilities.GetMicrophone()
    if not device:
        raise RuntimeError("no default microphone")
    interface = device.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
    return cast(interface, POINTER(IAudioEndpointVolume))


def input_status() -> dict:
    """Describe the default microphone: name, Windows mute state and level."""
    status: dict = {"name": "", "available": False, "muted": False, "level": 0.0, "repaired": False}
    try:
        status["name"] = str(sd.query_devices(kind="input").get("name", ""))
    except Exception:
        pass
    try:
        volume = _default_mic_volume()
        status["available"] = True
        status["muted"] = bool(volume.GetMute())
        status["level"] = float(volume.GetMasterVolumeLevelScalar())
    except Exception as exc:
        log.debug("could not read microphone endpoint: %s", exc)
    return status


def ensure_input_ready() -> dict:
    """Unmute the default microphone if Windows has it muted.

    A muted capture endpoint still opens and streams perfectly, but every
    sample is zero, which looks exactly like a broken microphone.  Repairing
    it automatically removes the most common cause of "Jimmy can't hear me".
    """
    status = input_status()
    if not (status["available"] and status["muted"]):
        return status
    try:
        volume = _default_mic_volume()
        volume.SetMute(0, None)
        if volume.GetMasterVolumeLevelScalar() < 0.05:
            volume.SetMasterVolumeLevelScalar(0.85, None)
        status["muted"] = bool(volume.GetMute())
        status["level"] = float(volume.GetMasterVolumeLevelScalar())
        status["repaired"] = True
        log.warning("Microphone was muted in Windows; turned it back on")
    except Exception as exc:
        log.warning("could not unmute the microphone: %s", exc)
    return status


def _capture_rate(device) -> int:
    """Prefer 16 kHz, but fall back to the device's native rate (e.g. WASAPI)."""
    try:
        sd.check_input_settings(
            device=device,
            samplerate=SAMPLE_RATE,
            channels=1,
            dtype="float32",
        )
        return SAMPLE_RATE
    except Exception:
        try:
            info = sd.query_devices(device) if device is not None else sd.query_devices(kind="input")
            rate = int(info.get("default_samplerate") or 48000)
        except Exception:
            rate = 48000
        return rate if rate > 0 else SAMPLE_RATE


def _resample(block: np.ndarray, target: int) -> np.ndarray:
    """Cheap linear resampling to keep the recorder's 16 kHz pipeline intact."""
    source = np.asarray(block, dtype=np.float32).flatten()
    if source.size == 0 or target <= 0 or source.size == target:
        return source
    x_old = np.linspace(0.0, 1.0, source.size, endpoint=False)
    x_new = np.linspace(0.0, 1.0, target, endpoint=False)
    return np.interp(x_new, x_old, source).astype(np.float32)


def _pick_device(config: Config) -> int | None:
    wanted = config.get("stt.input_device", "")
    if wanted in ("", None, "default", "auto"):
        return None
    try:
        for index, info in enumerate(sd.query_devices()):
            if int(info.get("max_input_channels", 0)) <= 0:
                continue
            if str(wanted).lower() in info.get("name", "").lower():
                log.info("Using microphone: %s", info.get("name"))
                return index
    except Exception:
        pass
    try:
        return int(wanted)
    except (TypeError, ValueError):
        return None


class Recorder:
    def __init__(self, config: Config) -> None:
        self.config = config
        self._cancel = threading.Event()
        self._finish = threading.Event()
        self._busy = threading.Event()

    # ------------------------------------------------------------------
    def cancel(self) -> None:
        self._cancel.set()

    def finish(self) -> None:
        """Stop early but keep whatever has been recorded."""
        self._finish.set()

    @property
    def busy(self) -> bool:
        return self._busy.is_set()

    # ------------------------------------------------------------------
    def record(
        self,
        max_seconds: float = 15.0,
        silence_ms: int = 780,
        wait_seconds: float = 7.0,
        on_level=None,
    ) -> np.ndarray:
        self._cancel.clear()
        self._finish.clear()
        self._busy.set()
        try:
            return self._record(max_seconds, silence_ms, wait_seconds, on_level)
        finally:
            self._busy.clear()

    # ------------------------------------------------------------------
    def _record(self, max_seconds: float, silence_ms: int, wait_seconds: float, on_level) -> np.ndarray:
        started = time.time()
        device = _pick_device(self.config)
        capture_rate = _capture_rate(device)
        block_frames = max(1, int(round(BLOCK * capture_rate / SAMPLE_RATE)))
        pre_roll: collections.deque[np.ndarray] = collections.deque(maxlen=14)
        frames: list[np.ndarray] = []
        noise_samples: list[float] = []
        noise_floor = 0.008
        speech_started = False
        speech_blocks = 0
        silence_blocks = 0
        silent_limit = max(1, int(silence_ms / 25))
        deadline = None

        def level(rms: float) -> None:
            if on_level is None:
                return
            try:
                on_level(float(min(1.0, rms / 0.10)))
            except Exception:
                pass

        try:
            with sd.InputStream(
                samplerate=capture_rate,
                channels=1,
                dtype="float32",
                blocksize=block_frames,
                device=device,
            ) as stream:
                while True:
                    if self._cancel.is_set():
                        return np.zeros(0, dtype=np.float32)
                    if self._finish.is_set() and not speech_started:
                        return np.zeros(0, dtype=np.float32)
                    if self._finish.is_set() and speech_started and len(frames) > 8:
                        break
                    block, overflowed = stream.read(block_frames)
                    if overflowed:
                        log.debug("microphone overflow")
                    mono = np.asarray(block, dtype=np.float32)
                    if mono.ndim > 1:
                        mono = mono[:, 0]
                    if capture_rate != SAMPLE_RATE:
                        mono = _resample(mono, BLOCK)
                    rms = float(np.sqrt(np.mean(np.square(mono)) + 1e-12))
                    level(rms)

                    elapsed = time.time() - started
                    threshold = max(0.010, noise_floor * 3.0)

                    if not speech_started:
                        pre_roll.append(mono.copy())
                        if elapsed < 0.7:
                            noise_samples.append(rms)
                            noise_floor = float(np.median(noise_samples)) if noise_samples else 0.008
                            continue
                        if rms > threshold:
                            speech_blocks += 1
                            if speech_blocks >= 2:
                                speech_started = True
                                frames.extend(pre_roll)
                                pre_roll.clear()
                                deadline = time.time() + max_seconds
                        else:
                            speech_blocks = 0
                        if elapsed > wait_seconds and not speech_started:
                            return np.zeros(0, dtype=np.float32)
                        continue

                    frames.append(mono)
                    if rms < threshold * 0.75:
                        silence_blocks += 1
                        if silence_blocks >= silent_limit and len(frames) > 12:
                            break
                    else:
                        silence_blocks = 0
                    if deadline is not None and time.time() > deadline:
                        log.debug("recording hit max length")
                        break
        except sd.PortAudioError as exc:
            raise RuntimeError("I can't access the microphone.") from exc
        except Exception as exc:
            raise RuntimeError(f"Microphone error: {exc}") from exc
        finally:
            if on_level is not None:
                try:
                    on_level(0.0)
                except Exception:
                    pass

        if not frames:
            return np.zeros(0, dtype=np.float32)
        audio = np.concatenate(frames, axis=0).astype(np.float32).flatten()
        # Trim a little of the trailing silence.
        return audio
