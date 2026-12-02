# UI action latency in a turn

How long it takes from the user's message until a UI action (a screen opens, a table or form is drawn) is
requested, what happens in between, and whether that matches expectations. Measured on the National Bank
agent with the instrumentation added to the runtime (`relay_model_round_seconds`, `relay_tools_round_seconds`,
`relay_turn_model_rounds`, `relay_turn_queue_wait_seconds`; see `docs/operating-the-gateway.md`).

## What happens in a turn that ends in a UI action

A UI action is never produced by a separate "UI generator". It is a **tool call the model makes**, so it
waits for the model rounds before it.

```
user message
  │  queue wait                          ~0 ms (turn.queue_wait_ms)
  ▼
model round 1  (~1.3 s)  ── asks for data tools (e.g. get_my_context)
  ▼
tool round 1   (~16 ms – 0.6 s, parallel calls overlap)
  ▼
model round 2…N (~1.3 s each)  ── the round that writes the UI call
  ▼
ACTION_REQUESTED  ◄── the UI action leaves the gateway here
  ▼  (the app acknowledges: ACTION_APPLIED / ACTION_FAILED)
model round N+1 (~1.3–2 s) ── writes the reply text
  ▼
RESPONSE_COMPLETED → TURN_COMPLETED
```

Three kinds of UI action behave slightly differently:

| Action | What it is | Where its time goes |
|---|---|---|
| Screen action (`SHOW_STATEMENT`, `SHOW_LOAN_PRODUCT`, `NAVIGATE`) | The app's own advertised action; a few arguments | The model round that calls it. Output is small (about 35 tokens), so the round is a normal ~1.3 s |
| `PRESENT_UI` (model-drawn table, comparison, form) | The model writes the whole surface as JSON arguments | The same round, but the output is larger (about 180 tokens), so the round is slower (~2.1 s) |
| Tool-bound form submit | User submits, which counts as approval | Not measured here (the eval approves through the API) |

## Measured numbers

Source: 25 chat runs (5 scenarios × 5 runs), `gpt-5.4-mini`, reasoning off, gateway and tools on localhost.
The raw run is `examples/national-bank/evals/results/latency-baseline/run.json`.

| Action | Samples | Turn start → UI requested (median, range) | Model rounds before it | UI requested → turn ends |
|---|---|---|---|---|
| `SHOW_STATEMENT` | 7 | **1.5 s** (1.2 – 3.5 s) | 1 | 1.5 s |
| `NAVIGATE` | 1 | 2.1 s | 2 | 2.9 s |
| `PRESENT_UI` | 4 | **3.8 s** (3.5 – 4.5 s) | 2 | 1.6 s |
| `SHOW_LOAN_PRODUCT` | 4 | **4.7 s** (4.3 – 5.3 s) | 3 | 1.8 s |

Other numbers behind it:

- A model round: median 1.35 s, p95 2.0 s, worst 7.2 s. A tool round: median 16 ms, p95 0.6 s.
- A `PRESENT_UI` round: median 2.1 s (4 samples) against 1.3 s for an ordinary round.
- The UI is requested **before** the reply text finishes: the screen changes about 1.5 – 1.8 s before the turn ends.
- 92% of turn time is model calls and 8% is tools. Time to first reply text is longer than the UI time
  (6.5 s in the loan example, with the UI requested at 5.1 s).

## Is it as expected?

There is **no written latency target for UI actions** in the repo, so "expected" here is a reference I chose:
under about 2 s feels immediate, up to about 4 s is acceptable for an assistant that looks things up, and
beyond that the user starts to wonder whether anything is happening.

| Action | Against that reference |
|---|---|
| `SHOW_STATEMENT` | Fine. One model round, requested in about 1.5 s |
| `NAVIGATE` | Fine, but one sample only |
| `PRESENT_UI` | Borderline. 3.8 s, with a larger output per round |
| `SHOW_LOAN_PRODUCT` | Slow. 4.7 s, because the model first fetches context, then the recommendation, then opens the screen |

The runtime is behaving as designed: nothing waits in the queue, tools are fast, calls run in parallel, and
the UI goes out before the final reply. The delay is the **number of model rounds** before the UI call, so
it grows with how much the model looks up first. It is not a defect in the action path.

## Limits of these measurements

- **The browser is not included.** The eval runner acknowledges every action immediately (0 – 30 ms). Real
  time from `ACTION_REQUESTED` to pixels on screen (SDK delivery, navigation, render, data fetch on the new
  page) is not measured. To measure it, record the time between the SDK receiving the action and the app
  reporting it applied, in a real browser.
- Text chat only. Voice adds speech recognition, endpointing and speech synthesis.
- Small samples (4 for `PRESENT_UI` and `SHOW_LOAN_PRODUCT`, 1 for `NAVIGATE`). Treat them as indicative.
- One model and one run date; model latency varies by time of day and provider load. The worst round was 7.2 s.
- The gateway and tools run on the same machine, so network time to a remote tools service is not included.

## What would shorten it

1. **Fewer rounds before the UI call.** Put the customer context in the first model call instead of fetching it
   with a tool (`get_my_context` ran in 17 of 48 turns), and let the model call a data tool and the UI action
   in the same round. Each avoided round saves about 1.3 s.
2. **Smaller `PRESENT_UI` output.** Ask for fewer columns or rows, or open a page that already exists
   (a screen action) instead of drawing a table.
3. **Tail latency.** `RELAY_OPENAI_HEDGE_AFTER_SECS` (see the operator guide) re-sends a model request that has
   not produced a first chunk in time. It targets the worst rounds, such as the 7.2 s one.
4. **A faster model**, if quality allows. The model is by far the largest share of the time.

## How to re-measure

```bash
docker compose -f infra/docker/docker-compose.yml up -d --build gateway vnb-tools
.venv/bin/python examples/national-bank/evals/run_scenarios.py --repeat 5 --out <dir>/run.json
```

Each run records `ACTION_REQUESTED`, `ACTION_APPLIED` and the `model.round_ms` / `tools.round_ms` /
`turn.model_rounds` metrics with timestamps, so the table above can be rebuilt. In Prometheus, compare
`relay_model_round_seconds`, `relay_tools_round_seconds` and `relay_turn_model_rounds`.
