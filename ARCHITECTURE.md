# WarmthGrid architecture

## System overview

Two ways to run the same code. Only the first has been run end to end; the second is a template that has not been deployed.

**1. Local, with AWS open-source tools (verified)**

```mermaid
flowchart LR
  UI[Next.js web server<br/>sessions · BFF proxy] -->|X-Internal-Key| API
  subgraph SAM[AWS SAM CLI: sam local, Lambda container images]
    API[ApiFunction<br/>FastAPI via Mangum]
    WF[WorkflowFunction<br/>4 Strands agents]
    SCH[ScheduledFunction]
  end
  API -->|async invoke via start-lambda| WF
  API --> DDB[(DynamoDB Local<br/>Docker)]
  WF --> DDB
  SCH --> DDB
  WF -->|Strands OllamaModel| OL[Ollama<br/>Qwen3 4B Instruct]
  API --> OM[Open-Meteo]
  SCH --> OM
```

Without SAM, the same FastAPI app also runs directly under uvicorn, with an in-memory repository (optionally saved to a JSON file) and agent runs on a background thread. No AWS account or credentials are needed for either path.

**1b. LocalStack (AWS emulator on this Mac)**

```mermaid
flowchart LR
  EB[EventBridge rule<br/>rate 5 min] --> Q[SQS queue]
  Q -->|Scheduled Event from the rule only| API[API: scheduled job]
  API -->|due sources only| SRC[Open-Meteo, SACHET, DUSIB]
  API --> S3[(S3: snapshots/, plans/)]
  API --> SNS[SNS topic] --> IN[SQS inbox<br/>stands in for email]
  APPROVE[Dispatch approved] --> API
```

All of this is emulated: LocalStack on 127.0.0.1:4566 with placeholder credentials. In AWS the rule's target is the scheduled Lambda, so the queue is local only. S3/SNS failures are recorded, never raised into the action that caused them. `WG_AWS_ENDPOINT_URL` is refused when `WG_ENV=aws`.

**2. AWS cloud (`infra/template.yaml`, not deployed)**

```mermaid
flowchart LR
  AMP[Amplify Hosting: Next.js] -->|X-Internal-Key from Secrets Manager| APIGW[API Gateway HTTP API]
  APIGW --> L1[Lambda: API]
  L1 -->|async invoke| L3[Lambda: agent worker]
  EB[EventBridge Scheduler<br/>every 30 min] --> L2[Lambda: scheduled refresh]
  L1 --> DDB[(DynamoDB)]
  L3 --> DDB
  L2 --> DDB
  L2 --> S3[(S3 snapshots)]
  L2 --> SNS[SNS alerts]
  L1 -->|approved plans| S3
  L1 -->|dispatch notices| SNS
  L3 -->|Strands BedrockModel| BR[Bedrock: open-weight model<br/>or deterministic mode]
```

The worker Lambda exists because an agent run (1–2 min on a model) outlasts API Gateway's 30 s limit: the API saves the run, invokes the worker asynchronously (no retries, at most 2 concurrent) and answers at once, and the page polls the stored events. The config refuses Ollama, DynamoDB Local and local Lambda endpoints when `WG_ENV=aws`.

## Backend layers

| Layer | Responsibility | Files |
|---|---|---|
| API | Routing, validation (Pydantic), the `{data, error, meta}` envelope, RBAC, `Idempotency-Key`, `If-Match`, security headers, 64 KB body limit, JSON logs with request IDs | `app/api/*`, `app/main.py` |
| Platform service | Orchestrates engines and the dispatch state machine; writes the audit trail | `app/services/platform.py` |
| Engines | Pure functions: weather, assessment (provenance, gap, score), allocation (MILP, baselines, metrics, verification), agent | `app/engines/*` |
| Repository | `MemoryRepository` (RLock, JSON file) and `DynamoRepository`, with the same interface and optimistic locking | `app/services/repository.py` |

