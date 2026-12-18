# Security review

**Scope:**
- `backend/app`: API, sign-in, sessions, agents, dispatch workflow, repository.
- `web/src`: server-side proxy, middleware, rendering.
- `infra/template.yaml`, the local AWS tooling in `infra/local`, the Dockerfiles, `docker-compose.yml` and CI.

**Method:** automated scans, then manual review of authentication, authorisation, input handling, agent safety and infrastructure. **Last run:** 17 Dec 2026.

Nothing is deployed, so nothing has been tested against a live AWS environment. No external penetration test has been done.

## Multi-resource upgrade re-check (18 Dec)

| Tool | Result |
|---|---|
| gitleaks, git history (`gitleaks git --redact`, 26 commits) | No leaks |
| gitleaks, working tree (`gitleaks dir --redact`) | 43 hits, all in git-ignored local files (`.env`, `.env.local`, `backend/.data`, `.next*`, `.aws-sam`, `infra/local/.localstack.env`). None is tracked; values were not printed |
| npm audit (`--omit=dev`) | 0 vulnerabilities |
| Bandit, pip-audit | **Re-run 18 Dec 22:50 IST** from the team-installed `~/.venvs/warmthgrid-security`: Bandit 1.9.4 0 medium/high (3 low false positives, B105); pip-audit 2.10.1 no known vulnerabilities in `backend/requirements.txt`. CI also runs both on every push |

What the upgrade added and how it is protected:
- **New mutations** (`PUT /v1/inventory/{site}/count`, `POST /v1/issues`, `POST /v1/dispatches/multi`, line reconcile) go through the same session, CSRF and role checks as the existing ones. A stock count carries the record `version` in its body (409 on mismatch); issues and reconciliations take an `Idempotency-Key`; reconciliation is bounded by the line's open (missing) quantity; approve, dispatch and confirm on multi-resource plans use the existing plan routes with `If-Match`. Cedar gained three actions, `record_issue` (coordinator, field volunteer), `reconcile_dispatch` and `set_storage_capacity` (coordinator only; `PUT /v1/locations/{id}/storage-capacity` takes `If-Match` and is audited); `tests/test_cedar.py` checks that code and policy agree.
- **Approve, dispatch, confirm and reconcile** stay human-only. The agents gained two read-only tools; none can write stock, issues or plans, and the evaluation checks the ledger is unchanged after every run.
- **Stock integrity:** quantities cannot go negative, reserved + quarantined ≤ on hand is validated, writes are conditional on `version`, and approval refuses stale, unknown or unverified sources.
- **Privacy:** issue records hold aggregate counts per site and resource, never person data.

## Automated scans (17 Dec)

| Tool | Result |
|---|---|
| Bandit (`backend/app`, all severities) | 0 medium or high. 3 low: two false positives (B105 on the strings `"verified"` and a UI message), and one real one (B101, an `assert` that would disappear under `python -O`), which is **fixed** with an explicit check. |
| pip-audit (`backend/requirements.txt`) | No known vulnerabilities |
| npm audit (all web dependencies) | 0 vulnerabilities |
| cfn-lint and `sam validate --lint` | Clean |
| gitleaks, full git history and working tree | 1 finding: a dummy internal key for the isolated Playwright test servers, committed in `5c7c89c`. It never protected anything real. It is now generated freshly on every run, and the old commit is listed in `.gitleaksignore` (history is not rewritten). The other 38 hits are in git-ignored build output and local data (`.next*`, `.aws-sam`, `backend/.data`), none of which is committed. |

CI runs gitleaks over the full history, Bandit, pip-audit, npm audit, Trivy config scanning and the SAM lint on every push.

## How access works

- **Accounts and passwords:**
  - The app holds its own accounts.
  - Passwords are hashed with scrypt (salted, memory-hard).
  - Admins create accounts, and a new account must change its password at first sign-in.
- **Two-step verification:**
  - TOTP is required for admins and coordinators (`WG_MFA_REQUIRED_ROLES`).
  - A code can't be reused within its time window.
  - Single-use recovery codes are issued.
  - An admin can reset another user's two-step.
