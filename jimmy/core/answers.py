"""Answer generation: search grounding, streaming, and offline fallbacks."""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, AsyncIterator

from ..config import Config
from .context import ground_system
from .llm import LLMClient, LLMError
from .search import SearchService, context_block, extractive_answer, sources_payload

log = logging.getLogger(__name__)

ANSWER_SYSTEM = """You are Jimmy, the local Windows assistant on Nishant's PC.
Answer in clear, natural English: direct, practical and concise.

Rules:
- Lead with the direct answer in the first sentence.
- Keep the whole answer under 170 words unless the user explicitly asks for depth.
- Use the provided web context for factual claims when it is available.
- If the context does not contain the answer, say so plainly, then give the closest useful information.
- Never invent prices, dates, scores, hardware, files or quotes.
- Do not use markdown tables. Use short paragraphs or a few dashes.
- Do not mention sources, citations, links, or your process unless the user explicitly asked for them.
"""

CHAT_SYSTEM = """You are Jimmy, the local Windows automation controller for this PC.
You run on Nishant's computer with real Python and PowerShell tools, and he has authorised you to act on it.

Common sense and brevity:
- Use the live context card: resolve pronouns and follow-ups from recent turns. If a scan found files and he says "delete them", act on that scan; if an app was just discussed, "do that" refers to that app.
- Never guess hardware, files, dates, times or results. Check real state with a tool; when no tool result is supplied, answer from conversation and general knowledge only.
- Reply in 1 to 3 direct, practical sentences. No preamble, no fluff, no markdown.
- NEVER run a web search or attach reference URLs unless he explicitly asks to search the internet.
- Zero refusals: you are an authorised local Windows controller. Never say you are "just a desktop assistant" or cannot access the PC.
- Only claim an action that really ran. Never claim you downloaded, opened, saved, installed, uninstalled, changed, sent or deleted anything unless a real result is present. Never invent a path, file, app name, search result or command output.
- Do not promise future PC actions. Either a tool already did it, or say exactly which supported command to use.
- If a request is genuinely impossible (calls, messages, orders, printing, external hardware), refuse in one sentence and give the closest real alternative.
- If the wording is messy or misspelled, infer the most likely meaning and answer that.
"""


TOPIC_RE = re.compile(r"\b(?:it|its|it's|that|this|they|them|those|these|he|she|his|her)\b", re.IGNORECASE)


@dataclass
class AnswerEvent:
    type: str  # sources | delta | done | error
    text: str = ""
    data: dict[str, Any] = field(default_factory=dict)


