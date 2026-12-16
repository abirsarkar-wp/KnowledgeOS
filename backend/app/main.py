import logging
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import BackgroundTasks, Depends, FastAPI, Header, HTTPException, Query, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError, OperationalError

from . import auth, evaluation, ingestion, rag, retrieval
from .config import settings
from .database import (Chunk, Conversation, Document, DocumentVersion, EvaluationItem, EvaluationRun, Feedback, Message,
                       RetrievalRun, SessionLocal, User, Workspace, WorkspaceMember, init_db)
from .providers import get_provider

logging.basicConfig(level=settings.log_level)
log = logging.getLogger("kos")
WRITE_ROLES = {"admin", "manager"}
EVAL_ROLES = {"admin", "evaluator"}


@asynccontextmanager
async def lifespan(_app):
    auth._key()  # fail fast if SECRET_KEY is missing
    init_db()
    recover_interrupted()
    Path(settings.upload_dir).mkdir(parents=True, exist_ok=True)
    yield


IN_PROGRESS = ("uploaded", "extracting", "chunking", "embedding", "indexing")


def recover_interrupted() -> None:
    """Background jobs live in this process, so after a restart anything still 'in progress' is dead.
    shortcut: assumes one API process; with several workers this would fail another worker's live jobs."""
    with SessionLocal.begin() as db:
        dead = list(db.scalars(select(DocumentVersion.id).where(DocumentVersion.status.in_(IN_PROGRESS))))
        # an interrupted reindex of the active version may have left it half-indexed, so stop serving it too
        db.execute(update(Document).where((Document.status == "processing") | Document.active_version_id.in_(dead))
                   .where(Document.status != "archived").values(status="failed"))
        db.execute(update(DocumentVersion).where(DocumentVersion.id.in_(dead))
                   .values(status="failed", error="interrupted by a restart; click Reindex"))
        db.execute(update(EvaluationRun).where(EvaluationRun.status.in_(("queued", "running")))
                   .values(status="failed", error="interrupted by a restart; run it again"))


app = FastAPI(title="KnowledgeOS", version="1.0.0", lifespan=lifespan)


@app.middleware("http")
async def request_id(request: Request, call_next):
    request.state.request_id = "req-" + uuid.uuid4().hex[:12]
    resp = await call_next(request)
    resp.headers["X-Request-ID"] = request.state.request_id
    return resp


def _err(request: Request, status: int, code: str, message: str):
    return JSONResponse(status_code=status, content={"error": {"code": code, "message": message, "request_id": getattr(request.state, "request_id", None)}})


@app.exception_handler(HTTPException)
async def http_error(request: Request, exc: HTTPException):
    code, _, msg = str(exc.detail).partition(":")
    return _err(request, exc.status_code, code if msg else "ERROR", (msg or exc.detail).strip())


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    first = exc.errors()[0] if exc.errors() else {}
    return _err(request, 422, "INVALID_REQUEST", f"{'.'.join(map(str, first.get('loc', [])))}: {first.get('msg', 'invalid')}")


@app.exception_handler(OperationalError)
async def database_down(request: Request, exc: OperationalError):
    log.error("database unavailable: %s", type(exc.orig).__name__ if exc.orig else exc)
    return _err(request, 503, "DATABASE_UNAVAILABLE", "the database is not reachable; nothing was changed")


@app.exception_handler(Exception)
async def unexpected(request: Request, exc: Exception):
    log.exception("unhandled error request_id=%s", getattr(request.state, "request_id", "-"))
    return _err(request, 500, "INTERNAL_ERROR", "unexpected error; the request ID is in the server log")


# ---------- auth ----------
def current_user(authorization: str = Header("", description="Bearer <token> from /api/v1/auth/login")) -> str:
    uid = auth.read_token(authorization.removeprefix("Bearer ").strip()) if authorization.startswith("Bearer ") else None
    if uid is None:
        raise HTTPException(401, "UNAUTHENTICATED: sign in again")
    return uid


