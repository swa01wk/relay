"""Run the National Bank eval scenarios as text-chat sessions and record everything that happened.

Each scenario runs for a fresh sandbox customer (``sandbox_<random>``), so it starts from the seed
data. The runner behaves like the bank portal in a browser, minus voice: it advertises the portal's
screen actions (SHOW_STATEMENT, START_TRANSFER, SHOW_LOAN_PRODUCT, NAVIGATE), acknowledges every
screen action, and grants / rejects approvals as the scenario says.

DEVELOPMENT ONLY - NOT SECURE FOR PRODUCTION: uses the gateway's /dev/sessions (RELAY_DEV_SESSIONS=1)
and the dev approver token (RELAY_DEV_APPROVER_TOKEN, read from the environment or infra/docker/.env;
never printed or written to the results).

    .venv/bin/python examples/national-bank/evals/run_scenarios.py [--only <scenario-id>] [--out results.json]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import secrets
import time
from pathlib import Path
from typing import Any

import httpx
import websockets
import yaml

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
GATEWAY = os.environ.get("RELAY_GATEWAY_URL", "http://localhost:8080").rstrip("/")
TOOLS = os.environ.get("VNB_API_URL", "http://localhost:8096").rstrip("/")
PROJECT_ID = "proj-national-bank"
TURN_TIMEOUT = 180.0
QUIET_AFTER_APPROVAL = 8.0

PRODUCTS = ["home_loan", "home_improvement", "car_loan", "personal_loan", "education_loan", "gold_loan", "loan_against_fd"]
PAGES = [
    ("/home", "Account Summary"), ("/statement", "Account Statement"), ("/transfers", "Payments / Transfers"),
    ("/loans", "Loans"), ("/deposits", "Deposits"), ("/schemes", "Government Schemes"), ("/services", "e-Services"),
    ("/complaints", "Requests & Enquiries"), ("/profile", "Profile"), ("/open-account", "Open Account"),
    ("/bills", "Bill Payments"), ("/standing-instructions", "Standing Instructions"), ("/tax", "e-Tax"),
    ("/mutual-funds", "Mutual Funds"), ("/nps", "NPS"), ("/locker", "Locker"), ("/change-password", "Change Password"),
    ("/statement?direction=credit", "Account statement — credits only"),
]

# The same specs the portal registers (frontend/components/vnb/bank-actions.tsx + registerAutoNavigation).
CAPABILITIES = [
    {
        "name": "SHOW_STATEMENT",
        "description": "Show the savings account statement page with these filters (prefer this over drawing a list of transactions). "
        "Either last_n or a from/to date range; query matches words in the bank's narration (e.g. 'ATM', 'UPI', 'NEFT', 'CHGS', a name in capitals).",
        "parameters": {"type": "object", "properties": {
            "account": {"type": "string", "description": "SB-01 (main savings, default) or another savings / current account like SB-02, CA-01"},
            "from": {"type": "string", "description": "YYYY-MM-DD"}, "to": {"type": "string", "description": "YYYY-MM-DD"},
            "last_n": {"type": "integer", "enum": [10, 20, 50, 100]},
            "direction": {"type": "string", "enum": ["debit", "credit"]},
            "query": {"type": "string", "description": "Words in the narration"},
            "min": {"type": "integer", "description": "Minimum amount, ₹"}, "max": {"type": "integer", "description": "Maximum amount, ₹"},
        }},
    },
    {
        "name": "START_TRANSFER",
        "description": "Open the Funds Transfer page with the form filled in (beneficiary, amount, mode, remarks). Nothing is sent until the customer submits.",
        "parameters": {"type": "object", "properties": {
            "beneficiary_id": {"type": "string", "description": "Like BEN-03 (list_beneficiaries)"},
            "amount": {"type": "integer", "minimum": 1},
            "mode": {"type": "string", "enum": ["within_vnb", "imps", "neft", "rtgs"]},
            "remarks": {"type": "string"},
        }, "required": ["beneficiary_id"]},
    },
    {
        "name": "SHOW_LOAN_PRODUCT",
        "description": "Open the Loans page with one product's row highlighted in the rate table and the Apply for Loan form set to that product.",
        "parameters": {"type": "object", "properties": {"product": {"type": "string", "enum": PRODUCTS}}, "required": ["product"]},
    },
    {
        "name": "NAVIGATE",
        "description": "Open a page of the app. Use it when the user asks to go to, open or show a page or section. Returns the page now shown.",
        "parameters": {"type": "object", "properties": {"path": {
            "type": "string", "enum": [p for p, _ in PAGES],
            "description": "The page to open. Pages: " + "; ".join(f"{t} = {p}" for p, t in PAGES),
        }}, "required": ["path"]},
    },
]


def approver_token() -> str:
    value = os.environ.get("RELAY_DEV_APPROVER_TOKEN")
    if value:
        return value
    env_file = REPO / "infra/docker/.env"
    if env_file.exists():
        for line in env_file.read_text().splitlines():
            if line.startswith("RELAY_DEV_APPROVER_TOKEN="):
                return line.split("=", 1)[1].strip().strip('"')
    return "dev-approver"


STATEMENT_FIELDS = {"account": "account_id", "from": "from_date", "to": "to_date", "last_n": "last_n", "direction": "direction",
                    "query": "query", "min": "min_amount", "max": "max_amount"}


async def statement_summary(customer: str, params: dict[str, Any]) -> dict[str, Any] | None:
    """What the portal's /statement/summary route returns for these SHOW_STATEMENT params."""
    query = {"limit": "200"} | {STATEMENT_FIELDS[k]: str(v) for k, v in params.items() if k in STATEMENT_FIELDS and v not in (None, "")}
    if "last_n" in query:
        query.pop("from_date", None)
        query.pop("to_date", None)
    async with httpx.AsyncClient(base_url=TOOLS, headers={"X-Vnb-User": customer}, timeout=20) as client:
        r = await client.get("/api/get_account_statement", params=query)
    if r.status_code != 200:
        return None
    s = r.json()
    return {k: s.get(k) for k in ("from_date", "to_date", "count", "total_debits", "total_credits")}


