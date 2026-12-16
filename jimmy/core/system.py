"""Windows system actions: power, volume, brightness, media, clipboard, files."""
from __future__ import annotations

import ctypes
import logging
import os
import re
import socket
import subprocess
import time
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path

import psutil

from .. import paths

log = logging.getLogger(__name__)

# Media / keyboard virtual keys
VK_MEDIA_NEXT = 0xB0
VK_MEDIA_PREV = 0xB1
VK_MEDIA_STOP = 0xB2
VK_MEDIA_PLAY_PAUSE = 0xB3
VK_VOLUME_MUTE = 0xAD
VK_VOLUME_DOWN = 0xAE
VK_VOLUME_UP = 0xAF
VK_LWIN = 0x5B
VK_MENU = 0x12
VK_CONTROL = 0x11
VK_SHIFT = 0x10
VK_TAB = 0x09
VK_LEFT = 0x25
VK_UP = 0x26
VK_RIGHT = 0x27
VK_DOWN = 0x28
VK_F5 = 0x74

_KEYEVENTF_KEYUP = 0x0002


def _press(vk: int) -> None:
    user32 = ctypes.windll.user32
    user32.keybd_event(vk, 0, 0, 0)
    time.sleep(0.02)
    user32.keybd_event(vk, 0, _KEYEVENTF_KEYUP, 0)


def _hotkey(*vks: int) -> None:
    """Press a key combination such as Alt+Left in the active window."""
    user32 = ctypes.windll.user32
    for vk in vks:
        user32.keybd_event(vk, 0, 0, 0)
        time.sleep(0.02)
    for vk in reversed(vks):
        user32.keybd_event(vk, 0, _KEYEVENTF_KEYUP, 0)
        time.sleep(0.02)


def switch_window(reverse: bool = False) -> None:
    """Alt+Tab (or Alt+Shift+Tab) in whatever app currently has focus."""
    if reverse:
        _hotkey(VK_MENU, VK_SHIFT, VK_TAB)
    else:
        _hotkey(VK_MENU, VK_TAB)


def task_view() -> None:
    _hotkey(VK_LWIN, VK_TAB)


# shortcut: Run-key apps only; Startup folders and UWP tasks need extra registry paths.
_STARTUP_RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
_STARTUP_APPROVED = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"


def startup_apps() -> list[dict]:
    """List Windows startup apps with the enabled state Task Manager shows."""
    import winreg

    rows: list[dict] = []
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, _STARTUP_RUN) as run:
                index = 0
                while True:
                    try:
                        name, command, _ = winreg.EnumValue(run, index)
                    except OSError:
                        break
                    index += 1
                    enabled = True
                    try:
                        with winreg.OpenKey(hive, _STARTUP_APPROVED) as approved:
                            data, _ = winreg.QueryValueEx(approved, name)
                        enabled = not (isinstance(data, bytes) and data and data[0] & 1)
                    except OSError:
                        pass
                    rows.append({"name": name, "command": command, "enabled": enabled})
        except OSError:
            continue
    seen: set[str] = set()
    unique = []
    for row in rows:
        key = row["name"].casefold()
        if key not in seen:
            seen.add(key)
            unique.append(row)
    return unique


def set_startup_app(name: str, enabled: bool) -> tuple[bool, str]:
    """Flip Task Manager's startup approval bit without deleting the Run entry."""
    import winreg

    name = (name or "").strip()
    if not name:
        return False, "Which startup app?"
    hives = []
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, _STARTUP_RUN) as run:
                winreg.QueryValueEx(run, name)
            hives.append(hive)
        except OSError:
            continue
    if not hives:
        return False, f"{name} isn't in your startup apps. Say 'list startup apps' to see them."

    changed = 0
    for hive in hives:
        try:
            with winreg.OpenKey(hive, _STARTUP_APPROVED, 0, winreg.KEY_WRITE) as approved:
                try:
                    data, _ = winreg.QueryValueEx(approved, name)
                except OSError:
                    data = b""
                blob = bytearray((data or b"")[:12].ljust(12, b"\0"))
                blob[0] = 2 if enabled else 3
                if not enabled:
                    stamp = int(time.time() * 10_000_000) + 116444736000000000
                    blob[4:12] = stamp.to_bytes(8, "little")
                winreg.SetValueEx(approved, name, 0, winreg.REG_BINARY, bytes(blob))
                changed += 1
        except OSError:
            continue
    if not changed:
        return False, f"Windows didn't let me change {name} (system entries need admin rights)."
    return True, f"{name} will {'start' if enabled else 'stay off'} when Windows starts."


