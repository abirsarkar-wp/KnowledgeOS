# Backs up PostgreSQL, Qdrant and uploaded files into .\backups\<timestamp>\  (double-click backup.bat)
$ErrorActionPreference = "Continue"
Set-Location (Split-Path $PSScriptRoot)
function Check($what) { if ($LASTEXITCODE -ne 0) { throw "$what failed" } }
try {
  $out = "backups\" + (Get-Date -Format "yyyyMMdd-HHmmss")
  New-Item -ItemType Directory -Force $out | Out-Null
  $col = (Get-Content .env -ErrorAction SilentlyContinue | Where-Object { $_ -match "^QDRANT_COLLECTION=" } | Select-Object -First 1)
  $col = if ($col) { $col.Split("=", 2)[1].Trim() } else { "" }
  if (-not $col) { $col = "chunks" }
  # files are copied out of the containers, never redirected, so PowerShell can't re-encode the dump
  docker compose exec -T postgres pg_dump -U kos -f /tmp/kos.sql kos; Check "pg_dump"
  docker compose cp postgres:/tmp/kos.sql "$out\postgres.sql"; Check "copying the database dump"
  docker compose cp backend:/data/uploads "$out\uploads"; Check "copying uploaded files"
  $snap = (Invoke-RestMethod -Method Post "http://localhost:6333/collections/$col/snapshots").result.name
  Invoke-WebRequest "http://localhost:6333/collections/$col/snapshots/$snap" -OutFile "$out\qdrant-$col.snapshot" -UseBasicParsing
  Invoke-RestMethod -Method Delete "http://localhost:6333/collections/$col/snapshots/$snap" | Out-Null  # don't let snapshots pile up
  Get-ChildItem -Recurse $out | Where-Object { -not $_.PSIsContainer } | Format-Table Name, Length -AutoSize
  Write-Host "Backup written to $(Resolve-Path $out)" -ForegroundColor Green
} catch {
  Write-Host "ERROR: $_" -ForegroundColor Red
} finally {
  Read-Host "Press Enter to close this window"
}
