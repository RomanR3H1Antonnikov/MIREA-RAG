from __future__ import annotations

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import delete, select, text

from src.domain.entities import Document
from src.infrastructure.storage.postgres.models import DocumentModel, ChunkModel
from src.domain.entities import DocumentType


class PostgresDocumentRepository:
    """Реализация DocumentStorePort. Нужна, чтобы чанки могли ссылаться
    на документ внешним ключом (chunks.document_id -> documents.id)."""

    def __init__(self, session: AsyncSession, managed: bool = False) -> None:
        self._session = session
        self._managed = managed

    async def upsert(self, document: Document) -> None:
        await self._lock(document.id)
        if not self._managed:
            from src.infrastructure.storage.postgres.product_models import SourceRecord
            if await self._session.get(SourceRecord, document.id):
                raise ValueError("Managed source must be updated through versioned publication")
        stmt = pg_insert(DocumentModel).values(
            id=document.id,
            source_url=document.source_url,
            doc_type=document.doc_type.value,
            raw_text=document.raw_text,
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=[DocumentModel.id],
            set_={"raw_text": stmt.excluded.raw_text, "source_url": stmt.excluded.source_url, "doc_type": stmt.excluded.doc_type},
        )
        await self._session.execute(stmt)
        # Replace the entire snapshot in the surrounding transaction. No stale tail
        # or old embeddings may survive a shortened/FTS-only replacement.
        await self._session.execute(delete(ChunkModel).where(ChunkModel.document_id == document.id))
        await self._session.flush()

    async def _lock(self, document_id: str) -> None:
        await self._session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:id, 0))"), {"id": document_id})

    async def get(self, document_id: str) -> Document | None:
        await self._lock(document_id)
        row = (await self._session.execute(select(DocumentModel).where(DocumentModel.id == document_id))).scalar_one_or_none()
        return Document(row.id, row.source_url, DocumentType(row.doc_type), row.raw_text) if row else None