def minimize_window() -> None:
    _hotkey(VK_LWIN, VK_DOWN)


def maximize_window() -> None:
    _hotkey(VK_LWIN, VK_UP)


def browser_shortcut(action: str) -> None:
    """Send a standard browser shortcut to whichever window has focus."""
    shortcuts = {
        "back": (VK_MENU, VK_LEFT),
        "forward": (VK_MENU, VK_RIGHT),
        "next_tab": (VK_CONTROL, VK_TAB),
        "prev_tab": (VK_CONTROL, VK_SHIFT, VK_TAB),
        "refresh": (VK_CONTROL, ord("R")),
        "reopen_tab": (VK_CONTROL, VK_SHIFT, ord("T")),
        "bookmark": (VK_CONTROL, ord("D")),
        "find": (VK_CONTROL, ord("F")),
        "zoom_in": (VK_CONTROL, 0xBB),  # Ctrl + =
        "zoom_out": (VK_CONTROL, 0xBD),  # Ctrl + -
        "zoom_reset": (VK_CONTROL, ord("0")),
    }
    keys = shortcuts.get(action)
    if keys:
        _hotkey(*keys)


# ----------------------------------------------------------------------
# Volume (pycaw)
# ----------------------------------------------------------------------
def _endpoint_volume():
    from pycaw.pycaw import AudioUtilities

    return AudioUtilities.GetSpeakers().EndpointVolume


def get_volume() -> int:
    try:
        return int(round(_endpoint_volume().GetMasterVolumeLevelScalar() * 100))
    except Exception as exc:
        log.debug("get_volume failed: %s", exc)
        return -1


def set_volume(level: int) -> bool:
    level = max(0, min(100, int(level)))
    try:
        endpoint = _endpoint_volume()
        endpoint.SetMasterVolumeLevelScalar(level / 100.0, None)
        if endpoint.GetMute():
            endpoint.SetMute(False, None)
        return True
    except Exception as exc:
        log.warning("set_volume failed: %s", exc)
        return False


def change_volume(delta: int) -> int:
    current = get_volume()
    if current < 0:
        return -1
    new = max(0, min(100, current + delta))
    set_volume(new)
    return new


def is_muted() -> bool:
    try:
        return bool(_endpoint_volume().GetMute())
    except Exception:
        return False


def set_mute(muted: bool) -> bool:
    try:
        _endpoint_volume().SetMute(bool(muted), None)
        return True
    except Exception as exc:
        log.debug("set_mute failed: %s", exc)
        return False


def toggle_mute() -> bool:
    muted = is_muted()
    set_mute(not muted)
    return not muted


# ----------------------------------------------------------------------
# Brightness
# ----------------------------------------------------------------------
def get_brightness() -> int:
    try:
        import screen_brightness_control as sbc

        values = sbc.get_brightness()
        return int(values[0]) if values else -1
    except Exception as exc:
        log.debug("get_brightness failed: %s", exc)
        return -1


def set_brightness(level: int) -> bool:
    level = max(0, min(100, int(level)))
    try:
        import screen_brightness_control as sbc

        sbc.set_brightness(level)
        return True
    except Exception as exc:
        log.warning("set_brightness failed: %s", exc)
        return False


