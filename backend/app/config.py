from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    database_url: str = "postgresql+psycopg://kos:kos@localhost:5432/kos"
    qdrant_url: str = "http://localhost:6333"  # ":memory:" for tests
    qdrant_collection: str = "chunks"
    ollama_base_url: str = "http://localhost:11434"
    chat_model: str = "qwen2.5:3b"
    embedding_model: str = "embeddinggemma"
    upload_dir: str = "./uploads"
    max_upload_mb: int = 20
    top_k: int = 8
    chunk_words: int = 350  # ~450 tokens
    chunk_overlap_words: int = 50
    # abstain without calling the model below this best dense score. 0.25 measured with embeddinggemma on demo.jsonl (dev):
    # answerable cases bottom out at 0.30, unanswerable go up to 0.52, so the model, not this gate, decides those
    min_score: float = 0.25
    retrieval_mode: str = "dense"  # dense | hybrid | hybrid_rerank
    context_words: int = 3000  # most passage text sent to the model per question (~4,000 tokens; Ollama gets num_ctx 8192)
    candidate_k: int = 30  # per-path candidates before fusion / rerank
    rrf_k: int = 60
    rerank_model: str = ""  # e.g. BAAI/bge-reranker-base (needs requirements-rerank.txt)
    secret_key: str = ""  # required; signs login tokens
    token_hours: int = 12
    eval_dir: str = "../evaluation"
    demo_dir: str = "../data"
    log_level: str = "INFO"


settings = Settings()
