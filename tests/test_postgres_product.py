"""Run only against a disposable database: TEST_DATABASE_URL containing neuroguide_test."""
import os
from contextlib import asynccontextmanager
from datetime import timedelta
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import text, select, func
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from sqlalchemy.pool import NullPool

from src.application.use_cases import IngestDocumentUseCase
from src.domain.entities import Document, DocumentType
from src.infrastructure.chunking.chunker_selector import ChunkerSelector
from src.infrastructure.storage.postgres.models import Base, ChunkModel, DocumentModel
from src.infrastructure.storage.postgres.document_repository import PostgresDocumentRepository
from src.infrastructure.storage.postgres.fulltext_repository import PostgresFullTextRepository
from src.infrastructure.storage.postgres.vector_repository import PostgresVectorRepository
from src.infrastructure.storage.postgres.product_repository import ProductRepository, ConflictError, utcnow

pytestmark = pytest.mark.postgres
URL = os.environ.get('TEST_DATABASE_URL', '')


@pytest_asyncio.fixture
async def database():
    if not URL:
        pytest.skip('TEST_DATABASE_URL is not configured')
    if 'neuroguide_test' not in URL:
        pytest.fail('Refusing a non-test database')
    schema = 'ng_' + uuid4().hex
    master = create_async_engine(URL, poolclass=NullPool)
    async with master.begin() as conn:
        await conn.execute(text('CREATE EXTENSION IF NOT EXISTS vector'))
        await conn.execute(text(f'CREATE SCHEMA {schema}'))
    engine = create_async_engine(URL, poolclass=NullPool,
        connect_args={'server_settings': {'search_path': f'{schema},public'}})
    async with engine.begin() as conn:
        # checkfirst would see public tables through search_path and accidentally
        # reuse them. Always create this fixture's fresh private schema.
        await conn.run_sync(lambda sync: Base.metadata.create_all(sync, checkfirst=False))
    factory = async_sessionmaker(engine, expire_on_commit=False)
    @asynccontextmanager
    async def sessions():
        async with factory() as db, db.begin():
            yield db
    try:
        yield sessions, ProductRepository(sessions)
    finally:
        await engine.dispose()
        async with master.begin() as conn:
            await conn.execute(text(f'DROP SCHEMA {schema} CASCADE'))
        await master.dispose()


class Embedder:
    async def embed(self, texts):
        return [[1.0] + [0.0] * 1023 for _ in texts]


class FailingEmbedder:
    async def embed(self, texts):
        raise RuntimeError('injected failure')


def data(**kwargs):
    return dict(title='Правила общежития', url='https://mirea.ru/hostel/', topic='Общежитие',
        content=kwargs.pop('content', 'Общежитие предоставляется студентам по заявлению.'), **kwargs)


@pytest.mark.asyncio
async def test_draft_publish_versioned_citations_rollback_and_withdraw(database):
    sessions, product = database
    source = await product.save_source(data(), 'editor')
    sid = source['id']
    async with sessions() as db:
        assert await db.scalar(select(func.count()).select_from(ChunkModel)) == 0
    published = await product.publish(sid, 1, 'admin', Embedder())
    assert published['chunks'] > 0
    async with sessions() as db:
        chunks = await PostgresFullTextRepository(db).search('общежитие', 10)
        assert chunks[0].source_revision == 1
        assert chunks[0].source_url == source['url']
    await product.save_source(data(revision=1, content='Новая редакция: общежитие предоставляется по очереди.'), 'editor', sid)
    with pytest.raises(RuntimeError):
        await product.publish(sid, 2, 'admin', FailingEmbedder())
    async with sessions() as db:
        chunks = await PostgresFullTextRepository(db).search('общежитие', 10)
        assert chunks[0].source_revision == 1
        assert chunks[0].text == data()['content']
    await product.publish(sid, 2, 'admin', Embedder())
    restored = await product.restore(sid, 1, 2, 'editor')
    assert restored['revision'] == 3
    await product.publish(sid, 3, 'admin', Embedder())
    async with sessions() as db:
        assert (await PostgresVectorRepository(db).search([1.0] + [0.0] * 1023, 10))[0].source_revision == 3
    await product.withdraw(sid, 3, 'admin')
    async with sessions() as db:
        assert await PostgresFullTextRepository(db).search('общежитие', 10) == []


@pytest.mark.asyncio
async def test_expired_publication_not_found_in_both_searches(database):
    from src.infrastructure.storage.postgres.product_models import SourceVersion
    sessions, product = database
    source = await product.save_source(data(), 'editor')
    await product.publish(source['id'], 1, 'admin', Embedder())
    async with sessions() as db:
        row = await db.get(SourceVersion, (source['id'], 1))
        row.expires_at = utcnow() - timedelta(days=1)
    async with sessions() as db:
        assert await PostgresFullTextRepository(db).search('общежитие', 10) == []
        assert await PostgresVectorRepository(db).search([1.0] + [0.0] * 1023, 10) == []


