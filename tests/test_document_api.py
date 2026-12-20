import base64
from unittest.mock import AsyncMock
from fastapi.testclient import TestClient
from tests.test_web_product import product_app, auth
from src.presentation.web_api import document_router


def test_pasted_phishing_analysis_does_not_publish_or_store_file_text(product_app, monkeypatch):
    monkeypatch.setattr(document_router.AnswerQuestionUseCase, '_retrieve', AsyncMock(return_value=[]))
    with TestClient(product_app) as client:
        client.post('/api/session')
        text = 'Срочно пришлите код из СМС на сайте https://mirea.ru.evil.example'
        response = client.post('/api/documents/analyze', json={'text': text})
        assert response.status_code == 200
        data = response.json()
        assert data['checks']['level'] == 'high'
        assert data['checks']['authenticity'] == 'not_verified'
        assert data['engine'] == 'rules_only'
        assert client.get('/api/admin/sources', headers=auth()).json() == []
        assert client.get('/api/tickets').json() == []
        assert client.get('/api/admin/analytics', headers=auth()).json()['outcomes']['document_rules_only'] == 1


def test_file_api_accepts_real_bytes_and_requires_session(product_app, monkeypatch):
    monkeypatch.setattr(document_router.AnswerQuestionUseCase, '_retrieve', AsyncMock(return_value=[]))
    payload = {'filename': 'notice.txt', 'content_base64': base64.b64encode('Приказ о предоставлении документов до 10 декабря.'.encode()).decode()}
    with TestClient(product_app) as client:
        assert client.post('/api/documents/analyze', json=payload).status_code == 401
        client.post('/api/session')
        response = client.post('/api/documents/analyze', json=payload)
        assert response.status_code == 200
        assert response.json()['document']['filename'] == 'notice.txt'


def test_upload_errors_are_clear_and_never_echo_file_contents(product_app):
    with TestClient(product_app) as client:
        client.post('/api/session')
        both = client.post('/api/documents/analyze', json={'text': 'private file content', 'filename': 'x.txt', 'content_base64': 'AA=='})
        assert both.status_code == 422
        assert 'private file content' not in both.text
        invalid = client.post('/api/documents/analyze', json={'filename': 'x.txt', 'content_base64': 'bad^base64'})
        assert invalid.status_code == 422
        unsupported = client.post('/api/documents/analyze', json={'filename': 'run.exe', 'content_base64': base64.b64encode(b'MZtest file').decode()})
        assert unsupported.status_code == 422
        assert unsupported.json()['detail']['code'] == 'unsupported'


def test_profile_not_sent_to_model_without_saved_consent(product_app, monkeypatch):
    monkeypatch.setattr(document_router.AnswerQuestionUseCase, '_retrieve', AsyncMock(return_value=[]))
    llm = AsyncMock(); llm.generate.return_value = '{"summary":"Нужно уточнить документы.","actions":[],"claims":[],"reply_draft":null}'
    with TestClient(product_app) as client:
        product_app.state.llm = llm
        client.post('/api/session')
        body = {'text': 'Приказ о предоставлении документов в учебный офис.', 'user_context': {'course': 1, 'faculty': 'ИИТ'}}
        client.post('/api/documents/analyze', json=body)
        assert '"profile": null' in llm.generate.call_args.args[0]
        client.put('/api/consent', json={'academic': True})
        client.post('/api/documents/analyze', json=body)
        assert '"faculty": "ИИТ"' in llm.generate.call_args.args[0]
