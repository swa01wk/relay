"""Operator views: dashboard overview, sessions (paginated), one session in full, and the approvals/saves audit trail.

Off unless ``RELAY_ADMIN_TOKEN`` is set; every data call needs that token.
"""

from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any

from relay_gateway.core.errors import BadRequest, Disabled, NotFound
from relay_gateway.core.security import require_bearer
from relay_gateway.repositories.event_repository import EventRepository
from relay_gateway.repositories.session_repository import SessionRepository
from relay_runtime import admin_insights
from relay_runtime.session_audit import AUDIT_EVENT_TYPES, build_audit_trail
from relay_runtime.session_timeline import build_session_timeline


# Most events one dashboard query reads; the response says when this cut it short.
_EVENT_CAP = 50_000


class AdminService:
    def __init__(self, sessions: SessionRepository, events: EventRepository) -> None:
        self._sessions = sessions
        self._events = events

    def require_enabled(self) -> str:
        token = os.environ.get("RELAY_ADMIN_TOKEN", "").strip()
        if not token:
            raise Disabled("admin endpoints are disabled")
        return token

    def authorize(self, authorization: str | None) -> None:
        require_bearer(authorization, self.require_enabled(), detail="invalid admin token")

    async def _window(self, range_key: str) -> tuple[list[Any], bool]:
        """Events the dashboard reads for ``range_key`` (newest first) and whether the cap cut them off."""
        if range_key not in admin_insights.RANGES:
            raise BadRequest(f"range must be one of {', '.join(admin_insights.RANGES)}")
        since = admin_insights.window_start(range_key, datetime.now(timezone.utc))
        events = await self._events.newest_of_types(
            admin_insights.INSIGHT_EVENT_TYPES, limit=_EVENT_CAP, since=since
        )
        return events, len(events) >= _EVENT_CAP

    async def overview(self, *, range_key: str) -> dict[str, Any]:
        events, truncated = await self._window(range_key)
        data = admin_insights.overview(events, range_key=range_key, now=datetime.now(timezone.utc))
        data["live_sessions"] = self._sessions.count()
        data["truncated"] = truncated
        return data

    async def list_sessions(
        self,
        *,
        limit: int,
        offset: int = 0,
        range_key: str = "30d",
        q: str | None = None,
        agent: str | None = None,
        state: str | None = None,
    ) -> dict[str, Any]:
        events, truncated = await self._window(range_key)
        rows = admin_insights.session_rows(events)
        agents = sorted({r["agent_id"] for r in rows if r["agent_id"]})
        live = {r["session_id"] for r in rows if self._sessions.is_live(r["session_id"])}
        rows = admin_insights.filter_rows(rows, q=q, agent=agent, state=state, live=live)
        page = admin_insights.paginate(rows, limit=limit, offset=offset)
        for row in page:
            row["live"] = row["session_id"] in live
        return {"sessions": page, "total": len(rows), "limit": limit, "offset": offset, "agents": agents, "truncated": truncated}

    async def session_detail(self, session_id: str) -> dict[str, Any]:
        events = await self._events.for_session(session_id)
        if not events:
            raise NotFound("session not found")
        timeline = build_session_timeline(events)
        timeline["audit"] = build_audit_trail(events)
        session = admin_insights.session_rows(events)[0]
        session["live"] = self._sessions.is_live(session_id)
        timeline["session"] = session
        timeline["flow"] = admin_insights.data_flow(events)
        timeline["turn_usage"] = admin_insights.per_turn_usage(events)
        return timeline

    async def audit_trail(
        self, *, limit: int, offset: int = 0, session_id: str | None = None
    ) -> dict[str, Any]:
        """Approvals and saves across sessions, newest first, one page at a time."""
        # An entry spans up to three events (request, decision, commit result).
        events = await self._events.newest_of_types(AUDIT_EVENT_TYPES, limit=_EVENT_CAP, session_id=session_id)
        entries = build_audit_trail(events, limit=offset + limit + 1)
        return {"entries": entries[offset : offset + limit], "has_more": len(entries) > offset + limit, "offset": offset, "limit": limit}
