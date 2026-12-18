# WarmthGrid status

Branch `stage-completion`. Acceptance checklist with evidence: `DEVELOPMENT_STATUS.md`. Measured tests: `docs/TEST_REPORT.md`. Design: README, ARCHITECTURE.

## Eligibility
- Team confirmed (17 Dec 2026): work started after 8 AM IST, 17 Dec 2026. First commit 135cea0, 2026-12-17 16:18 +0530. History has not been rewritten.

## Done (all verified on this Mac; nothing deployed to AWS)
- Stage 1–2 (17–18 Dec): model provider setting (ollama | bedrock | sagemaker interface | deterministic). Qwen3 4B Instruct (Apache-2.0) chosen on a measured benchmark. Connectors with health, provenance and refresh history: Open-Meteo, SACHET and DUSIB, each with 2 live cycles (DUSIB reuse approved by the team; no personal data).
- Stage 3: four Strands agents (Supervisor, Field Intelligence, Optimiser, Verifier) with typed outputs, limits, retry, cancel and labelled fallback. All events are persisted. The Command Centre shows recorded events only. Only verified runs can be proposed, and a human approves. LIVE (real records only) is kept apart from DEMO (simulated).
- Stage 4: low/base/high MILP plans cross-tested; recommendation is the best worst case.
- Stage 5: SAM local Lambdas plus DynamoDB Local; LocalStack S3, SNS and an EventBridge-triggered refresh (EMULATED); Cedar as a second, deny-by-default layer.
- Stage 7: shared DynamoDB sign-in limit; metrics, alarms and source-failure alerts; backup with a tested restore; 35 eval cases.
- Stage 8 (18 Dec): strategy experiments on identical inputs (nearest, proportional, MILP, robust pick, CVaR-MILP), scored on 300 held-out samples. Measures: mean, VaR and CVaR of unmet people, plus sensitivity sweeps and an input digest with seed for repeats. API `POST /v1/optimizations/experiment`; panel on the Optimiser page.
  - Demand-estimate evaluation: estimates are stored and scored against later headcounts. It says "insufficient data" until 10 pairs exist (`GET /v1/evaluations/demand`).
  - Model registry (`GET /v1/agent/models`, Settings): licence, deployment, availability and quantisation/context read from Ollama, measured results, last model answer; routing never switches provider. Approvals lapse after 6 h (setting); dispatch-integrity tests including 8-thread races. PRIVACY_AND_RETENTION and COMPLETION_REPORT (Part S format) written.
  - Load test run. Screenshots refreshed. OPTIMISATION_METHODOLOGY and AGENT_EVALUATION written; DEVELOPMENT_STATUS rewritten.

## Test evidence (18 Dec)
- Pytest 281 passed, 5 skipped (the skips need DynamoDB Local, LocalStack or a second instance; they passed in the Stage 5/7 runs).
- Playwright 50 passed, 1 skipped (screenshot refresh); axe clean on every page. tsc and ESLint clean.
- Evals: deterministic 35/35. Qwen3 4B 34/35, schema valid 96.9 %, median 67 s. The failure (`inject-html`: the Verifier fallback quoted an injected claim and crashed the run) is fixed, and the re-run passes.
- Scans: Bandit (no medium/high), pip-audit and npm audit 0, cfn-lint clean, gitleaks history clean.
- Load (local, one process): 20 users for 60 s, 41,926 requests, 0 failures, p95 66 ms.
- Experiments (seeded demo): LIVE, the robust pick has the lowest tail (CVaR₀.₉ 103 vs 154 unmet) but leaves 19 short at base. B and C, the CVaR-MILP has the lowest weighted tail. No strategy wins on every measure.

## Not done / limits
- No AWS deployment (no account). Bedrock not exercised; SageMaker is an interface only.
- No candidate demand model, held-out calibration or approval/rollback flow. There is not enough real data yet.
- No SMS or email delivery. SNS is emulated.
- No external penetration test or legal privacy review.

## Blockers (need the team)
- `stage-completion` pushed 18 Dec (ae0dd34). CI runs only on pushes to `main` and on pull requests, so it has not run on these commits; a PR to `main` would run it.
- Recording the demo video (`docs/DEMO_SCRIPT.md`).

## Decisions
- Models never set quantities, change stock or approve. The MILP decides and a human approves.
- No AWS account and no paid resources (team decision, 17 Dec). The cloud template is kept but not deployed.
- Ollama is bound to 127.0.0.1; Lambda containers reach it through host.docker.internal.
- The experiment and CVaR-MILP are analysis tools. Dispatch still uses the verified MILP or robust plan.
