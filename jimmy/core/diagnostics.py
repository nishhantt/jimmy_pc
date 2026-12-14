"""Quick PC health snapshot and plain-English advice."""
from __future__ import annotations

import os
import platform
import time
from datetime import datetime

import psutil

from .cleaner import format_bytes


def _startup_items() -> int:
    count = 0
    try:
        import winreg

        keys = [
            (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run"),
            (winreg.HKEY_LOCAL_MACHINE, r"Software\Microsoft\Windows\CurrentVersion\Run"),
        ]
        for hive, path in keys:
            try:
                with winreg.OpenKey(hive, path) as key:
                    index = 0
                    while True:
                        try:
                            winreg.EnumValue(key, index)
                            count += 1
                            index += 1
                        except OSError:
                            break
            except OSError:
                continue
    except Exception:
        pass

    folders = [
        os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs\Startup"),
        os.path.join(os.environ.get("PROGRAMDATA", ""), r"Microsoft\Windows\Start Menu\Programs\Startup"),
    ]
    for folder in folders:
        try:
            count += sum(1 for entry in os.scandir(folder) if entry.is_file())
        except OSError:
            continue
    return count


def _top_processes(limit: int = 5) -> list[dict]:
    processes = []
    for proc in psutil.process_iter(["pid", "name", "memory_percent"]):
        try:
            proc.cpu_percent(None)
            processes.append(proc)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    time.sleep(0.45)
    rows = []
    for proc in processes:
        try:
            rows.append(
                {
                    "pid": proc.pid,
                    "name": proc.info.get("name") or "?",
                    "cpu": proc.cpu_percent(None),
                    "mem": proc.info.get("memory_percent") or 0.0,
                }
            )
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    rows.sort(key=lambda row: (row["cpu"], row["mem"]), reverse=True)
    return rows[:limit]


def snapshot() -> dict:
    cpu = psutil.cpu_percent(interval=0.4)
    memory = psutil.virtual_memory()
    system_drive = os.environ.get("SystemDrive", "C:") + "\\"
    disk = psutil.disk_usage(system_drive)
    boot = datetime.fromtimestamp(psutil.boot_time())
    uptime = time.time() - psutil.boot_time()
    battery = psutil.sensors_battery()
    return {
        "platform": platform.platform(),
        "cpu_percent": cpu,
        "cpu_count": psutil.cpu_count(logical=True),
        "memory_percent": memory.percent,
        "memory_used": memory.used,
        "memory_total": memory.total,
        "disk_percent": disk.percent,
        "disk_free": disk.free,
        "disk_total": disk.total,
        "boot": boot,
        "uptime_hours": uptime / 3600,
        "battery": (
            {"percent": round(battery.percent), "plugged": battery.power_plugged}
            if battery
            else None
        ),
        "top": _top_processes(),
        "startup_items": _startup_items(),
    }


def verdicts(data: dict) -> list[str]:
    tips: list[str] = []
    if data["memory_percent"] >= 85:
        tips.append("Memory is almost full — close a few heavy apps or browser tabs.")
    elif data["memory_percent"] >= 70:
        tips.append("Memory use is high; closing unused tabs would help.")
    if data["cpu_percent"] >= 80:
        tips.append("The CPU is working hard right now. Check the top process below.")
    if data["disk_free"] < 10 * 1024**3:
        tips.append("Your C: drive is nearly full. A cleanup will free space and speed things up.")
    if data["startup_items"] > 12:
        tips.append(
            f"{data['startup_items']} apps start with Windows. Disabling a few in Task Manager will improve boot time."
        )
    if data["uptime_hours"] > 72:
        tips.append("The PC has been on for over 3 days; a restart clears leaked memory.")
    if data.get("battery") and data["battery"]["percent"] < 20 and not data["battery"]["plugged"]:
        tips.append("Battery is low — plug in the charger.")
    if not tips:
        tips.append("Everything looks healthy. No obvious bottleneck right now.")
    return tips


def report_markdown(data: dict) -> str:
    lines = [
        f"**CPU:** {data['cpu_percent']:.0f}%  ",
        f"**RAM:** {data['memory_percent']:.0f}% used "
        f"({format_bytes(data['memory_used'])} of {format_bytes(data['memory_total'])})  ",
        f"**Disk (C:):** {data['disk_percent']:.0f}% used, "
        f"{format_bytes(data['disk_free'])} free  ",
        f"**Uptime:** {data['uptime_hours']:.1f} hours  ",
    ]
    if data.get("battery"):
        state = "plugged in" if data["battery"]["plugged"] else "on battery"
        lines.append(f"**Battery:** {data['battery']['percent']}% ({state})  ")
    lines.append("")
    lines.append("**Heaviest processes**")
    for row in data["top"]:
        lines.append(
            f"- {row['name']} — CPU {row['cpu']:.0f}%, RAM {row['mem']:.1f}% (PID {row['pid']})"
        )
    lines.append("")
    lines.append("**My take**")
    for tip in verdicts(data):
        lines.append(f"- {tip}")
    return "\n".join(lines)


def spoken_summary(data: dict) -> str:
    tips = verdicts(data)
    memory = data["memory_percent"]
    cpu = data["cpu_percent"]
    free = format_bytes(data["disk_free"])
    return (
        f"CPU is at {cpu:.0f} percent, memory at {memory:.0f} percent, and you have {free} free on C. "
        f"{tips[0]}"
    )
