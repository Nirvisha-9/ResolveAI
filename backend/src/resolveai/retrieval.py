"""Runbook storage and search with pgvector.

The embedding is a hashed bag of words: each word and word pair adds to one of
512 positions. It needs no model and no network and always gives the same
vector, but it matches shared words, not meaning. Replacing embed() with a real
embedding model would not change anything else here.
"""

import hashlib
import math
import re
import uuid
from pathlib import Path

from pydantic import BaseModel
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from resolveai import settings
from resolveai.models import EMBEDDING_SIZE, Chunk, Document

MAX_PASSAGES = 4
MIN_SIMILARITY = 0.1  # below this, the passage shares almost no words with the query
STOP_WORDS = frozenset(
    "a an and are as at be but by do for from has have if in is it its no not of on or so that the then"
    " there this to was were when which with".split()
)


class Passage(BaseModel):
    citation: str  # path#section, so a person can find the original
    title: str
    text: str
    similarity: float


def embed(text: str) -> list[float]:
    words = [w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in STOP_WORDS]
    vector = [0.0] * EMBEDDING_SIZE
    for term in [*words, *(f"{a} {b}" for a, b in zip(words, words[1:], strict=False))]:
        digest = hashlib.sha256(term.encode()).digest()
        # A random sign makes unrelated terms that share a position cancel out on average.
        vector[int.from_bytes(digest[:4]) % EMBEDDING_SIZE] += 1.0 if digest[4] % 2 else -1.0
    length = math.sqrt(sum(v * v for v in vector))
    return [v / length for v in vector] if length else vector


def split_sections(markdown: str) -> tuple[str, list[tuple[str, str]]]:
    """Returns the title and (section, text) pairs. Each "## " heading starts a section."""
    title, section, sections = "Untitled", "Introduction", {}
    for line in markdown.splitlines():
        if line.startswith("# "):
            title = line[2:].strip()
        elif line.startswith("## "):
            section = line[3:].strip()
        elif line.strip():
            sections.setdefault(section, []).append(line.strip())
    return title[:200], [(name[:200], " ".join(lines)) for name, lines in sections.items()]


def index_runbooks(session: Session, tenant_id: str, files: dict[str, str]) -> int:
    """Makes the stored documents match files (path -> markdown). Returns how many were written."""
    stored = {d.path: d for d in session.scalars(select(Document).where(Document.tenant_id == tenant_id))}
    written = 0
    for path in stored.keys() | files.keys():
        content_hash = hashlib.sha256(files[path].encode()).hexdigest() if path in files else None
        if path in stored:
            if stored[path].content_hash == content_hash:
                continue
            session.execute(delete(Document).where(Document.document_id == stored[path].document_id))
        if content_hash is None:
            continue
        title, sections = split_sections(files[path])
        document = Document(
            document_id=uuid.uuid4(), tenant_id=tenant_id, path=path, title=title, content_hash=content_hash
        )
        session.add(document)
        session.flush()
        session.add_all(
            Chunk(
                document_id=document.document_id,
                position=position,
                tenant_id=tenant_id,
                section=section,
                text=text,
                embedding=embed(f"{title} {section} {text}"),
            )
            for position, (section, text) in enumerate(sections)
        )
        written += 1
    session.flush()
    return written


def read_runbooks(tenant_id: str) -> dict[str, str]:
    folder: Path = settings.tenants_dir() / tenant_id / "runbooks"
    return {f"runbooks/{path.name}": path.read_text() for path in sorted(folder.glob("*.md"))}


def search(session: Session, tenant_id: str, query: str) -> list[Passage]:
    vector = embed(query)
    if not any(vector):
        return []  # nothing but stop words; cosine distance to a zero vector is undefined
    distance = Chunk.embedding.cosine_distance(vector)
    rows = session.execute(
        select(Document.path, Document.title, Chunk.section, Chunk.text, (1 - distance).label("similarity"))
        .join(Document, Document.document_id == Chunk.document_id)
        .where(Chunk.tenant_id == tenant_id, distance <= 1 - MIN_SIMILARITY)
        .order_by(distance, Document.path, Chunk.position)
        .limit(MAX_PASSAGES)
    )
    return [
        Passage(
            citation=f"{r.path}#{r.section}", title=r.title, text=r.text, similarity=round(r.similarity, 3)
        )
        for r in rows
    ]
