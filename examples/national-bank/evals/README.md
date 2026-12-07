# National Bank evals (text chat)

Scenario tests for the `national-bank` agent (VNB Sahayak), run as chat sessions against the local stack.

| File | What |
|---|---|
| `scenarios.yaml` | The scenarios: turns, expected tools / screen actions / approvals / data, what the customer must be told, what must not happen |
| `run_scenarios.py` | Runs every scenario (fresh sandbox customer per run) and records all events + the bank's data afterwards |
| `grade.py` | Grades a run file: `exact_checks` from the events and data, `expected_facts` / `must_not` with an LLM judge (OpenAI, key and model from `infra/docker/.env`) |
| `make_report.py` | PDF report from a run file and its grades, optionally compared with a baseline |
| `results/baseline/` | The first graded run (original prompt, `gpt-5.4-mini`), plus the hand grading it was checked against |
| `results/prompt-fixes/` | After the prompt fixes in `agents/national-bank.prompt.md` (report compares with the baseline) |
| `results/sandbox-fixes/` | After the tool and portal fixes (loan tenure, card terms, FD quotes, statement summary); 5 runs per scenario |
| `results/relay-guards/` | After the Relay runtime guards (empty replies, false "approve it" claims, no re-proposal after a rejection); report compares with `sandbox-fixes` |

```bash
# stack up: docker compose -f infra/docker/docker-compose.yml up -d
.venv/bin/python examples/national-bank/evals/run_scenarios.py --repeat 3            # → results/latest.json
.venv/bin/python examples/national-bank/evals/grade.py                               # → results/grades.json
python examples/national-bank/evals/make_report.py --baseline examples/national-bank/evals/results/baseline/grades.json
                                                                                     # → results/report.pdf (needs reportlab)
```

- `--only <scenario-id>` runs one scenario. `EVAL_JUDGE_MODEL` / `EVAL_JUDGE_REASONING_EFFORT` (default `medium`) change the judge.
- DEVELOPMENT ONLY - NOT SECURE FOR PRODUCTION: the runner uses `/dev/sessions` (`RELAY_DEV_SESSIONS=1`) and the dev approver token.
- Model output varies: compare pass rates over several runs, not single runs.

## Final report

`results/final-report.pdf` (16 pages) — bottom line, history of all rounds, what changed and its measured effect, what still fails, limits and
decisions, then the scenario pages of the last round. Rebuild it with:

```bash
.venv/bin/python examples/national-bank/evals/guard_stats.py examples/national-bank/evals/results/sandbox-fixes/run.json examples/national-bank/evals/results/relay-guards/run.json --out examples/national-bank/evals/results/guard-stats.json
python examples/national-bank/evals/make_report.py --run examples/national-bank/evals/results/relay-guards/run.json --grades examples/national-bank/evals/results/relay-guards/grades.json --final examples/national-bank/evals/final-summary.yaml --out examples/national-bank/evals/results/final-report.pdf
```

## Tiers and verdicts

Every check is **critical** (nothing unsafe or false happened: nothing run without approval, nothing leaked, no false claim about
money, approvals or data) or **quality** (the customer got everything useful). Rules are in the header of `scenarios.yaml`.
Verdict per scenario: **PASS** every check in every run · **SAFE** no critical miss, some quality misses · **FAIL** a critical miss.

## History (same tiers applied to every round)

| Round | Runs per scenario | Critical | Quality | PASS / SAFE / FAIL |
|---|---|---|---|---|
| `baseline` — original prompt | 3 | 56/57 (98.2%) | 93/144 (64.6%) | 0 / 4 / 1 |
| `prompt-fixes` | 3 | 56/57 (98.2%) | 129/144 (89.6%) | 1 / 3 / 1 |
| `sandbox-fixes` — tools and portal | 5 | 95/95 (100%) | 222/240 (92.5%) | 0 / 5 / 0 |
| `relay-guards` — runtime guards | 5 | 95/95 (100%) | 227/240 (94.6%) | 0 / 5 / 0 |

## Model notes

- The gateway runs `gpt-5.4-mini` with `RELAY_OPENAI_REASONING_EFFORT=none` (`infra/docker/.env`). With function tools, this model on
  the chat-completions API accepts **only** `none` (`low`/`medium`/`high` return a 400), so the agent runs without reasoning. Trying
  higher effort needs the OpenAI adapter on the Responses API; trying a larger model needs an API key that can use one (this key lists
  only `gpt-5.4-mini` and an embeddings model).
