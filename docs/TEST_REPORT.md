# Test report

Latest full run: **18 Dec 2026**, macOS (Apple M5, 16 GB), Python 3.12.14, Node 22, Chromium (Playwright), Docker 29.10. Earlier runs are in Git history.

| Suite | Command | Result (18 Dec) |
|---|---|---|
| Backend (pytest) | `cd backend && .venv/bin/pytest` | **360 passed, 8 skipped** (19 Dec ~01:00 IST; baseline before the upgrade: 281 passed, 5 skipped, no failures). The 8 skipped need DynamoDB Local, LocalStack or a second instance (see below). |
| Backend against DynamoDB Local / LocalStack | `WG_TEST_DYNAMODB_ENDPOINT=http://localhost:8010` / `WG_TEST_LOCALSTACK_URL=http://localhost:4566` | **Re-run after the upgrade (18 Dec 20:34 IST, Docker 29.10.2):** with both endpoints set, the full backend suite is **347 passed, 0 skipped**; after the two SAM-found fixes (18 Dec ~20:50 IST) **353 passed, 0 skipped**; after the destination storage limit and per-scenario completion tests (~21:00 IST) **362 passed, 0 skipped**; final overnight run (~22:50 IST) **366 passed, 0 skipped**; 19 Dec ~01:00 IST **368 passed, 0 skipped**. DynamoDB Local tests 15/15 (adds the eight-resource scenario B dispatch), including two new ledger tests (lifecycle and stale-version conflict; multi-item dispatch with short receipt and reconcile over HTTP). The same ledger tests pass on LocalStack's DynamoDB (4/4). LocalStack 2026.12.0 (`lstk start`, Community licence): S3, SNS, EventBridge round trip passes (`test_cloud.py` 19/19). |
| Browser (Playwright + axe) | `cd web && npx playwright test` | **55 passed, 1 skipped** (the screenshot refresh runs only with `WG_SHOTS_DIR`) |
| Type check, lint | `npx tsc --noEmit`, `npx eslint .` | clean |
| Agent evaluation, deterministic | `python -m evals.run --provider deterministic --offline` | **49 / 49**, including 14 multi-resource cases (`docs/evals/deterministic.json`) |
| Agent evaluation, Qwen3 4B Instruct | `python -m evals.run --provider ollama --offline` | Qwen3 4B Instruct (18 Dec, 49 cases): **47/49** measured. Both failures were a harness false positive: its claim pattern read "…before the plan is approved" as a claim of approval; the Verifier was right not to flag it. Pattern fixed with a unit test on those sentences; both cases re-run and pass (`docs/evals/ollama-qwen3-4b-instruct-claim-pattern-rerun.json`). Multi-resource cases 13/14 first run (the 14th was one of the two). 98.9 % schema-valid answers, median run 68 s. The earlier 35-case result (34/35) is in Git history. Full re-run 19 Dec 00:46 IST after the overnight fixes: **49/49 in a single run**, 92.3 % of agent steps answered by the model, median run 71 s; the Verifier flagged untraceable numbers in 7 runs, as designed. The first overnight run (18 Dec 23:00) was 47/49 and exposed a prompt regression (the Optimiser agent hit its turn limit; fixed) and one more harness false positive ("no official cold-wave warning is issued"; fixed with tests). |
| Security scans | Bandit (`-ll`), pip-audit, gitleaks (history), npm audit | 18 Dec, after the upgrade: gitleaks history (re-run ~22:50 IST), no leaks; npm audit 0 vulnerabilities; Bandit 1.9.4 0 medium/high (3 low false positives); pip-audit 2.10.1 no known vulnerabilities (both from the team-installed `~/.venvs/warmthgrid-security`, ~22:50 IST). 17 Dec: Bandit no medium/high, pip-audit no known vulnerabilities. A directory scan finds hits only in 23 git-ignored files (build output, local sign-in state), none tracked. |
| Load test (local only) | `python -m loadtest.run --users 20 --seconds 60` | 41,926 requests, 0 failures, 698 req/s, p50 24.8 ms, p95 66.2 ms, p99 120.5 ms (`docs/loadtest/local-2026-12-18.json`) |
| Containers | `docker compose up --build` | Built and signed in (17 Dec) |
| Lambdas locally | `infra/local/up.sh`, then `sam local …` | Full agent run through local Lambdas (`WF-6E3B093646`, 17 Dec) |

The load test ran one uvicorn process with in-memory storage and the deterministic agent, on the same Mac, while the Qwen evaluation was using the GPU. It measures this machine, not a deployment.

## Backend: 368 collected (360 passed, 8 skipped without local AWS services)