@pytest.mark.asyncio
async def test_same_source_merge_shorter_replacement_and_transaction_rollback(database):
    sessions, _ = database
    def ingest(db, embedder=None):
        return IngestDocumentUseCase(ChunkerSelector(), PostgresDocumentRepository(db),
            PostgresFullTextRepository(db), PostgresVectorRepository(db) if embedder else None, embedder)
    original = Document('doc', 'https://mirea.ru/test', DocumentType.PLAIN_TEXT, 'Общежитие. ' * 1000)
    async with sessions() as db:
        old = await ingest(db, Embedder()).execute(original)
        assert len(old) > 1
    short = Document('doc', original.source_url, original.doc_type, 'Новый текст общежития.')
    async with sessions() as db:
        await ingest(db).execute(short)
    async with sessions() as db:
        rows = (await db.scalars(select(ChunkModel))).all()
        assert len(rows) == 1
        assert rows[0].embedding is None
    extra = Document('doc', original.source_url, original.doc_type, 'Дополнение о стипендии.')
    async with sessions() as db:
        await ingest(db).execute(extra, mode='merge')
    async with sessions() as db:
        await ingest(db).execute(extra, mode='merge')
    async with sessions() as db:
        row = await db.get(DocumentModel, 'doc')
        assert row.raw_text.count(extra.raw_text) == 1
        assert short.raw_text in row.raw_text
    with pytest.raises(RuntimeError):
        async with sessions() as db:
            await ingest(db).execute(short)
            raise RuntimeError('rollback after writes')
    async with sessions() as db:
        assert extra.raw_text in (await db.get(DocumentModel, 'doc')).raw_text


@pytest.mark.asyncio
async def test_eval_snapshot_detects_published_content_changes(database):
    from src.infrastructure.eval.provenance import knowledge_snapshot
    sessions, product = database
    before = await knowledge_snapshot(sessions)
    source = await product.save_source(data(), 'editor')
    assert (await knowledge_snapshot(sessions))['sha256'] == before['sha256']
    await product.publish(source['id'], 1, 'admin', Embedder())
    after = await knowledge_snapshot(sessions)
    assert after['sha256'] != before['sha256']
    assert after['documents'][0]['published_revision'] == 1
    assert 'raw_text' not in after['documents'][0]


@pytest.mark.asyncio
async def test_relaxed_fts_finds_long_question_without_single_word_false_positive(database):
    sessions, _ = database
    async with sessions() as db:
        db.add(DocumentModel(id='natural', source_url='https://example.invalid/natural',
            doc_type='plain_text', raw_text='Учебная выплата оформляется в офисе.'))
        await db.flush()
        db.add(ChunkModel(id='natural-c', document_id='natural', position=0,
            chunking_strategy='manual', text='Учебная выплата оформляется в офисе.'))
    async with sessions() as db:
        repo = PostgresFullTextRepository(db)
        assert (await repo.search('Хочу получить учебную выплату', 10))[0].document_id == 'natural'
        assert await repo.search('Учебная экспедиция на Марс', 10) == []


@pytest.mark.asyncio
async def test_relaxed_fts_respects_expiry_and_withdrawal(database):
    from src.infrastructure.storage.postgres.product_models import SourceVersion
    sessions, product = database
    source = await product.save_source(data(content='Учебная выплата предоставляется первому курсу.'), 'editor')
    await product.publish(source['id'], 1, 'admin', Embedder())
    async with sessions() as db:
        assert await PostgresFullTextRepository(db).search('Хочу получить учебную выплату', 10)
        row = await db.get(SourceVersion, (source['id'], 1))
        row.expires_at = utcnow() - timedelta(days=1)
    async with sessions() as db:
        assert await PostgresFullTextRepository(db).search('Хочу получить учебную выплату', 10) == []
    await product.withdraw(source['id'], 1, 'admin')
    async with sessions() as db:
        assert await PostgresFullTextRepository(db).search('Хочу получить учебную выплату', 10) == []


@pytest.mark.asyncio
async def test_context_expansion_includes_short_parent_and_still_hides_withdrawn_source(database):
    sessions, product = database
    source = await product.save_source(data(content='Размеры стипендий. СПО — 832. Высшее образование — 2296.'), 'editor')
    await product.publish(source['id'], 1, 'admin', Embedder())
    async with sessions() as db:
        repo = PostgresFullTextRepository(db)
        hits = await repo.search('СПО', 10)
        context = await repo.expand_context(hits)
        assert '2296' in context[0].text
        assert context[0].source_revision == 1
    await product.withdraw(source['id'], 1, 'admin')
    async with sessions() as db:
        assert await PostgresFullTextRepository(db).expand_context(hits) == []
