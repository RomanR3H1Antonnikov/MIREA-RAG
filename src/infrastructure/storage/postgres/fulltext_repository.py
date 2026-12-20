from __future__ import annotations

from dataclasses import replace
from sqlalchemy import Text, cast, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from src.domain.entities import Chunk
from src.infrastructure.storage.postgres.mappers import chunk_to_domain
from src.infrastructure.storage.postgres.models import ChunkModel
from src.infrastructure.storage.postgres.models import DocumentModel
from src.infrastructure.storage.postgres.product_models import SourceRecord, SourceVersion
from src.infrastructure.storage.postgres.visibility import with_provenance, provenance_chunk


class PostgresFullTextRepository:
    """Реализация FullTextStorePort поверх Postgres FTS (tsvector)."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def upsert(self, chunk: Chunk) -> None:
        stmt = pg_insert(ChunkModel).values(
            id=chunk.id,
            document_id=chunk.document_id,
            position=chunk.position,
            chunking_strategy=chunk.chunking_strategy,
            text=chunk.text,
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=[ChunkModel.id],
            set_={"text": stmt.excluded.text},
        )
        await self._session.execute(stmt)
        await self._session.flush()

    async def search(self, query_text: str, top_k: int) -> list[Chunk]:
        query = func.plainto_tsquery("russian", query_text)
        stmt = (
            select(ChunkModel, DocumentModel, SourceRecord, SourceVersion)
            .where(ChunkModel.text_search.op("@@")(query))
            .order_by(func.ts_rank(ChunkModel.text_search, query).desc())
            .limit(top_k)
        )
        result = await self._session.execute(with_provenance(stmt))
        exact = [provenance_chunk(row) for row in result.all()]
        if exact:
            return exact
        # Natural questions contain words absent from the source ("хочу", "как оформить").
        # Preserve strict matches; relax only an empty lexical result, then require
        # coverage of at least two query lexemes and 40% of all query lexemes.
        terms = set(await self._session.scalar(
            select(func.tsvector_to_array(func.to_tsvector('russian', query_text)))) or [])
        if len(terms) < 2:
            return []
        relaxed = func.to_tsquery('russian', func.replace(cast(query, Text), ' & ', ' | '))
        candidates = select(ChunkModel, DocumentModel, SourceRecord, SourceVersion,
            func.tsvector_to_array(ChunkModel.text_search)).where(
                ChunkModel.text_search.op('@@')(relaxed)).order_by(
                func.ts_rank(ChunkModel.text_search, relaxed).desc(), ChunkModel.id).limit(min(100, max(30, top_k * 5)))
        rows = (await self._session.execute(with_provenance(candidates))).all()
        ranked = []
        for row in rows:
            overlap = len(terms.intersection(row[4]))
            if overlap >= 2 and overlap / len(terms) >= 0.4:
                ranked.append((overlap, provenance_chunk(row[:4])))
        ranked.sort(key=lambda item: -item[0])
        return [chunk for _, chunk in ranked[:top_k]]

    async def expand_context(self, chunks: list[Chunk]) -> list[Chunk]:
        """Small-to-big context, keeping ranked hits and publication visibility.

        A short order may split a qualification and amount over a page break.
        Give the model the complete short order, or adjacent chunks of a long rule.
        """
        expanded, covered, whole_sources = [], {}, set()
        for chunk in chunks:
            if chunk.document_id in whole_sources or chunk.position in covered.get(chunk.document_id, set()):
                continue
            stmt = select(ChunkModel, DocumentModel, SourceRecord, SourceVersion).where(
                ChunkModel.document_id == chunk.document_id,
                ChunkModel.position.between(max(0, chunk.position - 1), chunk.position + 1))
            rows = (await self._session.execute(with_provenance(stmt).order_by(ChunkModel.position))).all()
            if not rows:
                continue
            current = [provenance_chunk(row) for row in rows]
            if any(c.source_revision != chunk.source_revision for c in current):
                continue  # A changed publication must not be mixed with the old ranked hit.
            parent = rows[0][1].raw_text
            if len(parent) <= 7000:
                text = parent
                whole_sources.add(chunk.document_id)
            else:
                text = '\n'.join(c.text for c in current)[:3500]
                covered.setdefault(chunk.document_id, set()).update(c.position for c in current)
            expanded.append(replace(chunk, text=text))
        return expanded
