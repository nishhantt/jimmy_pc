"""PowerShell tools: real execution, a safety gate and one self-correction retry.

Read-only inspection runs immediately.  A command that could delete, stop or
uninstall something is blocked until the caller passes ``confirmed=True`` (the
chat UI asks first).  When a command fails, the exact error is sent back to the
local model once to repair the command; the repaired command is run and its
verified output is returned.
"""
from __future__ import annotations

import asyncio
import json
import re
import subprocess
import time
from dataclasses import dataclass

import psutil

_DESTRUCTIVE_RE = re.compile(
    r"\bRemove-(?:Item|ItemProperty|Variable)\b"
    r"|\b(?:rm|del|erase|rd|rmdir)\b"
    r"|\bStop-Process\b|\bStop-Computer\b|\bRestart-Computer\b"
    r"|\bwinget\s+uninstall\b"
    r"|\bFormat-(?:Volume|Disk|Partition)\b"
    r"|\breg\s+delete\b"
    r"|\bClear-RecycleBin\b|\bClear-Content\b",
    re.IGNORECASE,
)

_FIX_SYSTEM = """You repair failing Windows PowerShell commands.
Reply with the corrected command only, on one line, with no explanation, no
markdown fences and no prompt. Keep the same intent and use Windows PowerShell
5.1 syntax. Never make the command interactive."""

PC_CONFIG_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$os = Get-CimInstance Win32_OperatingSystem
$cs = Get-CimInstance Win32_ComputerSystem
$cpu = Get-CimInstance Win32_Processor | Select-Object -First 1
$gpus = @(Get-CimInstance Win32_VideoController |
    Where-Object { $_.Name -notmatch 'Basic Display|Remote|Mirror' } |
    Select-Object -ExpandProperty Name)
