from aiogram import Router, F
from aiogram.filters import CommandStart
from aiogram.types import (
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
)

from src.application.use_cases import AnswerQuestionUseCase
from src.domain.entities import Query
from src.domain.ports import EmbedderPort, LLMPort
from src.infrastructure.storage.postgres.fulltext_repository import PostgresFullTextRepository
from src.infrastructure.storage.postgres.session import get_session
from src.infrastructure.storage.postgres.vector_repository import PostgresVectorRepository
import asyncio
from io import BytesIO
import time
from src.application.document_analysis import analyze_document
from src.infrastructure.documents.extraction import MAX_FILE_BYTES, SUPPORTED, FileRejected
from src.infrastructure.documents.reader import read_file
from src.infrastructure.llm.runtime import RuntimeSettings
from pathlib import PurePosixPath

router = Router()

_EXAMPLE_QUESTIONS = [
    "Как перевестись на другую специальность?",
    "Какие документы нужны для академического отпуска?",
    "Как оформить социальную стипендию?",
    "Что делать при задолженности по предмету?",
]

_START_TEXT = """👋 Привет! Я RAG-помощник МИРЭА.

Задавай вопросы о поступлении, учёбе, документах и правилах вуза — отвечаю на основе официальных документов МИРЭА.

<b>Что умею:</b>
• Объяснять правила и регламенты вуза
• Помогать с вопросами про учёбу и документооборот
• Искать нужную информацию в официальных источниках
• Читать PDF с текстом, DOCX, EML и TXT: объяснять содержание и отмечать подозрительные признаки

<b>Что не умею:</b>
• Получать данные из твоего личного кабинета
• Отвечать за актуальность информации (уточняй в деканате)

Просто напиши свой вопрос ⬇️"""

_document_capacity = asyncio.Semaphore(2)
_document_requests = {}


class _LimitedBuffer(BytesIO):
    def write(self, value):
        if self.tell() + len(value) > MAX_FILE_BYTES:
            raise FileRejected('file_too_large', 'Максимальный размер файла — 2 МБ.')
        return super().write(value)


def _document_report(result):
    levels = {'high': 'Обнаружены опасные признаки', 'attention': 'Есть признаки для проверки',
              'no_obvious_indicators': 'Явных подозрительных признаков не обнаружено'}
    lines = [levels[result['checks']['level']], result['checks']['authenticity_note'], '',
        'О чём документ:', result['explanation']['summary'], '', 'Что можно сделать:']
    lines.extend(f"{i}. {a['text']}" for i, a in enumerate(result['explanation']['actions'], 1))
    for finding in result['checks']['findings']:
        lines.append('\nПризнак: ' + finding['message'])
    if result['checks']['dates_in_text']:
        lines.append('\nДаты в тексте (не обязательно сроки действий): ' + ', '.join(result['checks']['dates_in_text']))
    if result['explanation']['reply_draft']:
        lines.extend(['', 'Черновик уточнения для проверенного канала (ничего не отправлено):', result['explanation']['reply_draft']])
    for source in result['sources'][:3]:
        lines.append('\nКонтекст базы: ' + source['url'] + (' (не проверен редактором)' if not source['reviewed_at'] else ''))
    lines.extend(['', *result['warnings']])
    return '\n'.join(lines)


def _examples_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text=q)] for q in _EXAMPLE_QUESTIONS],
        resize_keyboard=True,
        one_time_keyboard=True,
        input_field_placeholder="Введите вопрос...",
    )


@router.message(CommandStart())
async def handle_start(message: Message) -> None:
    await message.answer(
        _START_TEXT,
        parse_mode="HTML",
        reply_markup=_examples_keyboard(),
    )


@router.message(F.document)
async def handle_document(message: Message, embedder: EmbedderPort | None, llm: LLMPort | None):
    item = message.document
    name = item.file_name or ''
    suffix = PurePosixPath(name.replace('\\', '/')).suffix.lower()
    if suffix not in SUPPORTED:
        await message.answer('Пришлите PDF с текстом, DOCX, EML или TXT. Изображения и сканы пока не распознаются.')
        return
    if item.file_size and item.file_size > MAX_FILE_BYTES:
        await message.answer('Максимальный размер файла — 2 МБ.')
        return
    user_id = message.from_user.id if message.from_user else message.chat.id
    now = time.monotonic()
    if now - _document_requests.get(user_id, -100) < 10:
        await message.answer('Подождите немного перед следующим документом.')
        return
    if len(_document_requests) >= 1000:
        _document_requests.pop(next(iter(_document_requests)))
    _document_requests[user_id] = now
    try:
        await asyncio.wait_for(_document_capacity.acquire(), timeout=.05)
    except TimeoutError:
        await message.answer('Сейчас обрабатываются другие документы. Попробуйте чуть позже.')
        return
    try:
        async with asyncio.timeout(45):
            buffer = _LimitedBuffer()
            try:
                await message.bot.download(item, destination=buffer)
                document = await read_file(name, buffer.getvalue())
            finally:
                buffer.close()
            settings = RuntimeSettings()
            # Telegram has no file-specific opt-in flow: external LLM use is off for uploads.
            async def retrieve(query, may_use_llm):
                async with get_session() as fts, get_session() as vector:
                    use_case = AnswerQuestionUseCase(PostgresVectorRepository(vector), PostgresFullTextRepository(fts),
                        embedder if may_use_llm else None, llm if may_use_llm else None)
                    return await use_case._retrieve(Query(query))
            result = await analyze_document(document, message.caption or 'Что это значит и что делать?',
                llm=llm, mode=settings.mode, allow_external=False, retrieve=retrieve)
            report = _document_report(result)
        for offset in range(0, len(report), 3500):
            await message.answer(report[offset:offset + 3500], parse_mode=None)
    except FileRejected as exc:
        await message.answer(str(exc), parse_mode=None)
    except TimeoutError:
        await message.answer('Чтение заняло слишком долго. Попробуйте отдельные страницы или TXT.')
    except Exception:
        await message.answer('Не удалось обработать документ. Попробуйте позже или вставьте небольшой фрагмент на сайте.')
    finally:
        _document_capacity.release()


@router.message(F.photo)
async def handle_scan(message: Message):
    await message.answer('Распознавание фотографий пока не подключено. Пришлите PDF с текстовым слоем, DOCX, EML, TXT или вставьте распознанный текст на сайте.')


@router.message()
async def handle_question(message: Message, embedder: EmbedderPort, llm: LLMPort | None) -> None:
    if not message.text:
        return

    # Отдельная сессия на каждый репозиторий, а не одна общая: retrieve()
    # внутри AnswerQuestionUseCase запускает FTS- и векторный поиск
    # параллельно (asyncio.gather) — одна AsyncSession не рассчитана на
    # конкурентное использование и падает с IllegalStateChangeError, если
    # её отдать в оба репозитория сразу. Плюс свежая сессия на каждое
    # сообщение бота: AsyncSession не рассчитан и на конкурентность между
    # разными апдейтами. embedder/llm — одни и те же на всё время жизни
    # бота, передаются через workflow_data (см. bot.py).
    async with get_session() as fts_session, get_session() as vector_session:
        answer_question = AnswerQuestionUseCase(
            fulltext_store=PostgresFullTextRepository(fts_session),
            vector_store=PostgresVectorRepository(vector_session),
            embedder=embedder,
            llm=llm,
        )
        answer = await answer_question.execute(Query(text=message.text))

    await message.answer(answer.text, reply_markup=ReplyKeyboardRemove())
