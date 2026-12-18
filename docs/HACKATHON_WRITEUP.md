# WarmthGrid: Winter Hacks 2026 write-up

**Team Nexora** · WeMakeDevs × AWS Builder Center

*Predict the need. Position the resources. Protect the vulnerable.*

## The problem

On a cold Delhi night, the people most at risk are often outside every shelter, while spare blankets sit somewhere else. A night-shelter coordinator has a weather app, a stock spreadsheet and a map. None of them says *which blankets, mats, jackets, thermals, socks, caps, gloves and shawls should move where before dark, and why*. One store may hold spare jackets while a shelter two kilometres away has none, and nobody can see it in time. Headcounts are incomplete and field reports age quickly. And the usual habit of sending from the nearest store quietly leaves some sites with nothing.

## What we built

WarmthGrid turns a forecast, field reports and stock counts into a dispatch plan a coordinator can check and approve in a couple of minutes. It plans eight winter-protection resources through one framework: two are reused at a shelter (blankets and quilts, sleeping mats) and six are issued to people (jackets, thermals, socks, caps, gloves, shawls). Food, medicine, heaters and fuel are out of scope.

1. **Predict the need.**
   - A live Open-Meteo forecast is classified using the IMD cold-wave criterion and our own NORMAL / COLD / SEVERE rule.
   - Expected people and a requirement per site and resource are worked out: reusable items have a target stock level, issued items subtract what was already handed out this week. Cold, wind and rain adjust the requirement through a table labelled as planning assumptions, not official standards.
   - Each site-resource pair is CRITICAL SHORTAGE, MODERATE SHORTAGE, ADEQUATE, SURPLUS, UNKNOWN or STALE, with a one-line reason.
   - Every number is marked VERIFIED, ESTIMATED, STALE or UNKNOWN, and unknowns are never treated as zero.
2. **Position the resources.** A SciPy (HiGHS) integer programme decides every quantity. The multi-resource model `x[source, destination, resource]` never substitutes one item for another, counts vehicle load in blanket-equivalents, and optimises in stages (severity-weighted coverage, then load-km, then fewest routes), reporting any fairness floor it had to relax. The original blanket model:
   - It weighs sites by an explainable priority score.
   - It penalises distance and guarantees every site a minimum share.
   - It leaves unverified stock alone unless a coordinator approves using it.
   - It solves at low, base and high demand, tests each plan at all three, and recommends the plan with the best worst case.
3. **Four agents explain and check the plan.** They run on Strands Agents with an open-weight model (Qwen3 4B Instruct, through Ollama):
   - a **Supervisor**;
   - a **Field Intelligence** agent that reviews weather, data quality and field reports;
   - an **Optimiser** agent that runs the solver and compares strategies;
   - a **Verifier**.
   The agents use read-only tools. The Verifier's verdict comes from 15 code checks, which also flag invented numbers, wrong counts and claims that something was approved or delivered.
4. **Keep people in charge.**
   - Only a verified plan can be proposed, and only a coordinator can approve it.
   - Every stock change is an immutable movement: approval reserves, dispatch moves stock into transit, and only what is received is added at the destination. Damaged items are quarantined; missing items are closed by a coordinator as returned or lost. Version checks, idempotency keys and transactional writes guard each step.
   - Every step is in the audit log.
   - The Agent command centre shows each run's model calls, tool calls, checks and timings, all read from the stored events.

## Results (simulated data)

**Strategy comparison, severe cold wave, base demand:**

| | Nearest-source | Proportional | WarmthGrid |
|---|---|---|---|
| Severity-weighted coverage | 80.3 % | 83.6 % | **86.7 %** |
| Worst-site coverage | 0 % | 68.2 % | **68.4 %** |
| Blanket-km | 2,173 | 1,819.6 | **1,564.6** |

There aren't enough blankets for everyone, so every strategy covers the same 850 people. The optimiser sends those blankets to the most exposed sites, leaves no site at zero, and moves them 28 % less distance than the nearest-store habit.

**Worst case across low, base and high demand** (severity-weighted coverage; recommended plan vs nearest-source vs proportional):

