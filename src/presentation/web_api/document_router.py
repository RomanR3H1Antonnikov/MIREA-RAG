import asyncio
import base64
import binascii
import time
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request

from src.application.document_analysis import analyze_document
from src.application.use_cases import AnswerQuestionUseCase
from src.domain.entities import Query
from src.infrastructure.documents.extraction import FileRejected, checked_text
from src.infrastructure.documents.reader import read_file
from src.infrastructure.storage.postgres.fulltext_repository import PostgresFullTextRepository
from src.infrastructure.storage.postgres.vector_repository import PostgresVectorRepository
from src.infrastructure.storage.postgres.session import get_session
from src.presentation.web_api.router import browser_session, context_for, record
from src.presentation.web_api.schemas import DocumentAnalysisRequest
from src.presentation.web_api.security import capacity

document_router = APIRouter(prefix='/documents')


@document_router.post('/analyze')
async def analyze(request: Request, body: DocumentAnalysisRequest, identity=Depends(browser_session)):
    request_id, started = uuid4().hex, time.monotonic()
    outcome, sources = 'document_error', []
    async with capacity(request):
        try:
            async with asyncio.timeout(request.app.state.settings.request_timeout):
                if body.content_base64 is not None:
                    try: data = base64.b64decode(body.content_base64, validate=True)
                    except (binascii.Error, ValueError):
                        raise HTTPException(422, 'Некорректное содержимое файла')
                    document = await read_file(body.filename, data)
                else:
                    document = {'filename': 'Вставленный текст', 'format': 'text', 'pages': None,
                                'subject': '', 'sender': '', 'text': checked_text(body.text), 'links': [], 'warnings': []}

                async def retrieve(query, may_use_llm):
                    async with get_session() as fts, get_session() as vector:
                        use_case = AnswerQuestionUseCase(PostgresVectorRepository(vector), PostgresFullTextRepository(fts),
                            request.app.state.embedder if may_use_llm else None,
                            request.app.state.llm if may_use_llm else None,
                            reranker=request.app.state.llm if may_use_llm and request.app.state.settings.mode == 'prototype' and request.app.state.settings.prototype_rerank else None)
                        return await use_case._retrieve(Query(query))

                result = await analyze_document(document, body.question, llm=request.app.state.llm,
                    profile=context_for(body, identity[1]), mode=request.app.state.settings.mode,
                    allow_external=body.allow_external, retrieve=retrieve)
                sources = result['sources']
                outcome = 'document_' + result['engine']
                return {**result, 'request_id': request_id}
        except FileRejected as exc:
            raise HTTPException(422, {'code': exc.code, 'message': str(exc)})
        except TimeoutError:
            raise HTTPException(504, 'Разбор занял слишком долго. Попробуйте небольшой фрагмент.')
        finally:
            await record(request, identity[0], request_id, outcome, started, sources)
