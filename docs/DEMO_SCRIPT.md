# Three-minute demo script

Shows the product and the AWS open-source tools actually running: **Strands Agents**, the **AWS SAM CLI** running the Lambda container images locally, and **DynamoDB Local**. Nothing here is a cloud deployment; say so on camera.

## Before recording (about 5 minutes; not on camera)

1. Open Docker Desktop and start Ollama (`ollama serve`). Check that the model is present (`ollama list` shows `qwen3:4b-instruct`).
2. Prepare the local stack:
```bash
./infra/local/up.sh
```
3. Open three terminal tabs and lay them out side by side:
```bash
cd infra && sam local start-lambda -t .aws-sam/build/template.local.yaml --port 3001 --warm-containers LAZY
```
```bash
cd infra && sam local start-api -t .aws-sam/build/template.local.yaml --port 3005 --warm-containers EAGER
```
```bash
cd web && WG_API_URL=http://127.0.0.1:3005 WG_INTERNAL_API_KEY="$(cat ../infra/.aws-sam/build/local-internal-key.txt)" NEXT_DIST_DIR=.next-sam npx next dev --port 3002
```
4. Sign in at http://localhost:3002 as `coordinator@example.org`. Keep the authenticator app ready.
5. Do one warm-up agent run so the model is loaded. Then pick **Severe cold wave (simulated)** in the scenario menu.

## On camera

| Time | Screen | Say | Do |
|---|---|---|---|
| 0:00 | Overview | "Tonight Delhi drops to 2.5 °C in this simulated cold wave. 980 people are expected at 14 sites, and we have 291 blankets we can move. Which go where before dark? The operational data here is simulated and labelled as such." | Point at tonight's figures and the simulated-data label. |
| 0:20 | Terminal tabs | "This is running on AWS open-source tooling on my laptop, with no AWS account. SAM CLI is running our three Lambda container images, DynamoDB Local holds the data, and the agents use Strands Agents with an open-weight Qwen model through Ollama." | Show the `start-api` and `start-lambda` tabs, then `docker ps` with `amazon/dynamodb-local`. |
| 0:40 | Agent command centre | "One click starts four agents: a Supervisor, Field Intelligence, an Optimiser and a Verifier." | Type a goal ("focus on street sites"), click **Run agents**. |
| 0:50 | `start-lambda` tab | "The API Lambda saved the run and handed it to a worker Lambda, because agent runs outlast API Gateway's 30-second limit. Each line here is a real model or tool call." | Point at `POST /functions/WorkflowFunction/invocations 202` and the Ollama calls. |
| 1:10 | Command centre (while running) | "The page shows only recorded events: each tool call, model call and validation, with timings." | Scroll the event log while the steps tick over. |
| 1:40 | Plans at three demand levels | "The optimiser is a SciPy integer programme, not the model. It solves at low, base and high demand and picks the plan with the best worst case, and it shows where that pick does worse." | Point at the table and the "does better at base demand" lines. |
| 2:00 | Checks and decision | "The Verifier's verdict comes from 15 code checks. Model text can't override them. Here it passes with warnings: four sites have stale counts and one is unknown." | Point at the warnings. |
| 2:20 | Propose and approve | "Only a verified plan can be proposed. It's re-checked against current stock, and only a person can approve it." | Click **Propose dispatch plan**, then **Approve plan**. |
| 2:35 | Dispatch | "Stock changes only when the receiving team confirms delivery, and every step is in the audit log." | Open Dispatch and confirm one delivery. |
| 2:50 | Close | "Predict the need, position the resources, protect the vulnerable." | |

## Optional extras (if there is time, or for judges' questions)

- **Optimiser page, Run experiment:** the same inputs go through five strategies with sampled demand and stock. Say: "The robust pick has the lowest tail risk here, but it leaves 19 people short at today's estimate. We show both." All the figures are in `docs/OPTIMISATION_METHODOLOGY.md`.
- **Data quality, AWS services:** S3, SNS and EventBridge calls, each labelled "Emulated by LocalStack". This is not a cloud deployment.

## If something goes wrong

- **The model is slow or Ollama is down:** each step falls back to its labelled deterministic answer, and the page says so. Explain that on camera rather than cutting it.
- **The live forecast is unavailable:** the top bar shows the fallback. The simulated scenarios work offline.
