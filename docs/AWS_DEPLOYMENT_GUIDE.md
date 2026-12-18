# AWS deployment guide

WarmthGrid runs in three different environments. They are not interchangeable, and nothing in this repository claims more than the table says.

| Environment | What it is | Status |
|---|---|---|
| **1. SAM local** | The real Lambda container images, run on this Mac by `sam local` (AWS SAM CLI). DynamoDB is DynamoDB Local. | Verified: API, agent worker and scheduled function all ran |
| **2. LocalStack** | An AWS emulator on this Mac. S3, SNS, SQS and EventBridge calls go to it, never to AWS. | Verified 18 Dec 2026: see `docs/aws/localstack_evidence_2026-12-18.json` |
| **3. AWS cloud** | `infra/template.yaml` deployed to a real AWS account. | **NOT DEPLOYED.** No AWS account was activated (signup needed a payment commitment the team declined). |

A local Lambda invocation is not a deployed Lambda, and a LocalStack bucket is not an S3 bucket.

## 1. SAM local (no AWS account)

Needs Docker Desktop and the SAM CLI. See README, "Run the Lambdas locally with AWS SAM". In short:

```bash
./infra/local/up.sh
```

This starts DynamoDB Local, creates the table, builds the three images and writes a git-ignored `template.local.yaml` with a fresh internal key. The deployable `infra/template.yaml` is not changed.

## 2. LocalStack: S3, SNS and EventBridge (no AWS account)

LocalStack needs a free account and auth token (Hobby plan, non-commercial use). The token is never committed.

1. Save the token to the git-ignored `infra/local/.localstack.env` (input hidden, nothing in shell history):
   ```bash
   sh infra/local/save_localstack_token.sh
   ```
2. Start LocalStack (pinned image `localstack/localstack-pro:2026.12.0`, port 4566 on 127.0.0.1 only):
   ```bash
   docker compose -f infra/local/docker-compose.yml --profile localstack up -d localstack
   ```
   If another LocalStack already listens on 4566, use that one instead.
3. Create the emulated resources (safe to re-run; refuses any endpoint that is not on this machine):
   ```bash
   backend/.venv/bin/python infra/local/localstack_setup.py --every-minutes 5
   ```
   It creates:
   - bucket `warmthgrid-local-snapshots` (AES256 encryption, all public access blocked);
   - topic `warmthgrid-alerts-local`, subscribed by the queue `warmthgrid-alerts-inbox-local`, which shows what SNS delivered (in AWS, an email subscription does this);
   - EventBridge rule `warmthgrid-scheduled-local` on `rate(5 minutes)`, targeting the queue `warmthgrid-scheduled-local`.
4. Add the printed `WG_*` lines to `backend/.env` and restart the API. None of them is a secret.

What then happens, with real calls to LocalStack:

| Trigger | Call | Content |
|---|---|---|
| EventBridge rule fires | rule -> SQS queue -> API consumer runs the scheduled job | Refreshes only sources that are due by their own schedule. With nothing due, it writes nothing and sends nothing |
| Scheduled job refreshed something | S3 `PutObject snapshots/YYYY/MM/DD/HHMMSS.json` | Overview, assessments, refresh records; labelled LIVE or simulated DEMO |
| Severe night or critical sites | SNS `Publish` (cold-night alert) | Says whether the figures are live or simulated |
| Dispatch approved | S3 `PutObject plans/<id>/approved-v<n>.json` + SNS notice | The plan exactly as approved, approver, audit event id |
| Dispatch on the road, delivery confirmed | SNS notice | Plan id, status, data mode |

Each call is recorded with its endpoint and shown to coordinators on Data Quality, under "AWS services", labelled "Emulated by LocalStack". A failed S3 or SNS call is recorded and never blocks the dispatch or refresh that caused it.

Why a queue between EventBridge and the API: in AWS the rule's target is the scheduled Lambda. Locally the API is a normal process, so the rule delivers to an SQS queue and the API runs the job once per delivered event. The consumer acts only on `Scheduled Event`s from `aws.events` naming the configured rule; anything else is recorded as ignored and deleted. A failed run stays on the queue and is retried; after 3 receives it is dropped and recorded. There is no local timer in this mode.

The API refuses `WG_AWS_ENDPOINT_URL` (and the other local endpoints) when `WG_ENV=aws`, so a LocalStack setting can never reach a cloud deployment.

## 3. AWS cloud (NOT DEPLOYED)

Before anything is created, the team must approve it and check cost. Steps a team with an account would follow:

1. Account and region: `ap-south-1` (Mumbai). Set a billing alarm first.
2. Bedrock: request access to the open-weight model in `BedrockModelId` (default Qwen3 32B), or deploy with `WG_MODEL_PROVIDER=deterministic`. Lambda cannot reach a self-hosted Ollama; the config refuses it.
3. Build and deploy:
   ```bash
   cd infra && sam build && sam deploy --guided
   ```
   Parameters: `Stage`, `AlertEmail` (confirm the SNS email subscription), `BedrockModelId`, `BedrockRegion`.
4. Secrets: the internal API key and bootstrap admin password are created in Secrets Manager by the template; read them only through the console or CLI, never into the repository.
5. Frontend: connect the repository in Amplify Hosting (`amplify.yml`), and set `WG_API_URL` and `WG_INTERNAL_API_KEY` as server-side environment variables. Never `NEXT_PUBLIC_*`.
6. Verify for real before calling it deployed: open the site, sign in, run the full dispatch flow, check items in DynamoDB, an object in S3 after a scheduled run, an SNS email, and the EventBridge Scheduler's last invocation.

What the template grants (least privilege):
- API Lambda: table read/write, `dynamodb:UpdateItem` only on `RATE#` keys (the shared sign-in limit), its two secrets, `bedrock:InvokeModel` on one model, invoke the worker, `s3:PutObject` on `plans/*` only, `sns:Publish` on the alert topic only.
- Scheduled Lambda: `s3:PutObject` on `snapshots/*`, `sns:Publish` on the alert topic.
- The bucket denies non-TLS access and blocks all public access.

Monitoring in the template: CloudWatch alarms on API errors, 5xx, p95 latency, throttles, the worker and scheduled Lambdas, plus log metric filters for source refresh failures, refused sign-ins and a degraded shared limiter. All notify the alert topic. See [OPERATIONS.md](OPERATIONS.md) for what each one means.

Known gaps before a real deployment: no WAF, and the 3 Trivy findings accepted in `.trivyignore.yaml` (customer-managed KMS keys) need revisiting. Sign-in rate limits are now shared across Lambdas through DynamoDB.
