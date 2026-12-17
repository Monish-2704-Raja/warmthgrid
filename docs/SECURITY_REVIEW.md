# Security review

Scope: `backend/app` (API, auth, dispatch workflow, repository), `web/src` (API client, rendering), `infra/template.yaml`, CI and container files. Method: automated scans, then manual review of authentication, authorisation, input handling and infrastructure. Date: 17 Dec 2026.

## Automated scans

| Tool | Result |
|---|---|
| bandit (`-ll`, backend/app) | No medium or high findings |
| pip-audit (backend/requirements.txt) | No known vulnerabilities |
| npm audit (production deps) | 1 high (postcss ≤ 8.5.22 via Next) → **fixed** with an npm `overrides` pin to postcss 8.5.35; now 0 |
| cfn-lint (SAM template) | 1 warning (missing UpdateReplacePolicy on S3) → **fixed**; now clean |
| Secrets grep | Only moto's dummy `testing` credentials in a test file |

CI runs pip-audit, npm audit and Trivy config scanning on every push.

## Findings

| ID | Severity | Finding | Location | Status |
|---|---|---|---|---|
| SR-01 | High | Demo auth trusts the `X-Demo-Role` header. Deploying with `EnableAuth=false` would let any caller act as admin. | `app/api/deps.py`, `app/config.py` | **Fixed.** Settings refuse `auth_mode=demo` when `env=aws` unless `WG_ALLOW_DEMO_AUTH_IN_AWS=true` is set explicitly (the SAM template sets it only when auth is off). Tested. |
| SR-02 | Medium | Cognito group parsing split on commas, but API Gateway flattens list claims as `"[a b]"`, so multi-group users fell to viewer and the logic was fragile. | `app/api/deps.py` | **Fixed.** `role_from_claims` tokenises robustly, ignores unknown values and picks the highest valid role (unknown → viewer). Six parametrised tests. |
| SR-03 | Medium | Wildcard CORS could be configured in AWS. | `app/config.py` | **Fixed.** Refused at startup when `env=aws`. Tested. |
| SR-04 | Low | ECharts tooltip built HTML from location names. Names are seed-only today, but it is an XSS sink if sites become editable. | `web/src/components/charts/charts.tsx` | **Fixed.** Names are HTML-escaped. |
| SR-05 | Low | IAM granted `dynamodb:TransactWriteItems` on `*`. | `infra/template.yaml` | **Fixed.** Transactions are authorised per item via `PutItem` on the table ARN, and the wildcard was removed. |
| SR-06 | Info | Read endpoints don't require a principal in demo mode. | `app/api/routes.py` | Accepted. In AWS every route except `/health` sits behind the Cognito JWT authorizer. |

## Controls verified

- **Input validation:** every body is a Pydantic model; ids match `^[A-Za-z0-9_-]{1,64}$`; numeric bounds are enforced; observations reject future timestamps and depots; the body limit is 64 KB (413, tested).
- **Authorisation:** role checks are server-side for every mutation. The UI disables controls too, but that is not relied on (tests call the API directly as each role).
- **Integrity:** `If-Match` optimistic locking; `Idempotency-Key` replay, with 409 for a reused key and a different body; one active plan per run; duplicate and over-delivery blocked; transactional delivery commit.
- **The agent cannot mutate anything:** its tools are read-only functions over computed results.
- **Error handling:** a uniform error envelope; 500s return a generic message with a request id, and stack traces stay in logs.
- **Headers:** `X-Content-Type-Options`, `X-Frame-Options: DENY`, `Referrer-Policy` and `Permissions-Policy` on both the API and the web app. `poweredByHeader` is off.
- **Secrets:** none in the repo. The frontend holds no credentials, and the backend uses the AWS credential chain or Lambda role.
- **Infrastructure:**
  - DynamoDB: SSE and PITR.
  - S3: encryption, all public access blocked, TLS-only bucket policy, versioning and lifecycle rules.
  - SNS: KMS.
  - Cognito: admin-created users only, a 12-character password policy, optional TOTP MFA, users cannot write their own role, and PreventUserExistenceErrors is on.
  - API: throttling (25 rps, burst 50) and access logs with 30-day retention.
- **Containers:** non-root user, pinned base images and a healthcheck.

## Residual risks

- No WAF in front of the HTTP API. Throttling is the only rate control.
- The web app has no sign-in flow yet (see DEVELOPMENT_STATUS.md). JWT mode is enforced server-side, but the UI can't obtain tokens yet.
- The audit log lives in the same table the API can write to. For tamper-evidence, stream it to a separate account or S3 Object Lock.
