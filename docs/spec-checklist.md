# KnowledgeOS: checked against the project plan

This list compares what was built with the technical specification (*KnowledgeOS Project Documentation*), requirement by requirement. **Done** means built and covered by a test or a measured run. **Partly** and **Not built** say exactly what is missing.

Checked on 16 December 2026, at commit `5bc498b` and later.

## Functional requirements (spec 2.3)

| ID | Requirement | Status | Where / how it is checked |
|---|---|---|---|
| FR-01 | Create workspaces and manage membership | Done | `main.py` workspaces and members routes; role tests; Members tab |
| FR-02 | Upload PDF, DOCX, TXT, Markdown, CSV | Done | `ingestion.py` extractors; extraction tests; the six demo documents |
| FR-03 | Validate type, extension, size, content hash | Done | `ingestion.validate` (extension, magic bytes, size, binary check, zip-bomb guard), SHA-256 duplicate detection |
| FR-04 | Extract text, keep page/section metadata | Done | PDF page numbers, DOCX heading paths and tables, Markdown headings, CSV rows with column names |
| FR-05 | Chunk text, embed in batches | Done | `ingestion.chunk` (350 words, 50 overlap, never across a page or section); embeddings in batches of 32 |
| FR-06 | Store vectors and filterable metadata in Qdrant | Done | dense + BM25 sparse vectors with workspace, document, version and passage payload, with payload indexes |
| FR-07 | Dense and keyword retrieval with workspace ACL filters | Done | `retrieval.search`; the filter is built from PostgreSQL and applied inside every Qdrant query; isolation tests |
| FR-08 | Fuse candidates, optionally rerank | Done | RRF (k = 60); optional cross-encoder `BAAI/bge-reranker-base`; measured in the report |
| FR-09 | Grounded answers with validated citations | Done | numbered sources, JSON reply, citations mapped back and checked in code |
| FR-10 | Abstain when evidence is missing or below threshold | Done | `MIN_SCORE` gate, the model's own refusal, and "no valid citation means no answer" |
| FR-11 | Store conversations, messages, feedback | Done | conversation, message and feedback tables; feedback tests; Helpful / Not helpful in the UI |
| FR-12 | Run evaluation sets, persist summaries | Done | Evaluation tab and API; every run and every case is stored |
| FR-13 | Retrieval diagnostics for authorized evaluators | Done | Retrieval inspector; members see only their own traces, evaluators and admins see all |
| FR-14 | Versions, reindexing and deletion | Done | versions per file name, rollback by re-upload, reindex (double clicks refused), archive, hard delete |

## Non-functional requirements (spec 2.4)

| Category | Requirement | Status | Evidence |
|---|---|---|---|
| Security | Never retrieve a passage the user cannot access | Done | ACL inside the vector query; outsiders get 404 everywhere; tests for search, passages, files, traces, chats, evals |
| Reliability | A failed stage never marks a document indexed | Done | `ready` only after every stage and a vector count check; tests for failures and restarts |
| Traceability | Each answer references the retrieval request and the exact versions | Done | every message stores its request ID; citations name passages, which name their version; old citations still open the version they came from |
| Performance | Measure p50/p95 by stage; no claims before benchmarking | Done | per-stage timings in every trace; p50/p95 in every evaluation run; all claims come from the report |
| Maintainability | Clear boundaries, typed schemas, automated tests | Done | modules by job, Pydantic request models, 41 tests in CI |
| Portability | Reproducible with Docker Compose and documented variables | Done | `docker-compose.yml`, `.env.example`, README section 6; a fresh clone was started and tested end to end |
| Privacy | No raw document content, credentials or personal data in logs | Done | logs carry IDs, counts and timings; traces store passage IDs and scores, not text |
| Usability | Upload progress, indexing errors, citations, clear no-answer state | Done | "Uploading…", live status, error text per version, citation buttons and evidence panel, "no supporting evidence" badge |

## MVP acceptance criteria (spec 16.1)

