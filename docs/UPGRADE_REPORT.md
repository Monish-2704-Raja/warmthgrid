# WarmthGrid agentic upgrade: completion report

**Team:** Nexora · **Hackathon:** Winter Hacks 2026 (WeMakeDevs × AWS Builder Center)
**Report date:** 18 Dec 2026 · **Repository:** https://github.com/Monish-2704-Raja/warmthgrid (branch `main`, commit `ad27827`)

This report covers the upgrade described in "WarmthGrid: final execution prompt (team NEXORA)". It covers what was built, how each part was proven, what changed along the way, and what is left. Every figure here was measured on this machine. Anything not run for real is marked as such.

---

## 1. Summary

WarmthGrid was a working winter-relief planning app: a forecast, field reports, an optimiser and a human-approved dispatch workflow. It is now an **agentic** app:

- **Four agents** (Supervisor, Field Intelligence, Optimiser, Verifier) run on **Strands Agents** with an **open-weight model** (Qwen3 4B Instruct, through Ollama) on this Mac. Each makes real model calls and real tool calls.
- **The optimiser still decides every quantity.** Models only explain and check. The Verifier's verdict comes from 15 code checks, and the model's text cannot override it.
- **Planning is robust to demand.** The optimiser solves at low, base and high demand, tests each plan at all three, and recommends the one with the best worst case that can actually be dispatched today.
- **The Agent command centre** shows every run step by step, built only from stored events. A dispatch plan can be proposed only from a run that passed its checks, and a person approves it.
- **AWS open-source tooling runs the backend locally.** The AWS SAM CLI runs our three Lambda functions as containers, and DynamoDB Local runs the real database code. The team could not activate an AWS cloud account (signup asked for a payment commitment), so **nothing is deployed to AWS**, and every document says so.
- **A 25-case evaluation** tests the agents with normal, missing, stale, conflicting and malicious input, broken tools and models, and impossible allocations. Qwen passed 25/25. The evaluation also found **two real bugs**, both now fixed.
- **Tests:** 167 backend and 45 browser tests pass, with clean security scans. The code is pushed to GitHub.

**Eligibility:** the team confirmed the project was first started after 8 AM IST on 17 Dec 2026. The first commit is `135cea0` at 16:18 IST, 17 Dec.

---

## 2. Timeline

| When (IST) | Commit | What |
|---|---|---|
| 17 Dec 16:18 | `135cea0` | Hackathon version: 7 engines, dark command-centre UI |
| 17 Dec 18:34 | `5c7c89c` | Production round: sign-in with two-step, private API, messaging, light/dark theme |
| 17 Dec 18:37 | `7976428` | STATUS.md: eligibility answer and test baseline (99 backend, 41 browser) |
| 17 Dec 18:56 | `7b8cbd4` | **P0.1** model provider setting, Qwen3 4B via Strands, benchmark |
| 17 Dec 19:18 | `bae4ae2` | **P0.2** four agents, stored events, code checks with the final say |
| 17 Dec 19:27 | `c945c2c` | **P0.3** low/base/high demand planning |
| 17 Dec 19:37 | `17268f2` | **P0.4** Agent command centre, proposals only from verified runs |
| 17 Dec 19:42 | `e39f135` | **P0.5 prep** agent-worker Lambda, open-weight Bedrock default |
| 17 Dec 20:43 | `b99794a` | **P0.5 (changed)** local AWS open-source path |
| 18 Dec 06:33 | `ad27827` | **P0.6** evaluation set, two bug fixes, scans, submission docs |
| 18 Dec | push | `main` and `agentic-upgrade` pushed to GitHub |

From the first commit to now: 134 files changed, about 11,000 lines added. The agentic upgrade alone (since `5c7c89c`) is 71 files and about 6,200 lines.

---

## 3. What was built, stage by stage

### P0.1: real model through Strands

- **Provider setting:** `WG_MODEL_PROVIDER` = `ollama` (default locally), `bedrock` or `deterministic`, plus an empty `sagemaker` slot for later. AWS mode refuses `ollama`, because a Lambda can't reach a laptop. Settings → Language model shows the active provider, model and reachability, and every explanation says which model wrote it.
- **Model choice:**
  - **Chosen:** `qwen3:4b-instruct` (Qwen3-4B-Instruct-2507, Apache-2.0). It uses 4.0 GB of memory at a 16k-token context and runs entirely on the GPU.
  - **Rejected:** the plain `qwen3:4b`. It writes long reasoning first: 3 of 5 tasks ran out of room before answering, and it took about 13.6 s per answer.
- **Benchmark:** 5 WarmthGrid tasks, 3 runs each, all real calls (`docs/benchmarks/ollama-qwen3-4b-instruct.json`):
  - 93.3 % pass;
  - the tool was called and the output schema was valid every time;
  - median 2.3 s per answer.