| Scenario | Recommended plan | Nearest-source | Proportional |
|---|---|---|---|
| Live forecast (17 Dec) | 91.5 % | 84.9 % | 84.9 % |
| Severe cold wave | 73.5 % | 69.0 % | 71.3 % |
| Inventory disruption | 63.9 % | 59.7 % | 62.4 % |

The app lists where the recommendation loses:
- **Live forecast:** it covers 97.7 % at base demand, against 100 % for the simpler plans.
- **Inventory disruption:** the plan solved for low demand has a better worst case (65.8 %). The app doesn't recommend it, because it would take more blankets from two shelters than they can spare at the current estimate.

Our agent evaluation found that last problem. Before the fix, that plan was recommended, and the Verifier rejected every run in that scenario.

**Under sampled uncertainty** (18 Dec). We drew 300 nights, each with a city-wide demand factor, site noise and up to 10 % overstated stock counts, and scored every strategy on the same samples. Mean of the worst 10 % of nights (CVaR₀.₉), in unmet people:

| Scenario | Nearest | Proportional | MILP | Robust pick | CVaR-MILP |
|---|---|---|---|---|---|
| Live forecast | 153.8 | 153.8 | 153.8 | **103.1** | 132.1 |
| Severe cold wave (severity-weighted) | 1108.5 | 1018.3 | 932.0 | 932.0 | **909.1** |
| Inventory disruption (severity-weighted) | 991.6 | 916.4 | 876.9 | 876.9 | **855.4** |

No strategy wins everywhere. In the live case, the robust pick leaves 19 people short at today's estimate. In the cold wave, proportional has the lowest average. The CVaR-MILP is solved on separate training samples and is an analysis tool, not the dispatch plan. Method: `docs/OPTIMISATION_METHODOLOGY.md`.

**Multi-resource comparison, severe cold wave (scenario B), base demand, all eight resources** (measured 18 Dec):

| | Nearest-source | Proportional | WarmthGrid MILP |
|---|---|---|---|
| Items moved (supply-limited) | same | same | same |
| Critical site-resource shortages left (of 76) | 39 | 30 | **27** |
| Load-km (blanket-equivalent × km) | 5,581 | 5,321 | **5,103** |
| Routes | 21 | 18 | 18 |
| Jain fairness, blankets / mats | 0.25 / 0.23 | **1.00 / 1.00** | 0.45 / 0.45 |

The optimiser concentrates scarce stock on critical shortages, so it is less evenly spread than proportional allocation. Solver status: optimal in all three stages, no fairness floor relaxed.

## How we used AWS

We could not activate an AWS cloud account: signing up asked for a payment commitment the team could not make. So WarmthGrid runs on **AWS open-source tooling locally**, and we say exactly what ran:

| Component | What it does here | Verified |
|---|---|---|
| **Strands Agents** (AWS open-source agent SDK) | Runs the four agents, their tools and structured outputs on Qwen3 4B via Ollama | Yes: real runs, stored traces |
| **AWS SAM CLI** | Builds our three Lambda functions as container images. `sam local start-api` serves the API Lambda; `sam local start-lambda` receives the asynchronous hand-off to the agent-worker Lambda; `sam local invoke` runs the scheduled forecast refresh. | Yes: full agent run through the local Lambdas (`WF-6E3B093646`, 85.6 s) |
| **AWS Lambda Python base image** | The runtime inside those containers | Yes |
| **Amazon DynamoDB Local** | Runs the real DynamoDB repository code (conditional writes, transactions) | Yes: the 10-step workflow test passes against it |
| AWS cloud services (API Gateway, Lambda, DynamoDB, S3, EventBridge Scheduler, SNS, Secrets Manager, Bedrock, Amplify) | Defined in one SAM template with least-privilege IAM; passes `sam validate --lint` | **Not deployed** |

## Quality

