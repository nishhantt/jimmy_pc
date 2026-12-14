"""Streaming LLM client: Ollama first, then any OpenAI-compatible provider."""
from __future__ import annotations

import json
import logging
import os
from typing import AsyncIterator

import httpx

from ..config import Config

log = logging.getLogger(__name__)


class LLMError(RuntimeError):
    pass


_OLLAMA_DEFAULT = "http://127.0.0.1:11434"

_PROVIDER_DEFAULTS = [
    # name, base_url, env var, default model
    (
        "groq",
        "https://api.groq.com/openai/v1",
        "GROQ_API_KEY",
        "llama-3.3-70b-versatile",
    ),
    (
        "openai",
        "https://api.openai.com/v1",
        "OPENAI_API_KEY",
        "gpt-4o-mini",
    ),
    (
        "openrouter",
        "https://openrouter.ai/api/v1",
        "OPENROUTER_API_KEY",
        "openai/gpt-4o-mini",
    ),
    (
        "together",
        "https://api.together.xyz/v1",
        "TOGETHER_API_KEY",
        "meta-llama/Llama-3.3-70B-Instruct-Turbo",
    ),
    (
        "deepseek",
        "https://api.deepseek.com/v1",
        "DEEPSEEK_API_KEY",
        "deepseek-chat",
    ),
    (
        "xai",
        "https://api.x.ai/v1",
        "XAI_API_KEY",
        "grok-2-latest",
    ),
]

_PREFERRED_MODELS = (
    "huihui_ai/llama3.2-abliterate:3b",
    "llama3.2:3b",
    "qwen2.5:3b",
    "qwen3:4b",
    "llama3.1:8b",
    "gemma3:4b",
    "phi4-mini",
    "mistral",
)