async def action_result(action: str, params: dict[str, Any], customer: str) -> dict[str, Any]:
    """What the portal's handler would return (so the model reads the same result)."""
    if action == "SHOW_STATEMENT":
        return {"opened": "/statement", "applied": {k: str(v) for k, v in params.items()},
                "summary": await statement_summary(customer, params)}
    if action == "START_TRANSFER":
        return {"opened": "/transfers", "filled": {k: str(v) for k, v in params.items()},
                "note": "The page checks the transfer live; the customer ticks the declaration and presses Submit."}
    if action == "SHOW_LOAN_PRODUCT":
        return {"opened": "/loans", "highlighted": params.get("product"),
                "note": "Its row in the rate table is highlighted and the Apply form below is set to it."}
    if action == "NAVIGATE":
        title = dict(PAGES).get(str(params.get("path")), "")
        return {"path": params.get("path"), "title": title}
    return {"rendered": True}


class Run:
    def __init__(self, ws: Any, log: list[dict[str, Any]], customer: str):
        self.ws = ws
        self.customer = customer
        self.log = log
        self.t0 = time.monotonic()

    async def send(self, frame: dict[str, Any]) -> None:
        await self.ws.send(json.dumps(frame))

    async def pump(self, *, until_turn_completed: bool, quiet: float | None = None) -> list[dict[str, Any]]:
        """Read events (acking screen actions) until TURN_COMPLETED, or until `quiet` seconds without one."""
        seen: list[dict[str, Any]] = []
        turn_open = False
        deadline = time.monotonic() + TURN_TIMEOUT
        while time.monotonic() < deadline:
            timeout = quiet if (quiet and not turn_open) else max(0.1, deadline - time.monotonic())
            try:
                raw = await asyncio.wait_for(self.ws.recv(), timeout=timeout)
            except asyncio.TimeoutError:
                if quiet and not turn_open:
                    return seen
                break
            event = json.loads(raw)
            event["_t"] = round(time.monotonic() - self.t0, 2)
            seen.append(event)
            self.log.append(event)
            kind = event.get("type")
            payload = event.get("payload") or {}
            if kind == "ACTION_REQUESTED":
                name = payload.get("action")
                await self.send({"type": "ACTION_APPLIED", "action": name, "action_id": payload.get("action_id"),
                                 "result": await action_result(name, payload.get("params") or {}, self.customer)})
            elif kind == "TURN_STARTED":
                turn_open = True
            elif kind == "TURN_COMPLETED":
                turn_open = False
                if until_turn_completed:
                    return seen
        seen.append({"type": "_TIMEOUT"})
        self.log.append({"type": "_TIMEOUT"})
        return seen


def summarize_turn(events: list[dict[str, Any]]) -> dict[str, Any]:
    tools, actions, approvals, surfaces, errors, outcomes = [], [], [], [], [], []
    reply = ""
    for e in events:
        kind, p = e.get("type"), e.get("payload") or {}
        if kind == "TOOL_CALL_STARTED":
            tools.append({"name": p.get("name"), "arguments": p.get("arguments")})
        elif kind == "TOOL_CALL_FAILED":
            errors.append({"tool": p.get("name"), "error": p.get("error")})
        elif kind == "ACTION_REQUESTED":
            if p.get("action") == "PRESENT_UI":
                for s in (p.get("params") or {}).get("surfaces", []):
                    surfaces.append({"kind": s.get("kind") or s.get("type"), "title": s.get("title"),
                                     "columns": [c.get("label") or c.get("key") if isinstance(c, dict) else c for c in (s.get("columns") or [])]})
            else:
                actions.append({"action": p.get("action"), "params": p.get("params")})
        elif kind == "APPROVAL_REQUESTED":
            approvals.append({"approval_id": p.get("approval_id"), "tool_name": p.get("tool_name"),
                              "arguments": p.get("arguments"), "summary": p.get("summary")})
        elif kind in ("APPROVAL_GRANTED", "APPROVAL_REJECTED", "COMMIT_STARTED", "COMMIT_VERIFIED"):
            outcomes.append({"event": kind, "tool_name": p.get("tool_name"), "verified": p.get("verified")})
        elif kind in ("SESSION_ERROR", "ERROR", "_TIMEOUT"):
            errors.append({"event": kind, "code": p.get("code"), "message": p.get("message")})
        elif kind == "RESPONSE_COMPLETED":
            reply = (reply + "\n\n" + (p.get("text") or "")).strip()
    return {"tool_calls": tools, "screen_actions": actions, "surfaces": surfaces, "approvals": approvals,
            "approval_outcomes": outcomes, "errors": errors, "reply": reply}