The engines never call the LLM, and the LLM never writes data. The optimiser runs and verifies on its own.

## Data model (DynamoDB single table)

| PK | SK | Item |
|---|---|---|
| `LOC` | location id | Location (kind, coordinates, stock, verification, `version`) |
| `OBS` | timestamp#id | Field observation (headcount, blankets, reporter, verified flag) |
| `CFG` | `settings` / `scenario` | Operational assumptions and active scenario |
| `RUN` | run id | Optimisation run: inputs digest, formulation, three strategies |
| `PLAN` | plan id | Dispatch plan and lines (`version`) |
| `AUDIT#YYYY-MM-DD` | timestamp#id | Append-only audit event |
| `IDEM` | key | Idempotency record (request fingerprint, response) with TTL `expires` |
| `WF` | workflow id | Agent run: plan, steps, robust analysis, verification, proposed plan id |
| `WFEV#<workflow id>` | sequence | Agent event (append-only) |
| `DEMAND` | timestamp#id | Low/base/high demand estimate per site and the headcount it was built from (scored later against new headcounts) |
| `STOCK` | `STK-<site>-<resource>-<size>` | Stock record: on hand, reserved, quarantined, confirmed incoming and ETA, verified flag, counted at, source, simulated flag, `version` |
| `MOV` | timestamp#id | Immutable stock movement (MIGRATED, COUNT, RESERVE, RELEASE, DISPATCH_OUT, RECEIVE, RECEIVE_DAMAGED, RETURN, LOST, ISSUE) with actor, plan and line |
| `ISSUE` | timestamp#id | Aggregate issue of an ISSUED resource at a site (count only, no person data) |
| `MRUN` | run id | Multi-resource optimisation run: requirements digest, stages, three strategies, per-resource metrics |

Every write to a location, stock record or plan is conditional on `version`. Ledger changes (stock records, movements, issues, plan and the mirrored blanket figure on the location) commit in one `TransactWriteItems` of at most 100 items. The in-memory store enforces the same limit (`LEDGER_TX_LIMIT`), so tests catch a change DynamoDB would refuse.

Migration: on start-up `ResourceService.ensure_ledger()` creates a blanket stock record from each location's existing `stock` with one `MIGRATED` movement, only where no record exists (idempotent). `Location.stock` is kept as a mirror of the ledger blanket figure (on hand − quarantined), so the original blanket pipeline and its API are unchanged. Rollback: the legacy fields are never deleted; removing the `STOCK`/`MOV`/`ISSUE`/`MRUN` items returns the system to its pre-upgrade state. A delivery commits the plan line, the source stock and the destination stock in one `TransactWriteItems`, so either all of them change or none do.

## Provenance and the gap

Every headcount and stock value is wrapped as `{value, status, observed_at, source}`:

- **VERIFIED:** coordinator-verified and at most 8 h old.
- **STALE:** older than 12 h.
- **ESTIMATED:** unverified, between the two, or a baseline figure.
- **UNKNOWN:** no data. The gap is reported as unknown, the site is flagged, and nothing is treated as zero without an explicit, labelled assumption.

`Expected = latest headcount + round(headcount × surge%)`. The surge comes from a configurable table by weather class and site kind (street 0 / 10 / 25 %, shelter 0 / 10 / 20 %). `Gap = max(0, Expected − blankets on site)`.

## Live and demo data

Each location, observation, run and plan carries `simulated`. The active scenario sets the mode: `REAL` is LIVE (only `simulated=false` records), every other scenario is DEMO (only the simulated pilot). `Platform.locations()`, `runs()` and `plans()` filter by mode; a record from the other mode returns 404, and a plan cannot be made from the other mode's run. Real shelters come from DUSIB through `SourceService.on_update` → `Platform.sync_dusib`; their stock is UNKNOWN until counted and they have no coordinates until a coordinator sets them (`PUT /v1/locations/{id}/position`, Delhi NCR bounds, audited). Sites without coordinates are left off the map and out of the MILP, with a reason. Restoring demo data keeps real records.

