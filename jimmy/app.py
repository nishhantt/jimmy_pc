"""The assistant orchestrator: chat text -> intent -> action/answer.

Voice was intentionally removed for now: Jimmy runs as a text-first assistant.
The speech modules remain in the project so voice can be re-enabled later, but
nothing starts the recorder, STT, TTS or wake-word listener.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time

from PySide6.QtCore import QObject
from PySide6.QtWidgets import QApplication

from .config import Config
from .core.actions import ActionResult, ActionRunner
from .core.answers import AnswerService
from .core.agent import PlanError, Step, make_plan
from .core.agent.executor import describe, run_plan, step_label
from .core.apps import AppCatalog, site_lookup
from .core.llm import LLMClient
from .core.learning import LearningService
from .core.models import Intent
from .core.router import is_subtitle_follow_up, route
from .core.search import SearchService
from .core.store import Store
from .services.hotkeys import HotkeyBridge
from .ui.window import JimmyWindow

log = logging.getLogger(__name__)

# Only chat-fallback requests that mention files or folders are sent to the planner.
_FILE_TASK_RE = re.compile(
    r"\b(folders?|files?|directory|rename|move|copy|largest|biggest|duplicates?|documents?)\b",
    re.IGNORECASE,
)
_NOTIFY_ON_RE = re.compile(
    r"\b(?:notify|ping|alert|message|text)\s+me\b|\bnotify\s+(?:me\s+)?(?:when|after|on)\b",
    re.IGNORECASE,
)
_NOTIFY_OFF_RE = re.compile(
    r"\b(?:don'?t|do\s+not|stop|no)\s+(?:notify|ping|alert|text)\b|"
    r"\b(?:turn|switch)\s+off\s+(?:phone\s+)?notif",
    re.IGNORECASE,
)

_YES = {
    "yes", "yeah", "yep", "yup", "sure", "ok", "okay", "confirm", "confirmed",
    "do it", "go ahead", "please do", "affirmative", "correct", "absolutely",
}
_NO = {
    "no", "nope", "nah", "cancel", "stop", "dont", "do not", "negative",
    "forget it", "never mind", "nevermind", "leave it", "not now",
}


class Assistant(QObject):
    def __init__(self, config: Config, app: QApplication) -> None:
        super().__init__()
        self.config = config
        self.app = app

        self.store = Store()
        self.app_catalog = AppCatalog()
        self.search_service = SearchService(config)
        self.llm = LLMClient(config)
        self.answers = AnswerService(config, self.search_service, self.llm)
        self.learning = LearningService(self.store, self.llm)
        self.actions = ActionRunner(
            config,
            self.store,
            self.app_catalog,
            self.answers,
            self.search_service,
            learning=self.learning,
        )
        self.hotkeys = HotkeyBridge(config)
        self.window = JimmyWindow(config)

        self._state = "idle"
        self._pending: Intent | None = None
        self._pending_task = False
        self._agent_pending: list[Step] | None = None
        self._task_notify = False
        self._last_action: Intent | None = None
        self._last_site: str | None = None
        self._last_url: str | None = None
        self._forced_model: str | None = None
        self._pipeline: asyncio.Task | None = None
        self._background: list[asyncio.Task] = []
        self._shutting_down = False
        self._quit_event = asyncio.Event()

        self._connect()

    # ------------------------------------------------------------------
    def _connect(self) -> None:
        self.window.text_submitted.connect(self._on_text)
        self.window.quick_action.connect(self._on_quick_action)
        self.window.task_submitted.connect(self._on_task_text)
        self.window.task_new_requested.connect(self._refresh_task_sessions)
        self.window.notify_toggled.connect(self._set_task_notify)
        self.window.confirm_response.connect(self._on_confirm)
        self.window.quit_requested.connect(self._on_quit)
        self.window.config_requested.connect(self.window.open_config)
        self.hotkeys.triggered.connect(self._on_hotkey)
        self.hotkeys.restart_requested.connect(self._on_restart)

    # ------------------------------------------------------------------
    @property
    def state(self) -> str:
        return self._state

    def _set_state(self, state: str) -> None:
        self._state = state
        self.window.set_state(state)

    # ------------------------------------------------------------------
    async def run(self) -> None:
        await self.start()
        await self._quit_event.wait()

    async def start(self) -> None:
        self._restore_history()
        sessions = self._restore_task_sessions()
        start_hidden = (
            self.config.get("assistant.start_hidden", False) and self.window.tray is not None
        )
        if start_hidden:
            self.window.hide_chat()
        else:
            self.window.show_window()
            if sessions:
                self.window.show_expanded("tasks")

        self.hotkeys.start()
        hotkey = (
            (self.config.get("assistant.hotkey", "ctrl+j") or "ctrl+j")
            .upper()
            .replace("+", " + ")
        )
        self.window.set_status_hint(f"Press {hotkey} to chat")

        self.window.set_backend("Warming up…")
        self._background = [
            asyncio.create_task(self._warmup()),
            asyncio.create_task(self._scheduler_loop()),
        ]
        self._start_telegram()
        log.info("Jimmy started in chat mode")

    def _start_telegram(self) -> None:
        """Poll Telegram for phone messages on a daemon thread."""
        from tools import telegram_bridge

        telegram_bridge.start_polling(
            on_text=self.window.phone_text.emit,
            on_file=self.window.phone_file.emit,
            on_status=self.window.phone_status_text.emit,
        )

    # ------------------------------------------------------------------
    async def _warmup(self) -> None:
        try:
            await self.llm.detect()
        except Exception as exc:
            log.warning("LLM detection failed: %s", exc)
        if self.llm.available:
            self.window.set_backend(self.llm.status_line)
            await self.llm.warmup()
        else:
            self.window.set_backend("Web search · offline summaries")

    def _restore_history(self) -> None:
        """Put the previous conversation back in the window on startup."""
        try:
            rows = self.store.recent_messages(60)
        except Exception as exc:
            log.debug("could not restore history: %s", exc)
            return
        if rows:
            self.window.load_history(rows)
            log.info("Restored %d chat messages", len(rows))

    def _restore_task_sessions(self) -> list[dict]:
        """Reopen the last task chat and list older ones in the sidebar."""
        try:
            sessions = self.store.list_task_sessions()
        except Exception as exc:
            log.debug("could not restore task sessions: %s", exc)
            return []
        self.window.set_task_sessions(sessions)
        if sessions:
            self.window.open_task_session(sessions[0])
        return sessions

    def _refresh_task_sessions(self) -> None:
        try:
            sessions = self.store.list_task_sessions()
        except Exception as exc:
            log.debug("could not refresh task sessions: %s", exc)
            return
        self.window.set_task_sessions(sessions)

    def _task_message(self, role: str, text: str) -> None:
        """Render and persist a task message so it survives a restart."""
        self.window.add_task_message(role, text)
        messages = self.window.task_messages
        title = next((m["text"] for m in messages if m["role"] == "user"), "Task")
        try:
            self.window.task_session_id = self.store.save_task_session(
                self.window.task_session_id, title, messages
            )
        except Exception as exc:
            log.debug("could not save task session: %s", exc)

    def _set_task_notify(self, enabled: bool) -> None:
        self._task_notify = bool(enabled)

    def _handle_notify_command(self, text: str, task: bool) -> bool:
        if _NOTIFY_OFF_RE.search(text):
            enabled, message = False, "Phone notifications are off for this task."
        elif _NOTIFY_ON_RE.search(text):
            enabled, message = True, "I'll text your phone when this task finishes."
        else:
            return False
        self._set_task_notify(enabled)
        self.window.set_notify(enabled)
        if task:
            self._task_message("assistant", message)
        else:
            self.window.add_assistant_message(message)
            self.store.add_message("assistant", message)
        self._set_state("idle")
        return True

    # ------------------------------------------------------------------
    # Input events
    # ------------------------------------------------------------------
    def _on_hotkey(self) -> None:
        if self._shutting_down:
            return
        visible = self.window.isVisible()
        active = self.window.isActiveWindow()
        log.info(
            "Hotkey pressed (visible=%s active=%s) — %s chat",
            visible,
            active,
            "hiding" if (visible and active) else "opening",
        )
        self.window.toggle_chat()

    def _on_text(self, text: str) -> None:
        if self._shutting_down:
            return
        self._start_pipeline(self.handle_text(text))

    def _on_quick_action(self, text: str) -> None:
        """Task cards re-use the normal intent pipeline."""
        self.window.show_expanded("chat")
        self._on_text(text)

    def _on_task_text(self, text: str) -> None:
        if self._shutting_down:
            return
        self._start_pipeline(self._handle_task(text))

    async def _handle_task(self, text: str) -> None:
        text = (text or "").strip()
        if not text:
            return
        self._pending = None
        self._pending_task = False
        self._agent_pending = None
        self.window.hide_confirm()
        if self._handle_notify_command(text, task=True):
            return
        self._task_message("user", text)
        self.window.begin_steps([f"Run {text[:70]}"], view="tasks")
        self.window.update_step(0, "running")
        try:
            intent = route(text, context_site=self._last_site, context_url=self._last_url)
            log.info("Task intent: %s %s (conf %.2f)", intent.name, intent.args, intent.confidence)
            self._set_state("thinking")
            result = await self.actions.execute(intent)
            self.window.update_step(0, "pending" if result.confirm else "done")
            await self._render_task(result, intent, text)
        except Exception as exc:
            log.exception("task failed")
            self.window.update_step(0, "failed")
            result = ActionResult(markdown=f"That didn't work: `{exc}`", speech="Task failed.")
            await self._render_task(result, Intent(name="chat", raw=text), text)
        finally:
            self.window.end_steps()

    def _send_phone_alert(self, msg: str) -> None:
        if not self._task_notify or not msg.strip():
            return
        try:
            from tools import telegram_bridge

            asyncio.get_running_loop().create_task(
                asyncio.to_thread(telegram_bridge.send_telegram_alert, msg.strip())
            )
        except Exception:
            log.debug("task telegram notify failed", exc_info=True)

    def _notify_task_telegram(self, text: str, result: ActionResult) -> None:
        if not self._task_notify:
            return
        body = " ".join((result.markdown or result.speech or "").split())
        failed = body.lower().startswith(
            ("that didn't work", "i couldn't", "i'm not sure", "i need")
        ) or "failed" in body.lower() or "couldn't" in body.lower()
        natural = " ".join((result.speech or "").split())
        if not natural:
            natural = body.split(". ")[0][:220] if body else text
        msg = f"Couldn't finish: {natural}" if failed else natural
        self._send_phone_alert(msg)

    async def _render_task(self, result: ActionResult, intent: Intent, source_text: str) -> None:
        if result.confirm:
            self._pending = intent
            self._pending_task = True
            body = result.markdown or result.confirm_hint or "Confirm?"
            self._task_message("assistant", body)
            self.window.show_confirm(result.confirm_hint or "Are you sure?")
            self._set_state("idle")
            return
        body = result.markdown or result.speech or "Done."
        self._task_message("assistant", body)
        if not result.silent:
            self._notify_task_telegram(source_text, result)
        self._set_state("idle")

    def _on_confirm(self, accepted: bool) -> None:
        self._start_pipeline(self._resolve_confirmation(accepted))

    def _on_quit(self) -> None:
        asyncio.ensure_future(self.shutdown())

    def _on_restart(self) -> None:
        if not self._shutting_down:
            log.info("Restart hotkey pressed")
            asyncio.ensure_future(self.shutdown(restart=True))

    # ------------------------------------------------------------------
    def _start_pipeline(self, coro) -> None:
        if self._pipeline is not None and not self._pipeline.done():
            self._pipeline.cancel()
        self._pipeline = asyncio.ensure_future(self._guard(coro))

    async def _guard(self, coro) -> None:
        try:
            await coro
        except asyncio.CancelledError:
            if self._state in ("thinking", "answering"):
                self._set_state("idle")
            raise
        except Exception as exc:
            log.exception("pipeline failed")
            self.window.add_assistant_message(f"Something went wrong: `{exc}`")
            self._set_state("idle")

    # ------------------------------------------------------------------
    async def handle_text(self, text: str) -> None:
        text = (text or "").strip()
        if not text:
            return

        if self._agent_pending is not None:
            verdict = self._confirmation_word(text)
            if verdict is not None:
                self.window.add_user_message(text)
                self.store.add_message("user", text)
                await self._resolve_agent(verdict)
                return
            self._agent_pending = None
            self.window.hide_confirm()

        if self._pending is not None:
            verdict = self._confirmation_word(text)
            if verdict is not None:
                self.window.add_user_message(text)
                self.store.add_message("user", text)
                await self._resolve_confirmation(verdict)
                return
            self._pending = None
            self.window.hide_confirm()

        if self._handle_notify_command(text, task=False):
            return

        history = self.store.history_for_llm(8)
        self.window.add_user_message(text)
        self.store.add_message("user", text)

        deep = False
        raw = text
        if re.match(r"(?i)^/deep\b", text):
            deep = True
            raw = re.sub(r"(?i)^/deep\b\s*", "", text).strip() or text
        self._forced_model = (self.config.get("llm.fallback_model", "") or "").strip() if deep else None

        intent = route(raw, context_site=self._last_site, context_url=self._last_url)
        if intent.name in ("chat", "ask") and intent.confidence < 0.7:
            learned = self.learning.memory.match(text)
            if learned is not None:
                log.info(
                    "Learned match: %s %s (%.2f)",
                    learned.name,
                    learned.args,
                    learned.confidence,
                )
                intent = learned
        # "where is it / show me its path" refers to the file Jimmy just created.
        if (
            intent.name in ("ask", "web_search", "chat")
            and self.actions.has_subtitle()
            and is_subtitle_follow_up(text)
        ):
            intent = Intent(name="subtitle_info", raw=text)
        if intent.name == "repeat":
            if self._last_action is None:
                message = "I haven't done anything to repeat yet."
                self.window.add_assistant_message(message)
                self.store.add_message("assistant", message)
                self._set_state("idle")
                return
            previous = self._last_action
            intent = Intent(
                name=previous.name,
                args=dict(previous.args),
                raw=text,
                confidence=previous.confidence,
                kind=previous.kind,
            )
        log.info("Intent: %s %s (conf %.2f)", intent.name, intent.args, intent.confidence)
        self._remember_site(intent)

        if intent.name == "stop":
            self._set_state("idle")
            return
        if intent.name == "quit":
            await self.shutdown()
            return
        if intent.name in ("assistant_mute", "assistant_unmute"):
            message = "I'm in chat-only mode now, so there's no voice to mute."
            self.window.add_assistant_message(message)
            self.store.add_message("assistant", message)
            self._set_state("idle")
            return

        if intent.name == "chat" and _FILE_TASK_RE.search(text) and self.llm.available:
            if await self._try_agent(text):
                return

        if intent.name in ("ask", "web_search", "chat") or intent.kind == "query":
            await self._stream_answer(intent, text, history)
        else:
            await self._run_action(intent)

    @staticmethod
    def _confirmation_word(text: str) -> bool | None:
        cleaned = re.sub(r"[^a-z ]", "", text.lower()).strip()
        if cleaned in _YES:
            return True
        if cleaned in _NO:
            return False
        return None

    def _remember_site(self, intent: Intent) -> None:
        """Track the last website so follow-ups like "open the login page" work."""
        site = ""
        url = ""
        if intent.name == "open_url":
            site = (intent.args.get("site") or "").strip()
            url = (intent.args.get("url") or "").strip()
            if not site:
                found = site_lookup(url)
                if found:
                    site = found[1]
        elif intent.name == "open_app":
            found = site_lookup(intent.args.get("name") or "")
            if found:
                site, url = found[1], found[0]
        if site:
            self._last_site = site
        if url:
            self._last_url = url

    # ------------------------------------------------------------------
    async def _stream_answer(
        self, intent: Intent, text: str, history: list[dict[str, str]]
    ) -> None:
        self._set_state("thinking")
        self.window.set_sources([])
        query = (intent.args.get("query") or text).strip()
        model = self._forced_model
        if intent.name == "chat":
            stream = self.answers.stream_chat(text, history, model=model)
        else:
            stream = self.answers.stream_web(query, history, model=model)

        answer = ""
        sources: list[dict] = []
        bubble = None
        try:
            async for event in stream:
                if event.type == "sources":
                    sources = event.data.get("sources") or []
                elif event.type == "delta":
                    if bubble is None:
                        bubble = self.window.begin_assistant()
                        self._set_state("answering")
                    answer += event.text
                    self.window.append_answer(event.text)
                elif event.type == "done":
                    answer = event.text or answer
                    sources = event.data.get("sources", sources) or sources
                elif event.type == "error":
                    if bubble is None:
                        bubble = self.window.begin_assistant()
                        self._set_state("answering")
                    answer = event.text or "I couldn't answer that."
                    self.window.append_answer(answer)
        except asyncio.CancelledError:
            if answer:
                self.window.finish_answer(answer)
                self.store.add_message("assistant", answer)
            elif bubble is not None:
                self.window.finish_answer("")
            raise

        if not answer.strip():
            answer = "I couldn't find a reliable answer for that. Try phrasing it differently."
            if bubble is None:
                bubble = self.window.begin_assistant()
            self.window.append_answer(answer)

        # Sources only for explicit internet search intent.
        if intent.name == "web_search" and sources:
            self.window.set_sources(sources)
            self.store.add_message("assistant", answer, {"sources": sources})
        else:
            self.window.set_sources([])
            self.store.add_message("assistant", answer)
        self.window.finish_answer(answer)
        self._set_state("idle")

    # ------------------------------------------------------------------
    async def _run_action(self, intent: Intent) -> None:
        self._set_state("thinking")
        result = await self.actions.execute(intent)
        await self._render_action(result, intent)
        if not result.confirm and intent.name != "repeat":
            self._last_action = intent

    # ------------------------------------------------------------------
    # File agent: plan -> validated steps -> run with approval gate
    # ------------------------------------------------------------------
    async def _try_agent(self, text: str) -> bool:
        """Return True if the agent handled the request; False to fall back to chat."""
        try:
            steps = await make_plan(self.llm, text)
        except PlanError as exc:
            log.info("agent: no usable plan (%s)", exc)
            return False
        except Exception as exc:
            log.warning("agent: planning failed: %s", exc)
            return False
        if not steps:
            return False
        self._set_state("thinking")
        await self._execute_agent(steps, confirmed=False)
        return True

    async def _execute_agent(self, steps: list[Step], confirmed: bool) -> None:
        self.window.begin_steps([step_label(step) for step in steps], view="chat")
        report = await asyncio.to_thread(
            run_plan,
            steps,
            confirmed=confirmed,
            on_status=lambda msg: log.info("agent: %s", msg),
            on_step=self.window.step_event.emit,
        )
        self.app.processEvents()  # deliver queued step updates before closing the card
        self.window.end_steps()
        if report.pending_confirmation is not None:
            # Steps before the risky one already ran; resume from it after approval.
            remaining = steps[len(report.completed):]
            self._agent_pending = remaining
            done = [r.message for _, r in report.completed]
            body = "\n".join(done + [
                f"I need your approval before I run **{describe(report.pending_confirmation)}**. "
                "Reply yes to continue or no to cancel."
            ])
            self.window.add_assistant_message(body)
            self.store.add_message("assistant", body)
            self.window.show_confirm("Run this step?")
            self._set_state("idle")
            return

        if report.failed is not None:
            _, result = report.failed
            lines = [r.message for _, r in report.completed] + [f"Stopped: {result.message}"]
        else:
            lines = [r.message for _, r in report.completed] or ["Nothing to do."]
        body = "\n".join(lines)
        self.window.add_assistant_message(body)
        self.store.add_message("assistant", body)
        if self._task_notify:
            if report.failed is not None:
                self._send_phone_alert(f"Couldn't finish: {report.failed[1].message}")
            else:
                last = report.completed[-1][1].message if report.completed else body
                self._send_phone_alert(last)
        self._set_state("idle")

    async def _resolve_agent(self, accepted: bool) -> None:
        steps = self._agent_pending
        self._agent_pending = None
        self.window.hide_confirm()
        if not steps:
            self._set_state("idle")
            return
        if not accepted:
            message = "Okay, cancelled."
            self.window.add_assistant_message(message)
            self.store.add_message("assistant", message)
            self._set_state("idle")
            return
        self._set_state("thinking")
        await self._execute_agent(steps, confirmed=True)

    async def _resolve_confirmation(self, accepted: bool) -> None:
        if self._agent_pending is not None:
            await self._resolve_agent(accepted)
            return
        pending = self._pending
        pending_task = self._pending_task
        self._pending = None
        self._pending_task = False
        self.window.hide_confirm()
        if pending is None:
            self._set_state("idle")
            return
        if not accepted:
            message = "Okay, cancelled."
            if pending_task:
                self._task_message("assistant", message)
            else:
                self.window.add_assistant_message(message)
                self.store.add_message("assistant", message)
            self._set_state("idle")
            return
        self._set_state("thinking")
        result = await self.actions.execute(pending, confirmed=True)
        if pending_task:
            await self._render_task(result, pending, pending.raw)
        else:
            await self._render_action(result, pending)
            if not result.confirm:
                self._last_action = pending

    async def _render_action(
        self, result: ActionResult, intent: Intent
    ) -> None:
        if result.confirm:
            self._pending = intent
            body = result.markdown or result.confirm_hint
            if body:
                self.window.add_assistant_message(body)
                self.store.add_message("assistant", body)
            self.window.show_confirm(result.confirm_hint or "Are you sure?")
            self._set_state("idle")
            return

        # Sources only for explicit web search action results.
        if result.sources and intent.name == "web_search":
            self.window.set_sources(result.sources)
        else:
            self.window.set_sources([])
        if not result.silent:
            body = result.markdown or result.speech
            if body:
                self.window.add_assistant_message(body)
                self.store.add_message("assistant", body)
        if result.copy_to_clipboard:
            from .core import system

            system.clipboard_set(result.copy_to_clipboard)
        self._set_state("idle")

    # ------------------------------------------------------------------
    async def _scheduler_loop(self) -> None:
        llm_retry = 0
        while not self._shutting_down:
            try:
                await asyncio.sleep(5)
            except asyncio.CancelledError:
                raise
            try:
                rows = self.store.due_reminders()
            except Exception as exc:
                log.debug("reminder check failed: %s", exc)
                continue
            for row in rows:
                if row.get("kind") == "timer":
                    body = f"**Time's up** — {row['text'].replace(' timer', '')}."
                else:
                    body = f"**Reminder:** {row['text']}"
                self.window.add_assistant_message(body)
                self.store.add_message("assistant", body)

            # Keep trying to connect the LLM if it wasn't ready at startup
            # (for example when Ollama or LM Studio starts a little later).
            if not self.llm.available:
                llm_retry += 1
                if llm_retry >= 12:
                    llm_retry = 0
                    try:
                        if await self.llm.detect():
                            self.window.set_backend(self.llm.status_line)
                            await self.llm.warmup()
                    except Exception as exc:
                        log.debug("LLM retry failed: %s", exc)

    # ------------------------------------------------------------------
    async def shutdown(self, restart: bool = False) -> None:
        if self._shutting_down:
            return
        self._shutting_down = True
        log.info("Shutting down")
        try:
            self.hotkeys.stop()
            current = asyncio.current_task()
            tasks: list[asyncio.Task] = []
            if self._pipeline is not None and not self._pipeline.done():
                tasks.append(self._pipeline)
            tasks.extend(t for t in self._background if not t.done())
            for task in tasks:
                if task is not current:
                    task.cancel()
            if tasks:
                await asyncio.gather(
                    *(t for t in tasks if t is not current), return_exceptions=True
                )
            await self.llm.close()
            self.store.close()
        finally:
            self.window.prepare_quit()
            if restart:
                try:
                    from .main import relaunch

                    relaunch()
                except Exception:
                    log.exception("Restart failed")
            self._quit_event.set()