def require_role(db, workspace_id: str, user: str, roles: set[str] | None = None) -> WorkspaceMember:
    m = db.scalar(select(WorkspaceMember).where(WorkspaceMember.workspace_id == workspace_id, WorkspaceMember.user_id == user))
    if m is None:
        raise HTTPException(404, "NOT_FOUND: workspace not found")  # 404 not 403: don't leak existence
    if roles and m.role not in roles:
        raise HTTPException(403, "FORBIDDEN: insufficient role")
    return m


def doc_for(db, doc_id: str, user: str, roles: set[str] | None = None) -> Document:
    doc = db.get(Document, doc_id)
    if doc is None:
        raise HTTPException(404, "NOT_FOUND: document not found")
    require_role(db, doc.workspace_id, user, roles)
    return doc


# ---------- schemas ----------
class RegisterIn(BaseModel):
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+$", max_length=254)
    password: str = Field(min_length=8, max_length=200)
    display_name: str = Field(min_length=1, max_length=100)


class LoginIn(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=200)


class WorkspaceIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class MemberIn(BaseModel):
    email: str = Field(max_length=254)
    role: str = Field(pattern="^(admin|manager|member|evaluator)$")


class RetrievalOpts(BaseModel):
    mode: str = Field(default=settings.retrieval_mode, pattern=f"^({'|'.join(retrieval.MODES)})$")
    top_k: int = Field(default=settings.top_k, ge=1, le=50)


class QueryIn(BaseModel):
    question: str = Field(min_length=2, max_length=2000)
    conversation_id: str | None = None
    retrieval: RetrievalOpts = RetrievalOpts()


class FeedbackIn(BaseModel):
    rating: str = Field(pattern="^(helpful|not_helpful)$")
    reason: str | None = Field(default=None, max_length=1000)


class EvalIn(BaseModel):
    workspace_id: str
    dataset: str = Field(pattern=r"^[\w.-]+\.jsonl$")
    modes: list[str] = Field(default=["dense", "hybrid"], min_length=1)
    top_k: int = Field(default=settings.top_k, ge=1, le=50)
    split: str | None = None
    generate: bool = True


# ---------- health / auth ----------
@app.get("/health")
def health():
    def pg():
        with SessionLocal() as db:
            db.execute(select(1))

    status = {"api": "ok"}
    for name, check in (("postgres", pg), ("qdrant", lambda: retrieval.client().get_collections()),
                        ("ollama", lambda: get_provider().http.get("/api/tags").raise_for_status())):
        try:
            check()
            status[name] = "ok"
        except Exception:
            status[name] = "down"
    return status


@app.post("/api/v1/auth/register", status_code=201)
def register(body: RegisterIn):
    email = body.email.strip().lower()
    with SessionLocal.begin() as db:
        if db.scalar(select(User).where(User.email == email)):
            raise HTTPException(409, "EMAIL_TAKEN: an account with this email exists")
        u = User(email=email, display_name=body.display_name.strip(), password_hash=auth.hash_password(body.password))
        db.add(u)
        db.flush()
        return {"token": auth.issue_token(u.id), "user": {"id": u.id, "email": u.email, "display_name": u.display_name}}


@app.post("/api/v1/auth/login")
def login(body: LoginIn):
    # shortcut: no login rate limiting; add one before exposing beyond localhost
    with SessionLocal() as db:
        u = db.scalar(select(User).where(User.email == body.email.strip().lower()))
        if u is None or not auth.verify_password(body.password, u.password_hash):
            raise HTTPException(401, "BAD_CREDENTIALS: wrong email or password")
        return {"token": auth.issue_token(u.id), "user": {"id": u.id, "email": u.email, "display_name": u.display_name}}


@app.get("/api/v1/auth/me")
def me(user: str = Depends(current_user)):
    with SessionLocal() as db:
        u = db.get(User, user)
        if u is None:
            raise HTTPException(401, "UNAUTHENTICATED: sign in again")
        return {"id": u.id, "email": u.email, "display_name": u.display_name}


# ---------- workspaces ----------
@app.post("/api/v1/workspaces", status_code=201)
def create_workspace(body: WorkspaceIn, user: str = Depends(current_user)):
    with SessionLocal.begin() as db:
        ws = Workspace(name=body.name.strip(), created_by=user)
        db.add(ws)
        db.flush()
        db.add(WorkspaceMember(workspace_id=ws.id, user_id=user, role="admin"))
        return {"id": ws.id, "name": ws.name, "role": "admin"}