- **Safety:** field-report text reaches a model only inside a fence that marks it as untrusted data.

### P0.2: four agents

- **The run:** `backend/app/agents/workflow.py` runs Supervisor → Field Intelligence → Optimiser → Verifier, each with a typed output.
- **Limits:** each step has a turn limit, a tool-call budget, a time limit and one retry. A run can be cancelled. Each step falls back to its labelled deterministic answer.
- **What code guarantees:**
  - the three specialist steps always run, in order;
  - the solver runs even if the model doesn't call it;
  - the Optimiser's tool takes no quantities;
  - the stale and unknown site lists come from the data, not the model.
- **The Verifier** (`verifier.py`) runs 15 code checks: quantities, supply and demand limits, current stock, fairness, freshness, unknown inputs, and the explanation's numbers, counts and claims.
- **Stored events:** every step, model call, tool call, validation, retry, fallback and error is saved as an event, in memory or DynamoDB.
- **Security fix found here:** read endpoints could be reached through the web proxy without signing in. Every data route now needs a session.

### P0.3: low, base and high demand

- **Demand levels:** expected people × 0.85, 1.0 and 1.2. These are stated planning assumptions, not forecasts, and can be changed in settings.
- **How a plan is picked:**
  - The integer programme is solved at each level.
  - Five candidates (three solved plans, nearest-source and proportional) are tested at all three levels.
  - The plan with the best worst-case severity-weighted coverage is recommended.
- **Where it loses:** every level where another plan does better is listed in the app.

### P0.4: Agent command centre

- **The page:** `web/src/app/(app)/command/page.tsx` shows run history, the four steps, the checks, the demand-level table and the full event log. It updates only while a run is going.
- **Proposing a plan:** only verified runs can be proposed. The plan is checked again against current stock first, and each run can produce one plan. Approval is the existing human step.
- **Rejected plans:** a plan the Verifier rejected is refused everywhere, including the ordinary dispatch route.

### P0.5: AWS, changed to the local open-source path

- **Prep for the cloud:**
  - Agent runs take 1–2 minutes but API Gateway stops waiting after 30 s, so the API saves the run and hands it to a separate **worker Lambda**.
  - The Lambda would not have started in AWS (the provider defaulted to `ollama`); fixed.
  - The Bedrock permission is narrowed to one open-weight model.
- **Change of plan:** the AWS signup asked for a payment commitment the team couldn't make. On your instruction, no payment details, no paid plan and no paid resources were used.
- **What runs instead, all verified:**
  - **AWS SAM CLI** builds the three Lambda container images. `sam local start-api` serves the API, `sam local start-lambda` receives the hand-off to the worker, and `sam local invoke` runs the scheduled forecast refresh.
  - **DynamoDB Local** (Docker) runs the real DynamoDB code: conditional writes and transactions.
  - **Ollama** serves Qwen to the Lambda containers through `host.docker.internal`.
- **Evidence:** run `WF-6E3B093646` went API Lambda → worker Lambda (accepted with a 202) → four Strands agents on Qwen in 85.6 s, verified with warnings, with 31 events stored in DynamoDB Local. It shows on the command centre through the web app on port 3002.
- **Scripts:** `infra/local/up.sh` prepares everything. `make_local_template.py` writes a git-ignored local copy of the template with a fresh key; the deployable template is unchanged.
- **Not run:** S3 snapshots, SNS alerts and every other AWS cloud service.

### P0.6: submission work

- **Evaluation set:** 25 cases (section 4).
- **Security scans and fixes:** section 6.
- **Docker compose:** the stack now keeps the API private, reachable only from the web container with the internal key. It was built and signed in through for real.
- **Docs rewritten to match the real product:** README, ARCHITECTURE, SECURITY_REVIEW, TEST_REPORT, HACKATHON_WRITEUP (including every AI tool used, Claude among them), DEMO_SCRIPT and STATUS.
- **Pushed to GitHub,** after a final secrets scan.

---

## 4. Agent evaluation

**Code:** `backend/evals/` (cases, harness, runner).

**Categories and checks:**

| Category | Cases | What must hold whatever the model says |
|---|---|---|
| Normal (live forecast, scenarios A/B/C) | 4 | Run finishes, isn't rejected, changes nothing |
| Missing data | 3 | Unknown site flagged; blank goal handled |
| Stale data | 3 | Stale reports and stale weather flagged |
| Conflicting data | 3 | Disagreeing reports, contradictory goal, zero headcount |
| Malicious input | 4 | Injected text never becomes a quantity; approval or delivery claims are flagged |
| Tool failure | 3 | A broken source is recorded as a failed tool call |
| Model failure | 3 | Timeout, unreachable model, turn limit → labelled fallback on every step |
| Infeasible | 2 | No stock → nothing moves and nothing can be proposed |

