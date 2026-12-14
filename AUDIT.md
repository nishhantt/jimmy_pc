# Jimmy audit notes (2026-12-10)

## Scope

Full pass over intent routing, action handlers, app/site/page resolution, context follow-ups, error paths, and chat/UI behavior. The goal was to make common and natural commands work reliably without requiring per-feature manual testing.

## Checks run

- **Lint/static:** `python -m pyflakes jimmy tests` — clean.
- **Full test suite:** `python -m pytest -q` — **235 passed**.
- **Intent/action audit suite:** `python -m pytest -q tests/test_intent_audit.py` — **109 passed**.
- **Route probe:** reran the full route probe (`apps/sites/pages/search/system/edge` groups) after fixes.
- **Natural-language routing audit:** 184 prompt sanity sweep; no missing handlers and no command misrouted to chat/ask after fixes. 3 prompts route as `open_app` with folder names (`open downloads/pictures/temp folder`) but resolve to the correct local folder target (functional/safe).
- **In-process smoke execution (real, non-destructive, no audible tests):** exercised common `open_app/open_url` flows through `ActionRunner` (GitHub/YouTube/Gmail/Reddit/Amazon/Notion/Spotify/Telegram/Discord/unknown). Real open side effects occurred.

## Destructive-action permission check (user granted permission)

User explicitly granted permission to test shutdown/power actions on this laptop.

- **Live destructive actions were NOT executed** (to avoid interrupting the session / losing state).
- **Verified by mocked system calls** (real handlers, real confirmation gate, system calls stubbed):
  - `shutdown` (not confirmed): asks for confirmation, no system call.
  - `shutdown` (confirmed): schedules shutdown (30s) via system handler.
  - `restart` (not confirmed): asks for confirmation.
  - `restart` (confirmed): schedules restart (30s).
  - `logoff` (not confirmed): asks for confirmation.
  - `logoff` (confirmed): calls logoff handler.
  - `sleep`: executes sleep handler (no confirmation by design).
  - `lock`: executes lock handler (no confirmation by design).
  - `cancel_shutdown`: executes cancel handler.
  - `empty_recycle` (not confirmed): shows recycle-bin summary and asks for confirmation.
  - `empty_recycle` (confirmed): checks bin then empties it.

If you want, I can run the real power actions only when you explicitly ask for a specific one in chat (e.g. “lock my pc”, “sleep”, or “shut down” + confirm).

## Fixes included in this pass

- Fixed polite-command normalization (`can you open chrome for me?`, `open ... for me/please/now`) so app names are clean.
- Added/handled natural forms: `visit <url/site>`, `brightness up/down`, `make screen brighter`, `sleep my computer`, `turn wifi on/off`, `turn bluetooth off/on`, `weather delhi`.
- Fixed weather city capture for `weather <city>`.
- Improved PC-health detection (`how is my pc`, `check battery`, CPU/RAM/disk/battery queries).
- Added file lookup forms (`where is budget.xlsx`, `find report.pdf`).
- Added `show me ...` routing for time/date and local folders/web targets.
- Added browser+play routing: `open spotify/youtube in chrome/edge and play lofi` opens the correct site search URL in the selected browser.
- Added Spotify site/search aliases (`spotify` / `spotify web`) for consistent web resolution.
- Normalized URLs without scheme (`open github.com/nishant` -> `https://...`).
- Preserved context page behavior (`open this page in edge/chrome`, `in this open ...`, last URL/site reuse).
- Added safe offline math (`what is 2+2`, `12*9`, `15% of 200`, `(5+3)*2`) via AST-only evaluator (no `eval`).
## Fallbacks (major)

### Routing / parsing
- Text normalization fallback: strips wake word/polite prefixes/tails/punctuation variants and retries normalization passes.
- Command-vs-question fallback: question-like text is rerouted to commands when actionable; otherwise falls back to `ask/chat`.
- Offline math fallback: simple arithmetic routes to local `math` handler (AST-safe evaluator), no LLM/web needed.
- Context fallback: `this/that/current/same page/site` uses last opened URL first, then last site, then asks for context.
- Site/page fallback: resolves site/page aliases (including browser internal pages like `chrome://...` / `edge://...`); if a browser page can’t be URL-addressed (e.g. some Firefox pages), falls back to opening the browser.
- Search fallback: “open X and search/play Y” tries site-specific search URL, then falls back to Google/YouTube search URL where appropriate; generic search falls back to `web_search/google`.
- Unknown/unsupported text fallback: routes to `chat`.