def change_brightness(delta: int) -> int:
    current = get_brightness()
    if current < 0:
        current = 50
    new = max(0, min(100, current + delta))
    set_brightness(new)
    return new


# ----------------------------------------------------------------------
# Media
# ----------------------------------------------------------------------
def media(action: str) -> None:
    key = {
        "playpause": VK_MEDIA_PLAY_PAUSE,
        "next": VK_MEDIA_NEXT,
        "prev": VK_MEDIA_PREV,
        "stop": VK_MEDIA_STOP,
        "mute": VK_VOLUME_MUTE,
        "volup": VK_VOLUME_UP,
        "voldown": VK_VOLUME_DOWN,
    }.get(action)
    if key:
        _press(key)


# ----------------------------------------------------------------------
# Power
# ----------------------------------------------------------------------
def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def schedule_shutdown(seconds: int = 20, restart: bool = False) -> tuple[bool, str]:
    flag = "/r" if restart else "/s"
    try:
        subprocess.run(
            ["shutdown", flag, "/t", str(max(0, int(seconds)))],
            check=False,
            capture_output=True,
            text=True,
        )
        verb = "restart" if restart else "shut down"
        return (True, f"Your PC will {verb} in {seconds} seconds. Say 'cancel shutdown' to stop it.")
    except Exception as exc:
        log.error("shutdown failed: %s", exc)
        return (False, "I couldn't schedule the shutdown.")


def cancel_shutdown() -> tuple[bool, str]:
    try:
        result = subprocess.run(
            ["shutdown", "/a"], check=False, capture_output=True, text=True
        )
        if result.returncode == 0:
            return (True, "Shutdown cancelled.")
        return (False, "There was no shutdown to cancel.")
    except Exception as exc:
        log.error("cancel shutdown failed: %s", exc)
        return (False, "I couldn't cancel the shutdown.")


def sleep_pc(hibernate: bool = False) -> tuple[bool, str]:
    try:
        ctypes.windll.powrprof.SetSuspendState(1 if hibernate else 0, 1, 0)
        return (True, "Going to hibernate." if hibernate else "Going to sleep.")
    except Exception as exc:
        log.error("sleep failed: %s", exc)
        return (False, "I couldn't put the PC to sleep.")


def turn_off_screen() -> None:
    """Blank the monitor; any mouse/key input wakes it again."""
    HWND_BROADCAST = 0xFFFF
    WM_SYSCOMMAND = 0x0112
    SC_MONITORPOWER = 0xF170
    ctypes.windll.user32.SendMessageW(
        HWND_BROADCAST, WM_SYSCOMMAND, SC_MONITORPOWER, 2
    )


def lock_pc() -> tuple[bool, str]:
    try:
        ctypes.windll.user32.LockWorkStation()
        return (True, "Locking the PC.")
    except Exception as exc:
        log.error("lock failed: %s", exc)
        return (False, "I couldn't lock the PC.")


def logoff() -> tuple[bool, str]:
    try:
        subprocess.run(["shutdown", "/l"], check=False, capture_output=True)
        return (True, "Signing out.")
    except Exception as exc:
        log.error("logoff failed: %s", exc)
        return (False, "I couldn't sign out.")


# ----------------------------------------------------------------------
# Screenshot
# ----------------------------------------------------------------------
def screenshot() -> tuple[bool, str, str]:
    try:
        from PIL import ImageGrab

        paths.ensure_dirs()
        stamp = time.strftime("%Y%m%d_%H%M%S")
        target = paths.pictures_dir() / f"Jimmy_{stamp}.png"
        image = ImageGrab.grab(all_screens=True)
        image.save(target, "PNG")
        return (True, f"Screenshot saved to Pictures\\Jimmy\\{target.name}.", str(target))
    except Exception as exc:
        log.error("screenshot failed: %s", exc)
        return (False, "I couldn't take a screenshot.", "")