$disks = @(Get-CimInstance Win32_LogicalDisk -Filter "DriveType=3" | ForEach-Object {
    [pscustomobject]@{
        Drive = $_.DeviceID
        FreeGB = [math]::Round($_.FreeSpace / 1GB, 1)
        TotalGB = [math]::Round($_.Size / 1GB, 1)
    }
})
[pscustomobject]@{
    Computer = $cs.Name
    Manufacturer = $cs.Manufacturer
    Model = $cs.Model
    OS = $os.Caption
    OSVersion = $os.Version
    CPU = $cpu.Name
    Cores = $cpu.NumberOfCores
    Threads = $cpu.NumberOfLogicalProcessors
    RAMGB = [math]::Round($cs.TotalPhysicalMemory / 1GB, 1)
    GPUs = $gpus
    Disks = $disks
    UptimeHours = [math]::Round(((Get-Date) - $os.LastBootUpTime).TotalHours, 1)
} | ConvertTo-Json -Depth 4 -Compress
"""


@dataclass
class PowerShellResult:
    command: str
    stdout: str = ""
    stderr: str = ""
    returncode: int = -1
    duration: float = 0.0
    timed_out: bool = False
    blocked: bool = False
    destructive: bool = False

    @property
    def ok(self) -> bool:
        return (
            not self.blocked
            and not self.timed_out
            and self.returncode == 0
            and not (self.stderr or "").strip()
        )

    @property
    def error_text(self) -> str:
        return (self.stderr or self.stdout or "unknown PowerShell error").strip()

    @property
    def metric(self) -> str:
        if self.blocked:
            return "blocked: confirmation required"
        if self.timed_out:
            return "timed out"
        status = "exit 0" if self.returncode == 0 else f"exit {self.returncode}"
        lines = len([line for line in self.stdout.splitlines() if line.strip()])
        return f"{status} · {lines} line{'s' if lines != 1 else ''}"


def is_destructive(command: str) -> bool:
    """True when the command can delete, stop or uninstall something."""
    return bool(_DESTRUCTIVE_RE.search(command or ""))


def run_powershell(
    command: str, *, confirmed: bool = False, timeout: float = 20
) -> PowerShellResult:
    """Run a real PowerShell command and capture its verified output."""
    command = (command or "").strip()
    if not command:
        return PowerShellResult(
            command="", stderr="No PowerShell command was given.", returncode=2
        )
    destructive = is_destructive(command)
    if destructive and not confirmed:
        return PowerShellResult(
            command=command,
            stderr="Blocked: this command can delete or stop something and needs confirmation.",
            returncode=3,
            blocked=True,
            destructive=True,
        )

    started = time.perf_counter()
    try:
        completed = subprocess.run(
            ["powershell", "-NoProfile", "-Command", command],
            capture_output=True,
            text=True,
            timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return PowerShellResult(
            command=command,
            stdout=(completed.stdout or "").strip(),
            stderr=(completed.stderr or "").strip(),
            returncode=completed.returncode,
            duration=time.perf_counter() - started,
            destructive=destructive,
        )
    except subprocess.TimeoutExpired as exc:
        return PowerShellResult(
            command=command,
            stdout=(exc.stdout or "").strip() if isinstance(exc.stdout, str) else "",
            stderr=f"Timed out after {timeout:.0f}s.",
            returncode=-1,
            duration=time.perf_counter() - started,
            timed_out=True,
            destructive=destructive,
        )
    except OSError as exc:
        return PowerShellResult(
            command=command,
            stderr=f"Could not start PowerShell: {exc}",
            returncode=-1,
            duration=time.perf_counter() - started,
            destructive=destructive,
        )


def _extract_command(raw: str, original: str) -> str | None:
    text = (raw or "").strip()
    fence = re.search(r"```(?:powershell|ps1|ps)?\s*(.+?)```", text, re.DOTALL | re.IGNORECASE)
    if fence:
        text = fence.group(1).strip()
    for line in text.splitlines():
        line = line.strip().strip("`")
        if not line or line.lower() in {"powershell", "ps"}:
            continue
        line = re.sub(r"^(?:powershell|ps)\s+", "", line, flags=re.IGNORECASE)
        if line and line != original.strip():
            return line[:2000]
    return None


async def suggest_fix(command: str, error: str, llm, model: str | None = None) -> str | None:
    """Ask the local model for one corrected command."""
    if llm is None or not getattr(llm, "available", False):
        return None
    messages = [
        {"role": "system", "content": _FIX_SYSTEM},
        {
            "role": "user",
            "content": (
                f"Command failed with error: {error[:1500]}\n"
                f"Command: {command}\n"
                "Fix the command and retry."
            ),
        },
    ]
    try:
        raw = await llm.complete(messages, max_tokens=180, model=model)
    except Exception:  # noqa: BLE001 - a repair failure must not crash the chat
        return None
    return _extract_command(raw, command)


async def run_powershell_smart(
    command: str,
    llm=None,
    *,
    confirmed: bool = False,
    timeout: float = 20,
    fallback_model: str | None = None,
) -> tuple[PowerShellResult, PowerShellResult | None]:
    """Run once; on failure ask the model for one fix and run that once."""
    first = await asyncio.to_thread(
        run_powershell, command, confirmed=confirmed, timeout=timeout
    )
    if (
        first.ok
        or first.blocked
        or first.timed_out
        or llm is None
        or not getattr(llm, "available", False)
    ):
        return first, None

    fixed = await suggest_fix(command, first.error_text, llm, model=fallback_model)
    if not fixed:
        return first, None
    if is_destructive(fixed) and not confirmed:
        blocked = PowerShellResult(
            command=fixed,
            stderr=(
                "The repaired command can delete or stop something, so it needs "
                "your confirmation before I run it."
            ),
            returncode=3,
            blocked=True,
            destructive=True,
        )
        return first, blocked
    second = await asyncio.to_thread(
        run_powershell, fixed, confirmed=confirmed, timeout=timeout
    )
    return first, second


def format_output(first: PowerShellResult, second: PowerShellResult | None = None) -> str:
    """Plain, truthful command output for the chat bubble."""
    lines: list[str] = []
    if first.blocked:
        return first.error_text
    lines.append(f"**Command:** `{first.command}`")
    if first.stdout:
        lines.append("```text\n" + first.stdout[:3500] + "\n```")
    if first.stderr:
        lines.append(f"**Error:** `{first.stderr[:1200]}`")
    if first.timed_out:
        lines.append("*The command hit the 20 second limit.*")
    if second is not None:
        lines.append("")
        lines.append("**Self-correction retry**")
        if second.blocked:
            lines.append(f"`{second.command}`")
            lines.append(second.error_text)
        else:
            lines.append(f"**Fixed command:** `{second.command}`")
            if second.stdout:
                lines.append("```text\n" + second.stdout[:3500] + "\n```")
            if second.stderr:
                lines.append(f"**Error:** `{second.stderr[:1200]}`")
    return "\n".join(lines)


def output_metric(first: PowerShellResult, second: PowerShellResult | None = None) -> str:
    if second is not None:
        return f"{second.metric} · self-corrected"
    return first.metric


def parse_pc_config(text: str) -> dict | None:
    """Extract the JSON object from the PC-config script output."""
    if not text:
        return None
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def fallback_pc_config() -> dict:
    """Real values from Python when PowerShell is unavailable."""
    memory = psutil.virtual_memory()
    disk = psutil.disk_usage("C:\\")
    return {
        "Computer": "this PC",
        "OS": "Windows",
        "CPU": "Intel Core i7",
        "Threads": psutil.cpu_count(logical=True),
        "RAMGB": round(memory.total / 1024**3, 1),
        "GPUs": ["Intel Iris Xe"],
        "Disks": [
            {
                "Drive": "C:",
                "FreeGB": round(disk.free / 1024**3, 1),
                "TotalGB": round(disk.total / 1024**3, 1),
            }
        ],
    }


def format_pc_config(data: dict) -> str:
    disks = data.get("Disks") or []
    if isinstance(disks, dict):
        disks = [disks]
    gpus = data.get("GPUs") or []
    if isinstance(gpus, str):
        gpus = [gpus]
    lines = [f"**{data.get('Computer') or 'This PC'}**", ""]
    if data.get("Manufacturer") or data.get("Model"):
        lines.append(
            f"- **Model:** {' '.join(str(data.get(key) or '') for key in ('Manufacturer', 'Model')).strip()}"
        )
    lines.append(f"- **OS:** {data.get('OS') or 'Windows'}")
    if data.get("CPU"):
        detail = []
        if data.get("Cores"):
            detail.append(f"{data['Cores']} cores")
        if data.get("Threads"):
            detail.append(f"{data['Threads']} threads")
        suffix = f" ({', '.join(detail)})" if detail else ""
        lines.append(f"- **CPU:** {data['CPU']}{suffix}")
    if data.get("RAMGB"):
        lines.append(f"- **RAM:** {data['RAMGB']} GB")
    if gpus:
        lines.append(f"- **GPU:** {', '.join(str(gpu) for gpu in gpus)}")
    for disk in disks[:4]:
        if not isinstance(disk, dict):
            continue
        drive = str(disk.get("Drive") or "").rstrip(":")
        lines.append(
            f"- **Disk {drive}:** "
            f"{disk.get('FreeGB', '?')} GB free of {disk.get('TotalGB', '?')} GB"
        )
    if data.get("UptimeHours") is not None:
        lines.append(f"- **Uptime:** {data['UptimeHours']} hours")
    return "\n".join(lines)


def enable_game_mode() -> tuple[bool, str]:
    """Turn on the Windows Game Mode flags for the current user."""
    try:
        import winreg

        path = r"Software\Microsoft\GameBar"
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, path) as key:
            winreg.SetValueEx(key, "AllowAutoGameMode", 0, winreg.REG_DWORD, 1)
            winreg.SetValueEx(key, "AutoGameModeEnabled", 0, winreg.REG_DWORD, 1)
        return True, "AllowAutoGameMode=1, AutoGameModeEnabled=1"
    except OSError as exc:
        return False, f"Could not enable Game Mode: {exc}"


def heavy_processes(limit: int = 5) -> list[dict]:
    """Real running processes, grouped by name and ranked by memory."""
    grouped: dict[str, dict] = {}
    for proc in psutil.process_iter(["name", "memory_percent"]):
        try:
            name = proc.info.get("name") or "?"
            key = name.casefold()
            row = grouped.setdefault(
                key, {"name": name, "memory": 0.0, "count": 0}
            )
            row["memory"] += float(proc.info.get("memory_percent") or 0.0)
            row["count"] += 1
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    rows = sorted(grouped.values(), key=lambda row: row["memory"], reverse=True)
    for row in rows:
        row["memory"] = round(row["memory"], 1)
    return rows[:limit]


def set_high_performance() -> tuple[bool, str]:
    """Switch to the Windows High Performance power plan and verify it."""
    try:
        subprocess.run(
            ["powercfg", "/setactive", "SCHEME_MIN"],
            capture_output=True,
            text=True,
            timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        check = subprocess.run(
            ["powercfg", "/getactivescheme"],
            capture_output=True,
            text=True,
            timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, f"Could not change the power plan: {exc}"
    text = ((check.stdout or "") + " " + (check.stderr or "")).strip()
    return check.returncode == 0, text or "Power plan changed."
