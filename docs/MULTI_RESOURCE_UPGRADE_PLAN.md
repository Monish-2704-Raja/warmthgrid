# Multi-resource upgrade plan (18 Dec 2026)

Baseline (verified 18 Dec 18:58 IST, `stage-completion` @ e708183, clean tree): pytest 281 passed / 5 skipped.
Existing pipeline is blanket-only: `Location.stock`, `assess()`, `allocation.run_all()` (x[i,j]), dispatch moves stock at confirmation.

## Approach: extend, do not replace
1. **Catalogue** `app/engines/resources.py`: 8 categories, REUSABLE (blankets, mats) / ISSUED (6 clothing items), per-resource
   coverage/issue policy, load factor and weather-rule table, all labelled PLANNING ASSUMPTION — NOT AN OFFICIAL STANDARD.
2. **Stock ledger** `StockRecord(location, resource, size)`: on_hand, reserved, quarantined, incoming, provenance, verified_at,
   version. `StockMovement` events are write-once. `IssueRecord` = aggregate issued counts (no beneficiary data).
   Same repository (memory JSON / DynamoDB single table: `STOCK`, `MOV`, `ISSUE` partitions). Atomic `commit_ledger()`.
3. **Migration** `migrate_blankets`: creates the blanket ledger record from `Location.stock` with deterministic IDs
   (idempotent, additive, never deletes). `Location.stock` stays as the blanket mirror so every legacy API keeps working.
4. **Demand** reuses `assess()` expected people. REUSABLE: target = ceil(people × coverage × weather) + reserve; ISSUED:
   target = ceil(eligible × per-person policy) − confirmed issues in one window. Each result carries its reasons.
5. **Gaps** per (site, resource): CRITICAL / MODERATE / ADEQUATE / SURPLUS / UNKNOWN / STALE; site state = worst resource.
6. **MILP** x[s,d,r], HiGHS, staged: (1) severity-weighted fulfilment with explicit fairness floors (relaxed only with a
   report), (2) min load-km with stage-1 value fixed, (3) min routes. Transport in load units (per-resource factor) per
   route and per source. Baselines nearest/proportional on identical inputs, metrics per resource.
7. **Dispatch** multi-resource plans (`ledger=True`): APPROVE reserves, DISPATCH moves out of source (in transit),
   CONFIRM adds received-good to destination, damaged to quarantine, missing stays open until an explicit RECONCILE
   (RETURNED or LOST). Legacy blanket plans keep their documented behaviour.
8. **Scenarios** add D sudden population increase, E delayed incoming stock, F warehouse stock loss.
9. **API** `/v1/resources`, `/v1/inventory`, `/v1/inventory/movements`, `/v1/issues`, `/v1/resource-requirements`,
   `/v1/optimizations/multi`, dispatch `reconcile`. Cedar actions `record_issue`, `reconcile_dispatch`.
10. **UI** Inventory page (new nav item, existing components), resource tables on Gaps, Optimiser, Dispatch, Dashboard.
11. **Agents** read-only multi-resource tools; Verifier checks + ≥12 new eval cases.

## Order and gates
Tier 1 (blankets + jackets end-to-end, tests) → Tier 2 (all 8, scenarios, UI) → Tier 3 (agents, connectors) → Tier 4.
Each tier: full pytest must pass before moving on. Cuts follow the directive's scope-cut order, recorded in STATUS.md.
