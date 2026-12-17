# Development status

Last updated: 17 Dec 2026. Read this first when resuming work.

## Acceptance checklist (brief Part 16)

| Criterion | Status | Evidence |
|---|---|---|
| Application starts successfully | Done | `uvicorn` on :8787, `next dev` on :3000; Playwright boots both |
| Dashboard is functional | Done | Overview page; e2e navigation spec |
| Real weather information loads | Done | Open-Meteo live forecast (LIVE scenario); cache, retries, fallback tested |
| Simulated information is labelled | Done | "SIMULATED DATA — NOT VERIFIED FIELD OBSERVATIONS" on data pages, `simulated` badge in top bar; e2e checks it |
| Field observations can be submitted | Done | Field report dialog; workflow e2e step 3 |
| Vulnerability priorities calculated | Done | `assess()`; factor breakdown in Site detail |
| Warmth gaps calculated | Done | Formula tests incl. unknown/stale handling |
| Mathematical optimiser works | Done | HiGHS MILP, post-solve `verify()`, 25 random property instances |
| Fairness constraints work | Done | Floor tests, infeasible-floor fallback test |
| Three strategies compared | Done | Impact page; identical-input digest |
| Impact analysis shows real calculations | Done | Computed per run; no hard-coded figures |
| Agent explanations work when configured | Implemented, not run against Bedrock | Strands + BedrockModel path; needs AWS credentials with Bedrock access |
| Deterministic fallback works | Done | All six topics tested |
| Human approval works | Done | Role-gated approve/reject; e2e |
| Delivery confirmation works | Done | Per-line confirm, duplicate and over-delivery blocked |
| Inventory updates correctly | Done | e2e asserts source −q and destination +q only after confirmation |
| Audit history available | Done | Audit panel + `GET /v1/audit-events` |
| Scenario simulator works | Done | LIVE/A/B/C switch recomputes everything |
| AWS infrastructure configured | Done (not deployed) | `infra/template.yaml`, `cfn-lint` clean; `amplify.yml` |
| Local development without cloud credentials | Done | Default config is memory storage + deterministic agent fallback |
| Critical automated tests pass | Done | 75 pytest, 27 Playwright (see docs/TEST_REPORT.md) |
| No non-functional critical buttons | Done | Workflow e2e exercises every critical action |
| No unresolved critical runtime errors | Done | e2e asserts no console errors across all pages |
| Documentation complete | Done | README, ARCHITECTURE, docs/* |
| Three-minute demo works | Done | docs/DEMO_SCRIPT.md follows the e2e-verified workflow |

## Not verified in this workspace

- **AWS deployment.** `sam`, `aws` and `docker` CLIs were not installed, so the stack was never built or deployed, and the Docker images were never built. The SAM template was validated with `cfn-lint` only.
- **Bedrock explanations.** Code path exists; no Bedrock-enabled credentials were available, so every explanation seen in testing came from the deterministic explainer.
- **DynamoDB** behaviour is tested against `moto`, not a real table.

## Known limitations / next steps

1. The web app has no Cognito sign-in screen yet: in JWT mode it needs an auth flow (e.g. Amplify Auth) that attaches the ID token. Locally the role switcher stands in for sign-in.
2. Location master data (adding/removing sites) is seed-only; no admin UI.
3. Road distance is haversine × 1.3, not a routing engine.
4. Dispatch notifications are SNS email only; no SMS/WhatsApp integration.
5. Priority-score weights are prototype values chosen for transparency, not calibrated against outcome data.

## Decisions log (short)

- MILP over LP: integer blankets, small problem (< 100 variables), HiGHS solves in milliseconds.
- Container-image Lambda: SciPy + NumPy exceed the 250 MB zip limit.
- Single DynamoDB table with optimistic locking and transactional delivery commits.
- Port 8787 for the API locally (8000 was occupied on the development machine).
- `time.time()` for the weather cache TTL: on macOS `time.monotonic()` pauses during sleep and kept a forecast "fresh" for hours (fixed, regression-tested).
