<#
.SYNOPSIS
  DeskPaws setup for Windows 10/11.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
  powershell -ExecutionPolicy Bypass -File scripts\setup.ps1 -Optional -InstallOllama

.PARAMETER Optional       Also install optional extras (openWakeWord, Porcupine, Kokoro, OpenCV, window tracking).
.PARAMETER InstallOllama  Install Ollama with winget when it is missing.
.PARAMETER NoModels       Do not pull the default Ollama models.
.PARAMETER NoVoice        Skip downloading the offline voice files.
.PARAMETER NoBuild        Skip npm install / build.
#>
[CmdletBinding()]
param(
  [switch]$Optional,
  [switch]$InstallOllama,
  [switch]$NoModels,
  [switch]$NoVoice,
  [switch]$NoBuild
)
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$Backend = Join-Path $Root 'backend'
$Venv = Join-Path $Backend '.venv'
$VenvPy = Join-Path $Venv 'Scripts\python.exe'

function Step($t) { Write-Host "`n$t" -ForegroundColor Cyan }
function Ok($t)   { Write-Host "  [ok] $t" -ForegroundColor Green }
function Warn($t) { Write-Host "  [!]  $t" -ForegroundColor Yellow }
function Fail($t) { Write-Host "  [x]  $t" -ForegroundColor Red; exit 1 }
function Run($exe, [string[]]$argv) {
  & $exe @argv
  if ($LASTEXITCODE -ne 0) { throw "$exe $($argv -join ' ') failed with exit code $LASTEXITCODE" }
}

# --------------------------------------------------------------------- python
Step '1/4  Python backend'
$py = $null
foreach ($v in '3.12', '3.11', '3.13', '3.10') {
  try { & py "-$v" -c 'import sys' 2>$null; if ($LASTEXITCODE -eq 0) { $py = @('py', "-$v"); break } } catch {}
}
if (-not $py) {
  $cmd = Get-Command python -ErrorAction SilentlyContinue
  if ($cmd) {
    & python -c 'import sys; sys.exit(0 if (3,10) <= sys.version_info[:2] <= (3,13) else 1)'
    if ($LASTEXITCODE -eq 0) { $py = @('python') }
  }
}
if (-not $py) { Fail 'Python 3.10 - 3.13 is required:  winget install Python.Python.3.12' }
$pyExe = $py[0]; $pyArgs = @($py | Select-Object -Skip 1)
Ok ("Using " + (& $pyExe @pyArgs --version))
if (-not (Test-Path $VenvPy)) { Run $pyExe ($pyArgs + @('-m', 'venv', $Venv)) }
Run $VenvPy @('-m', 'pip', 'install', '--upgrade', 'pip', 'wheel', '--quiet')
Run $VenvPy @('-m', 'pip', 'install', '-r', (Join-Path $Backend 'requirements.txt'))
if ($Optional) {
  try { Run $VenvPy @('-m', 'pip', 'install', '-r', (Join-Path $Backend 'requirements-optional.txt')) }
  catch { Warn 'Some optional packages failed to install (the app works without them).' }
}
Push-Location $Backend
try { Run $VenvPy @('-c', 'import companion, uvicorn') } finally { Pop-Location }
Ok "Backend environment ready: $Venv"

# ---------------------------------------------------------------------- voice
Step '2/4  Offline voice files (wake word, speech recognition, Adam & Eva voices)'
if (-not $NoVoice) {
  Push-Location $Backend
  try { Run $VenvPy @('-m', 'companion.voice.assets', '--defaults') }
  catch { Warn 'Voice download failed - retry later in the app (Setup tab).' }
  finally { Pop-Location }
} else { Warn 'Skipped (-NoVoice).' }

# --------------------------------------------------------------------- ollama
Step '3/4  Ollama + default models'
$ollama = Get-Command ollama -ErrorAction SilentlyContinue
if (-not $ollama -and $InstallOllama) {
  if (Get-Command winget -ErrorAction SilentlyContinue) {
    Run 'winget' @('install', '--id', 'Ollama.Ollama', '-e', '--accept-source-agreements', '--accept-package-agreements')
    $env:Path = [Environment]::GetEnvironmentVariable('Path', 'User') + ';' + [Environment]::GetEnvironmentVariable('Path', 'Machine')
    $ollama = Get-Command ollama -ErrorAction SilentlyContinue
  } else { Warn 'winget not available - install Ollama from https://ollama.com/download/windows' }
}
if ($ollama) {
  Ok 'Ollama installed'
  try { Invoke-RestMethod -Uri 'http://127.0.0.1:11434/api/version' -TimeoutSec 3 | Out-Null }
  catch {
    Warn 'Ollama is not running - starting it'
    $app = Join-Path $env:LOCALAPPDATA 'Programs\Ollama\ollama app.exe'
    if (Test-Path $app) { Start-Process $app } else { Start-Process ollama -ArgumentList 'serve' -WindowStyle Hidden }
    Start-Sleep -Seconds 4
  }
  if (-not $NoModels) {
    $have = (& ollama list) -join "`n"
    foreach ($m in 'qwen2.5:3b', 'qwen3-vl:2b') {
      if ($have -match [regex]::Escape($m)) { Ok "$m already present" }
      else {
        Write-Host "  pulling $m ..."
        & ollama pull $m
        if ($LASTEXITCODE -ne 0) { Warn "Pull of $m failed - retry from the app's Setup tab" }
      }
    }
  }
} else {
  Warn 'Ollama is not installed: https://ollama.com/download/windows  (or re-run with -InstallOllama)'
  Warn "The app's Setup tab pulls the default models (qwen2.5:3b, qwen3-vl:2b) with one click."
}

# -------------------------------------------------------------------- desktop
Step '4/4  Desktop app (Electron + React)'
if (-not $NoBuild) {
  if (-not (Get-Command npm -ErrorAction SilentlyContinue)) { Fail 'Node.js 20+ is required:  winget install OpenJS.NodeJS.LTS' }
  $major = [int]((& node -p 'process.versions.node.split(".")[0]'))
  if ($major -lt 20) { Fail "Node.js 20+ is required (found $(& node --version))" }
  Push-Location $Root
  try {
    if (Test-Path 'package-lock.json') { Run 'npm' @('ci') } else { Run 'npm' @('install') }
    Run 'npm' @('run', 'build')
  } finally { Pop-Location }
  Ok 'Built'
}

Write-Host "`nDone!" -ForegroundColor Green
Write-Host '  Start DeskPaws:        npm start'
Write-Host '  Development mode:      npm run dev'
Write-Host '  Windows installer:     npm run dist'
