# Development status

Last updated: **18 Dec 2026** (Stage 8). The short running log is [docs/STATUS.md](docs/STATUS.md); measured test figures are in [docs/TEST_REPORT.md](docs/TEST_REPORT.md).

Status words: **Verified locally** means implemented, run and tested on this Mac. **Emulated** means it runs against LocalStack or SAM local, not AWS. **Not done** and **Blocked** mean what they say. Nothing is deployed to AWS.

## Acceptance checklist

### Existing application
| Criterion | Status | Evidence |
|---|---|---|
| Existing product preserved | Verified locally | All earlier pages and flows remain in the e2e suite (49 passed) |
| Sign-in, two-step, recovery codes, sessions | Verified locally | `test_auth.py` (15), `auth.spec.ts` (9) |
| Role permissions (code check + Cedar, deny by default) | Verified locally | `test_cedar.py` checks that code and Cedar agree for every role × action |
| Messages | Verified locally | `test_messaging.py`, `auth.spec.ts` |
| Dispatch: approve, dispatch, confirm, inventory moves | Verified locally | `workflow.spec.ts`, `test_api.py` |
| Inventory concurrency (versions, transactions, idempotency, races, lapsed approvals) | Verified locally | `test_api.py`, `test_dispatch_integrity.py`, `test_dynamo.py`, DynamoDB Local tests |
| Audit history | Verified locally | `workflow.spec.ts` checks the audit entries |
| Map, charts, light and dark themes | Verified locally | `map.spec.ts`, axe on every page, light/dark screenshots |

### Live data
| Criterion | Status | Evidence |
|---|---|---|
| Open-Meteo | Verified locally (live) | Cache, retry, timeout and validation tests; live smoke test |
| NDMA SACHET (RSS + CAP, Delhi filter, classification) | Verified locally (live) | 2 cycles on 18 Dec; no Delhi alert was current then |
| DUSIB occupancy (reuse approved by the team) | Verified locally (live) | 2 cycles, 382 shelters, no personal data stored |
| Provenance, stale detection, failures never shown as current | Verified locally | `test_sources.py`, `test_live_mode.py` |
| OpenStreetMap | Verified locally | Map tiles with attribution; no bulk Overpass queries |

### Agentic AI
| Criterion | Status | Evidence |
|---|---|---|
| Four Strands agents with real model inference | Verified locally | Qwen3 4B Instruct on Ollama; runs WF-6E3B093646 and others; `docs/evals/` |
| Real tool calls, typed validated outputs, bounded turns/tools/time, retry, cancel | Verified locally | `test_workflow.py`; recorded events |
| Labelled deterministic fallback | Verified locally | Every fallback step says so on screen and in events |
| Traces persisted, Command Centre shows recorded events only | Verified locally | `command.spec.ts` compares on-screen rows with stored events |
| Agent evaluation | Verified locally | Deterministic 35/35. Qwen3 4B 34/35; the failure was fixed and the re-run passes ([AGENT_EVALUATION.md](docs/AGENT_EVALUATION.md)) |
| Model registry and routing | Verified locally | `test_model_registry.py`; Settings page |
| Bedrock / SageMaker providers | Not run | Code path for Bedrock exists; SageMaker is interface only; no AWS account |

### Demand and optimisation
| Criterion | Status | Evidence |
|---|---|---|
| Low/base/high scenarios, uncertainty visible | Verified locally | `test_robust.py`; Command Centre table |
| MILP, fairness, constraints, baselines | Verified locally | `test_engines.py` (incl. 25 random property instances) |
| Sensitivity analysis, CVaR-MILP benchmark, reproducibility | Verified locally | `test_experiments.py`; [OPTIMISATION_METHODOLOGY.md](docs/OPTIMISATION_METHODOLOGY.md) |
| Demand-estimate evaluation | Implemented, no real data yet | Pairs estimates with later headcounts; reports "insufficient data" until 10 pairs exist |
| Candidate demand model, approval and rollback | Not done | No candidate model exists; estimator changes are manual, audited settings changes |

### AWS open-source tooling
| Criterion | Status | Evidence |
|---|---|---|
| Strands Agents | Verified locally | As above |
| SAM build and local Lambda execution | Emulated | `sam build`, `sam local start-api/start-lambda/invoke` |
| LocalStack S3, SNS, EventBridge | Emulated | `docs/aws/localstack_evidence_2026-12-18.json` |
| Cedar policies | Verified locally | `test_cedar.py` |
| Local emulation kept apart from cloud | Verified locally | Local endpoints refused when `WG_ENV=aws`; UI labels "Emulated by LocalStack" |
| Real AWS deployment | **Not deployed** | No AWS account (team decision, 17 Dec) |

### Quality
| Criterion | Status | Evidence |
|---|---|---|
| Backend suite | Verified locally | 281 passed, 5 skipped (18 Dec) |
| Browser suite with axe | Verified locally | 50 passed, 1 skipped (18 Dec) |
| Security scans | Verified locally | Bandit, pip-audit, npm audit, cfn-lint, gitleaks |
| Load test | Verified locally | 20 users for 60 s, 0 failures, p95 66 ms (one local process) |
| Backup and tested restore | Verified locally | `test_backup.py`; restore into JSON files and DynamoDB Local |
| CI | Configured | `.github/workflows/ci.yml` runs on pushes to `main` and on pull requests. `stage-completion` is pushed, but CI has not run on commits after 95a732e. A PR to `main` would run it. |
| Docker | Verified locally | `docker compose up --build`, signed in (17 Dec) |

## Known limitations
- Operational data in DEMO mode is simulated. LIVE mode has real shelter occupancy but no real blanket counts until teams record them.
- Road distance is haversine × road factor, not a routing engine.
- The priority weights and demand surge are stated assumptions, not calibrated values.
- SMS and email delivery are not implemented. SNS publishing is emulated only.
- No external penetration test or legal privacy review has been done. Data inventory and gaps: [docs/PRIVACY_AND_RETENTION.md](docs/PRIVACY_AND_RETENTION.md). TOTP secrets are not app-encrypted (SR-18).

## Needs the team
- Whether to open a PR from `stage-completion` to `main` (that is what runs CI).
- Recording the demo video ([docs/DEMO_SCRIPT.md](docs/DEMO_SCRIPT.md)).
- An AWS account, if a cloud deployment is wanted.
