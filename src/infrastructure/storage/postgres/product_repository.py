from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import delete, func, select

from src.application.use_cases import IngestDocumentUseCase
from src.domain.entities import Document, DocumentType
from src.infrastructure.chunking.chunker_selector import ChunkerSelector
from src.infrastructure.ingestion.document_id import stable_document_id
from src.infrastructure.storage.postgres.document_repository import PostgresDocumentRepository
from src.infrastructure.storage.postgres.fulltext_repository import PostgresFullTextRepository
from src.infrastructure.storage.postgres.models import DocumentModel
from src.infrastructure.storage.postgres.product_models import (
    AuditEvent, BrowserSession, Interaction, SourceRecord, SourceVersion, SupportTicket,
)
from src.infrastructure.storage.postgres.session import get_session
from src.infrastructure.storage.postgres.vector_repository import PostgresVectorRepository


def utcnow():
    return datetime.now(timezone.utc)


def session_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class ConflictError(ValueError):
    pass


def source_dict(row):
    return {key: getattr(row, key) for key in (
        "id", "url", "title", "topic", "draft", "revision", "published_revision",
        "reviewed_at", "expires_at", "updated_at",
    )}


def ticket_dict(row):
    return {key: getattr(row, key) for key in (
        "id", "question", "status", "assignee", "response", "created_at", "updated_at",
    )}


