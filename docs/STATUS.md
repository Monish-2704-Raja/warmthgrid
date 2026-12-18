# WarmthGrid status

Clock: upgrade started 2026-12-18 18:58 IST; this update 2026-12-18 19:34 IST. Internal feature freeze Sun 20 Dec 10:00 IST
(~38 h left); internal submission-readiness target 20 Dec 18:00 IST (an internal target, not the official deadline).
Branch `stage-completion`, local commits only, nothing pushed. Plan: `docs/MULTI_RESOURCE_UPGRADE_PLAN.md`.

## Eligibility
- Team confirmed (17 Dec 2026): work started after 8 AM IST, 17 Dec 2026. History has not been rewritten.

## Baseline (before this upgrade, 18 Dec 18:58 IST)
- pytest 281 passed, 5 skipped; Playwright 50 passed, 1 skipped. Blanket-only model.

## Done (milestone: Tiers 1–3 complete, Tier 4 docs in progress)
- Tier 1–2: 8-resource catalogue (REUSABLE/ISSUED); stock ledger per site × resource × size with immutable movements;
  idempotent blanket migration; per-site per-resource requirements with labelled planning assumptions; six states;
  staged `x[s,d,r]` MILP with nearest/proportional baselines; scenarios D, E, F; ledger dispatch (reserve → in transit →
  received good/damaged → reconcile returned/lost); Inventory page; UI on Overview, Gap radar, Optimiser, Dispatch.
- Tier 3: 2 read-only agent tools; 10 multi-resource Verifier checks + movement/approval claim check; 14 new eval cases.
- Live refresh verified 18 Dec ~19:24 IST: Open-Meteo HTTP 200 (fresh); SACHET HTTP 200, 0 Delhi items.
- Commits: 1447d2c (core), 179a330 (UI), 8e707da (agents/evals), f045d06 (docs), then the Qwen result + harness fix.

## Verified (18 Dec, after the upgrade)
- pytest 340 passed, 5 skipped. Playwright 55 passed, 1 skipped (opt-in screenshots). tsc, eslint clean.
- Deterministic eval 49/49. Qwen3 4B 47/49 (2 harness false positives, fixed; both pass on re-run). gitleaks history: no leaks. npm audit: 0 vulnerabilities.
- Scenario B (8 resources): MILP optimal in all stages; critical shortages left 27 vs 30 (proportional) vs 39 (nearest);
  load-km 5,103 vs 5,321 vs 5,581; proportional is more even (Jain). Reported as a trade-off.

## Doing
- Nothing in progress. Tier 4 documents and delivery report done.

## Blocked
- LocalStack / DynamoDB Local / SAM local re-verification: Docker daemon not running this session. New ledger code is
  tested on moto only. Earlier LocalStack evidence (pre-upgrade) remains in `docs/aws/`.
- Bandit, pip-audit, ruff: not installed locally; not installed per directive. CI runs Bandit and pip-audit.

## Scope cuts
1. OSM road routing: distance stays haversine × road factor (no verified routing source in time).
3. Clothing sizes: recorded per stock record, not optimised (allocation is per resource, size "ALL").
- Destination storage capacity: not constrained, no verified capacity data. Vehicle and source capacities are.
- DUSIB occupancy: connector exists, disabled by default pending terms confirmation; never used to infer stock.
- AWS cloud: nothing deployed (no account). Bedrock not exercised.

## Next
- Start Docker and re-run DynamoDB Local / LocalStack tests if wanted.
- Record the demo (`docs/DEMO_SCRIPT.md`). Publication and submission need the team's explicit approval.
