# WarmthGrid status

Clock: upgrade started 2026-12-18 18:58 IST; this update 2026-12-19 00:48 IST. Internal feature freeze Sun 20 Dec 10:00 IST
(~33 h left); internal submission-readiness target 20 Dec 18:00 IST (an internal target, not the official deadline).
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
- 19 Dec ~01:00 IST: pytest 360 passed, 8 skipped; with DynamoDB Local + LocalStack 368 passed, 0 skipped. Playwright 55
  passed, 1 skipped (opt-in screenshots). tsc, eslint clean.
- Bandit 1.9.4 (`backend/app`): 0 medium/high, 3 low false positives. pip-audit 2.10.1: no known vulnerabilities.
  Both from the team-installed `~/.venvs/warmthgrid-security`. gitleaks history: no leaks.
- Overnight fixes (each with tests): a repeated resource in a request was counted twice; one site's offline warning
  blocked surplus elsewhere; counts could drop below blankets held by an approved blanket-only plan; Optimiser agent
  hit its turn limit when given a fifth tool (figures now in its prompt); long plan lists and inventory now filter/scroll.
- Optional destination storage limit (coordinator-entered, load units) in MILP, baselines and checks; Inventory UI.
- Performance measured: MILP 58–195 ms per scenario; read endpoints ≤ 9 ms (`docs/benchmarks/`). Polling bounded.
- SAM local rebuilt (20:45 IST): eight-resource plan (122 lines) proposed, approved, dispatched, received short and
  reconciled through the API Lambda with TOTP sign-in. Found and fixed: scenarios D–F not selectable over HTTP;
  eight-resource dispatch over DynamoDB's 100-item transaction limit. Both have regression tests.
- Deterministic eval 49/49. Qwen3 4B 49/49 in one full run (19 Dec 00:46 IST). gitleaks history: no leaks. npm audit: 0 vulnerabilities.
- Scenario B (8 resources): MILP optimal in all stages; critical shortages left 27 vs 30 (proportional) vs 39 (nearest);
  load-km 5,103 vs 5,321 vs 5,581; proportional is more even (Jain). Reported as a trade-off.

## Doing
- Nothing in progress. Tier 4 documents and delivery report done.

## Blocked
- Nothing blocked. (ruff and mypy are not installed locally; CI runs ruff.)

## Scope cuts
- OSM road routing: distance stays haversine × road factor (no verified routing source in time).
- Clothing sizes: recorded per stock record, not optimised (allocation is per resource, size "ALL").
- Destination storage: constrained only where a coordinator enters a measured capacity; none in the pilot data.
- DUSIB occupancy: off by default in code; on in the local `.env` after the team approved reuse on 18 Dec (53b4f05);
  a separate signal, never used to infer stock.
- AWS cloud: nothing deployed (no account). Bedrock not exercised.

## Next
- Submission: follow `docs/SUBMISSION_CHECKLIST.md` (official rules read 19 Dec; form closes midnight IST 20 Dec).
  Push `stage-completion` to GitHub only on the team's go-ahead; record the demo; each member confirms eligibility.