class ProductRepository:
    def __init__(self, sessions=get_session, retention_days=30):
        self.sessions = sessions
        self.retention_days = retention_days

    async def consent(self, token):
        if not token:
            return None
        async with self.sessions() as db:
            row = await db.scalar(select(BrowserSession).where(
                BrowserSession.id == session_hash(token), BrowserSession.expires_at > utcnow(),
            ))
            return {"academic": row.academic, "updated_at": row.consent_at} if row else None

    async def new_session(self, token):
        async with self.sessions() as db:
            db.add(BrowserSession(id=session_hash(token), academic=False, consent_at=utcnow(),
                                  expires_at=utcnow() + timedelta(days=self.retention_days)))

    async def set_consent(self, token, academic):
        async with self.sessions() as db:
            row = await db.scalar(select(BrowserSession).where(
                BrowserSession.id == session_hash(token), BrowserSession.expires_at > utcnow(),
            ).with_for_update())
            if row is None:
                raise LookupError("Сессия истекла")
            row.academic, row.consent_at = academic, utcnow()
            return {"academic": row.academic, "updated_at": row.consent_at}

    @staticmethod
    def audit(db, actor, action, target):
        db.add(AuditEvent(id=uuid4().hex, actor=actor, action=action, target_id=target, created_at=utcnow()))

    async def sources(self, offset=0, limit=50):
        async with self.sessions() as db:
            # Do not load full document texts just to render the registry.
            columns = [getattr(SourceRecord, key) for key in (
                "id", "url", "title", "topic", "revision", "published_revision", "reviewed_at", "expires_at", "updated_at")]
            rows = await db.execute(select(*columns).order_by(SourceRecord.updated_at.desc(), SourceRecord.id).offset(offset).limit(limit))
            return [dict(row._mapping) for row in rows]

    async def source(self, source_id):
        async with self.sessions() as db:
            row = await db.get(SourceRecord, source_id)
            if row is None:
                raise LookupError("Источник не найден")
            result = source_dict(row)
            versions = (await db.scalars(select(SourceVersion).where(SourceVersion.source_id == source_id).order_by(SourceVersion.revision.desc()).limit(20))).all()
            result["versions"] = [{"revision": v.revision, "content": v.content, "title": v.title, "topic": v.topic,
                                   "created_at": v.created_at, "expires_at": v.expires_at} for v in versions]
            return result

    async def save_source(self, data, actor, source_id=None):
        async with self.sessions() as db:
            if source_id:
                row = await db.scalar(select(SourceRecord).where(SourceRecord.id == source_id).with_for_update())
                if row is None:
                    raise LookupError("Источник не найден")
                if row.revision != data["revision"]:
                    raise ConflictError("Источник уже изменён. Обновите страницу.")
                if row.url != data["url"]:
                    raise ValueError("URL существующего источника менять нельзя")
                row.revision += 1
            else:
                source_id = stable_document_id(data["url"])
                if await db.get(SourceRecord, source_id):
                    raise ConflictError("Источник с таким URL уже существует")
                row = SourceRecord(id=source_id, url=data["url"], revision=1)
                db.add(row)
            row.title, row.topic, row.draft = data["title"], data["topic"], data["content"]
            row.expires_at, row.updated_at = data.get("expires_at"), utcnow()
            await db.flush()
            db.add(SourceVersion(source_id=row.id, revision=row.revision, content=row.draft, title=row.title,
                                 topic=row.topic, expires_at=row.expires_at, created_at=utcnow()))
            self.audit(db, actor, "source.draft", row.id)
            return source_dict(row)

    async def restore(self, source_id, version, expected_revision, actor):
        async with self.sessions() as db:
            row = await db.scalar(select(SourceRecord).where(SourceRecord.id == source_id).with_for_update())
            old = await db.get(SourceVersion, (source_id, version))
            if row is None or old is None:
                raise LookupError("Версия не найдена")
            if row.revision != expected_revision:
                raise ConflictError("Источник уже изменён")
            row.revision += 1
            row.draft, row.title, row.topic, row.expires_at = old.content, old.title, old.topic, old.expires_at
            row.updated_at = utcnow()
            db.add(SourceVersion(source_id=source_id, revision=row.revision, content=row.draft, title=row.title,
                                 topic=row.topic, expires_at=row.expires_at, created_at=utcnow()))
            self.audit(db, actor, "source.restore_draft", source_id)
            return source_dict(row)

    async def publish(self, source_id, revision, actor, embedder):
        async with self.sessions() as db:
            row = await db.scalar(select(SourceRecord).where(SourceRecord.id == source_id).with_for_update())
            if row is None:
                raise LookupError("Источник не найден")
            if row.revision != revision:
                raise ConflictError("Черновик уже изменён")
            if row.expires_at and row.expires_at <= utcnow():
                raise ValueError("Нельзя публиковать просроченный источник")
            ingester = IngestDocumentUseCase(ChunkerSelector(), PostgresDocumentRepository(db, managed=True),
                PostgresFullTextRepository(db), PostgresVectorRepository(db) if embedder else None, embedder)
            chunks = await ingester.execute(Document(row.id, row.url, DocumentType.PLAIN_TEXT, row.draft))
            if not chunks:
                raise ValueError("Источник не содержит текста")
            row.published_revision, row.reviewed_at = revision, utcnow()
            self.audit(db, actor, "source.publish", source_id)
            return {"id": source_id, "published_revision": revision, "chunks": len(chunks)}

    async def withdraw(self, source_id, revision, actor):
        async with self.sessions() as db:
            row = await db.scalar(select(SourceRecord).where(SourceRecord.id == source_id).with_for_update())
            if row is None:
                raise LookupError("Источник не найден")
            if row.revision != revision:
                raise ConflictError("Источник уже изменён")
            await PostgresDocumentRepository(db)._lock(source_id)
            await db.execute(delete(DocumentModel).where(DocumentModel.id == source_id))
            row.published_revision = None
            self.audit(db, actor, "source.withdraw", source_id)
            return {"id": source_id, "published_revision": None}

    async def citations(self, chunks):
        ids = list(dict.fromkeys(c.document_id for c in chunks))
        if not ids:
            return []
        async with self.sessions() as db:
            docs = (await db.scalars(select(DocumentModel).where(DocumentModel.id.in_(ids)))).all()
            result = []
            for doc in docs:
                record = await db.get(SourceRecord, doc.id)
                version = await db.get(SourceVersion, (doc.id, record.published_revision)) if record and record.published_revision else None
                result.append({"id": doc.id, "title": version.title if version else doc.source_url,
                    "url": doc.source_url, "excerpt": next(c.text[:600] for c in chunks if c.document_id == doc.id),
                    "revision": version.revision if version else None,
                    "reviewed_at": record.reviewed_at if record else None,
                    "expires_at": version.expires_at if version else None})
            return result

    async def ticket(self, token, question):
        async with self.sessions() as db:
            row = SupportTicket(id="NG-" + uuid4().hex[:16].upper(), session_id=session_hash(token), question=question,
                status="new", assignee="", response="", created_at=utcnow(), updated_at=utcnow())
            db.add(row)
            return ticket_dict(row)

    async def tickets(self, token=None):
        async with self.sessions() as db:
            stmt = select(SupportTicket).order_by(SupportTicket.created_at.desc()).limit(200)
            if token:
                stmt = stmt.where(SupportTicket.session_id == session_hash(token))
            return [ticket_dict(r) for r in (await db.scalars(stmt)).all()]

    async def update_ticket(self, ticket_id, data, actor):
        async with self.sessions() as db:
            row = await db.get(SupportTicket, ticket_id)
            if row is None:
                raise LookupError("Обращение не найдено")
            for key in ("status", "assignee", "response"):
                setattr(row, key, data[key])
            row.updated_at = utcnow()
            self.audit(db, actor, "ticket.update", ticket_id)
            return ticket_dict(row)

    async def interaction(self, token, request_id, outcome, latency_ms, source_ids):
        async with self.sessions() as db:
            db.add(Interaction(id=request_id, session_id=session_hash(token or "anonymous"), outcome=outcome,
                latency_ms=latency_ms, source_ids=source_ids, created_at=utcnow()))

    async def feedback(self, token, request_id, helpful):
        async with self.sessions() as db:
            row = await db.scalar(select(Interaction).where(Interaction.id == request_id, Interaction.session_id == session_hash(token)))
            if row is None:
                raise LookupError("Ответ не найден")
            row.feedback = helpful
            return {"saved": True}

    async def analytics(self):
        async with self.sessions() as db:
            groups = (await db.execute(select(Interaction.outcome, func.count()).group_by(Interaction.outcome))).all()
            metrics = await db.execute(select(func.count(), func.avg(Interaction.latency_ms),
                func.count().filter(Interaction.feedback.is_(True)), func.count().filter(Interaction.feedback.is_(False))).select_from(Interaction))
            total, latency, positive, negative = metrics.one()
            return {"requests": total, "mean_latency_ms": round(latency or 0), "helpful": positive,
                "not_helpful": negative, "outcomes": dict(groups),
                "open_tickets": await db.scalar(select(func.count()).select_from(SupportTicket).where(SupportTicket.status != "closed"))}

    async def events(self):
        async with self.sessions() as db:
            rows = (await db.scalars(select(AuditEvent).order_by(AuditEvent.created_at.desc()).limit(200))).all()
            return [{k: getattr(r, k) for k in ("id", "actor", "action", "target_id", "created_at")} for r in rows]

    async def purge(self):
        cutoff = utcnow() - timedelta(days=self.retention_days)
        async with self.sessions() as db:
            for model in (Interaction, SupportTicket):
                await db.execute(delete(model).where(model.created_at < cutoff))
            await db.execute(delete(BrowserSession).where(BrowserSession.expires_at <= utcnow()))
