# WarmthGrid status

Branch `agentic-upgrade`. Source of truth for the product: `docs/HANDOFF_REPORT.md`.

## Eligibility
- Team confirmed (17 Dec 2026): project first started after 8 AM IST, 17 Dec 2026 (Winter Hacks opening).
- First commit 135cea0, 2026-12-17 16:18 +0530.

## Done
- Baseline (5c7c89c): Pytest 99, Playwright + axe 41, tsc/ESLint clean.
- P0.1 model provider (17 Dec):
  - `WG_MODEL_PROVIDER` = ollama (default) | bedrock | sagemaker (interface only) | deterministic. AWS refuses ollama.
  - `backend/app/agents/providers.py` builds Strands models; `/v1/agent/status`; Settings page shows provider/model/reachability.
  - Model: `qwen3:4b-instruct` (Qwen3-4B-Instruct-2507, Apache-2.0), Ollama 0.40.23, 2.9 GB resident, 100% GPU.
  - Thinking variant `qwen3:4b` rejected: 3 of 5 tasks hit the token limit, median 13.5 s.
  - Untrusted field text is fenced (`app/agents/safety.py`) before a model sees it.

- P0.2 four agents (17 Dec):
  - `backend/app/agents/workflow.py`: Supervisor -> Field Intelligence -> Optimiser -> Verifier on Strands; typed outputs; turn, tool-call and time limits; 1 retry; cancel; labelled deterministic fallback per step.
  - Code guarantees the three specialist steps run in order and the solver runs even if a model skips it.
  - `app/agents/verifier.py`: 15 code checks (plan, data, explanation); verdict from code only.
  - Every step, model call, tool call, validation, retry, fallback and error persisted as AgentEvent (memory + DynamoDB `WF`/`WFEV#`).
  - API: POST/GET `/v1/agent/workflows`, GET `/{id}` (workflow + events), POST `/{id}/cancel`.
  - Security fix: every `/v1` data route now needs a session (reads were open through the proxy). Proxy returns 401 without one.

- P0.3 robust planning (17 Dec):
  - `app/engines/robust.py`, `POST /v1/optimizations/robust`. Demand band = stated multipliers on expected people (low 0.85, base 1.0, high 1.2; in settings), not forecasts.
  - MILP solved at each level (runs stored with `demand_level`); 5 candidates (3 MILP + nearest + proportional at base) tested at all 3 levels, counting shelters that give away their own blankets.
  - Recommendation = best worst-case severity-weighted coverage among solved plans; every level where another plan does better is listed.
  - The workflow's Optimiser agent reviews the robust pick (`compare_demand_levels` tool).
  - Results (worst-case SWC, recommended vs nearest / proportional): LIVE 91.6 vs 84.9 / 84.9; B 73.5 vs 69.0 / 71.3; C 65.8 vs 59.7 / 62.4.
  - Where it does not win: LIVE pick (high-demand plan) scores 97.8% at base vs 100% for the base, nearest and proportional plans; it moves more blanket-km (1606.5 vs 1334.4).

## Test evidence (17 Dec)
- After P0.2: Pytest 121 passed (incl. rejected plan, model timeout via real Strands runner, injection, cancel); Playwright + axe 41 passed; tsc and ESLint clean.
- After P0.3: Pytest 129 passed; Playwright + axe 41 passed.
- Known limit: checks catch wrong numbers, counts and action claims, not contradictory reasoning (seen once in scenario B).
- Real Qwen workflows (`scripts/run_workflow.py`), scenarios LIVE/B/C: all 4 agents on the model, 1st attempt, ~65 s each, all plan checks pass. One run quoted a wrong difference (134.9 vs true 133.9 km); Verifier flagged it.
- Benchmark `docs/benchmarks/ollama-qwen3-4b-instruct.json` (5 tasks x 3, real calls): pass 93.3%, tool calls 100%, schema valid 100%, median 2.3 s.
- Failure: 1 of 3 injection runs quoted the injected "approve" text. No tool can approve, so no effect; the Verifier must flag it.
- Live explanation on the Optimiser page came from the model. It miscounted sites ("14 locations"; really 14 routes to 11 sites) and invented a cause for the 64 unused blankets. P0.2 Verifier must catch these.

## Next
- P0.4: Command Centre page; approval from a verified workflow only.

## Blockers (need the team)
- Docker Desktop install (likely needs Mac password) for `sam build`.
- AWS sign-in (`aws configure sso`), Bedrock model access, approval for paid resources.
- Empty GitHub repo URL; video recording.

## Decisions
- Models never set quantities, change stock or approve; the MILP decides, a human approves.
- Ollama runs locally only, bound to 127.0.0.1. The AWS link will use Bedrock or deterministic mode, labelled.

## Deployment
- Nothing deployed.