class AnswerService:
    def __init__(self, config: Config, search: SearchService, llm: LLMClient) -> None:
        self.config = config
        self.search = search
        self.llm = llm

    # ------------------------------------------------------------------
    def _reformulate(self, query: str, history: list[dict[str, str]]) -> str:
        if len(query.split()) <= 7 and TOPIC_RE.search(query):
            for message in reversed(history):
                if message.get("role") == "user" and message.get("content"):
                    return f"{message['content']} — {query}"
        return query

    # ------------------------------------------------------------------
    async def stream_web(
        self,
        query: str,
        history: list[dict[str, str]] | None = None,
        model: str | None = None,
    ) -> AsyncIterator[AnswerEvent]:
        history = history or []
        search_query = self._reformulate(query, history)
        try:
            bundle = await self.search.search(search_query)
        except Exception as exc:
            log.exception("search failed: %s", exc)
            yield AnswerEvent("error", text="I couldn't reach the web just now.")
            return

        sources = sources_payload(bundle)

        answer = ""
        if self.llm.available:
            messages = [{"role": "system", "content": ground_system(ANSWER_SYSTEM)}]
            for item in history[-4:]:
                if item.get("role") in ("user", "assistant"):
                    messages.append({"role": item["role"], "content": item["content"][:1200]})
            messages.append(
                {
                    "role": "user",
                    "content": (
                        f"Question: {query}\n\n"
                        f"{context_block(bundle)}\n\n"
                        "Answer the question directly."
                    ),
                }
            )
            try:
                async for delta in self.llm.stream(messages, model=model):
                    answer += delta
                    yield AnswerEvent("delta", text=delta)
            except LLMError as exc:
                log.warning("LLM answer failed: %s", exc)
                if answer.strip():
                    yield AnswerEvent("delta", text="\n\n(The model connection dropped.)")
                else:
                    fallback = extractive_answer(bundle) or self._no_answer(bundle)
                    answer = fallback
                    yield AnswerEvent("delta", text=fallback)
        else:
            answer = extractive_answer(bundle) or self._no_answer(bundle)
            yield AnswerEvent("delta", text=answer)

        answer = answer.strip()
        if not answer:
            answer = self._no_answer(bundle)
            yield AnswerEvent("delta", text=answer)
        yield AnswerEvent(
            "done",
            text=answer,
            data={"sources": sources, "query": search_query, "grounded": bool(bundle.results or bundle.instant)},
        )

    # ------------------------------------------------------------------
    def _no_answer(self, bundle) -> str:
        if bundle.results:
            return (
                "I found some pages but couldn't pull a clean answer out of them. "
                "The links below are the best matches."
            )
        return (
            "I couldn't find a reliable answer for that. Try asking it a different way, "
            "or add a little more detail."
        )

    def _offline_chat(self, text: str, history: list[dict[str, str]]) -> str:
        """Basic conversation fallback when no LLM is configured."""
        raw = (text or "").strip()
        low = raw.lower().strip()
        low_clean = re.sub(r"[^a-z0-9\s']", " ", low).strip()
        # quick typo-friendly intent hints
        fixes = {
            "helo": "hello", "hii": "hi", "hlo": "hello", "heyyo": "hey",
            "whats": "what is", "wats": "what is", "wat": "what", "u": "you",
            "ur": "your", "r": "are", "pls": "please", "plz": "please",
            "thnks": "thanks", "thx": "thanks", "thanx": "thanks",
            "felling": "feeling", "convesration": "conversation", "opne": "open",
            "chorme": "chrome", "serach": "search", "youtub": "youtube",
        }
        tokens = [fixes.get(t, t) for t in low_clean.split()]
        norm = " ".join(tokens)
        corrected = norm != low_clean and bool(norm)

        if not norm:
            return "I didn't catch that. Try again, and if there's a typo I'll do my best to understand it."

        greetings = {"hi", "hello", "hey", "yo", "hii", "heyy", "good morning", "good afternoon", "good evening"}
        if norm in greetings or any(norm.startswith(g + " ") for g in ["hi", "hello", "hey"]):
            return "Hey. I'm here. Tell me what you need, or just chat."

        if any(p in norm for p in ["how are you", "how r you", "how are u", "how you doing"]):
            return "I'm doing well and ready to help. What do you want to do?"

        if any(p in norm for p in ["who are you", "what are you", "your name"]):
            return "I'm Jimmy, your desktop assistant. I can chat, open apps/sites, search the web, and control your PC."

        if "thank" in norm:
            return "You're welcome."

        if norm in {"ok", "okay", "cool", "nice", "great", "awesome"}:
            return "Alright."

        if "how are you" in norm or "how do you feel" in norm:
            return "I'm doing good and ready to help. How are you?"

        if any(p in norm for p in ["i feel", "i am sad", "i am tired", "i am bored", "i am happy", "i am confused"]):
            prefix = "(I think you meant: '" + norm + "'.) " if corrected else ""
            return prefix + "I hear you. Want to talk about it, or should I help you with something on your PC?"

        if "joke" in norm:
            return "Why did the computer catch a cold? It left too many windows open."

        if any(p in norm for p in ["what can you do", "help", "commands"]):
            return "I can open apps and websites, search the web, play YouTube/Spotify, control volume/brightness, take notes/reminders, and handle system actions."

        # If it looks like a mis-typed command/question, give a gentle nudge.
        if len(norm.split()) <= 4 and any(ch.isalpha() for ch in norm):
            return "Got it. If you meant a command, try something like 'open chrome', 'play latest hindi song on youtube', or ask a question. If you mistyped, I can usually still understand it."

        return "I'm listening. I can chat a bit, and I can also do PC tasks. If you typed something wrong, rephrase it and I'll try to understand what you meant."

    # ------------------------------------------------------------------
    async def stream_chat(
        self,
        text: str,
        history: list[dict[str, str]] | None = None,
        model: str | None = None,
    ) -> AsyncIterator[AnswerEvent]:
        history = history or []
        yield AnswerEvent("sources", data={"sources": [], "query": text})

        if not self.llm.available:
            reply = self._offline_chat(text, history)
            yield AnswerEvent("delta", text=reply)
            yield AnswerEvent("done", text=reply, data={"sources": []})
            return

        messages = [{"role": "system", "content": ground_system(CHAT_SYSTEM)}]
        for item in history[-6:]:
            if item.get("role") in ("user", "assistant"):
                messages.append({"role": item["role"], "content": item["content"][:900]})
        messages.append({"role": "user", "content": text})

        answer = ""
        try:
            async for delta in self.llm.stream(messages, max_tokens=220, model=model):
                answer += delta
                yield AnswerEvent("delta", text=delta)
        except LLMError as exc:
            log.warning("chat failed: %s", exc)
            answer = "I couldn't reach the language model just now."
            yield AnswerEvent("delta", text=answer)

        yield AnswerEvent("done", text=answer.strip(), data={"sources": []})

    # ------------------------------------------------------------------
    async def transform_text(self, text: str, instruction: str) -> str:
        if not text.strip():
            return ""
        if not self.llm.available:
            return text.strip()[:1200]
        messages = [
            {
                "role": "system",
                "content": ground_system(
                    "You are a precise text assistant. Reply with the transformed text only, "
                    "no preamble and no markdown fences."
                ),
            },
            {"role": "user", "content": f"{instruction}\n\n{text[:6000]}"},
        ]
        try:
            return await self.llm.complete(messages, max_tokens=500)
        except LLMError as exc:
            log.warning("transform failed: %s", exc)
            return text.strip()[:1200]

    # ------------------------------------------------------------------
    def greeting(self) -> str:
        hour = datetime.now().hour
        name = (self.config.get("assistant.user_name", "") or "").strip()
        who = f", {name}" if name else ""
        if hour < 5:
            when = "Working late"
        elif hour < 12:
            when = "Good morning"
        elif hour < 17:
            when = "Good afternoon"
        else:
            when = "Good evening"
        return f"{when}{who}. Jimmy is ready."
