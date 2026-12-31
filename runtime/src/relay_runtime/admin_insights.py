"""Operator analytics over the event log: dashboard totals and charts, per-session rows and the
step-by-step data flow of one session.

Everything here is a pure function of stored events, so it works the same on the in-memory and
Postgres stores and honours redaction (it only reads what was kept). Domain-agnostic: tool and UI
action names are shown as they are, never interpreted.
"""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

from relay_protocol import EventType
from relay_sdk import RelayEvent

from relay_runtime.model_usage import MODEL_USAGE_METRIC

# Event types the dashboard needs (a store query filter; keeps the read small).
INSIGHT_EVENT_TYPES = (
    EventType.SESSION_STARTED,
    EventType.SESSION_ENDED,
    EventType.SESSION_ERROR,
    EventType.TURN_STARTED,
    EventType.TOOL_CALL_COMPLETED,
    EventType.TOOL_CALL_FAILED,
    EventType.ACTION_REQUESTED,
    EventType.METRIC,
)

# range -> (window seconds, bucket seconds)
RANGES: dict[str, tuple[int, int]] = {
    "1h": (3600, 300),
    "24h": (86400, 3600),
    "7d": (7 * 86400, 6 * 3600),
    "30d": (30 * 86400, 86400),
}
_TOP = 8
_REDACTED = "[redacted]"


def window_start(range_key: str, now: datetime) -> datetime:
    return now - timedelta(seconds=RANGES[range_key][0])


# ---------------------------------------------------------------------------------- sessions


def _blank_row(session_id: str, project_id: str | None, at: datetime) -> dict[str, Any]:
    return {
        "session_id": session_id,
        "project_id": project_id,
        "agent_id": None,
        "started_at": at,
        "last_event_at": at,
        "event_count": 0,
        "turns": 0,
        "errors": 0,
        "ended": False,
        "tool_calls": 0,
        "tool_failures": 0,
        "ui_actions": 0,
        "model_calls": 0,
        "input_tokens": 0,
        "output_tokens": 0,
        "cached_input_tokens": 0,
        "total_tokens": 0,
        "cost_usd": None,
        "models": [],
        "client": None,
        "end_user": None,
        "end_user_id": None,
    }


def session_rows(events: list[RelayEvent]) -> list[dict[str, Any]]:
    """One row per session (newest activity first) with counts, tokens and who/where from."""
    rows: dict[str, dict[str, Any]] = {}
    for event in events:
        meta, payload = event.metadata, event.payload
        sid = str(meta.session_id)
        row = rows.get(sid) or rows.setdefault(sid, _blank_row(sid, meta.project_id, meta.timestamp))
        row["event_count"] += 1
        row["started_at"] = min(row["started_at"], meta.timestamp)
        row["last_event_at"] = max(row["last_event_at"], meta.timestamp)
        kind = event.type
        if kind == EventType.SESSION_STARTED:
            row["agent_id"] = payload.get("agent_id")
            if isinstance(payload.get("client"), dict):
                row["client"] = payload["client"]
            if isinstance(payload.get("end_user"), dict):
                row["end_user"] = payload["end_user"]
                row["end_user_id"] = payload["end_user"].get("id")
        elif kind == EventType.TURN_STARTED:
            row["turns"] += 1
        elif kind == EventType.SESSION_ERROR:
            row["errors"] += 1
        elif kind == EventType.SESSION_ENDED:
            row["ended"] = True
        elif kind == EventType.TOOL_CALL_COMPLETED:
            row["tool_calls"] += 1
        elif kind == EventType.TOOL_CALL_FAILED:
            row["tool_calls"] += 1
            row["tool_failures"] += 1
        elif kind == EventType.ACTION_REQUESTED:
            row["ui_actions"] += 1
        elif kind == EventType.METRIC and payload.get("name") == MODEL_USAGE_METRIC:
            _add_usage(row, payload.get("details"))
    out = sorted(rows.values(), key=lambda r: r["last_event_at"], reverse=True)
    for row in out:
        row["duration_s"] = round((row["last_event_at"] - row["started_at"]).total_seconds(), 1)
        row["started_at"] = row["started_at"].isoformat()
        row["last_event_at"] = row["last_event_at"].isoformat()
        row["agent_id"] = row["agent_id"] or None
        row["device"] = describe_user_agent((row["client"] or {}).get("user_agent"))
        row["location"] = describe_location(row["client"])
    return out


