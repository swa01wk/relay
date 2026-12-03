"""Operator endpoints: session inspector and the approvals/saves audit trail.

Off (404) unless ``RELAY_ADMIN_TOKEN`` is set. The API takes the token as
``Authorization: Bearer <token>`` — never in the URL — and the inspector page (``GET /admin``)
asks for it and keeps it in the browser tab only.
"""

from __future__ import annotations

from fastapi import APIRouter, Header, Query
from fastapi.responses import HTMLResponse

from relay_gateway.core.container import admin_service
from relay_gateway.views.inspector_page import INSPECTOR_HTML

router = APIRouter(prefix="/admin", tags=["admin"])


@router.get("", response_class=HTMLResponse, include_in_schema=False)
async def inspector() -> HTMLResponse:
    admin_service.require_enabled()
    return HTMLResponse(INSPECTOR_HTML, headers={"Cache-Control": "no-store", "X-Frame-Options": "DENY"})


@router.get("/overview")
async def overview(range: str = Query(default="24h"), authorization: str | None = Header(default=None)) -> dict:
    admin_service.authorize(authorization)
    return await admin_service.overview(range_key=range)


@router.get("/sessions")
async def list_sessions(
    limit: int = Query(default=25, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    range: str = Query(default="30d"),
    q: str | None = Query(default=None, max_length=200),
    agent: str | None = Query(default=None, max_length=200),
    state: str | None = Query(default=None, pattern="^(live|ended|errors)$"),
    authorization: str | None = Header(default=None),
) -> dict:
    admin_service.authorize(authorization)
    return await admin_service.list_sessions(limit=limit, offset=offset, range_key=range, q=q, agent=agent, state=state)


@router.get("/sessions/{session_id}")
async def session_timeline(session_id: str, authorization: str | None = Header(default=None)) -> dict:
    admin_service.authorize(authorization)
    return await admin_service.session_detail(session_id)


@router.get("/audit")
async def audit_trail(
    limit: int = Query(default=25, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session_id: str | None = None,
    authorization: str | None = Header(default=None),
) -> dict:
    admin_service.authorize(authorization)
    return await admin_service.audit_trail(limit=limit, offset=offset, session_id=session_id)
