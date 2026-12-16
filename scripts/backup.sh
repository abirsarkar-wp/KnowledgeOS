#!/usr/bin/env bash
# Backs up PostgreSQL, Qdrant and uploaded files into ./backups/<timestamp>/  (Windows: double-click backup.bat in the project folder)
set -euo pipefail
cd "$(dirname "$0")/.."
out="backups/$(date +%Y%m%d-%H%M%S)"; mkdir -p "$out"
col=$(grep -E '^QDRANT_COLLECTION=' .env 2>/dev/null | cut -d= -f2- | tr -d '\r' || true); col=${col:-chunks}
# files are copied out of the containers, never piped, so the dump's bytes are never re-encoded
docker compose exec -T postgres pg_dump -U kos -f /tmp/kos.sql kos
docker compose cp postgres:/tmp/kos.sql "$out/postgres.sql"
docker compose cp backend:/data/uploads "$out/uploads"
snap=$(curl -sf -X POST "localhost:6333/collections/$col/snapshots" | python3 -c 'import sys,json;print(json.load(sys.stdin)["result"]["name"])')
curl -sf "localhost:6333/collections/$col/snapshots/$snap" -o "$out/qdrant-$col.snapshot"
curl -sf -X DELETE "localhost:6333/collections/$col/snapshots/$snap" > /dev/null  # don't let snapshots pile up inside Qdrant
echo "Backup written to $out"