class LLMClient:
    def __init__(self, config: Config) -> None:
        self.config = config
        self.provider = "none"
        self.model = ""
        self.base_url = ""
        self.api_key = ""
        self._client: httpx.AsyncClient | None = None
        self.error = ""

    # ------------------------------------------------------------------
    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            timeout = float(self.config.get("llm.timeout", 60))
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(timeout, connect=4),
                follow_redirects=True,
            )
        return self._client

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    @property
    def available(self) -> bool:
        return self.provider != "none"

    @property
    def status_line(self) -> str:
        if not self.available:
            return self.error or "No LLM configured"
        return f"{self.provider.title()} · {self.model}"

    # ------------------------------------------------------------------
    async def detect(self) -> bool:
        provider = (self.config.get("llm.provider", "auto") or "auto").lower()
        configured_base = (self.config.get("llm.base_url", "") or "").strip()
        configured_model = (self.config.get("llm.model", "") or "").strip()

        if provider == "none":
            self.provider = "none"
            self.error = "LLM disabled in config"
            return False

        if provider in ("auto", "ollama"):
            if await self._try_ollama(configured_base, configured_model):
                return True
            if provider == "ollama":
                self.error = "Ollama is not running (start it with: ollama serve)"
                return False

        if provider == "auto" and await self._try_lm_studio():
            return True

        if provider in ("openai", "auto") and configured_base:
            if await self._try_openai_compatible(
                configured_base,
                os.environ.get(self.config.get("llm.api_key_env", ""), ""),
                configured_model,
                provider_name="openai",
            ):
                return True

        if provider == "auto":
            for name, base, env, default_model in _PROVIDER_DEFAULTS:
                key = os.environ.get(env, "")
                if not key:
                    continue
                if await self._try_openai_compatible(
                    base, key, configured_model or default_model, provider_name=name
                ):
                    return True

        self.provider = "none"
        self.error = "No LLM available — install Ollama or set an API key"
        return False

    # ------------------------------------------------------------------
    async def _try_ollama(self, base: str, configured_model: str) -> bool:
        base = (base or _OLLAMA_DEFAULT).rstrip("/")
        if base.endswith("/v1"):
            base = base[:-3]
        try:
            response = await self._http().get(f"{base}/api/tags", timeout=2.5)
            if response.status_code != 200:
                return False
            data = response.json()
        except Exception:
            return False

        models = [m.get("name", "") for m in data.get("models", []) if m.get("name")]
        models = [m for m in models if "embed" not in m.lower()]
        if not models:
            self.error = "Ollama is running but has no models (try: ollama pull qwen2.5:3b)"
            return False

        chosen = ""
        if configured_model:
            chosen = next((m for m in models if m == configured_model or m.startswith(configured_model)), "")
        if not chosen:
            for preferred in _PREFERRED_MODELS:
                chosen = next((m for m in models if m.startswith(preferred)), "")
                if chosen:
                    break
        if not chosen:
            chosen = models[0]

        self.provider = "ollama"
        self.base_url = base
        self.model = chosen
        self.error = ""
        log.info("LLM: Ollama %s", chosen)
        return True

    async def _try_lm_studio(self) -> bool:
        base = "http://127.0.0.1:1234/v1"
        try:
            response = await self._http().get(f"{base}/models", timeout=1.5)
            if response.status_code != 200:
                return False
            data = response.json()
            models = [m.get("id", "") for m in data.get("data", []) if m.get("id")]
        except Exception:
            return False
        if not models:
            return False
        configured = (self.config.get("llm.model", "") or "").strip()
        chosen = configured if configured in models else models[0]
        self.provider = "lmstudio"
        self.base_url = base
        self.api_key = ""
        self.model = chosen
        self.error = ""
        log.info("LLM: LM Studio %s", chosen)
        return True

    async def _try_openai_compatible(
        self, base: str, key: str, model: str, provider_name: str
    ) -> bool:
        base = base.rstrip("/")
        if not base.endswith("/v1"):
            base = base + "/v1"
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        try:
            response = await self._http().get(f"{base}/models", headers=headers, timeout=3)
            if response.status_code >= 400:
                return False
            data = response.json()
            models = [m.get("id", "") for m in data.get("data", []) if m.get("id")]
        except Exception:
            return False

        chosen = model
        if not chosen or (models and chosen not in models):
            if models:
                chosen = models[0]
        if not chosen:
            return False

        self.provider = provider_name
        self.base_url = base
        self.api_key = key
        self.model = chosen
        self.error = ""
        log.info("LLM: %s %s", provider_name, chosen)
        return True

    # ------------------------------------------------------------------
    async def warmup(self) -> None:
        if self.provider != "ollama":
            return
        try:
            await self._http().post(
                f"{self.base_url}/api/generate",
                json={
                    "model": self.model,
                    "prompt": "",
                    "stream": False,
                    "keep_alive": -1,
                    "options": {"num_predict": 1, "num_ctx": 2048},
                },
                timeout=90,
            )
            log.info("Ollama model warmed up")
        except Exception as exc:
            log.debug("warmup failed: %s", exc)

    # ------------------------------------------------------------------
    async def stream(
        self,
        messages: list[dict[str, str]],
        max_tokens: int | None = None,
        model: str | None = None,
    ) -> AsyncIterator[str]:
        if not self.available:
            raise LLMError(self.error or "No LLM configured")

        temperature = float(self.config.get("llm.temperature", 0.3))
        limit = int(max_tokens or self.config.get("llm.max_tokens", 600))
        use_model = (model or self.model).strip() or self.model

        if self.provider == "ollama":
            async for chunk in self._stream_ollama(messages, temperature, limit, use_model):
                yield chunk
        else:
            async for chunk in self._stream_openai(messages, temperature, limit, use_model):
                yield chunk

    async def _stream_ollama(
        self,
        messages: list[dict[str, str]],
        temperature: float,
        max_tokens: int,
        model: str | None = None,
    ) -> AsyncIterator[str]:
        payload = {
            "model": model or self.model,
            "messages": messages,
            "stream": True,
            "keep_alive": -1,
            "options": {
                "temperature": temperature,
                "num_predict": max_tokens,
                "num_ctx": 2048,
            },
        }
        try:
            async with self._http().stream(
                "POST", f"{self.base_url}/api/chat", json=payload, timeout=120
            ) as response:
                if response.status_code >= 400:
                    body = (await response.aread()).decode("utf-8", "ignore")[:300]
                    raise LLMError(f"Ollama error {response.status_code}: {body}")
                async for line in response.aiter_lines():
                    if not line.strip():
                        continue
                    try:
                        data = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if data.get("error"):
                        raise LLMError(str(data["error"]))
                    delta = (data.get("message") or {}).get("content", "")
                    if delta:
                        yield delta
                    if data.get("done"):
                        break
        except httpx.HTTPError as exc:
            raise LLMError(f"Could not reach Ollama: {exc}") from exc

    async def _stream_openai(
        self,
        messages: list[dict[str, str]],
        temperature: float,
        max_tokens: int,
        model: str | None = None,
    ) -> AsyncIterator[str]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        payload = {
            "model": model or self.model,
            "messages": messages,
            "stream": True,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        try:
            async with self._http().stream(
                "POST", f"{self.base_url}/chat/completions", json=payload, headers=headers, timeout=120
            ) as response:
                if response.status_code >= 400:
                    body = (await response.aread()).decode("utf-8", "ignore")[:300]
                    raise LLMError(f"{self.provider.title()} error {response.status_code}: {body}")
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if not data or data == "[DONE]":
                        continue
                    try:
                        obj = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    choice = (obj.get("choices") or [{}])[0]
                    delta = (choice.get("delta") or {}).get("content", "")
                    if delta:
                        yield delta
        except httpx.HTTPError as exc:
            raise LLMError(f"Could not reach {self.provider}: {exc}") from exc

    # ------------------------------------------------------------------
    async def complete(
        self,
        messages: list[dict[str, str]],
        max_tokens: int | None = None,
        model: str | None = None,
    ) -> str:
        parts: list[str] = []
        async for delta in self.stream(messages, max_tokens=max_tokens, model=model):
            parts.append(delta)
        return "".join(parts).strip()