- **Brute force:** after 5 failed sign-ins an account locks for 15 minutes. Each client is also limited to 20 attempts per 15 minutes.
- **Sessions:**
  - Sessions are stored on the server; the database holds only a hash of each token.
  - They expire after 30 minutes idle or 12 hours in total.
  - They can be revoked, and sign-out ends them.
  - The browser holds the token only in an `httpOnly`, `SameSite=Strict` cookie, set by the Next.js server and `Secure` behind HTTPS.
- **Private API:**
  - The browser never talks to the API. The Next.js server forwards requests and adds `X-Internal-Key`, and the API answers 404 to any request without it.
  - Every `/v1` data route also needs a session; `/health` is the only open route.
- **CSRF:** state-changing requests must come from the app's own origin and carry `X-Requested-With: warmthgrid`, which a foreign site can't send without failing a CORS preflight.
- **Roles:** viewer, field volunteer, coordinator and admin. Roles are checked on the server for every action; the UI hiding buttons is not relied on.
- **Cedar policies (18 Dec):** every protected action is checked twice, by the role list in code and by Cedar (`cedarpy` 4.12.2, Apache-2.0); both must allow, so Cedar can only narrow access.
  - Typed schema and policies: `backend/app/security/policies/` (User in Role, 24 named actions, App resource). Validated at startup; an invalid set stops the app.
  - Deny by default; permits per role; a `forbid` refuses every action from a session that still owes a password change or two-step enrolment, whatever the role.
  - Each 403 is written to the audit history as `authz.denied`, naming the action and the layer (role or Cedar) that refused it.
  - `tests/test_cedar.py` (16) reads every `require(...)` call in the code and fails if Cedar and the code disagree for any role and action. Measured 31 µs per decision.
  - Not covered: plain reads (any signed-in role) do not go through Cedar, except the audit history and the AWS operations list (`view_operations`, coordinators and admins: it names buckets and topics). Approval does not yet require a second person (a proposer can approve their own plan); adding that is one `forbid` but changes the workflow, so it is the team's call.

- **AWS calls (LocalStack, 18 Dec):** the LocalStack token lives only in the git-ignored, owner-only `infra/local/.localstack.env` and goes to Docker by `env_file`; the app sends LocalStack placeholder credentials, never real ones. `WG_AWS_ENDPOINT_URL` is refused when `WG_ENV=aws`. The EventBridge queue consumer acts only on `Scheduled Event`s from `aws.events` naming the configured rule; other messages are ignored and deleted. Snapshots and plans are written with AES256; the emulated bucket blocks public access. In the template the API Lambda may write only `plans/*` and publish only to the alert topic.

## Agent safety

- **Read-only tools:** agents can only read data. No tool can change stock or headcounts, create or approve a plan, or confirm a delivery.
- **Quantities:** the Optimiser tool takes no quantities, so the integer programme decides every number.
- **Untrusted text:** field-report notes reach a model only inside a fence that marks them as untrusted data.
- **Verdict:** the Verifier's verdict comes from code checks: 15 plan checks, 10 multi-resource checks (quantities, no substitution, current supply and demand, no stale source, honest solver status, reservations, delivery accounting) and a check that no text claims stock moved or a human approved. A model's text can't change it.
- **Claims:** invented numbers, wrong site counts and claims that something was approved, dispatched or delivered are flagged.
- **Proposing a plan:** only a run that passed its checks can be proposed, and only by a coordinator. The plan is checked again against current stock first, and approval is a separate human step.
- **Evaluation:** 49 cases (14 of them multi-resource), including 6 prompt-injection cases (field notes, the goal and an official-looking alert headline), run in CI (`tests/test_evals.py`). Results on the real model are in `docs/evals/`.

## Findings

Earlier findings SR-01 to SR-06 are in git history. The demo role header and Cognito parsing they covered no longer exist.