def _num(details: dict[str, Any], key: str) -> int:
    value = details.get(key)
    return int(value) if isinstance(value, (int, float)) and value > 0 else 0


def _add_usage(row: dict[str, Any], details: Any) -> None:
    if not isinstance(details, dict):
        return
    row["model_calls"] += 1
    for key in ("input_tokens", "output_tokens", "cached_input_tokens", "total_tokens"):
        row[key] += _num(details, key)
    cost = details.get("cost_usd")
    if isinstance(cost, (int, float)):
        row["cost_usd"] = round((row["cost_usd"] or 0.0) + float(cost), 6)
    model = details.get("model")
    if isinstance(model, str) and model not in row["models"]:
        row["models"].append(model)


def filter_rows(
    rows: list[dict[str, Any]],
    *,
    q: str | None = None,
    agent: str | None = None,
    state: str | None = None,
    live: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Search (session id, user, IP, location, origin, agent) and filter by agent / state (live, ended, errors)."""
    needle = (q or "").strip().lower()
    out = []
    for row in rows:
        client = row.get("client") or {}
        if needle:
            hay = " ".join(
                str(v or "")
                for v in (row["session_id"], row["agent_id"], row["end_user_id"], client.get("ip"), client.get("origin"), row.get("location"))
            ).lower()
            if needle not in hay:
                continue
        if agent and row["agent_id"] != agent:
            continue
        if state == "errors" and not row["errors"]:
            continue
        if state == "ended" and not row["ended"]:
            continue
        if state == "live" and row["session_id"] not in (live or set()):
            continue
        out.append(row)
    return out


def paginate(items: list[Any], *, limit: int, offset: int) -> list[Any]:
    return items[offset : offset + limit]


def describe_location(client: dict[str, Any] | None) -> str | None:
    """``Bengaluru, Karnataka, India`` from the location recorded at session start."""
    parts = [(client or {}).get(k) for k in ("city", "region", "country")]
    return ", ".join(dict.fromkeys(str(p) for p in parts if p)) or None


_BROWSERS = (("Edg/", "Edge"), ("OPR/", "Opera"), ("Firefox/", "Firefox"), ("Chrome/", "Chrome"), ("Safari/", "Safari"))
_SYSTEMS = (
    ("Windows", "Windows"), ("Android", "Android"), ("iPhone", "iOS"), ("iPad", "iPadOS"),
    ("Mac OS X", "macOS"), ("CrOS", "ChromeOS"), ("Linux", "Linux"),
)  # fmt: skip


def describe_user_agent(user_agent: str | None) -> str | None:
    """``Chrome on macOS`` from a User-Agent header, or the first product token for non-browsers."""
    if not user_agent:
        return None
    browser = next((name for token, name in _BROWSERS if token in user_agent), None)
    system = next((name for token, name in _SYSTEMS if token in user_agent), None)
    if browser and system:
        return f"{browser} on {system}"
    if browser or system:
        return browser or system
    return re.split(r"[\s/]", user_agent.strip(), maxsplit=1)[0][:40] or None


# ---------------------------------------------------------------------------------- overview


def overview(events: list[RelayEvent], *, range_key: str, now: datetime) -> dict[str, Any]:
    """Totals, a time series and top-N breakdowns for the window ending ``now``."""
    window, bucket = RANGES[range_key]
    start = now - timedelta(seconds=window)
    count = window // bucket
    first = int(start.timestamp()) // bucket * bucket

    def index(at: datetime) -> int | None:
        i = (int(at.timestamp()) - first) // bucket
        return i if 0 <= i < count + 1 else None

    series = [
        {
            "t": datetime.fromtimestamp(first + i * bucket, tz=timezone.utc).isoformat(),
            "sessions": 0, "turns": 0, "errors": 0, "tool_calls": 0, "ui_actions": 0,
            "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0,
        }
        for i in range(count + 1)
    ]  # fmt: skip

    models: dict[str, dict[str, Any]] = defaultdict(lambda: {"calls": 0, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0})
    tools: dict[str, dict[str, int]] = defaultdict(lambda: {"calls": 0, "failures": 0})
    ui_actions: Counter[str] = Counter()
    error_codes: Counter[str] = Counter()
    for event in events:
        if event.metadata.timestamp < start:
            continue
        slot = index(event.metadata.timestamp)
        point = series[slot] if slot is not None else None
        payload, kind = event.payload, event.type
        if kind == EventType.SESSION_STARTED and point:
            point["sessions"] += 1
        elif kind == EventType.TURN_STARTED and point:
            point["turns"] += 1
        elif kind == EventType.SESSION_ERROR:
            error_codes[str(payload.get("code") or "unknown")[:40]] += 1
            if point:
                point["errors"] += 1
        elif kind in (EventType.TOOL_CALL_COMPLETED, EventType.TOOL_CALL_FAILED):
            name = str(payload.get("name") or "unknown")[:60]
            tools[name]["calls"] += 1
            if kind == EventType.TOOL_CALL_FAILED:
                tools[name]["failures"] += 1
            if point:
                point["tool_calls"] += 1
        elif kind == EventType.ACTION_REQUESTED:
            ui_actions[str(payload.get("action") or "unknown")[:60]] += 1
            if point:
                point["ui_actions"] += 1
        elif kind == EventType.METRIC and payload.get("name") == MODEL_USAGE_METRIC:
            details = payload.get("details")
            if not isinstance(details, dict):
                continue
            model = models[str(details.get("model") or "unknown")[:60]]
            model["calls"] += 1
            tokens_in, tokens_out = _num(details, "input_tokens"), _num(details, "output_tokens")
            cost = float(details["cost_usd"]) if isinstance(details.get("cost_usd"), (int, float)) else 0.0
            model["input_tokens"] += tokens_in
            model["output_tokens"] += tokens_out
            model["cost_usd"] += cost
            if point:
                point["input_tokens"] += tokens_in
                point["output_tokens"] += tokens_out
                point["cost_usd"] += cost

    rows = session_rows([e for e in events if e.metadata.timestamp >= start])
    started = [r for r in rows if _parse(r["started_at"]) >= start]
    users = Counter(r["end_user_id"] for r in started if r["end_user_id"])
    ips = Counter((r["client"] or {}).get("ip") for r in started if (r["client"] or {}).get("ip"))
    origins = Counter((r["client"] or {}).get("origin") for r in started if (r["client"] or {}).get("origin"))
    devices = Counter(r["device"] for r in started if r["device"])
    countries = Counter((r["client"] or {}).get("country") for r in started if (r["client"] or {}).get("country"))
    regions = Counter(
        describe_location({k: (r["client"] or {}).get(k) for k in ("region", "country")})
        for r in started
        if (r["client"] or {}).get("region")
    )
    agents = Counter(r["agent_id"] or "unknown" for r in started)
    auth = Counter((r["client"] or {}).get("auth") or "unknown" for r in started)
    user_tokens: dict[str, int] = defaultdict(int)
    for r in started:
        if r["end_user_id"]:
            user_tokens[r["end_user_id"]] += r["total_tokens"]

    input_tokens = sum(m["input_tokens"] for m in models.values())
    output_tokens = sum(m["output_tokens"] for m in models.values())
    cost_total = sum(m["cost_usd"] for m in models.values())
    sessions_total = len(started)
    turns_total = sum(r["turns"] for r in started)
    for point in series:
        point["cost_usd"] = round(point["cost_usd"], 6)

    return {
        "range": range_key,
        "bucket_seconds": bucket,
        "from": start.isoformat(),
        "to": now.isoformat(),
        "totals": {
            "sessions": sessions_total,
            "turns": turns_total,
            "errors": sum(r["errors"] for r in started),
            "tool_calls": sum(t["calls"] for t in tools.values()),
            "tool_failures": sum(t["failures"] for t in tools.values()),
            "ui_actions": sum(ui_actions.values()),
            "model_calls": sum(m["calls"] for m in models.values()),
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "total_tokens": input_tokens + output_tokens,
            "cost_usd": round(cost_total, 6) if cost_total else None,
            "unique_users": len(users),
            "unique_ips": len(ips),
            "turns_per_session": round(turns_total / sessions_total, 1) if sessions_total else 0,
            "error_rate": round(sum(1 for r in started if r["errors"]) / sessions_total, 4) if sessions_total else 0,
        },
        "series": series,
        "breakdowns": {
            "agents": _top(agents),
            "models": [
                {"name": name, **{k: (round(v, 6) if isinstance(v, float) else v) for k, v in m.items()}}
                for name, m in sorted(models.items(), key=lambda kv: -(kv[1]["input_tokens"] + kv[1]["output_tokens"]))[:_TOP]
            ],
            "tools": [
                {"name": name, **t} for name, t in sorted(tools.items(), key=lambda kv: -kv[1]["calls"])[:_TOP]
            ],
            "ui_actions": _top(ui_actions),
            "countries": _top(countries),
            "regions": _top(regions),
            "origins": _top(origins),
            "devices": _top(devices),
            "auth": _top(auth),
            "errors": _top(error_codes),
            "top_users": [
                {"name": uid, "sessions": n, "tokens": user_tokens[uid]} for uid, n in users.most_common(_TOP)
            ],
            "top_ips": _top(ips),
        },
    }


def _top(counter: Counter[Any]) -> list[dict[str, Any]]:
    return [{"name": str(name), "count": n} for name, n in counter.most_common(_TOP)]


def _parse(iso: str) -> datetime:
    return datetime.fromisoformat(iso)


# ---------------------------------------------------------------------------------- data flow

_DETAIL_CAP = 600


def _clip(value: Any) -> str | None:
    if value is None or value == _REDACTED:
        return None
    text = value if isinstance(value, str) else json.dumps(value, default=str, ensure_ascii=False)
    return text if len(text) <= _DETAIL_CAP else text[:_DETAIL_CAP] + "…"


def _surfaces(params: Any) -> list[str]:
    """``kind: title`` for each UI surface a PRESENT_UI action showed."""
    if not isinstance(params, dict) or not isinstance(params.get("surfaces"), list):
        return []
    out = []
    for surface in params["surfaces"]:
        if isinstance(surface, dict):
            kind, title = surface.get("kind"), surface.get("title")
            out.append(f"{kind}: {title}" if title else str(kind))
    return out


def data_flow(events: list[RelayEvent]) -> list[dict[str, Any]]:
    """The session as ordered steps — input, model calls, tool calls, UI actions, state sync,
    approvals, answers, errors — each with its offset from the first event and its duration.

    ``kind`` is one of: session, input, model, tool, ui, state, approval, response, error.
    """
    ordered = sorted(events, key=lambda e: e.metadata.sequence)
    if not ordered:
        return []
    t0 = ordered[0].metadata.timestamp
    voice_turns = {
        e.metadata.turn_id for e in ordered if e.type == EventType.USER_SPEECH_STARTED and e.metadata.turn_id
    }
    tool_end: dict[str, RelayEvent] = {
        e.metadata.tool_call_id: e
        for e in ordered
        if e.type in (EventType.TOOL_CALL_COMPLETED, EventType.TOOL_CALL_FAILED) and e.metadata.tool_call_id
    }
    action_end: dict[str, RelayEvent] = {
        str(e.payload.get("action_id")): e
        for e in ordered
        if e.type in (EventType.ACTION_APPLIED, EventType.ACTION_FAILED) and e.payload.get("action_id")
    }
    steps: list[dict[str, Any]] = []

    def add(event: RelayEvent, kind: str, title: str, *, detail: Any = None, status: str = "ok", end: RelayEvent | None = None, **extra: Any) -> None:
        meta = event.metadata
        duration = round((end.metadata.timestamp - meta.timestamp).total_seconds() * 1000) if end else None
        steps.append(
            {
                "sequence": meta.sequence,
                "at": meta.timestamp.isoformat(),
                "t_ms": round((meta.timestamp - t0).total_seconds() * 1000),
                "kind": kind,
                "title": title,
                "detail": _clip(detail),
                "status": status,
                "source": meta.source,
                "turn_id": meta.turn_id,
                "duration_ms": duration,
                **extra,
            }
        )

    for event in ordered:
        payload, kind, meta = event.payload, event.type, event.metadata
        if kind == EventType.SESSION_STARTED:
            client = payload.get("client") or {}
            seen = (client.get("ip"), describe_location(client), client.get("origin"), client.get("auth"))
            where = " · ".join(str(v) for v in seen if v)
            user = payload.get("end_user") or {}
            add(event, "session", "Session started", detail=" · ".join(x for x in (f"user {user['id']}" if user.get("id") else "", where) if x))
        elif kind == EventType.TRANSCRIPT_FINAL:
            channel = "voice" if meta.turn_id in voice_turns else "text"
            add(event, "input", f"User {'spoke' if channel == 'voice' else 'typed'}", detail=payload.get("text"), channel=channel)
        elif kind == EventType.METRIC and payload.get("name") == MODEL_USAGE_METRIC and isinstance(payload.get("details"), dict):
            d = payload["details"]
            cost = f" · ${d['cost_usd']:.4f}" if isinstance(d.get("cost_usd"), (int, float)) else ""
            add(event, "model", f"Model call · {d.get('model', 'unknown')}", detail=f"{_num(d, 'input_tokens')} in / {_num(d, 'output_tokens')} out tokens{cost}")
        elif kind == EventType.TOOL_CALL_STARTED:
            end = tool_end.get(meta.tool_call_id or "")
            failed = end is not None and end.type == EventType.TOOL_CALL_FAILED
            detail = payload.get("arguments")
            if failed:
                detail = f"{_clip(detail) or ''}\nError: {_clip(end.payload.get('error'))}".strip()
            add(event, "tool", f"Tool · {payload.get('name', 'unknown')}", detail=detail, status="failed" if failed else ("ok" if end else "pending"), end=end)
        elif kind in (EventType.TOOL_CALL_COMPLETED, EventType.TOOL_CALL_FAILED):
            if not any(s["kind"] == "tool" and s["sequence"] < meta.sequence and s["title"] == f"Tool · {payload.get('name', 'unknown')}" for s in steps):
                add(event, "tool", f"Tool · {payload.get('name', 'unknown')}", detail=payload.get("error"), status="failed" if kind == EventType.TOOL_CALL_FAILED else "ok")
        elif kind == EventType.ACTION_REQUESTED:
            end = action_end.get(str(payload.get("action_id")))
            status = "pending" if end is None else ("failed" if end.type == EventType.ACTION_FAILED else "ok")
            shown = _surfaces(payload.get("params"))
            detail = "\n".join(shown) if shown else payload.get("params")
            if end is not None and end.type == EventType.ACTION_FAILED:
                detail = f"{_clip(detail) or ''}\nFailed: {end.payload.get('reason')}".strip()
            add(event, "ui", f"UI action · {payload.get('action', 'unknown')}", detail=detail, status=status, end=end)
        elif kind in (EventType.STATE_SNAPSHOT, EventType.STATE_DELTA):
            label = "App state snapshot" if kind == EventType.STATE_SNAPSHOT else "App state change"
            add(event, "state", f"{label} ({'from the app' if meta.source == 'client' else 'from the agent'})", detail=payload.get("patch") or payload.get("state"))
        elif kind in (EventType.APPROVAL_REQUESTED, EventType.APPROVAL_GRANTED, EventType.APPROVAL_REJECTED, EventType.COMMIT_STARTED, EventType.COMMIT_VERIFIED):
            label = kind.value.replace("_", " ").capitalize()
            bad = kind == EventType.APPROVAL_REJECTED or (kind == EventType.COMMIT_VERIFIED and payload.get("verified") is False)
            add(event, "approval", f"{label} · {payload.get('tool_name', '')}".rstrip(" ·"), detail=payload.get("summary") or payload.get("arguments"), status="failed" if bad else "ok")
        elif kind == EventType.RESPONSE_COMPLETED:
            add(event, "response", "Assistant answered", detail=payload.get("text"))
        elif kind == EventType.INTERRUPTION_DETECTED:
            add(event, "input", "User interrupted the reply", channel="voice")
        elif kind in (EventType.SESSION_ERROR, EventType.ERROR, EventType.WARNING):
            add(event, "error", f"{kind.value.replace('_', ' ').capitalize()} · {payload.get('code', '')}".rstrip(" ·"), detail=payload.get("message"), status="failed")
        elif kind == EventType.SESSION_ENDED:
            add(event, "session", "Session ended", detail=payload.get("reason"))
    return steps


def per_turn_usage(events: list[RelayEvent]) -> list[dict[str, Any]]:
    """Tokens and cost for each turn, in turn order (for the session's token chart)."""
    turns: dict[str, dict[str, Any]] = {}
    for event in sorted(events, key=lambda e: e.metadata.sequence):
        tid = event.metadata.turn_id
        if not tid:
            continue
        turn = turns.setdefault(tid, {"turn_id": tid, "model_calls": 0, "input_tokens": 0, "output_tokens": 0, "cost_usd": None})
        if event.type == EventType.METRIC and event.payload.get("name") == MODEL_USAGE_METRIC:
            d = event.payload.get("details")
            if isinstance(d, dict):
                turn["model_calls"] += 1
                turn["input_tokens"] += _num(d, "input_tokens")
                turn["output_tokens"] += _num(d, "output_tokens")
                if isinstance(d.get("cost_usd"), (int, float)):
                    turn["cost_usd"] = round((turn["cost_usd"] or 0.0) + float(d["cost_usd"]), 6)
    return [t for t in turns.values() if t["model_calls"]]
