"""Local English speech-to-text powered by faster-whisper."""
from __future__ import annotations

import asyncio
import logging
import os
import re
import time

import numpy as np

from .. import paths
from ..config import Config
from ..core.models import STTResult

log = logging.getLogger(__name__)

_INITIAL_PROMPT = (
    "The speaker is giving short English commands to a Windows PC. They may have an Indian "
    "accent or use informal, broken English. Common words: Jimmy, Chrome, YouTube, WhatsApp, "
    "VS Code, Spotify, volume, brightness, screenshot, shutdown, recycle bin, downloads, "
    "documents, reminder, weather, clean up, recycle bin."
)

_FILLERS = re.compile(r"^(?:uh|um|er|ah|hmm)[,.\s]+", re.IGNORECASE)
_BRACKETS = re.compile(r"[\[(](?:blank_audio|silence|music|applause)[\])]", re.IGNORECASE)


class STTService:
    def __init__(self, config: Config) -> None:
        self.config = config
        self.model = None
        self.error = ""
        self.loading = False
        self.loaded = False
        self.model_name = config.get("stt.model", "base.en")
        self._load_lock = asyncio.Lock()

    # ------------------------------------------------------------------
    async def load(self) -> bool:
        if self.loaded:
            return True
        async with self._load_lock:
            if self.loaded:
                return True
            self.loading = True
            try:
                await asyncio.to_thread(self._load_sync)
                self.loaded = True
                self.error = ""
                return True
            except Exception as exc:
                self.error = str(exc)
                log.exception("Could not load Whisper: %s", exc)
                return False
            finally:
                self.loading = False

    def _load_sync(self) -> None:
        from faster_whisper import WhisperModel

        device = (self.config.get("stt.device", "auto") or "auto").lower()
        compute = self.config.get("stt.compute_type", "int8")
        if device == "auto":
            try:
                import ctranslate2

                device = "cuda" if ctranslate2.get_cuda_device_count() > 0 else "cpu"
            except Exception:
                device = "cpu"
        if device == "cpu" and compute in ("float16", "int8_float16"):
            compute = "int8"

        threads = int(self.config.get("stt.cpu_threads", 0) or 0)
        if threads <= 0:
            threads = min(8, os.cpu_count() or 4)

        log.info("Loading Whisper model %s (%s/%s)", self.model_name, device, compute)
        started = time.time()
        self.model = WhisperModel(
            self.model_name,
            device=device,
            compute_type=compute,
            cpu_threads=threads,
            download_root=str(paths.models_dir() / "whisper"),
        )
        log.info("Whisper ready in %.1fs", time.time() - started)

    # ------------------------------------------------------------------
    async def transcribe(self, audio: np.ndarray) -> STTResult:
        if not self.loaded:
            ok = await self.load()
            if not ok:
                raise RuntimeError(self.error or "Speech model is not available")
        return await asyncio.to_thread(self._transcribe_sync, audio)

    def _transcribe_sync(self, audio: np.ndarray) -> STTResult:
        started = time.time()
        if audio is None or len(audio) < 1600:
            return STTResult("", 0.0, 0.0)
        audio = np.asarray(audio, dtype=np.float32)
        peak = float(np.max(np.abs(audio))) if len(audio) else 0.0
        if peak > 1.5:  # accidentally passed int16
            audio = audio / 32768.0

        beam = int(self.config.get("stt.beam_size", 1) or 1)
        try:
            segments, _info = self.model.transcribe(
                audio,
                language="en",
                beam_size=max(1, beam),
                best_of=1,
                temperature=0.0,
                vad_filter=True,
                vad_parameters={"min_silence_duration_ms": 300},
                without_timestamps=True,
                condition_on_previous_text=False,
                initial_prompt=_INITIAL_PROMPT,
            )
            text = " ".join(segment.text.strip() for segment in segments).strip()
        except Exception as exc:
            log.exception("transcription failed: %s", exc)
            raise

        text = _BRACKETS.sub("", text)
        text = _FILLERS.sub("", text)
        text = re.sub(r"\s+", " ", text).strip()
        return STTResult(
            text=text,
            duration=len(audio) / 16000.0,
            latency=time.time() - started,
        )
