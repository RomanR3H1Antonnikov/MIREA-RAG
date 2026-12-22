import asyncio
import secrets

KEYS = {role: secrets.token_urlsafe(32) for role in ("admin", "editor")}
from contextlib import asynccontextmanager

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from sqlalchemy.pool import NullPool

from src.infrastructure.storage.postgres.models import Base
from src.infrastructure.storage.postgres import product_models  # noqa: F401
from src.infrastructure.storage.postgres.product_repository import ProductRepository
from src.presentation.web_api.app import create_app
from src.presentation.web_api.settings import WebSettings


@pytest.fixture
def product_app(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'product.db'}", poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    names = ("knowledge_sources", "knowledge_versions", "browser_sessions", "support_tickets", "interactions", "audit_events")

    async def init():
        async with engine.begin() as conn:
            await conn.run_sync(lambda sync: Base.metadata.create_all(sync, tables=[Base.metadata.tables[n] for n in names]))
    asyncio.run(init())

    @asynccontextmanager
    async def sessions():
        async with factory() as db, db.begin():
            yield db

    settings = WebSettings(_env_file=None, mode="offline", secure_cookies=False, rate_per_minute=120,
        admin_token=SecretStr(KEYS["admin"]), editor_token=SecretStr(KEYS["editor"]))
    return create_app(settings, ProductRepository(sessions))


def auth(role="admin"):
    return {"Authorization": f"Bearer {KEYS[role]}"}


def draft(**extra):
    return {"title": "Правила общежития", "url": "https://mirea.ru/hostel", "topic": "Общежитие",
            "content": "Проверенный текст правил общежития для тестирования жизненного цикла.", **extra}


def test_consent_is_server_side_default_off_persistent_and_revocable(product_app):
    with TestClient(product_app) as client:
        assert client.post('/api/session').json()['academic'] is False
        assert client.put('/api/consent', json={'academic': True}).json()['academic'] is True
        assert client.post('/api/session').json()['academic'] is True
        assert client.put('/api/consent', json={'academic': False}).json()['academic'] is False
        assert client.post('/api/session').json()['academic'] is False
        cookie = client.cookies.get('neuroguide_session')
        assert len(cookie) >= 40


def test_tickets_are_real_and_isolated_between_browsers(product_app):
    with TestClient(product_app) as first, TestClient(product_app) as other:
        first.post('/api/session'); other.post('/api/session')
        ticket = first.post('/api/tickets', json={'question': 'Как получить справку?'}).json()
        assert ticket['id'].startswith('NG-')
        assert len(first.get('/api/tickets').json()) == 1
        assert other.get('/api/tickets').json() == []
        updated = first.put('/api/admin/tickets/' + ticket['id'], headers=auth('editor'),
            json={'status': 'closed', 'assignee': 'Редактор', 'response': 'Обратитесь в учебный офис.'})
        assert updated.status_code == 200
        assert first.get('/api/tickets').json()[0]['response'] == 'Обратитесь в учебный офис.'


def test_editor_can_draft_restore_but_not_publish(product_app):
    with TestClient(product_app) as client:
        assert client.get('/api/admin/sources').status_code == 401
        saved = client.post('/api/admin/sources', headers=auth('editor'), json=draft())
        assert saved.status_code == 201
        row = saved.json(); source_id = row['id']
        assert row['published_revision'] is None
        changed = client.put('/api/admin/sources/' + source_id, headers=auth('editor'),
            json=draft(revision=1, content='Новая редакция проверенных правил для тестирования.'))
        assert changed.json()['revision'] == 2
        assert client.put('/api/admin/sources/' + source_id, headers=auth(), json=draft(revision=1)).status_code == 409
        assert client.post(f'/api/admin/sources/{source_id}/publish', headers=auth('editor'), json={'revision': 2}).status_code == 403
        restored = client.post(f'/api/admin/sources/{source_id}/restore', headers=auth('editor'), json={'version': 1, 'revision': 2})
        assert restored.json()['draft'] == draft()['content']
        assert restored.json()['revision'] == 3
        assert len(client.get(f'/api/admin/sources/{source_id}', headers=auth()).json()['versions']) == 3
        assert len(client.get('/api/admin/events', headers=auth()).json()) == 3


def test_csrf_validation_body_limits_and_security_headers(product_app):
    with TestClient(product_app) as client:
        assert client.post('/api/session', headers={'Origin': 'https://evil.test'}).status_code == 403
        client.post('/api/session')
        for question in ['', ' ', 'x' * 4001]:
            assert client.post('/api/ask', json={'question': question}).status_code == 422
        assert client.post('/api/ask', content=b'x' * (1024 * 1024 + 1)).status_code == 413
        page = client.get('/')
        assert 'НейроГид' in page.text
        assert "script-src 'self'" in page.headers['Content-Security-Policy']
        assert client.post('/api/admin/sources', headers=auth(), json=draft(url='javascript:alert(1)')).status_code == 422


def test_rate_limit_and_no_default_admin_access(product_app):
    with TestClient(product_app) as client:
        product_app.state.limiter.limit = 1
        assert client.post('/api/session').status_code == 200
        assert client.post('/api/session').status_code == 429
    product_app.state.settings.admin_token = SecretStr('')
    product_app.state.settings.editor_token = SecretStr('')
    product_app.state.limiter.buckets.clear()
    with TestClient(product_app) as client:
        assert client.get('/api/admin/sources', headers=auth()).status_code == 401


def test_context_never_sent_without_consent():
    from src.presentation.web_api.router import context_for
    from src.presentation.web_api.schemas import AskRequest
    body = AskRequest(question='Какие стипендии?', user_context={'course': 1, 'faculty': 'ИИТ'})
    assert context_for(body, {'academic': False}) is None
    assert context_for(body, {'academic': True}).course == 1
