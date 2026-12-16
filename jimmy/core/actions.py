"""Executes routed intents and produces chat + speech output."""
from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import subprocess
import urllib.parse
import webbrowser
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from ..config import Config
from ..core import appfinder, diagnostics, subtitles, system
from ..core.apps import AppCatalog, PROTECTED_PROCESSES
from ..core.cleaner import clean, format_bytes, report_markdown, scan
from ..core.models import Intent
from ..core.search import SearchService
from ..core.store import Store
from .timeparse import parse_reminder
from .weather import get_weather
from .speech_text import clean_for_speech
from .answers import AnswerService
from .learning import LearningService
from tools.system_exec import (
    PC_CONFIG_SCRIPT,
    fallback_pc_config,
    format_output,
    format_pc_config,
    enable_game_mode,
    heavy_processes,
    is_destructive,
    output_metric,
    parse_pc_config,
    run_powershell,
    run_powershell_smart,
    set_high_performance,
)

log = logging.getLogger(__name__)


@dataclass
class ActionResult:
    markdown: str = ""
    speech: str = ""
    sources: list[dict] = field(default_factory=list)
    confirm: bool = False
    confirm_hint: str = ""
    silent: bool = False
    copy_to_clipboard: str = ""
    metric: str = ""


def human_duration(seconds: float) -> str:
    seconds = int(max(0, seconds))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    parts = []
    if hours:
        parts.append(f"{hours} hour{'s' if hours != 1 else ''}")
    if minutes:
        parts.append(f"{minutes} minute{'s' if minutes != 1 else ''}")
    if secs and not hours:
        parts.append(f"{secs} second{'s' if secs != 1 else ''}")
    return " and ".join(parts) or "0 seconds"


def _nice_time(moment: datetime) -> str:
    return moment.strftime("%I:%M %p").lstrip("0")