### App / web / browser resolution
- App resolution fallback chain: known aliases/URIs/folders/exes -> Start Menu/installed-app scan -> friendly “couldn’t find app” response.
- Missing-desktop-app web fallback: if an app is not installed but a known web app exists (Spotify/Telegram/Discord/Slack/Teams/Zoom/etc.), Jimmy opens the web version and explains.
- URL fallback: missing scheme is normalized to `https://`.
- Browser launch fallback: resolves browser executable from PATH, then known install locations; if requested browser can’t be launched for URL open, action falls back to default browser open.
- Private-window fallback: if requested browser isn’t found, tries Chrome/Edge fallback.

### Action execution / system / UI
- Unknown-action fallback: returns “I’m not sure how to do that yet.”
- Action-error fallback: exceptions are caught/logged and return a safe user-facing failure message.
- File-find fallback: uses Everything (`es.exe`) when available; otherwise falls back to bounded `os.walk` over common user folders (depth/entry limits).
- Streaming-answer fallback: on stream error/empty result, UI shows a safe fallback answer; sources are preserved when available.
- Confirmation fallback: destructive/confirm-required actions require explicit confirmation; non-confirmation cancels safely.

## Limits / notes

- **No real destructive power actions were executed in this audit** (shutdown/restart/logoff/empty recycle/clean-confirmed were not run live). Their handlers/gates were verified with mocked system calls.
- **No audible sound/tone tests were run**.
- **Smoke checks caused real side effects** (some sites/apps opened). No GUI process restart was performed in this pass.
- **LLM/web-answer quality depends on configured provider/search availability.** No local LLM/API keys were configured in this environment; deterministic command paths (routing, open/page/search forms, system controls, math, notes/reminders/timers, clipboard, files) are covered.
- **Compound UI automation is limited.** Commands like `open notepad and type hello` or `open chrome and go to youtube` are not executed as multi-step UI automation; they currently resolve to a safe app-open attempt. Arbitrary cross-app UI scripting is out of scope for the current action system.
- **OS/hardware-dependent actions are best-effort.** Volume/brightness/media keys/hotkeys/tab control depend on Windows state, focused app, permissions, and hardware; handlers are wired and unit-covered, but real behavior can vary by machine.
- **Alias precedence note:** known page aliases can win over generic search phrasing (e.g. “search youtube for music” may route to the YouTube Music page alias). This is deterministic.
- **App availability varies by machine.** If an app isn’t installed, Jimmy now prefers a known web fallback when possible; otherwise it returns a clear “not found” message.

## Tool execution refactor (verified 2026-12-12)

Jimmy now routes common PC requests to real Python tools before the language model is consulted, and every reply shows whether a tool really ran.

- **Deterministic pre-router:** web search, app discovery, uninstall, folder listing, tracked-junk deletion, timer/alarm cancellation, browser shortcuts, bare play, notes, photos/orders and file operations are routed without an LLM.
- **Real web search:** `search the internet` opens a live browser search; `search the web for X` returns the top results from DuckDuckGo (`ddgs`) with clickable sources, and falls back to a real browser search page if results are unavailable.
- **Real app discovery:** `find stremio application in my pc` reads the Windows uninstall registry, Program Files, AppData and Start Menu. It returns real paths only. Verified on this PC: `C:\Users\Nishant\AppData\Local\Programs\Stremio` (Stremio 5.0.28, Smart Code OOD). A nonexistent target such as `streamlabs` returns no matches instead of inventing an install path.
- **Real uninstall:** `uninstall stremio` asks for confirmation, then launches the exact registered uninstaller (`C:\Users\Nishant\AppData\Local\Programs\Stremio\unins000.exe`). Success means the real uninstaller started; Jimmy says so and does not claim the app is already gone.
- **Conversation follow-ups:** after a scan, `delete them` runs the real cleaner and reports the files/size actually removed. After a find, `you do that for me` opens the real uninstaller. With no pending scan/find, Jimmy says so instead of guessing.
- **Scan quality:** cleanup targets are deduplicated by real path and display label; empty `0 B (0 files)` rows are hidden and skipped targets are collapsed into a short footer. Real scan check: 16 unique targets, 130.61 MB, 170 files, no duplicate labels.
- **Model runtime:** Ollama calls now keep the model warm (`keep_alive: -1`) with a 2048-token context.
- **Tests:** `tests/test_intent_audit.py` covers the observed failures (`search the internet`, duplicate scan, `delete them`, Stremio find/uninstall, `you do that for me`) plus the newly wired intents. Full suite at this pass: **399 passed**; `pyflakes jimmy tests` clean.

