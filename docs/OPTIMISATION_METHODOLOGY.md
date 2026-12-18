# Optimisation methodology

How WarmthGrid decides blanket movements, how it compares strategies, and what the numbers do and do not show. Every figure below came from running the code on 18 Dec 2026 (seeded demo scenarios LIVE, B and C; offline weather snapshot). Re-run: `POST /v1/optimizations/experiment` or the **Run experiment** button on the Optimiser page.

## 1. Dispatch optimiser (unchanged)

`backend/app/engines/allocation.py`. Decision variable x_ij ≥ 0, integer: blankets from source i to site j.

```
maximise   Σ w_j·x_ij − λ·Σ c_ij·x_ij
subject to Σ_j x_ij ≤ s_i                (spare stock at the source)
           Σ_i x_ij ≤ d_j                (gap at the site)
           Σ_i x_ij ≥ f_j = ⌊φ·d_j·min(1, S/D)⌋   (fairness floor)
           x_ij = 0 if c_ij > max_route_km
```

w_j ∈ [1, 5] is the severity weight, c_ij the estimated road distance (haversine × road factor), λ the distance weight. Because λ·max(c) < 1 ≤ w_j, coverage always beats distance. Solved with HiGHS through `scipy.optimize.milp` (10 s limit). If the fairness floors make it infeasible it is re-solved without them, and if the solver fails a deterministic priority-greedy plan is used. Both fallbacks are labelled. Every result is checked again after solving (supply, gap, reachability, non-negativity). Unverified or stale stock is excluded unless a coordinator approves it.

Baselines on the same inputs: **nearest-source** (each site filled from its nearest source in priority order) and **proportional** (supply shared in proportion to gaps). Fairness is measured with Jain's index over site coverage ratios.

## 2. Low / base / high demand (robust pick)

`backend/app/engines/robust.py`. Expected people are multiplied by stated planning factors (low 0.85, base 1.0, high 1.2; editable in Settings). The MILP is solved at each level. Five candidates (three MILP plans plus the two baselines) are then tested at every level, and a source is charged for its own residents when it gives blankets away. The recommendation is the dispatchable plan with the best worst-case severity-weighted coverage. These factors are assumptions, not forecasts.

## 3. Experiment framework (new, 18 Dec)

`backend/app/engines/experiments.py`, `POST /v1/optimizations/experiment` (coordinator or admin, audited).

**Uncertainty model (stated assumptions).** For each sample k: a city factor c_k ~ U(low, high) and site noise n_jk ~ U(0.9, 1.1), so demand e_jk = round(expected_j · c_k · n_jk). Counted stock may be overstated: b_jk = ⌊stock_j · u_jk⌋, u_jk ~ U(0.9, 1). A source that holds less than it was asked to send ships proportionally less on every line. Unmet people per sample: U_k = Σ_j max(0, e_jk − (b_jk + received − sent)).

**Tail risk.** VaR_α is the smallest of the worst ⌈(1−α)K⌉ samples, and CVaR_α is their mean (α = 0.9, so the worst 10%). The ranking uses severity-weighted CVaR, the same weighting the dispatch objective uses. Ties are reported as ties.

**CVaR-MILP (Rockafellar–Uryasev, scenario form).**
```
minimise   η + 1/((1−α)K)·Σ_k z_k + λ'·Σ c_ij x_ij
s.t.       z_k ≥ Σ_j w_j·u_jk − η,  z_k ≥ 0
           u_jk ≥ e_jk − b_jk − Σ_i x_ij      (site j)
           u_ik ≥ e_ik − b_ik + Σ_j x_ij      (a source keeps fewer for its own people)
           u ≥ 0, plus the dispatch constraints above
```
It is solved on 30 **training** samples (seed s). Every strategy, the CVaR-MILP included, is scored on 300 **held-out** samples (seed s+1). Its plan passes the same post-solve constraint checks as the dispatch optimiser. It is an analysis tool only: it does not feed dispatch.

**Tests** (`backend/tests/test_experiments.py`): the VaR/CVaR arithmetic, the five strategies on identical demand, VaR ≤ CVaR ≤ max, identical results on a re-run with the same seed, a different input digest for a different seed, short sources shipping less, coordinator-only access, and an optimality check. On its own training samples, no other plan (dispatch MILP, both baselines, no movement) has a lower weighted CVaR than the CVaR-MILP plan.

### Measured results (seed 20261218, 300 held-out samples)

