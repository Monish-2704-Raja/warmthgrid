# Operations runbook

How to watch WarmthGrid, what alerts mean, and how to back up and restore it. Every command here was run on 18 Dec 2026 unless marked otherwise. The AWS parts are in the template but are **not deployed**: nothing here has run in a real AWS account.

## 1. Health and metrics

| What | Where | Who |
|---|---|---|
| Liveness and storage check | `GET /health` (200 ok, 503 if storage fails) | Anyone who can reach the API |
| Requests, 5xx errors, median and 95th-percentile latency per route, sign-in refusals, source health, agent runs | `GET /v1/ops/metrics`, shown as **Server health** on the Data quality page | Coordinators and admins (Cedar action `view_operations`) |
| External sources: status, provenance, age, last error, refresh history | Data quality page, `GET /v1/sources` | Everyone signed in |
| S3 and SNS calls, EventBridge-triggered runs | **AWS services** panel on Data quality | Coordinators and admins |

`/v1/ops/metrics` counts one API process since it started. Routes are recorded by their template (`/v1/dispatches/{plan_id}`), never the raw path, so ids never become metric names. In AWS each Lambda instance has its own counts; use CloudWatch for the whole service.

Every request is also logged as one JSON line: `msg`, `method`, `route`, `status`, `ms`, `request_id`. The same `X-Request-Id` comes back in the response header, so a user's error can be found in the logs.

## 2. Alerts

**Locally (LocalStack, emulated):** the app publishes to the SNS topic when:

- a source fails **twice in a row** (`WarmthGrid source failing: <id>`), and once more when it recovers. Single failed polls don't alert.
- a scheduled run sees a SEVERE night or critical sites.
- a dispatch is approved, dispatched, or a delivery is confirmed.

**In AWS (template only, not deployed):** CloudWatch alarms notify the same topic, which emails `AlertEmail`.

| Alarm | Fires when | First check |
|---|---|---|
| `ApiErrorsAlarm` | API Lambda errors ≥ 5 in 5 min | API log group, filter `level = ERROR`; look for `unhandled error` with its `request_id` |
| `Api5xxAlarm` | HTTP API 5xx ≥ 5 in 5 min | Same as above; also DynamoDB throttling |
| `ApiLatencyAlarm` | p95 latency > 5 s for 15 min | `/v1/ops/metrics` slowest routes; the optimiser and agent routes are the usual cause |
| `ApiThrottlesAlarm` | Lambda refused requests | Reserved concurrency and account limits |
| `WorkflowErrorsAlarm` | The agent worker failed | Workflow log group; Bedrock access, timeouts |
| `ScheduledErrorsAlarm` | The scheduled refresh Lambda failed | Scheduled log group |
| `SourceFailuresAlarm` | ≥ 3 failed source refreshes in an hour | Data quality page: which source, and its last error. A `format changed` error means the publisher changed its page: the parser refuses to guess, so update it and its fixture |
| `SignInRefusalsAlarm` | ≥ 20 sign-ins refused by the rate limiter in 5 min | Possible password spraying. Audit log: `auth.login_failed`, `auth.account_locked` |
| `LimiterDegradedAlarm` | The shared sign-in limiter cannot reach DynamoDB | Each instance is limiting on its own meanwhile; check table health and IAM |

## 3. Sign-in rate limit

- **DynamoDB storage:** shared by every instance (`app/services/ratelimit.py`). The limit is `WG_LOGIN_RATE_LIMIT` attempts per client per `WG_LOGIN_RATE_WINDOW_S` (default 20 per 15 min). It uses a fixed window and hashes client keys before storing them.
- **Local JSON storage:** counted in the one process.
- **Always:** per-account lockout after `WG_LOCKOUT_THRESHOLD` failed passwords.
- **If the table is unreachable:** the limiter falls back to the in-process count and logs `shared rate limiter unavailable`. It never lets every attempt through.

## 4. Backup and restore

```bash
cd backend
.venv/bin/python -m app.ops.backup backup --out backups          # backs up whatever WG_STORAGE points at
.venv/bin/python -m app.ops.backup verify backups/<id>
.venv/bin/python -m app.ops.backup restore backups/<id> --table <new-empty-table>     # DynamoDB backup
.venv/bin/python -m app.ops.backup restore backups/<id> --state-dir <empty-folder>    # local JSON backup
```

- A backup is a folder with the data and `manifest.json`, which holds item counts by kind, an order-independent SHA-256 of all items, and the SHA-256 of each file.
- `verify` recomputes all of them. A damaged backup is refused before anything is written.
- `restore` writes only into an **empty** table or a folder without state files. It then reads everything back and compares it with the manifest, and exits non-zero if anything differs.
- Sign-in rate-limit counters (`RATE#`) are not backed up.
- **Sensitive:** backups contain password hashes, TOTP secrets and session hashes. They are written 0700/0600 and `backups/` is git-ignored. Keep them encrypted and off shared drives.
- **Tested restore:** `tests/test_backup.py` backs up a seeded DynamoDB Local table, restores it into a new table, checks the read-back digest, then starts the app on the restored table and finds the field report made before the backup. The same is done for local JSON files, and a tampered file is detected and refused.
- **AWS (not deployed):** the table also has point-in-time recovery. A PITR restore creates a new table. Point the stack's `TableName` at it only after checking it, the same way.

### Restore drill (do this before trusting backups)

1. Back up, then `verify`.
2. Restore into a new empty table (or folder).
3. Start a second API on the restored data (`WG_TABLE_NAME=<restored>` or `WG_STATE_FILE=<restored>/state.json`), sign in, and check the latest dispatch, audit entries and stock.
4. Record the time taken and the item counts. Delete the drill table afterwards.

## 5. Load test

`backend/loadtest/run.py` runs a closed-loop coordinator mix against a **local** API only. It refuses other hosts. Results are in `docs/loadtest/` and `docs/TEST_REPORT.md`.

Measured 18 Dec 2026 (`docs/loadtest/local-2026-12-18.json`): 20 users for 60 s against one local uvicorn process (in-memory storage, deterministic agent). 41,926 requests, 0 failures, 698 req/s; p50 24.8 ms, p95 66.2 ms, p99 120.5 ms, max 321 ms. The optimiser route (2,129 solves) had p95 72.3 ms. This is one laptop process, not a capacity figure for a deployment.

## 6. Incidents

1. **Contain.** For suspected account abuse, disable the account (Settings, users) and revoke its sessions. For a wrong plan, cancel it before dispatch.
2. **Find.** Use `X-Request-Id` to locate the log line, and the audit log for who did what.
3. **Data.** If data was damaged, restore a backup into a new table, compare, then switch.
4. **Record.** Write down what happened, the impact and the fix. Add a test that would have caught it.
