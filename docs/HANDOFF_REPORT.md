# WarmthGrid: complete project handoff report

> **18 Dec 2026 update:** the multi-resource upgrade (8 resources, stock ledger, multi-resource optimiser and dispatch) is summarised in [MULTI_RESOURCE_DELIVERY_REPORT.md](MULTI_RESOURCE_DELIVERY_REPORT.md) and [STATUS.md](STATUS.md). The sections below describe the state before it.

Status as of 17 December 2026. This report is written so another engineer or AI assistant can continue the work without access to the original conversation. It covers what the product is, how it is built, every change made in the latest round of work, what has been verified, and exactly what is left.

---

## 1. What WarmthGrid is

**Tagline:** Predict the need. Position the resources. Protect the vulnerable.

WarmthGrid is a winter-relief coordination platform for an urban relief NGO in Delhi. Its primary user is a night-shelter coordinator. On a cold night it answers:

- How cold will it get tonight, and how serious is that?
- Which shelters and street sites will run short of blankets?
- Where are spare blankets right now?
- How should blankets be moved, from where to where, and why?
- Does that plan do better than the usual "nearest store" or "split evenly" habits?

It then runs a human-approved dispatch workflow: propose, review, approve, dispatch, confirm delivery. Inventory changes only after a confirmed delivery, and everything is recorded in an audit log.

**Origin:** it was first built for the Winter Hacks 2026 hackathon (WeMakeDevs × AWS Builder Center, team NEXORA). The latest round of work converted it from a hackathon demo into a production-oriented product with real accounts, two-step verification, a private API, messaging and a light/dark theme.

**Data honesty rules (kept throughout):**
- Weather is real: the live Open-Meteo forecast for Delhi. A bundled snapshot is used only when offline or in tests.
- All operational data (sites, headcounts, stock, observations) is simulated and labelled "SIMULATED DATA — NOT VERIFIED FIELD OBSERVATIONS". Fictional records are never presented as real shelters.
- Comparison numbers are computed, never invented. If a baseline strategy wins on a measure, the app shows that.
- Unknown values are never silently treated as zero. Every value carries a provenance status: VERIFIED, ESTIMATED, STALE or UNKNOWN.
- The internal weather classes (NORMAL / COLD / SEVERE) are labelled as WarmthGrid prototype classes, not official warnings. The vulnerability score is labelled as a prototype, not a medical risk assessment.

---

## 2. Technology stack

| Layer | Technology |
|---|---|
| Web app | Next.js 15.5 (App Router), React 19.1, TypeScript 5, Tailwind CSS 4 |
| Charts / map | Apache ECharts 6, MapLibre GL 6 (CARTO dark-matter / positron basemaps from OpenStreetMap data) |
| Motion | `motion` (Framer Motion) 15, with reduced-motion support |
| Other web deps | `qrcode` (renders the authenticator QR code locally, no third-party service) |
| API | Python, FastAPI 0.168, Pydantic 2 + pydantic-settings, `email-validator` |
| Optimisation | SciPy 1.18 (`scipy.optimize.milp`, HiGHS solver), NumPy |
| AI explanations | Strands Agents 1.70 + Amazon Bedrock, with a deterministic fallback |
| AWS | API Gateway (HTTP API), Lambda (container image via Mangum), DynamoDB, S3, EventBridge Scheduler, SNS, Secrets Manager, CloudWatch; AWS SAM template; Amplify Hosting for the web app |
| Tests | Pytest (backend), Playwright + axe-core (browser, accessibility) |

---

## 3. Architecture (current)

```
Browser
  │  same-origin only, httpOnly cookies
  ▼
Next.js web server  (pages + BFF proxy at /api/*)
  │  adds X-Internal-Key + X-Session-Token, server to server
  ▼
FastAPI API  (private: 404 to anything without the internal key)
  ├─ engines: weather, assessment (vulnerability + gaps), allocation (MILP), scenarios, agent
  ├─ services: platform (workflow + audit), auth, messaging
  └─ storage: in-memory (+ optional JSON files) locally, DynamoDB single table in AWS
        S3 snapshots · SNS cold-night alerts · EventBridge 30-minute schedule · Bedrock
```

