"""Fixed-dataset evaluation. Relevance labels are (expected_source, evidence phrase) so they survive re-uploads,
unlike chunk UUIDs. All metrics here are deterministic; no LLM judge."""
import hashlib
import json
import logging
import math
import statistics
import time
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select, update

from . import rag
from .config import settings
from .database import Chunk, Document, DocumentVersion, EvaluationItem, EvaluationRun, SessionLocal

log = logging.getLogger("kos.eval")
REQUIRED = {"case_id", "question", "answerable", "category"}


def _dir() -> Path:
    return Path(settings.eval_dir) / "datasets"


def list_datasets() -> list[dict]:
    if not _dir().exists():
        return []
    return [{"name": p.name, "cases": sum(1 for line in p.read_text().splitlines() if line.strip())} for p in sorted(_dir().glob("*.jsonl"))]


def load(name: str, split: str | None = None) -> tuple[list[dict], str]:
    if Path(name).name != name:
        raise ValueError("bad dataset name")
    raw = (_dir() / name).read_bytes()
    cases = []
    for n, line in enumerate(raw.decode().splitlines(), 1):
        if not line.strip():
            continue
        c = json.loads(line)
        if missing := REQUIRED - c.keys():
            raise ValueError(f"line {n} missing {sorted(missing)}")
        if c["answerable"] and not (c.get("expected_source") and c.get("evidence")):
            raise ValueError(f"line {n}: answerable cases need expected_source and evidence")
        cases.append(c)
    if split:
        cases = [c for c in cases if c.get("split") == split]
    return cases, f"{name}@{hashlib.sha256(raw).hexdigest()[:12]}"


def environment() -> dict:
    return {"code_version": rag.CODE_VERSION, "embedding_model": settings.embedding_model, "chat_model": settings.chat_model,
            "rerank_model": settings.rerank_model or None, "chunk_words": settings.chunk_words,
            "chunk_overlap_words": settings.chunk_overlap_words, "min_score": settings.min_score, "rrf_k": settings.rrf_k}


def _norm(s: str) -> str:
    return " ".join(s.lower().split())


def is_relevant(case: dict, filename: str, text: str) -> bool:
    return filename == case.get("expected_source") and _norm(case["evidence"]) in _norm(text)


def retrieval_metrics(retrieved: list[bool], n_relevant: int, k: int) -> dict:
    """retrieved: relevance flags of the top-k results in rank order."""
    rel = retrieved[:k]
    found = sum(rel)
    dcg = sum(1 / math.log2(i + 2) for i, r in enumerate(rel) if r)
    idcg = sum(1 / math.log2(i + 2) for i in range(min(n_relevant, k)))
    first = next((i for i, r in enumerate(rel, 1) if r), None)
    return {"recall": found / n_relevant if n_relevant else 0.0, "precision": found / k, "mrr": 1 / first if first else 0.0,
            "ndcg": dcg / idcg if idcg else 0.0, "hit": 1.0 if found else 0.0}


def _pct(xs: list[float], p: float) -> float:
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(math.ceil(p * len(xs))) - 1)] if xs else 0.0


def summarize(items: list[dict]) -> dict:
    out = {}
    for mode in dict.fromkeys(i["mode"] for i in items):
        rows = [i for i in items if i["mode"] == mode and "error" not in i["metrics"]]

        def mean(key, subset=None):
            vals = [r["metrics"][key] for r in (subset if subset is not None else rows) if r["metrics"].get(key) is not None]
            return round(statistics.fmean(vals), 4) if vals else None

        cats = {}
        for cat in sorted({r["category"] for r in rows}):
            sub = [r for r in rows if r["category"] == cat]
            cats[cat] = {"n": len(sub), **{k: mean(k, sub) for k in ("recall", "mrr", "hit", "abstention_correct", "answer_match")}}
        lat = [r["metrics"]["latency_ms"] for r in rows]
        out[mode] = {
            "n": len(rows), "errors": sum(1 for i in items if i["mode"] == mode and "error" in i["metrics"]),
            **{k: mean(k) for k in ("recall", "precision", "mrr", "ndcg", "hit", "gate_abstention_correct",
                                     "abstention_correct", "citation_precision", "answer_match")},
            "latency_ms": {"p50": _pct(lat, 0.5), "p95": _pct(lat, 0.95)},
            "by_category": cats,
            "failures": [r["case_id"] for r in rows if r["metrics"].get("hit") == 0.0 or r["metrics"].get("abstention_correct") == 0.0][:25],
        }
    return out


