# Test report

Run on 17 Dec 2026, macOS, Python 3.12, Node 22, Chromium (Playwright 1.66).

| Suite | Command | Result |
|---|---|---|
| Backend (pytest) | `cd backend && .venv/bin/pytest` | **75 passed** |
| End-to-end (Playwright) | `cd web && npm run test:e2e` | **27 passed** |
| Type check | `cd web && npx tsc --noEmit` | clean |
| Lint | `cd web && npx eslint .` | clean |
| Production build | `cd web && npm run build` | succeeds; first-load JS 145–173 kB per route |
| SAM template | `cfn-lint infra/template.yaml` | clean |

## Backend: 75 tests

| File | Tests | Covers |
|---|---|---|
| `test_weather.py` | 19 | IMD and internal classification, normalisation, malformed payloads, retry then success, timeout fallback to reference, last-good fallback, cache hit, wall-clock cache expiry, scenario curves |
| `test_engines.py` | 26 | Provenance states, gap formula (scenario B ISBT flyover: 44 = 30 + 14 adjustment), unknown and stale handling, unverified source blocking, offline depot, score composition. Optimiser constraints in every scenario, fairness floors, infeasible-floor re-solve, solver-failure fallback, the optimiser beating baselines with φ = 0, baseline validity, metric consistency, 25 random property instances |
| `test_api.py` | 16 | Health, overview counts, validation envelope, 404, RBAC per role, observation rules, idempotency (replay and conflicting reuse), scenario switch, settings validation, the full workflow (propose → approve → issue → deliver → stock), approval blocked after a stock change, reject and cancel, unverified-source approval, explanation topics, data quality, pagination |
| `test_dynamo.py` | 4 | DynamoDB repository on moto: round-trip, conditional update conflict, transactional delivery, idempotency record |
| `test_security.py` | 10 | Role from Cognito claims (six cases), demo auth refused in AWS, wildcard CORS refused in AWS, 401 in JWT mode without claims, security headers and the 413 body limit |

## End-to-end: 27 tests

| Spec | Tests | Covers |
|---|---|---|
| `workflow.spec.ts` | 2 | The brief's ten steps through the real UI and API: load sample data → weather → submit field report → shortages → run optimiser → compare strategies → agent explanation → approve (stock unchanged) → issue and confirm delivery → inventory moved by exactly the delivered quantity, with audit events present. Viewers can't run the optimiser. |
| `navigation.spec.ts` | 4 | All nine pages via the sidebar with zero console errors, the simulated-data label and weather status, skip link, reduced-motion behaviour |
| `map.spec.ts` | 2 | MapLibre canvas renders, list selection opens the site detail, kind filter |
| `responsive.spec.ts` | 10 | No horizontal overflow at 375 px on all nine pages, mobile navigation drawer |
| `a11y.spec.ts` | 9 | axe-core WCAG 2.1 A/AA on all nine pages: zero violations |

## Defects found and fixed by testing

1. **Explanations vanished right after loading.** `useMutation` returned a new `run` on every render, which re-fired the panel's reset effect. `run` now has a stable identity.
2. **Weather cache never expired after the laptop slept.** `time.monotonic()` pauses during macOS sleep. Switched to wall-clock time and added a regression test.
3. **Content was hidden until hydration.** The page entrance rendered `opacity: 0` on the server, delaying first paint and leaving a 4 px offset under reduced motion. The first load now renders in its final state.
4. **Accessibility.** The faint text token measured 3.6–3.8:1, so it was raised to `#808d99` (≥ 4.7:1). The profile button's name didn't include its visible text. The scrollable movements table wasn't keyboard-focusable.
5. **Top bar wrapped** at tablet widths.
6. **postcss advisory** (high) fixed by an override pin.

## Not covered

- Real AWS (Lambda, API Gateway, Cognito, DynamoDB, Bedrock). Nothing was deployed from this workspace; DynamoDB is covered by moto.
- Docker images were not built (no Docker CLI available).
- Browsers other than Chromium.
