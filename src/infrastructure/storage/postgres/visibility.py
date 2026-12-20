from dataclasses import replace

from sqlalchemy import and_, func, or_

from src.infrastructure.storage.postgres.mappers import chunk_to_domain
from src.infrastructure.storage.postgres.models import ChunkModel, DocumentModel
from src.infrastructure.storage.postgres.product_models import SourceRecord, SourceVersion


def with_provenance(stmt):
    return (stmt.join(DocumentModel, ChunkModel.document_id == DocumentModel.id)
        .outerjoin(SourceRecord, SourceRecord.id == DocumentModel.id)
        .outerjoin(SourceVersion, and_(SourceVersion.source_id == SourceRecord.id,
                                      SourceVersion.revision == SourceRecord.published_revision))
        .where(or_(SourceRecord.id.is_(None), and_(SourceRecord.published_revision.is_not(None),
            SourceVersion.source_id.is_not(None), or_(SourceVersion.expires_at.is_(None), SourceVersion.expires_at > func.now())))))


def provenance_chunk(row):
    chunk, document, source, version = row
    return replace(chunk_to_domain(chunk), source_url=document.source_url,
        source_title=version.title if version else document.source_url,
        source_revision=version.revision if version else None,
        reviewed_at=source.reviewed_at if source else None,
        expires_at=version.expires_at if version else None)
