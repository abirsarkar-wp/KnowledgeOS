# Starts KnowledgeOS on Windows: checks Docker + Ollama, pulls models, starts containers, loads demo data.
$ErrorActionPreference = "Continue"
Set-Location $PSScriptRoot
Start-Transcript -Path "$PSScriptRoot\run.log" -Force | Out-Null
function Step($m) { Write-Host "`n==> $m" -ForegroundColor Cyan }
function EnvValue($name, $default) {
  $line = Get-Content .env | Where-Object { $_ -match "^$name=" } | Select-Object -First 1
  if ($line) { $v = $line.Split("=", 2)[1].Trim(); if ($v) { return $v } }
  return $default
}

try {
  if (-not (Test-Path .env)) { Copy-Item .env.example .env; Write-Host "Created .env from .env.example" }
  if (-not (EnvValue "SECRET_KEY" "")) {  # no Python needed: a 32-byte key from the OS random generator
    $bytes = New-Object byte[] 32
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    $key = -join ($bytes | ForEach-Object { $_.ToString("x2") })
    $lines = (Get-Content .env) -replace '^SECRET_KEY=.*$', "SECRET_KEY=$key"
    if (-not ($lines -match '^SECRET_KEY=')) { $lines += "SECRET_KEY=$key" }
    [IO.File]::WriteAllText("$PSScriptRoot\.env", ($lines -join "`n") + "`n")  # LF, no BOM: docker compose reads it as-is
    Write-Host "Wrote a new random SECRET_KEY into .env"
  }

  Step "Checking Docker"
  if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    throw "Docker is not installed. Install Docker Desktop from https://www.docker.com/products/docker-desktop/ then run start.bat again."
  }
  docker info *> $null
  if ($LASTEXITCODE -ne 0) {
    foreach ($dd in @("$env:LOCALAPPDATA\Programs\DockerDesktop\Docker Desktop.exe", "$env:LOCALAPPDATA\Programs\DockerDesktop\frontend\Docker Desktop.exe", "$env:ProgramFiles\Docker\Docker\Docker Desktop.exe")) {
      if (Test-Path $dd) { Start-Process $dd; break }
    }
    Write-Host "Waiting for Docker Desktop to start (up to 5 minutes)..."
    for ($i = 0; $i -lt 60; $i++) { Start-Sleep 5; docker info *> $null; if ($LASTEXITCODE -eq 0) { break } }
    if ($LASTEXITCODE -ne 0) { throw "Docker Desktop is not running. Open it, wait until it says 'Engine running', then run start.bat again." }
  }
  docker --version
  $ramGB = [math]::Round((Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory / 1GB)
  Write-Host "RAM: $ramGB GB"
  if ($ramGB -lt 8) { Write-Host "Warning: under 8 GB RAM; answers will be slow or fail. Close other apps." -ForegroundColor Yellow }

  Step "Checking Ollama"
  $ollama = (Get-Command ollama -ErrorAction SilentlyContinue).Source
  if (-not $ollama) {
    $p = "$env:LOCALAPPDATA\Programs\Ollama\ollama.exe"
    if (Test-Path $p) { $ollama = $p } else { throw "Ollama is not installed. Install it from https://ollama.com/download then run start.bat again." }
  }
  $up = $false
  try { Invoke-RestMethod http://localhost:11434/api/tags -TimeoutSec 3 | Out-Null; $up = $true } catch {}
  if (-not $up) {
    Start-Process $ollama -ArgumentList "serve" -WindowStyle Hidden
    for ($i = 0; $i -lt 20; $i++) { Start-Sleep 2; try { Invoke-RestMethod http://localhost:11434/api/tags -TimeoutSec 3 | Out-Null; $up = $true; break } catch {} }
    if (-not $up) { throw "Ollama did not start. Open the Ollama app, then run start.bat again." }
  }
  & $ollama --version

  $chat = EnvValue "CHAT_MODEL" "qwen2.5:3b"
  $embed = EnvValue "EMBEDDING_MODEL" "embeddinggemma"
  Step "Downloading models $chat and $embed (first time only, about 3 GB)"
  foreach ($m in @($chat, $embed)) {
    for ($try = 1; $try -le 3; $try++) {
      & $ollama pull $m
      if ($LASTEXITCODE -eq 0) { break }
      Write-Host "Download of $m interrupted (attempt $try of 3); retrying..." -ForegroundColor Yellow
      try { Invoke-RestMethod http://localhost:11434/api/tags -TimeoutSec 3 | Out-Null } catch { Start-Process $ollama -ArgumentList "serve" -WindowStyle Hidden }
      Start-Sleep 5
    }
    if ($LASTEXITCODE -ne 0) { throw "Could not download $m. Check your internet connection and run start.bat again." }
  }

  Step "Building and starting containers (first time takes 5-15 minutes)"
  docker compose up --build -d
  if ($LASTEXITCODE -ne 0) { throw "docker compose failed; see the messages above" }

  Step "Waiting for the API"
  $health = $null
  for ($i = 0; $i -lt 60; $i++) {
    try { $health = Invoke-RestMethod http://localhost:8000/health -TimeoutSec 3; break } catch { Start-Sleep 3 }
  }
  if (-not $health) { docker compose logs --tail 40 backend; throw "The API did not come up" }
  $health | Format-List
  if ($health.ollama -ne "ok") { Write-Host "Warning: the API cannot reach Ollama at host.docker.internal:11434" -ForegroundColor Yellow }

  Step "Loading demo documents (embedding them can take a minute or two)"
  docker compose exec -T backend python -m app.seed
  if ($LASTEXITCODE -ne 0) { throw "Loading demo data failed" }

  Step "Waiting for the web app"
  for ($i = 0; $i -lt 40; $i++) {
    try { Invoke-WebRequest http://localhost:3000 -UseBasicParsing -TimeoutSec 3 | Out-Null; break } catch { Start-Sleep 3 }
  }
  Start-Process "http://localhost:3000"
  Write-Host "`nKNOWLEDGEOS IS RUNNING at http://localhost:3000" -ForegroundColor Green
  Write-Host "Sign in: demo@knowledgeos.local / demo-password"
  Write-Host "Stop it later with:  docker compose down   (in this folder)"
} catch {
  Write-Host "`nERROR: $_" -ForegroundColor Red
} finally {
  Stop-Transcript | Out-Null
  Read-Host "`nPress Enter to close this window"
}