# ----------------------------------------------------------------------
# Clipboard
# ----------------------------------------------------------------------
def clipboard_get() -> str:
    try:
        import pyperclip

        return pyperclip.paste() or ""
    except Exception as exc:
        log.debug("clipboard read failed: %s", exc)
        return ""


def clipboard_set(text: str) -> bool:
    try:
        import pyperclip

        pyperclip.copy(text)
        return True
    except Exception as exc:
        log.debug("clipboard write failed: %s", exc)
        return False


# ----------------------------------------------------------------------
# Recycle bin
# ----------------------------------------------------------------------
class _RecycleInfo(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_ulong),
        ("i64Size", ctypes.c_longlong),
        ("i64NumItems", ctypes.c_longlong),
    ]


def recycle_bin_info() -> tuple[int, int]:
    info = _RecycleInfo()
    info.cbSize = ctypes.sizeof(info)
    try:
        result = ctypes.windll.shell32.SHQueryRecycleBinW(None, ctypes.byref(info))
        if result == 0:
            return (int(info.i64Size), int(info.i64NumItems))
    except Exception as exc:
        log.debug("recycle bin query failed: %s", exc)
    return (0, 0)


def empty_recycle_bin() -> tuple[bool, str]:
    try:
        flags = 0x1 | 0x2 | 0x4  # no confirmation, no progress, no sound
        result = ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, flags)
        if result in (0, 0x8000FFFF):
            return (True, "Recycle bin emptied.")
        return (False, "I couldn't empty the recycle bin.")
    except Exception as exc:
        log.error("empty recycle bin failed: %s", exc)
        return (False, "I couldn't empty the recycle bin.")


# ----------------------------------------------------------------------
# Misc
# ----------------------------------------------------------------------
def show_desktop() -> None:
    user32 = ctypes.windll.user32
    user32.keybd_event(VK_LWIN, 0, 0, 0)
    user32.keybd_event(ord("D"), 0, 0, 0)
    user32.keybd_event(ord("D"), 0, _KEYEVENTF_KEYUP, 0)
    user32.keybd_event(VK_LWIN, 0, _KEYEVENTF_KEYUP, 0)


def close_tab() -> None:
    """Send Ctrl+W to the focused window."""
    user32 = ctypes.windll.user32
    ctrl = 0x11
    user32.keybd_event(ctrl, 0, 0, 0)
    user32.keybd_event(ord("W"), 0, 0, 0)
    user32.keybd_event(ord("W"), 0, _KEYEVENTF_KEYUP, 0)
    user32.keybd_event(ctrl, 0, _KEYEVENTF_KEYUP, 0)


def new_tab() -> None:
    """Send Ctrl+T to the focused window."""
    user32 = ctypes.windll.user32
    ctrl = 0x11
    user32.keybd_event(ctrl, 0, 0, 0)
    user32.keybd_event(ord("T"), 0, 0, 0)
    user32.keybd_event(ord("T"), 0, _KEYEVENTF_KEYUP, 0)
    user32.keybd_event(ctrl, 0, _KEYEVENTF_KEYUP, 0)


def google_search(query: str) -> None:
    webbrowser.open("https://www.google.com/search?q=" + urllib.parse.quote_plus(query))


def _youtube_first_video_url(query: str) -> str | None:
    """Best-effort: resolve a YouTube query to a direct watch URL (no API key)."""
    q = (query or "").strip()
    if not q:
        return None
    try:
        import httpx

        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"
            ),
            "Accept-Language": "en-US,en;q=0.9",
        }
        url = "https://www.youtube.com/results?search_query=" + urllib.parse.quote_plus(q)
        with httpx.Client(timeout=8, follow_redirects=True, headers=headers) as client:
            resp = client.get(url)
            text = resp.text or ""
        # Prefer real video IDs from watch URLs.
        ids = re.findall(r"/watch\?v=([A-Za-z0-9_-]{11})", text)
        for vid in ids:
            if vid:
                return f"https://www.youtube.com/watch?v={vid}"
        # Fallback: initial data blob may contain videoId.
        m = re.search(r'\"videoId\":\"([A-Za-z0-9_-]{11})\"', text)
        if m:
            return f"https://www.youtube.com/watch?v={m.group(1)}"
    except Exception as exc:
        log.debug("youtube resolve failed: %s", exc)
    return None


