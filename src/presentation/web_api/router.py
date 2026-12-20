from __future__ import annotations
import asyncio
import json
import logging
import secrets
import time
from uuid import uuid4
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.responses import StreamingResponse
from src.application.use_cases import AnswerQuestionUseCase, NO_ANSWER_FOUND_TEXT
from src.application.source_citations import evidence_excerpt
from src.domain.entities import Query, UserContext
from src.infrastructure.llm.prompt_templates import INSUFFICIENT_DATA_MARKER, build_prompt
from src.infrastructure.storage.postgres.fulltext_repository import PostgresFullTextRepository
from src.infrastructure.storage.postgres.session import get_session
from src.infrastructure.storage.postgres.vector_repository import PostgresVectorRepository
from src.presentation.web_api.schemas import AskRequest, AskResponse, ConsentInput, FeedbackInput, TicketInput
from src.presentation.web_api.security import COOKIE, capacity

api_router = APIRouter()
log = logging.getLogger(__name__)


async def browser_session(request: Request):
    token = request.cookies.get(COOKIE)
    consent = await request.app.state.product.consent(token)
    if consent is None:
        raise HTTPException(401, "Обновите страницу, чтобы создать сессию")
    return token, consent


def context_for(body, consent):
    if consent["academic"] and body.user_context:
        return UserContext(course=body.user_context.course, faculty=body.user_context.faculty)
    return None


def citations(chunks):
    found = {}
    for chunk in chunks:
        if chunk.source_url.startswith(("https://", "http://")):
            found.setdefault(chunk.document_id, {"id": chunk.document_id,
                "url": chunk.source_url, "title": chunk.source_title or chunk.source_url,
                "excerpt": evidence_excerpt(chunk.text), "revision": chunk.source_revision,
                "reviewed_at": chunk.reviewed_at, "expires_at": chunk.expires_at})
    return list(found.values())


async def record(request, token, request_id, outcome, started, sources):
    try:
        async with asyncio.timeout(2):
            await request.app.state.product.interaction(token, request_id, outcome,
                int((time.monotonic() - started) * 1000), [{"id": s["id"], "revision": s.get("revision")} for s in sources])
    except Exception:
        log.warning("interaction_record_failed request_id=%s", request_id)


@api_router.post("/session")
async def session(request: Request, response: Response):
    token = request.cookies.get(COOKIE)
    consent = await request.app.state.product.consent(token)
    if consent is None:
        token = secrets.token_urlsafe(32)
        await request.app.state.product.new_session(token)
        consent = {"academic": False}
        response.set_cookie(COOKIE, token, httponly=True, secure=request.app.state.settings.secure_cookies,
            samesite="strict", max_age=request.app.state.settings.retention_days * 86400)
    return {**consent, "mode": request.app.state.settings.mode}


@api_router.put("/consent")
async def consent(request: Request, body: ConsentInput, identity=Depends(browser_session)):
    return await request.app.state.product.set_consent(identity[0], body.academic)


@api_router.post("/tickets", status_code=201)
async def create_ticket(request: Request, body: TicketInput, identity=Depends(browser_session)):
    return await request.app.state.product.ticket(identity[0], body.question)


@api_router.get("/tickets")
async def my_tickets(request: Request, identity=Depends(browser_session)):
    return await request.app.state.product.tickets(identity[0])


@api_router.post("/feedback")
async def feedback(request: Request, body: FeedbackInput, identity=Depends(browser_session)):
    return await request.app.state.product.feedback(identity[0], body.request_id, body.helpful)


@api_router.post("/ask", response_model=AskResponse)
async def ask(request: Request, body: AskRequest, identity=Depends(browser_session)):
    request_id, started, sources, outcome = uuid4().hex, time.monotonic(), [], "error"
    async with capacity(request):
        try:
            async with asyncio.timeout(request.app.state.settings.request_timeout):
                if request.app.state.llm is None:
                    outcome = "fallback"
                    return AskResponse(answer="Генерация не настроена. Можно создать обращение сотруднику.",
                        needs_human_fallback=True, request_id=request_id)
                async with get_session() as fts, get_session() as vector:
                    answer = await AnswerQuestionUseCase(PostgresVectorRepository(vector), PostgresFullTextRepository(fts),
                        request.app.state.embedder, request.app.state.llm,
                        reranker=request.app.state.llm if request.app.state.settings.mode == 'prototype' and request.app.state.settings.prototype_rerank else None).execute(Query(body.question, context_for(body, identity[1])))
                sources = citations(answer.sources)
                outcome = "fallback" if answer.needs_human_fallback else "answered"
                return AskResponse(answer=answer.text, needs_human_fallback=answer.needs_human_fallback,
                    sources=sources, request_id=request_id, error_code=answer.error)
        except TimeoutError:
            raise HTTPException(504, "Время ожидания истекло. Можно создать обращение.")
        except Exception:
            raise HTTPException(503, "Помощник временно недоступен. Можно создать обращение.")
        finally:
            await record(request, identity[0], request_id, outcome, started, sources)


@api_router.post("/ask/stream")
async def ask_stream(request: Request, body: AskRequest, identity=Depends(browser_session)):
    request_id = uuid4().hex

    async def events():
        started, sources, outcome = time.monotonic(), [], "error"
        def sse(data):
            return "data: " + json.dumps(jsonable_encoder(data), ensure_ascii=False) + "\n\n"
        try:
            async with capacity(request), asyncio.timeout(request.app.state.settings.request_timeout):
                async with get_session() as fts, get_session() as vector:
                    use_case = AnswerQuestionUseCase(PostgresVectorRepository(vector), PostgresFullTextRepository(fts),
                        request.app.state.embedder, request.app.state.llm,
                        reranker=request.app.state.llm if request.app.state.settings.mode == 'prototype' and request.app.state.settings.prototype_rerank else None)
                    query = Query(body.question, context_for(body, identity[1]))
                    chunks = await use_case._retrieve(query) if request.app.state.llm is not None else []
                sources, llm = citations(chunks), request.app.state.llm
                if not chunks or llm is None:
                    outcome = "fallback"
                    yield sse({"replace": NO_ANSWER_FOUND_TEXT})
                else:
                    prompt, full_text = build_prompt(query.text, chunks, query.user_context), ""
                    if hasattr(llm, "stream"):
                        async for token in llm.stream(prompt):
                            if await request.is_disconnected():
                                outcome = "disconnected"
                                return
                            full_text += token
                            if len(full_text) > 20000:
                                raise ValueError("Response limit")
                            yield sse({"token": token})
                    else:
                        full_text = await llm.generate(prompt)
                        yield sse({"token": full_text[:20000]})
                    fallback = not full_text.strip() or INSUFFICIENT_DATA_MARKER in full_text
                    outcome = "fallback" if fallback else "answered"
                    if fallback:
                        yield sse({"replace": NO_ANSWER_FOUND_TEXT})
        except asyncio.CancelledError:
            outcome = "disconnected"
            raise
        except Exception:
            yield sse({"replace": "Помощник временно недоступен. Попробуйте позже или создайте обращение.", "error": True})
        finally:
            await record(request, identity[0], request_id, outcome, started, sources)
        yield sse({"done": True, "needs_human_fallback": outcome != "answered", "sources": sources, "request_id": request_id})

    return StreamingResponse(events(), media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})