| Area | Status | Evidence |
|---|---|---|
| Local run from a clean clone | Done | fresh clone started with the README steps and passed the 17-step browser test; `start.bat` on Windows |
| Upload | Done | validation, storage, status per version |
| Extraction | Done | PDF pages, DOCX headings and tables |
| Chunking | Done | stable IDs, version, page/section, content hash |
| Indexing | Done | 768-dimension vectors with metadata; dimension mismatch is refused |
| Retrieval | Done | dense, hybrid and hybrid + rerank, compared in the report |
| Answer | Done | answers from retrieved context only, cites only retrieved passages, abstains |
| Authorization | Done | search, open, download and cite all limited to the workspace |
| Evaluation | Done | 101-case dataset, per-case and aggregate metrics |
| Testing in CI | Done | unit, integration, access-control and end-to-end tests on SQLite and on real PostgreSQL + Qdrant |
| Documentation | Done | README: architecture, setup, configuration, evaluation, limits |

## Demo walkthrough (spec 16.2)

All ten steps are shown in the demo video, in order, with real answers from `qwen2.5:7b`.

## Evidence in the repository (spec 16.3)

| Item | Where |
|---|---|
| Architecture and data-flow diagrams | README sections 3, 8, 9 |
| Screenshots of upload, chat citations, inspector, evaluation | `docs/screenshots/` (21), used in the README |
| Synthetic corpus and evaluation dataset | `data/`, `evaluation/datasets/demo.jsonl` |
| CI badge and test command | top of the README; README section 16 |
| Benchmark report with model, embedding settings, corpus, split, hardware, date | `evaluation/reports/2026-12-16-demo.md` |
| Known limitations, what is not production-hardened | README sections 10 and 17 |

## Failure matrix (spec 14.1)

| Failure | Status | Behaviour |
|---|---|---|
| No text extracted | Done | version fails with "the file may be scanned; OCR is not supported yet" |
| Embedding model unavailable | Done | version fails at the `embedding` stage, never `ready`; Reindex retries |
| Qdrant unavailable | Done | controlled 503 for questions; ingestion fails safely; tested |
| PostgreSQL unavailable | Done | controlled 503 `DATABASE_UNAVAILABLE`; tested |
| LLM timeout | Done | controlled 503 "Ollama took too long to answer"; timeouts are not retried (the model may still be working) |
| Malformed JSON from the LLM | Done | safe "invalid response" with the `malformed_llm_output` flag |
| No relevant passages | Done | abstains |
| Citation to an invalid passage | Done | removed and flagged `invalid_citation_removed` |
| Version changes mid-question | Done | citations keep pointing at the version that was retrieved and show "older version" |
| Partial indexing | Done | vector count check; the version stays unavailable |

## Retry principles (spec 14.2)

Done: only transport errors are retried, at most twice, with exponential backoff and jitter, and each retry is logged. Invalid files, permission errors and bad requests are never retried. Uploads are idempotent by content hash, and indexing by deterministic passage IDs.

## Observability (spec 12.3)

| Stage | Recorded |
|---|---|
| Request | request ID, user, workspace, time, question length, status |
| Ingestion | document, version, parser, file hash, pages, passages, embedding batches, vector size, model, duration, failed stage and reason |
| Retrieval | mode, top K, ACL summary (workspace, number of versions), candidate IDs, scores, ranks, duration of each stage |
| Reranking | model, candidates and scores, ordering, duration |
| Generation | model, prompt version, passages and words given, prompt and answer tokens, duration |
| Answer | citation IDs, abstention, validation flags, user feedback |

## Not built, or built more simply than the plan suggests

| Spec | What the plan suggests | What was done instead |
|---|---|---|
| 6.6 | Near-duplicate removal and diversity across documents | identical passages are dropped and the context has a word budget; no near-duplicate or diversity pass (marked as a `shortcut:` in `generation.py`) |
| 7.5 | A model-based query rewrite for follow-ups | follow-ups are searched with the previous question added; both texts are logged (`shortcut:` in `main.py`) |
| 10.2 | Optional per-document visibility or group restrictions | workspace membership is the only boundary |
| 10.4 | Malware scanning; CPU/memory limits for parsers | size, page and unpacking limits only |
| 11.1 | 100–200 questions | 101 questions |
| 11.5 D | A chunk-size experiment | not run: the demo documents are shorter than one passage per section, so passage size barely changes them; the README explains how to run it on your own documents |
| 11.6 | Record the commit hash | a fingerprint of the backend code is recorded instead, because the Docker image has no Git history |
