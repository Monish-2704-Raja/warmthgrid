# WarmthGrid: Winter Hacks 2026 write-up

**Team Nexora** · WeMakeDevs × AWS Builder Center

## The problem

On a cold Delhi night, the people most at risk are often outside every shelter, while spare blankets sit somewhere else. A coordinator has a weather app, an inventory spreadsheet and a map, but none of them says *which blankets should move where, before dark, and why*. Headcounts are incomplete, field reports age quickly, and "send from the nearest store" quietly leaves some sites with nothing.

## What we built

WarmthGrid turns a forecast, field observations and inventory into a human-approved dispatch plan in under a minute:

1. **Predict the need.** A live Open-Meteo forecast is classified against the IMD cold-wave criterion and our internal NORMAL / COLD / SEVERE rule. Expected people and the warmth gap are computed for every site, and every number carries a VERIFIED / ESTIMATED / STALE / UNKNOWN provenance. Unknowns are never quietly treated as zero.
2. **Position the resources.** A mixed-integer linear programme (SciPy / HiGHS) weighs each site by an explainable priority score, penalises distance and guarantees a fairness floor. It excludes unverified stock unless a coordinator approves it, and every result is checked against the constraints before anyone sees it.
3. **Prove it.** The same inputs are solved by nearest-source and proportional allocation and compared on coverage, worst-site coverage, fairness, sites short and blanket-km. When a simpler strategy wins on a metric, the app says so.
4. **Keep humans in charge.** A Strands Agent on Amazon Bedrock explains the plan with read-only tools. People approve, dispatch and confirm. Inventory changes only on confirmed delivery, guarded by optimistic locking, idempotency keys and transactional writes, and every step is audited.

## Results (simulated severe cold wave)

| | Nearest-source | Proportional | WarmthGrid |
|---|---|---|---|
| Severity-weighted coverage | 80.3 % | 83.6 % | **86.7 %** |
| Worst-site coverage | 0 % | 68.2 % | **68.4 %** |
| Blanket-km | 2,173 | 1,819.6 | **1,564.6** |

Supply covers the same 850 people under every strategy. The optimiser directs those blankets to the most exposed sites, leaves no site at zero, and moves them 28 % less distance than the nearest-source habit.

## How we used AWS

- **Amplify Hosting** runs the Next.js command centre.
- **API Gateway** (HTTP API, Cognito JWT authorizer) sits in front of a **Lambda** container running FastAPI and SciPy.
- **DynamoDB** single table: optimistic locking, transactional deliveries, PITR.
- **EventBridge Scheduler** refreshes the forecast every 30 minutes; a scheduled Lambda writes snapshots to **S3** and raises **SNS** alerts on severe nights.
- **Amazon Bedrock** through **Strands Agents** provides explanations, with a deterministic fallback.
- The whole stack is defined in one **AWS SAM** template with least-privilege IAM.

Everything also runs locally with no AWS account, which is how we developed and tested it. We have not deployed the stack yet, and we say so in the docs.

## Quality

- **Tests:** 75 backend tests, including property tests of the optimiser's constraints, and 27 Playwright tests covering the full ten-step coordinator workflow, every page, 375 px layouts, reduced motion, and axe WCAG 2.1 AA with zero violations.
- **Security review:** automated scans plus manual review; all findings fixed and documented.

## Honesty notes

Operational data is a clearly labelled **simulated** Delhi pilot placed at real neighbourhood coordinates. It is not DUSIB data and does not represent real shelters. The priority score is a transparent prototype heuristic, not a medical risk model.

## What's next

Cognito sign-in in the web app, partner onboarding for real shelter counts, a routing engine for road distance, SMS dispatch to field teams, and calibrating the score against outcome data with relief partners.
