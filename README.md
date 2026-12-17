# WarmthGrid

**Predict the need. Position the resources. Protect the vulnerable.**

WarmthGrid is a winter-relief coordination platform for a night-shelter coordinator at an urban relief NGO in Delhi. On a cold night it answers one question in under a minute: *which blankets should move where before nightfall, and why?*

It combines a live Open-Meteo forecast, field headcounts and inventory, an explainable priority score, a mixed-integer linear programme (SciPy / HiGHS), a head-to-head comparison against two conventional strategies, and a read-only AI coordinator (Strands Agents on Amazon Bedrock). A human approves every dispatch, and stock moves only after delivery is confirmed.

Team Nexora · Winter Hacks 2026 (WeMakeDevs × AWS Builder Center)

> **SIMULATED DATA — NOT VERIFIED FIELD OBSERVATIONS.** Shelter, street-site and inventory figures are a clearly labelled simulated Delhi pilot dataset placed at real neighbourhood coordinates (OpenStreetMap). They are not DUSIB records and do not describe real operating shelters. The weather forecast is real (Open-Meteo) unless a simulated scenario is selected.

![Overview](docs/screenshots/overview.png)

## What it does

| Engine | What it does | Where |
|---|---|---|
| Weather intelligence | Open-Meteo forecast for Delhi with timeout, retries, a 15-minute cache, a last-good fallback and freshness flags. Classifies tonight as NORMAL / COLD / SEVERE (internal prototype rule) and separately reports the IMD cold-wave reference criterion. | `backend/app/engines/weather.py` |
| Vulnerability score | Explainable 0–100 priority score from cold exposure, gap ratio, unmet scale and data uncertainty. Every factor is shown. It is a prototype prioritisation aid, not a medical risk assessment. | `backend/app/engines/assessment.py` |
| Warmth gap detection | `Expected = Headcount + Scenario adjustment`, `Gap = max(0, Expected − Blankets)`. Every value carries VERIFIED / ESTIMATED / STALE / UNKNOWN provenance, and unknowns are never silently zero. | `backend/app/engines/assessment.py` |
| Allocation optimiser | MILP over `x[i,j]` blankets from source *i* to site *j*. It maximises severity-weighted coverage minus a distance penalty, subject to supply, demand, a fairness floor and route length. Unverified stock is held back unless a coordinator approves it. Every result is re-verified against the constraints, with a deterministic greedy fallback. | `backend/app/engines/allocation.py` |
| Counterfactual impact | Nearest-source vs proportional vs optimised on identical inputs: coverage, people left without, sites short, blanket-km, utilisation, Jain fairness, worst-site coverage and severity-weighted coverage. | `backend/app/engines/allocation.py` |
| AI relief coordinator | Strands Agent with read-only tools explains allocations, priorities, weather, data quality, comparisons and dispatch summaries. It cannot change data, approve or confirm. A deterministic explanation is used when Bedrock is not configured. | `backend/app/engines/agent.py` |
| Dispatch management | Propose → coordinator review → approve → issue instructions → confirm delivery → inventory update → audit. Idempotency keys, `If-Match` optimistic locking and transactional delivery commits. | `backend/app/services/platform.py` |

Three simulated scenarios (A normal winter, B severe cold wave, C inventory disruption) re-run the whole pipeline; LIVE uses the real forecast.

### Honest results

In scenario B (2.5 °C, 291 dispatchable blankets for 980 expected people) all three strategies cover the same 850 people, because supply is the binding limit. The difference is *who* gets covered and at what cost:

| Metric | Nearest-source | Proportional | WarmthGrid |
|---|---|---|---|
| Severity-weighted coverage | 80.3 % | 83.6 % | **86.7 %** |
| Worst-site coverage | 0 % | 68.2 % | **68.4 %** |
| Fairness (Jain) | 0.753 | 0.981 | **0.983** |
| Sites still short | **5** | 11 | **5** |
| Blanket-km moved | 2,173 | 1,819.6 | **1,564.6** |

In scenario C proportional allocation edges out the optimiser on worst-site coverage, and the app shows that too. No improvement is fabricated: every figure is computed live from the same inputs (see the input digest on the Impact page).

## Quick start (no AWS credentials needed)

Requirements: Python 3.12, Node 22.

```bash
cd backend && python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt -r requirements-dev.txt
```

```bash
cd backend && .venv/bin/uvicorn app.main:app --port 8787
```

```bash
cd web && npm install && npm run dev
```

Open http://localhost:3000. Switch role from the profile menu (viewer, field volunteer, coordinator, admin) to see role-based permissions. **Settings → Restore demo data** resets the pilot dataset.

Or with Docker:

```bash
docker compose up --build
```

## Tests

```bash
cd backend && .venv/bin/pytest
```

```bash
cd web && npx playwright install chromium && npm run test:e2e
```

75 backend tests (engines, property tests of optimiser constraints, API, RBAC, idempotency, DynamoDB via moto, security guards) and 27 Playwright tests (all nine pages, map interaction, 375 px responsive, reduced motion, axe WCAG 2.1 AA on every page, and the full ten-step coordinator workflow). See [docs/TEST_REPORT.md](docs/TEST_REPORT.md).

## AWS

`infra/template.yaml` (AWS SAM) defines:
- HTTP API (API Gateway) with a Cognito JWT authorizer and throttling.
- Container-image Lambdas for the API and a scheduled job.
- DynamoDB single table with PITR, TTL and SSE.
- Encrypted S3 snapshot bucket.
- SNS alerts.
- EventBridge Scheduler (every 30 min).
- Least-privilege IAM, JSON logs with retention, and an error alarm.

The web app deploys to AWS Amplify Hosting via `amplify.yml`. Bedrock is used when the Lambda role can invoke the configured model.

```bash
cd infra && sam build && sam deploy --guided
```

**Deployment status:** the template passes `cfn-lint` with no findings, but it has **not** been deployed from this workspace (the SAM, AWS and Docker CLIs were not available here). Nothing in this repository claims a live AWS deployment. See [DEVELOPMENT_STATUS.md](DEVELOPMENT_STATUS.md).

## Documentation

- [ARCHITECTURE.md](ARCHITECTURE.md): system design, data model, optimiser formulation, security model
- [DEVELOPMENT_STATUS.md](DEVELOPMENT_STATUS.md): acceptance checklist and known limitations
- [docs/TEST_REPORT.md](docs/TEST_REPORT.md) · [docs/SECURITY_REVIEW.md](docs/SECURITY_REVIEW.md)
- [docs/DEMO_SCRIPT.md](docs/DEMO_SCRIPT.md): three-minute demo · [docs/HACKATHON_WRITEUP.md](docs/HACKATHON_WRITEUP.md)

## Repository layout

```
backend/   FastAPI app, engines, repository (memory | DynamoDB), Lambda handlers, pytest
web/       Next.js 15 app (Tailwind v4, Motion, ECharts, MapLibre), Playwright e2e
infra/     AWS SAM template and samconfig
docs/      screenshots, test report, security review, demo script, write-up
```
