"""Optional offline wake word ("hey Jimmy") using Vosk.

The listener is completely optional: it starts only when a Vosk model is
present.  Push-to-talk remains the primary, fastest way to talk to Jimmy.
"""
from __future__ import annotations

import json
import logging
import os
import queue
import threading
import time
from pathlib import Path

import numpy as np
import sounddevice as sd

from .. import paths
from ..config import Config

log = logging.getLogger(__name__)

SAMPLE_RATE = 16000
BLOCK = 4000  # 250 ms

_GRAMMAR = json.dumps(
    ["hey jimmy", "hi jimmy", "hello jimmy", "jimmy", "okay jimmy", "[unk]"]
)


def model_path() -> Path | None:
    raw = os.environ.get("JIMMY_VOSK_MODEL")
    if raw and Path(raw).exists():
        return Path(raw)
    root = paths.models_dir() / "vosk"
    if not root.exists():
        return None
    candidates = [p for p in root.iterdir() if p.is_dir() and (p / "am").exists()]
    if not candidates:
        return None
    return sorted(candidates, key=lambda p: p.name)[0]


class WakeListener:
    def __init__(self, config: Config, on_wake) -> None:
        self.config = config
        self.on_wake = on_wake
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._paused = threading.Event()
        self._audio: queue.Queue[np.ndarray] = queue.Queue(maxsize=2)
        self._last_hit = 0.0
        self.error = ""

    # ------------------------------------------------------------------
    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def start(self) -> bool:
        path = model_path()
        if path is None:
            self.error = "No Vosk model installed"
            return False
        try:
            import vosk

            vosk.SetLogLevel(-1)
            model = vosk.Model(str(path))
        except Exception as exc:
            self.error = f"Wake word unavailable: {exc}"
            log.warning(self.error)
            return False

        try:
            recognizer = vosk.KaldiRecognizer(model, SAMPLE_RATE, _GRAMMAR)
        except Exception as exc:
            self.error = f"Wake word grammar error: {exc}"
            return False

        self._stop.clear()
        self._paused.clear()
        self._thread = threading.Thread(
            target=self._loop, args=(model, recognizer), name="jimmy-wake", daemon=True
        )
        self._thread.start()
        log.info("Wake word listening (model: %s)", path.name)
        return True

    # ------------------------------------------------------------------
    def _callback(self, indata, frames, time_info, status) -> None:
        if self._paused.is_set() or self._stop.is_set():
            return
        try:
            self._audio.put_nowait(indata[:, 0].copy())
        except queue.Full:
            pass

    def _loop(self, model, recognizer) -> None:
        try:
            with sd.InputStream(
                samplerate=SAMPLE_RATE,
                channels=1,
                dtype="int16",
                blocksize=BLOCK,
                callback=self._callback,
            ):
                while not self._stop.is_set():
                    try:
                        block = self._audio.get(timeout=0.4)
                    except queue.Empty:
                        continue
                    if self._paused.is_set():
                        continue
                    pcm = (block * 32767).astype(np.int16) if block.dtype != np.int16 else block
                    if recognizer.AcceptWaveform(pcm.tobytes()):
                        try:
                            text = json.loads(recognizer.Result()).get("text", "")
                        except Exception:
                            text = ""
                        self._handle(text)
                    else:
                        partial = json.loads(recognizer.PartialResult()).get("partial", "")
                        self._handle(partial)
        except Exception as exc:
            self.error = f"Wake word stopped: {exc}"
            log.warning(self.error)

    def _handle(self, text: str) -> None:
        if not text:
            return
        lowered = text.lower()
        if "jimmy" in lowered and time.time() - self._last_hit > 2.5:
            self._last_hit = time.time()
            log.info("Wake word: %s", text)
            try:
                self.on_wake()
            except Exception as exc:
                log.debug("wake callback failed: %s", exc)

    # ------------------------------------------------------------------
    def pause(self) -> None:
        self._paused.set()
        while not self._audio.empty():
            try:
                self._audio.get_nowait()
            except queue.Empty:
                break

    def resume(self) -> None:
        self._paused.clear()

    def stop(self) -> None:
        self._stop.set()
        self._paused.set()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
            self._thread = None