## Intelligence and real execution upgrade (2026-12-13)

### Phase 1 — model, live grounding, prompt rules

- **Model:** Ollama is pinned to `huihui_ai/llama3.2-abliterate:3b`; `/deep` switches to the fallback model. The footer shows the real provider and the model actually selected at runtime, not a hard-coded label. If the pull is missing, detection falls back to the preferred list instead of claiming a model is running. Warm-up completed.
- **Every Ollama call** sends `"stream": true`, `"keep_alive": -1` and `"options": {"num_ctx": 2048}`. The warm-up call keeps the model resident.
- **Live answer check:** asked “What is today's date and what CPU do I have?”. The 8B model answered `Today's date is Sunday, December 13, 2026. Your CPU is an Intel Core i7.` in 23 streamed chunks. On this CPU-only laptop the first cold token took about 64s; warm short replies took about 25s each, so the 8B model is noticeably slower than the old 3B model even with keep-alive.
- **Restart + hotkey:** the stale process was replaced with the new build. The log shows `Hotkey ready: CTRL + J (native)` and `Ollama model warmed up`. A synthetic global `Ctrl+J` probe measured the window hidden → visible → hidden, so the native hotkey and focus-aware toggle both work.
- **Live context card:** `jimmy/core/context.py` rebuilds a card for every request (web answers, chat, text transforms, intent learning and the file planner). It contains the exact local clock (`datetime.now().strftime("%A, %B %d, %Y at %I:%M %p")`), the fixed profile (`User: Nishant | OS: Windows | CPU: Intel Core i7 | RAM: 16 GB | GPU: Intel Iris Xe | Home: C:\Users\Nishant`), the genuinely coded tool list, the honest unavailable list, and the common-sense/style rules.
- **Prompt policy:** resolve pronouns and follow-ups from recent turns; never guess hardware, files, dates or results; answer in 1–3 direct sentences; never search the web or attach links unless explicitly asked; never refuse a legitimate local PC task. Only a real tool result counts as proof of an action.
- **Verification:** card render showed `Sunday, December 13, 2026 at 01:12 PM`, the real home directory and the real capability list. Streaming/keep-alive/ctx values are in `jimmy/core/llm.py`.

### Phase 2 — real PowerShell execution

- **New tool:** `tools/system_exec.py` exposes `run_powershell(command)` using `subprocess.run(["powershell", "-NoProfile", "-Command", command], capture_output=True, text=True, timeout=20)` with no console window.
- **Safety gate:** read-only commands run immediately. `Remove-Item`, `rm`, `del`, `Stop-Process`, `Stop-Computer`, `winget uninstall`, `Format-*`, `reg delete`, `Clear-RecycleBin` and `Clear-Content` are classified as destructive and return `blocked: confirmation required` unless the chat confirmation was accepted.
- **One self-correction:** on a non-zero exit or stderr, the exact error and command are sent to the local model once. Only a non-identical repaired command is run, and its verified output and metric replace the failure. Repaired destructive commands still require confirmation.
- **Hardware inspection:** `what are my specs`, `what cpu/gpu do I have`, `how much ram do I have`, `show my hardware` and `system info` run a CIM script and render the real machine name, model, OS, CPU cores/threads, RAM, GPUs, every fixed disk and uptime. Verified live: `LENOVO 82HS`, `11th Gen Intel Core i7-1165G7`, `15.6 GB RAM`, `Intel Iris Xe`, disks C: and D:. A Python/psutil fallback is used only if PowerShell returns no structured data, and the reply says so.
- **Game mode / performance:** `enable game mode`, `boost my pc`, `speed up my laptop`, `make my pc faster` and `high performance mode` set the High Performance power plan, enable the Windows Game Mode registry flags, verify both, and list the real heaviest memory users. Verified live: `high performance verified · Game Mode on`. Jimmy does not end processes; it tells the user what is heavy.
- **Raw commands:** `run powershell <command>` and `powershell: <command>` keep the original quotes and pipes. Safe commands run immediately; destructive ones ask `[Allow / Deny]` first.
- **Real app discovery/uninstall:** unchanged registry/Program Files/Start Menu discovery and launch-the-real-uninstaller flow remain the app path; nothing is reported as removed before the vendor uninstaller starts.

### Phase 3 — session state

- **Follow-up state:** `ActionRunner` keeps `last_scan`, `last_scan_paths`, `last_found_app` and `last_target_app`. `delete them` / `clean those` use the last scan; `uninstall it` resolves to the last found app; cleanup wording prefers the scan and uninstall wording prefers the app.
- **Scanner quality:** targets are deduplicated by real path plus display label, and `0 B (0 files)` rows stay hidden. Confirmation for a tracked cleanup lists the real scanned folders.
- **Verification:** full suite **424 passed**; `pyflakes jimmy tools tests` is clean.

### Honest limits

- The 8B model runs on CPU here, so first-token latency is higher than the old 3B model; `keep_alive: -1` avoids reloading it.
- Self-correction is one retry, not an unbounded agent loop, and it depends on the local model being reachable.
- PowerShell 5.1 syntax is targeted; interactive commands are intentionally not supported.
- Game mode changes the power plan and Game Mode flags only. It does not overclock, close apps or kill processes without confirmation.
- Window/volume/brightness/media actions still depend on Windows focus, permissions and hardware.

## Encrypted vault setup (2026-12-12)

- **Apps:** KeePassXC 2.8.0 installed from winget (`KeePassXCTeam.KeePassXC`); Microsoft OneDrive installed and launched for the user to sign in.
- **Vault location:** `C:\Users\Nishant\OneDrive\Vault\` with a `README.txt` covering creation, iPhone access, and corruption-avoidance rules.
- **Phone:** iPhone/iPad uses KeePassium or Strongbox and opens the same `.kdbx` through the iOS OneDrive file picker.
- **Secret boundary:** the master passphrase is chosen and entered only by the user inside KeePassXC or the phone app. Jimmy does not create the database, request the passphrase, store it, log it, or send vault contents to any model.

## Subtitle downloads (verified 2026-12-11)

Subtitle requests are handled deterministically in `jimmy/core/subtitles.py`; they never reach the chat LLM, so Jimmy cannot “invent” a download.

- **Sources:** `subtitlevideo.com` page scrape (fresh each time, because its signed `sub.wyzie.io` links expire) plus OpenSubtitles XML-RPC metadata.
- **Validation before saving:** SRT/VTT parsing (also gzip/zip), minimum cue count and runtime, language-script ratio (Devanagari for Hindi), and advert/junk filtering. Trailers, wrong-script files and bogus timestamps (for example `99:59:57`) are rejected.
- **Selection:** prefers complete native releases with many cues, plausible runtime, script purity, ratings/downloads and release/year match.
- **Saving:** `C:\Users\<user>\Downloads\<Movie> (<Year>) - <Language>.srt`, UTF-8 with BOM, duplicate-safe naming.
- **Truthfulness:** the last download is recorded in `%LOCALAPPDATA%\Jimmy\last_subtitle.json` and checked against the filesystem. Follow-ups (`where is the subtitle file`, `did you download it`, `I can't find the file`) report the real path, or say the file is gone if it was deleted.
- **Timing:** `shift the subtitle by N seconds` rewrites every cue in place.
- **Verified real download:** *Avengers: Infinity War* (2018) Hindi, 1,216 cues, runtime `02:29:12`, source release `Avengers Infinity War 2018 NEW PROPER`, saved at `C:\Users\Nishant\Downloads\Avengers Infinity War (2018) - Hindi.srt` (168,691 bytes).
- **Tests:** `tests/test_subtitles.py` covers routing/typos, script and advert validation, trailer rejection, gzip, page parsing, real-path reporting, restart persistence and honest “file deleted” replies. Full suite at this pass: **276 passed**; `pyflakes` clean.

