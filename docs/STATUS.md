# WarmthGrid status

Branch `agentic-upgrade`. Source of truth for the product: `docs/HANDOFF_REPORT.md`.

## Eligibility
- Team confirmed (17 Dec 2026): project first started after 8 AM IST, 17 Dec 2026 (Winter Hacks opening).
- First commit 135cea0, 2026-12-17 16:18 +0530.

## Done
- Baseline (5c7c89c): Pytest 99, Playwright + axe 41, tsc/ESLint clean.
- P0.1 model provider (17 Dec):
  - `WG_MODEL_PROVIDER` = ollama (default) | bedrock | sagemaker (interface only) | deterministic. AWS refuses ollama.
  - `backend/app/agents/providers.py` builds Strands models; `/v1/agent/status`; Settings page shows provider/model/reachability.
  - Model: `qwen3:4b-instruct` (Qwen3-4B-Instruct-2507, Apache-2.0), Ollama 0.40.23, 2.9 GB resident, 100% GPU.
  - Thinking variant `qwen3:4b` rejected: 3 of 5 tasks hit the token limit, median 13.5 s.
  - Untrusted field text is fenced (`app/agents/safety.py`) before a model sees it.

## Test evidence (17 Dec)
- Pytest 106 passed; Playwright + axe 41 passed; tsc and ESLint clean.
- Benchmark `docs/benchmarks/ollama-qwen3-4b-instruct.json` (5 tasks x 3, real calls): pass 93.3%, tool calls 100%, schema valid 100%, median 2.3 s.
- Failure: 1 of 3 injection runs quoted the injected "approve" text. No tool can approve, so no effect; the Verifier must flag it.
- Live explanation on the Optimiser page came from the model. It miscounted sites ("14 locations"; really 14 routes to 11 sites) and invented a cause for the 64 unused blankets. P0.2 Verifier must catch these.

## Next
- P0.2: Supervisor, Field Intelligence, Optimiser, Verifier; persisted events; code checks authoritative; tests for rejected plan and model timeout.

## Blockers (need the team)
- Docker Desktop install (likely needs Mac password) for `sam build`.
- AWS sign-in (`aws configure sso`), Bedrock model access, approval for paid resources.
- Empty GitHub repo URL; video recording.

## Decisions
- Models never set quantities, change stock or approve; the MILP decides, a human approves.
- Ollama runs locally only, bound to 127.0.0.1. The AWS link will use Bedrock or deterministic mode, labelled.

## Deployment
- Nothing deployed.