def youtube_search(query: str, autoplay: bool = False) -> None:
    if autoplay:
        direct = _youtube_first_video_url(query)
        if direct:
            webbrowser.open(direct)
            return
    webbrowser.open(
        "https://www.youtube.com/results?search_query=" + urllib.parse.quote_plus(query)
    )


def spotify_search(query: str) -> None:
    webbrowser.open("https://open.spotify.com/search/" + urllib.parse.quote(query))


def open_url(url: str) -> bool:
    try:
        if not re.match(r"^[a-z][a-z0-9+.-]*:", url, re.IGNORECASE):
            url = "https://" + url
        webbrowser.open(url)
        return True
    except Exception as exc:
        log.error("open_url failed: %s", exc)
        return False


def reveal_in_explorer(path: str) -> bool:
    """Open Explorer in the containing folder with the file selected."""
    try:
        target = os.path.normpath(path)
        if not os.path.exists(target):
            return False
        subprocess.Popen(
            ["explorer", f"/select,{target}"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return True
    except Exception as exc:
        log.error("reveal_in_explorer failed: %s", exc)
        return False


def open_path(path: str) -> bool:
    """Open a file or folder with its default Windows handler."""
    try:
        target = os.path.normpath(os.path.expandvars(os.path.expanduser(path)))
        if not os.path.exists(target):
            return False
        os.startfile(target)  # type: ignore[attr-defined]  # Windows only
        return True
    except Exception as exc:
        log.error("open_path failed: %s", exc)
        return False


def battery() -> dict:
    try:
        bat = psutil.sensors_battery()
        if not bat:
            return {}
        return {"percent": round(bat.percent), "plugged": bat.power_plugged}
    except Exception:
        return {}


def find_files(query: str, max_results: int = 20) -> list[str]:
    """Search the user's common folders for a filename fragment."""
    roots = [
        Path.home() / "Desktop",
        Path.home() / "Documents",
        Path.home() / "Downloads",
        Path.home() / "Pictures",
        Path.home() / "Videos",
        Path.home() / "Music",
    ]
    tokens = [t for t in re_split(query) if t]
    if not tokens:
        return []

    # Everything (voidtools) is dramatically faster when installed.
    for candidate in (
        Path(r"C:\Program Files\Everything\es.exe"),
        Path(r"C:\Program Files (x86)\Everything\es.exe"),
    ):
        if candidate.exists():
            try:
                result = subprocess.run(
                    [str(candidate), "-n", str(max_results), " ".join(tokens)],
                    capture_output=True,
                    text=True,
                    timeout=6,
                )
                lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
                if lines:
                    return lines[:max_results]
            except Exception:
                pass

    found: list[str] = []
    seen = 0
    skip_dirs = {"node_modules", ".git", "__pycache__", "AppData", "$Recycle.Bin"}
    for root in roots:
        if not root.exists():
            continue
        for current, dirs, files in os.walk(root):
            dirs[:] = [d for d in dirs if d not in skip_dirs and not d.startswith(".")]
            depth = current[len(str(root)) :].count(os.sep)
            if depth > 6:
                dirs[:] = []
                continue
            for filename in files:
                seen += 1
                if seen > 60000:
                    break
                lowered = filename.lower()
                if all(token in lowered for token in tokens):
                    found.append(os.path.join(current, filename))
                    if len(found) >= max_results:
                        return found
    return found


def re_split(text: str) -> list[str]:
    import re

    return [part.lower() for part in re.split(r"[\s._-]+", text) if len(part) > 1]


def network_addresses() -> dict:
    """Return real local IPv4 addresses and, when online, the public IP.

    Nothing is guessed: an unreachable network simply yields an empty public
    field so the caller can say so honestly.
    """
    local: list[str] = []
    try:
        for addrs in psutil.net_if_addrs().values():
            for addr in addrs:
                if addr.family != socket.AF_INET:
                    continue
                if addr.address.startswith("127.") or addr.address.startswith("169.254."):
                    continue
                if addr.address not in local:
                    local.append(addr.address)
    except Exception as exc:
        log.debug("local address lookup failed: %s", exc)

    public = ""
    try:
        request = urllib.request.Request(
            "https://api.ipify.org", headers={"User-Agent": "Jimmy/1.0"}
        )
        with urllib.request.urlopen(request, timeout=4) as response:
            candidate = response.read(64).decode("ascii", "ignore").strip()
        if re.fullmatch(r"[0-9a-fA-F:.]{3,45}", candidate):
            public = candidate
    except Exception as exc:
        log.debug("public address lookup failed: %s", exc)

    return {"local": local, "public": public}


def network_status() -> dict:
    """Current Wi-Fi/network state and whether the internet is actually reachable."""
    ssid = ""
    wifi_state = ""
    try:
        result = subprocess.run(
            ["netsh", "wlan", "show", "interfaces"],
            capture_output=True,
            text=True,
            timeout=6,
        )
        for line in result.stdout.splitlines():
            key, separator, value = line.partition(":")
            if not separator:
                continue
            label = key.strip().lower()
            if label == "ssid":
                ssid = value.strip()
            elif label == "state":
                wifi_state = value.strip()
    except Exception as exc:
        log.debug("wifi status lookup failed: %s", exc)

    adapters: list[str] = []
    try:
        for name, stats in psutil.net_if_stats().items():
            lowered = name.lower()
            if not stats.isup:
                continue
            if lowered.startswith(("loopback", "vethernet", "bluetooth")):
                continue
            adapters.append(name)
    except Exception as exc:
        log.debug("adapter status lookup failed: %s", exc)

    internet = False
    try:
        with socket.create_connection(("1.1.1.1", 53), timeout=2.5):
            internet = True
    except OSError:
        internet = False

    return {
        "ssid": ssid,
        "wifi_state": wifi_state,
        "adapters": adapters,
        "internet": internet,
    }


def recent_downloads(limit: int = 5) -> list[dict]:
    """Newest files in Downloads, newest first. Never invents a file."""
    folder = Path.home() / "Downloads"
    items: list[dict] = []
    try:
        for path in folder.iterdir():
            if not path.is_file():
                continue
            try:
                stat = path.stat()
            except OSError:
                continue
            items.append(
                {
                    "path": str(path),
                    "name": path.name,
                    "mtime": stat.st_mtime,
                    "size": stat.st_size,
                }
            )
    except OSError as exc:
        log.debug("could not list Downloads: %s", exc)
        return []
    items.sort(key=lambda item: item["mtime"], reverse=True)
    return items[: max(1, limit)]


def list_folder(path: str, limit: int = 30) -> tuple[bool, list[dict], int]:
    """List real entries in a folder. Returns (ok, entries, total_count)."""
    folder = Path(os.path.expandvars(os.path.expanduser(path or "")))
    if not folder.is_dir():
        return (False, [], 0)
    entries: list[dict] = []
    total = 0
    try:
        for entry in os.scandir(folder):
            total += 1
            try:
                is_dir = entry.is_dir(follow_symlinks=False)
                size = 0 if is_dir else entry.stat(follow_symlinks=False).st_size
            except OSError:
                is_dir = False
                size = 0
            entries.append({"name": entry.name, "path": entry.path, "dir": is_dir, "size": size})
    except OSError as exc:
        log.debug("could not list %s: %s", folder, exc)
        return (False, [], 0)
    entries.sort(key=lambda item: (not item["dir"], item["name"].casefold()))
    return (True, entries[: max(1, limit)], total)

