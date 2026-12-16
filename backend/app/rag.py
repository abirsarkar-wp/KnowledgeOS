"""The one query pipeline, shared by the chat endpoint and the evaluation runner."""
import hashlib
import time
from pathlib import Path

import httpx
from sqlalchemy import select

from . import generation, retrieval
from .config import settings
from .database import Document
from .providers import get_provider, get_reranker


# fingerprint of the backend code that produced a result; works without git (the Docker image has no .git)
CODE_VERSION = hashlib.sha256(b"".join(p.read_bytes() for p in sorted(Path(__file__).parent.glob("*.py")))).hexdigest()[:12]


class PipelineError(RuntimeError):
    pass


def _why(e: Exception) -> str:
    """A reason a person can act on, e.g. Ollama's own "model requires more system memory"."""
    if isinstance(e, httpx.HTTPStatusError):
        try:
            return "Ollama said: " + str(e.response.json().get("error") or e.response.text)[:300]
        except ValueError:
            return "Ollama said: " + e.response.text[:300]
    if isinstance(e, httpx.TimeoutException):
        return "Ollama took too long to answer"
    if isinstance(e, httpx.TransportError):
        return "cannot reach Ollama; is it running?"
    return type(e).__name__


def active_versions(db, workspace_id: str) -> list[str]:
    return list(db.scalars(select(Document.active_version_id).where(
        Document.workspace_id == workspace_id, Document.status == "ready", Document.active_version_id.is_not(None))))


def run(db, workspace_id: str, question: str, retrieval_query: str, mode: str, top_k: int, generate: bool = True) -> dict:
    if mode not in retrieval.MODES:
        raise ValueError(f"unknown mode {mode}")
    rerank = get_reranker() if mode == "hybrid_rerank" else None
    if mode == "hybrid_rerank" and rerank is None:
        raise ValueError("hybrid_rerank needs RERANK_MODEL set")

    t0 = time.perf_counter()
    versions = active_versions(db, workspace_id)
    try:
        qvec = get_provider().embed([retrieval_query])[0]
        t1 = time.perf_counter()
        hits, trace = retrieval.search(qvec, retrieval_query, workspace_id, versions, top_k, mode, rerank)
    except Exception as e:
        raise PipelineError(_why(e)) from e
    t2 = time.perf_counter()

    best_dense = max((s for _, s in trace["dense"]), default=0.0)
    trace["meta"] = {  # what produced this result (spec 12.3); IDs and settings only, never document text
        "code_version": CODE_VERSION, "embedding_model": settings.embedding_model, "vector_dim": len(qvec),
        "chat_model": settings.chat_model if generate else None, "prompt_version": generation.PROMPT_VERSION if generate else None,
        "rerank_model": settings.rerank_model if mode == "hybrid_rerank" else None,
        "acl": {"workspace_id": workspace_id, "active_versions": len(versions)}, "query_chars": len(retrieval_query),
    }
    if generate:
        try:
            context = generation.assemble(hits, settings.context_words)
            trace["meta"]["context"] = {"passages": len(context), "words": sum(len(h.payload["text"].split()) for h in context)}
            result = generation.answer(question, context, get_provider().chat_json, best_dense, settings.min_score)
        except httpx.HTTPError as e:  # chat model missing, out of memory, or Ollama down
            raise PipelineError(_why(e)) from e
    else:
        result = {"status": "skipped", "answer": "", "citations": [], "flags": []}
    trace["meta"]["tokens"] = result.pop("usage", None)  # prompt/answer token counts when the provider reports them
    t3 = time.perf_counter()
    return {
        **result, "hits": hits, "trace": trace, "best_dense": best_dense,
        "timing_ms": {"embedding": round((t1 - t0) * 1000), "retrieval": round((t2 - t1) * 1000), "generation": round((t3 - t2) * 1000)},
    }
