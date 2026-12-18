# Winter Hacks 2026 submission checklist (Team NEXORA)

Rules read 19 Dec 2026 from https://www.wemakedevs.org/aws/winter/rules (page "last updated 16 Dec 2026").
Re-read them before submitting: the form's own deadline is the one that counts.

## Official requirements (quoted or paraphrased from the rules page)

| Requirement | Where we stand | Who |
|---|---|---|
| Form closes **midnight IST, Sun 20 Dec 2026**. One submission per team, on the hackathon's own form | Form URL is not on the public rules page; it is reached from the WeMakeDevs dashboard after check-in | Team |
| Public repository | `github.com/Monish-2704-Raja/warmthgrid` is public, but `main` lacks the multi-resource upgrade (all work is on local branch `stage-completion`, 22 commits ahead of `origin/main`). Pushing needs the team's go-ahead | Team approves, then push |
| Demo video, YouTube, public or unlisted, **under 3 minutes**, opens in a signed-out browser | Script ready: `docs/DEMO_SCRIPT.md` (includes the required on-camera AWS shot at 2:53) | Team records |
| Video must **show** AWS use (naming it in the write-up is not enough) | Strands Agents (Agent command centre) and SAM local / DynamoDB Local / LocalStack (terminal shot) | Team records |
| Short write-up: problem, build, where AWS fits | Full: `docs/HACKATHON_WRITEUP.md`. Short form text below | Ready |
| List AI coding tools used | Write-up section "AI tools we used" (Claude Code; Strands + Qwen3 4B on Ollama inside the product) | Ready |
| Build started after Thu 17 Dec 08:00 IST; history must match event dates | First commit 17 Dec 16:18 IST; history never rewritten. The team confirmed on 17 Dec that work started after 08:00 IST (`docs/STATUS.md`) | Team's declaration |
| Eligibility: university students in India, 18+; WeMakeDevs account; AWS Builder Center student verification | Not something the code can show | Each member |
| Third-party work credited with a compatible licence | Write-up "Credits and licences" | Ready |

## Before recording
1. Start Docker Desktop, DynamoDB Local, LocalStack (`lstk start`) and SAM local (`./infra/local/up.sh`), plus Ollama.
2. Start the app (README "Quick start"), sign in as coordinator, choose scenario B, warm each page once.
3. Rehearse with a timer; the cut must be under 3:00.

## Short write-up for the form (~230 words)

**WarmthGrid** helps Delhi's winter-relief coordinators decide where scarce cold-weather supplies should go tonight.
Stock of eight resources (blankets, mats, jackets, thermals, socks, caps, gloves, shawls) sits in warehouses and
shelters, while need changes with temperature, wind and occupancy. WarmthGrid computes per-site, per-resource
requirements from weather and aggregate headcounts (reused items as a stock level, issued items net of what was already
handed out), flags shortages, surplus and stale or unknown counts, and runs a SciPy/HiGHS integer programme that
allocates stock without substituting one resource for another. It compares the plan with nearest-source and
proportional baselines on identical inputs and reports trade-offs honestly. A person approves; approval reserves stock,
dispatch moves it into transit, and only what actually arrives is added, with short, damaged and lost items reconciled
in an append-only ledger with a full audit trail.

**AWS:** four **Strands Agents** (Supervisor, Field Intelligence, Optimiser, Verifier) run on a local Qwen3 4B model and
explain stored solver results; they cannot change stock or approve anything. The API runs as Lambda container images on
**AWS SAM local** with **DynamoDB Local**, and S3/SNS/EventBridge flows run on **LocalStack**. Nothing is deployed to the
AWS cloud.

**Evidence:** 368 backend tests and 55 browser tests (axe WCAG 2.1 AA) pass; Qwen3 4B passes 49/49 agent evaluation cases.
All operational data is simulated and labelled; weather (Open-Meteo) and alerts (NDMA SACHET) are real feeds.

**AI tools:** Claude Code (engineering), Strands Agents with Qwen3 4B on Ollama (in-product agents).
