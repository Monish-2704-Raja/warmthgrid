# Three-minute demo script

Shows one complete multi-resource workflow: requirements → shortages → optimiser → baselines → agents → human approval → partial delivery → reconciled inventory. Operational figures are **simulated** and labelled on every page; the forecast in scenario B is simulated too. Nothing here is a cloud deployment; say so on camera.

Figures below were measured on 18 Dec 2026 from the seeded demo data in scenario B with the offline weather snapshot (`docs/STATUS.md`). If you reset or change the data, read the numbers off the screen instead.

## Before recording (not on camera)

1. `ollama serve`; `ollama list` shows `qwen3:4b-instruct`.
2. Start the backend and web app (README, Quick start). For the AWS-tooling variant (SAM local, DynamoDB Local) Docker Desktop must be running; see the previous section of the README.
3. Sign in as `coordinator@example.org` with the authenticator app ready. Settings → **Restore demo data**, then pick **Severe cold wave (simulated)** in the scenario menu.
4. Warm up: one agent run and one multi-resource optimiser run, so the model is loaded.

## On camera

| Time | Screen | Say | Do |
|---|---|---|---|
| 0:00 | Overview | "Delhi coordinators must decide where scarce winter supplies go tonight. In this simulated cold wave the minimum is 2.5 °C. Everything operational on screen is simulated and labelled." | Point at the weather tile and the SIMULATED DATA label. |
| 0:20 | Inventory | "Each site holds eight kinds of supplies: blankets and mats are reused; jackets, thermals, socks, caps, gloves and shawls are issued to people. Usable stock excludes what is reserved or damaged, and every figure shows when it was counted." | Filter by a warehouse, then by Jackets; point at Quarantined and the provenance tag. |
| 0:45 | Gap radar: requirements | "Requirements are worked out per site and per resource. Reusable items have a target stock level; issued items subtract what was already handed out this week. Weather rules are planning assumptions, not official standards, and each one says what it changed." | Switch resource to Thermals; point at a row's explanation and the PLANNING ASSUMPTION label. |
| 1:05 | Gap radar: site states | "Tonight there are 76 critical site-resource shortages and 18 stale counts. A site is only as well supplied as its worst essential item, and stale stock is never treated as available." | Point at a CRITICAL and a STALE badge. |
| 1:25 | Optimiser: multi-resource | "This is a SciPy/HiGHS integer programme over source, destination and resource. It never substitutes one item for another. It first maximises severity-weighted coverage, then minimises load-kilometres, then the number of routes. It solved to optimality." | Click **Run multi-resource optimiser**; open one line's reason. |
| 1:50 | Optimiser: comparison | "Supply is the limit tonight, so all three strategies move the same quantities. The optimiser leaves 27 critical shortages unresolved against 30 for proportional and 39 for nearest-source, with the fewest load-km. But proportional spreads items more evenly. We show that trade-off rather than hide it." | Point at the per-resource table: critical unresolved, load-km, fairness. |
| 2:05 | Agent command centre | "Four Strands agents on a local Qwen model explain the stored solver result. They read; they can't change stock or approve anything. The verdict comes from code checks." | Run agents (or open the warm-up run); point at a real tool call and the multi-resource checks. |
| 2:20 | Optimiser → Dispatch | "A person proposes one dispatch with several resources, and a coordinator approves it. Approval reserves the source stock; dispatching moves it into transit." | **Propose multi-resource dispatch**, then **Approve plan** and **Issue dispatch instructions** on the Dispatch page. |
| 2:40 | Dispatch: receipt | "The shelter received fewer jackets than sent, and two were damaged. Only what arrived is added, damaged items are quarantined, and the coordinator records the missing ones as lost." | Enter Good/Damaged below the sent quantity, **Confirm delivery**, then **Reconcile → Lost**. Show the movement history. |
| 2:48 | Data quality | "Weather comes from Open-Meteo and alerts from NDMA SACHET, each with its last real retrieval." | Point at the connector freshness rows. |
| 2:53 | Terminal: AWS tooling | "Built on AWS open source, run locally: Strands Agents, the API as a Lambda on SAM local, DynamoDB Local and LocalStack. Nothing is deployed to the AWS cloud. Predict the need, position the resources, protect the vulnerable." | Show the terminal with `sam local start-api` serving requests and `docker ps` listing DynamoDB Local and LocalStack. The rules require the video to show AWS use. |

## If something goes wrong

- **Model slow or Ollama down:** each agent step falls back to its labelled deterministic answer and the page says so. Say that on camera.
- **Live sources unavailable:** the connector shows its last good data and STALE state. Show it as it is; scenario B runs offline.
