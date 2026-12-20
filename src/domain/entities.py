from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from datetime import datetime


class DocumentType(str, Enum):
    STRUCTURED_HTML = "structured_html"
    UNSTRUCTURED_PDF = "unstructured_pdf"
    PLAIN_TEXT = "plain_text"


@dataclass(frozen=True)
class Document:
    id: str
    source_url: str
    doc_type: DocumentType
    raw_text: str


@dataclass(frozen=True)
class Chunk:
    id: str
    document_id: str
    text: str
    position: int
    chunking_strategy: str
    source_url: str = ""
    source_title: str = ""
    source_revision: int | None = None
    reviewed_at: datetime | None = None
    expires_at: datetime | None = None


Vector = list[float]


@dataclass(frozen=True)
class UserContext:
    """Дополнительные сведения о студенте для уточнения ответа."""

    student_id: str | None = None
    course: int | None = None
    faculty: str | None = None


@dataclass(frozen=True)
class Query:
    text: str
    user_context: UserContext | None = None


@dataclass(frozen=True)
class RetrievedChunk:
    chunk: Chunk
    fts_rank: int | None
    vector_rank: int | None
    rrf_score: float


@dataclass(frozen=True)
class Answer:
    text: str
    sources: list[Chunk] = field(default_factory=list)
    needs_human_fallback: bool = False
    error: str | None = None