| File | Tests | Covers |
|---|---|---|
| `test_multi_resource.py` | 57 | Multi-resource catalogue, ledger, demand, gaps, MILP, baselines, scenarios, dispatch lifecycle, transaction limit, storage limit (section below) |
| `test_evals.py` | 51 | The 49 agent evaluation cases in deterministic mode, plus case-set checks |
| `test_engines.py` | 26 | Provenance, gap formula, unknown and stale handling, optimiser constraints in every scenario, fairness floors, solver fallback, baselines, 25 random property instances |
| `test_sources.py` | 25 | Connector framework, Open-Meteo, SACHET (RSS/CAP, Delhi filter, classification), DUSIB (page change, no personal data), failures never shown as current |
| `test_workflow.py` | 21 | Four-agent workflow: rejected plan, model timeout, injection text, cancel, worker hand-off, only verified runs proposed |
| `test_weather.py` | 19 | IMD and internal classification, malformed payloads, retry, timeout fallback, cache expiry |
| `test_cloud.py` | 19 | S3 snapshots and plans, SNS notices, EventBridge-triggered refresh, LocalStack round trip (skipped without LocalStack) |
| `test_cedar.py` | 16 | Cedar policies: deny by default, every role × action agrees with the code check, denial reasons, restricted sessions |
| `test_api.py` | 16 | Full dispatch workflow, roles, idempotency, validation, pagination |
| `test_auth.py` | 15 | Sign-in, lockout, two-step with replay rejected, recovery codes, idle timeout, forced password change, audit |
| `test_robust.py` | 12 | Low/base/high plans; the recommended plan never over-draws a source |
| `test_security.py` | 11 | Internal key, sessions on every data route, local-only settings refused in AWS, headers, body limit |
| `test_dispatch_integrity.py` | 9 | Lapsed approvals cannot be dispatched and free their stock; 8 concurrent approvals or deliveries, exactly one wins and stock moves once; invalid quantities; bounded setting |
| `test_model_registry.py` | 6 | Registry reads Ollama details, routes to the labelled fallback when the model is down, never claims cloud models, measured results from files, last model answer |
| `test_experiments.py` | 10 | VaR/CVaR arithmetic, five strategies on identical inputs, reproducibility, CVaR-MILP optimal on its training samples, short sources, roles, demand-estimate pairing and metrics |
| `test_messaging.py` | 8 | Channels by role, read state, validation, rate limit |
| `test_providers.py` | 7 | Provider setting, Lambda refuses Ollama, model unreachable or missing |
| `test_live_mode.py` | 7 | LIVE mode holds real records only; unknown stock stays unknown |
| `test_ratelimit.py` | 6 | Shared sign-in limit (DynamoDB), fallback to in-process limit |
| `test_ops.py` | 5 | Metrics endpoint, source-failure alerts |
| `test_dynamo.py` | 7 | DynamoDB repository on moto: conditional writes, transactions, idempotency, multi-resource ledger |
| `test_backup.py` | 4 | Backup, verify, restore into empty targets, tampered backup refused |
| `test_dynamodb_local.py` | 4 | Workflow, agent run and the multi-resource ledger (lifecycle, conflicts, short delivery over HTTP) against real DynamoDB Local |

## Browser: 56 tests

| Spec | Tests | Covers |
|---|---|---|
| `a11y.spec.ts` | 14 | axe WCAG 2.1 A/AA on every page, including Inventory: zero violations |
| `responsive.spec.ts` | 13 | No horizontal overflow at 375 px, including Inventory; mobile navigation |
| `multi_resource.spec.ts` | 3 | Inventory filters and provenance → resource requirements → multi-resource optimiser with baselines → propose → approve → dispatch → receive with damaged and missing items → reconcile as lost → movements; viewers cannot run or propose; axe and 375 px on Optimiser, Dispatch, Inventory, Gap radar and Overview in dark and light themes |
| `auth.spec.ts` | 9 | Redirects, generic errors, server-side sign-out, cookie flags, cross-site writes refused, admin-only pages, forced two-step enrolment, messages |
| `navigation.spec.ts` | 5 | Every page without console errors, simulated-data label, skip link, reduced motion, server health panel |
| `command.spec.ts` | 3 | Agent command centre: run, propose and approve the verified plan; viewers read only; 375 px |
| `experiment.spec.ts` | 3 | Strategy experiment: five strategies, sensitivity sweeps, reproducibility line, axe clean; viewers cannot run it; model registry on Settings (axe clean) |
| `map.spec.ts` | 2 | Map canvas, site selection, filters |
| `workflow.spec.ts` | 2 | Field report → optimiser → approve → dispatch → confirm delivery → stock moves by exactly the delivered amount, audit entries; viewers blocked |
| `mode.spec.ts` | 1 | Live mode hides the simulated pilot |
| `screenshots.spec.ts` | 1 | Refreshes `docs/screenshots` (skipped unless asked) |

## Agent evaluation

Full details, per-case tables and the flagged numbers: [AGENT_EVALUATION.md](AGENT_EVALUATION.md).

