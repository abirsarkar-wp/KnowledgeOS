"""Create a demo user + workspace and upload the synthetic corpus.
Run: docker compose exec backend python -m app.seed"""
import sys
import time
from pathlib import Path

import httpx

from .config import settings

EMAIL, PASSWORD = "demo@knowledgeos.local", "demo-password"


def run(http: httpx.Client) -> str:
    r = http.post("/api/v1/auth/register", json={"email": EMAIL, "password": PASSWORD, "display_name": "Demo Admin"})
    if r.status_code == 409:
        r = http.post("/api/v1/auth/login", json={"email": EMAIL, "password": PASSWORD})
    r.raise_for_status()
    h = {"Authorization": f"Bearer {r.json()['token']}"}

    ws = next((w for w in http.get("/api/v1/workspaces", headers=h).json() if w["name"] == "Demo"), None)
    if ws:  # already seeded: never re-upload, or documents you deleted or archived would come back on every start
        print("  Demo workspace already exists; leaving its documents as they are")
        ws_id = ws["id"]
    else:
        ws_id = http.post("/api/v1/workspaces", json={"name": "Demo"}, headers=h).json()["id"]
    for p in sorted(Path(settings.demo_dir).iterdir()) if not ws else []:
        if p.suffix.lower() in (".pdf", ".docx", ".txt", ".md", ".csv"):
            r = http.post(f"/api/v1/workspaces/{ws_id}/documents", files={"file": (p.name, p.read_bytes())}, headers=h)
            print(f"  {p.name}: {r.json().get('status', r.text)}")

    for _ in range(300):  # ingestion is async; wait up to ~10 min on slow CPUs
        docs = http.get(f"/api/v1/workspaces/{ws_id}/documents", headers=h).json()
        if all(d["status"] in ("ready", "failed") for d in docs):
            break
        time.sleep(2)
    for d in docs:
        print(f"  {d['filename']}: {d['status']}" + (f" ({d['latest_version']['error']})" if d["status"] == "failed" else ""))
    print(f"\nSign in at http://localhost:3000 as {EMAIL} / {PASSWORD}  (workspace 'Demo')")
    return ws_id


if __name__ == "__main__":
    run(httpx.Client(base_url=sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000", timeout=120))