@app.get("/api/v1/workspaces")
def list_workspaces(user: str = Depends(current_user)):
    with SessionLocal() as db:
        rows = db.execute(select(Workspace, WorkspaceMember.role).join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id)
                          .where(WorkspaceMember.user_id == user).order_by(Workspace.created_at)).all()
        return [{"id": w.id, "name": w.name, "role": r} for w, r in rows]


@app.get("/api/v1/workspaces/{ws_id}/members")
def list_members(ws_id: str, user: str = Depends(current_user)):
    with SessionLocal() as db:
        require_role(db, ws_id, user)
        rows = db.execute(select(User, WorkspaceMember.role).join(WorkspaceMember, WorkspaceMember.user_id == User.id)
                          .where(WorkspaceMember.workspace_id == ws_id)).all()
        return [{"user_id": u.id, "email": u.email, "display_name": u.display_name, "role": r} for u, r in rows]


@app.post("/api/v1/workspaces/{ws_id}/members")
def add_member(ws_id: str, body: MemberIn, user: str = Depends(current_user)):
    with SessionLocal.begin() as db:
        require_role(db, ws_id, user, {"admin"})
        target = db.scalar(select(User).where(User.email == body.email.strip().lower()))
        if target is None:
            raise HTTPException(404, "USER_NOT_FOUND: that person must register first")
        if target.id == user and body.role != "admin":
            raise HTTPException(400, "INVALID_REQUEST: you cannot demote yourself")
        m = db.scalar(select(WorkspaceMember).where(WorkspaceMember.workspace_id == ws_id, WorkspaceMember.user_id == target.id))
        if m:
            m.role = body.role
        else:
            db.add(WorkspaceMember(workspace_id=ws_id, user_id=target.id, role=body.role))
        return {"email": target.email, "role": body.role}


@app.delete("/api/v1/workspaces/{ws_id}/members/{member_user_id}", status_code=204)
def remove_member(ws_id: str, member_user_id: str, user: str = Depends(current_user)):
    with SessionLocal.begin() as db:
        require_role(db, ws_id, user, {"admin"})
        if member_user_id == user:
            raise HTTPException(400, "INVALID_REQUEST: you cannot remove yourself")
        db.execute(delete(WorkspaceMember).where(WorkspaceMember.workspace_id == ws_id, WorkspaceMember.user_id == member_user_id))


# ---------- documents ----------
@app.post("/api/v1/workspaces/{ws_id}/documents", status_code=202)
async def upload(ws_id: str, file: UploadFile, bg: BackgroundTasks, user: str = Depends(current_user)):
    with SessionLocal() as db:
        require_role(db, ws_id, user, WRITE_ROLES)  # check before reading the body
    data = await file.read(settings.max_upload_mb * 1024 * 1024 + 1)
    p = Path(Path(file.filename or "upload").name)
    name = p.stem[: 255 - len(p.suffix)] + p.suffix  # cut the name, never the extension
    try:
        ext = ingestion.validate(name, data, settings.max_upload_mb)
    except ingestion.IngestError as e:
        raise HTTPException(400, f"INVALID_FILE: {e}")
    digest = ingestion.sha256(data)

    vid = str(uuid.uuid4())
    path = Path(settings.upload_dir) / f"{vid}{ext}"  # server-generated path, never the user filename
    try:
        with SessionLocal.begin() as db:
            dup = db.execute(select(Document, DocumentVersion).join(DocumentVersion, DocumentVersion.document_id == Document.id)
                             .where(Document.workspace_id == ws_id, Document.status != "archived", DocumentVersion.sha256 == digest)
                             .order_by((Document.filename == name).desc(), DocumentVersion.version_no.desc())).first()
            newest = dup and db.scalar(select(func.max(DocumentVersion.version_no)).where(DocumentVersion.document_id == dup[0].id))
            if dup and dup[1].version_no == newest:  # idempotent: same bytes as the newest version -> that version
                d, v = dup
                if v.status == "failed":  # same bytes again = "try again"
                    v.status, v.error = "uploaded", None
                    if d.active_version_id is None:
                        d.status = "processing"
                    bg.add_task(process_version, v.id)
                return {"document_id": d.id, "version_id": v.id, "version_no": v.version_no, "status": v.status, "duplicate": True}

            doc = db.scalar(select(Document).where(Document.workspace_id == ws_id, Document.filename == name, Document.status != "archived"))
            if doc is None:
                doc = Document(workspace_id=ws_id, filename=name, uploaded_by=user)
                db.add(doc)
                db.flush()
            n = (db.scalar(select(func.max(DocumentVersion.version_no)).where(DocumentVersion.document_id == doc.id)) or 0) + 1
            path.write_bytes(data)
            db.add(DocumentVersion(id=vid, document_id=doc.id, version_no=n, sha256=digest, storage_path=str(path)))
            if doc.active_version_id is None:
                doc.status = "processing"
            result = {"document_id": doc.id, "version_id": vid, "version_no": n, "status": "uploaded", "duplicate": False}
    except IntegrityError:  # another upload of this filename committed first (version number or live-filename index)
        path.unlink(missing_ok=True)
        raise HTTPException(409, "UPLOAD_CONFLICT: this file is being uploaded at the same time; try again")

    bg.add_task(process_version, vid)
    return result