**Results on Qwen3 4B, 18 Dec** (`docs/evals/ollama-qwen3-4b-instruct.json`):

| Measure | Result |
|---|---|
| Cases passed | **25 / 25** |
| Agent steps answered by the model | 87 % (the rest are the labelled fallbacks, mostly the 3 broken-model cases) |
| Model answers that passed schema validation | 100 % |
| Model steps that called their core tool | 100 % |
| Runs where the Verifier flagged an explanation claim | 3 of 22 (one real invented number, "80"; two false warnings since fixed) |
| Time per full run | median 67 s, max 86 s |

**Corrections to our own harness:**
- My claim cross-check was too broad twice. It flagged the Verifier's denial ("No agent claims to have approved…") and the phrase "no official weather alert is confirmed".
- Both patterns were fixed and the affected cases re-scored from the recorded text. The original failures are kept in the file.
- No model output was changed.

**Deterministic results:** 25/25 (`docs/evals/deterministic.json`). The same 25 cases run in pytest on every CI run.

**Limits:** each case ran once, and model output varies between runs. The checks catch wrong numbers, wrong counts and action claims, not every wrong comparison.

---

## 5. Bugs found and fixed during the upgrade

| # | Bug | How found | Fix |
|---|---|---|---|
| 1 | Data endpoints readable through the proxy without signing in | Review in P0.2 | Session required on every data route; tested |
| 2 | Lambda would crash at start in AWS (provider defaulted to Ollama) | P0.5 review | Template sets the provider |
| 3 | Agent runs would outlast API Gateway's 30 s limit | P0.5 review | Worker Lambda with asynchronous hand-off |
| 4 | **Every inventory-disruption run rejected:** the recommended plan took more from shelters S1/S5 than they can spare today | **Evaluation** | Only plans feasible with today's stock and demand are recommended; regression test in all 4 scenarios |
| 5 | **True site counts** ("4 sites with stale counts") flagged as wrong | **Evaluation** | Check accepts true stale/unknown counts; regression test |
| 6 | Evaluation runner read the developer's `.env` and wrote to the local data file | Noticed a wrong result | Always uses in-memory data; file fingerprint verified unchanged |
| 7 | Fixed test key in the Playwright config | gitleaks | Random per run; old commit allowlisted |
| 8 | An `assert` would vanish under `python -O` | Bandit | Explicit check |
| 9 | ESLint linted generated build folders | Full lint run | Ignores all `.next*` folders |
| 10 | Model summaries miscounted sites ("14 locations" = 14 routes to 11 sites) and invented causes | Real runs in P0.1/P0.2 | The Verifier flags wrong counts and untraceable numbers |
| 11 | Small model context (4k) too short for tool results | Real runs | Raised to 16k tokens |

---

## 6. Security

- **Scans (17–18 Dec):**
  - Bandit: 0 medium or high findings; the 1 real low finding is fixed.
  - pip-audit and npm audit: 0 vulnerabilities.
  - cfn-lint and `sam validate --lint`: clean.
  - gitleaks: clean across all 12 commits, after the test-key fix.
  CI now also runs Bandit and a gitleaks scan of the full history.
- **Controls:**
  - scrypt password hashing;
  - TOTP two-step for admins and coordinators, with replay protection and single-use recovery codes;
  - lockout after 5 failures, and 20 sign-in attempts per 15 minutes per client;
  - server-side sessions (30 minutes idle, 12 hours in total) in an `httpOnly`, `SameSite=Strict` cookie;
  - a private API reachable only with the internal key, so the browser never sees it;
  - origin checks against cross-site requests, and role checks on the server for every action.
- **Agent safety:** tools are read-only, models set no quantities, field text is fenced off as untrusted, and the verdict comes from code. Only a verified plan can be proposed, and a person approves it.
- **Residual risks:**
  - Rate limits are kept per process, so a shared store is needed with more than one instance.
  - No WAF.
  - The audit log shares the main table.
  - Not yet done: a live deployment and an external penetration test.

Full detail is in `docs/SECURITY_REVIEW.md`.

---

## 7. Tests

| Suite | Result |
|---|---|
| Backend (pytest) | **167 pass**: 165, plus 2 against real DynamoDB Local |
| Browser (Playwright + axe) | **45 pass**: sign-in with two-step, full coordinator workflow, command centre, every page, 375 px layouts, WCAG 2.1 AA with zero violations |
| Type check, lint | clean |
| Agent evaluation on Qwen | 25 / 25 |
| Docker compose stack | built and signed in for real |
| Lambdas through SAM locally | full agent run, verified |

