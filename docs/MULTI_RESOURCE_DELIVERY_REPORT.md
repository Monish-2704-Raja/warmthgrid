# Multi-resource upgrade: delivery report

18 Dec 2026, branch `stage-completion` (local commits 1447d2c, 179a330, 8e707da and the docs commit after them; nothing pushed). Labels: IMPLEMENTED AND TESTED · IMPLEMENTED, NOT FULLY TESTED · PARTIALLY IMPLEMENTED · NOT IMPLEMENTED · BLOCKED. All operational figures are SIMULATED DATA — NOT VERIFIED FIELD OBSERVATIONS.

## 1. Initial state
Branch `stage-completion` at e708183, clean tree. pytest 281 passed / 5 skipped; Playwright 50 passed / 1 skipped. Blanket-only: one stock figure per location, one-resource MILP, dispatch moved stock at confirmation.

## 2. Existing capabilities verified
Four Strands agents (Supervisor, Field Intelligence, Optimiser, Verifier) with typed read-only tools and deterministic fallback; Qwen3 4B Instruct on local Ollama (present: `qwen3:4b-instruct`); 15-check Verifier; low/base/high robust planning; Agent command centre reading stored events; 35-case evaluation; TOTP, RBAC + Cedar, sessions, CSRF, audit; Memory and DynamoDB repositories. SAM local / DynamoDB Local / LocalStack were verified on 17–18 Dec before the upgrade (`docs/aws/`) and re-run after it (§13).

## 3. New features
| Feature | Status |
|---|---|
| 8-resource catalogue, REUSABLE/ISSUED, units, sizes, issue policy, load factor | IMPLEMENTED AND TESTED |
| Stock ledger (on hand, reserved, quarantined, incoming, version, provenance) + immutable movements | IMPLEMENTED AND TESTED |
| Per-site per-resource daily requirements, weather rules table, six states with explanations | IMPLEMENTED AND TESTED |
| Staged `x[s,d,r]` MILP, fairness relaxation reporting, fallback labelling, per-resource baselines | IMPLEMENTED AND TESTED |
| Scenarios D (population +35 %), E (delayed incoming), F (warehouse D1 loses 60 %) | IMPLEMENTED AND TESTED |
| Multi-item dispatch: reserve, in transit, good/damaged receipt, SHORT/FAILED, reconcile returned/lost | IMPLEMENTED AND TESTED |
| Aggregate issue records (no person data) | IMPLEMENTED AND TESTED |
| Agent tools `get_resource_requirements`, `get_multi_resource_plan`; 10 Verifier checks + claim check; 14 eval cases | IMPLEMENTED AND TESTED |
| Clothing-size optimisation | NOT IMPLEMENTED (sizes recorded only; scope cut) |
| OSM road routing | NOT IMPLEMENTED (scope cut) |
| Ledger on DynamoDB Local / LocalStack DynamoDB | IMPLEMENTED AND TESTED |

## 4. Modified features
Weather adds `precipitation_sum`. Legacy blanket count, approve and confirm keep their API and semantics but sync the ledger; each pipeline subtracts the other's reservations. Overview, Gap radar, Optimiser, Dispatch pages gain multi-resource panels; navigation gains Inventory. Cedar gains `record_issue`, `reconcile_dispatch`.

## 5. Database and migration
New single-table items `STOCK`, `MOV`, `ISSUE`, `MRUN` (ARCHITECTURE.md). `ensure_ledger()` runs at start-up: creates a blanket record from `Location.stock` with one `MIGRATED` movement only where none exists (idempotent, tested). Nothing is deleted; `Location.stock` is kept as a mirror. Rollback: delete the four new item types; the legacy fields remain authoritative for the blanket-only pipeline. New optional fields (`Location.storage_capacity_units`, `StockMovement.line_ids`) have defaults, so existing items load unchanged; no data migration needed.

