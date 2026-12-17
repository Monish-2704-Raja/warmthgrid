# WarmthGrid architecture

## System overview

```mermaid
flowchart LR
  subgraph Browser
    UI[Next.js 15 app<br/>MapLibre · ECharts · Motion]
  end
  subgraph AWS
    AMP[Amplify Hosting] --> UI
    APIGW[API Gateway HTTP API<br/>Cognito JWT authorizer · throttling]
    L1[Lambda: API<br/>FastAPI via Mangum]
    L2[Lambda: scheduled refresh]
    EB[EventBridge Scheduler<br/>every 30 min]
    DDB[(DynamoDB<br/>single table)]
    S3[(S3 snapshots)]
    SNS[SNS alerts]
    BR[Amazon Bedrock<br/>Strands Agents]
  end
  OM[Open-Meteo forecast API]
  UI -->|HTTPS JSON| APIGW --> L1
  L1 --> DDB
  L1 -->|read-only tools| BR
  L1 --> OM
  EB --> L2 --> OM
  L2 --> DDB
  L2 --> S3
  L2 --> SNS
```

Locally, the same FastAPI app runs under uvicorn with an in-memory repository (optionally persisted to a JSON file), the deterministic explainer, and demo header roles. No AWS credentials are needed.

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

Every write to a location or plan is conditional on `version`. A delivery commits the plan line, the source stock and the destination stock in one `TransactWriteItems`, so either all of them change or none do.

## Provenance and the gap

Every headcount and stock value is wrapped as `{value, status, observed_at, source}`:

- **VERIFIED:** coordinator-verified and at most 8 h old.
- **STALE:** older than 12 h.
- **ESTIMATED:** unverified, between the two, or a baseline figure.
- **UNKNOWN:** no data. The gap is reported as unknown, the site is flagged, and nothing is treated as zero without an explicit, labelled assumption.

`Expected = latest headcount + round(headcount × surge%)`. The surge comes from a configurable table by weather class and site kind (street 0 / 10 / 25 %, shelter 0 / 10 / 20 %). `Gap = max(0, Expected − blankets on site)`.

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

## AI relief coordinator

A Strands `Agent` on a `BedrockModel` gets four read-only tools: `get_weather`, `get_priorities`, `get_allocation` and `get_deterministic_summary`. The system prompt forbids inventing figures and states that the agent cannot approve, dispatch, confirm or edit.

If Bedrock is unavailable (no credentials, `WG_AGENT_MODE=deterministic`, or an error), the same topics are answered by a deterministic template explainer built from the engine output. The UI labels which source produced each explanation.

## Security model

- **Authentication:** Cognito user pool, admin-created users only, optional TOTP MFA. API Gateway validates the JWT, and the role comes from `custom:role` (admin-writable only) or the highest-privilege `cognito:groups` entry. Unknown roles degrade to viewer.
- **Demo auth:** the `X-Demo-Role` header is for local development. The app refuses to start with it when `WG_ENV=aws` unless `WG_ALLOW_DEMO_AUTH_IN_AWS=true` is set explicitly, and wildcard CORS is refused in AWS.
- **IAM:** each function gets only the actions it uses on its own resources (no wildcards). S3 denies non-TLS access, and SNS uses KMS.
- **Frontend:** no credentials of any kind. Only `NEXT_PUBLIC_API_URL` and the map style URL are public configuration.

See [docs/SECURITY_REVIEW.md](docs/SECURITY_REVIEW.md).

## Frontend

- **Pages:** Next.js App Router, nine client pages sharing a `useResource` / `useMutation` cache that refetches after mutations.
- **Design tokens:** Tailwind v4 `@theme` with charcoal and graphite surfaces, emerald for action and success, amber for warning, controlled red for critical, and every text token at ≥ 4.5:1 contrast. The type is Geist.
- **Charts:** ECharts, tree-shaken and lazy-loaded with ARIA descriptions.
- **Map:** MapLibre GL with the CARTO dark basemap, lazy-loaded, with workers served from `/public`.
- **Motion:** Motion handles transform and opacity only, and everything honours `prefers-reduced-motion`.
