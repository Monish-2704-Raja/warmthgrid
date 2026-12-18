# Privacy and data retention

What WarmthGrid stores, why, for how long, and what would need doing before real-world use in India. It describes the code as of 18 Dec 2026 (`backend/app`). **It is not legal advice, and no compliance is claimed.** A qualified review is needed before any real deployment.

## 1. What is stored

| Data | Personal? | Where | Why | Retention today |
|---|---|---|---|---|
| Staff account: name, work email, role, status, last sign-in | Yes | `UserRecord` (auth store) | Sign-in and role checks | Until an admin removes the account. There is no automatic expiry. |
| Password hash (scrypt), recovery-code hashes, failed-sign-in counter | Yes (credentials) | Auth store | Authentication | Replaced on change. Removed with the account. |
| TOTP secret | Yes (credential) | Auth store, **not encrypted by the app** (see SR-18) | Two-step verification | Until two-step is reset or the account is removed |
| Sessions (hashed tokens) | Linked to a user | Auth store | Keeping a user signed in | 30 min idle, 12 h absolute (settings `session_idle_minutes`, `session_absolute_hours`) |
| Sign-in rate-limit counters | IP addresses are **hashed** | DynamoDB `RATE#` items | Abuse protection | DynamoDB TTL (short windows) |
| Team messages | Yes (free text by staff) | Message store | Coordination | Until deleted. No automatic expiry. |
| Field reports: site, headcount, blanket count, time, reporter user id, optional note (≤ 500 chars) | Reporter id only. Counts are not about named people. | Observations | Demand estimates | Until a demo reset (simulated) or indefinitely (real). No automatic expiry. |
| Demand estimates | No | `DEMAND` items | Accuracy evaluation | Last 5,000 (memory/JSON); DynamoDB: no expiry yet |
| Audit log: actor user id, action, entity, time, details | Linked to staff | Audit store | Accountability | Append-only. JSON file keeps the last 2,000 events; DynamoDB keeps them indefinitely. |
| Agent workflows and events | Staff id; model text | Workflow store | Traceability of agent runs | Last 50 workflows (memory/JSON); DynamoDB: no expiry |
| DUSIB shelter occupancy | **No.** Shelter-level only: names and phone numbers are never stored (tested) | Source state, locations | Live shelter capacity | Latest payload, plus the last 500 refresh records per source |
| SACHET alerts, Open-Meteo forecasts | No | Source state | Weather and official alerts | Latest payload, plus the last 500 refresh records |
| Backups | Contain everything above | `backups/` (git-ignored, 0600 files) | Recovery | Manual. **Must be stored encrypted** (SR-17). |
| Application logs | Request ids, user ids, route, status (structured request log). Passwords and codes are never logged by design; this has not been audited line by line. | stdout / CloudWatch (template) | Operations | Local: process lifetime. Template: log-group retention as set in `infra/template.yaml`. |

Data minimisation already in the code:
- No beneficiary names, phone numbers, Aadhaar numbers or photos are collected. Headcounts are numbers per site.
- Field notes are length-limited and are fenced as untrusted when shown to models.
- DUSIB caretaker names and phone numbers are dropped by the parser.
- IP addresses are hashed for rate limiting.
- Models run locally (Ollama), so no field data is sent to a third-party AI service.

## 2. Gaps before real use

1. **Retention limits** for messages, observations, audit and workflow records in DynamoDB. We suggest: messages 90 days; raw field notes 1 season; audit 1 year or as policy requires; demand estimates 2 seasons for evaluation. Implement as TTL attributes. *Not implemented.*
2. **Account lifecycle:** remove or anonymise leavers, and say what happens to their audit entries (keep the id, drop the name). *Manual today.*
3. **TOTP secrets** should be envelope-encrypted with a KMS key (SR-18). *Not implemented.*
4. **Backups** need encryption at rest and a written retention period. *Manual.*
5. **Privacy notice for staff** (what is collected and why), and a named grievance contact. *Not written.*
6. **Free-text fields** (field notes, messages) can contain personal data that staff type in. Add guidance in the UI ("do not enter names or phone numbers") and consider pattern checks. *Not implemented.*

## 3. Indian law: questions for a qualified reviewer

The Digital Personal Data Protection Act, 2023 and its Rules are the main framework. As we understand it, the Rules were notified in late 2025 with phased commencement; the reviewer should confirm current status and dates. Points to check for this product:
- **Role:** the deploying organisation (e.g. a relief agency or DUSIB partner) would be the Data Fiduciary for staff data. The hosting arrangement determines the processor role.
- **Lawful basis:** consent versus "legitimate uses". Candidates are employment-related processing and assistance during a disaster. A legal reviewer must decide which applies to which data.
- **Data principal rights:** access, correction, erasure and grievance redress for staff accounts and messages. Today these are admin actions, not a self-service flow.
- **Breach notification** duties, and an incident process that meets them (`docs/OPERATIONS.md` §6 is operational only).
- **Children's data:** not collected as individual records. Confirm that aggregate headcounts that include children are outside scope.
- **Cross-border transfer:** the cloud template targets an AWS region chosen at deployment. Pick an Indian region (e.g. ap-south-1) unless advised otherwise.
- **Third-party sources:** reuse of DUSIB data was approved by the team on 18 Dec. Open-Meteo's terms are non-commercial unless licensed; SACHET is public alert data. See `docs/DATA_SOURCES.md`.

**Status: not reviewed.** Nothing in this repository should be read as a statement of compliance.