## 6. API changes (additive)
GET `/v1/resources`, `/v1/resource-requirements`, `/v1/resource-overview`, `/v1/inventory`, `/v1/inventory/movements`, `/v1/issues`, `/v1/optimizations/multi[/{id}]`; PUT `/v1/inventory/{site}/count`, `/v1/locations/{id}/storage-capacity` (coordinator, `If-Match`, audited; added 18 Dec); POST `/v1/issues`, `/v1/optimizations/multi`, `/v1/dispatches/multi`, `/v1/dispatches/{plan}/lines/{line}/reconcile`. `DeliveryConfirm` gains `received_damaged` (default 0); `Location` gains optional `storage_capacity_units`; `StockMovement` gains `line_ids`; `PUT /v1/scenario` now accepts D, E and F (it refused them before, a bug). No existing route changed shape.

## 7. Frontend
New Inventory page (filters, provenance, movements; per-site optional storage capacity, editable by coordinators). Resources-tonight panel (Overview); requirements and site states (Gap radar); multi-resource optimiser with per-resource baseline table (Optimiser); good/damaged receipt and reconcile form (Dispatch). Theme and design unchanged; axe clean in both themes; no overflow at 375 px.

## 8. Demand formulas (PLANNING ASSUMPTION — NOT AN OFFICIAL STANDARD)
Reusable: `target = ceil(people × per_person × weather factors) + reserve` (reserve = `ceil(base × shelter_reserve_pct)` at shelters); `net = max(0, target − projected supply)`. Issued: `eligible = ceil(people × eligible_share × factor)`, `issue_target = ceil(eligible × per_person × factor)`, `remaining = max(0, issue_target − confirmed issues in the last 7 days)`, `net = max(0, remaining + reserve − projected supply)`. Projected supply = on hand − quarantined − reserved + confirmed incoming due within 24 h + inbound in transit; stale or unknown counts are never counted as supply. Weather: thermals eligibility ×1.25 at ≤ 4 °C; caps, gloves, shawls ×1.25 at wind ≥ 15 km/h; socks ×2 at precipitation ≥ 1 mm; blankets ×1.5 and jackets ×1.25 in SEVERE. CRITICAL when the shortage is ≥ 50 % of the requirement (configurable).

## 9. Optimisation model
See ARCHITECTURE.md "Multi-resource optimiser": surplus, shortage, vehicle (400 units) and source (1,200 units/cycle) capacity in blanket-equivalent load units, optional destination storage (only where a coordinator entered a measured capacity; added 18 Dec, IMPLEMENTED AND TESTED, not set in the pilot data), fairness floors; stages severity-weighted fulfilment → load-km → routes. Stale, unknown, unverified (unless approved) and quarantined stock never used; no substitution.

## 10. Inventory event lifecycle
PROPOSED (none) → APPROVED (RESERVE, one per source stock record) → DISPATCHED (DISPATCH_OUT, one per source stock record listing its lines; in transit) → CONFIRMED (RECEIVE good, RECEIVE_DAMAGED quarantined; DELIVERED / SHORT / FAILED) → reconcile (RETURN or LOST, coordinator). Cancel only before dispatch (RELEASE). Duplicate approve/dispatch/confirm refused; version checks; idempotency keys; one transaction per step.

## 11. Agents and model
Strands Agents with Qwen3 4B Instruct on Ollama (local), deterministic fallback. Agents read only; the solver sets quantities; humans approve, dispatch and confirm. Qwen3 4B evaluation (49 cases): 47/49 measured; both failures were the harness misreading "before the plan is approved" as a claim; fixed with a unit test, and both cases pass on re-run. Full re-run 19 Dec 00:46 IST after the overnight fixes: **49/49 in a single run**, 92.3 % of agent steps answered by the model, median run 71 s; the Verifier flagged untraceable numbers in 7 runs, as designed.

## 12. Live connectors verified (18 Dec ~19:24 IST)
Open-Meteo: HTTP 200, fresh. NDMA SACHET: HTTP 200, feed parsed, 0 Delhi-relevant items at that time. DUSIB: off by default in code; turned on in the local `.env` after the team approved reuse on 18 Dec (commit 53b4f05, see `docs/DATA_SOURCES.md`); HTTP 200 on 18 Dec ~20:38 IST. Occupancy is a separate signal, never used to infer stock or population. OSM/Overpass: not used.

