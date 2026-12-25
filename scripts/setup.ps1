<#
.SYNOPSIS
    One-click installer & self-test for music-to-sheet on Windows (PowerShell).
.DESCRIPTION
    Installs Git, Python 3.12, FFmpeg, and MuseScore 4 via winget (unless -SkipSystem),
    creates .venv, installs CUDA PyTorch if an NVIDIA GPU is detected, installs all Python
    dependencies (with automatic no-compiler fallback if ncls fails without MSVC Build Tools),
    prints an environment doctor check, and runs the full test suite.
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\scripts\setup.ps1
    powershell -ExecutionPolicy Bypass -File .\scripts\setup.ps1 -CpuOnly -SkipSystem
#>
param(
    [switch]$SkipSystem,
    [switch]$SkipTests,
    [switch]$CpuOnly,
    [switch]$WithCpuFast,
    [switch]$Recreate
)

$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoRoot = (Resolve-Path (Join-Path $ScriptDir "..")).Path
$VenvDir = Join-Path $RepoRoot ".venv"

function Refresh-SessionPath {
    $machinePath = [Environment]::GetEnvironmentVariable("Path", "Machine")
    $userPath = [Environment]::GetEnvironmentVariable("Path", "User")
    $env:Path = "$machinePath;$userPath"
    $msDir = "C:\Program Files\MuseScore 4\bin"
    if ((Test-Path $msDir) -and ($env:Path -notlike "*$msDir*")) {
        $env:Path += ";$msDir"
    }
}

Write-Host "=== [1/5] Checking Windows system prerequisites ===" -ForegroundColor Cyan
if (-not $SkipSystem) {
    if (Get-Command winget -ErrorAction SilentlyContinue) {
        $pkgs = @("Git.Git", "Python.Python.3.12", "Gyan.FFmpeg", "MuseScore.MuseScore")
        foreach ($pkg in $pkgs) {
            Write-Host "Ensuring $pkg via winget..."
            winget install --id $pkg --accept-package-agreements --accept-source-agreements --no-upgrade | Out-Null
        }
        Refresh-SessionPath
    } else {
        Write-Warning "winget not found; skipping system package install. Ensure Python 3.12, ffmpeg, and MuseScore 4 are installed."
    }
} else {
    Refresh-SessionPath
}

Write-Host "=== [2/5] Locating Python 3.12 ===" -ForegroundColor Cyan
$PyLauncher = $null
if (Get-Command py -ErrorAction SilentlyContinue) {
    try {
        & py -3.12 --version | Out-Null
        $PyLauncher = @("py", "-3.12")
    } catch {}
}
if (-not $PyLauncher) {
    foreach ($cand in @("python3.12", "python")) {
        if (Get-Command $cand -ErrorAction SilentlyContinue) {
            $ok = & $cand -c "import sys; print(1 if sys.version_info >= (3, 10) else 0)"
            if ($ok.Trim() -eq "1") {
                $PyLauncher = @($cand)
                break
            }
        }
    }
}
if (-not $PyLauncher) {
    throw "Python >= 3.10 not found. Please install Python 3.12 (winget install Python.Python.3.12) and reopen PowerShell."
}

Write-Host "=== [3/5] Creating .venv & installing Python dependencies ===" -ForegroundColor Cyan
if ($Recreate -and (Test-Path $VenvDir)) {
    Remove-Item -Recurse -Force $VenvDir
}
if (-not (Test-Path $VenvDir)) {
    if ($PyLauncher.Count -eq 2) {
        & $PyLauncher[0] $PyLauncher[1] -m venv $VenvDir
    } else {
        & $PyLauncher[0] -m venv $VenvDir
    }
}

$VenvPy = Join-Path $VenvDir "Scripts\python.exe"
$VenvPip = Join-Path $VenvDir "Scripts\pip.exe"

& $VenvPy -m pip install -U pip

if ($CpuOnly) {
    Write-Host "Installing lightweight pure-CPU stack (ONNX Basic Pitch, no PyTorch/TensorFlow)..." -ForegroundColor Green
    & $VenvPip install -e "${RepoRoot}[cpu-fast,video,dev]"
    & $VenvPip install --no-deps "basic-pitch==0.4.0"
} else {
    # Auto-detect NVIDIA GPU for CUDA PyTorch on Windows
    if (Get-Command nvidia-smi -ErrorAction SilentlyContinue) {
        Write-Host "NVIDIA GPU detected via nvidia-smi — installing CUDA PyTorch (cu126)..." -ForegroundColor Green
        & $VenvPip install "torch>=2.6.0" --index-url https://download.pytorch.org/whl/cu126
    }

    # Try standard install first; fall back automatically if ncls fails without MSVC Build Tools
    $installOk = $false
    try {
        & $VenvPip install -e "${RepoRoot}[gpu,video,dev]"
        if ($LASTEXITCODE -eq 0) { $installOk = $true }
    } catch {
        $installOk = $false
    }

    if (-not $installOk) {
        Write-Warning "Standard .[gpu,video,dev] install failed (likely ncls needing MSVC C++ Build Tools). Switching to no-compiler install path..."
        & $VenvPip install -e "${RepoRoot}[video,dev]"
        & $VenvPip install "setuptools>=70,<81" "torch>=2.6.0" beat-this moduleconf pretty_midi pydub soxr einops rotary-embedding-torch
        & $VenvPip install --no-deps "transkun>=2.0"
    }

    if ($WithCpuFast) {
        Write-Host "Installing optional ONNX Basic Pitch pure-CPU fast engine..." -ForegroundColor Green
        & $VenvPip install -e "${RepoRoot}[cpu-fast]"
        & $VenvPip install --no-deps "basic-pitch==0.4.0"
    }
}

Write-Host "=== [4/5] Environment doctor check ===" -ForegroundColor Cyan
& $VenvPy -c "from sheet_song_convert.probe import detect_hardware; import json; print(json.dumps(detect_hardware(), indent=2))"

if (-not $SkipTests) {
    Write-Host "=== [5/5] Running full test suite ===" -ForegroundColor Cyan
    Push-Location $RepoRoot
    try {
        & $VenvPy -m unittest discover -s tests -v
        if ($LASTEXITCODE -ne 0) { throw "Unit tests failed with exit code $LASTEXITCODE" }
    } finally {
        Pop-Location
    }
} else {
    Write-Host "=== [5/5] Skipped tests (-SkipTests) ===" -ForegroundColor Yellow
}

Write-Host ""
Write-Host "Setup complete! Launch the Web GUI (double-click start_gui.bat or run):" -ForegroundColor Green
Write-Host "  .\start_gui.bat"
Write-Host ""
Write-Host "Or convert via CLI:" -ForegroundColor Green
Write-Host "  .\.venv\Scripts\Activate.ps1"
Write-Host "  sheet-convert run `"C:\path\to\piano.mp3`" -o .\output --quantize 8 --require-musescore"