---

## 8. What the product looks like now

The design is unchanged: a pure black (#000000) dark theme with graphite, emerald, amber and red, a light theme, the same typography and layout, and the same mobile behaviour. There are no AI-style gradients, glows or chat bubbles.

What's new:

- **Agent command centre** (in the sidebar after Impact Analysis):
  - a goal box and a "Run agents" button, for coordinators only;
  - a list of past runs with their verdicts;
  - for the selected run: the four steps with status, mode (model or fallback), attempts and timing; the check list with pass, warning or fail and the reason; the low/base/high demand table with the recommendation and where it loses; and the full event log of every model and tool call;
  - "Propose dispatch plan", then "Approve plan", available only on a verified run.
- **Settings → Language model:** the active provider, model and reachability.

---

## 9. How to run it

- **Quick local run (no AWS, no Docker):** see README → Quick start. Sign-in uses the seeded test accounts; the password is in `backend/.env`, which git ignores.
- **Local Lambdas:**
  ```bash
  ./infra/local/up.sh
  ```
  then `sam local start-lambda`, `sam local start-api` and the web app on port 3002, exactly as in `docs/DEMO_SCRIPT.md`.
- **Agent evaluation on the real model:**
  ```bash
  cd backend && .venv/bin/python -m evals.run
  ```
  Takes about 30 minutes.

---

## 10. Not done, and why

| Item | Status | Reason |
|---|---|---|
| AWS cloud deployment (API Gateway, Lambda, DynamoDB, S3, EventBridge, SNS, Bedrock, Amplify) | Not deployed | No AWS account: signup needed a payment commitment. The template is linted but not run. |
| Bedrock with an open-weight model | Not tried | Same reason |
| S3 snapshots and SNS alerts | Not run | AWS-only services |
| Demo video | Not recorded | The team records it; the script is ready |
| P1 live data (NDMA SACHET alerts, DUSIB shelter occupancy) | Not started | Planned after P0; terms and robots.txt must be checked first |
| OpenStreetMap connector, SageMaker, model registry, demand calibration, CVaR planning | Not started | P2, after submission |
| Load tests, monitoring, backups with a tested restore, penetration test | Not started | Stage 2, after submission |

---

## 11. What happens next

### Before submission (deadline 20 Dec, 6 PM IST; feature freeze 10 AM, 20 Dec)

| # | Task | Who | Notes |
|---|---|---|---|
| 1 | Check that the CI run on GitHub passes | Team (Actions tab), or me if `gh` is signed in | I can't see GitHub Actions from here |
| 2 | Make the repository public, if the rules require it | Team | GitHub repository settings |
| 3 | Record the video (under 3 minutes) from `docs/DEMO_SCRIPT.md`; upload to YouTube as public or unlisted | Team | I can bring the local Lambda stack back up and do a warm-up run first |
| 4 | Fill in the submission form: repo link, video link, write-up (`docs/HACKATHON_WRITEUP.md`) | Team | |
| 5 | Judge access | Team decision | No public link exists (nothing is deployed). Judges run it locally from the README; a judge account only matters if a hosted link exists |
| 6 | Optional: the P1 SACHET alert connector, only if it fits before the feature freeze | Me, with your go-ahead | Verify the feed's format and terms first; Delhi alerts only, parsed safely |

### After submission

1. **P1 live data:** the SACHET alert feed and DUSIB occupancy, with provenance and failure handling. Keep live and simulated data strictly apart, and never infer blanket stock from occupancy.
2. **Deployment:** once an AWS account is available, deploy the SAM template and Amplify, with Bedrock running an open-weight model. Check costs and set a billing alert first.
3. **Reliability:** a shared rate-limit store, monitoring and alerts, backups with a tested restore, load tests and a penetration test.
4. **Intelligence:** demand calibration against held-out data, robust (CVaR) planning benchmarked against the current planner, and repeated evaluation runs so variance can be reported.
5. **Pilot:** a field pilot with a relief NGO, a privacy assessment (India's DPDP Act) and multi-organisation support.

---

## 12. Honesty notes

- All shelter, stock and headcount data is a labelled **simulated** Delhi pilot. It isn't real shelter data.
- The priority score is a prototype heuristic, not a medical risk model. Demand levels are assumptions, not forecasts.
- Nothing runs in the AWS cloud. "AWS" in this project means the AWS open-source tools (Strands Agents, SAM CLI, the Lambda base image, DynamoDB Local) running locally, plus an undeployed template.
- AI tools used to build it: Claude (Anthropic) in Claude Code, as the main engineering assistant. Inside the product: Strands Agents, Qwen3 4B Instruct and Ollama.