| ID | Severity | Finding | Status |
|---|---|---|---|
| SR-07 | High | Read endpoints could be reached through the proxy without a session. | **Fixed.** Every `/v1` data route requires a session, and a test covers all of them. |
| SR-08 | High | The proxy allowed `..` in the forwarded path, which could reach routes outside `/v1`. | **Fixed.** Forwarded paths must start with `v1/` and may not contain `.` or `..` segments; anything else gets 404. Tested. |
| SR-09 | Medium | The sign-in rate limit used a client IP taken from a header the client could fake. | **Fixed.** Only the number of proxy hops set in `WG_TRUSTED_PROXY_HOPS` is trusted. Tested. |
| SR-10 | Medium | The Lambda would not start in AWS, because the provider defaulted to `ollama`, which is refused there. | **Fixed.** The template sets the provider explicitly. |
| SR-11 | Low | Hidden text-direction characters were in the message-filter source. | **Fixed.** |
| SR-12 | Low | A fixed internal key was committed in the Playwright config (see gitleaks above). | **Fixed** going forward. It was a test-only value. |
| SR-13 | Low | An `assert` guarded the robust plan's base solve (Bandit B101). | **Fixed.** |
| SR-14 | Info | Local-only settings (DynamoDB Local and local Lambda endpoints, Ollama) could leak into a cloud configuration. | **Guarded.** Refused when `WG_ENV=aws`. |
| SR-15 | Medium | The sign-in rate limit was counted in each process, so several API instances each allowed the full limit. | **Fixed (18 Dec).** With DynamoDB storage the count is shared through the table (`app/services/ratelimit.py`): a conditional `ADD` per client and window, IP addresses hashed, items expired by TTL. If the table is unreachable it falls back to the in-process limit, never to no limit, and logs an error that a CloudWatch alarm watches. IAM allows `UpdateItem` only on `RATE#` keys. Tested with two instances sharing one count on DynamoDB Local. |
| SR-16 | Medium | One unverified field report could raise a site's expected demand (22 to 991 in the test) and draw blankets with no warning. | **Flagged (18 Dec).** The Verifier's `demand_verified` check names every site receiving blankets whose headcount comes only from an unverified report. Found while writing evaluation case `conflict-unverified-surge`. |
| SR-17 | Low | Backups hold password hashes, TOTP secrets and session hashes. | **Handled.** `app/ops/backup.py` writes folders 0700 and files 0600, `backups/` is git-ignored, and a restore never overwrites existing data. Store backups encrypted. |
| SR-18 | Low | TOTP secrets are stored without application-level encryption. DynamoDB encrypts the table at rest (`SSEEnabled`), but anyone who can read the table or the local `.data/auth.json` can generate codes. | **Open (18 Dec).** Mitigations today: the local file is git-ignored, and the table is reachable only by the API role. Fix before real use: envelope-encrypt the secret with a KMS key. See `docs/PRIVACY_AND_RETENTION.md`. |
| SR-20 | Medium | A stock count could leave fewer blankets at a site than an approved blanket-only plan had reserved there, so dispatch would fail or the reservation would be silently uncovered. | **Fixed (18 Dec).** Both count endpoints refuse a count below blankets held by approved plans (HTTP 409, with the reason). Tests in `test_multi_resource.py`. |
| SR-19 | Medium | An approved plan could be dispatched hours later against stock and weather that had changed. | **Fixed (18 Dec).** Approvals lapse after `approval_valid_hours` (default 6, bounded 0–48). A lapsed plan cannot be dispatched, no longer holds stock, and the refusal is audited. Tests: `test_dispatch_integrity.py`, which also covers concurrent approvals and deliveries. |

## Infrastructure (template; not deployed)

- **IAM:** each function gets only its own actions on its own resources. The Bedrock permission covers one model ARN, and the API may invoke only the agent worker.
- **Secrets:** the internal key and the first admin's one-time password are generated in Secrets Manager, never in the template or the repository.
- **Data:** DynamoDB has encryption at rest and point-in-time recovery. S3 has encryption, all public access blocked, a TLS-only bucket policy, versioning and lifecycle rules. SNS is encrypted with KMS.
- **API:** throttling of 25 requests per second (burst 50) and access logs.
- **Containers:** non-root users and pinned base images. The compose stack keeps the API on an internal network, with only the web server published, on 127.0.0.1.

## Residual risks

- **Rate limiting:** shared through DynamoDB when the app runs on DynamoDB (SR-15). It uses a fixed window, so up to twice the limit can pass across a window boundary; per-account lockout still applies. Local JSON storage keeps the per-process limit.
- **No WAF:** API Gateway throttling is the only edge protection.
- **Audit log:** it lives in the same table the API writes to. For tamper evidence, stream it to a separate account or to S3 Object Lock.
- **Model output can still be wrong** in ways the checks don't catch: wrong comparisons or contradictory reasoning. People must read the plan, not the summary.
- **Not yet tested:** a live deployment and an external penetration test.