## Priority score (prototype)

The score runs 0–100:
`0.35·cold_exposure + 0.35·gap_ratio + 0.15·unmet_scale + 0.15·data_uncertainty`

- **Tiers:** CRITICAL ≥ 65, HIGH ≥ 45, MODERATE ≥ 25.
- **Optimiser weight:** `w_j = 1 + 4·score/100`.
- **UI:** each factor's contribution is shown.

It is a transparent prioritisation heuristic, not a validated medical or mortality risk model.

## Allocation optimiser

The optimiser is a mixed-integer linear programme solved by HiGHS (`scipy.optimize.milp`):

```
maximise   Σ_ij w_j·x_ij − λ·Σ_ij c_ij·x_ij
subject to Σ_j x_ij ≤ s_i                       (source inventory)
           Σ_i x_ij ≤ d_j                       (destination gap)
           Σ_i x_ij ≥ f_j = ⌊φ·d_j·min(1, S/D)⌋ (fairness floor)
           x_ij = 0 if c_ij > max_route_km       (reachability)
           x_ij ≥ 0, integer
```

| Symbol | Meaning | Default |
|---|---|---|
| `c_ij` | Haversine distance × road factor | road factor 1.3 |
| `λ` | Distance weight | 0.01 |
| `φ` | Fairness floor | 0.5 |
| `max_route_km` | Longest allowed route | 35 |

Sources include only verified, eligible stock above the shelter reserve (10 %). Unverified or stale stock is excluded unless a coordinator explicitly approves that source for the run, and the approval is audited.

Robustness:
1. If the fairness floors make the problem infeasible, it is re-solved without them, and the run records why.
2. If the solver fails, a deterministic greedy priority allocation is used.
3. Every result, from the solver or the fallback, passes `verify()`, which checks each constraint before it is returned.
4. Runs store a SHA-256 digest of their inputs. All three strategies share the same inputs, so comparisons are like for like.

**Baselines:**
- **Nearest-source:** sites in id order take from the nearest stock.
- **Proportional:** supply split by need using largest remainders, filled from the nearest stock.

### Multi-resource optimiser (`engines/multi_allocation.py`)

`x[i,j,r] ∈ ℤ≥0` = items of resource r from source i to destination j. A variable exists only where i holds eligible surplus of r (verified, fresh, not reserved, not quarantined, reserve kept), j has a net shortage of r and the road estimate is within `max_route_km`. Supply and demand are indexed by r, so resources never substitute.

| Constraint | Form |
|---|---|
| Source surplus | Σ_j x[i,j,r] ≤ s[i,r] |
| Destination shortage | Σ_i x[i,j,r] ≤ d[j,r] |
| Vehicle per route | Σ_r ℓ_r·x[i,j,r] ≤ V (`vehicle_capacity_units` = 400) |
| Source dispatch per cycle | Σ_{j,r} ℓ_r·x[i,j,r] ≤ C (`source_dispatch_capacity_units` = 1200) |
| Destination storage (optional) | Σ_{i,r} ℓ_r·x[i,j,r] ≤ K_j, only for a site whose `storage_capacity_units` a coordinator entered (`PUT /v1/locations/{id}/storage-capacity`, Cedar action `set_storage_capacity`). K_j = capacity − load of stock on hand, confirmed incoming and in transit to it. Both baselines and the post-solve check apply the same limit; a site without an entered value is unconstrained. Not set in the pilot data |
| Fairness floor | Σ_i x[i,j,r] ≥ ⌊φ·d[j,r]·min(1, S_r/D_r)⌋ for reachable j |