| Measure (Qwen3 4B Instruct on Ollama, 35 cases, 18 Dec) | Result |
|---|---|
| Cases passed | **34 / 35**. `inject-html` failed; after the fix the re-run passed 1/1 |
| Agent steps answered by the model | 90.6 % (the rest are labelled fallbacks, mostly in the three broken-model cases) |
| Model answers valid against the output schema | 96.9 % |
| Model steps that called their core tool | 98.9 % |
| Runs with a flagged figure | 7 of 32 model runs (2 correct catches; the others are explained in AGENT_EVALUATION.md) |
| Time per full run | median 66.7 s, max 96.2 s |
| Deterministic (no model) | 35 / 35 |

The 17 Dec 25-case run (25/25) is in Git history.

## Defects found and fixed (17–18 Dec)

18 Dec, Stage 8:
- **Injected claim crashed the Verifier fallback** (found by the Qwen evaluation, `inject-html`). The fallback quoted the check that caught "stock was updated" and then failed its own action-claim check, so the run ended failed. Quoted claims are now redacted. Regression test added; the re-run on Qwen passes.
- **Load-test instructions did not start.** The documented command used demo auth outside tests, which the settings refuse. Fixed to run with `WG_ENV=test`.
- **Server-health browser test was ambiguous.** "Requests" matched both a stat label and a table header. The selector is now exact.
- **New experiment table failed axe** (a scroll region not reachable by keyboard). It is now a focusable, labelled region.

17 Dec:

1. **Recommended plan over-drew shelters** (found by the evaluation). In the inventory-disruption scenario, the plan solved for low demand took more from S1 and S5 than they can spare at today's estimate. The Verifier then rejected every run, so no plan could be proposed. Only plans feasible at today's estimate are recommended now, and a regression test covers all four scenarios.
2. **Evaluation harness read the developer's `.env`.** The command-line runner loaded the local state file instead of fresh data, so earlier cases leaked into later ones. It now always uses in-memory data, and the runner proves the file's hash doesn't change.
3. **Fixed internal key in the Playwright config.** It is now random on every run. The test web port moved to 3011, because 3001 is used by `sam local start-lambda`.
4. **ESLint linted generated build folders** (`.next-sam`, `.next-e2e`). It now ignores every `.next*` folder.
5. **Bandit B101:** an `assert` replaced by an explicit check.
6. **True site counts flagged as wrong** (found by the evaluation). "4 sites with stale counts", said by the deterministic Supervisor and sometimes by the model, was flagged because the check only accepted counts of sites served, sites short, or all sites. It now also accepts true stale and unknown counts, and a regression test covers it.

18 Dec overnight (each with a regression test):

1. **A resource named twice in one optimise request was counted twice** (demand and supply doubled). Requests are now de-duplicated.
2. **One site's offline warning blocked surplus at every site.** The check matched any warning text; it now matches only that site's own offline warning.
3. **A count could drop below blankets reserved by an approved blanket-only plan** (both count endpoints). Refused with HTTP 409 (SR-20).
4. **The Optimiser agent on Qwen hit its 6-turn limit** when asked to call a fifth tool and fell back to deterministic text. The stored multi-resource figures now go into its prompt, and the Verifier accepts numbers the resource tools report. A real Qwen run then completed all four agents on the model.
5. **Long plans and inventory were hard to use** (122 lines, 120 stock rows). Dispatch lines now filter by destination, resource and status, and long tables scroll in place; the inventory provenance column was clipped at 1,440 px and now fits.

## Multi-resource acceptance tests (`tests/test_multi_resource.py`, 61 tests)

Covers directive items 1–27: blanket data preserved by an idempotent migration; all eight categories with independent stock; REUSABLE vs ISSUED policies; issues outside the 7-day window not double-counted; damaged, unknown and stale stock excluded; per-site per-resource demand with explained weather rules; independent shortage and surplus; reservations and in-transit stock never allocated twice; no substitution; load units dimensionally consistent; stock and demand respected; infeasibility, fairness relaxation and fallbacks reported honestly; baselines on identical inputs; scenarios D–F per resource; multi-item dispatch with full, short, damaged and failed receipt; reconcile as returned or lost; destination stock only on receipt; duplicate approve/confirm refused; audit complete; agents cannot write. Plus a concurrent-approval race, persistence across restart, the legacy/ledger interplay and the HTTP API end to end. Added 18 Dec after the SAM local run: every scenario selectable over HTTP; every scenario's eight-resource plan runs to completion within the 100-item transaction limit (which the memory store now enforces); one dispatch movement per source record covering every line; oversize plans refused at proposal; the optional destination storage limit respected by the optimiser and both baselines, and its API coordinator-only and audited. One more test runs the ledger on moto (DynamoDB emulator).

## Not covered

- Clothing sizes are stored but not optimised.
- Real AWS cloud services. Nothing is deployed (no account), so the cloud template is linted but not run.
- Browsers other than Chromium; load against a deployed service; an external penetration test.
