# Jimmy

A fast, private desktop assistant for Windows. Chat with Jimmy in plain English and he opens
apps, answers questions from the web, controls the machine, cleans it up, runs step-by-step
workflows, moves files to your phone, and keeps notes, reminders, and timers.

- **Porcelain interface** — a compact light card with Chat, Tasks, and Files tabs, inline
  approvals, task progress checklists, quick actions, and a global composer.
- **Instant commands** through a deterministic intent router — no AI latency for "open Chrome".
- **Web answers** with live search and readable summaries, with optional LLM polish.
- **Phone ↔ PC Telegram bridge** — send files from the Files tab, open files received from
  your phone, and opt in to a short phone alert when a task finishes.
- **Keyboard-first** — **Ctrl + J** opens Jimmy, **Ctrl + 1/2/3** switches tabs, and **Esc**
  hides the window.
- **Chat-only for now** — the voice pipeline is disabled, so nothing listens or speaks.

> Voice input and spoken replies are currently turned off. The speech modules are still in the
> project and can be re-enabled later without changing the chat, actions, or search layers.

---

## Quick start

```powershell
powershell -ExecutionPolicy Bypass -File .\setup.ps1
```

Then start Jimmy with any of:

- the **Jimmy** desktop shortcut created by setup
- `run.bat`
- `.\\.venv\\Scripts\\pythonw.exe -m jimmy`

On first launch Jimmy starts hidden in the tray. Press **Ctrl + J** to open the chat and type
your message.

### Requirements

- Windows 10 or 11 (64-bit)
- Python 3.11+ (3.12 recommended)

---

## Using Jimmy

| Action | How |
| --- | --- |
| Open the chat | Press **Ctrl + J** |
| Switch tabs | Click **Chat**, **Tasks**, or **Files** — or press **Ctrl + 1 / 2 / 3** |
| Send a message | Type in the composer and press **Enter** |
| Run a quick action | Open **Tasks** and pick a card such as **Clean temp** or **Game Mode** |
| Send a file to your phone | Open **Files**, drop a file in **Send to phone**, or click **Browse** |
| Phone alerts for tasks | Turn on the **Alert phone** switch in the composer |
| Pin / hide | Use the pin or **×** button in the header, or press **Esc** to hide |
| Quit | Right-click the tray icon → **Quit Jimmy** |

Jimmy asks for confirmation before anything destructive (shutdown, restart, logoff,
cleaning files, emptying the recycle bin, uninstalling apps, ending heavy apps). Use the
inline **Deny** / **Allow once** card, or type **"yes"** or **"cancel"**. Long-running
tasks show a live checklist in **Tasks** and keep a task session you can reopen.

### Example commands

- **Apps** — "open Chrome", "launch Spotify", "close Notepad", "switch to Word"
- **Web** — "what's the weather in Delhi", "who won the match", "search for Python decorators",
  "play lo-fi beats on YouTube", "play Despacito on Spotify"
- **Sites & pages** — "open YouTube in Chrome", "open the login page in GitHub",
  "open github settings", then follow up with "in this open the notifications page"
- **PC** — "set volume to 40", "make it louder", "dim the screen", "next song",
  "take a screenshot", "what's on my clipboard", "lock the screen"
- **Power** — "shut down the PC", "restart", "sleep" (always confirmed first)
- **Maintenance** — "scan my PC for junk", "clean my PC", "empty the recycle bin",
  "is my PC slow", "how much RAM do I have", "what's my battery percentage"
- **Startup & heavy apps** — "list startup apps", "disable Spotify at startup",
  "enable Steam at startup", "end heavy apps"
- **Tasks & alerts** — "enable game mode", "open incognito", "notify me on phone",
  "turn off phone notifications"
- **Notes** — "note buy milk", "remember my locker code is 1234", "show my notes"
- **Reminders & timers** — "remind me to call mom at 6 pm", "set a timer for 10 minutes"
- **Files** — "find the file budget", "where is my report"

---

## Answers and AI (optional)

Jimmy always works without any API key: questions are answered from live web search using
fast extractive summaries. For more fluent, conversational answers, connect one of these
(checked in order):

1. **Ollama** — free and private, runs locally. Install from <https://ollama.com/download>,
   then `ollama pull llama3.2:3b` (or another small chat model).
2. **LM Studio** or any OpenAI-compatible server — set `JIMMY_LLM_BASE`.
3. **A cloud key** in `.env` (copy `.env.example` to `.env`): `GROQ_API_KEY` (fast and free
   tier), `OPENAI_API_KEY`, `OPENROUTER_API_KEY`, `DEEPSEEK_API_KEY`, `TOGETHER_API_KEY`,
   or `XAI_API_KEY`.

Jimmy keeps the active backend in the status label's tooltip. If no LLM is configured it
falls back to web-search summaries and still answers.

---

## Phone ↔ PC (Telegram)

The **Files** tab syncs your phone and PC through a Telegram bot:

- **Phone → PC** — texts you send the bot appear in the chat and run as normal Jimmy
  commands. Photos, documents, audio, and other files are downloaded to your Downloads
  folder under `TelegramDrop` and listed in **From your phone**, where you can open or
  reveal them. The **Files** tab shows a dot while new files are waiting.
- **PC → Phone** — drop a file on **Send to phone** or click **Browse** to send it to your
  Telegram chat; **Sent** shows live progress and delivery status (bots allow files up to
  50 MB).
- **Task alerts** — turn on **Alert phone** in the composer, or say **"notify me on
  phone"**, and Jimmy sends one short Telegram message when a task finishes. The hint under
  the composer shows whether alerts are off or on.

Setup: copy `.env.example` to `.env` and fill in both values:

```
TELEGRAM_BOT_TOKEN=...   # create a bot with @BotFather
TELEGRAM_USER_ID=...     # your numeric Telegram user id
```

Jimmy only accepts messages from that user id and discards anything queued before it started.
If either value is missing the tab stays idle and shows a hint — nothing else breaks.

---

## Configuration

Settings live in `config.toml` in the project root (created on first run). Open it from the
tray menu (**Open settings**) or edit it directly, then restart Jimmy.

Common options:

| Setting | Default | Notes |
| --- | --- | --- |
| `assistant.hotkey` | `"ctrl+j"` | Opens and focuses the chat |
| `assistant.start_hidden` | `true` | Start in the tray only |
| `assistant.confirm_destructive` | `true` | Ask before shutdown/clean/etc. |
| `ui.always_on_top` | `true` | Keep the card above other windows (toggle with the header pin) |
| `llm.provider` | `"auto"` | `auto`, `ollama`, `openai`, `lmstudio`, or `none` |
| `llm.model` | `""` | Empty = auto-pick for the provider |
| `search.max_results` | `5` | Web results considered per question |

The `[stt]` and `[tts]` sections are kept for future voice support but are not used while
voice is disabled, so `assistant.wake_word` is off.

Data (database, logs, models) is stored in `%LOCALAPPDATA%\\Jimmy\\`. Screenshots are saved
to `%USERPROFILE%\\Pictures\\Jimmy\\`.

---

## Troubleshooting

- **No voice** — expected. Voice input, spoken replies, and the wake word are disabled while
  Jimmy runs in chat-only mode. Type your messages instead.
- **Answers are short** — that's the no-LLM extractive mode. Install Ollama or add an API key
  for fuller answers.
- **Hotkey does nothing** — another app may have claimed **Ctrl + J**. Change
  `assistant.hotkey` in `config.toml` and restart.
- **Debug output** — run `debug.bat` to see live logs in a console. The log lives at
  `%LOCALAPPDATA%\\Jimmy\\logs\\jimmy.log`.

---

## Project layout

```
jimmy/
  main.py            App entry point (QApplication + qasync, single-instance guard)
  app.py             Orchestrator: text -> intent -> action/answer (chat-only)
  config.py          TOML config, defaults, voices and model lists
  paths.py           AppData locations
  core/
    router.py        Deterministic intent routing and text normalisation
    actions.py       Intent handlers (apps, system, notes, reminders, files, ...)
    apps.py          Start Menu index, aliases, sites, folders, fuzzy matching
    search.py        Web search + instant answers + page extraction
    answers.py       Streaming web/chat answer assembly
    llm.py           Provider auto-detection and streaming
    system.py        Volume, brightness, power, clipboard, media
    cleaner.py       Safe temp/cache scanning and cleaning
    diagnostics.py   Health and resource reporting
    store.py         SQLite messages, notes, reminders
    timeparse.py     Durations and reminder times
  services/
    hotkeys.py       Global hotkey bridge
    audio.py         Adaptive endpointing recorder (dormant)
    stt.py           faster-whisper speech-to-text (dormant)
    tts.py           edge-tts with SAPI fallback (dormant)
    wake.py          Optional Vosk wake word (dormant)
  ui/
    window.py        Porcelain window, Chat/Tasks/Files tabs, composer, tray
    widgets.py       Workflow checklist, quick actions, approval card, file rows, toast
    icons.py         Built-in SVG icon set
    bubble.py        Markdown / streaming message bubbles
    steps.py         Step progress cards
    theme.py         Porcelain palette, fonts and stylesheet
tools/
  telegram_bridge.py Telegram Bot API polling, alerts, file uploads and downloads
  system_exec.py     Sandboxed command and filestore helpers used by the agent
tests/               pytest suite (UI, tasks, files, router, apps, cleaner, store, ...)
```

---

## Development

```powershell
.\.venv\Scripts\python.exe -m pytest -q      # run the test suite
.\debug.bat                                   # run with console logging
```

The architecture is deliberately layered: the router is pure and fast, actions are
independent handlers, and services are swappable. That keeps it easy to add commands or
re-enable the voice/STT backend later without touching the UI.

## Privacy

Chat history, notes, and reminders stay on your machine. Only web questions send your query to
a search engine, and only if you configure a cloud LLM do answer text go to that provider. No
telemetry.