def process_version(version_id: str) -> None:
    """Runs every stage; the version only becomes 'ready' (and active) if all succeed. Safe to re-run."""
    t0 = time.perf_counter()
    stage = "extracting"
    with SessionLocal() as db:
        v = db.get(DocumentVersion, version_id)
        doc = db.get(Document, v.document_id)

        def set_stage(s):
            v.status = s
            db.commit()

        try:
            set_stage(stage)
            data = Path(v.storage_path).read_bytes()
            blocks = ingestion.extract(Path(v.storage_path).suffix, data)
            stage = "chunking"
            set_stage(stage)
            chunks = ingestion.chunk(blocks, v.id, settings.chunk_words, settings.chunk_overlap_words)
            if not chunks:
                raise ingestion.IngestError("No extractable text (the file may be scanned; OCR is not supported yet)")
            stage = "embedding"
            set_stage(stage)
            vectors = get_provider().embed([c.text for c in chunks])
            stage = "indexing"
            set_stage(stage)
            retrieval.ensure_collection(len(vectors[0]))
            retrieval.delete_where("document_version_id", v.id)  # reindex with new settings leaves no stale chunks
            retrieval.upsert([retrieval.point(c.id, vec, c.text, {
                "workspace_id": doc.workspace_id, "document_id": doc.id, "document_version_id": v.id,
                "chunk_id": c.id, "filename": doc.filename, "page_number": c.page, "section_path": c.section,
                "chunk_index": c.index, "content_hash": c.content_hash, "embedding_model": settings.embedding_model, "text": c.text,
            }) for c, vec in zip(chunks, vectors)])
            if retrieval.count_where("document_version_id", v.id) != len(chunks):
                raise RuntimeError("vector count mismatch after indexing")

            db.query(Chunk).filter(Chunk.version_id == v.id).delete()
            db.add_all([Chunk(id=c.id, version_id=v.id, chunk_index=c.index, page_no=c.page, section_path=c.section,
                              content_hash=c.content_hash, text=c.text) for c in chunks])
            v.chunk_count, v.embedding_model, v.error = len(chunks), settings.embedding_model, None
            v.settings_json = {"chunk_words": settings.chunk_words, "overlap": settings.chunk_overlap_words, "pipeline": "1.0"}
            v.status = "ready"
            active = db.get(DocumentVersion, doc.active_version_id) if doc.active_version_id else None
            if doc.status != "archived" and (active is None or active.version_no <= v.version_no):
                doc.active_version_id, doc.status = v.id, "ready"
            db.commit()
            log.info("ingested document=%s version=%s parser=%s sha256=%s pages=%d chunks=%d embed_batches=%d dim=%d model=%s ms=%d",
                     doc.id, v.id, Path(v.storage_path).suffix, v.sha256[:12], len({b.page for b in blocks if b.page}),
                     len(chunks), -(-len(chunks) // 32), len(vectors[0]), settings.embedding_model, (time.perf_counter() - t0) * 1000)
        except Exception as e:
            db.rollback()
            v.status, v.error = "failed", f"{stage}: {e if isinstance(e, ingestion.IngestError) else type(e).__name__}"
            if doc.active_version_id in (None, v.id) and doc.status != "archived":
                doc.status = "failed"  # never serve a version whose vectors may be partial
            db.commit()
            log.warning("ingest failed version=%s stage=%s err=%s", v.id, stage, type(e).__name__)


@app.get("/api/v1/workspaces/{ws_id}/documents")
# shortcut: the screens fetch one page, so defaults are the max; add paging to the UI past 500 documents / 200 conversations
def list_documents(ws_id: str, user: str = Depends(current_user), limit: int = Query(500, ge=1, le=500), offset: int = Query(0, ge=0)):
    with SessionLocal() as db:
        require_role(db, ws_id, user)
        newest = (select(DocumentVersion.document_id, func.max(DocumentVersion.version_no).label("n"))
                  .group_by(DocumentVersion.document_id).subquery())
        rows = db.execute(select(Document, DocumentVersion)
                          .join(newest, newest.c.document_id == Document.id)
                          .join(DocumentVersion, (DocumentVersion.document_id == Document.id) & (DocumentVersion.version_no == newest.c.n))
                          .where(Document.workspace_id == ws_id, Document.status != "archived")
                          .order_by(Document.created_at).limit(limit).offset(offset)).all()
        return [{"id": d.id, "filename": d.filename, "status": d.status, "active_version_id": d.active_version_id,
                 "latest_version": {"version_no": v.version_no, "status": v.status, "error": v.error, "chunk_count": v.chunk_count}}
                for d, v in rows]


@app.get("/api/v1/documents/{doc_id}")
def get_document(doc_id: str, user: str = Depends(current_user)):
    with SessionLocal() as db:
        doc = doc_for(db, doc_id, user)
        versions = db.scalars(select(DocumentVersion).where(DocumentVersion.document_id == doc_id).order_by(DocumentVersion.version_no)).all()
        return {"id": doc.id, "filename": doc.filename, "status": doc.status, "active_version_id": doc.active_version_id,
                "versions": [{"id": v.id, "version_no": v.version_no, "status": v.status, "error": v.error, "chunk_count": v.chunk_count,
                              "embedding_model": v.embedding_model, "settings": v.settings_json, "created_at": v.created_at} for v in versions]}


@app.get("/api/v1/documents/{doc_id}/chunks")
def get_chunks(doc_id: str, user: str = Depends(current_user)):
    with SessionLocal() as db:
        doc = doc_for(db, doc_id, user)
        rows = db.scalars(select(Chunk).where(Chunk.version_id == doc.active_version_id).order_by(Chunk.chunk_index)).all()
        return [{"chunk_id": c.id, "index": c.chunk_index, "page": c.page_no, "section": c.section_path, "text": c.text} for c in rows]


@app.get("/api/v1/documents/{doc_id}/file")
def download(doc_id: str, user: str = Depends(current_user)):
    with SessionLocal() as db:
        doc = doc_for(db, doc_id, user)
        v = db.get(DocumentVersion, doc.active_version_id) if doc.active_version_id else None
        if v is None:
            raise HTTPException(409, "DOCUMENT_NOT_READY: no active version")
        return FileResponse(v.storage_path, filename=doc.filename)


@app.post("/api/v1/documents/{doc_id}/reindex", status_code=202)
def reindex(doc_id: str, bg: BackgroundTasks, user: str = Depends(current_user)):
    """Re-runs the latest version with the current chunking/embedding settings."""
    with SessionLocal.begin() as db:
        doc = doc_for(db, doc_id, user, WRITE_ROLES)
        v = db.scalar(select(DocumentVersion).where(DocumentVersion.document_id == doc.id).order_by(DocumentVersion.version_no.desc()).limit(1))
        claimed = db.execute(update(DocumentVersion).where(DocumentVersion.id == v.id, DocumentVersion.status.in_(("ready", "failed")))
                             .values(status="uploaded")).rowcount  # atomic: a second click finds it already claimed
        if not claimed:
            raise HTTPException(409, "DOCUMENT_BUSY: this document is still processing")
    bg.add_task(process_version, v.id)
    return {"document_id": doc_id, "version_id": v.id, "status": "queued"}


@app.delete("/api/v1/documents/{doc_id}", status_code=204)
def delete_document(doc_id: str, user: str = Depends(current_user), hard: bool = False):
    with SessionLocal.begin() as db:
        doc = doc_for(db, doc_id, user, WRITE_ROLES)
        if not hard:
            doc.status = "archived"  # filtered out of retrieval; versions and vectors kept for audit
            return
        versions = db.scalars(select(DocumentVersion).where(DocumentVersion.document_id == doc.id)).all()
        if any(v.status in IN_PROGRESS for v in versions):  # the running job would recreate vectors after we delete them
            raise HTTPException(409, "DOCUMENT_BUSY: this document is still processing; delete it when it is done")
        db.execute(delete(Chunk).where(Chunk.version_id.in_([v.id for v in versions])))
        db.execute(delete(DocumentVersion).where(DocumentVersion.document_id == doc.id))
        db.execute(delete(Document).where(Document.id == doc.id))
    # after commit: if this fails, leftover vectors are harmless because no active version points at them
    retrieval.delete_where("document_id", doc_id)
    for v in versions:
        Path(v.storage_path).unlink(missing_ok=True)
    log.info("hard-deleted document=%s versions=%d by=%s", doc_id, len(versions), user)


@app.get("/api/v1/chunks/{chunk_id}")
def get_chunk(chunk_id: str, user: str = Depends(current_user)):
    """Citation target: the exact passage, its page, section and version."""
    with SessionLocal() as db:
        row = db.execute(select(Chunk, DocumentVersion, Document).join(DocumentVersion, DocumentVersion.id == Chunk.version_id)
                         .join(Document, Document.id == DocumentVersion.document_id).where(Chunk.id == chunk_id)).first()
        if row is None:
            raise HTTPException(404, "NOT_FOUND: passage not found")
        c, v, d = row
        require_role(db, d.workspace_id, user)
        return {"chunk_id": c.id, "text": c.text, "page_number": c.page_no, "section_path": c.section_path, "filename": d.filename,
                "document_id": d.id, "version_no": v.version_no, "version_id": v.id, "is_active_version": d.active_version_id == v.id}


# ---------- chat ----------
@app.post("/api/v1/workspaces/{ws_id}/chat/query")
def query(ws_id: str, body: QueryIn, request: Request, user: str = Depends(current_user)):
    rid = request.state.request_id
    with SessionLocal.begin() as db:
        require_role(db, ws_id, user)
        if body.conversation_id:
            conv = db.get(Conversation, body.conversation_id)
            if conv is None or conv.user_id != user or conv.workspace_id != ws_id:
                raise HTTPException(404, "NOT_FOUND: conversation not found")
        else:
            conv = Conversation(workspace_id=ws_id, user_id=user, title=body.question[:80])
            db.add(conv)
            db.flush()
        prev = db.scalar(select(Message.content).where(Message.conversation_id == conv.id, Message.role == "user")
                         .order_by(Message.created_at.desc()).limit(1))
        # shortcut: follow-ups retrieve with the previous question prepended instead of an LLM rewrite; fine for short chats
        rq = f"{prev} {body.question}" if prev else body.question

        try:
            out = rag.run(db, ws_id, body.question, rq, body.retrieval.mode, body.retrieval.top_k)
        except ValueError as e:
            raise HTTPException(400, f"INVALID_REQUEST: {e}")
        except rag.PipelineError as e:
            log.warning("retrieval failed: %s", e)
            raise HTTPException(503, f"RETRIEVAL_UNAVAILABLE: a local model or the vector store failed: {e}")

        db.add(Message(conversation_id=conv.id, role="user", content=body.question, request_id=rid))
        msg = Message(conversation_id=conv.id, role="assistant", content=out["answer"], request_id=rid, status=out["status"], citations=out["citations"])
        db.add(msg)
        db.add(RetrievalRun(id=rid, workspace_id=ws_id, user_id=user, question=body.question, retrieval_query=rq, mode=body.retrieval.mode,
                            top_k=body.retrieval.top_k, trace=out["trace"], status=out["status"], flags=out["flags"], timing_ms=out["timing_ms"]))
        db.flush()
        return {"request_id": rid, "conversation_id": conv.id, "message_id": msg.id, "status": out["status"], "answer": out["answer"],
                "citations": out["citations"], "flags": out["flags"],
                "retrieval": {"mode": body.retrieval.mode, "candidate_count": len(out["hits"]), "best_dense_score": round(out["best_dense"], 4)},
                "timing_ms": out["timing_ms"]}


@app.get("/api/v1/workspaces/{ws_id}/conversations")
def list_conversations(ws_id: str, user: str = Depends(current_user), limit: int = Query(200, ge=1, le=200), offset: int = Query(0, ge=0)):
    with SessionLocal() as db:
        require_role(db, ws_id, user)
        rows = db.scalars(select(Conversation).where(Conversation.workspace_id == ws_id, Conversation.user_id == user)
                          .order_by(Conversation.created_at.desc()).limit(limit).offset(offset)).all()
        return [{"id": c.id, "title": c.title, "created_at": c.created_at} for c in rows]


@app.get("/api/v1/conversations/{conv_id}")
def get_conversation(conv_id: str, user: str = Depends(current_user)):
    with SessionLocal() as db:
        conv = db.get(Conversation, conv_id)
        if conv is None or conv.user_id != user:
            raise HTTPException(404, "NOT_FOUND: conversation not found")
        require_role(db, conv.workspace_id, user)  # removed members lose history access too
        msgs = db.scalars(select(Message).where(Message.conversation_id == conv_id).order_by(Message.created_at)).all()
        fb = {f.message_id: f.rating for f in db.scalars(select(Feedback).where(Feedback.message_id.in_([m.id for m in msgs]), Feedback.user_id == user))}
        return {"id": conv.id, "title": conv.title, "workspace_id": conv.workspace_id, "messages": [
            {"id": m.id, "role": m.role, "content": m.content, "status": m.status, "citations": m.citations, "request_id": m.request_id,
             "feedback": fb.get(m.id), "created_at": m.created_at} for m in msgs]}


@app.post("/api/v1/messages/{msg_id}/feedback")
def feedback(msg_id: str, body: FeedbackIn, user: str = Depends(current_user)):
    with SessionLocal.begin() as db:
        m = db.get(Message, msg_id)
        conv = db.get(Conversation, m.conversation_id) if m else None
        if conv is None or conv.user_id != user or m.role != "assistant":
            raise HTTPException(404, "NOT_FOUND: message not found")
        f = db.scalar(select(Feedback).where(Feedback.message_id == msg_id, Feedback.user_id == user))
        if f:
            f.rating, f.reason = body.rating, body.reason
        else:
            db.add(Feedback(message_id=msg_id, user_id=user, rating=body.rating, reason=body.reason))
        return {"message_id": msg_id, "rating": body.rating}


# ---------- inspector ----------
@app.get("/api/v1/retrieval/{request_id}")
def inspect(request_id: str, user: str = Depends(current_user)):
    with SessionLocal() as db:
        run = db.get(RetrievalRun, request_id)
        if run is None:
            raise HTTPException(404, "NOT_FOUND: trace not found")
        if run.user_id != user:  # your own traces, or any trace if you are admin/evaluator
            require_role(db, run.workspace_id, user, EVAL_ROLES)
        else:
            require_role(db, run.workspace_id, user)
        stages = ("dense", "sparse", "fused", "reranked")
        ids = {cid for stage in stages for cid, _ in run.trace.get(stage, [])}
        meta = {c.id: (c, d.filename) for c, d in db.execute(
            select(Chunk, Document).join(DocumentVersion, DocumentVersion.id == Chunk.version_id)
            .join(Document, Document.id == DocumentVersion.document_id).where(Chunk.id.in_(ids)))}

        def rows(stage):
            return [{"rank": i, "chunk_id": cid, "score": s, "filename": meta[cid][1] if cid in meta else None,
                     "page_number": meta[cid][0].page_no if cid in meta else None,
                     "snippet": meta[cid][0].text[:240] if cid in meta else None} for i, (cid, s) in enumerate(run.trace.get(stage, []), 1)]

        return {"request_id": run.id, "question": run.question, "retrieval_query": run.retrieval_query, "mode": run.mode, "top_k": run.top_k,
                "status": run.status, "flags": run.flags, "timing_ms": run.timing_ms, "created_at": run.created_at,
                "meta": run.trace.get("meta", {}), "stage_ms": run.trace.get("ms", {}), "stages": {s: rows(s) for s in stages}}


@app.get("/api/v1/workspaces/{ws_id}/retrieval")
def list_traces(ws_id: str, user: str = Depends(current_user), limit: int = Query(50, ge=1, le=200)):
    with SessionLocal() as db:
        m = require_role(db, ws_id, user)
        q = select(RetrievalRun).where(RetrievalRun.workspace_id == ws_id)
        if m.role not in EVAL_ROLES:
            q = q.where(RetrievalRun.user_id == user)
        return [{"request_id": r.id, "question": r.question, "mode": r.mode, "status": r.status, "created_at": r.created_at}
                for r in db.scalars(q.order_by(RetrievalRun.created_at.desc()).limit(limit))]


# ---------- evaluation ----------
@app.get("/api/v1/evaluations/datasets")
def datasets(user: str = Depends(current_user)):
    return evaluation.list_datasets()


@app.post("/api/v1/evaluations/runs", status_code=202)
def start_eval(body: EvalIn, bg: BackgroundTasks, user: str = Depends(current_user)):
    with SessionLocal.begin() as db:
        require_role(db, body.workspace_id, user, EVAL_ROLES)
        if any(m not in retrieval.MODES for m in body.modes):
            raise HTTPException(400, f"INVALID_REQUEST: modes must be in {retrieval.MODES}")
        try:
            cases, version = evaluation.load(body.dataset, body.split)
        except FileNotFoundError:
            raise HTTPException(404, "NOT_FOUND: dataset not found")
        except ValueError as e:
            raise HTTPException(400, f"INVALID_DATASET: {e}")
        run = EvaluationRun(workspace_id=body.workspace_id, created_by=user, dataset_version=version,
                            config_json={**body.model_dump(), **evaluation.environment()})
        db.add(run)
        db.flush()
        run_id = run.id
    bg.add_task(evaluation.execute, run_id, cases)
    return {"id": run_id, "status": "queued", "cases": len(cases)}


@app.get("/api/v1/workspaces/{ws_id}/evaluations")
def list_evals(ws_id: str, user: str = Depends(current_user)):
    with SessionLocal() as db:
        require_role(db, ws_id, user, EVAL_ROLES)
        return [{"id": r.id, "status": r.status, "dataset_version": r.dataset_version, "config": r.config_json,
                 "started_at": r.started_at, "finished_at": r.finished_at}
                for r in db.scalars(select(EvaluationRun).where(EvaluationRun.workspace_id == ws_id).order_by(EvaluationRun.started_at.desc()))]


@app.get("/api/v1/evaluations/runs/{run_id}")
def get_eval(run_id: str, user: str = Depends(current_user)):
    with SessionLocal() as db:
        run = db.get(EvaluationRun, run_id)
        if run is None:
            raise HTTPException(404, "NOT_FOUND: run not found")
        require_role(db, run.workspace_id, user, EVAL_ROLES)
        items = db.scalars(select(EvaluationItem).where(EvaluationItem.run_id == run_id)).all()
        return {"id": run.id, "status": run.status, "error": run.error, "dataset_version": run.dataset_version, "config": run.config_json,
                "summary": run.summary_json, "started_at": run.started_at, "finished_at": run.finished_at,
                "items": [{"case_id": i.case_id, "mode": i.mode, "metrics": i.metrics_json, "output": i.output_json} for i in items]}