- **Tests (18 Dec, after the multi-resource upgrade):** 368 backend tests pass with DynamoDB Local and LocalStack running (360 pass and 8 skip without them; 281 before the upgrade). That includes the 49 agent evaluation cases in deterministic mode. 55 Playwright tests pass (one opt-in screenshot test skipped), covering sign-in with two-step codes, the full coordinator workflow, the Agent command centre, the strategy experiment, every page, 375 px layouts, reduced motion, and axe WCAG 2.1 AA with zero violations. A local load test of 20 users for 60 s gave 0 failures and p95 66 ms.
- **Agent evaluation on the real model (18 Dec):** 35 cases: normal, missing, stale, conflicting and malicious input, failed sources and tools, broken or lying models, and infeasible allocation. Qwen3 4B passed 34/35. The failure was a real bug: the Verifier's fallback quoted an injected "stock was updated" and then crashed on its own safety check. It's fixed and the re-run passes. 96.9 % of model answers passed schema validation, and a full run takes a median of 67 s. Details are in `docs/AGENT_EVALUATION.md`.
- **Multi-resource re-evaluation (18 Dec):** 49 cases including 14 multi-resource ones. Qwen3 4B passed 47/49; both failures were our harness mistaking "before the plan is approved" for a claim of approval. We fixed the pattern, added a test and re-ran both cases, which pass. Full re-run 19 Dec 00:46 IST after the overnight fixes: **49/49 in a single run**, 92.3 % of agent steps answered by the model, median run 71 s; the Verifier flagged untraceable numbers in 7 runs, as designed.
- **Security:** Bandit, pip-audit, npm audit, cfn-lint and a gitleaks scan of the full history; findings and fixes are in `docs/SECURITY_REVIEW.md`. The security controls include:
  - server-side sessions and TOTP two-step for coordinators and admins;
  - account lockout and sign-in rate limiting;
  - a private API reachable only through the web server;
  - CSRF and origin checks;
  - role checks on the server for every action.

## AI tools we used

| Tool | How |
|---|---|
| **Claude (Anthropic), in Claude Code** | Our main engineering assistant: architecture, most of the code, tests, security review and documentation, working in our repository under our direction. This includes the multi-resource upgrade (18 Dec): catalogue, stock ledger and migration, demand, optimiser, dispatch lifecycle, agent checks, tests and these documents. We reviewed and directed the work and made the product decisions. |
| **Strands Agents** (Apache-2.0) | The agent framework inside the product |
| **Qwen3-4B-Instruct-2507** (Alibaba Qwen team, Apache-2.0) | The open-weight model the agents run on |
| **Ollama** (MIT) | Runs the model locally |

## Credits and licences

**Data:**
- Open-Meteo forecast data under CC BY 4.0.
- OpenStreetMap contributors (ODbL).
- Map tiles by CARTO.

**Libraries:**
- FastAPI, Pydantic, SciPy (HiGHS), Strands Agents, boto3.
- Next.js, React, Tailwind CSS, Framer Motion, Apache ECharts, MapLibre GL JS.

**Tools:** AWS SAM CLI and DynamoDB Local.

All are used under their own licences.

## Honesty notes

- **Simulated data:** shelter and stock data is a clearly labelled simulated Delhi pilot placed at real neighbourhood coordinates. It isn't DUSIB data and doesn't describe real shelters.
- **Priority score:** a transparent prototype heuristic, not a medical risk model.
- **Demand levels:** stated planning assumptions, not forecasts.
- **Planning assumptions:** issue ratios, coverage, weather rules and load factors are our configurable assumptions, not humanitarian standards.
- **Optimiser vs baselines:** in the severe cold wave all three strategies move the same quantities because supply is the limit. The optimiser resolves more critical shortages and uses fewer load-km, but proportional allocation spreads items more evenly. We report that, not a win on every measure.
- **Limits of the agents' checks:** they catch wrong numbers, wrong counts and action claims, but not every wrong comparison or contradictory sentence. The plan's figures always come from the solver.

## What's next

- DUSIB shelter occupancy: the team approved reuse on 18 Dec and it is on in our local setup (off by default in code). There are still no published reuse terms, so anyone else running WarmthGrid should make their own decision.
- Deploying to AWS once an account is available, with Bedrock running an open-weight model.
- A shared rate-limit store, monitoring and alerting, and backups with a tested restore.
- A field pilot with a relief NGO.
