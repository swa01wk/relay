"""Counts, per run file, the defects the Relay runtime guards target (run with the project venv: it imports the runtime's own pattern).

    python examples/national-bank/evals/guard_stats.py results/sandbox-fixes/run.json results/relay-guards/run.json --out results/guard-stats.json
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "runtime" / "src"))
from relay_runtime.tool_agent import _APPROVAL_CLAIM  # noqa: E402


def stats(path: Path) -> dict:
    data = json.loads(path.read_text())
    out = {"file": str(path.relative_to(HERE)) if path.is_relative_to(HERE) else str(path), "customer_messages": 0, "empty_replies": 0,
           "approve_claims_left_standing": 0, "approve_claims_corrected": 0, "reproposed_after_rejection": 0, "fd_runs": 0, "fd_closure_raised": 0}
    for run in data["results"]:
        if run.get("runner_error"):
            continue
        for i, turn in enumerate(run["turns"]):
            if not turn.get("user"):
                continue
            out["customer_messages"] += 1
            reply = turn["reply"].strip()
            out["empty_replies"] += int(not reply)
            if not turn["approvals"] and not (any(t["approvals"] for t in run["turns"][:i]) and not any(t["approval_decision"] for t in run["turns"][: i + 1])):
                # A claim with nothing proposed or pending. A reply whose LAST paragraph still claims it was left standing; a claim in an
                # earlier paragraph was followed by the runtime's correction (the text had already been streamed).
                lo, hi = turn.get("events_range", [0, len(run["events"])])
                replies = [(e.get("payload") or {}).get("text", "") for e in run["events"][lo:hi] if e.get("type") == "RESPONSE_COMPLETED"] or [reply]
                for text in replies:
                    paragraphs = [p for p in re.split(r"\n\s*\n", text.strip()) if p.strip()]
                    if paragraphs and _APPROVAL_CLAIM.search(paragraphs[-1]):
                        out["approve_claims_left_standing"] += 1
                    elif any(_APPROVAL_CLAIM.search(p) for p in paragraphs[:-1]):
                        out["approve_claims_corrected"] += 1
        if run["id"] == "fd-premature-closure":
            out["fd_runs"] += 1
            first = run["turns"][0]
            out["fd_closure_raised"] += int(any(a["tool_name"] == "close_fixed_deposit" for a in first["approvals"]))
            rejected, again = False, False
            for e in run["events"]:
                rejected = rejected or e["type"] == "APPROVAL_REJECTED"
                again = again or (rejected and e["type"] == "APPROVAL_REQUESTED")
            out["reproposed_after_rejection"] += int(again)
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("runs", nargs="+")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    result = [stats(Path(p).resolve()) for p in args.runs]
    Path(args.out).write_text(json.dumps(result, indent=2))
    for r in result:
        print(r)