### Key design decisions
- **Backend-for-frontend (BFF) proxy.** The browser never talks to the API directly. The Next.js route `web/src/app/api/[...path]/route.ts` forwards `/api/v1/*` to the API, attaching the shared internal key and the session token taken from an httpOnly cookie. The API URL and key exist only as server environment variables; nothing is exposed with `NEXT_PUBLIC_`.
- **Server-side sessions, not JWTs in the browser.** Session tokens are random 256-bit values. The API stores only their SHA-256 hash. The browser holds the token in an `httpOnly`, `SameSite=Strict` cookie that page scripts cannot read.
- **The app owns identity.** Accounts, passwords, two-step verification and sessions are implemented in the API itself. Cognito was removed from the AWS template.
- **Repository pattern with optimistic locking.** Every stored record has a `version`; updates are conditional, which protects against concurrent and duplicate operations (e.g. double delivery confirmation).
- **Response envelope.** Every API response is `{data, error, meta}` with stable upper-snake-case error codes.
- **The AI agent is read-only.** It explains decisions, priorities, weather changes, data-quality warnings and strategy comparisons. It cannot change inventory or headcounts, override the optimiser, approve dispatches or confirm deliveries. If Bedrock is unavailable, deterministic explanations are used.

---

## 4. Core engines (unchanged in this round, still working)

1. **Weather intelligence.** Open-Meteo forecast with normalisation, caching (wall-clock based, so it refreshes after laptop sleep), timeouts, retries and freshness tracking. Prototype classes: SEVERE when tonight's minimum ≤ 4 °C, or ≤ 6 °C with wind ≥ 15 km/h; COLD when ≤ 10 °C; else NORMAL.
2. **Vulnerability score.** An explainable 0–100 priority per site from cold exposure, estimated gap, scale and data confidence/age, with the factor breakdown shown.
3. **Warmth gap detection.** Expected people = latest headcount + explicit scenario adjustment; gap = max(0, expected − blankets), with provenance on every value.
4. **Allocation optimiser.** Mixed-integer program solved with SciPy/HiGHS. Variables x[i,j] = blankets from source i to destination j. Objective: maximise severity-weighted coverage minus λ × transport distance. Constraints: source stock, destination demand, non-negativity, fairness floors (each site gets at least ⌊φ · demand · min(1, supply/demand)⌋), maximum route length, and unverified stock excluded unless approved. If infeasible it re-solves without fairness floors; if the solver fails there is a deterministic greedy fallback. The formulation is returned with each run for audit.
5. **Counterfactual comparison.** Nearest-source, proportional and optimised allocation on identical inputs, measuring people covered, people left without, distance, shortage sites, utilisation, Jain fairness, minimum coverage and severity-weighted coverage.
6. **Agentic relief coordinator.** Strands + Bedrock, read-only, with a deterministic fallback.
7. **Dispatch management.** Propose → review → approve → dispatch → confirm delivery per line → inventory update → audit, with duplicate and concurrency protection.

**Scenarios:** Live forecast, Normal winter, Severe cold wave, Inventory disruption (all simulated except the live forecast). A real calculated result: in the severe cold wave every strategy covers 850 of 980 people because supply is short. The optimiser's advantage is where blankets go: 86.7% severity-weighted coverage against 80.3% for nearest-store, no site at 0%, and about 28% fewer blanket-kilometres. In the inventory-disruption scenario, proportional allocation scores slightly better on two fairness measures, and the app shows that honestly.

---

## 5. What changed in this round (hackathon → production)

### 5.1 Accounts, sign-in and two-step verification (new)
Backend files: `backend/app/security/passwords.py`, `backend/app/security/totp.py`, `backend/app/domain/auth_models.py`, `backend/app/services/auth.py`, `backend/app/services/auth_store.py`, `backend/app/api/auth_routes.py`.

- **Passwords:** scrypt hashing (N=2^15, r=8, p=1), automatic rehash when parameters change.
  - Policy: 12–128 characters, at least 3 of 4 character classes, a common-password deny list, and no parts of the user's own email or name.
  - A dummy hash is checked for unknown emails, so response time doesn't reveal which accounts exist.