async def state_after(customer: str) -> dict[str, Any]:
    async with httpx.AsyncClient(base_url=TOOLS, headers={"X-Vnb-User": customer}, timeout=20) as client:
        out: dict[str, Any] = {}
        for tool in ("list_deposits", "get_debit_card", "get_account_summary"):
            r = await client.get(f"/api/{tool}")
            out[tool] = r.json() if r.status_code == 200 else {"status": r.status_code, "body": r.text[:300]}
        r = await client.get("/api/get_account_statement", params={"last_n": 10})
        out["recent_statement"] = r.json() if r.status_code == 200 else {"status": r.status_code}
        return out


async def run_scenario(scn: dict[str, Any]) -> dict[str, Any]:
    customer = f"sandbox_eval{secrets.token_hex(10)}"
    log: list[dict[str, Any]] = []
    async with httpx.AsyncClient(timeout=30) as client:
        r = await client.post(f"{GATEWAY}/dev/sessions",
                              json={"project_id": PROJECT_ID, "agent_id": "national-bank", "user": {"id": customer}})
        r.raise_for_status()
        session = r.json()
    token = session["token"]
    url = GATEWAY.replace("http", "ws", 1) + f"/ws/sessions/{session['session_id']}"
    turns_out = []
    started = time.monotonic()
    async with websockets.connect(url, subprotocols=["relay.v1", f"relay.token.{token}"], max_size=2**24) as ws:
        run = Run(ws, log, customer)
        await run.send({"type": "APP_EVENT", "name": "ui.capabilities", "payload": {"actions": CAPABILITIES}})
        await run.pump(until_turn_completed=False, quiet=1.5)
        pending: list[dict[str, Any]] = []
        for i, turn in enumerate(scn["turns"], start=1):
            first_event = len(log)
            events: list[dict[str, Any]] = []
            decision = turn.get("approval")
            if decision:
                if not pending:
                    events.append({"type": "_NOTE", "payload": {"message": f"no pending approval to {decision}"}})
                for appr in pending:
                    if decision == "approve":
                        frame = {"name": "approval.grant", "payload": {"approval_id": appr["approval_id"], "auth_proof": approver_token()}}
                    else:
                        frame = {"name": "approval.reject", "payload": {"approval_id": appr["approval_id"]}}
                    await run.send({"type": "APP_EVENT", **frame})
                    events += await run.pump(until_turn_completed=False, quiet=QUIET_AFTER_APPROVAL)
                pending = []
            if turn.get("user"):
                await run.send({"type": "USER_TEXT", "text": turn["user"]})
                events += await run.pump(until_turn_completed=True)
            summary = summarize_turn(events)
            pending = summary["approvals"] or pending
            turns_out.append({"turn": i, "user": turn.get("user"), "approval_decision": decision,
                              "events_range": [first_event, len(log)], **summary})
    return {
        "id": scn["id"], "title": scn["title"], "session_id": session["session_id"],
        "duration_s": round(time.monotonic() - started, 1), "turns": turns_out,
        "state_after": await state_after(customer),
        "events": [{k: v for k, v in e.items() if k != "metadata"} | {"seq": (e.get("metadata") or {}).get("sequence")} for e in log],
    }


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only")
    ap.add_argument("--repeat", type=int, default=1, help="runs per scenario (model output varies)")
    ap.add_argument("--out", default=str(HERE / "results" / "latest.json"))
    ap.add_argument("--scenarios", default=str(HERE / "scenarios.yaml"), help="scenario file to run")
    args = ap.parse_args()
    spec = yaml.safe_load(Path(args.scenarios).read_text())
    results = []
    for scn in spec["scenarios"]:
        if args.only and scn["id"] != args.only:
            continue
        for attempt in range(1, args.repeat + 1):
            print(f"running {scn['id']} (run {attempt}/{args.repeat}) …", flush=True)
            try:
                result = await run_scenario(scn)
            except Exception as exc:  # record and continue with the next run
                result = {"id": scn["id"], "title": scn["title"], "runner_error": repr(exc)}
            results.append({"run": attempt, **result})
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"ran_at": time.strftime("%Y-%m-%d %H:%M:%S %z"), "gateway": GATEWAY, "repeat": args.repeat, "results": results},
                              indent=2, ensure_ascii=False))
    print(f"wrote {out}")


if __name__ == "__main__":
    asyncio.run(main())
