# WarmthGrid

**Predict the need. Position the resources. Protect the vulnerable.**

WarmthGrid is a winter-relief coordination platform for a night-shelter coordinator at an urban relief NGO in Delhi. On a cold night it answers, in under a minute: *which winter-protection resources does each location need, what does it actually have, and what should move where before nightfall, and why?*

It plans eight resource categories through one stock, demand and allocation framework: blankets and quilts, sleeping mats (reusable), and jackets and coats, sweaters and thermal wear, socks, winter caps, gloves, shawls and scarves (issued to individuals). Food, medicines, heaters and fuel are out of scope.

It combines:
- a live Open-Meteo forecast;
- field headcounts and inventory, each value tagged with how far it can be trusted;
- an explainable priority score;
- per-location, per-resource daily requirements with documented planning assumptions;
- a stock ledger per site, resource and size (usable, reserved, quarantined, incoming) with immutable movement events;
- a staged mixed-integer linear programme over `x[source, destination, resource]` (SciPy / HiGHS), tested at low, base and high demand;
- a comparison against two conventional strategies;
- four AI agents built with **Strands Agents** (AWS's open-source agent SDK), running a local open-weight model.

The optimiser decides every quantity. Code checks decide whether a plan stands. A human approves every dispatch. Approval reserves source stock, dispatch moves it out of the source into transit, and only the quantity actually received is added at the destination; damaged items are quarantined and missing items are closed only by an authorised reconciliation.

Team Nexora · Winter Hacks 2026 (WeMakeDevs × AWS Builder Center)

> **SIMULATED DATA — NOT VERIFIED FIELD OBSERVATIONS.** Shelter, street-site and inventory figures are a clearly labelled simulated Delhi pilot dataset at real neighbourhood coordinates. They are not DUSIB records and do not describe real operating shelters.

![Overview](docs/screenshots/overview.png)

## Data modes

The top-bar **Data** menu switches between two modes. Records from one mode never appear in the other.

| Mode | Option | Weather | Shelters, people, stock |
|---|---|---|---|
| **LIVE** | Live data | Real Open-Meteo forecast | Real records only: the 382 DUSIB night shelters and their reported night counts, plus your team's field reports and blanket counts. Blanket stock stays **unknown** until someone counts it; a shelter stays off the map until a coordinator enters its position. |
| DEMO (default) | Real forecast, demo sites | Real Open-Meteo forecast | Simulated Delhi pilot sites, labelled on every page |
| DEMO | Scenarios A, B, C | Simulated: normal winter, severe cold wave, inventory disruption | Simulated pilot sites |

Live mode never infers blanket stock or street homelessness from shelter occupancy, and simulated shortages are never attached to real shelters. A run or plan made in one mode cannot be dispatched from the other. "Restore demo data" in Settings leaves real records, counts, positions and plans alone. Sources and terms: [docs/DATA_SOURCES.md](docs/DATA_SOURCES.md).

## Multi-resource planning

| Step | What happens | Where |
|---|---|---|
| Catalogue | 8 resources, each REUSABLE or ISSUED, with unit, sizes, issue policy and a transport load factor | `GET /v1/resources`, `backend/app/engines/resources.py` |
| Requirements | Reusable: `ceil(occupancy × coverage) + reserve`. Issued: `eligible × policy − confirmed issues in the last 7 days`. Weather rules (cold, wind, rain) are a table labelled **PLANNING ASSUMPTION — NOT AN OFFICIAL STANDARD** and each change is explained | Gap radar, `GET /v1/resource-requirements` |
| States | CRITICAL SHORTAGE · MODERATE SHORTAGE · ADEQUATE · SURPLUS · UNKNOWN · STALE per site and resource; a site takes its worst essential resource | Gap radar, Overview |
| Inventory | Usable = on hand − reserved − quarantined; provenance, last count and movement history | Inventory page, `GET /v1/inventory` |
| Optimiser | Stage 1 severity-weighted fulfilment with fairness floors (relaxation reported), stage 2 load-km, stage 3 fewest routes. No substitution between resources; stale, unknown and quarantined stock is never used. Compared per resource with nearest-source and proportional baselines on identical inputs | Optimiser, `POST /v1/optimizations/multi` |
| Dispatch | One plan, many resource lines: propose → approve (reserve) → dispatch (in transit) → confirm received good/damaged → reconcile missing as returned or lost | Dispatch, `POST /v1/dispatches/multi` |

Existing blanket stock was migrated into the ledger idempotently on start-up (one `MIGRATED` movement per site); the original blanket-only optimiser and plans still work alongside. Scenarios D (sudden population increase), E (delayed incoming stock) and F (warehouse stock loss) were added to A–C.

## What runs where

| Component | Open source? | What it does here | Verified |
|---|---|---|---|
| **Strands Agents** 1.70 (AWS, Apache-2.0) | Yes | Supervisor, Field Intelligence, Optimiser and Verifier agents with real tool calls | Yes: real runs on Qwen, locally and inside a local Lambda |
| **AWS SAM CLI** 1.175 (AWS, Apache-2.0) | Yes | Builds the three Lambda container images and runs them locally (`sam local start-api`, `start-lambda`, `invoke`) | Yes: the full agent run, API and scheduled refresh |
| **AWS Lambda Python base image** (`public.ecr.aws/lambda/python:3.12`) | Free image | The same runtime the cloud Lambdas use | Yes, locally |
| **Amazon DynamoDB Local** 2.6 (AWS, free) | Free local edition | The real DynamoDB code path: single table, conditional writes, transactions, TTL | Yes: integration tests and the local Lambdas |
| **Ollama** + **Qwen3 4B Instruct 2507** (Apache-2.0) | Yes | Local model behind Strands; about 2.3 s per answer, 4 GB, all on the GPU | Yes |
| **LocalStack** 2026.12 (AWS emulator, free Hobby plan, needs an auth token) | Emulator | S3 snapshots and approved plans, SNS notices, an EventBridge rule that triggers the scheduled refresh | Yes, **emulated** on this Mac: `docs/aws/localstack_evidence_2026-12-18.json` |
| AWS cloud: API Gateway, Lambda, DynamoDB, S3, SNS, EventBridge, Secrets Manager, Bedrock, Amplify | No | Defined in `infra/template.yaml` and `amplify.yml` | **Not deployed.** The template passes `sam validate --lint` and cfn-lint only |

**Not deployed to AWS.** No AWS account was activated for this project, and nothing in this repository claims a cloud deployment. S3, SNS and EventBridge run against LocalStack, an emulator on this Mac; Bedrock is not exercised. The three environments (SAM local, LocalStack, AWS cloud) are explained in [docs/AWS_DEPLOYMENT_GUIDE.md](docs/AWS_DEPLOYMENT_GUIDE.md).

## The agents

| Agent | Job | Tools (typed, read-only, built on the existing engines) |
|---|---|---|
| Supervisor | Plans the run | `get_situation` |
| Field Intelligence | Weather, stock, freshness, conflicts, provenance | `get_weather`, `get_data_quality`, `get_field_reports` (field text is fenced as untrusted data), `get_resource_requirements` |
| Optimiser | Runs the MILP at three demand levels and explains the pick | `run_optimiser`, `get_allocation`, `compare_strategies`, `compare_demand_levels`, `get_multi_resource_plan` (latest stored multi-resource run) |
| Verifier | Challenges the result | `get_check_results`, `get_agent_claims` |

Rules the code enforces, whatever a model says:
- Models never set quantities, change stock or approve anything.
- 15 plan checks, plus 10 multi-resource checks and a check that no text claims stock moved or a human approved, decide the verdict. A rejected plan cannot be dispatched by any route.
- Every step has step, tool-call and time limits, one retry and cancellation. If the model is unavailable, the step falls back to a deterministic answer that is labelled as such.
- Every model call, tool call, validation, retry and error is stored as an event. The **Agent command centre** page shows only those stored events.

Measured on this Mac (Apple M5, 16 GB):
- A full four-agent run takes 65–86 s.
- Benchmark of 5 tasks × 3 runs: 93.3 % pass, 100 % tool use, 100 % valid structured output.
- Details: [docs/benchmarks/](docs/benchmarks/).

Known limit: the checks catch wrong numbers, wrong counts and claims of approval. They don't catch a wrong comparison written in words.

## Quick start (no AWS account or credentials)

Requirements: Python 3.12, Node 22, Ollama.

```bash
brew install ollama && ollama serve
```

```bash
ollama pull qwen3:4b-instruct
```

```bash
cd backend && python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt -r requirements-dev.txt
```

```bash
cd backend && .venv/bin/uvicorn app.main:app --port 8787
```

```bash
cd web && npm install && npm run dev
```

Open http://localhost:3000 and sign in. The local test accounts are `admin@`, `coordinator@`, `field@` and `viewer@example.org`. Their password is `WG_DEMO_USER_PASSWORD` in `backend/.env`, which git ignores. Admins and coordinators set up an authenticator app at first sign-in.

Without Ollama the app still works: every agent step uses its labelled deterministic fallback.

## Run the Lambdas locally with AWS SAM (no AWS account)

Requires Docker Desktop and the SAM CLI (`brew install aws-sam-cli`). The script starts DynamoDB Local, creates the table, builds the images and writes a git-ignored local copy of the template that points at this Mac:

```bash
./infra/local/up.sh
```

Then, each in its own terminal:

```bash
cd infra && sam local start-lambda -t .aws-sam/build/template.local.yaml --port 3001 --warm-containers LAZY
```

```bash
cd infra && sam local start-api -t .aws-sam/build/template.local.yaml --port 3005 --warm-containers EAGER
```

```bash
cd web && WG_API_URL=http://127.0.0.1:3005 WG_INTERNAL_API_KEY="$(cat ../infra/.aws-sam/build/local-internal-key.txt)" NEXT_DIST_DIR=.next-sam npx next dev --port 3002
```

Open http://localhost:3002. What happens when you start an agent run:
1. The API Lambda saves the run in DynamoDB Local.
2. It hands the run to `WorkflowFunction` through an asynchronous invoke on `sam local start-lambda` and answers at once.
3. The worker runs the four Strands agents against Ollama.
4. The page updates as events arrive.

Docker Desktop's socket is not the default one SAM looks for. If SAM says it can't find Docker, run:

```bash
export DOCKER_HOST=unix://$HOME/.docker/run/docker.sock
```

## S3, SNS and EventBridge on LocalStack (no AWS account)

Needs a free LocalStack account and its auth token, saved to a git-ignored file:

```bash
sh infra/local/save_localstack_token.sh
```

```bash
docker compose -f infra/local/docker-compose.yml --profile localstack up -d localstack
```

```bash
backend/.venv/bin/python infra/local/localstack_setup.py
```

Add the `WG_*` lines it prints to `backend/.env` and restart the API. The EventBridge rule then fires every 5 minutes and the API refreshes whichever sources are due, writes a snapshot to S3 and sends an SNS alert on bad nights. Approving a dispatch archives the plan to S3 and publishes a notice. Coordinators see every call, labelled "Emulated by LocalStack", under Data Quality, AWS services. Details: [docs/AWS_DEPLOYMENT_GUIDE.md](docs/AWS_DEPLOYMENT_GUIDE.md).

## Tests

```bash
cd backend && .venv/bin/pytest
```

```bash
cd backend && WG_TEST_DYNAMODB_ENDPOINT=http://localhost:8010 .venv/bin/pytest tests/test_dynamodb_local.py
```

```bash
cd web && npx playwright install chromium && npm run test:e2e
```

Agent evaluation: 49 cases (normal, missing, stale, conflicting and malicious input, source and tool failure, broken or slow model, invented figures, infeasible allocation, and 14 multi-resource cases such as substitution attempts, damaged or stale stock, partial and duplicate delivery). They run in deterministic mode inside pytest. To run them on the real model and write measured results to `docs/evals/`:

```bash
cd backend && .venv/bin/python -m evals.run --provider ollama --offline
```

Latest results (18 Dec 2026, details in [docs/TEST_REPORT.md](docs/TEST_REPORT.md)):
- **Backend:** 358 passed, 8 skipped (281 before the multi-resource upgrade). The skipped tests need DynamoDB Local or LocalStack; with both running: 366 passed, 0 skipped. The upgraded Lambdas were also run end to end on SAM local (eight-resource dispatch through the API Lambda).
- **Browser (Playwright + axe):** 55 passed, 1 skipped (the opt-in screenshot refresh).
- **Agent evaluation:** deterministic 49/49. Qwen3 4B 47/49: both failures were a false positive in the evaluation harness's own claim pattern, now fixed and tested; both cases pass on re-run. A full re-run on 19 Dec after the overnight fixes passed 49/49. Details in [docs/AGENT_EVALUATION.md](docs/AGENT_EVALUATION.md).
- **Load (local only):** 20 users for 60 s, 0 failures, p95 66 ms.

## Optimisation experiments

The Optimiser page has **Run experiment** (or `POST /v1/optimizations/experiment`). It gives the same inputs to nearest-source, proportional, the MILP, the robust worst-case pick and a CVaR-MILP. Each plan is scored on 300 sampled nights of uncertain demand and stock, and the page reports one-at-a-time parameter sensitivity. Each result carries an input digest and a seed, so it can be repeated exactly. Method and measured results: [docs/OPTIMISATION_METHODOLOGY.md](docs/OPTIMISATION_METHODOLOGY.md).

## Documentation

- [ARCHITECTURE.md](ARCHITECTURE.md): system design, agents, data model, optimiser formulation, security model
- [docs/STATUS.md](docs/STATUS.md): what is done, evidence, next steps and blockers
- [docs/MULTI_RESOURCE_DELIVERY_REPORT.md](docs/MULTI_RESOURCE_DELIVERY_REPORT.md): the multi-resource upgrade, feature by feature, with formulas and test evidence
- [docs/DEMO_SCRIPT.md](docs/DEMO_SCRIPT.md): the three-minute demo
- [docs/TEST_REPORT.md](docs/TEST_REPORT.md) · [docs/SECURITY_REVIEW.md](docs/SECURITY_REVIEW.md) · [docs/HACKATHON_WRITEUP.md](docs/HACKATHON_WRITEUP.md)
- [docs/OPERATIONS.md](docs/OPERATIONS.md): health and metrics, what each alert means, backup and a tested restore, incidents
- [docs/AWS_DEPLOYMENT_GUIDE.md](docs/AWS_DEPLOYMENT_GUIDE.md) · [docs/DATA_SOURCES.md](docs/DATA_SOURCES.md)
- [docs/OPTIMISATION_METHODOLOGY.md](docs/OPTIMISATION_METHODOLOGY.md) · [docs/AGENT_EVALUATION.md](docs/AGENT_EVALUATION.md) · [DEVELOPMENT_STATUS.md](DEVELOPMENT_STATUS.md) (acceptance checklist)
- [docs/COMPLETION_REPORT.md](docs/COMPLETION_REPORT.md) (per-feature status) · [docs/PRIVACY_AND_RETENTION.md](docs/PRIVACY_AND_RETENTION.md)

## Repository layout

```
backend/   FastAPI app, engines, agents (Strands), repository (memory | DynamoDB), Lambda handlers, pytest, evals/
web/       Next.js app (Tailwind v4, Motion, ECharts, MapLibre), Playwright e2e
infra/     AWS SAM template, samconfig, local/ (DynamoDB Local compose file, local template script)
docs/      status, benchmarks, agent evaluation results, screenshots, test report, security review, demo script, write-up
```