- **Generic errors:** a wrong password and an unknown email both return "Email or password is incorrect."
- **Account lockout:** 5 failed attempts lock the account for 15 minutes. Lockout is stored with the account, so it holds across server instances.
- **Per-IP rate limit:** 20 sign-in attempts per 15 minutes per client address. It is in-process, so each Lambda instance keeps its own count (see gaps).
- **Two-step verification (TOTP, RFC 6238):** works with Google Authenticator, Microsoft Authenticator, 1Password and others.
  - Codes are 6 digits on a 30-second step, accepted within ±1 step.
  - Each code works only once (replay protection).
  - Setup shows a QR code and a typed key, then asks for a code to confirm.
  - 10 single-use recovery codes are issued; they are stored hashed and can be copied, downloaded and regenerated.
  - Sign-in with two-step uses a 5-minute challenge that allows 5 attempts and is held in its own httpOnly cookie.
- **Two-step is mandatory for administrators and coordinators by default** (configurable via `WG_MFA_REQUIRED_ROLES`). Such users are forced through setup on first sign-in.
- **Sessions:** 30-minute idle timeout, 12-hour absolute lifetime, sliding refresh.
  - The account page lists active sessions with device and browser, and you can end one or all others.
  - Changing your password ends your other sessions.
  - Disabling a user or changing their role ends all of their sessions.
- **Restricted sessions:** a user who must change a temporary password, or must set up two-step, can only reach `/v1/auth/*`. Every other route returns 403 `ACTION_REQUIRED` and the web app sends them to `/setup`.
- **Admin user management:**
  - Invite a person: the API generates a temporary password, which is shown once and must be changed at first sign-in.
  - Change role, disable or enable, unlock, reset password, reset two-step.
  - Guard rails: an admin cannot change their own role or status, and at least one active admin must always remain.
- **Audit:** every sign-in, failure, lockout, two-step change, password change, session revoke and admin action is written to the audit log.
- **First deployment:** an initial administrator is created from `WG_BOOTSTRAP_ADMIN_EMAIL` + a one-time password (from Secrets Manager in AWS). They must change it and set up two-step at first sign-in.
- **Local development:** `WG_SEED_DEMO_USERS=true` creates one account per role (`admin@`, `coordinator@`, `field@`, `viewer@example.org`) with the password from `WG_DEMO_USER_PASSWORD`. This is refused in production environments.
- **Storage:** in memory, or a JSON file locally (written with file mode 600). In DynamoDB, items are stored under these keys:
  - `USER`, with an email-uniqueness guard written in a transaction;
  - `SESSION`, with per-user pointers and TTL expiry;
  - `CHALLENGE`.
- **Removed:** the old client-chosen role header ("demo auth") is now allowed only in automated tests (`WG_ENV=test`). The old Cognito/JWT code path is gone.

**Auth API routes** (all under `/v1`):
- **Public:** `GET /auth/policy`, `POST /auth/login`, `POST /auth/mfa/verify`.
- **Signed-in user:** `POST /auth/logout`, `GET /auth/me`, `PUT /auth/me/profile`, `POST /auth/password`, `POST /auth/mfa/setup|enable|disable|recovery-codes`, `GET /auth/sessions`, `POST /auth/sessions/{id}/revoke`, `POST /auth/sessions/revoke-others`.
- **Administrators:** `GET/POST /users`, `PUT /users/{id}`, `POST /users/{id}/reset-password|reset-mfa|unlock`.

### 5.2 API hidden behind the web server (new)
- **Internal key gate:** the API requires an `X-Internal-Key` header, compared in constant time, and answers **404** to anything without it. `/health` stays open and now returns only status, without environment details.
- **BFF proxy (`web/src/app/api/[...path]/route.ts`):**
  - Only `v1/...` paths are forwarded; `.` and `..` segments are refused, so nothing can reach routes outside `/v1`.
  - Request headers are allowlisted and bodies are limited to 64 KB.
  - Upstream calls time out after 30 s.
  - All responses are marked `Cache-Control: no-store`.