ℓ_r is a load factor in **blanket-equivalents** (blanket 1.0, mat 1.5, jacket 0.8, thermal 0.4, shawl 0.3, cap 0.08, socks and gloves 0.05 per pair): a planning assumption about bulk, so that a load of socks is not counted like a load of blankets.

Stages, each holding the previous optimum: (1) maximise Σ w·x with w = site severity weight (1–5) × 2 for a CRITICAL shortage of r; (2) minimise load-km Σ ℓ_r·c_ij·x; (3) minimise the number of routes used (binary y_ij, x ≤ M·y). If the floors are jointly infeasible, a stage 0 finds the largest t ≤ 1 for which t·floors are feasible, and every reduced floor is listed in the run. Status is "optimal" only if every stage solved to optimality. A failed solve falls back to a priority-greedy heuristic labelled "fallback — not optimal". Nearest-source and proportional baselines share the same capacities and are reported per resource (demand, supply, fulfilled, unmet, coverage, item-km and load-km, utilisation, Jain fairness index, critical sites resolved and unresolved).

**Experiments and uncertainty** (`engines/experiments.py`, analysis only, never dispatched):
- The same inputs go to nearest, proportional, the MILP, the robust worst-case pick and a CVaR-MILP (Rockafellar–Uryasev scenario form, solved on 30 training samples).
- All five are scored on 300 held-out samples of demand (city factor × site noise) and counted stock (up to 10% overstated). Reported measures: mean, VaR and CVaR of unmet people.
- One-at-a-time sensitivity sweeps cover φ, λ, max route and supply.
- An input digest plus the seed and library versions makes every result repeatable.

**Demand evaluation** (`engines/demand_eval.py`): each later headcount is paired with the latest stored estimate before it. The output is MAE, bias and band coverage against a persistence baseline. Nothing is retrained automatically.

Details and measured results: [docs/OPTIMISATION_METHODOLOGY.md](docs/OPTIMISATION_METHODOLOGY.md).

## Dispatch state machine

```
PROPOSED ──approve──▶ APPROVED ──issue──▶ DISPATCHED ──confirm lines──▶ PARTIALLY_DELIVERED ─▶ COMPLETED
    │                     │                    │
    └──reject──▶ REJECTED └──cancel──▶ CANCELLED ◀┘
```

- Only coordinators and admins approve, issue or cancel. Field volunteers and coordinators confirm deliveries.
- Approval re-checks available stock net of other approved plans.
- A run can have only one active plan, so a duplicate proposal returns 409.
- Every mutation needs `If-Match: <plan version>`. Retries with the same `Idempotency-Key` replay the stored response, and a key reused with a different body returns 409.
- Delivery rejects duplicates and over-delivery. Inventory changes only at confirmed delivery.

### Multi-resource (ledger) plans

| Event | Stock effect |
|---|---|
| Propose | None. Refused if the run's verification has errors, or if dispatching it could not commit in one transaction (2 × source stock records + 1 + blanket sources > 100) |
| Approve | Source `reserved += qty` (RESERVE), atomically; refused for stale, unknown or unverified sources |
| Dispatch | Source `on_hand −= qty`, `reserved −= qty`; one DISPATCH_OUT per source stock record, listing its plan lines (`line_ids`), so an eight-resource plan of 100+ lines still commits in one transaction. Quantity is in transit, not at either site |
| Confirm | Destination `on_hand += good + damaged`, `quarantined += damaged` (RECEIVE, RECEIVE_DAMAGED). Line becomes DELIVERED, SHORT or FAILED. Issued resources at street sites become an issue record |
| Reconcile | Coordinator only: missing quantity RETURNED (back to source) or LOST (movement only) |
| Cancel | Only before dispatch; releases reservations (RELEASE). After dispatch the only route is reconcile |

The original blanket plans keep their earlier semantics (stock moves at confirmed delivery). Both pipelines subtract the other's reservations from available stock.

## Agents (Strands Agents)

