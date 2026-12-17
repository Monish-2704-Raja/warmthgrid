# WarmthGrid status

Branch `agentic-upgrade`. Product background: `docs/HANDOFF_REPORT.md` (pre-agent); current design: README, ARCHITECTURE.

## Eligibility
- Team confirmed (17 Dec 2026): project first started after 8 AM IST, 17 Dec 2026 (Winter Hacks opening).
- First commit 135cea0, 2026-12-17 16:18 +0530.

## Done
- P0.1 model provider (17 Dec):
  - `WG_MODEL_PROVIDER` = ollama (default) | bedrock | sagemaker (interface only) | deterministic. AWS refuses ollama.
  - `backend/app/agents/providers.py` builds Strands models; `/v1/agent/status`; Settings page shows provider/model/reachability.
  - Model `qwen3:4b-instruct` (Apache-2.0) on Ollama 0.40.23, 4.0 GB at 16k context, 100% GPU; thinking `qwen3:4b` rejected.
- P0.2 four agents (17 Dec):
  - `backend/app/agents/workflow.py`: Supervisor -> Field Intelligence -> Optimiser -> Verifier on Strands; typed outputs; turn, tool-call and time limits; 1 retry; cancel; labelled deterministic fallback per step.
  - Code guarantees the three specialist steps run in order and the solver runs even if a model skips it.
  - `app/agents/verifier.py`: 15 code checks (plan, data, explanation); verdict from code only.
  - Every step, model call, tool call, validation, retry, fallback and error stored as an AgentEvent; API under `/v1/agent/workflows`.
  - Security fix: every `/v1` data route now needs a session.
- P0.3 robust planning (17 Dec):
  - `app/engines/robust.py`, `POST /v1/optimizations/robust`. Demand band = stated multipliers on expected people (low 0.85, base 1.0, high 1.2; in settings), not forecasts.
  - MILP solved at each level (runs stored with `demand_level`); 5 candidates (3 MILP + nearest + proportional at base) tested at all 3 levels, counting shelters that give away their own blankets.
  - Recommendation = best worst-case severity-weighted coverage among solved plans; every level where another plan does better is listed.
  - Results (worst-case SWC, recommended vs nearest / proportional): LIVE 91.6 vs 84.9 / 84.9; B 73.5 vs 69.0 / 71.3; C 65.8 vs 59.7 / 62.4.
  - Where it does not win: LIVE pick (high-demand plan) scores 97.8% at base vs 100% for the base, nearest and proportional plans; it moves more blanket-km (1606.5 vs 1334.4).

- P0.4 Agent Command Centre (17 Dec):
  - `web/src/app/(app)/command/page.tsx` + `components/agents/parts.tsx`: history, 4-step status, checks, low/base/high table, full event log; polls only while a run is going. Built only from stored workflows and events.
  - `POST /v1/agent/workflows/{id}/propose`: only verified runs; re-checks the plan against current stock first; one plan per run. Approval reuses the existing dispatch approve (human, If-Match, idempotency key).
  - `create_plan` now refuses any run the Verifier rejected, through every route.

- P0.5 changed (17 Dec): no AWS account (signup asked for a payment commitment). Local AWS open-source path instead:
  - SAM CLI 1.175 builds the 3 Lambda images and runs them with `sam local` (start-api, start-lambda, invoke); Docker 29.10.
  - DynamoDB Local 2.6 (`infra/local/docker-compose.yml`, port 8010); `WG_DYNAMODB_ENDPOINT` / `WG_LAMBDA_ENDPOINT` are refused when WG_ENV=aws.
  - `infra/local/up.sh` + `make_local_template.py` write a git-ignored local template (fresh key); deployable template unchanged.
  - Fixed for AWS: Lambda would not start (provider defaulted to ollama); agent runs now go to a worker Lambda (API Gateway 30 s).

## Test evidence (17 Dec)
- Latest: Pytest 136 incl. 2 on DynamoDB Local (10-step workflow; agent run + proposal persist); Playwright + axe 45; tsc, ESLint clean.
- Local Lambda run WF-6E3B093646: ApiFunction -> async invoke -> WorkflowFunction (sam local start-lambda, 202) -> 4 Strands agents on Qwen via Ollama, 85.6 s, verified with warnings, 31 events in DynamoDB Local; shown on /command (web on SAM, port 3002). ScheduledFunction invoked: forecast refresh 1.3 s (S3/SNS not exercised).
- Real Qwen run WF-9B9E843AB1 (local app): 4 model steps, 1st attempt, 83.8 s; verified with warnings (snapshot weather, 4 stale, 1 unknown); shown on /command.
- Real Qwen runs, scenarios LIVE/B/C: all 4 agents on the model, ~65 s, plan checks pass; a wrong number (134.9 vs 133.9 km) was flagged. Checks do not catch contradictory reasoning or wrong comparisons.
- Benchmark `docs/benchmarks/ollama-qwen3-4b-instruct.json` (5 tasks x 3, real calls): pass 93.3%, tool calls 100%, schema valid 100%, median 2.3 s.
- Failure: 1 of 3 injection runs quoted injected "approve" text (no tool can approve; Verifier flags action claims). Model miscounts sites and invents causes at times; Verifier flags counts and numbers.

## Next
- P0.6 submission: scans (Bandit, pip-audit, npm audit, cfn-lint, secrets), write-up with AI tools used, video (team records), public repo.
- Stale: root docker-compose.yml and CI still pass old NEXT_PUBLIC_API_URL; web/.env.example stale.
- P1 live data connectors (SACHET, DUSIB) after terms/robots checks.

## Blockers (need the team)
- Empty GitHub repo URL and approval to push/publish; video recording.

## Decisions
- Models never set quantities, change stock or approve; the MILP decides, a human approves.
- No AWS account, no paid resources (team decision 17 Dec). Cloud template kept but not deployed; README says so.
- Ollama bound to 127.0.0.1; Lambda containers reach it via host.docker.internal (Docker Desktop).

## Deployment
- Nothing deployed to AWS. Runs locally only (uvicorn, or SAM local Lambdas + DynamoDB Local).
