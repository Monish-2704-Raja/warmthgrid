# WarmthGrid status

Branch `stage-completion` (from agentic-upgrade c4703a9). Product background: `docs/HANDOFF_REPORT.md` (pre-agent); current design: README, ARCHITECTURE.

## Eligibility
- Team confirmed (17 Dec 2026): started after 8 AM IST, 17 Dec 2026 (Winter Hacks opening). First commit 135cea0, 2026-12-17 16:18 +0530.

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
  - Results (worst-case SWC, recommended vs nearest / proportional): LIVE 91.5 vs 84.9 / 84.9; B 73.5 vs 69.0 / 71.3; C 63.9 vs 59.7 / 62.4. Only plans feasible at today's estimate are recommended (fix 17 Dec: C's low-demand plan over-drew S1/S5 and every C run was rejected).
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
- P0.6 in progress (17 Dec): scans clean (Bandit 0 med/high; pip-audit, npm audit 0; cfn-lint clean; gitleaks: 1 test-only key in 5c7c89c, now random per run, allowlisted). CI adds Bandit + gitleaks. Compose stack (private API, internal key) built and signed in for real. 25 agent eval cases (`backend/evals`, in pytest deterministic). Docs: security review, write-up (AI tools incl. Claude) rewritten.
- Stage 2 live data (18 Dec): connector framework (`app/connectors/`, refresh history, health, provenance), Open-Meteo, SACHET and DUSIB live (DUSIB reuse approved by team 18 Dec; 382 shelters, 2 live cycles, no personal data stored); `/v1/sources`, `/v1/alerts`, `/v1/shelter-occupancy`; Data Quality page shows sources and Delhi alerts. Details: `docs/DATA_SOURCES.md`.
- Stage 3 LIVE/DEMO separation (18 Dec): scenario `REAL` = real records only (382 DUSIB shelters imported; stock UNKNOWN until counted; unplaced sites off map and out of the MILP); demo reset keeps real data; coordinator can place a site and record a count from its detail panel. Details: DATA_SOURCES.md.
- Cedar (18 Dec): second authorisation layer on all role checks + audit and operations reads; deny by default; restricted sessions forbidden; denials audited; code/Cedar agreement test for every role x action.
- LocalStack (18 Dec, EMULATED): 2026.12.0 Pro, licence active. `app/services/cloud.py`: S3 snapshots + approved plans, SNS notices, EventBridge rule -> SQS -> API scheduled job (due sources only; nothing due = no snapshot/alert). Setup `infra/local/localstack_setup.py`; Data Quality "AWS services" panel; evidence `docs/aws/localstack_evidence_2026-12-18.json`; guide `docs/AWS_DEPLOYMENT_GUIDE.md`. Template: API Lambda may PutObject plans/* and Publish to the alert topic.
- CI fixed (18 Dec): e2e dist folder; Trivy pin v0.36.0, 3 findings accepted in `.trivyignore.yaml`.

## Test evidence
- Latest (18 Dec, LocalStack): Pytest 230 + 3 skipped (LocalStack round trip passes with WG_TEST_LOCALSTACK_URL); Playwright 46 (Cedar run); tsc, ESLint clean; sam validate --lint. Live: EB event -> 3 sources refreshed (DUSIB 382) in 51 s, snapshot + alert in S3/SNS, approval archived plan to S3 (AES256) + notice; panel checked in browser.
- Qwen eval (18 Dec): 25/25 (2 re-scored after harness wording fixes), schema valid 100%, median 67 s; `docs/evals/`.
- Local Lambda run WF-6E3B093646: ApiFunction -> async invoke -> WorkflowFunction (sam local start-lambda, 202) -> 4 Strands agents on Qwen via Ollama, 85.6 s, verified with warnings, 31 events in DynamoDB Local; shown on /command (web on SAM, port 3002). ScheduledFunction invoked: forecast refresh 1.3 s (S3/SNS not exercised).
- Real Qwen runs, scenarios LIVE/B/C: all 4 agents on the model, ~65 s, plan checks pass; a wrong number (134.9 vs 133.9 km) was flagged. Checks do not catch contradictory reasoning or wrong comparisons.
- Benchmark `docs/benchmarks/ollama-qwen3-4b-instruct.json` (5 tasks x 3, real calls): pass 93.3%, tool calls 100%, schema valid 100%, median 2.3 s. Cedar decision 31 µs.
## Next
- 8+ eval cases (33 total), shared rate limiter, backup/restore with a tested restore, load test.

## Blockers (need the team)
- Push approval for stage-completion; video recording.

## Decisions
- Models never set quantities, change stock or approve; the MILP decides, a human approves.
- No AWS account, no paid resources (team decision 17 Dec). Cloud template kept but not deployed; README says so.
- Ollama bound to 127.0.0.1; Lambda containers reach it via host.docker.internal (Docker Desktop).

## Deployment
- Nothing deployed to AWS. Runs locally only (uvicorn, or SAM local Lambdas + DynamoDB Local; S3/SNS/EventBridge emulated by LocalStack).
