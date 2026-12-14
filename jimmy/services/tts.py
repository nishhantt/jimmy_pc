"""Speech output: edge-tts neural voices with an offline SAPI fallback."""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
import threading
import time
from pathlib import Path

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

from .. import paths
from ..config import Config

log = logging.getLogger(__name__)

_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")


class TTSService:
    def __init__(self, config: Config) -> None:
        self.config = config
        self.voice = config.get("tts.voice", "en-GB-RyanNeural")
        self.rate = config.get("tts.rate", "+6%")
        self.volume = config.get("tts.volume", "+0%")
        self.engine = (config.get("tts.engine", "auto") or "auto").lower()
        self._engine_in_use = "edge" if self.engine in ("auto", "edge") else self.engine
        self._stop = threading.Event()
        self._pygame_ready = False
        self._speaking = False
        self._lock = asyncio.Lock()
        self._sapi_engine = None
        self._sapi_lock = threading.Lock()
        self._cache_dir = paths.cache_dir() / "tts"
        self._cache_dir.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------
    def start(self) -> None:
        if self._engine_in_use == "none":
            return
        try:
            import pygame

            pygame.mixer.init(frequency=44100, size=-16, channels=2, buffer=1024)
            self._pygame_ready = True
        except Exception as exc:
            log.warning("pygame audio init failed: %s", exc)
            self._pygame_ready = False
            self._engine_in_use = "sapi"

    @property
    def speaking(self) -> bool:
        return self._speaking

    # ------------------------------------------------------------------
    def stop(self) -> None:
        self._stop.set()
        if self._pygame_ready:
            try:
                import pygame

                pygame.mixer.music.stop()
            except Exception:
                pass
        with self._sapi_lock:
            if self._sapi_engine is not None:
                try:
                    self._sapi_engine.stop()
                except Exception:
                    pass

    # ------------------------------------------------------------------
    async def speak(self, text: str) -> None:
        text = (text or "").strip()
        if not text or self._engine_in_use == "none":
            return
        async with self._lock:
            self._stop.clear()
            self._speaking = True
            try:
                for sentence in self._split(text):
                    if self._stop.is_set():
                        break
                    if self._engine_in_use == "sapi":
                        await asyncio.to_thread(self._speak_sapi, sentence)
                        continue
                    path = await self._synthesize(sentence)
                    if not path:
                        # network/voice failure: fall back for the rest of the session
                        self._engine_in_use = "sapi"
                        await asyncio.to_thread(self._speak_sapi, sentence)
                        continue
                    await asyncio.to_thread(self._play, str(path))
            finally:
                self._speaking = False

    # ------------------------------------------------------------------
    def _split(self, text: str) -> list[str]:
        text = re.sub(r"\s+", " ", text).strip()
        sentences = [s.strip() for s in _SENTENCE_SPLIT.split(text) if s.strip()]
        chunks: list[str] = []
        current = ""
        for sentence in sentences:
            if len(current) + len(sentence) + 1 <= 240:
                current = f"{current} {sentence}".strip()
            else:
                if current:
                    chunks.append(current)
                current = sentence
        if current:
            chunks.append(current)
        return chunks or [text]

    # ------------------------------------------------------------------
    async def _synthesize(self, text: str) -> Path | None:
        key = hashlib.sha1(f"{self.voice}|{self.rate}|{self.volume}|{text}".encode("utf-8")).hexdigest()
        target = self._cache_dir / f"{key}.mp3"
        if target.exists() and target.stat().st_size > 800:
            return target
        try:
            import edge_tts

            communicate = edge_tts.Communicate(
                text,
                self.voice,
                rate=self.rate,
                volume=self.volume,
            )
            await asyncio.wait_for(communicate.save(str(target)), timeout=15)
            if target.exists() and target.stat().st_size > 800:
                return target
            log.warning("edge-tts produced an empty file")
        except Exception as exc:
            log.warning("edge-tts failed: %s", exc)
        try:
            target.unlink(missing_ok=True)
        except OSError:
            pass
        return None

    # ------------------------------------------------------------------
    def _play(self, path: str) -> None:
        if not self._pygame_ready:
            return
        try:
            import pygame

            pygame.mixer.music.load(path)
            pygame.mixer.music.play()
            while pygame.mixer.music.get_busy():
                if self._stop.is_set():
                    pygame.mixer.music.stop()
                    break
                time.sleep(0.03)
        except Exception as exc:
            log.warning("playback failed: %s", exc)

    # ------------------------------------------------------------------
    def _speak_sapi(self, text: str) -> None:
        try:
            with self._sapi_lock:
                if self._sapi_engine is None:
                    import pyttsx3

                    engine = pyttsx3.init()
                    engine.setProperty("rate", 185)
                    self._sapi_engine = engine
                if self._stop.is_set():
                    return
                self._sapi_engine.say(text)
                self._sapi_engine.runAndWait()
        except Exception as exc:
            log.warning("SAPI speech failed: %s", exc)

    # ------------------------------------------------------------------
    def shutdown(self) -> None:
        self.stop()
        if self._pygame_ready:
            try:
                import pygame

                pygame.mixer.quit()
            except Exception:
                pass
