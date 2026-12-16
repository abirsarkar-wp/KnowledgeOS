import re
import time
import threading
import zlib
from collections import Counter
from dataclasses import dataclass

from qdrant_client import QdrantClient, models as qm
from qdrant_client.http.exceptions import UnexpectedResponse

from .config import settings

_client: QdrantClient | None = None
_create_lock = threading.Lock()
DENSE, SPARSE = "dense", "bm25"
MODES = ("dense", "hybrid", "hybrid_rerank")


def client() -> QdrantClient:
    global _client
    if _client is None:
        _client = QdrantClient(location=":memory:") if settings.qdrant_url == ":memory:" else QdrantClient(url=settings.qdrant_url)
    return _client


def ensure_collection(dim: int) -> None:
    c = client()
    with _create_lock:  # uploads are indexed in parallel threads; only one may create the collection
        if not c.collection_exists(settings.qdrant_collection):
            try:
                c.create_collection(
                    settings.qdrant_collection,
                    vectors_config={DENSE: qm.VectorParams(size=dim, distance=qm.Distance.COSINE)},
                    sparse_vectors_config={SPARSE: qm.SparseVectorParams(modifier=qm.Modifier.IDF)},  # Qdrant applies IDF -> BM25
                )
            except UnexpectedResponse as e:
                if e.status_code != 409:  # 409: another process created it first, which is fine
                    raise
            if settings.qdrant_url != ":memory:":  # local mode ignores payload indexes
                for f in ("workspace_id", "document_id", "document_version_id"):
                    c.create_payload_index(settings.qdrant_collection, f, qm.PayloadSchemaType.KEYWORD)
    have = c.get_collection(settings.qdrant_collection).config.params.vectors[DENSE].size
    if have != dim:
        raise RuntimeError(f"Embedding dim {dim} != collection dim {have}; re-index into a new collection")


# ---------- BM25 sparse vectors ----------
def tokens(text: str) -> list[str]:
    # keeps codes like HR-LV-2026-03 / E42 searchable as whole terms and as parts
    words = re.findall(r"[a-z0-9]+(?:[-_.][a-z0-9]+)*", text.lower())
    return words + [p for w in words if re.search(r"[-_.]", w) for p in re.split(r"[-_.]", w)]


def _sparse(counts: dict[str, float]) -> qm.SparseVector:
    merged: dict[int, float] = {}
    for t, v in counts.items():
        i = zlib.crc32(t.encode())
        merged[i] = merged.get(i, 0) + v
    return qm.SparseVector(indices=list(merged), values=list(merged.values()))


def bm25_doc(text: str, k1: float = 1.2, b: float = 0.75) -> qm.SparseVector:
    tf = Counter(tokens(text))
    n = sum(tf.values())
    avg_len = settings.chunk_words  # chunks are packed to this size, so it is the typical length
    return _sparse({t: f * (k1 + 1) / (f + k1 * (1 - b + b * n / avg_len)) for t, f in tf.items()})


def bm25_query(text: str) -> qm.SparseVector:
    return _sparse({t: 1.0 for t in set(tokens(text))})


def point(chunk_id: str, dense: list[float], text: str, payload: dict) -> qm.PointStruct:
    return qm.PointStruct(id=chunk_id, vector={DENSE: dense, SPARSE: bm25_doc(text)}, payload=payload)


def upsert(points: list[qm.PointStruct]) -> None:
    client().upsert(settings.qdrant_collection, points=points, wait=True)


def delete_where(key: str, value: str) -> None:
    if client().collection_exists(settings.qdrant_collection):
        client().delete(settings.qdrant_collection, points_selector=qm.FilterSelector(filter=qm.Filter(
            must=[qm.FieldCondition(key=key, match=qm.MatchValue(value=value))])), wait=True)


def count_where(key: str, value: str) -> int:
    if not client().collection_exists(settings.qdrant_collection):
        return 0
    return client().count(settings.qdrant_collection, count_filter=qm.Filter(
        must=[qm.FieldCondition(key=key, match=qm.MatchValue(value=value))]), exact=True).count


# ---------- search ----------
@dataclass
class Hit:
    payload: dict
    score: float  # score of the final ordering stage


def _acl(workspace_id: str, version_ids: list[str]) -> qm.Filter:
    """Built server-side from PostgreSQL; applied inside every search, never after."""
    return qm.Filter(must=[
        qm.FieldCondition(key="workspace_id", match=qm.MatchValue(value=workspace_id)),
        qm.FieldCondition(key="document_version_id", match=qm.MatchAny(any=version_ids)),
    ])


def _search(query, using: str, flt: qm.Filter, k: int) -> list:
    return client().query_points(settings.qdrant_collection, query=query, using=using, query_filter=flt, limit=k, with_payload=True).points


def rrf(ranked_lists: list[list[str]], k: int = 60) -> dict[str, float]:
    out: dict[str, float] = {}
    for lst in ranked_lists:
        for rank, cid in enumerate(lst, 1):
            out[cid] = out.get(cid, 0) + 1 / (k + rank)
    return out


def search(qvec: list[float], qtext: str, workspace_id: str, version_ids: list[str], top_k: int, mode: str, rerank=None) -> tuple[list[Hit], dict]:
    """Returns (final hits, trace). trace has every stage's ranked candidate IDs + scores for the inspector."""
    if not version_ids or not client().collection_exists(settings.qdrant_collection):
        return [], {"dense": [], "sparse": [], "fused": [], "reranked": []}
    flt = _acl(workspace_id, version_ids)
    pool = max(top_k, settings.candidate_k)
    t = time.perf_counter()
    ms = {}  # spec 12.3: each stage timed on its own

    def lap(stage):
        nonlocal t
        ms[stage] = round((time.perf_counter() - t) * 1000, 1)
        t = time.perf_counter()

    dense = _search(qvec, DENSE, flt, top_k if mode == "dense" else pool)
    lap("dense")
    hits = {p.payload["chunk_id"]: Hit(p.payload, p.score) for p in dense}
    trace = {"dense": [[p.payload["chunk_id"], round(p.score, 4)] for p in dense], "sparse": [], "fused": [], "reranked": [], "ms": ms}
    if mode == "dense":
        return list(hits.values())[:top_k], trace

    sparse = _search(bm25_query(qtext), SPARSE, flt, pool)
    lap("sparse")
    for p in sparse:
        hits.setdefault(p.payload["chunk_id"], Hit(p.payload, 0.0))
    trace["sparse"] = [[p.payload["chunk_id"], round(p.score, 4)] for p in sparse]

    fused = rrf([[p.payload["chunk_id"] for p in dense], [p.payload["chunk_id"] for p in sparse]], settings.rrf_k)
    order = sorted(fused, key=fused.get, reverse=True)
    for cid in order:
        hits[cid].score = fused[cid]
    trace["fused"] = [[cid, round(fused[cid], 5)] for cid in order]
    lap("fusion")
    if mode == "hybrid":
        return [hits[c] for c in order[:top_k]], trace

    cands = [hits[c] for c in order[:pool]]
    scores = rerank(qtext, [h.payload["text"] for h in cands])
    for h, s in zip(cands, scores):
        h.score = float(s)
    cands.sort(key=lambda h: h.score, reverse=True)
    trace["reranked"] = [[h.payload["chunk_id"], round(h.score, 4)] for h in cands]
    lap("rerank")
    return cands[:top_k], trace