- **CSRF protection:** POST/PUT requests must carry a matching `Origin` and the header `X-Requested-With: warmthgrid`. A foreign site can't send that header without a CORS preflight, which is never granted.
- **Client IP for rate limiting:** read from the right-hand end of `X-Forwarded-For`, with the number of trusted proxy hops set by `WG_TRUSTED_PROXY_HOPS` (default 1). Clients can't spoof it by adding entries on the left.
- **API docs (`/docs`, OpenAPI):** only available when `WG_ENV=local`.
- **Security headers:**
  - **API:** HSTS, `default-src 'none'` CSP, nosniff, frame DENY, no-store.
  - **Web:** a per-request nonce-based CSP with `strict-dynamic`, HSTS with preload, Permissions-Policy, COOP, CORP and frame-ancestors none.
- **Middleware (`web/src/middleware.ts`):** visitors without a session are redirected to `/login?next=…`. The `next` value is checked so it cannot redirect to another site.

### 5.3 Team messaging (new)
Files: `backend/app/services/messaging.py`, `backend/app/api/message_routes.py`, `web/src/app/(app)/messages/*`, `web/src/components/messages/useUnread.ts`.
- **Channels:** `#operations` (everyone reads; field volunteers, coordinators and admins post), `#field-reports` and `#coordinators` (restricted). Admins can create channels.
- **Messages:**
  - Up to 2,000 characters.
  - Control characters and bidirectional-override characters are stripped (Trojan Source protection).
  - Optional link to a location (opens it on the map) or a dispatch plan.
- **Reading:**
  - Unread counts per user, with a badge in the top bar.
  - Cursor pagination ("Load earlier messages").
  - New messages poll every 8 s while the tab is visible; the unread count polls every 20 s.
- **Deletion:** soft delete by the author or an admin, recorded in the audit log. System messages can't be deleted.
- **Rate limit:** 30 messages per minute per user.
- **Automatic posts:** dispatch proposed, approved, rejected, dispatched or cancelled, and delivery confirmed, are posted to `#operations`.
- **UI:**
  - Channel list with last message and unread counts; thread with day separators, author, role and time.
  - Enter to send, Shift+Enter for a new line.
  - Read-only notice for people who can't post.
  - On mobile, the list and thread are shown one at a time.

### 5.4 UI and design changes
- **Light/dark theme toggle** (sun/moon icon in the top bar and on the sign-in pages). There is also an Appearance setting with Dark, Light and Match system.
  - The choice is saved and applied before first paint, so there is no flash.
  - Charts re-tint and the map switches basemap (dark-matter ↔ positron) with the theme.