## 13. Local AWS tooling
Re-run after the upgrade, 18 Dec 20:34 IST (Docker 29.10.2). **DynamoDB Local** 2.6: 14/14 tests, including the multi-resource ledger lifecycle, stale-version conflict and multi-item dispatch with short receipt over HTTP. **LocalStack** 2026.12.0 (started with `lstk start`, Community licence, dummy credentials): DynamoDB, S3, SNS, SQS, EventBridge and Lambda report available; the ledger tests pass on its DynamoDB (4/4) and the S3/SNS/EventBridge round trip passes. **SAM local** (rebuilt from the upgraded code, 18 Dec ~20:45 IST): through the API Lambda on DynamoDB Local, a coordinator and a field volunteer signed in with TOTP; scenarios D, E and F selected; the simulated scenario B stock was recounted (same quantities, fresh timestamps; it had gone STALE and the optimiser correctly moved nothing); the eight-resource optimisation ran (HiGHS optimal); plan of 122 lines approved, dispatched (122 in transit), one line received short by the field volunteer, the missing item reconciled LOST by the coordinator; duplicate approve and duplicate receipt refused (409); reconcile by field volunteer refused (403). This run found two bugs, both fixed (§15). After the storage change the images were rebuilt again (~21:05 IST): scenarios D–F selectable; storage capacity refused for a field volunteer (403), set and cleared by a coordinator; the optimiser correctly found no eligible surplus because the first verification plan still holds it in transit. A demo reset to repeat the full dispatch needs an admin account and was not done. SQS is reported available but not used by the app. Everything is local emulation; nothing is deployed to AWS Cloud.

## 14. Tests (real results, 18 Dec)
Final run 18 Dec ~22:50 IST: pytest 358 passed, 8 skipped (359 after one more harness test at 00:10) without local AWS services; **366 passed, 0 skipped** with DynamoDB Local and LocalStack running. Playwright 55 passed, 1 skipped (opt-in screenshots). Performance (in-process, `docs/benchmarks/multi_resource_perf_2026-12-18.json`): eight-resource MILP 58–195 ms median per scenario, all optimal; read endpoints ≤ 9 ms median; no bottleneck found, so nothing was "optimised". tsc and eslint clean. Deterministic eval 49/49; Qwen3 4B 47/49 (see §11). gitleaks history clean; npm audit 0. Bandit 1.9.4 on `backend/app`: 0 medium/high, 3 low false positives (B105 on ordinary strings). pip-audit 2.10.1 on `backend/requirements.txt`: no known vulnerabilities.

## 15. Limitations
Simulated operations data; planning assumptions not validated; no size optimisation; distances are estimates; destination storage is constrained only where a capacity is entered (none in the pilot data); legacy and ledger plans coexist; a plan drawing on more than ~33 source stock records is refused at proposal (one-transaction limit) and must be split by resource; no field validation; not production-ready.

Bugs found by the SAM local run and fixed (18 Dec): (1) the API scenario selector accepted only REAL/LIVE/A/B/C, so D, E and F could not be chosen from the UI; (2) dispatching the eight-resource scenario B plan needed 140 ledger writes, over DynamoDB's 100-item transaction limit, so it failed on DynamoDB (memory and moto tests had not enforced the limit). Both have regression tests.

## 16. Commands
README "Quick start": `cd backend && .venv/bin/uvicorn app.main:app --port 8787`; `cd web && npm run dev`; tests `cd backend && .venv/bin/pytest`, `cd web && npx playwright test`; eval `cd backend && .venv/bin/python -m evals.run --provider ollama --offline`.

## 17. Demo
`docs/DEMO_SCRIPT.md` (scenario B, under three minutes, real measured figures).

## 18. Submission readiness
- [x] Tests green, docs updated, AI tools disclosed (`docs/HACKATHON_WRITEUP.md`).
- [ ] Demo recorded (team).
- [ ] Official rules and deadline re-checked by the team; eligibility declared by the participants themselves.
- [ ] Repository publication and submission: only with the team's explicit approval.
