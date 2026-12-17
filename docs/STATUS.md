# WarmthGrid status

Branch `agentic-upgrade`. Source of truth for the product: `docs/HANDOFF_REPORT.md`.

## Eligibility
- Team confirmed (17 Dec 2026): project first started after 8 AM IST, 17 Dec 2026 (Winter Hacks opening).
- First commit 135cea0, 2026-12-17 16:18 +0530.

## Baseline (17 Dec, commit 5c7c89c)
- Backend Pytest: 99 passed.
- Playwright + axe: 41 passed.
- TypeScript, ESLint: clean.
- Not installed: Ollama, AWS CLI, SAM CLI, Docker.

## Done
- Start-up checks, branch, baseline.

## Next
- P0.1 model provider (Ollama + Qwen3 4B, Strands tool call), once the P0 plan is approved.

## Blockers (need the team)
- Docker Desktop install (likely needs Mac password) for `sam build`.
- AWS sign-in (`aws configure sso`), Bedrock model access, approval for paid resources.
- Empty GitHub repo URL; video recording.

## Decisions
- Models never set quantities, change stock or approve; the MILP decides, a human approves.

## Deployment
- Nothing deployed.
