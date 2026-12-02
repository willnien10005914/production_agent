# Production AI Agent — Windows launcher (Ollama backend)
# Usage:
#   .\run.ps1              # start API + UI on :8000 (expects Ollama on :11434)
#   .\run.ps1 status       # health + LLM probes
#   .\run.ps1 initdb       # create/migrate DB
#   .\run.ps1 demo         # load synthetic demo data
#   .\run.ps1 test         # unit tests
param(
  [Parameter(Position = 0)]
  [ValidateSet('start', 'status', 'initdb', 'demo', 'sandbox', 'test', 'collector')]
  [string]$Command = 'start'
)

$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

$py = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path $py)) { $py = 'python' }

$env:PYTHONPATH = $PSScriptRoot

function Ensure-Ollama {
  try {
    Invoke-RestMethod -Uri 'http://127.0.0.1:11434/api/tags' -TimeoutSec 2 | Out-Null
    Write-Host 'Ollama already ready on http://127.0.0.1:11434'
    return
  } catch {}
  $ollama = Join-Path $env:LOCALAPPDATA 'Programs\Ollama\ollama.exe'
  if (Test-Path $ollama) {
    Write-Host 'Starting Ollama...'
    Start-Process $ollama -WindowStyle Hidden
    for ($i = 0; $i -lt 30; $i++) {
      Start-Sleep -Seconds 1
      try {
        Invoke-RestMethod -Uri 'http://127.0.0.1:11434/api/tags' -TimeoutSec 1 | Out-Null
        Write-Host 'Ollama ready'
        return
      } catch {}
    }
  }
  Write-Host 'WARN: Ollama not reachable on :11434. Install from https://ollama.com and pull qwen2.5:1.5b' -ForegroundColor Yellow
}

switch ($Command) {
  'start' {
    if (-not (Test-Path '.env')) {
      Copy-Item '.env.example' '.env'
      Write-Host 'Created .env from .env.example — set AGENT_API_KEY and LLM_*'
    }
    # Prefer Ollama on Windows unless already pointed elsewhere
    Get-Content '.env' -ErrorAction SilentlyContinue | ForEach-Object {
      if ($_ -match '^\s*#' -or $_ -match '^\s*$') { return }
      $k, $v = $_ -split '=', 2
      if ($k -and -not [Environment]::GetEnvironmentVariable($k.Trim(), 'Process')) {
        Set-Item -Path ("Env:{0}" -f $k.Trim()) -Value $v
      }
    }
    if (-not $env:LLM_BASE_URL -or $env:LLM_BASE_URL -match ':8080') {
      $env:LLM_BASE_URL = 'http://127.0.0.1:11434/v1'
    }
    if (-not $env:LLM_MODEL -or $env:LLM_MODEL -eq 'qwen2.5-1.5b-instruct') {
      $env:LLM_MODEL = 'qwen2.5:1.5b'
    }
    Ensure-Ollama
    $hostAddr = if ($env:AGENT_HOST) { $env:AGENT_HOST } else { '0.0.0.0' }
    $port = if ($env:AGENT_PORT) { $env:AGENT_PORT } else { '8000' }
    # Free previous listener
    Get-NetTCPConnection -LocalPort ([int]$port) -State Listen -ErrorAction SilentlyContinue |
      ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue }
    Write-Host "Production AI Agent -> http://${hostAddr}:${port}/   (LLM: $env:LLM_BASE_URL model: $env:LLM_MODEL)"
    & $py -m uvicorn app.main:app --host $hostAddr --port $port --workers 1
  }
  'status' {
    $port = if ($env:AGENT_PORT) { $env:AGENT_PORT } else { '8000' }
    Invoke-RestMethod "http://127.0.0.1:$port/api/v1/health" | ConvertTo-Json -Depth 5
    Invoke-RestMethod "http://127.0.0.1:$port/api/v1/health/llm" | ConvertTo-Json -Depth 5
    try { Invoke-RestMethod 'http://127.0.0.1:8000/props' | Select-Object model_alias, build_info, total_slots | ConvertTo-Json }
    catch { Write-Host "props: $($_.Exception.Message)" }
  }
  'initdb' { & $py scripts\init_db.py }
  'demo' { & $py scripts\demo_data.py @args }
  'sandbox' { & $py scripts\sandbox_xu6_simulate.py @args }
  'test' { & $py -m unittest discover -s tests -t . -v @args }
  'collector' {
    if (-not (Test-Path 'collector\collector_config.json')) {
      throw 'Create collector/collector_config.json from collector_config.example.json first.'
    }
    & $py -m collector.windows_collector.collector --config collector\collector_config.json @args
  }
}
