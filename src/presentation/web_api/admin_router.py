import asyncio
from fastapi import APIRouter, Depends, Request, Query
from src.presentation.web_api.schemas import RevisionInput, RestoreInput, SourceInput, TicketUpdate
from src.presentation.web_api.security import capacity, require_admin, require_editor

admin_router = APIRouter(prefix="/admin")


@admin_router.get("/sources")
async def sources(request: Request, offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100), actor=Depends(require_editor)):
    return await request.app.state.product.sources(offset, limit)


@admin_router.get("/sources/{source_id}")
async def source(request: Request, source_id: str, actor=Depends(require_editor)):
    return await request.app.state.product.source(source_id)


@admin_router.post("/sources", status_code=201)
async def add_source(request: Request, body: SourceInput, actor=Depends(require_editor)):
    return await request.app.state.product.save_source(body.model_dump(), actor)


@admin_router.put("/sources/{source_id}")
async def edit_source(request: Request, source_id: str, body: SourceInput, actor=Depends(require_editor)):
    return await request.app.state.product.save_source(body.model_dump(), actor, source_id)


@admin_router.post("/sources/{source_id}/publish")
async def publish(request: Request, source_id: str, body: RevisionInput, actor=Depends(require_admin)):
    async with capacity(request), asyncio.timeout(120):
        return await request.app.state.product.publish(source_id, body.revision, actor, request.app.state.embedder)


@admin_router.post("/sources/{source_id}/restore")
async def restore(request: Request, source_id: str, body: RestoreInput, actor=Depends(require_editor)):
    return await request.app.state.product.restore(source_id, body.version, body.revision, actor)


@admin_router.post("/sources/{source_id}/withdraw")
async def withdraw(request: Request, source_id: str, body: RevisionInput, actor=Depends(require_admin)):
    return await request.app.state.product.withdraw(source_id, body.revision, actor)


@admin_router.get("/tickets")
async def tickets(request: Request, actor=Depends(require_editor)):
    return await request.app.state.product.tickets()


@admin_router.put("/tickets/{ticket_id}")
async def update_ticket(request: Request, ticket_id: str, body: TicketUpdate, actor=Depends(require_editor)):
    return await request.app.state.product.update_ticket(ticket_id, body.model_dump(), actor)


@admin_router.get("/analytics")
async def analytics(request: Request, actor=Depends(require_editor)):
    return await request.app.state.product.analytics()


@admin_router.get("/events")
async def audit_events(request: Request, actor=Depends(require_admin)):
    return await request.app.state.product.events()


@admin_router.post("/purge")
async def purge(request: Request, actor=Depends(require_admin)):
    await request.app.state.product.purge()
    return {"purged": True}
