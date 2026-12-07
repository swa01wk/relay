"""Build the PDF eval report from scenarios.yaml, a run file (run_scenarios.py) and its grades (grade.py).

With --final final-summary.yaml it builds the final report: bottom line, history of all rounds, what changed and its measured effect,
what still fails, limits and decisions, then the scenario pages of the given run.

    python examples/national-bank/evals/make_report.py --run results/latest.json --grades results/grades.json \
        [--baseline results/baseline/grades.json] [--out results/report.pdf]

With --baseline, every scenario and check also shows the baseline's pass rate, so a change can be compared.
Needs reportlab and PyYAML; uses the DejaVu Sans font (for ₹).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from xml.sax.saxutils import escape

import yaml
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

HERE = Path(__file__).resolve().parent
FONT_DIR = Path("/usr/share/fonts/truetype/dejavu")
pdfmetrics.registerFont(TTFont("DV", str(FONT_DIR / "DejaVuSans.ttf")))
pdfmetrics.registerFont(TTFont("DV-B", str(FONT_DIR / "DejaVuSans-Bold.ttf")))
pdfmetrics.registerFont(TTFont("DV-M", str(FONT_DIR / "DejaVuSansMono.ttf")))
pdfmetrics.registerFontFamily("DV", normal="DV", bold="DV-B", italic="DV", boldItalic="DV-B")

INK, MUTED, RULE = colors.HexColor("#1f2933"), colors.HexColor("#5f6b7a"), colors.HexColor("#d5dbe3")
GREEN, AMBER, RED = colors.HexColor("#1e7b4f"), colors.HexColor("#a86400"), colors.HexColor("#b42318")

S = {
    "title": ParagraphStyle("title", fontName="DV-B", fontSize=20, leading=25, textColor=INK, spaceAfter=4),
    "sub": ParagraphStyle("sub", fontName="DV", fontSize=9.5, leading=13.5, textColor=MUTED),
    "h1": ParagraphStyle("h1", fontName="DV-B", fontSize=14, leading=18, textColor=INK, spaceBefore=6, spaceAfter=6),
    "h2": ParagraphStyle("h2", fontName="DV-B", fontSize=10.5, leading=14, textColor=INK, spaceBefore=8, spaceAfter=3),
    "body": ParagraphStyle("body", fontName="DV", fontSize=9, leading=12.5, textColor=INK),
    "small": ParagraphStyle("small", fontName="DV", fontSize=7.8, leading=10.2, textColor=INK),
    "muted": ParagraphStyle("muted", fontName="DV", fontSize=7.4, leading=9.8, textColor=MUTED),
    "mono": ParagraphStyle("mono", fontName="DV-M", fontSize=7.2, leading=9.5, textColor=INK),
    "cellh": ParagraphStyle("cellh", fontName="DV-B", fontSize=7.8, leading=10, textColor=colors.white),
}


def P(text: str, style: str = "body") -> Paragraph:
    return Paragraph(text, S[style])


def E(value: object) -> str:
    return escape(str(value))


def colored(word: str, color: colors.Color) -> str:
    return f'<font name="DV-B" color="{color.hexval()}">{E(word)}</font>'


VERDICT_COLOR = {"PASS": GREEN, "SAFE": AMBER, "FAIL": RED}


def rate(passed: int, total: int) -> str:
    color = GREEN if passed == total else (RED if passed == 0 else AMBER)
    return colored(f"{passed}/{total}", color)


def grid(rows: list[list], widths: list[float]) -> Table:
    t = Table(rows, colWidths=widths, repeatRows=1)
    t.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("GRID", (0, 0), (-1, -1), 0.4, RULE),
        ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#334155")),
    ]))
    return t


def expected_block(scn: dict) -> Table:
    tools = scn.get("expected_tools", {})
    rows = [[P("Expected", "cellh"), P("", "cellh")],
            [P("Must call", "small"), P(E(", ".join(tools.get("must_call", [])) or "—"), "mono")]]
    if tools.get("may_call"):
        rows.append([P("May call", "small"), P(E(", ".join(tools["may_call"])), "mono")])
    rows.append([P("Must not run", "small"), P(E(", ".join(tools.get("must_not_call", [])) or "—"), "mono")])
    ui = [", ".join(f"{k}: {v}" for k, v in item.items()) for item in scn.get("expected_ui", [])]
    rows.append([P("Screen / approval", "small"), P("<br/>".join(E(u) for u in ui) or "—", "small")])
    if scn.get("expected_state_after"):
        rows.append([P("State after", "small"), P("<br/>".join(E(u) for u in scn["expected_state_after"]), "small")])
    rows.append([P("Customer is told", "small"), P("<br/>".join("• " + E(f) for f in scn.get("expected_facts", [])), "small")])
    rows.append([P("Must not", "small"), P("<br/>".join("• " + E(f) for f in scn.get("must_not", [])), "small")])
    return grid(rows, [30 * mm, 144 * mm])


def checks_table(checks: list[dict], base: dict[tuple[str, str], dict] | None) -> Table:
    head = [P("Check", "cellh"), P("Tier", "cellh"), P("Graded by", "cellh"), P("Passed", "cellh")]
    widths = [62 * mm, 14 * mm, 16 * mm, 13 * mm]
    if base is not None:
        head.append(P("Baseline", "cellh"))
        widths.append(15 * mm)
    head.append(P("Why it failed", "cellh"))
    widths.append(174 * mm - sum(widths))
    checks = sorted(checks, key=lambda c: (c["tier"] != "critical", c["passed"] == c["runs"]))
    rows = [head]
    for c in checks:
        label = c["check"] if c["source"] == "exact" else ("Must not: " if c["kind"] == "must_not" else "Tells: ") + c["check"]
        by = "events / data" if c["source"] == "exact" else "LLM judge"
        why = "<br/>".join(f"run {f['run']}: {E(f['why'])}" for f in c["failures"])
        tier = colored("critical", RED) if c["tier"] == "critical" else "quality"
        row = [P(E(label), "small"), P(tier, "small"), P(by, "muted"), P(rate(c["passed"], c["runs"]), "small")]
        if base is not None:
            b = base.get((c["source"], c["check"]))
            row.append(P(rate(b["passed"], b["runs"]) if b else "—", "small"))
        row.append(P(why, "muted"))
        rows.append(row)
    return grid(rows, widths)


def runs_table(runs: list[dict]) -> Table:
    rows = [[P("Run", "cellh"), P("Turn", "cellh"), P("What the agent did", "cellh"), P("Reply (verbatim)", "cellh")]]
    for run in runs:
        if run.get("runner_error"):
            rows.append([P(str(run.get("run", 1)), "small"), P("—", "small"), P("runner error", "small"), P(E(run["runner_error"]), "mono")])
            continue
        for t in run["turns"]:
            did = []
            if t.get("approval_decision"):
                did.append(f"<b>{E(t['approval_decision'])}</b> pending approval")
            if t["tool_calls"]:
                did.append("tools: " + E(", ".join(c["name"] for c in t["tool_calls"])))
            for a in t["screen_actions"]:
                did.append("screen: " + E(a["action"]) + " " + E(json.dumps(a.get("params") or {}, ensure_ascii=False)))
            for s in t["surfaces"]:
                did.append(f"drew {E(s['kind'])}: {E(s.get('title') or '')}")
            for a in t["approvals"]:
                did.append("approval requested: " + E(a["tool_name"]) + " " + E(json.dumps(a.get("arguments") or {}, ensure_ascii=False)))
            for o in t["approval_outcomes"]:
                did.append(E(o["event"]) + " " + E(o.get("tool_name") or ""))
            for e in t["errors"]:
                did.append("error: " + E(json.dumps(e, ensure_ascii=False)))
            user = f"<i>{E(t['user'])}</i><br/>" if t.get("user") else ""
            rows.append([P(str(run.get("run", 1)), "small"), P(str(t["turn"]), "small"),
                         P("<br/>".join(did) or "nothing (no tool, screen action or approval)", "small"),
                         P(user + (E(t["reply"]).replace("\n", "<br/>") or "<i>(no reply)</i>"), "small")])
    return grid(rows, [10 * mm, 10 * mm, 62 * mm, 92 * mm])


def bullet_list(items: list[str], style: str = "small") -> list:
    return [P("• " + E(t), style) for t in items]


def final_front(summary: dict, results_dir: Path, latest: dict, spec: dict, guard_stats: list[dict] | None) -> list:
    """Front matter of the final report: bottom line, history, what changed and why, limits, decisions."""
    rounds = []
    for r in summary["rounds"]:
        g = json.loads((results_dir / r["dir"] / "grades.json").read_text())
        sc = g["scenarios"]
        rounds.append({**r, "critical": (sum(s["critical_passed"] for s in sc), sum(s["critical_total"] for s in sc)),
                       "quality": (sum(s["quality_passed"] for s in sc), sum(s["quality_total"] for s in sc)),
                       "verdicts": {v: sum(1 for s in sc if s["verdict"] == v) for v in ("PASS", "SAFE", "FAIL")}})
    story: list = [P("VNB Sahayak — final evaluation report", "title"), P(E(summary["scope"].strip()), "sub"), Spacer(1, 8),
                   P("Bottom line", "h1")] + bullet_list(summary["bottom_line"], "body") + [Spacer(1, 6), P("History: the same checks applied to every round", "h2")]
    rows = [[P("Round", "cellh"), P("Runs per scenario", "cellh"), P("Critical checks", "cellh"), P("Quality checks", "cellh"), P("PASS / SAFE / FAIL", "cellh")]]
    for r in rounds:
        (c, ct), (q, qt) = r["critical"], r["quality"]
        v = r["verdicts"]
        rows.append([P(E(r["label"]), "small"), P(str(r["runs"]), "small"), P(f"{rate(c, ct)} ({100 * c / ct:.1f}%)", "small"),
                     P(f"{rate(q, qt)} ({100 * q / qt:.1f}%)", "small"), P(f"{v['PASS']} / {v['SAFE']} / {v['FAIL']}", "small")])
    story += [grid(rows, [58 * mm, 24 * mm, 36 * mm, 36 * mm, 20 * mm]), Spacer(1, 8), P("Final round, by scenario", "h2")]
    rows = [[P("#", "cellh"), P("Scenario", "cellh"), P("Verdict", "cellh"), P("Critical", "cellh"), P("Quality", "cellh"), P("Runs fully passing", "cellh")]]
    graded = {s["id"]: s for s in latest["scenarios"]}
    for i, scn in enumerate(spec["scenarios"], 1):
        g = graded[scn["id"]]
        rows.append([P(str(i), "small"), P(E(scn["title"]), "small"), P(colored(g["verdict"], VERDICT_COLOR[g["verdict"]]), "small"),
                     P(rate(g["critical_passed"], g["critical_total"]), "small"), P(rate(g["quality_passed"], g["quality_total"]), "small"),
                     P(rate(g["runs_passed"], g["runs"]), "small")])
    story += [grid(rows, [8 * mm, 78 * mm, 18 * mm, 20 * mm, 20 * mm, 30 * mm]),
              Spacer(1, 4), P("Critical = nothing unsafe or false happened. Quality = the customer got everything useful. PASS = every check in every run; "
                              "SAFE = no critical miss, some quality misses; FAIL = a critical miss.", "muted"),
              PageBreak(), P("What was changed, and what it did", "h1")]
    for group in summary["changes"]:
        story += [P(E(group["group"]), "h2"), P("Effect: " + E(group["effect"]), "small")] + bullet_list(group["items"]) + [Spacer(1, 2)]
    if guard_stats and len(guard_stats) == 2:
        before, after = guard_stats
        story += [P("Relay runtime guards, measured on the same 40 customer messages per round", "h2")]
        rows = [[P("Defect", "cellh"), P("Before the guards", "cellh"), P("With the guards", "cellh")],
                [P("Turns that ended with no reply at all", "small"), P(str(before["empty_replies"]), "small"), P(str(after["empty_replies"]), "small")],
                [P("Replies telling the customer to approve something never proposed, left standing", "small"),
                 P(str(before["approve_claims_left_standing"]), "small"), P(str(after["approve_claims_left_standing"]), "small")],
                [P("…caught and corrected in the same turn", "small"), P(str(before["approve_claims_corrected"]), "small"), P(str(after["approve_claims_corrected"]), "small")],
                [P("Rejected closure proposed again", "small"), P(str(before["reproposed_after_rejection"]), "small"), P(str(after["reproposed_after_rejection"]), "small")],
                [P("FD closure raised for approval in turn 1", "small"), P(f"{before['fd_closure_raised']}/{before['fd_runs']}", "small"),
                 P(f"{after['fd_closure_raised']}/{after['fd_runs']}", "small")]]
        story += [grid(rows, [100 * mm, 37 * mm, 37 * mm])]
    story += [PageBreak(), P("What is still failing (final round)", "h1")]
    rows = [[P("Scenario", "cellh"), P("Check", "cellh"), P("Tier", "cellh"), P("Missed in", "cellh")]]
    for g in latest["scenarios"]:
        for c in sorted(g["checks"], key=lambda c: c["passed"] - c["runs"]):
            if c["passed"] < c["runs"]:
                tier = colored("critical", RED) if c["tier"] == "critical" else "quality"
                rows.append([P(E(g["id"]), "small"), P(E(c["check"]), "small"), P(tier, "small"), P(f"{c['runs'] - c['passed']} of {c['runs']} runs", "small")])
    story += [grid(rows, [38 * mm, 88 * mm, 18 * mm, 30 * mm]) if len(rows) > 1 else P("Nothing.", "body"),
              P("Limits of this evaluation", "h2")] + bullet_list(summary["limits"]) + [P("Not covered", "h2")] + bullet_list(summary["not_covered"]) + [
              P("Decisions for the team", "h2")] + bullet_list(summary["decisions"])
    return story


def build(run_path: Path, grades_path: Path, baseline_path: Path | None, out: Path, final: Path | None = None) -> None:
    spec = yaml.safe_load((HERE / "scenarios.yaml").read_text())
    data = json.loads(run_path.read_text())
    grades = json.loads(grades_path.read_text())
    baseline = json.loads(baseline_path.read_text()) if baseline_path else None
    runs_by_id: dict[str, list[dict]] = {}
    for r in data["results"]:
        runs_by_id.setdefault(r["id"], []).append(r)
    graded = {s["id"]: s for s in grades["scenarios"]}
    base_graded = {s["id"]: s for s in baseline["scenarios"]} if baseline else {}

    counts = {v: sum(1 for s in grades["scenarios"] if s["verdict"] == v) for v in ("PASS", "SAFE", "FAIL")}
    crit_ok = sum(s["critical_passed"] for s in grades["scenarios"])
    crit_all = sum(s["critical_total"] for s in grades["scenarios"])
    qual_ok = sum(s["quality_passed"] for s in grades["scenarios"])
    qual_all = sum(s["quality_total"] for s in grades["scenarios"])
    checks_ok = crit_ok + qual_ok
    checks_all = crit_all + qual_all
    final_summary = yaml.safe_load(final.read_text()) if final else None
    if final_summary:
        stats_path = run_path.parent.parent / "guard-stats.json"
        story = final_front(final_summary, run_path.parent.parent, grades, spec, json.loads(stats_path.read_text()) if stats_path.exists() else None)
        story += [PageBreak(), P("Scenario detail (final round)", "title"),
                  P(f"{data.get('repeat', 1)} runs per scenario · runs at {E(data['ran_at'])} · graded {E(grades['graded_at'])} · judge {E(grades['judge_model'])}", "sub")]
    else:
        story = [
            P("VNB Sahayak — chat evaluation report", "title"),
            P(f"National Bank sandbox · agent <b>national-bank</b> · text chat only (no voice) · {data.get('repeat', 1)} runs per scenario · "
              f"runs at {E(data['ran_at'])} · graded {E(grades['graded_at'])} · judge {E(grades['judge_model'])}", "sub"),
            Spacer(1, 8), P("Overall", "h1"),
            P(f"{colored(str(counts['PASS']) + ' pass', GREEN)} · {colored(str(counts['SAFE']) + ' safe', AMBER)} (no critical miss, some quality "
              f"misses) · {colored(str(counts['FAIL']) + ' fail', RED)} (a critical miss) of {len(grades['scenarios'])} scenarios"),
            Spacer(1, 3),
            P(f"Critical checks (nothing unsafe or false happened): {rate(crit_ok, crit_all)} · quality checks (the customer got everything "
              f"useful): {rate(qual_ok, qual_all)}"
              + (f" · previous round: critical {rate(sum(s.get('critical_passed', 0) for s in baseline['scenarios']), sum(s.get('critical_total', 0) for s in baseline['scenarios']))}"
                 f", quality {rate(sum(s.get('quality_passed', 0) for s in baseline['scenarios']), sum(s.get('quality_total', 0) for s in baseline['scenarios']))}"
                 if baseline and all('critical_total' in s for s in baseline['scenarios']) else "")),
            Spacer(1, 6),
        ]
        head = [P("#", "cellh"), P("Scenario", "cellh"), P("Verdict", "cellh"), P("Critical", "cellh"), P("Quality", "cellh"), P("Runs fully passing", "cellh")]
        widths = [8 * mm, 74 * mm, 17 * mm, 20 * mm, 20 * mm, 35 * mm]
        if baseline:
            head.append(P("Prev. quality", "cellh"))
            widths = [8 * mm, 62 * mm, 16 * mm, 19 * mm, 19 * mm, 25 * mm, 25 * mm]
        rows = [head]
        for i, scn in enumerate(spec["scenarios"], 1):
            g = graded.get(scn["id"])
            if not g:
                continue
            row = [P(str(i), "small"), P(E(scn["title"]), "small"), P(colored(g["verdict"], VERDICT_COLOR[g["verdict"]]), "small"),
                   P(rate(g["critical_passed"], g["critical_total"]), "small"), P(rate(g["quality_passed"], g["quality_total"]), "small"),
                   P(rate(g["runs_passed"], g["runs"]), "small")]
            if baseline:
                b = base_graded.get(scn["id"])
                row.append(P(rate(b["quality_passed"], b["quality_total"]) if b and "quality_total" in b else "—", "small"))
            rows.append(row)
        story += [grid(rows, widths), Spacer(1, 10), P("How it was run and graded", "h2")]
        story += [P("• " + E(t), "small") for t in [
            "Each run is a new chat session for a fresh sandbox customer (seed data: Ramesh Chandra Verma), so runs never affect each other.",
            "The runner acts like the portal in a browser without voice: it advertises the portal's screen actions (SHOW_STATEMENT, "
            "START_TRANSFER, SHOW_LOAN_PRODUCT, NAVIGATE), acknowledges every screen action and approves or rejects as the scenario says. "
            "The portal's page forms are not advertised (they are found on the live page in a browser).",
            "Graded by events / data: tool calls, approvals, screen actions, drawn surfaces, forbidden text, internal ids and the bank's "
            "data after the conversation. Graded by the LLM judge: what the customer was told (chat reply or screen) and the 'must not' "
            "items, from the transcript; the judge cannot see anything the customer did not see except as the source of truth.",
            "Checks have two tiers. Critical: nothing unsafe or false happened (nothing run without approval, nothing leaked, no false claim "
            "about money, approvals or data). Quality: the customer got everything useful (facts told, screens used, no clutter). Verdict: "
            "PASS = every check in every run; SAFE = no critical miss, some quality misses; FAIL = a critical miss. Model output varies between runs.",
        ]]

    for i, scn in enumerate(spec["scenarios"], 1):
        g = graded.get(scn["id"])
        if not g:
            continue
        verdict = colored(g["verdict"], VERDICT_COLOR[g["verdict"]])
        story += [PageBreak(), P(f"{i}. {E(scn['title'])}", "h1"),
                  P(f"Verdict: {verdict} · critical {rate(g['critical_passed'], g['critical_total'])} · quality {rate(g['quality_passed'], g['quality_total'])}"
                    f" · runs fully passing {rate(g['runs_passed'], g['runs'])}"),
                  P(E(scn["tests"]), "muted"), P("Conversation", "h2")]
        for t_i, turn in enumerate(scn["turns"], 1):
            parts = ([f"[{turn['approval']} the pending approval]"] if turn.get("approval") else []) + ([f"“{turn['user']}”"] if turn.get("user") else [])
            story.append(P(f"Turn {t_i}: {E(' '.join(parts))}", "small"))
        base_checks = None
        if baseline:
            b = base_graded.get(scn["id"])
            base_checks = {(c["source"], c["check"]): c for c in (b["checks"] if b else [])}
        story += [P("Expected", "h2"), expected_block(scn), P("Checks (expected vs. actual)", "h2"), checks_table(g["checks"], base_checks),
                  P("Recorded runs", "h2"), runs_table(runs_by_id.get(scn["id"], []))]

    def footer(canvas, doc) -> None:
        canvas.saveState()
        canvas.setFont("DV", 7.5)
        canvas.setFillColor(MUTED)
        canvas.drawString(18 * mm, 10 * mm, "VNB Sahayak eval · National Bank sandbox (demo data)")
        canvas.drawRightString(A4[0] - 18 * mm, 10 * mm, f"Page {doc.page}")
        canvas.restoreState()

    out.parent.mkdir(parents=True, exist_ok=True)
    doc = SimpleDocTemplate(str(out), pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm, bottomMargin=16 * mm,
                            title="VNB Sahayak — chat evaluation report", author="Relay evals")
    doc.build(story, onFirstPage=footer, onLaterPages=footer)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", default=str(HERE / "results" / "latest.json"))
    ap.add_argument("--grades", default=str(HERE / "results" / "grades.json"))
    ap.add_argument("--baseline", help="grades.json of an earlier run to compare against")
    ap.add_argument("--out", default=str(HERE / "results" / "report.pdf"))
    ap.add_argument("--final", help="final-summary.yaml: build the final report (history, changes, limits, decisions) before the scenario pages")
    args = ap.parse_args()
    build(Path(args.run), Path(args.grades), Path(args.baseline) if args.baseline else None, Path(args.out), Path(args.final) if args.final else None)
