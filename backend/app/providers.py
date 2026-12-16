"""Model adapters. Swap this file to change providers; nothing else talks to Ollama."""
import json
import logging
import random
import time

import httpx

from .config import settings

log = logging.getLogger("kos.providers")


class OllamaProvider:
    def __init__(self, base_url: str = settings.ollama_base_url):
        self.http = httpx.Client(base_url=base_url, timeout=300)

    def _post(self, path: str, body: dict) -> dict:
        for attempt in range(3):  # bounded retry for transient failures only
            try:
                r = self.http.post(path, json=body)
                r.raise_for_status()
                return r.json()
            except httpx.TransportError as e:
                # a read timeout means Ollama is still working on it; retrying would only double the wait
                if isinstance(e, httpx.ReadTimeout) or attempt == 2:
                    raise
                log.warning("ollama %s failed (%s); retry %d of 2", path, type(e).__name__, attempt + 1)
                time.sleep(0.5 * 2 ** attempt + random.uniform(0, 0.25))  # bounded exponential backoff with jitter

    def embed(self, texts: list[str], batch: int = 32) -> list[list[float]]:
        out = []
        for i in range(0, len(texts), batch):
            out += self._post("/api/embed", {"model": settings.embedding_model, "input": texts[i : i + batch]})["embeddings"]
        return out

    def chat_json(self, system: str, user: str) -> dict:
        r = self._post("/api/chat", {
            "model": settings.chat_model, "stream": False, "format": "json",
            "options": {"temperature": 0, "num_ctx": 8192},  # Ollama's default window can silently cut a long prompt
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        })
        out = json.loads(r["message"]["content"])
        if isinstance(out, dict):
            out["_usage"] = {"prompt_tokens": r.get("prompt_eval_count"), "answer_tokens": r.get("eval_count")}
        return out


_provider = None
_reranker = None


def get_provider():
    global _provider
    if _provider is None:
        _provider = OllamaProvider()
    return _provider


def get_reranker():
    """Returns rerank(query, texts) -> scores, or None if RERANK_MODEL is unset."""
    global _reranker
    if _reranker is None and settings.rerank_model:
        try:
            from sentence_transformers import CrossEncoder  # optional: pip install -r requirements-rerank.txt
        except ImportError:
            raise ValueError("Hybrid + rerank is not installed: set WITH_RERANK=1 in .env and rebuild (run start.bat or docker compose up --build)")

        model = CrossEncoder(settings.rerank_model)
        _reranker = lambda q, texts: model.predict([(q, t) for t in texts]).tolist()
    return _reranker
