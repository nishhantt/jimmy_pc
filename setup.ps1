<#
.SYNOPSIS
    One-shot setup for Jimmy.
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\setup.ps1
#>
[CmdletBinding()]
param(
    [switch]$NoShortcut
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

Write-Host ""
Write-Host "  Jimmy - desktop assistant" -ForegroundColor Cyan
Write-Host "  --------------------------------" -ForegroundColor DarkGray

# ---------------------------------------------------------------- Python
function Test-PythonCommand {
    param([string]$Exe, [string[]]$Prefix)
    try {
        & $Exe @Prefix -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)" *> $null
        return ($LASTEXITCODE -eq 0)
    } catch {
        return $false
    }
}

$pyExe = $null
$pyPrefix = @()

if (Test-Path "C:\Program Files\Python312\python.exe") {
    if (Test-PythonCommand "C:\Program Files\Python312\python.exe" @()) {
        $pyExe = "C:\Program Files\Python312\python.exe"
    }
}
if (-not $pyExe -and (Get-Command py -ErrorAction SilentlyContinue)) {
    if (Test-PythonCommand "py" @("-3.12")) {
        $pyExe = "py"; $pyPrefix = @("-3.12")
    } elseif (Test-PythonCommand "py" @("-3.13")) {
        $pyExe = "py"; $pyPrefix = @("-3.13")
    }
}
if (-not $pyExe -and (Get-Command python -ErrorAction SilentlyContinue)) {
    if (Test-PythonCommand "python" @()) {
        $pyExe = "python"
    }
}
if (-not $pyExe) {
    throw "Python 3.11 or newer was not found. Install it from https://www.python.org/downloads/ and tick 'Add python.exe to PATH'."
}
Write-Host "[1/3] Python found: $pyExe $($pyPrefix -join ' ')"

# ---------------------------------------------------------------- venv
$venvPython = Join-Path $root ".venv\Scripts\python.exe"
$venvPythonw = Join-Path $root ".venv\Scripts\pythonw.exe"
if (-not (Test-Path $venvPython)) {
    Write-Host "[2/3] Creating virtual environment..."
    & $pyExe @pyPrefix -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw "Could not create the virtual environment." }
} else {
    Write-Host "[2/3] Virtual environment already exists."
}

Write-Host "[3/3] Installing dependencies (a few minutes on first run)..."
& $venvPython -m pip install --upgrade pip wheel --quiet
& $venvPython -m pip install -r (Join-Path $root "requirements.txt")
if ($LASTEXITCODE -ne 0) { throw "Dependency installation failed. Scroll up for the first error." }

# ---------------------------------------------------------------- icon + shortcut
$iconPath = Join-Path $root "Jimmy.ico"
if (-not (Test-Path $iconPath)) {
    $iconScript = @'
from PIL import Image
size = 256
img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
px = img.load()
c = size / 2
for y in range(size):
    for x in range(size):
        dx, dy = x - c, y - c
        d = (dx * dx + dy * dy) ** 0.5 / c
        if d <= 1.0:
            t = min(1.0, d)
            r = int(88 + (184 - 88) * t)
            g = int(230 + (92 - 230) * t)
            b = int(255 - (255 - 195) * t)
            a = int(255 * (1 - t ** 3))
            px[x, y] = (r, g, b, a)
img.save("Jimmy.ico", sizes=[(256, 256), (64, 64), (48, 48), (32, 32), (16, 16)])
'@
    try {
        $iconScript | & $venvPython -
    } catch {
        Write-Warning "Could not build the icon."
    }
}

if (-not $NoShortcut) {
    try {
        $desktop = [Environment]::GetFolderPath("Desktop")
        $lnk = Join-Path $desktop "Jimmy.lnk"
        $shell = New-Object -ComObject WScript.Shell
        $shortcut = $shell.CreateShortcut($lnk)
        $shortcut.TargetPath = Join-Path $root "run.vbs"
        $shortcut.WorkingDirectory = $root
        $shortcut.Description = "Jimmy desktop assistant"
        if (Test-Path $iconPath) { $shortcut.IconLocation = $iconPath }
        $shortcut.Save()
        Write-Host "      Desktop shortcut created: Jimmy"
    } catch {
        Write-Warning "Could not create the desktop shortcut."
    }
}

# ---------------------------------------------------------------- optional AI
Write-Host ""
if (Get-Command ollama -ErrorAction SilentlyContinue) {
    Write-Host "Ollama is installed. For the best answers run:" -ForegroundColor Green
    Write-Host "    ollama pull qwen2.5:3b"
} else {
    Write-Host "No local AI found. Jimmy still answers from the web (extractive summaries)." -ForegroundColor Yellow
    Write-Host "For fluent answers, either install Ollama or put an API key in .env:"
    Write-Host "    https://ollama.com/download     (free, private, recommended)"
    Write-Host "    copy .env.example .env          (then add GROQ_API_KEY or OPENAI_API_KEY)"
}
Write-Host ""
Write-Host "Done. Start Jimmy with run.bat, the desktop shortcut, or:"
Write-Host "    .\.venv\Scripts\pythonw.exe -m jimmy"
Write-Host ""
Write-Host "Hotkey: Ctrl+Alt+J" -ForegroundColor Cyan
Write-Host ""