`backend/app/agents/`. The model provider is a setting: `ollama` (local default), `bedrock`, `deterministic` (and an empty `sagemaker` slot). Strands builds an `OllamaModel` or `BedrockModel` (`providers.py`).

| Step | Output type | Tools | Code that overrides the model |
|---|---|---|---|
| Supervisor | `RunPlan` | `get_situation` | The three specialist steps always run, in order |
| Field Intelligence | `FieldBrief` | `get_weather`, `get_data_quality`, `get_field_reports` | Stale and unknown site lists are replaced with the real ones; differences are recorded |
| Optimiser | `OptimiserSummary` | `run_optimiser`, `get_allocation`, `compare_strategies`, `compare_demand_levels` | The solver runs even if the model doesn't call it; the tool takes no quantities |
| Verifier | `VerifierComment` | `get_check_results`, `get_agent_claims` | 15 code checks (`verifier.py`) set the verdict; model text cannot change it |

- **Running a step:** `runner.py` runs each step with a turn limit, a tool-call budget, a wall-clock timeout and a cancel signal. Each step gets one retry, then a deterministic fallback that is labelled as such.
- **Event log:** `workflow.py` saves every step start, model call, tool call, output, validation, retry, fallback and error as an `AgentEvent`.
- **Untrusted text:** field-report text reaches a model only inside a fence that marks it as untrusted data (`safety.py`).
- **Proposing and approving:** a dispatch plan can be proposed only from a verified run. It is re-checked against current stock first, and `create_plan` refuses any run the Verifier rejected. Approval is the existing human step.

The older single-agent explainer (`engines/agent.py`) still serves the per-page "Explain" buttons with the same provider setting.

## Security model

- **Authentication:** the app owns its accounts. Passwords are hashed with scrypt (salted, memory-hard). TOTP two-step verification is required for admins and coordinators, and one-time recovery codes are issued. Sessions are server-side, revocable, and kept in an httpOnly cookie on the web server. Repeated failed sign-ins lock the account, and sign-in is rate-limited per client. With DynamoDB storage the limit is shared by every instance through the table (`app/services/ratelimit.py`).
- **Operations:** `/v1/ops/metrics` gives each instance's request, error and latency figures per route. In AWS, CloudWatch alarms and log metric filters (template) notify the SNS alert topic. Sources that fail twice in a row raise an SNS alert themselves. `app/ops/backup.py` backs up and restores both stores and checks the read-back. See `docs/OPERATIONS.md`.
- **Private API:** only the Next.js server talks to the API, and it adds `X-Internal-Key`. Without that key the API answers 404. Every `/v1` data route also needs a session.
- **Roles (RBAC):** viewer, field volunteer, coordinator and admin, checked on the server for every action. The agents act with the coordinator's permissions but have no tool that writes data.
- **Cedar (second layer):** each role check also evaluates `backend/app/security/policies/warmthgrid.cedar` (deny by default, typed schema). Both must allow; denials are audited as `authz.denied`.
- **IAM (template):** each function gets only the actions it uses, on its own resources. Bedrock access covers one model ARN. The API may invoke only the worker function.
- **Frontend:** holds no credentials or keys, and the browser never sees the API's address.

See [docs/SECURITY_REVIEW.md](docs/SECURITY_REVIEW.md).

## Frontend

- **Pages:** Next.js App Router, nine client pages sharing a `useResource` / `useMutation` cache that refetches after mutations.
- **Design tokens:** Tailwind v4 `@theme` with charcoal and graphite surfaces, emerald for action and success, amber for warning, controlled red for critical, and every text token at ≥ 4.5:1 contrast. The type is Geist.
- **Charts:** ECharts, tree-shaken and lazy-loaded with ARIA descriptions.
- **Map:** MapLibre GL with the CARTO dark basemap, lazy-loaded, with workers served from `/public`.
- **Motion:** Motion handles transform and opacity only, and everything honours `prefers-reduced-motion`.
