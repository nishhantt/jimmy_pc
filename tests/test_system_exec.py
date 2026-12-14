"""Phase 2 execution tools and Phase 3 state regressions."""
from __future__ import annotations

import asyncio

from jimmy.core.router import route
from tools.system_exec import (
    format_pc_config,
    is_destructive,
    parse_pc_config,
    run_powershell,
    run_powershell_smart,
)


class _StubLLM:
    available = True

    def __init__(self) -> None:
        self.calls = 0

    async def complete(self, messages, max_tokens=None) -> str:  # noqa: ANN001
        self.calls += 1
        return "Write-Output self-corrected"


def test_failing_command_gets_exactly_one_repair() -> None:
    llm = _StubLLM()
    first, second = asyncio.run(
        run_powershell_smart("ThisCommandDoesNotExist12345", llm)
    )
    assert llm.calls == 1
    assert not first.ok
    assert second is not None
    assert second.ok
    assert "self-corrected" in second.stdout


def test_hardware_and_game_mode_routes() -> None:
    assert route("what are my specs").name == "pc_specs"
    assert route("what cpu do i have").name == "pc_specs"
    assert route("show my hardware").name == "pc_specs"
    assert route("enable game mode").name == "game_mode"
    assert route("boost my pc").name == "game_mode"
    assert route("speed up my laptop").name == "game_mode"
    # Explanatory questions stay in chat instead of changing the machine.
    assert route("what is game mode").name != "game_mode"
    assert route("how do i enable game mode").name != "game_mode"


def test_pronoun_follow_ups_keep_the_right_target() -> None:
    assert route("uninstall it").args == {"prefer": "app"}
    assert route("remove it").args == {"prefer": "scan"}
    assert route("delete them").name == "delete_tracked"
    assert route("clean those").name == "delete_tracked"


def test_powershell_route_keeps_raw_command() -> None:
    intent = route('run powershell Get-Process | Where-Object { $_.CPU -gt 1 }')
    assert intent.name == "powershell"
    assert "| Where-Object" in intent.args["command"]
    assert "$_.CPU" in intent.args["command"]


def test_destructive_commands_are_classified() -> None:
    assert is_destructive("Remove-Item C:\\temp -Recurse -Force")
    assert is_destructive("Stop-Process -Name chrome")
    assert is_destructive("winget uninstall Spotify")
    assert is_destructive("reg delete HKCU\\Software\\Foo /f")
    assert not is_destructive("Get-Process | Sort-Object CPU -Descending")


def test_destructive_command_is_blocked_without_confirmation() -> None:
    result = run_powershell("Remove-Item C:\\definitely-not-there -Force")
    assert result.blocked
    assert not result.ok
    assert result.metric == "blocked: confirmation required"


def test_pc_config_parsing_and_formatting() -> None:
    text = (
        'noise before {"Computer":"DESKTOP","OS":"Windows 11",'
        '"CPU":"Intel Core i7","RAMGB":16,"GPUs":["Intel Iris Xe"],'
        '"Disks":[{"Drive":"C:","FreeGB":50.5,"TotalGB":200}]} noise after'
    )
    data = parse_pc_config(text)
    assert data is not None
    formatted = format_pc_config(data)
    assert "**Disk C:**" in formatted
    assert "C::" not in formatted
    assert "Intel Core i7" in formatted
