# KnowledgeOS

[![CI](https://github.com/abirsarkar-wp/knowledgeos/actions/workflows/ci.yml/badge.svg)](https://github.com/abirsarkar-wp/knowledgeos/actions/workflows/ci.yml)

A private, inspectable knowledge assistant. Upload company documents, ask questions, and get answers that cite the exact passage, page and version they came from, or an honest "not found". Everything runs on your own machine: **₹0 / $0**, no cloud, no API keys.

```mermaid
flowchart TD
  UI[Next.js UI :3000] --> API[FastAPI :8000<br/>auth · roles · validation]
  API --> ING[Ingestion<br/>validate → extract → chunk]
  API --> RAG[Query pipeline<br/>ACL filter → dense + BM25 → RRF → rerank]
  API --> EVAL[Evaluation runner<br/>Recall@K · MRR · nDCG · abstention]
  ING --> OL[Ollama<br/>embeddings + chat]
  RAG --> OL
  ING --> QD[(Qdrant<br/>dense + sparse vectors)]
  RAG --> QD
  API --> PG[(PostgreSQL<br/>users · docs · versions · chats · traces · eval runs)]
  ING --> FS[(Local volume<br/>original files)]
```

| Answer with a citation and the exact passage | Retrieval inspector: dense, BM25 and fused results |
|---|---|
| ![Chat with citation](docs/screenshots/chat-citations.png) | ![Retrieval inspector](docs/screenshots/retrieval-inspector.png) |
| **Documents: status, versions, chunks** | **Evaluation dashboard: metrics by category** |
| ![Documents](docs/screenshots/documents.png) | ![Evaluation](docs/screenshots/evaluation.png) |

These screenshots were rendered from a backup of a real run on a 16 GB Windows laptop (qwen2.5:7b, embeddinggemma).

## Zero-cost stack

| Piece | Tool | Cost |
|---|---|---|
| Chat + embedding models | [Ollama](https://ollama.com), local | Free |
| Vector search (dense + BM25) | Qdrant | Free |
| App database | PostgreSQL 16 | Free |
| API / UI | FastAPI / Next.js | Free |
| Reranker (optional) | `BAAI/bge-reranker-base` via sentence-transformers | Free |
| Code + CI | GitHub + GitHub Actions (public repo) | Free |

**You need:** Git, Docker Desktop, Ollama, and **8 GB RAM minimum** (16 GB comfortable). No GPU needed; answers are just slower on CPU.

## Run it

```bash
# 1. Models (one-time, ~3 GB)
ollama pull qwen2.5:3b        # chat model for 8 GB RAM; with 16 GB+ use qwen2.5:7b (exact citations) and set CHAT_MODEL
ollama pull embeddinggemma    # embeddings

# 2. Config
cp .env.example .env
python3 -c "import secrets; print(secrets.token_hex(32))"   # paste into SECRET_KEY in .env

# 3. Start
docker compose up --build -d

# 4. Load the synthetic demo corpus + a demo account
docker compose exec backend python -m app.seed
```

**On Windows** you can do all four steps by double-clicking `start.bat`: on the first run it creates `.env` from `.env.example` with a random `SECRET_KEY`. It checks Docker and Ollama, downloads the models, starts everything, loads the demo data and logs to `run.log`.

Open **http://localhost:3000** and sign in as `demo@knowledgeos.local` / `demo-password`.
API docs: http://localhost:8000/docs · Qdrant dashboard: http://localhost:6333/dashboard

Ollama in Docker instead of on your machine: set `OLLAMA_BASE_URL=http://ollama:11434` in `.env`, run `docker compose --profile ollama up -d`, then `docker compose exec ollama ollama pull qwen2.5:3b` (and `embeddinggemma`).

## Demo walkthrough

1. **Health:** http://localhost:8000/health shows postgres / qdrant / ollama.
2. **Documents tab:** six synthetic files (PDF, DOCX, CSV, Markdown) with status, versions and chunk counts. Click **Chunks** to see page numbers, heading paths and the table rows kept with their column names.
3. **Ask tab:**
   - *"How many days of paid annual leave do full-time employees get?"* Click a citation to see the passage on the right.
   - *"Can I keep customer payment details on my own phone?"* (paraphrase → semantic retrieval)
   - *"How do I fix error code E550?"* (exact identifier; compare **Dense** vs **Hybrid**)
   - *"How many annual leave days did employees get under the 2024 rules?"* (the old FAQ conflicts with the current policy)
   - *"What is the company's parental leave policy?"* (not in the corpus → abstains)
   - Follow up with *"what about contractors?"* in the same conversation.
4. **Retrieval inspector:** dense, BM25, fused and reranked candidates side by side, with scores and timings.
5. **Evaluation tab:** run `demo.jsonl` with Dense + Hybrid. Tick *generate answers* to also score abstention, citation precision and answer match (slow on CPU).
6. **Members tab:** register a second account, add it as `member`, and confirm it can ask but can't upload, can't see other workspaces, and can't open another person's traces.

## Evaluation

Latest measured results: [`evaluation/reports/2026-12-16-demo.md`](evaluation/reports/2026-12-16-demo.md). On the demo set, qwen2.5:7b made the right answer-or-refuse decision on 32/32 questions with every citation correct, at about 26 s per answer on CPU. qwen2.5:3b also got 32/32 decisions right, 2–3x faster, but cited the wrong passage about 1 time in 6.

`evaluation/datasets/demo.jsonl` has 32 labelled cases: direct, paraphrase, exact identifier, table lookup, multi-hop, conflicting evidence, and unanswerable. Each case carries `split: dev | test`. Tune on **dev**, report **test**.

Labels name the source file and an evidence phrase, not chunk IDs, so they survive re-uploads and chunk-size changes:

```json
{"case_id": "hr-001", "question": "How many days of paid annual leave...?", "answerable": true, "category": "direct",
 "expected_source": "leave-policy.md", "evidence": "20 days of paid annual leave", "answer_contains": ["20"], "split": "dev"}
```

| Metric | Meaning |
|---|---|
| recall / precision / MRR / nDCG / hit @K | Did the relevant chunk come back, and how high? |
| gate abstention correct | Does the score threshold alone separate answerable from unanswerable? (no LLM needed) |
| abstention correct | Did the full system answer answerable questions and refuse the rest? |
| citation precision | Fraction of cited chunks that are actually relevant |
| answer match | Answer contains the expected key fact |
| p50 / p95 latency | Per query, end to end |

Every run stores the dataset hash, models, chunk settings, `min_score` and `top_k`. Save a report with `curl -H "Authorization: Bearer $TOKEN" localhost:8000/api/v1/evaluations/runs/<id> > evaluation/reports/<date>.json`.

**Experiments from the spec:**
- **A vs B:** Dense vs Hybrid.
- **C:** add `hybrid_rerank` (set `WITH_RERANK=1` and `RERANK_MODEL=BAAI/bge-reranker-base`, then `docker compose up --build -d`). Measured: MRR 0.935 → 0.957 for about 2.8 s more per question on CPU.
- **D:** change `CHUNK_WORDS` / `CHUNK_OVERLAP_WORDS`, restart, reindex the documents, then re-run.
- **E:** change `MIN_SCORE` and compare abstention.

Add your own cases to reach the 100–200 the spec recommends.

## Tests

```bash
cd backend && pip install -r requirements.txt && pytest -q
```

Tests use stand-in models, so they need no Docker or Ollama. They cover:
- file validation
- chunking
- PDF/DOCX/MD/CSV extraction
- password hashing and token signing
- RRF and the metrics
- end-to-end upload → hybrid/rerank query → citation
- cross-workspace isolation for search, chunks, files, traces, conversations and evals
- roles
- conversations and feedback
- versioning, reindex, archive and hard delete
- prompt-injection wrapping
- failed ingestion never becoming `ready`
- a full run of the shipped dataset against the shipped corpus

To run against real servers: `DATABASE_URL=postgresql+psycopg://... QDRANT_URL=http://localhost:6333 pytest -q`.

CI (`.github/workflows/ci.yml`) runs the backend tests, the frontend typecheck and build, and validates the compose file.

## Security model

- **Identity:** scrypt password hashes and HMAC-signed tokens (12 h). Every non-health route checks the token and the workspace role server-side. Users outside a workspace get `404`, so they can't tell whether it exists.
- **Retrieval ACL:** the allowed workspace and active document versions come from PostgreSQL and are applied *inside* the Qdrant query. Text from other workspaces, and from archived or old versions, never reaches the model.
- **Grounding:** each retrieved passage is shown to the model as a numbered, untrusted `<evidence>` block; a document cannot close that tag early. The model cites source numbers, which code maps back to the exact passages; numbers it was never shown are removed and flagged, and an answer with no valid citation is replaced by "not found". If even the best match scores below `MIN_SCORE` (0.25, measured on the demo set), it says "not found" without calling the model.
- **Files:** extension plus magic-byte checks, a size limit, and server-generated storage paths. Nothing in an upload is ever executed.
- **Privacy:** traces store IDs, scores and timings, not document text. Ports bind to `127.0.0.1` only. The demo corpus is synthetic.

| Role | Can |
|---|---|
| admin | everything, incl. members and evaluations |
| manager | upload, reindex, archive, delete documents |
| member | ask questions, see own conversations and traces |
| evaluator | ask questions, run evaluations, inspect anyone's traces in the workspace |

## Operations

- **Backup:** double-click `backup.bat` (next to `start.bat`) on Windows, or run `scripts/backup.sh`. It saves the database, the uploaded files and a Qdrant snapshot to `backups/<time>/` while the app is running.
- **Restore** into a fresh install (after a reset, or on a new machine), from the project folder, with `<time>` replaced by the backup's folder name:
  ```bash
  docker compose up -d postgres qdrant
  docker compose cp backups/<time>/postgres.sql postgres:/tmp/kos.sql
  docker compose exec -T postgres psql -U kos -d kos -v ON_ERROR_STOP=1 -f /tmp/kos.sql
  curl -X POST "http://localhost:6333/collections/chunks/snapshots/upload?priority=snapshot" -F "snapshot=@backups/<time>/qdrant-chunks.snapshot"
  # (if you set QDRANT_COLLECTION, use that name instead of "chunks" in the line above)
  docker compose create backend
  docker compose cp backups/<time>/uploads/. backend:/data/uploads/
  docker compose up -d
  ```
  Restore before the app's first start; it needs an empty database. Logins, documents, chats and evaluation runs all come back.
- **Reset:** `scripts/reset.sh` (or `docker compose down -v` on Windows) deletes **all** data. Make a backup first.
- **Reindex** (Documents tab) re-runs the latest version with the current chunking/embedding settings.
- **Changing `EMBEDDING_MODEL`:** vectors of different sizes can't share a collection. Back up, then reset or set a new `QDRANT_COLLECTION`, and reindex.
- **Schema changes:** edit `backend/app/database.py`, then from `backend/` run `alembic revision --autogenerate -m "..."`. Migrations run automatically on startup.

## Layout

```
backend/app/
  main.py        routes: auth, workspaces, documents, chat, inspector, evaluations
  ingestion.py   validation, extraction (PDF/DOCX/TXT/MD/CSV), normalization, chunking
  retrieval.py   Qdrant collection, BM25 sparse vectors, dense/sparse search, RRF, rerank
  generation.py  grounded prompt, citation validation, abstention
  rag.py         the one query pipeline (chat + evaluation share it)
  evaluation.py  datasets, metrics, runner
  providers.py   Ollama adapter + optional reranker (swap here to change providers)
  auth.py        passwords + tokens
  database.py    SQLAlchemy models;  migrations/ = Alembic
  seed.py        demo account + corpus
backend/tests/   test suite
frontend/        Next.js UI (app/, components/, lib/api.ts)
data/            synthetic demo documents
evaluation/      datasets/*.jsonl, reports/
scripts/         backup.sh, reset.sh
```

## Known limits

- Answers are only as good as the local model. qwen2.5:3b sometimes cites the wrong passage even when its answer is right, and once mixed up the old and current leave rules; qwen2.5:7b fixed both on the demo set. Measure your own documents with the Evaluation tab.
- No OCR: scanned PDFs fail with "no extractable text".
- Follow-up questions are searched by joining them to the previous question, not by an LLM rewrite.
- No login rate limiting or password reset. It's built for one machine; put an authenticated tunnel in front before sharing it.
- Ingestion and evaluation run as background tasks inside the API process. A restart mid-job marks that job `failed` on startup: click **Reindex** (or re-upload the same file), or re-run the evaluation. Run a single API process; several workers would mark each other's live jobs as failed.
- Word counts stand in for tokens when sizing chunks.
- No LLM-as-judge faithfulness score; answer metrics are deterministic label checks.

## Resume bullets (use once you've run it and measured your own numbers)

- Built a document-grounded RAG platform with FastAPI, Qdrant, PostgreSQL and local Ollama models, with multi-format ingestion, heading/page-aware chunking and versioned indexing.
- Implemented hybrid retrieval (dense + BM25 sparse vectors with Reciprocal Rank Fusion) and optional cross-encoder reranking, with ACL filters enforced inside the vector query.
- Built a reproducible evaluation harness (Recall@K, MRR, nDCG, abstention and citation precision) over a labelled dev/test dataset, plus a retrieval inspector UI.
