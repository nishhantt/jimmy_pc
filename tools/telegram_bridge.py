"""Telegram Bot API bridge for the Share tab (phone <-> PC).

The .env file is loaded into the environment by ``jimmy.config`` at startup;
this module only reads ``TELEGRAM_BOT_TOKEN`` and ``TELEGRAM_USER_ID``.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from pathlib import Path
from typing import Callable

import requests

log = logging.getLogger(__name__)

def _downloads_dir() -> Path:
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
        ) as key:
            val, _ = winreg.QueryValueEx(key, "{374DE290-123F-4565-9164-39C4925E467B}")
        return Path(os.path.expandvars(str(val)))
    except Exception:
        return Path.home() / "Downloads"


DROP_DIR = _downloads_dir() / "TelegramDrop"
MAX_DOCUMENT_BYTES = 50 * 1024 * 1024
_API = "https://api.telegram.org/bot{token}/{method}"
_FILE_API = "https://api.telegram.org/file/bot{token}/{path}"


def _token() -> str:
    return (os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip()


def _chat_id() -> int | None:
    try:
        return int((os.environ.get("TELEGRAM_USER_ID") or "").strip())
    except ValueError:
        return None


def configured() -> bool:
    return bool(_token()) and _chat_id() is not None


def _call(method: str, timeout: int = 30, **params):
    """POST one Bot API method; return `result` or None on any failure."""
    token = _token()
    if not token:
        return None
    try:
        response = requests.post(
            _API.format(token=token, method=method), data=params, timeout=timeout
        )
        payload = response.json()
    except (requests.RequestException, ValueError) as exc:
        log.debug("telegram %s failed: %s", method, exc)
        return None
    if not payload.get("ok"):
        log.debug("telegram %s rejected: %s", method, payload.get("description"))
        return None
    return payload.get("result")


def send_message(text: str) -> bool:
    uid = _chat_id()
    if uid is None or not _token() or not text.strip():
        return False
    return _call("sendMessage", chat_id=uid, text=text.strip()[:4000]) is not None


def send_telegram_alert(text: str) -> bool:
    """Public hook used by Jimmy's tool router."""
    return send_message(text)


def send_document(path: str, caption: str = "") -> tuple[bool, str]:
    """Send one file to the user's phone; Telegram bots cap documents at 50 MB."""
    uid = _chat_id()
    if uid is None or not _token():
        return False, "Add TELEGRAM_BOT_TOKEN & TELEGRAM_USER_ID in .env"
    source = Path(path)
    try:
        size = source.stat().st_size
    except OSError:
        return False, "That file no longer exists."
    if not source.is_file():
        return False, "That path is not a file."
    if size > MAX_DOCUMENT_BYTES:
        return False, f"File is {size / 1024 / 1024:.1f} MB; Telegram bots allow 50 MB."
    try:
        with source.open("rb") as handle:
            response = requests.post(
                _API.format(token=_token(), method="sendDocument"),
                data={"chat_id": uid, "caption": caption.strip()[:1024]},
                files={"document": (source.name, handle)},
                timeout=180,
            )
        payload = response.json()
    except (requests.RequestException, ValueError, OSError) as exc:
        log.debug("telegram sendDocument failed: %s", exc)
        return False, "Couldn't reach Telegram. Check the token."
    if not payload.get("ok"):
        return False, (payload.get("description") or "Telegram rejected the file.")[:160]
    return True, f"Sent {source.name} to your phone."


def recent_files(limit: int = 5) -> list[dict]:
    """Newest files received from Telegram, newest first."""
    try:
        files = [p for p in DROP_DIR.iterdir() if p.is_file()]
    except OSError:
        return []
    rows: list[dict] = []
    for path in sorted(files, key=lambda p: p.stat().st_mtime, reverse=True)[:limit]:
        try:
            stat = path.stat()
        except OSError:
            continue
        rows.append(
            {
                "name": path.name,
                "path": str(path),
                "size": stat.st_size,
                "mtime": stat.st_mtime,
            }
        )
    return rows


def _download(file_id: str, name: str, message_id: int) -> str | None:
    info = _call("getFile", file_id=file_id)
    remote = (info or {}).get("file_path") or ""
    if not remote:
        return None
    DROP_DIR.mkdir(parents=True, exist_ok=True)
    target = DROP_DIR / Path(name).name
    if target.exists():  # never silently overwrite an earlier drop
        target = DROP_DIR / f"{message_id}_{target.name}"
    try:
        with requests.get(
            _FILE_API.format(token=_token(), path=remote), timeout=120, stream=True
        ) as response:
            response.raise_for_status()
            with target.open("wb") as handle:
                for chunk in response.iter_content(65536):
                    handle.write(chunk)
    except (requests.RequestException, OSError) as exc:
        log.debug("telegram download failed: %s", exc)
        return None
    return target.name


def _handle(
    message: dict,
    on_text: Callable[[str], None],
    on_file: Callable[[str], None],
    on_status: Callable[[str], None],
) -> None:
    text = (message.get("text") or "").strip()
    if text:
        on_text(text)
        return
    photo = message.get("photo")
    media = photo[-1] if photo else (
        message.get("document")
        or message.get("audio")
        or message.get("video")
        or message.get("voice")
    )
    if not media:
        return
    message_id = int(message.get("message_id") or 0)
    default = f"photo_{message_id}.jpg" if photo else f"file_{message_id}"
    saved = _download(media.get("file_id", ""), media.get("file_name") or default, message_id)
    on_file(saved) if saved else on_status("Couldn't download that file.")


def _next_offset() -> int | None:
    """Confirm and discard everything queued before Jimmy started."""
    updates = _call("getUpdates", offset=-1, limit=1, timeout=0)
    if updates:
        return int(updates[-1]["update_id"]) + 1
    return None


def _poll_forever(
    uid: int,
    on_text: Callable[[str], None],
    on_file: Callable[[str], None],
    on_status: Callable[[str], None],
) -> None:
    offset = _next_offset()
    while True:
        params = {"timeout": 20, "limit": 100}
        if offset is not None:
            params["offset"] = offset
        updates = _call("getUpdates", **params)
        if updates is None:
            time.sleep(5)
            continue
        for update in updates:
            offset = int(update.get("update_id", 0)) + 1
            message = update.get("message") or {}
            if (message.get("from") or {}).get("id") != uid:
                continue
            try:
                _handle(message, on_text, on_file, on_status)
            except Exception:  # noqa: BLE001 - one bad message must not stop the poller
                log.debug("telegram message handling failed", exc_info=True)


def start_polling(
    on_text: Callable[[str], None],
    on_file: Callable[[str], None],
    on_status: Callable[[str], None],
) -> threading.Thread | None:
    """Start the daemon poller; returns None when .env is incomplete."""
    uid = _chat_id()
    if not _token() or uid is None:
        on_status("Add TELEGRAM_BOT_TOKEN & TELEGRAM_USER_ID in .env")
        return None
    thread = threading.Thread(
        target=_poll_forever,
        args=(uid, on_text, on_file, on_status),
        daemon=True,
        name="telegram-poll",
    )
    thread.start()
    return thread
