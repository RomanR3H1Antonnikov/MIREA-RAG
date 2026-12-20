import asyncio
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock
from fastapi.testclient import TestClient
from src.domain.entities import Chunk
from src.presentation.web_api.app import create_app
from src.presentation.web_api.settings import WebSettings
from src.presentation.web_api import router


def app():
    product = AsyncMock()
    product.consent.return_value = {'academic': False}
    application = create_app(WebSettings(_env_file=None, mode='offline', secure_cookies=False), product)
    return application


@asynccontextmanager
async def fake_sessions():
    yield object()


def test_retrieval_failure_closes_stream_with_replacement_and_done(monkeypatch):
    monkeypatch.setattr(router, 'get_session', fake_sessions)
    monkeypatch.setattr(router.AnswerQuestionUseCase, '_retrieve', AsyncMock(side_effect=RuntimeError('private error')))
    with TestClient(app()) as client:
        client.app.state.llm = AsyncMock()
        response = client.post('/api/ask/stream', json={'question': 'общежитие'})
        assert response.status_code == 200
        assert '"done": true' in response.text
        assert 'private error' not in response.text
        assert '"replace"' in response.text


def test_partial_stream_failure_replaces_instead_of_appending_fallback(monkeypatch):
    monkeypatch.setattr(router, 'get_session', fake_sessions)
    chunk = Chunk('c', 'd', 'Общежитие', 0, 'recursive', source_url='https://mirea.ru')
    monkeypatch.setattr(router.AnswerQuestionUseCase, '_retrieve', AsyncMock(return_value=[chunk]))
    class LLM:
        async def stream(self, prompt):
            yield 'Неполный ответ'
            raise RuntimeError('provider secret')
        async def aclose(self):
            pass
    application = app()
    with TestClient(application) as client:
        application.state.llm = LLM()
        result = client.post('/api/ask/stream', json={'question': 'общежитие'}).text
        assert 'Неполный ответ' in result
        assert '"replace"' in result and '"done": true' in result
        assert 'provider secret' not in result


def test_request_deadline_terminates_retrieval(monkeypatch):
    monkeypatch.setattr(router, 'get_session', fake_sessions)
    async def stalled(self, query):
        await asyncio.sleep(10)
    monkeypatch.setattr(router.AnswerQuestionUseCase, '_retrieve', stalled)
    application = app(); application.state.settings.request_timeout = .02
    with TestClient(application) as client:
        application.state.llm = AsyncMock()
        result = client.post('/api/ask/stream', json={'question': 'общежитие'}).text
        assert '"done": true' in result and '"error": true' in result
        assert application.state.capacity._value == application.state.settings.max_concurrent
