"""Validate -> extract -> normalize -> chunk. Pure functions, no I/O beyond reading the file."""
import csv
import hashlib
import io
import re
import uuid
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

ALLOWED = {".pdf", ".docx", ".txt", ".md", ".csv"}
# magic-byte checks; never trust the browser MIME
MAGIC = {".pdf": b"%PDF", ".docx": b"PK\x03\x04"}
MAX_DOCX_UNZIPPED = 200 * 1024 * 1024  # zip-bomb guard: real Word files unpack to a few MB


class IngestError(ValueError):
    pass


@dataclass
class Block:
    text: str
    page: int | None = None
    section: list[str] = field(default_factory=list)


@dataclass
class ChunkData:
    id: str
    index: int
    text: str
    page: int | None
    section: list[str]
    content_hash: str


def validate(filename: str, data: bytes, max_mb: int) -> str:
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED:
        raise IngestError(f"Unsupported file type: {ext or 'none'}")
    if len(data) > max_mb * 1024 * 1024:
        raise IngestError(f"File exceeds {max_mb} MB limit")
    if not data:
        raise IngestError("File is empty")
    if ext in MAGIC and not data.startswith(MAGIC[ext]):
        raise IngestError("File content does not match its extension")
    if ext not in MAGIC and b"\x00" in data[:4096]:
        raise IngestError("Text file appears to be binary")
    if ext == ".docx":
        try:
            unzipped = sum(i.file_size for i in zipfile.ZipFile(io.BytesIO(data)).infolist())
        except zipfile.BadZipFile:
            raise IngestError("Word file is damaged")
        if unzipped > MAX_DOCX_UNZIPPED:
            raise IngestError("Word file unpacks to an unreasonable size")
    return ext


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _decode(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("latin-1")


def _pdf(data: bytes) -> list[Block]:
    import pymupdf

    with pymupdf.open(stream=data, filetype="pdf") as doc:
        if doc.page_count > 2000:
            raise IngestError("PDF has too many pages")
        return [Block(p.get_text(), page=i + 1) for i, p in enumerate(doc)]


def _docx(data: bytes) -> list[Block]:
    import docx

    d = docx.Document(io.BytesIO(data))
    blocks, path = [], []
    body = d.element.body
    for el in body.iterchildren():
        tag = el.tag.rsplit("}", 1)[-1]
        if tag == "p":
            p = docx.text.paragraph.Paragraph(el, d)
            style = (p.style.name or "") if p.style is not None else ""
            m = re.match(r"Heading (\d)", style)
            if m and p.text.strip():
                lvl = int(m.group(1))
                path = path[: lvl - 1] + [p.text.strip()]
            elif p.text.strip():
                blocks.append(Block(p.text, section=list(path)))
        elif tag == "tbl":
            t = docx.table.Table(el, d)
            rows = [[c.text.strip() for c in r.cells] for r in t.rows]
            if rows:
                blocks.extend(_table_blocks(rows[0], rows[1:], list(path)))
    return blocks


def _table_blocks(header, rows, section, per_block=20) -> list[Block]:
    # each row keeps its column names so a split table still makes sense
    out = []
    for i in range(0, len(rows), per_block):
        lines = ["; ".join(f"{h}: {v}" for h, v in zip(header, r)) for r in rows[i : i + per_block]]
        out.append(Block("\n".join(lines), section=section + [f"rows {i + 1}-{i + len(lines)}"]))
    return out


def _markdown(text: str) -> list[Block]:
    blocks, path, buf, in_code = [], [], [], False

    def flush():
        if "".join(buf).strip():
            blocks.append(Block("\n".join(buf), section=list(path)))
        buf.clear()

    for line in text.splitlines():
        if line.strip().startswith("```"):
            in_code = not in_code
        m = None if in_code else re.match(r"(#{1,6})\s+(.*)", line)
        if m:
            flush()
            lvl = len(m.group(1))
            path = path[: lvl - 1] + [m.group(2).strip()]
        else:
            buf.append(line)
    flush()
    return blocks


def _csv(text: str) -> list[Block]:
    rows = list(csv.reader(io.StringIO(text)))
    if not rows:
        return []
    return _table_blocks(rows[0], rows[1:], [])


def extract(ext: str, data: bytes) -> list[Block]:
    if ext == ".pdf":
        return _pdf(data)
    if ext == ".docx":
        return _docx(data)
    text = _decode(data)
    if ext == ".md":
        return _markdown(text)
    if ext == ".csv":
        return _csv(text)
    return [Block(text)]


def normalize(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _join(words: list[str]) -> str:
    return " ".join(words).replace("\n ", "\n").strip()


def chunk(blocks: list[Block], version_id: str, max_words: int, overlap: int) -> list[ChunkData]:
    """Pack paragraphs into chunks. Never crosses a page or section, so every citation is exact.
    shortcut: word counts approximate tokens; switch to the model tokenizer if chunk sizes matter."""
    assert 0 <= overlap < max_words
    pieces: list[tuple[str, int | None, list[str]]] = []
    for b in blocks:
        text = normalize(b.text)
        if not text:
            continue
        cur: list[str] = []
        fresh = 0  # words not yet emitted in any chunk
        for para in text.split("\n\n"):
            # tag each line's last word with "\n" so table rows and list items stay on their own lines
            words = [w for line in para.split("\n") for w in (line.split()[:-1] + [line.split()[-1] + "\n"] if line.split() else [])]
            while words:
                take = words[: max_words - len(cur)]
                cur += take
                fresh += len(take)
                words = words[len(take):]
                if len(cur) >= max_words:
                    pieces.append((_join(cur), b.page, b.section))
                    cur, fresh = (cur[-overlap:] if overlap else []), 0
        if fresh:
            pieces.append((_join(cur), b.page, b.section))

    out = []
    for i, (text, page, section) in enumerate(pieces):
        out.append(ChunkData(
            id=str(uuid.uuid5(uuid.NAMESPACE_URL, f"{version_id}:{i}")),  # deterministic -> idempotent upserts
            index=i, text=text, page=page, section=section, content_hash=sha256(text.encode()),
        ))
    return out