class ActionRunner:
    def __init__(
        self,
        config: Config,
        store: Store,
        apps: AppCatalog,
        answers: AnswerService,
        search: SearchService | None = None,
        learning: LearningService | None = None,
    ) -> None:
        self.config = config
        self.store = store
        self.apps = apps
        self.answers = answers
        self.search = search
        self.learning = learning
        self.last_subtitle: subtitles.SubtitleFile | None = subtitles.load_last()
        self.last_scan = None
        self.last_scan_paths: list[str] = []
        self.last_found_app: dict | None = None
        self.last_target_app: dict | None = None

    def has_subtitle(self) -> bool:
        return self.last_subtitle is not None

    # ------------------------------------------------------------------
    async def execute(self, intent: Intent, confirmed: bool = False) -> ActionResult:
        name = intent.name
        args = intent.args
        handler = getattr(self, f"_do_{name}", None)
        if handler is None:
            return ActionResult(
                markdown="I'm not sure how to do that yet.",
                speech="I'm not sure how to do that yet.",
            )
        try:
            result = await handler(args, confirmed)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.exception("action %s failed", name)
            return ActionResult(
                markdown=f"That didn't work: `{exc}`",
                speech="Sorry, that didn't work.",
            )
        self._maybe_learn(intent, result)
        return result

    def _maybe_learn(self, intent: Intent, result: ActionResult) -> None:
        """Remember only actions that really ran and produced a measured result."""
        if self.learning is None or result.confirm or not result.metric:
            return
        text = (intent.raw or "").strip()
        if len(text) < 3:
            return
        if result.markdown.startswith(
            ("That didn't work", "I couldn't", "I'm not sure", "I don't have", "I need")
        ):
            return
        try:
            self.learning.memory.record(text, intent)
        except Exception:  # noqa: BLE001 - learning must never break an action
            log.debug("learning record failed", exc_info=True)

    # ------------------------------------------------------------------
    async def _do_help(self, args, confirmed) -> ActionResult:
        hotkey = (self.config.get("assistant.hotkey", "ctrl+j") or "").upper().replace("+", " + ")
        return ActionResult(
            markdown=(
                "**Things I can do**\n"
                "- **Apps** — open Chrome, close Spotify, switch to Word\n"
                "- **Web** — ask any question, search, or play something on YouTube\n"
                "- **PC** — volume, brightness, media keys, screenshots, clipboard, lock or sleep\n"
                "- **Power** — shut down or restart (I always ask first)\n"
                "- **Maintenance** — scan my PC, clean my PC, check PC health\n"
                "- **Notes** — take a note, show my notes, remind me to call mom at 6 pm\n"
                "- **Timers** — set a timer for 10 minutes\n"
                "- **Files** — find the file budget\n"
                "- **Subtitles** — download hindi subtitles for a movie (saved to Downloads)\n"
                f"\nPress **{hotkey}** to open the chat."
            ),
            speech=(
                "I can open apps, answer questions from the web, control volume, brightness and power, "
                "clean up your PC, and keep notes and reminders. Press Control J to open the chat."            ),
        )

    async def _do_thanks(self, args, confirmed) -> ActionResult:
        return ActionResult(markdown="Anytime.", speech="Anytime.")

    async def _do_self_learn(self, args, confirmed) -> ActionResult:
        if self.learning is None:
            return ActionResult(
                markdown=(
                    "I can't train without the local model. Start Ollama, then say "
                    "*learn from your mistakes* again."
                ),
                speech="I need the local model before I can train.",
                metric="learning unavailable",
            )
        report = await self.learning.run()
        return ActionResult(
            markdown=report.markdown(),
            speech=(
                f"Training finished. Held-out accuracy went from {report.before_pct} "
                f"to {report.after_pct} percent."
            ),
            metric=report.metric,
        )

    async def _do_learning_status(self, args, confirmed) -> ActionResult:
        if self.learning is None:
            return ActionResult(
                markdown="Learning memory is not available in this session.",
                speech="Learning memory is not available.",
                metric="learning unavailable",
            )
        total = self.store.learned_count()
        return ActionResult(
            markdown=self.learning.status_markdown(),
            speech=f"I have {total} validated examples in local memory.",
            metric=f"{total} learned examples",
        )

    async def _do_time(self, args, confirmed) -> ActionResult:
        now = datetime.now()
        spoken = f"It's {_nice_time(now)}."
        return ActionResult(markdown=f"**{_nice_time(now)}**", speech=spoken)

    async def _do_date(self, args, confirmed) -> ActionResult:
        now = datetime.now()
        spoken = now.strftime("Today is %A, %d %B %Y.")
        return ActionResult(markdown=f"**{now.strftime('%A, %d %B %Y')}**", speech=spoken)

    async def _do_math(self, args, confirmed) -> ActionResult:
        from .calc import calculate

        expression = (args.get("expression") or "").strip()
        result = calculate(expression) if expression else None
        if result is None:
            return ActionResult(
                markdown="I couldn't work that out. Try something like *what is 15% of 240*.",
                speech="I couldn't work that out.",
            )
        return ActionResult(markdown=f"**{result}**", speech=f"That's {result}.")

    # ------------------------------------------------------------------
    async def _do_weather(self, args, confirmed) -> ActionResult:
        city = (args.get("city") or "").strip()
        weather = await get_weather(city)
        if weather is None:
            return ActionResult(
                markdown="I couldn't reach the weather service. Check your connection and try again.",
                speech="I couldn't reach the weather service.",
            )
        return ActionResult(markdown=weather.markdown(), speech=weather.spoken())

    # ------------------------------------------------------------------
    async def _do_health(self, args, confirmed) -> ActionResult:
        data = await asyncio.to_thread(diagnostics.snapshot)
        return ActionResult(markdown=diagnostics.report_markdown(data), speech=diagnostics.spoken_summary(data))

    # ------------------------------------------------------------------
    async def _do_pc_specs(self, args, confirmed) -> ActionResult:
        """Read the real hardware through PowerShell CIM, with a Python fallback."""
        result = await asyncio.to_thread(run_powershell, PC_CONFIG_SCRIPT, timeout=30)
        source = "PowerShell CIM"
        data = parse_pc_config(result.stdout or "")
        note = ""
        if data is None:
            data = await asyncio.to_thread(fallback_pc_config)
            source = "Python fallback"
            note = "\n\n*PowerShell returned no structured data, so these values came from Python.*"
        body = format_pc_config(data) + note
        cpu = str(data.get("CPU") or "CPU")
        ram = data.get("RAMGB")
        gpus = data.get("GPUs") or []
        if isinstance(gpus, str):
            gpus = [gpus]
        gpu = ", ".join(str(item) for item in gpus) or "unknown graphics"
        speech = f"{cpu}"
        if ram:
            speech += f", {ram} GB RAM"
        speech += f", {gpu}."
        metric = f"{cpu} · {ram or '?'} GB RAM · {gpu} · {source}"
        return ActionResult(markdown=body, speech=speech, metric=metric)

    # ------------------------------------------------------------------
    async def _do_game_mode(self, args, confirmed) -> ActionResult:
        """Apply the real performance plan and Game Mode, then verify it."""
        plan_ok, plan_text = await asyncio.to_thread(set_high_performance)
        game_ok, game_text = await asyncio.to_thread(enable_game_mode)
        heavy = await asyncio.to_thread(heavy_processes, 5)
        lines = ["**Game mode**", ""]
        lines.append(
            f"- Power plan: {'**High performance**' if plan_ok else '**unchanged**'}  \n  `{plan_text}`"
        )
        lines.append(
            f"- Windows Game Mode: {'**on**' if game_ok else '**unchanged**'}  \n  `{game_text}`"
        )
        if heavy:
            lines.append("- Heaviest memory users right now:")
            for row in heavy:
                lines.append(
                    f"  - {row['name']} — {row['memory']}% RAM across {row['count']} process"
                    f"{'es' if row['count'] != 1 else ''}"
                )
        lines.append(
            "\nClose anything heavy before you play. I won't end processes without your confirmation."
        )
        return ActionResult(
            markdown="\n".join(lines),
            speech=(
                "High performance plan and Game Mode are on."
                if plan_ok and game_ok
                else "I changed what Windows allowed; the result is in the chat."
            ),
            metric=(
                f"high performance {'verified' if plan_ok else 'failed'} · "
                f"Game Mode {'on' if game_ok else 'failed'}"
            ),
        )

    # ------------------------------------------------------------------
    async def _do_powershell(self, args, confirmed) -> ActionResult:
        command = (args.get("command") or "").strip()
        if not command:
            return ActionResult(
                markdown=(
                    "Give me the PowerShell command after *run*, for example: "
                    "*run powershell Get-Process | Sort-Object CPU -Descending | Select-Object -First 5*."
                ),
                speech="Which PowerShell command should I run?",
                metric="no command supplied",
            )
        if is_destructive(command) and not confirmed:
            return ActionResult(
                confirm=True,
                confirm_hint="Run this command?",
                markdown=(
                    "**This PowerShell command can delete or stop something.**\n\n"
                    f"```powershell\n{command}\n```\n\n"
                    "Confirm and I'll run exactly that once."
                ),
                speech="This command can delete or stop something. Confirm and I'll run it.",
            )
        llm = getattr(self.answers, "llm", None)
        fallback = (self.config.get("llm.fallback_model", "") or "").strip() or None
        first, second = await run_powershell_smart(
            command, llm, confirmed=confirmed, fallback_model=fallback
        )
        body = format_output(first, second)
        if first.blocked:
            return ActionResult(
                markdown=body,
                speech="That command needs your confirmation first.",
                metric="blocked: confirmation required",
            )
        return ActionResult(
            markdown=body,
            speech="The command finished. The verified output is in the chat.",
            metric=output_metric(first, second),
        )

    # ------------------------------------------------------------------
    async def _do_ip_address(self, args, confirmed) -> ActionResult:
        info = await asyncio.to_thread(system.network_addresses)
        local = info.get("local") or []
        public = (info.get("public") or "").strip()

        if not local and not public:
            return ActionResult(
                markdown=(
                    "I couldn't read a network address. You may be offline, or the "
                    "network adapter is disabled."
                ),
                speech="I couldn't read your network address.",
            )

        lines: list[str] = []
        if public:
            lines.append(f"**Public IP:** `{public}`")
        if local:
            label = "Local IPs" if len(local) > 1 else "Local IP"
            joined = ", ".join(f"`{ip}`" for ip in local)
            lines.append(f"**{label}:** {joined}")
        if not public:
            lines.append("*I couldn't reach the internet to check the public IP.*")

        spoken = f"Your public IP is {public}." if public else "Here are your local network addresses."
        return ActionResult(markdown="\n\n".join(lines), speech=spoken)

    # ------------------------------------------------------------------
    async def _do_battery_status(self, args, confirmed) -> ActionResult:
        data = await asyncio.to_thread(system.battery)
        if not data:
            return ActionResult(
                markdown=(
                    "I couldn't read a battery level. This may be a desktop PC, or the "
                    "battery isn't exposed to Windows."
                ),
                speech="I couldn't read a battery level.",
            )
        percent = int(data.get("percent", 0))
        plugged = bool(data.get("plugged"))
        state = "plugged in" if plugged else "running on battery"
        return ActionResult(
            markdown=f"**Battery: {percent}%** — {state}.",
            speech=f"Battery is at {percent} percent and {state}.",
        )

    # ------------------------------------------------------------------
    async def _do_network_status(self, args, confirmed) -> ActionResult:
        info = await asyncio.to_thread(system.network_status)
        ssid = (info.get("ssid") or "").strip()
        state = (info.get("wifi_state") or "").strip()
        adapters = info.get("adapters") or []
        internet = bool(info.get("internet"))

        lines: list[str] = []
        if ssid:
            suffix = f" ({state})" if state else ""
            lines.append(f"**Wi-Fi:** {ssid}{suffix}")
        elif state:
            lines.append(f"**Wi-Fi:** {state}")
        if adapters:
            lines.append(f"**Active adapters:** {', '.join(adapters)}")
        lines.append("**Internet:** reachable" if internet else "**Internet:** not reachable")
        if not ssid and not adapters:
            lines.append("*I couldn't see an active network adapter.*")

        if internet:
            spoken = "You're online."
        else:
            spoken = "I can't reach the internet right now."
        return ActionResult(markdown="\n\n".join(lines), speech=spoken)

    # ------------------------------------------------------------------
    async def _do_latest_download(self, args, confirmed) -> ActionResult:
        action = (args.get("action") or "open").strip().lower()
        items = await asyncio.to_thread(system.recent_downloads, 5)
        if not items:
            return ActionResult(
                markdown=(
                    "I couldn't find any files in your **Downloads** folder. "
                    "If you just downloaded something, check the browser's downloads list."
                ),
                speech="I couldn't find any files in your Downloads folder.",
            )
        if action == "list":
            lines = ["**Recent downloads**", ""]
            lines.extend(f"- `{item['path']}`" for item in items)
            return ActionResult(
                markdown="\n".join(lines),
                speech=f"Your newest download is {items[0]['name']}.",
            )

        newest = items[0]
        opened = await asyncio.to_thread(system.open_path, newest["path"])
        if not opened:
            return ActionResult(
                markdown=f"I found `{newest['path']}` but Windows couldn't open it.",
                speech="I found the file but couldn't open it.",
            )
        return ActionResult(
            markdown=f"Opening **{newest['name']}**\n\n`{newest['path']}`",
            speech=f"Opening your latest download, {newest['name']}.",
        )

    # ------------------------------------------------------------------
    async def _do_minimize_window(self, args, confirmed) -> ActionResult:
        await asyncio.to_thread(system.minimize_window)
        return ActionResult(
            markdown="Minimized the active window.",
            speech="Minimized the window.",
        )

    async def _do_maximize_window(self, args, confirmed) -> ActionResult:
        await asyncio.to_thread(system.maximize_window)
        return ActionResult(
            markdown="Maximized the active window.",
            speech="Maximized the window.",
        )

    async def _do_switch_window(self, args, confirmed) -> ActionResult:
        reverse = bool(args.get("reverse"))
        await asyncio.to_thread(system.switch_window, reverse)
        direction = "previous" if reverse else "next"
        return ActionResult(
            markdown=f"Switched to the {direction} window.",
            speech=f"Switching to the {direction} window.",
        )

    async def _do_task_view(self, args, confirmed) -> ActionResult:
        await asyncio.to_thread(system.task_view)
        return ActionResult(
            markdown="Opened Task View.",
            speech="Opening Task View.",
        )

    async def _do_startup_list(self, args, confirmed) -> ActionResult:
        rows = await asyncio.to_thread(system.startup_apps)
        if not rows:
            return ActionResult(
                markdown="I didn't find any startup apps for this account.",
                speech="No startup apps found.",
            )
        enabled = sum(1 for row in rows if row["enabled"])
        lines = ["**Startup apps**", ""]
        lines += [
            f"- {row['name']} — {'on' if row['enabled'] else 'off'}" for row in rows
        ]
        lines += [
            "",
            f"{enabled} of {len(rows)} are on. Say `disable <app> at startup` or `enable <app> at startup`.",
        ]
        return ActionResult(
            markdown="\n".join(lines),
            speech=f"You have {len(rows)} startup apps; {enabled} are enabled.",
            metric=f"{enabled}/{len(rows)} startup apps enabled",
        )

    async def _do_startup_toggle(self, args, confirmed) -> ActionResult:
        name = (args.get("name") or "").strip()
        enabled = bool(args.get("enabled"))
        rows = await asyncio.to_thread(system.startup_apps)
        key = name.casefold()
        matches = [row for row in rows if row["name"].casefold() == key]
        if not matches:
            matches = [row for row in rows if key in row["name"].casefold()]
        if not matches:
            return ActionResult(
                markdown=f"I couldn't find **{name}** in startup apps. Say `list startup apps` to see them.",
                speech=f"I couldn't find {name} in startup apps.",
            )
        if len(matches) > 1 and not any(row["name"].casefold() == key for row in matches):
            names = ", ".join(row["name"] for row in matches[:5])
            return ActionResult(markdown=f"Which one? {names}", speech="Which one?")
        target = matches[0]["name"]
        ok, message = await asyncio.to_thread(system.set_startup_app, target, enabled)
        return ActionResult(
            markdown=message,
            speech=message if ok else "I couldn't change that startup app.",
            metric=f"{target} {'on' if enabled else 'off'}",
        )

    async def _do_end_heavy_apps(self, args, confirmed) -> ActionResult:
        if not confirmed:
            rows = await asyncio.to_thread(heavy_processes, 8)
            chosen = []
            for row in rows:
                name = row["name"].casefold()
                if name in PROTECTED_PROCESSES or name in {"python.exe", "pythonw.exe"}:
                    continue
                chosen.append(row)
                if len(chosen) == 5:
                    break
            if not chosen:
                return ActionResult(
                    markdown="Nothing heavy to close right now.",
                    speech="Nothing heavy to close right now.",
                )
            args["names"] = [row["name"] for row in chosen]
            detail = ", ".join(
                f"{row['name']} ({row['memory']}% RAM)" for row in chosen
            )
            return ActionResult(
                confirm=True,
                confirm_hint=f"End {len(chosen)} heavy apps?",
                markdown=f"**End these memory-heavy apps?**\n\n{detail}\n\nUnsaved work in them will be lost.",
                speech=f"I can close {len(chosen)} heavy apps. Shall I?",
            )

        names = args.get("names") or []
        if not names:
            return ActionResult(
                markdown="Say `end heavy apps` first so I know what to close.",
                speech="Say end heavy apps first.",
            )
        closed = []
        for name in names:
            ok, _ = await asyncio.to_thread(self.apps.close, name)
            if ok:
                closed.append(name)
        if not closed:
            return ActionResult(
                markdown="I couldn't close those apps. Windows may not allow it.",
                speech="I couldn't close those apps.",
            )
        label = ", ".join(closed)
        return ActionResult(
            markdown=f"Closed {label}.",
            speech=f"Closed {len(closed)} heavy apps.",
            metric=f"closed {label}",
        )

    # ------------------------------------------------------------------
    async def _do_mic_check(self, args, confirmed) -> ActionResult:
        from ..services import audio as audio_service

        status = await asyncio.to_thread(audio_service.ensure_input_ready)
        if not status.get("available"):
            return ActionResult(
                markdown=(
                    "I can't see a microphone. Check that it is connected, then allow "
                    "microphone access in **Settings → Privacy → Microphone**."
                ),
                speech="I can't see a microphone. Please check that it's connected.",
            )
        name = status.get("name") or "Your microphone"
        level = int(round(float(status.get("level", 0.0)) * 100))
        if status.get("repaired"):
            return ActionResult(
                markdown=f"**{name}** was muted in Windows — I turned it back on. Level: **{level}%**.",
                speech="Your microphone was muted. I turned it back on, so it's ready now.",
            )
        if status.get("muted"):
            return ActionResult(
                markdown=f"**{name}** is still muted in Windows. Unmute it in Sound settings.",
                speech="Your microphone is muted in Windows. Please unmute it in sound settings.",
            )
        if level < 5:
            return ActionResult(
                markdown=(
                    f"**{name}** is at **{level}%**, which is very low. "
                    "Raise the input level in Windows sound settings."
                ),
                speech="Your microphone level is very low. Please raise it in sound settings.",
            )
        return ActionResult(
            markdown=f"**{name}** is available and set to **{level}%**. It's ready.",
            speech="Your microphone is working and ready.",
        )

    # ------------------------------------------------------------------
    async def _do_volume_set(self, args, confirmed) -> ActionResult:
        level = int(args.get("level", 50))
        ok = await asyncio.to_thread(system.set_volume, level)
        if not ok:
            return ActionResult(markdown="I couldn't change the volume.", speech="I couldn't change the volume.")
        return ActionResult(markdown=f"Volume set to **{level}%**.", speech=f"Volume at {level} percent.")

    async def _do_volume_up(self, args, confirmed) -> ActionResult:
        level = await asyncio.to_thread(system.change_volume, 10)
        return self._volume_result(level)

    async def _do_volume_down(self, args, confirmed) -> ActionResult:
        level = await asyncio.to_thread(system.change_volume, -10)
        return self._volume_result(level)

    async def _do_volume_change(self, args, confirmed) -> ActionResult:
        delta = int(args.get("delta") or 0)
        level = await asyncio.to_thread(system.change_volume, delta)
        return self._volume_result(level)

    async def _do_volume_toggle(self, args, confirmed) -> ActionResult:
        muted = await asyncio.to_thread(system.toggle_mute)
        return ActionResult(
            markdown="Muted." if muted else "Sound on.",
            speech="Muted." if muted else "Sound on.",
        )

    def _volume_result(self, level: int) -> ActionResult:
        if level < 0:
            return ActionResult(markdown="I couldn't change the volume.", speech="I couldn't change the volume.")
        return ActionResult(markdown=f"Volume at **{level}%**.", speech=f"Volume at {level} percent.")

    async def _do_volume_mute(self, args, confirmed) -> ActionResult:
        await asyncio.to_thread(system.set_mute, True)
        return ActionResult(markdown="Muted.", speech="Muted.")

    async def _do_volume_unmute(self, args, confirmed) -> ActionResult:
        await asyncio.to_thread(system.set_mute, False)
        return ActionResult(markdown="Sound on.", speech="Sound on.")

    async def _do_volume_query(self, args, confirmed) -> ActionResult:
        level = await asyncio.to_thread(system.get_volume)
        if level < 0:
            return ActionResult(speech="I couldn't read the volume.")
        muted = await asyncio.to_thread(system.is_muted)
        suffix = " and muted" if muted else ""
        return ActionResult(markdown=f"Volume is **{level}%**{suffix}.", speech=f"Volume is at {level} percent{suffix}.")

    # ------------------------------------------------------------------
    async def _do_brightness_set(self, args, confirmed) -> ActionResult:
        level = int(args.get("level", 50))
        ok = await asyncio.to_thread(system.set_brightness, level)
        if not ok:
            return ActionResult(markdown="I couldn't change the brightness.", speech="I couldn't change the brightness.")
        return ActionResult(markdown=f"Brightness set to **{level}%**.", speech=f"Brightness at {level} percent.")

    async def _do_brightness_up(self, args, confirmed) -> ActionResult:
        return self._brightness_result(await asyncio.to_thread(system.change_brightness, 10))

    async def _do_brightness_down(self, args, confirmed) -> ActionResult:
        return self._brightness_result(await asyncio.to_thread(system.change_brightness, -10))

    async def _do_brightness_change(self, args, confirmed) -> ActionResult:
        delta = int(args.get("delta") or 0)
        return self._brightness_result(await asyncio.to_thread(system.change_brightness, delta))

    def _brightness_result(self, level: int) -> ActionResult:
        if level < 0:
            return ActionResult(markdown="I couldn't change the brightness.", speech="I couldn't change the brightness.")
        return ActionResult(markdown=f"Brightness at **{level}%**.", speech=f"Brightness at {level} percent.")

    async def _do_brightness_query(self, args, confirmed) -> ActionResult:
        level = await asyncio.to_thread(system.get_brightness)
        if level < 0:
            return ActionResult(speech="I couldn't read the brightness.")
        return ActionResult(markdown=f"Brightness is **{level}%**.", speech=f"Brightness is at {level} percent.")

    # ------------------------------------------------------------------
    async def _do_media_playpause(self, args, confirmed) -> ActionResult:
        await asyncio.to_thread(system.media, "playpause")
        return ActionResult(silent=True)

    async def _do_media_next(self, args, confirmed) -> ActionResult:
        await asyncio.to_thread(system.media, "next")
        return ActionResult(silent=True)

    async def _do_media_prev(self, args, confirmed) -> ActionResult:
        await asyncio.to_thread(system.media, "prev")
        return ActionResult(silent=True)

    async def _do_media_stop(self, args, confirmed) -> ActionResult:
        await asyncio.to_thread(system.media, "stop")
        return ActionResult(silent=True)

    async def _do_music(self, args, confirmed) -> ActionResult:
        target = self.apps.resolve("spotify")
        if target.kind != "unknown":
            ok, message, _ = await asyncio.to_thread(self.apps.open, "spotify")
            return ActionResult(markdown=message if ok else "", speech="Opening Spotify." if ok else "I couldn't open Spotify.")
        webbrowser.open("https://music.youtube.com")
        return ActionResult(markdown="Opening YouTube Music.", speech="Opening YouTube Music.")

    # ------------------------------------------------------------------
    async def _do_shutdown(self, args, confirmed) -> ActionResult:
        seconds = int(args.get("seconds") or 30)
        wait = human_duration(seconds) if args.get("seconds") else "30 seconds"
        if not confirmed and self.config.get("assistant.confirm_destructive", True):
            return ActionResult(
                confirm=True,
                confirm_hint=f"Shut down in {wait}?",
                markdown=f"**Shut down this PC in {wait}?**\n\nSay `cancel shutdown` to stop it.",
                speech="",
            )
        ok, message = await asyncio.to_thread(system.schedule_shutdown, seconds, False)
        return ActionResult(markdown=message, speech=message if ok else "")

    async def _do_restart(self, args, confirmed) -> ActionResult:
        seconds = int(args.get("seconds") or 30)
        wait = human_duration(seconds) if args.get("seconds") else "30 seconds"
        if not confirmed and self.config.get("assistant.confirm_destructive", True):
            return ActionResult(
                confirm=True,
                confirm_hint=f"Restart in {wait}?",
                markdown=f"**Restart this PC in {wait}?**\n\nSay `cancel shutdown` to stop it.",
            )
        ok, message = await asyncio.to_thread(system.schedule_shutdown, seconds, True)
        return ActionResult(markdown=message, speech=message if ok else "")

    async def _do_cancel_shutdown(self, args, confirmed) -> ActionResult:
        ok, message = await asyncio.to_thread(system.cancel_shutdown)
        return ActionResult(markdown=message, speech=message)

    async def _do_sleep(self, args, confirmed) -> ActionResult:
        hibernate = bool(args.get("hibernate"))
        ok, message = await asyncio.to_thread(system.sleep_pc, hibernate)
        return ActionResult(markdown=message, speech=message)

    async def _do_screen_off(self, args, confirmed) -> ActionResult:
        await asyncio.to_thread(system.turn_off_screen)
        return ActionResult(
            markdown="Screen off. Move the mouse or press a key to wake it.",
            speech="Turning off the screen.",
        )

    async def _do_lock(self, args, confirmed) -> ActionResult:
        ok, message = await asyncio.to_thread(system.lock_pc)
        return ActionResult(markdown=message, speech=message)

    async def _do_logoff(self, args, confirmed) -> ActionResult:
        if not confirmed:
            return ActionResult(
                confirm=True,
                confirm_hint="Sign out of Windows?",
                markdown="**Sign out of Windows?**\n\nMake sure you've saved your work.",
            )
        ok, message = await asyncio.to_thread(system.logoff)
        return ActionResult(markdown=message, speech=message)

    # ------------------------------------------------------------------
    async def _do_empty_recycle(self, args, confirmed) -> ActionResult:
        size, items = await asyncio.to_thread(system.recycle_bin_info)
        if items <= 0:
            return ActionResult(markdown="The recycle bin is already empty.", speech="The recycle bin is already empty.")
        if not confirmed:
            return ActionResult(
                confirm=True,
                confirm_hint=f"Permanently delete {format_bytes(size)}?",
                markdown=(
                    f"**Empty the recycle bin?**\n\nIt holds **{items}** items "
                    f"(**{format_bytes(size)}**). This can't be undone."
                ),
            )
        ok, message = await asyncio.to_thread(system.empty_recycle_bin)
        return ActionResult(
            markdown=f"Emptied the recycle bin — **{format_bytes(size)}** freed." if ok else message,
            speech=f"Recycle bin emptied. {format_bytes(size)} freed." if ok else message,
        )

    async def _do_clean_scan(self, args, confirmed) -> ActionResult:
        age = int(self.config.get("safety.clean_min_age_minutes", 10) or 10)
        report = await asyncio.to_thread(scan, age)
        self.last_scan = report
        self.last_scan_paths = [t.path for t in report.targets if t.files and t.path]
        total = format_bytes(report.total_size)
        return ActionResult(
            markdown=report_markdown(report, cleaned=False),
            speech=f"I found {total} of safe-to-delete junk across {report.total_files} files."
            if report.total_size
            else "I didn't find anything worth deleting.",
            metric=f"{total} across {report.total_files} files",
        )

    async def _do_clean(self, args, confirmed) -> ActionResult:
        age = int(self.config.get("safety.clean_min_age_minutes", 10) or 10)
        if not confirmed:
            report = await asyncio.to_thread(scan, age)
            self.last_scan = report
            if report.total_size == 0:
                return ActionResult(
                    markdown=report_markdown(report, cleaned=False),
                    speech="Nothing to clean — your PC is already tidy.",
                    metric="0 B junk",
                )
            return ActionResult(
                confirm=True,
                confirm_hint=f"Free {format_bytes(report.total_size)}?",
                markdown=report_markdown(report, cleaned=False)
                + "\n\n**Delete these files?** Only temp and cache folders are touched.",
                speech=f"I can free {format_bytes(report.total_size)}. Shall I clean it up?",
            )
        report = await asyncio.to_thread(clean, age)
        self.last_scan = None
        self.last_scan_paths = []
        total = format_bytes(report.total_size)
        return ActionResult(
            markdown=report_markdown(report, cleaned=True),
            speech=f"Cleaned {total}. Your PC should feel a little lighter.",
            metric=f"{total} freed from {report.total_files} files",
        )

    async def _do_delete_tracked(self, args, confirmed) -> ActionResult:
        """'delete them' after a scan: really remove the scanned junk."""
        if self.last_scan is None:
            return ActionResult(
                markdown=(
                    "I don't have a scan to act on yet. Say **scan my PC** first, "
                    "then **delete them**."
                ),
                speech="Scan your PC first, then I can delete what I found.",
            )
        age = int(self.config.get("safety.clean_min_age_minutes", 10) or 10)
        if not confirmed:
            total = format_bytes(self.last_scan.total_size)
            where = ""
            if self.last_scan_paths:
                listed = "\n".join(f"- `{path}`" for path in self.last_scan_paths[:6])
                where = f"\n\n**Folders I scanned:**\n{listed}"
            return ActionResult(
                confirm=True,
                confirm_hint=f"Delete {total} of junk?",
                markdown=(
                    f"**Delete the {total} I found?**\n\n"
                    f"That's {self.last_scan.total_files} files in temp and cache folders."
                    f"{where}"
                ),
                speech=f"I'll delete {total}. Confirm?",
            )
        report = await asyncio.to_thread(clean, age)
        self.last_scan = None
        self.last_scan_paths = []
        total = format_bytes(report.total_size)
        if report.total_files == 0:
            return ActionResult(
                markdown="Nothing was deleted — those files are already gone or in use.",
                speech="Nothing was deleted. Those files are already gone or in use.",
                metric="0 files deleted",
            )
        return ActionResult(
            markdown=report_markdown(report, cleaned=True),
            speech=f"Deleted {report.total_files} junk files and freed {total}.",
            metric=f"{report.total_files} files deleted · {total} freed",
        )

    # ------------------------------------------------------------------
    async def _do_screenshot(self, args, confirmed) -> ActionResult:
        ok, message, path = await asyncio.to_thread(system.screenshot)
        return ActionResult(markdown=message, speech=message if ok else message)

    async def _do_show_desktop(self, args, confirmed) -> ActionResult:
        await asyncio.to_thread(system.show_desktop)
        return ActionResult(silent=True)

    async def _do_new_tab(self, args, confirmed) -> ActionResult:
        await asyncio.to_thread(system.new_tab)
        return ActionResult(silent=True)

    async def _do_close_tab(self, args, confirmed) -> ActionResult:
        await asyncio.to_thread(system.close_tab)
        return ActionResult(silent=True)

    async def _do_browser_shortcut(self, args, confirmed) -> ActionResult:
        action = (args.get("action") or "").strip().lower()
        await asyncio.to_thread(system.browser_shortcut, action)
        labels = {
            "back": "Went back a page.",
            "forward": "Went forward a page.",
            "next_tab": "Switched to the next tab.",
            "prev_tab": "Switched to the previous tab.",
            "refresh": "Refreshed the page.",
            "reopen_tab": "Reopened the last closed tab.",
            "bookmark": "Bookmarked this page.",
            "find": "Opened find on this page.",
            "zoom_in": "Zoomed in.",
            "zoom_out": "Zoomed out.",
            "zoom_reset": "Reset the zoom.",
        }
        message = labels.get(action, "Done.")
        return ActionResult(markdown=message, speech=message, metric=f"sent {action} shortcut")

    async def _do_private_window(self, args, confirmed) -> ActionResult:
        browser = (args.get("browser") or "").strip() or "chrome"
        if browser.lower() in {"chrome", "google chrome"}:
            chrome = next(
                (
                    p for p in (
                        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
                        os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
                    )
                    if os.path.exists(p)
                ),
                None,
            )
            try:
                if chrome:
                    subprocess.Popen([chrome, "--incognito"])
                else:
                    subprocess.Popen("start chrome --incognito", shell=True)
            except Exception:
                return ActionResult(
                    markdown="I couldn't open Chrome in Incognito mode.",
                    speech="I couldn't open Chrome in Incognito mode.",
                    metric="chrome incognito failed",
                )
            return ActionResult(
                markdown="Opened Chrome in Incognito mode.",
                speech="Opened Chrome in Incognito mode.",
                metric="opened chrome --incognito",
            )
        ok = await asyncio.to_thread(self.apps.open_private, browser)
        if not ok:
            return ActionResult(
                markdown="I couldn't open a private window. Is a browser installed?",
                speech="I couldn't open a private window.",
            )
        return ActionResult(
            markdown=f"Opening a private **{browser.title()}** window.",
            speech="Opening a private window.",
        )

    # ------------------------------------------------------------------
    async def _do_clipboard_read(self, args, confirmed) -> ActionResult:
        text = await asyncio.to_thread(system.clipboard_get)
        if not text.strip():
            return ActionResult(markdown="Your clipboard is empty.", speech="Your clipboard is empty.")
        clipped = text.strip()
        if len(clipped) > 2500:
            clipped = clipped[:2500] + "…"
        return ActionResult(
            markdown=f"**Clipboard**\n\n> {clipped.replace(chr(10), chr(10) + '> ')}",
            speech=clean_for_speech(text, 380) or "Your clipboard has some text.",
        )

    async def _do_clipboard_copy(self, args, confirmed) -> ActionResult:
        text = (args.get("text") or "").strip()
        if not text:
            return ActionResult(markdown="There was nothing to copy.", speech="There was nothing to copy.")
        ok = await asyncio.to_thread(system.clipboard_set, text)
        return ActionResult(
            markdown="Copied to your clipboard." if ok else "I couldn't write to the clipboard.",
            speech="Copied." if ok else "I couldn't write to the clipboard.",
        )

    async def _do_clipboard_clear(self, args, confirmed) -> ActionResult:
        ok = await asyncio.to_thread(system.clipboard_set, "")
        return ActionResult(markdown="Clipboard cleared.", speech="Clipboard cleared." if ok else "I couldn't clear it.")

    async def _do_telegram_alert(self, args, confirmed) -> ActionResult:
        from tools import telegram_bridge

        text = (args.get("text") or "Notification from Jimmy").strip()
        ok = await asyncio.to_thread(telegram_bridge.send_telegram_alert, text)
        if ok:
            return ActionResult(
                markdown="Sent that to your phone on Telegram.",
                speech="Sent to your phone.",
            )
        return ActionResult(
            markdown="Add TELEGRAM_BOT_TOKEN & TELEGRAM_USER_ID in .env to reach your phone.",
            speech="Telegram isn't set up yet.",
        )

    async def _do_clipboard_summarize(self, args, confirmed) -> ActionResult:
        text = await asyncio.to_thread(system.clipboard_get)
        if not text.strip():
            return ActionResult(markdown="Your clipboard is empty.", speech="Your clipboard is empty.")
        if not self.answers.llm.available:
            return ActionResult(
                markdown="Connect a language model (Ollama or an API key) and I can summarise your clipboard.",
                speech="Connect a language model and I can summarise that.",
            )
        summary = await self.answers.transform_text(
            text, "Summarise the following in at most four short sentences, plain English, no markdown."
        )
        return ActionResult(markdown=summary, speech=clean_for_speech(summary, 420))

    async def _do_clipboard_fix(self, args, confirmed) -> ActionResult:
        text = await asyncio.to_thread(system.clipboard_get)
        if not text.strip():
            return ActionResult(markdown="Your clipboard is empty.", speech="Your clipboard is empty.")
        if not self.answers.llm.available:
            return ActionResult(
                markdown="Connect a language model (Ollama or an API key) and I can fix up your clipboard text.",
                speech="Connect a language model and I can fix that text.",
            )
        fixed = await self.answers.transform_text(
            text,
            "Fix spelling, grammar and clarity in the following text. Keep the meaning, tone and language. "
            "Return only the corrected text.",
        )
        await asyncio.to_thread(system.clipboard_set, fixed)
        return ActionResult(
            markdown=f"**Fixed and copied to your clipboard**\n\n{fixed[:2500]}",
            speech="Fixed, and copied to your clipboard.",
        )

    # ------------------------------------------------------------------
    async def _do_note_add(self, args, confirmed) -> ActionResult:
        text = (args.get("text") or "").strip()
        if not text:
            return ActionResult(markdown="What should the note say?", speech="What should the note say?")
        self.store.add_note(text)
        return ActionResult(markdown=f"**Noted:** {text}", speech="Noted.")

    async def _do_note_list(self, args, confirmed) -> ActionResult:
        notes = self.store.notes(20)
        if not notes:
            return ActionResult(markdown="You have no notes yet.", speech="You have no notes yet.")
        lines = ["**Your notes**", ""]
        for note in notes:
            stamp = datetime.fromtimestamp(note["created"]).strftime("%d %b")
            lines.append(f"- {note['text']}  \n  *{stamp}*")
        return ActionResult(markdown="\n".join(lines), speech=f"You have {len(notes)} notes.")

    async def _do_note_clear(self, args, confirmed) -> ActionResult:
        self.store.clear_notes()
        return ActionResult(markdown="All notes cleared.", speech="All notes cleared.")

    # ------------------------------------------------------------------
    async def _do_reminder_add(self, args, confirmed) -> ActionResult:
        text = (args.get("text") or "").strip()
        task, due = parse_reminder(text)
        if due is None:
            return ActionResult(
                markdown=(
                    "I need a time for that. Try:\n"
                    "- *remind me to call mom at 6 pm*\n"
                    "- *remind me to stretch in 20 minutes*"
                ),
                speech="Tell me when, for example: remind me to call mom at six p m.",
            )
        self.store.add_reminder(task, due.timestamp(), "reminder")
        when = due.strftime("%a %d %b at %I:%M %p").replace(" 0", " ")
        if task.lower().startswith("alarm"):
            return ActionResult(
                markdown=f"**Alarm set** for {when}.",
                speech=f"Alarm set for {when}.",
            )
        return ActionResult(markdown=f"**Reminder set** for {when}: {task}", speech=f"Okay, I'll remind you {when.replace(' at ', ' at ')}.")

    async def _do_reminder_list(self, args, confirmed) -> ActionResult:
        rows = self.store.list_reminders()
        if not rows:
            return ActionResult(markdown="You have no reminders.", speech="You have no reminders.")
        lines = ["**Upcoming reminders**", ""]
        for row in rows:
            due = datetime.fromtimestamp(row["due"]).strftime("%a %d %b, %I:%M %p").replace(" 0", " ")
            lines.append(f"- {row['text']} — *{due}*")
        return ActionResult(markdown="\n".join(lines), speech=f"You have {len(rows)} reminders coming up.")

    async def _do_timer_set(self, args, confirmed) -> ActionResult:
        seconds = int(args.get("seconds") or 0)
        if seconds <= 0:
            return ActionResult(
                markdown="How long should the timer be? For example: *set a timer for 10 minutes*.",
                speech="How long should the timer be?",
            )
        due = datetime.now().timestamp() + seconds
        label = human_duration(seconds)
        self.store.add_reminder(f"{label} timer", due, "timer")
        return ActionResult(markdown=f"**Timer set** for {label}.", speech=f"Timer set for {label}.")

    async def _do_timer_cancel(self, args, confirmed) -> ActionResult:
        kind = (args.get("kind") or "timer").strip().lower()
        if kind == "alarm":
            count = self.store.cancel_reminders("reminder", text_prefix="alarm")
            label = "alarm"
        elif kind == "reminder":
            count = self.store.cancel_reminders("reminder", text_prefix="alarm")
            cancelled_alarms = count
            count = self.store.cancel_reminders("reminder") - cancelled_alarms
            label = "reminder"
        else:
            count = self.store.cancel_reminders("timer")
            label = "timer"
        if count <= 0:
            return ActionResult(
                markdown=f"You have no active {label}s to cancel.",
                speech=f"You have no active {label}s.",
                metric=f"0 {label}s cancelled",
            )
        return ActionResult(
            markdown=f"Cancelled **{count}** {label}{'s' if count != 1 else ''}.",
            speech=f"Cancelled {count} {label}{'s' if count != 1 else ''}.",
            metric=f"{count} {label}s cancelled",
        )

    # ------------------------------------------------------------------
    async def _do_open_app(self, args, confirmed) -> ActionResult:
        name = (args.get("name") or "").strip()
        if not name:
            return ActionResult(markdown="Which app should I open?", speech="Which app should I open?")
        ok, message, target = await asyncio.to_thread(self.apps.open, name)
        if not ok:
            # Some desktop apps also run in a browser (Spotify, Teams, ...).
            from ..core.apps import web_app_url

            web = web_app_url(name)
            if web and await asyncio.to_thread(system.open_url, web):
                label = name.title()
                return ActionResult(
                    markdown=f"**{label}** isn't installed, so I opened it in your browser.",
                    speech=f"Opening {name} in your browser.",
                    metric=f"opened web app {web}",
                )
            return ActionResult(
                markdown=(
                    f"I couldn't find **{name}** installed.\n\n"
                    "Try the exact app name, or say *search for " + name + "*."
                ),
                speech=f"I couldn't find {name} installed.",
                metric="app not found",
            )
        if target.kind == "uri" and str(target.target).startswith("ms-settings:"):
            hint = (
                " You can also say `disable <app> at startup`."
                if "startupapps" in str(target.target)
                else " Use the toggle in the window that just opened."
            )
            return ActionResult(
                markdown=f"**Opening {target.display}.**{hint}",
                speech=f"Opening {target.display} settings.",
                metric=f"opened {target.target}",
            )
        return ActionResult(
            markdown=message,
            speech=f"Opening {target.display}.",
            metric=f"opened {target.target}",
        )

    async def _do_close_app(self, args, confirmed) -> ActionResult:
        name = (args.get("name") or "").strip()
        ok, message = await asyncio.to_thread(self.apps.close, name)
        return ActionResult(markdown=message, speech=message)

    async def _do_focus_app(self, args, confirmed) -> ActionResult:
        name = (args.get("name") or "").strip()
        ok = await asyncio.to_thread(self.apps.focus, name)
        if ok:
            return ActionResult(markdown=f"Switched to **{name}**.", speech=f"Switching to {name}.")
        return ActionResult(markdown=f"I couldn't find an open window for **{name}**.", speech=f"I couldn't find {name} open.")

    async def _do_open_url(self, args, confirmed) -> ActionResult:
        url = (args.get("url") or "").strip()
        browser = (args.get("browser") or "").strip()
        site = (args.get("site") or "").strip()
        page = (args.get("page") or "").strip()
        if not url:
            return ActionResult(markdown="Which link should I open?", speech="Which link should I open?")
        if not browser:
            if url.startswith("chrome://"):
                browser = "chrome"
            elif url.startswith("edge://"):
                browser = "edge"

        opened_in_browser = False
        if browser:
            opened_in_browser = await asyncio.to_thread(
                self.apps.open_in_browser, url, browser
            )
        ok = opened_in_browser or await asyncio.to_thread(system.open_url, url)
        if not ok:
            return ActionResult(
                markdown="I couldn't open that link.",
                speech="I couldn't open that link.",
                metric="browser open failed",
            )

        if page and site and page != site:
            where = f"the **{page}** page on **{site}**"
        elif browser and opened_in_browser:
            where = f"**{site or url}** in **{browser.title()}**"
        else:
            where = f"**{url}**"
        return ActionResult(
            markdown=f"Opening {where}.",
            speech=(
                f"Opening the {page} page on {site}."
                if page and site and page != site
                else "Opening it."
            ),
        )

    async def _do_open_page(self, args, confirmed) -> ActionResult:
        page = (args.get("page") or "").strip() or "that"
        if page in {"this", "that", "it"}:
            return ActionResult(
                markdown=(
                    "I don't have a page open yet. Open a site first, then say "
                    "*open this page in chrome* or *in this open the login page*."
                ),
                speech="I don't have a page open yet.",
            )
        return ActionResult(
            markdown=(
                f"Which website should I open the **{page}** page on?\n\n"
                f"Try *open the {page} page in github*."
            ),
            speech=f"Which website should I open the {page} page on?",
        )

    async def _do_google(self, args, confirmed) -> ActionResult:
        query = (args.get("query") or "").strip()
        browser = (args.get("browser") or "").strip()
        if browser:
            url = "https://www.google.com/search?q=" + urllib.parse.quote_plus(query)
            ok = await asyncio.to_thread(self.apps.open_in_browser, url, browser)
            if not ok:
                await asyncio.to_thread(system.open_url, url)
            return ActionResult(
                markdown=f"Searching Google for **{query}** in **{browser.title()}**.",
                speech="Here you go.",
                metric=f"opened Google search for {query} in {browser}",
            )
        await asyncio.to_thread(system.google_search, query)
        return ActionResult(
            markdown=f"Searching Google for **{query}**.",
            speech="Here you go.",
            metric=f"opened Google search for {query}",
        )

    async def _do_search_internet(self, args, confirmed) -> ActionResult:
        """A real live web search, or a real browser search page when no query is given."""
        query = (args.get("query") or "").strip()
        if not query and self.search is not None:
            # Bare "can you search the internet?" — open a real search page instead
            # of pretending we searched for something the user never asked for.
            opened = await asyncio.to_thread(
                system.open_url, "https://duckduckgo.com/"
            )
            return ActionResult(
                markdown=(
                    "Yes — I opened a live web search in your browser. "
                    "Tell me what to look up, for example *search the web for today's news*."
                    if opened
                    else "Yes, but I couldn't open your browser just now."
                ),
                speech="Yes. I opened a web search in your browser."
                if opened
                else "I couldn't open your browser just now.",
                metric="browser search page opened" if opened else "browser open failed",
            )
        if not query:
            return ActionResult(
                markdown="What should I search the web for?",
                speech="What should I search for?",
                metric="no query",
            )
        bundle = None
        if self.search is not None:
            bundle = await self.search.search(query)
        if bundle is None or not (bundle.results or bundle.instant):
            url = "https://duckduckgo.com/?q=" + urllib.parse.quote_plus(query)
            opened = await asyncio.to_thread(system.open_url, url)
            return ActionResult(
                markdown=(
                    f"I couldn't pull results directly, so I opened a live search for "
                    f"**{query}** in your browser."
                ),
                speech=f"I opened a web search for {query} in your browser.",
                metric="browser search opened" if opened else "search failed",
            )
        lines = [f"**Web results for “{query}”**", ""]
        if bundle.instant:
            lines.append(f"{bundle.instant}\n")
        for index, result in enumerate(bundle.results[:3], start=1):
            snippet = (result.snippet or "").strip()
            if len(snippet) > 220:
                snippet = snippet[:217].rstrip() + "…"
            lines.append(f"{index}. [{result.title}]({result.url})")
            if snippet:
                lines.append(f"   {snippet}")
        return ActionResult(
            markdown="\n".join(lines),
            speech=f"Here are the top results for {query}.",
            metric=f"{min(3, len(bundle.results))} web results",
            sources=[
                {
                    "title": result.title,
                    "url": result.url,
                    "domain": urllib.parse.urlparse(result.url).netloc.removeprefix("www."),
                }
                for result in bundle.results[:3]
            ],
        )

    async def _do_youtube(self, args, confirmed) -> ActionResult:
        query = (args.get("query") or "").strip()
        autoplay = bool(args.get("autoplay"))
        await asyncio.to_thread(system.youtube_search, query, autoplay)
        if autoplay:
            return ActionResult(
                markdown=f"Playing **{query}** on YouTube (best match).",
                speech=f'Playing "{query}" on YouTube.',
                metric=f"opened YouTube autoplay for {query}",
            )
        return ActionResult(
            markdown=f"Searching YouTube for **{query}**.",
            speech="Opening YouTube.",
            metric=f"opened YouTube search for {query}",
        )

    async def _do_spotify(self, args, confirmed) -> ActionResult:
        query = (args.get("query") or "").strip()
        target = self.apps.resolve("spotify")
        if target.kind != "unknown":
            await asyncio.to_thread(self.apps.open, "spotify")
        await asyncio.to_thread(system.spotify_search, query)
        return ActionResult(
            markdown=f"Looking for **{query}** on Spotify.",
            speech="Opening on Spotify.",
            metric=f"opened Spotify search for {query}",
        )

    async def _do_find_file(self, args, confirmed) -> ActionResult:
        query = (args.get("query") or "").strip()
        query = re.sub(
            r"\s+(?:on|in)\s+(?:my\s+|this\s+|the\s+)?(?:pc|computer|laptop|system|fc)$",
            "",
            query,
            flags=re.IGNORECASE,
        ).strip()
        if not query:
            return ActionResult(markdown="What file should I look for?", speech="What file should I look for?")
        results = await asyncio.to_thread(system.find_files, query, 20)
        if not results:
            # "find stremio" may be an installed app rather than a file.
            app_matches = await asyncio.to_thread(appfinder.find_app, query, 5)
            if app_matches:
                return await self._do_find_app({"name": query}, confirmed)
            return ActionResult(
                markdown=(
                    f"I couldn't find a file or installed app matching **{query}**."
                ),
                speech="I couldn't find that file or app.",
                metric="0 file or app matches",
            )
        shown = results[:8]
        lines = [f"**Files matching “{query}”**", ""]
        for path in shown:
            name = os.path.basename(path)
            folder = os.path.dirname(path)
            lines.append(f"- **{name}**  \n  `{folder}`")
        if len(results) > len(shown):
            lines.append(f"\n*…and {len(results) - len(shown)} more.*")
        top_name = os.path.basename(results[0])
        return ActionResult(
            markdown="\n".join(lines),
            speech=f"I found {len(results)} matches. The first is {top_name}.",
            metric=f"{len(results)} file matches",
        )

    async def _do_find_app(self, args, confirmed) -> ActionResult:
        name = (args.get("name") or "").strip()
        if not name:
            return ActionResult(markdown="Which app should I look for?", speech="Which app should I look for?")
        matches = await asyncio.to_thread(appfinder.find_app, name, 10)
        if not matches:
            return ActionResult(
                markdown=(
                    f"I checked the Windows uninstall registry, Program Files, AppData and the "
                    f"Start Menu and found no installed app matching **{name}**."
                ),
                speech=f"I couldn't find {name} installed on this PC.",
                metric="0 installed-app matches",
            )
        self.last_found_app = matches[0]
        self.last_target_app = matches[0]
        lines = [f"**Installed matches for “{name}”**", ""]
        for match in matches[:5]:
            version = f" · v{match['version']}" if match.get("version") else ""
            lines.append(
                f"- **{match['name']}**{version}  \n  `{match['path']}`  \n"
                f"  *{match['kind']} · {match['source']}*"
            )
        if len(matches) > 5:
            lines.append(f"\n*…and {len(matches) - 5} more.*")
        top = matches[0]
        lines.append(
            f"\nI found it at `{top['path']}`."
            + (" Say *uninstall it* if you want it removed." if top.get("uninstall") or top["kind"] == "installed" else "")
        )
        return ActionResult(
            markdown="\n".join(lines),
            speech=f"I found {top['name']} at {top['path']}.",
            metric=f"{len(matches)} installed-app matches · {top['path']}",
        )

    async def _do_uninstall_app(self, args, confirmed) -> ActionResult:
        name = (args.get("name") or "").strip()
        if not name and self.last_target_app is not None:
            name = (self.last_target_app.get("name") or "").strip()
        if not name:
            return ActionResult(markdown="Which app should I uninstall?", speech="Which app should I uninstall?")
        match = await asyncio.to_thread(appfinder.find_uninstaller, name)
        if match is None:
            return ActionResult(
                markdown=(
                    f"I couldn't find an installed app matching **{name}**, so I won't guess. "
                    "Say *find " + name + " on my PC* and I'll show you what is really installed."
                ),
                speech=f"I couldn't find {name} installed. I won't guess.",
                metric="no matching uninstaller",
            )
        label = match.get("name") or name
        if not confirmed:
            command = (match.get("uninstall") or "").strip()
            lines = [f"**Uninstall {label}?**", ""]
            if match.get("version"):
                lines.append(f"Version: **{match['version']}**")
            if match.get("location"):
                lines.append(f"Location: `{match['location']}`")
            if command:
                lines.append(f"Uninstaller: `{command}`")
            lines.append("\nThis opens the app's own uninstaller. I'll only launch the real one.")
            return ActionResult(
                confirm=True,
                confirm_hint=f"Uninstall {label}?",
                markdown="\n".join(lines),
                speech=f"Uninstall {label}? Confirm and I'll launch its real uninstaller.",
            )
        ok, message = await asyncio.to_thread(appfinder.launch_uninstaller, match)
        if not ok:
            return ActionResult(
                markdown=f"I couldn't start the uninstaller: {message}",
                speech="I couldn't start the uninstaller.",
                metric="uninstaller failed to start",
            )
        return ActionResult(
            markdown=(
                f"**Uninstaller launched for {label}.**\n\n{message}\n\n"
                "Follow the app's own prompts to finish removing it."
            ),
            speech=f"I launched the real uninstaller for {label}. Follow its prompts to finish.",
            metric=f"launched {match.get('uninstall') or 'uninstaller'}",
        )

    async def _do_do_last(self, args, confirmed) -> ActionResult:
        """'uninstall it' / 'delete them' — continue the previous find/scan."""
        prefer = (args.get("prefer") or "").strip().lower()
        app = self.last_target_app or self.last_found_app
        app_name = (app.get("name") or "") if app else ""
        if prefer == "scan" and self.last_scan is not None:
            return await self._do_delete_tracked({}, confirmed)
        if prefer == "app" and app_name:
            return await self._do_uninstall_app({"name": app_name}, confirmed)
        if app_name:
            return await self._do_uninstall_app({"name": app_name}, confirmed)
        if self.last_scan is not None:
            return await self._do_delete_tracked({}, confirmed)
        return ActionResult(
            markdown=(
                "I don't have a pending action. Ask me to *scan my PC* or *find an app*, "
                "then say *do that*."
            ),
            speech="I don't have a pending action to continue.",
            metric="no pending action",
        )

    async def _do_list_folder(self, args, confirmed) -> ActionResult:
        folder = (args.get("folder") or "").strip()
        base = self._resolve_folder_location(folder) if folder else None
        if base is None:
            return ActionResult(
                markdown=f"I couldn't find a folder called **{folder}**.",
                speech=f"I couldn't find a folder called {folder}.",
                metric="folder not found",
            )
        ok, entries, total = await asyncio.to_thread(system.list_folder, str(base), 30)
        if not ok:
            return ActionResult(
                markdown=f"I couldn't read `{base}`.",
                speech="I couldn't read that folder.",
                metric="folder unreadable",
            )
        if total == 0:
            return ActionResult(
                markdown=f"`{base}` is empty.",
                speech=f"{base.name} is empty.",
                metric="0 entries",
            )
        lines = [f"**{base}** — {total} entries", ""]
        for entry in entries:
            if entry["dir"]:
                lines.append(f"- 📁 **{entry['name']}**")
            else:
                lines.append(f"- {entry['name']} — {format_bytes(entry['size'])}")
        if total > len(entries):
            lines.append(f"\n*…and {total - len(entries)} more.*")
        return ActionResult(
            markdown="\n".join(lines),
            speech=f"{base.name} has {total} entries.",
            metric=f"{total} entries in {base}",
        )

    async def _do_open_file(self, args, confirmed) -> ActionResult:
        query = (args.get("query") or "").strip().strip("\"'")
        if not query:
            return ActionResult(markdown="Which file should I open?", speech="Which file should I open?")

        expanded = os.path.expandvars(os.path.expanduser(query))
        direct = Path(expanded)
        if direct.is_file():
            matches = [str(direct)]
        else:
            matches = await asyncio.to_thread(system.find_files, query, 20)
        if not matches:
            return ActionResult(
                markdown=(
                    f"I couldn't find **{query}** in your Desktop, Documents, Downloads, "
                    "Pictures, Videos or Music folders. Check the name, or give me the full path."
                ),
                speech=f"I couldn't find {query}.",
            )

        wanted = Path(query).name.lower()
        exact = [path for path in matches if Path(path).name.lower() == wanted]
        chosen = (exact or matches)[0]
        ok = await asyncio.to_thread(system.open_path, chosen)
        if not ok:
            return ActionResult(
                markdown=f"I found `{chosen}` but Windows couldn't open it.",
                speech="I found the file but couldn't open it.",
            )

        lines = [f"Opening **{Path(chosen).name}**", "", f"`{chosen}`"]
        if len(matches) > 1:
            others = [path for path in matches if path != chosen][:4]
            lines.append("")
            lines.append(
                f"*I found {len(matches)} matches and opened the first. Others:*"
            )
            lines.extend(f"- `{path}`" for path in others)
        return ActionResult(
            markdown="\n".join(lines),
            speech=f"Opening {Path(chosen).name}.",
        )

    async def _do_create_folder(self, args, confirmed) -> ActionResult:
        name = (args.get("name") or "").strip()
        location = (args.get("location") or "").strip()
        if not name:
            return ActionResult(
                markdown="What should the folder be called? For example: *create a folder called notes on my desktop*.",
                speech="What should the folder be called?",
            )
        safe = re.sub(r'[<>:"/\\|?*]', "", name).strip(" .")
        if not safe:
            return ActionResult(
                markdown="That folder name isn't valid. Try letters, numbers, spaces, hyphens or underscores.",
                speech="That folder name isn't valid.",
            )
        base = self._resolve_folder_location(location)
        if base is None:
            return ActionResult(
                markdown=(
                    f"I couldn't find a folder called **{location}**. Try *on my desktop*, "
                    "*in documents*, or give me a full path."
                ),
                speech=f"I couldn't find a folder called {location}.",
            )
        target = base / safe
        if target.exists():
            return ActionResult(
                markdown=f"That folder already exists: `{target}`",
                speech="That folder already exists.",
            )
        try:
            target.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            return ActionResult(
                markdown=f"I couldn't create the folder: `{exc}`",
                speech="I couldn't create that folder.",
            )
        await asyncio.to_thread(system.reveal_in_explorer, str(target))
        return ActionResult(
            markdown=f"**Folder created**\n\n`{target}`",
            speech=f"Created the folder {safe}.",
        )

    async def _find_source_file(self, query: str) -> Path | None:
        cleaned = (query or "").strip().strip("\"'")
        if not cleaned:
            return None
        direct = Path(os.path.expandvars(os.path.expanduser(cleaned)))
        if direct.is_file():
            return direct
        matches = await asyncio.to_thread(system.find_files, cleaned, 20)
        if not matches:
            return None
        wanted = Path(cleaned).name.lower()
        exact = [path for path in matches if Path(path).name.lower() == wanted]
        return Path((exact or matches)[0])

    async def _do_copy_file(self, args, confirmed) -> ActionResult:
        source = (args.get("source") or "").strip()
        destination = (args.get("destination") or "").strip()
        src = await self._find_source_file(source)
        if src is None:
            return ActionResult(
                markdown=f"I couldn't find **{source}**. Check the name, or give me the full path.",
                speech=f"I couldn't find {source}.",
            )
        base = self._resolve_folder_location(destination)
        if base is None:
            return ActionResult(
                markdown=(
                    f"I couldn't find a folder called **{destination}**. Try *to my desktop*, "
                    "*to documents*, or give me a full path."
                ),
                speech=f"I couldn't find a folder called {destination}.",
            )
        target = base / src.name
        if target.exists():
            return ActionResult(
                markdown=f"**{target.name}** already exists in `{base}`. I won't overwrite it.",
                speech=f"{target.name} already exists there.",
            )
        try:
            await asyncio.to_thread(shutil.copy2, str(src), str(target))
        except OSError as exc:
            return ActionResult(
                markdown=f"I couldn't copy the file: `{exc}`",
                speech="I couldn't copy that file.",
            )
        await asyncio.to_thread(system.reveal_in_explorer, str(target))
        return ActionResult(
            markdown=f"**Copied** `{src}`\n\n**to** `{target}`",
            speech=f"Copied {src.name} to {base.name}.",
        )

    async def _do_move_file(self, args, confirmed) -> ActionResult:
        source = (args.get("source") or "").strip()
        destination = (args.get("destination") or "").strip()
        src = await self._find_source_file(source)
        if src is None:
            return ActionResult(
                markdown=f"I couldn't find **{source}**. Check the name, or give me the full path.",
                speech=f"I couldn't find {source}.",
            )
        base = self._resolve_folder_location(destination)
        if base is None:
            return ActionResult(
                markdown=(
                    f"I couldn't find a folder called **{destination}**. Try *to my desktop*, "
                    "*to documents*, or give me a full path."
                ),
                speech=f"I couldn't find a folder called {destination}.",
            )
        target = base / src.name
        if target == src:
            return ActionResult(markdown="That file is already in that folder.", speech="It's already there.")
        if target.exists():
            return ActionResult(
                markdown=f"**{target.name}** already exists in `{base}`. I won't overwrite it.",
                speech=f"{target.name} already exists there.",
            )
        if not confirmed and self.config.get("assistant.confirm_destructive", True):
            return ActionResult(
                confirm=True,
                confirm_hint=f"Move {src.name} to {base.name}?",
                markdown=f"**Move `{src.name}` to `{base}`?**\n\nFrom: `{src}`",
            )
        try:
            await asyncio.to_thread(shutil.move, str(src), str(target))
        except OSError as exc:
            return ActionResult(
                markdown=f"I couldn't move the file: `{exc}`",
                speech="I couldn't move that file.",
            )
        await asyncio.to_thread(system.reveal_in_explorer, str(target))
        return ActionResult(
            markdown=f"**Moved** `{src}`\n\n**to** `{target}`",
            speech=f"Moved {src.name} to {base.name}.",
        )

    async def _do_rename_file(self, args, confirmed) -> ActionResult:
        source = (args.get("source") or "").strip()
        new_name = (args.get("new_name") or "").strip().strip("\"'")
        src = await self._find_source_file(source)
        if src is None:
            return ActionResult(
                markdown=f"I couldn't find **{source}**. Check the name, or give me the full path.",
                speech=f"I couldn't find {source}.",
            )
        if not new_name or Path(new_name).name != new_name:
            return ActionResult(
                markdown="Give me just the new file name, without folders or slashes.",
                speech="Give me just the new file name.",
            )
        target = src.with_name(new_name)
        if target.exists():
            return ActionResult(
                markdown=f"**{new_name}** already exists. I won't overwrite it.",
                speech=f"{new_name} already exists.",
            )
        if not confirmed and self.config.get("assistant.confirm_destructive", True):
            return ActionResult(
                confirm=True,
                confirm_hint=f"Rename {src.name}?",
                markdown=f"**Rename `{src.name}` to `{new_name}`?**",
            )
        try:
            await asyncio.to_thread(src.rename, target)
        except OSError as exc:
            return ActionResult(
                markdown=f"I couldn't rename the file: `{exc}`",
                speech="I couldn't rename that file.",
            )
        await asyncio.to_thread(system.reveal_in_explorer, str(target))
        return ActionResult(
            markdown=f"**Renamed** `{src.name}` → `{target.name}`\n\n`{target}`",
            speech=f"Renamed to {target.name}.",
        )

    @staticmethod
    def _resolve_folder_location(text: str) -> Path | None:
        cleaned = (text or "").strip().strip("\"'")
        if not cleaned:
            return Path.home() / "Desktop"
        known = {
            "desktop": Path.home() / "Desktop",
            "my desktop": Path.home() / "Desktop",
            "downloads": Path.home() / "Downloads",
            "my downloads": Path.home() / "Downloads",
            "documents": Path.home() / "Documents",
            "my documents": Path.home() / "Documents",
            "pictures": Path.home() / "Pictures",
            "photos": Path.home() / "Pictures",
            "videos": Path.home() / "Videos",
            "music": Path.home() / "Music",
            "home": Path.home(),
        }
        key = re.sub(r"\s+", " ", cleaned.lower())
        if key in known:
            return known[key]
        path = Path(os.path.expandvars(os.path.expanduser(cleaned)))
        if path.is_absolute():
            return path
        for base in (
            Path.home(),
            Path.home() / "Desktop",
            Path.home() / "Documents",
            Path.home() / "Downloads",
            Path.home() / "Pictures",
            Path.home() / "Videos",
            Path.home() / "Music",
        ):
            candidate = base / cleaned
            if candidate.is_dir():
                return candidate
        return None

    async def _do_unsupported(self, args, confirmed) -> ActionResult:
        kind = (args.get("kind") or "").strip().lower()
        if kind == "delete":
            return ActionResult(
                markdown=(
                    "**I won't delete files or drives.** That's too easy to get wrong, so I leave "
                    "deletion to you. I can find a file, open it, or create a folder instead."
                ),
                speech="I won't delete files or drives for safety.",
            )
        if kind == "calendar":
            return ActionResult(
                markdown=(
                    "I can't reach your calendar yet, so I won't pretend to book anything. "
                    "I can set a reminder or a timer for you instead."
                ),
                speech="I can't reach your calendar yet, but I can set a reminder or timer.",
            )
        if kind == "photo":
            return ActionResult(
                markdown=(
                    "I can't take a photo — there's no camera tool connected to me. "
                    "Open **Camera** from the Start menu, or ask me to *take a screenshot* instead."
                ),
                speech="I can't take a photo, but I can take a screenshot.",
            )
        if kind == "order":
            return ActionResult(
                markdown=(
                    "I can't place orders or book rides for you. I can open Swiggy, Zomato, "
                    "Uber or IRCTC in your browser so you can finish it yourself."
                ),
                speech="I can't place orders or book rides, but I can open the site for you.",
            )
        if kind == "wifi_password":
            return ActionResult(
                markdown=(
                    "**I won't read saved Wi-Fi passwords.** That's sensitive, so I leave it "
                    "to you. Open **Settings → Network & internet → Wi-Fi → Manage known "
                    "networks** to see them, or run this yourself in a terminal:\n\n"
                    "`netsh wlan show profile name=\"YOUR-WIFI\" key=clear`"
                ),
                speech="I won't read saved Wi-Fi passwords. You can view them in Windows Settings.",
            )
        if kind == "page_summary":
            return ActionResult(
                markdown=(
                    "I can't read the page open in your browser. Copy the text you want and "
                    "say **summarize my clipboard**, or paste the link and ask me to look it up."
                ),
                speech="I can't read your browser page, but I can summarize your clipboard.",
            )
        if kind == "temperature":
            return ActionResult(
                markdown=(
                    "Windows doesn't expose CPU or GPU temperature reliably, so I won't "
                    "guess. Use **HWiNFO**, **HWMonitor** or your laptop maker's utility "
                    "for an accurate reading."
                ),
                speech="I can't read CPU or GPU temperature on this PC.",
            )
        if kind == "close_window":
            return ActionResult(
                markdown=(
                    "I won't close the active window blindly — it could lose unsaved work. "
                    "Press **Alt+F4** yourself, or tell me the app name, like *close notepad*."
                ),
                speech="I won't close the active window. Tell me the app name instead.",
            )
        if kind == "print":
            return ActionResult(
                markdown=(
                    "I can't print by myself — I don't send documents to a printer. Open the "
                    "document and press **Ctrl+P** to print it."
                ),
                speech="I can't print documents, but you can press Control P.",
            )
        if kind == "scan":
            return ActionResult(
                markdown=(
                    "I can't scan from a scanner or camera. Use **Windows Scan** or your "
                    "printer's scan app, and I can help find the saved file afterwards."
                ),
                speech="I can't scan documents, but I can find the file once it's saved.",
            )
        if kind == "record":
            return ActionResult(
                markdown=(
                    "I can't record your screen or audio. Windows has **Snipping Tool** "
                    "(Win+Shift+S) for screenshots, or **Xbox Game Bar** (Win+G) for game clips."
                ),
                speech="I can't record the screen, but I can take a screenshot.",
            )
        return ActionResult(
            markdown=(
                "I can't send emails or messages for you yet — I only control this PC directly. "
                "I can open Gmail, WhatsApp Web or another site in your browser if you want to send it yourself."
            ),
            speech="I can't send emails or messages yet, but I can open the site for you.",
        )

    # -- subtitles -------------------------------------------------------
    async def _do_download_subtitle(self, args, confirmed) -> ActionResult:
        movie = (args.get("movie") or "").strip()
        if not movie:
            return ActionResult(
                markdown=(
                    "Which movie should I get subtitles for? Try: "
                    "*download hindi subtitles for Avengers Infinity War*."
                ),
                speech="Which movie should I get subtitles for?",
            )

        raw_language = args.get("language") or self.config.get(
            "assistant.subtitle_language", "english"
        )
        language = subtitles.resolve_language(str(raw_language)) or subtitles.LANGUAGES[
            "english"
        ]
        year = args.get("year")
        try:
            year = int(year) if year else None
        except (TypeError, ValueError):
            year = None

        try:
            result = await asyncio.to_thread(
                subtitles.download_subtitle, movie.title(), language, year
            )
        except subtitles.SubtitleError as exc:
            return ActionResult(
                markdown=f"I couldn't download that subtitle. {exc}",
                speech="I couldn't find a usable subtitle file.",
            )
        except Exception as exc:
            log.exception("subtitle download failed")
            return ActionResult(
                markdown=f"The subtitle download failed: `{exc}`",
                speech="The subtitle download failed.",
            )

        self.last_subtitle = result
        subtitles.save_last(result)
        revealed = await asyncio.to_thread(
            system.reveal_in_explorer, str(result.path)
        )
        year_text = f" ({year})" if year else ""
        release = f" — {result.release}" if result.release else ""
        lines = [
            f"**{result.language.title()} subtitles downloaded.**",
            "",
            f"- **File:** `{result.path}`",
            f"- **Movie:** {movie.title()}{year_text}",
            f"- **Lines:** {result.cues:,} · **Runtime:** {human_duration(result.duration)}",
            f"- **Source:** {result.source}{release}",
            "",
        ]
        if revealed:
            lines.append("I opened Downloads with the file selected.")
        else:
            lines.append("The file is in your Downloads folder.")
        lines.append(
            "If the timing is slightly off, say *shift the subtitle by 2 seconds* "
            "and I'll move every line."
        )
        return ActionResult(
            markdown="\n".join(lines),
            speech=f"{result.language.title()} subtitles downloaded to your Downloads folder.",
        )

    async def _do_subtitle_info(self, args, confirmed) -> ActionResult:
        file = self.last_subtitle
        if file is None:
            return ActionResult(
                markdown=(
                    "I haven't downloaded a subtitle in this session, so there's no file "
                    "to point to. Ask me like: *download hindi subtitles for Avengers "
                    "Infinity War* and I'll fetch it for real."
                ),
                speech="I haven't downloaded a subtitle yet.",
            )
        if not file.path.exists():
            return ActionResult(
                markdown=(
                    f"The file I downloaded earlier is gone from `{file.path}`. "
                    "It may have been moved or deleted — ask me to download it again."
                ),
                speech="That subtitle file is no longer there.",
            )
        await asyncio.to_thread(system.reveal_in_explorer, str(file.path))
        return ActionResult(
            markdown=(
                f"Here it is: `{file.path}`\n\n"
                f"{file.language.title()} · {file.cues:,} lines · "
                f"{human_duration(file.duration)} · {file.source}. "
                "I opened the folder and selected the file."
            ),
            speech="I opened the folder and selected the subtitle file.",
        )

    async def _do_retime_subtitle(self, args, confirmed) -> ActionResult:
        file = self.last_subtitle
        if file is None:
            return ActionResult(
                markdown=(
                    "There's no downloaded subtitle to adjust yet. Download one first, "
                    "then tell me how many seconds to shift it."
                ),
                speech="There's no subtitle to adjust yet.",
            )
        try:
            offset = float(args.get("offset") or 0)
        except (TypeError, ValueError):
            offset = 0.0
        if offset == 0:
            return ActionResult(
                markdown="How many seconds should I shift it? For example: *shift the subtitle by 2 seconds*.",
                speech="How many seconds should I shift it?",
            )
        try:
            await asyncio.to_thread(subtitles.retime_file, file.path, offset)
        except subtitles.SubtitleError as exc:
            return ActionResult(
                markdown=f"I couldn't adjust that subtitle: {exc}",
                speech="I couldn't adjust that subtitle.",
            )
        except Exception as exc:
            log.exception("subtitle retime failed")
            return ActionResult(
                markdown=f"I couldn't adjust that subtitle: `{exc}`",
                speech="I couldn't adjust that subtitle.",
            )

        self.last_subtitle = subtitles.SubtitleFile(
            path=file.path,
            language=file.language,
            cues=file.cues,
            duration=max(0.0, file.duration + offset),
            source=file.source,
            release=file.release,
        )
        subtitles.save_last(self.last_subtitle)
        direction = "later" if offset > 0 else "earlier"
        return ActionResult(
            markdown=(
                f"Shifted **{file.path.name}** {abs(offset):g} seconds {direction}. "
                f"It's saved in place: `{file.path}`."
            ),
            speech=f"Shifted the subtitle {abs(offset):g} seconds {direction}.",
        )