def evaluate_case(db, workspace_id: str, case: dict, mode: str, top_k: int, generate: bool, corpus: list[tuple[str, str, str]]) -> dict:
    t0 = time.perf_counter()
    out = rag.run(db, workspace_id, case["question"], case["question"], mode, top_k, generate)
    m: dict = {"latency_ms": round((time.perf_counter() - t0) * 1000), "best_dense": round(out["best_dense"], 4)}  # for tuning MIN_SCORE
    ret_ids = [h.payload["chunk_id"] for h in out["hits"]]
    abstained = out["status"] == "abstained"
    m["gate_abstention_correct"] = float((out["best_dense"] < settings.min_score) == (not case["answerable"]))
    if generate:
        m["abstention_correct"] = float(out["status"] != "error" and abstained == (not case["answerable"]))  # an error is never a right call

    if case["answerable"]:
        relevant = {cid for cid, fn, text in corpus if is_relevant(case, fn, text)}
        m.update(retrieval_metrics([cid in relevant for cid in ret_ids], len(relevant), top_k))
        if not relevant:
            m["label_error"] = "no chunk in the corpus matches expected_source + evidence"
        if generate and out["citations"]:
            m["citation_precision"] = sum(c["chunk_id"] in relevant for c in out["citations"]) / len(out["citations"])
        if generate and case.get("answer_contains"):
            m["answer_match"] = float(all(_norm(s) in _norm(out["answer"]) for s in case["answer_contains"]))
    return {"case_id": case["case_id"], "category": case["category"], "mode": mode, "metrics": m,
            "output": {"status": out["status"], "answer": out["answer"], "retrieved": ret_ids,
                       "cited": [c["chunk_id"] for c in out["citations"]], "timing_ms": out["timing_ms"]}}


def execute(run_id: str, cases: list[dict]) -> None:
    try:
        _execute(run_id, cases)
    except Exception as e:  # e.g. database lost mid-run; otherwise the UI polls a 'running' run forever
        log.exception("eval run %s failed", run_id)
        with SessionLocal.begin() as db:
            db.execute(update(EvaluationRun).where(EvaluationRun.id == run_id).values(
                status="failed", error=f"{type(e).__name__}: {e}"[:300], finished_at=datetime.now(timezone.utc)))


def _execute(run_id: str, cases: list[dict]) -> None:
    with SessionLocal() as db:
        run = db.get(EvaluationRun, run_id)
        cfg = run.config_json
        run.status = "running"
        db.commit()
        corpus = [(c.id, d.filename, c.text) for c, d in db.execute(
            select(Chunk, Document).join(DocumentVersion, DocumentVersion.id == Chunk.version_id)
            .join(Document, Document.id == DocumentVersion.document_id)
            .where(Document.workspace_id == run.workspace_id, Document.status == "ready", Document.active_version_id == Chunk.version_id))]
        items = []
        for mode in cfg["modes"]:
            for case in cases:
                try:
                    item = evaluate_case(db, run.workspace_id, case, mode, cfg["top_k"], cfg["generate"], corpus)
                except Exception as e:  # one bad case must not lose the whole run
                    log.warning("eval case %s failed: %s", case["case_id"], type(e).__name__)
                    item = {"case_id": case["case_id"], "category": case["category"], "mode": mode,
                            "metrics": {"error": f"{type(e).__name__}: {e}"[:300]}, "output": {}}
                items.append(item)
                db.add(EvaluationItem(run_id=run_id, case_id=item["case_id"], mode=mode, metrics_json=item["metrics"],
                                      output_json={**item["output"], "category": item["category"]}))
                db.commit()
        run.summary_json = summarize(items)
        run.status = "failed" if items and all("error" in i["metrics"] for i in items) else "done"
        run.error = "every case failed; is Ollama running?" if run.status == "failed" else None
        run.finished_at = datetime.now(timezone.utc)
        db.commit()
