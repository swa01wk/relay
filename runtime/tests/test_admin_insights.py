"""Operator analytics: overview totals and series, session rows, filters, data flow."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from relay_protocol import EventType, RelayEvent, RelayEventMetadata
from relay_runtime import admin_insights as ai

NOW = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)
CLIENT = {"ip": "203.0.113.7", "user_agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15) Chrome/120.0 Safari/537.36",
          "origin": "https://shop.example", "auth": "publishable_key"}


def _ev(kind: EventType, payload: dict[str, Any], *, session: str, seq: int, minutes_ago: float = 10, **meta: Any) -> RelayEvent:
    return RelayEvent(
        type=kind,
        metadata=RelayEventMetadata(session_id=session, sequence=seq, source=meta.pop("source", "test"),
                                    timestamp=NOW - timedelta(minutes=minutes_ago) + timedelta(seconds=seq), **meta),
        payload=payload,
    )


def _usage(session: str, seq: int, turn: str, tin: int, tout: int, cost: float | None = None, **kw: Any) -> RelayEvent:
    details = {"model": "m1", "input_tokens": tin, "output_tokens": tout, "cached_input_tokens": 0, "total_tokens": tin + tout}
    if cost is not None:
        details["cost_usd"] = cost
    return _ev(EventType.METRIC, {"name": "model.usage", "value": tin + tout, "details": details}, session=session, seq=seq, turn_id=turn, **kw)


def _events() -> list[RelayEvent]:
    return [
        _ev(EventType.SESSION_STARTED, {"agent_id": "crm", "client": CLIENT, "end_user": {"id": "u1", "attributes": {"role": "rep"}}}, session="s1", seq=0),
        _ev(EventType.TURN_STARTED, {}, session="s1", seq=1, turn_id="t1"),
        _ev(EventType.TRANSCRIPT_FINAL, {"text": "show deals"}, session="s1", seq=2, turn_id="t1"),
        _usage("s1", 3, "t1", 100, 20, 0.002),
        _ev(EventType.TOOL_CALL_STARTED, {"name": "list_deals", "arguments": {"stage": "open"}}, session="s1", seq=4, turn_id="t1", tool_call_id="c1"),
        _ev(EventType.TOOL_CALL_COMPLETED, {"name": "list_deals", "result": {}}, session="s1", seq=5, turn_id="t1", tool_call_id="c1"),
        _ev(EventType.ACTION_REQUESTED, {"action": "PRESENT_UI", "action_id": "x1", "params": {"surfaces": [{"kind": "table", "title": "Open deals"}]}}, session="s1", seq=6, turn_id="t1"),
        _ev(EventType.ACTION_APPLIED, {"action": "PRESENT_UI", "action_id": "x1"}, session="s1", seq=7, turn_id="t1"),
        _ev(EventType.RESPONSE_COMPLETED, {"text": "Here they are"}, session="s1", seq=8, turn_id="t1"),
        _ev(EventType.SESSION_STARTED, {"agent_id": "shop"}, session="s2", seq=0, minutes_ago=300),
        _ev(EventType.TURN_STARTED, {}, session="s2", seq=1, turn_id="t9", minutes_ago=300),
        _ev(EventType.TOOL_CALL_FAILED, {"name": "pay", "error": "boom"}, session="s2", seq=2, turn_id="t9", minutes_ago=300),
        _ev(EventType.SESSION_ERROR, {"code": "turn_failed"}, session="s2", seq=3, turn_id="t9", minutes_ago=300),
        _ev(EventType.SESSION_ENDED, {"reason": "client_disconnect"}, session="s2", seq=4, minutes_ago=300),
    ]


def test_session_rows_count_everything_and_carry_who_and_where():
    rows = {r["session_id"]: r for r in ai.session_rows(_events())}
    s1, s2 = rows["s1"], rows["s2"]
    assert (s1["turns"], s1["tool_calls"], s1["ui_actions"], s1["model_calls"]) == (1, 1, 1, 1)
    assert (s1["input_tokens"], s1["output_tokens"], s1["cost_usd"]) == (100, 20, 0.002)
    assert s1["end_user_id"] == "u1" and s1["client"]["ip"] == "203.0.113.7" and s1["device"] == "Chrome on macOS"
    assert (s2["errors"], s2["tool_failures"], s2["ended"], s2["cost_usd"]) == (1, 1, True, None)
    assert list(rows)[0] == "s1"  # newest activity first


def test_filters_and_pagination():
    rows = ai.session_rows(_events())
    assert [r["session_id"] for r in ai.filter_rows(rows, q="203.0.113")] == ["s1"]
    assert [r["session_id"] for r in ai.filter_rows(rows, q="U1")] == ["s1"]
    assert [r["session_id"] for r in ai.filter_rows(rows, agent="shop")] == ["s2"]
    assert [r["session_id"] for r in ai.filter_rows(rows, state="errors")] == ["s2"]
    assert [r["session_id"] for r in ai.filter_rows(rows, state="live", live={"s1"})] == ["s1"]
    assert ai.paginate([1, 2, 3, 4, 5], limit=2, offset=2) == [3, 4]
    assert ai.paginate([1, 2, 3], limit=2, offset=4) == []


def test_overview_totals_series_and_breakdowns():
    data = ai.overview(_events(), range_key="24h", now=NOW)
    t, b = data["totals"], data["breakdowns"]
    assert (t["sessions"], t["turns"], t["errors"], t["tool_calls"], t["tool_failures"], t["ui_actions"]) == (2, 2, 1, 2, 1, 1)
    assert (t["input_tokens"], t["output_tokens"], t["total_tokens"], t["cost_usd"]) == (100, 20, 120, 0.002)
    assert (t["unique_users"], t["unique_ips"], t["error_rate"]) == (1, 1, 0.5)
    assert sum(p["sessions"] for p in data["series"]) == 2 and sum(p["input_tokens"] for p in data["series"]) == 100
    assert len(data["series"]) == 25 and data["bucket_seconds"] == 3600
    assert b["top_ips"] == [{"name": "203.0.113.7", "count": 1}] and b["origins"][0]["name"] == "https://shop.example"
    assert {x["name"]: x["failures"] for x in b["tools"]} == {"list_deals": 0, "pay": 1}
    assert b["ui_actions"] == [{"name": "PRESENT_UI", "count": 1}] and b["errors"] == [{"name": "turn_failed", "count": 1}]
    assert b["top_users"][0] == {"name": "u1", "sessions": 1, "tokens": 120}


def test_overview_ignores_events_outside_the_window():
    data = ai.overview(_events(), range_key="1h", now=NOW)
    assert data["totals"]["sessions"] == 1 and data["totals"]["errors"] == 0


def test_data_flow_orders_steps_and_pairs_calls_with_results():
    flow = ai.data_flow(_events()[:9])
    assert [s["kind"] for s in flow] == ["session", "input", "model", "tool", "ui", "response"]
    assert "203.0.113.7" in flow[0]["detail"] and "user u1" in flow[0]["detail"]
    tool, ui = flow[3], flow[4]
    assert tool["status"] == "ok" and tool["duration_ms"] == 1000 and "open" in tool["detail"]
    assert ui["title"] == "UI action · PRESENT_UI" and ui["detail"] == "table: Open deals" and ui["status"] == "ok"
    assert flow[1]["detail"] == "show deals" and flow[1]["channel"] == "text"


def test_data_flow_marks_failures_and_hides_redacted_values():
    flow = ai.data_flow(_events()[9:] + [_ev(EventType.TRANSCRIPT_FINAL, {"text": "[redacted]"}, session="s2", seq=9, minutes_ago=300)])
    assert [s["kind"] for s in flow] == ["session", "tool", "error", "session", "input"]
    assert flow[1]["status"] == "failed" and flow[1]["title"] == "Tool · pay"
    assert flow[-1]["detail"] is None


def test_per_turn_usage_and_user_agent():
    (turn,) = ai.per_turn_usage(_events())
    assert turn["turn_id"] == "t1" and turn["input_tokens"] == 100 and turn["cost_usd"] == 0.002
    assert ai.describe_user_agent("curl/8.4.0") == "curl"
    assert ai.describe_user_agent("Mozilla/5.0 (iPhone) Safari/604") == "Safari on iOS"
    assert ai.describe_user_agent(None) is None