| Scenario | Strategy | Uncovered at base | Severity-wtd % | Blanket-km | Jain | Worst level % | Mean unmet | CVaR₀.₉ unmet | Weighted CVaR |
|---|---|---|---|---|---|---|---|---|---|
| LIVE | Nearest / Proportional | 0 | 100.0 | 1468 | 1.000 | 84.9 | 54.5 | 153.8 | 380.5 |
| LIVE | MILP | 0 | 100.0 | 1334 | 1.000 | 84.9 | 54.5 | 153.8 | 380.5 |
| LIVE | Robust pick (high-demand plan) | 19 | 97.8 | 1607 | 0.998 | 91.6 | **42.4** | **103.1** | **234.9** |
| LIVE | CVaR-MILP | 0 | 100.0 | 1459 | 1.000 | 85.6 | 48.3 | 132.1 | 351.7 |
| B | Nearest | 130 | 80.3 | 2173 | 0.753 | 69.0 | 192.0 | 328.7 | 1108.5 |
| B | Proportional | 130 | 83.6 | 1820 | 0.981 | 71.3 | 178.9 | 328.7 | 1018.3 |
| B | MILP = robust pick | 130 | 86.7 | 1565 | 0.983 | 73.5 | 184.2 | 328.7 | 932.0 |
| B | CVaR-MILP | 130 | 87.5 | 1447 | 0.967 | 74.1 | 186.8 | 328.7 | **909.1** |
| C | Nearest | 161 | 68.5 | 492 | 0.669 | 59.7 | 209.7 | 314.8 | 991.6 |
| C | Proportional | 161 | 72.4 | 485 | 0.892 | 62.4 | 202.2 | 314.8 | 916.4 |
| C | MILP = robust pick | 161 | 74.5 | 605 | 0.876 | 63.9 | 203.9 | 314.8 | 876.9 |
| C | CVaR-MILP | 161 | 75.6 | 643 | 0.867 | 64.7 | 204.8 | 314.8 | **855.4** |

What this shows, and what it does not:
- **LIVE** (supply exceeds demand): the robust pick has the lowest tail risk on the held-out samples. It leaves 19 people uncovered at today's estimate and moves the most blanket-km. With only 30 training samples, the CVaR-MILP beats the base MILP but not the robust pick.
- **B and C** (supply short): every plan uses all the stock, so unweighted unmet people are the same for all. The plans differ only in *who* is left short. The CVaR-MILP has the lowest severity-weighted tail. Proportional has the lowest *mean* unmet in B (178.9), and nearest-source and proportional move fewer blanket-km in C. No single strategy wins on every measure.
- Solver time: CVaR-MILP 7–14 ms (about 490 variables). The whole experiment, including 17 sensitivity solves, takes 55–95 ms.
- These are simulated pilot sites and stated assumptions. None of this has been validated against real outcomes.

### Sensitivity (scenario B, one parameter at a time)

| Parameter | Values | Effect |
|---|---|---|
| Fairness floor φ | 0 → 1 | Severity-weighted coverage 87.5 → 83.8%, blanket-km 1447 → 1769. Uncovered people unchanged (130). |
| Distance weight λ | 0 → 0.04 | At λ = 0 the solver ignores distance (3236 blanket-km). Any λ ≥ 0.005 gives 1565, with no loss of coverage. |
| Max route km | 15 → 50 | No change. Every route in B is under 15 km. |
| Supply factor | 0.7 → 1.0 | Uncovered 220 → 130, severity-weighted coverage 74.9 → 86.7%. |

All 17 sweep solves were optimal in all three scenarios (infeasibility rate 0.0). None needed a fallback, and none broke a constraint.

## 4. Reproducibility

Each run records an input digest (SHA-256 over sites, stock, demand, coordinates, settings, seed, sample counts, α and supply error) plus the numpy (2.5.5) and scipy (1.18.1) versions. Dispatch runs keep their full formulation (every s_i, d_j, w_j, f_j and the distance matrix) and their own digest.

## 5. Demand-estimate evaluation

`backend/app/engines/demand_eval.py`, `GET /v1/evaluations/demand`, Optimiser page. Every robust planning run (manual or by the Optimiser agent) stores each site's low/base/high estimate and the headcount it was built from. Each later field headcount is paired with the latest estimate made before it, within 48 h. The metrics are MAE, bias, MAPE and the share of headcounts inside the low–high band. They are compared with a persistence baseline (the previous headcount). The status is **insufficient data** below 10 pairs, **preliminary** below 30 and **measured** from 30. There are no real follow-up headcounts yet, so no accuracy is claimed.

**Not implemented:** training or calibrating a candidate demand model, and the approval/rollback flow for replacing one. The current estimator is a stated formula (headcount + weather surge, editable in Settings). Changing it is a human, audited settings change, and nothing changes automatically.
