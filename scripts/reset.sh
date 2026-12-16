#!/usr/bin/env bash
# Deletes ALL local data: users, workspaces, documents, vectors, conversations and evaluation runs.
set -euo pipefail
cd "$(dirname "$0")/.."
read -r -p "This permanently deletes all KnowledgeOS data. Type 'reset' to continue: " ok
[ "$ok" = "reset" ] || { echo "Cancelled."; exit 1; }
docker compose down -v
echo "All data deleted. Run 'docker compose up --build' to start fresh."