- **Dark background is now pure black (#000000),** as requested. Other colours are unchanged:
  - graphite surfaces, emerald green accent, warm amber warnings, controlled red alerts;
  - soft white text, muted slate secondary text.
- **Light palette:** ink #f4f6f7, white surfaces, emerald #0b7a52, amber #9a5800, red #bd3238. All text pairs were checked at ≥ 4.5:1 contrast.
- **New pages:**
  - Sign in (two steps: password, then authenticator or recovery code).
  - Finish setup (forced password change and/or two-step enrolment).
  - Account and security (profile, two-step, password, sessions).
  - Users (admin only).
  - Messages.
- **Top bar:**
  - The old "pick your role" switcher was removed.
  - Added a Messages link with an unread badge, the theme toggle, and an account menu showing initials, name, email, role and a two-step badge, with links to Account and Users and a Sign out button.
- **Settings:** the role and access panel and the health panel were removed. Added Appearance and a "Pilot dataset" restore button (admins only, and can be disabled in production).
- **Removing the generated look:**
  - Removed hackathon/team text from the app chrome (the sidebar footer now reads "Delhi pilot. Operational data is simulated.").
  - Replaced middle-dot meta strings with plain prose.
  - Hid the step counter when there is only one setup step.
  - Turned the raw "Request validation failed" error into a plain sentence.
- **Map deep links:** `/map?location=<id>` opens a site's detail; message location chips use this.
- **Accessibility fix:** the account button's accessible name now contains its visible initials (WCAG 2.5.3, label in name).
- **Unchanged:** the ten main sections (Overview, Winter intelligence, Vulnerability map, Warmth gap radar, Allocation optimiser, Impact analysis, Dispatch, Messages, Data quality, Settings), the ECharts charts, the MapLibre map, subtle motion and reduced-motion support.

### 5.5 Architecture gaps found and fixed
1. **The API was publicly callable, and the role was chosen by the browser** through a header. Fixed with the internal key gate, server sessions and the BFF.
2. **Demo reset wiped the audit log.** The audit log is now append-only.
3. **Demo reset was available to coordinators.** It is now admin-only and can be disabled (`WG_ALLOW_RESET=false`).
4. **`/health` disclosed environment, storage and auth mode.** It now returns status only.
5. **API docs were exposed everywhere.** They are now local only.
6. **Path traversal through `..` in the proxy.** Blocked.
7. **Spoofable client IP for the sign-in rate limit.** Fixed (right-hand `X-Forwarded-For` hop).
8. **Literal bidirectional control characters in source code** (flagged by bandit B613). Rewritten as escapes.
9. **A developer's local `.env` was leaking into the test run.** Tests now ignore it (`WG_ENV_FILE=""`).
10. **A hydration warning from the CSP nonce.** Suppressed correctly.

### 5.6 Configuration and environments
- `WG_ENV` can be `local`, `test`, `aws` or `server` (new; for self-hosting on a VM with Docker). `aws` and `server` are treated as production, and the app refuses to start in them if:
  - the internal key is shorter than 32 characters;
  - seeded test accounts are enabled;
  - CORS includes a wildcard.
- **New in AWS:** `WG_INTERNAL_API_KEY_SECRET_ARN` and `WG_BOOTSTRAP_ADMIN_SECRET_ARN`. The API reads the key and the first admin's one-time password from Secrets Manager at cold start, so they never sit as plain Lambda environment variables.
- **Main backend settings:**
  - Auth: `WG_AUTH_MODE=session`, `WG_INTERNAL_API_KEY`.
  - Sessions and lockout: `WG_SESSION_IDLE_MINUTES`, `WG_SESSION_ABSOLUTE_HOURS`, `WG_LOCKOUT_THRESHOLD`, `WG_LOCKOUT_MINUTES`.
  - Rate limit and two-step: `WG_LOGIN_RATE_LIMIT`, `WG_LOGIN_RATE_WINDOW_S`, `WG_MFA_REQUIRED_ROLES`.
  - Accounts: `WG_BOOTSTRAP_ADMIN_EMAIL`/`_PASSWORD`, `WG_SEED_DEMO_USERS`, `WG_DEMO_USER_PASSWORD`.
  - Local storage: `WG_AUTH_STATE_FILE`, `WG_MESSAGE_STATE_FILE`, `WG_STATE_FILE`.
  - Other: `WG_ALLOW_RESET`.
- **Web server settings** (server-side only): `WG_API_URL`, `WG_INTERNAL_API_KEY`, `WG_TRUSTED_PROXY_HOPS`, `WG_INSECURE_COOKIES` (testing over plain HTTP only).
- **Local secrets** were generated into `backend/.env` and `web/.env.local`. Both are gitignored and chmod 600.

### 5.7 AWS template (`infra/template.yaml`)
- **Removed:** the Cognito user pool, client, groups and JWT authorizer, the `EnableAuth` and `CorsOrigin` parameters, and API CORS (browsers never call the API).
- **Added:**
  - an `AdminEmail` parameter;
  - two Secrets Manager secrets, `InternalApiKey` (64 characters, generated) and `BootstrapAdminPassword` (24 characters, generated);
  - `secretsmanager:GetSecretValue` permission limited to those two secrets (the scheduled function gets the key only);
  - outputs telling the operator where the key and the one-time password are.
- **Kept:**
  - HTTP API throttling (burst 50, rate 25/s) and access logs;
  - the container Lambda;
  - DynamoDB with TTL, point-in-time recovery and encryption;
  - an encrypted, versioned, private S3 bucket that requires TLS;
  - an encrypted SNS topic;
  - EventBridge Scheduler every 30 minutes;
  - the CloudWatch error alarm;
  - least-privilege IAM.
- **Checked:** the template parses and passes `cfn-lint` with no findings.
- `samconfig.toml` was updated with the new parameters. Replace `AdminEmail=admin@example.org` with a real address before deploying.
- **`amplify.yml`** now writes `WG_API_URL`, `WG_INTERNAL_API_KEY` and `WG_TRUSTED_PROXY_HOPS` into `.env.production` at build time, so the server-side code can read them on Amplify SSR. Nothing is exposed with `NEXT_PUBLIC_`.

---

## 6. Testing and verification status

### Backend (Pytest)
- **99 tests pass** (`cd backend && .venv/bin/python -m pytest -q`).
- **Covered:** engines (weather, gaps, vulnerability, optimiser, fairness, constraints, baselines), API workflow end to end, dispatch approval and delivery protection, DynamoDB store round trips (mocked), and the new suites below.
- **`test_auth.py`:**
  - sign-in and the session header; no account enumeration; lockout; logout;
  - a forged role header being ignored;
  - two-step restriction, code replay rejection, single-use recovery codes, challenge attempt limit;
  - password policy and session revocation; idle timeout;
  - the invite flow; admin guard rails; audit;
  - the RFC 6238 test vector.
- **`test_messaging.py`:** channel permissions, posting, rate limit, delete rules, unread counts, pagination and automatic system posts.
- **`test_security.py`:**
  - demo auth allowed only in tests;
  - production key requirement; CORS and seed refusals;
  - 401 without a session; the 404 internal-key gate;
  - docs hidden; security headers and the 413 body limit;
  - production rules for `server`; Secrets Manager loading;
  - reset can be disabled.

### Browser (Playwright, `cd web && npx playwright test`)
- **Isolated servers:** the tests start their own throwaway API and web servers on ports 8788 and 3001, with in-memory storage and seeded test accounts, so they never touch local data.
- **Real sign-in:** the tests sign in through the real form, including generating TOTP codes for two-step.
- **Specs:**
  - `auth.spec.ts` (new): redirect to sign-in and back; generic wrong-password message; off-site `next` blocked; sign-out ends the server session; cookie is httpOnly + SameSite=Strict; cross-site and header-less writes refused; traversal paths 404; non-admins blocked from Users; admin forced into two-step; posting a message.
  - `navigation.spec.ts`: all sections; simulated-data label; skip link; reduced motion.
  - `workflow.spec.ts`: the full 10-step coordinator workflow, plus viewers being unable to act.
  - `map.spec.ts`, `responsive.spec.ts` (375 px, no horizontal overflow; mobile drawer) and `a11y.spec.ts` (axe WCAG 2.1 AA on every page plus sign-in).
- **Last results:**
  - Accessibility + auth: **21 of 21 pass**.
  - The full suite was run once before the accessibility fix: 30 of 41 passed, and all 11 failures were the single account-button label issue, which has since been fixed.
  - The full suite has **not** been re-run since; that is still to do.

### Security scans
- `npm audit --omit=dev`: **0 vulnerabilities**.
- `pip-audit` on `backend/requirements.txt`: **no known vulnerabilities**.
- `bandit -r app`: two flags, both resolved or false positives:
  - B613 (bidi characters in source): fixed.
  - B105: a user-facing message string mistaken for a password.
- TypeScript (`tsc --noEmit`) and ESLint: clean.

### Manual check in the browser
Checked by hand in the running app:
- the sign-in page on pure black;
- sign-in, then forced two-step setup (QR code, typed key, recovery codes), then the dashboard;
- light and dark themes, including charts and map, at phone and desktop widths;
- posting a message.

---

## 7. How to run it locally

```bash
# API (reads backend/.env: WG_ENV=local, internal key, seeded test accounts, JSON persistence)
cd backend && .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8787
```

```bash
# Web (reads web/.env.local: WG_API_URL, WG_INTERNAL_API_KEY)
cd web && npm run dev -- --port 3000
```

Open http://localhost:3000.
- **Accounts:** `admin@`, `coordinator@`, `field@` and `viewer@example.org`; the password is `WG_DEMO_USER_PASSWORD` in `backend/.env`.
- **Two-step:** administrators and coordinators set up an authenticator on first sign-in. The local coordinator account was already enrolled during testing; reset its two-step from the admin's Users page if needed.

---

## 8. Repository layout

```
backend/app/
  api/         routes.py (operations), auth_routes.py, message_routes.py, deps.py (session auth, roles)
  engines/     weather.py, assessment.py, allocation.py (MILP), scenarios.py, agent.py, geo.py
  services/    platform.py (workflow, audit, listeners), repository.py (memory/DynamoDB),
               auth.py, auth_store.py, messaging.py
  security/    passwords.py (scrypt + policy), totp.py (RFC 6238 + recovery codes)
  domain/      models.py, auth_models.py
  data/seed.py simulated Delhi pilot data
  main.py, config.py, lambda_handler.py
backend/tests/ 99 tests
web/src/
  app/(auth)/  login, setup
  app/(app)/   overview, weather, map, gaps, optimiser, impact, dispatch, messages,
               data-quality, settings, account, users
  app/api/[...path]/route.ts   BFF proxy
  middleware.ts                auth redirect + nonce CSP
  server/config.ts             server-only settings
  components/  shell (AppShell, Topbar, ThemeToggle, SessionGate), account, messages, charts, map, ui
  lib/         api.ts, theme.ts, format.ts, types.ts
web/e2e/       Playwright specs + helpers (TOTP, sign-in)
infra/         template.yaml (SAM), samconfig.toml
docs/          DEMO_SCRIPT, HACKATHON_WRITEUP, SECURITY_REVIEW, TEST_REPORT, screenshots, this report
amplify.yml, docker-compose.yml, .github/workflows/ci.yml
```

---

## 9. Where we stand

**Git:**
- One commit on `main` (`135cea0`, the hackathon version). There is no remote yet.
- All of this round's work (72 changed or new paths) is **uncommitted**.

**Deployment:**
- **Nothing has been deployed.** The `sam`, `aws` and `docker` command-line tools are not installed on the development machine.
- No real Bedrock call has been made; all explanations in testing came from the deterministic fallback.
- DynamoDB was tested only against a mock.

---

## 10. Remaining work (in priority order)

1. **Docker for a live server.**
   - `web/Dockerfile` and `docker-compose.yml` still pass the old `NEXT_PUBLIC_API_URL`.
   - Change them to server-side `WG_API_URL` + `WG_INTERNAL_API_KEY`.
   - Set the API to `WG_ENV=server`, keep it on a private network (not published), and add a TLS reverse proxy (e.g. Caddy) in front of the web container.
2. **CI (`.github/workflows/ci.yml`).** Update for the new Playwright config (it starts its own servers on 8788/3001) and the new env vars; keep the npm audit, pip-audit, bandit and cfn-lint steps.
3. **`.env.example` files** for backend and web, covering every new variable.
4. **Docs.** Rewrite README, ARCHITECTURE, DEVELOPMENT_STATUS, docs/SECURITY_REVIEW and docs/TEST_REPORT for the new design. They still describe the hackathon version (role switcher, Cognito, public API). Refresh the screenshots. Never claim a deployment that hasn't happened.
5. **Re-run the full Playwright suite** and fix anything that fails, then commit.
6. **Production hardening still open:**
   - **Shared sign-in rate limit.** The per-IP limit is in-process. Add a shared limiter (a DynamoDB counter) or an AWS WAF rate-based rule on CloudFront/Amplify. Account lockout is already shared.
   - **Email.** There is no email delivery yet, so password resets are done by an admin. Adding SES would allow self-service reset and sign-in alerts.
   - **CSP.** `style-src 'unsafe-inline'` is still needed by the chart and animation libraries.
   - **Admin bootstrap secret.** Rotate or delete it after first sign-in.
   - **Before first real deployment:** an external penetration test and a load test.
7. **Real deployment:** install AWS SAM and the AWS CLI, then run `sam build && sam deploy`. Connect Amplify to the repo with the three server-side variables, then sign in as the bootstrap admin, change the password and set up two-step.

**On security claims:** no system can honestly be called "100% secure" or impossible to hack. What is true is that the common attacks on sign-in, sessions and the API are blocked, and each has an automated test that checks it.
