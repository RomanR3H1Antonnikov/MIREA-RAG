from types import SimpleNamespace
from unittest.mock import AsyncMock
import pytest

from src.presentation.telegram_bot import handlers


@pytest.mark.asyncio
async def test_telegram_file_is_analyzed_without_external_calls_or_html_execution(monkeypatch):
    text = 'Учебный пример. Срочно пришлите код из СМС для проверки аккаунта.'
    async def download(file, destination): destination.write(text.encode())
    message = SimpleNamespace(document=SimpleNamespace(file_name='test.txt', file_size=len(text.encode())),
        bot=SimpleNamespace(download=download), from_user=SimpleNamespace(id=101010), chat=SimpleNamespace(id=1),
        caption=None, answer=AsyncMock())
    monkeypatch.setattr(handlers.AnswerQuestionUseCase, '_retrieve', AsyncMock(return_value=[]))
    monkeypatch.setattr(handlers, 'RuntimeSettings', lambda: SimpleNamespace(mode='prototype'))
    llm = AsyncMock()
    handlers._document_requests.clear()
    await handlers.handle_document(message, None, llm)
    llm.generate.assert_not_awaited()
    answers = message.answer.call_args_list
    assert any('Подлинность не подтверждена' in c.args[0] for c in answers)
    assert any('Обнаружены опасные признаки' in c.args[0] for c in answers)
    assert all(c.kwargs.get('parse_mode') is None for c in answers)


@pytest.mark.asyncio
async def test_telegram_refuses_oversized_attachment_before_download():
    bot = SimpleNamespace(download=AsyncMock())
    message = SimpleNamespace(document=SimpleNamespace(file_name='big.pdf', file_size=3 * 1024 * 1024), bot=bot, answer=AsyncMock())
    await handlers.handle_document(message, None, None)
    bot.download.assert_not_awaited()
    assert '2 МБ' in message.answer.call_args.args[0]
