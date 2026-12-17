# Three-minute demo script

Setup: API and web running locally, role set to Coordinator. Before starting, use **Settings → Restore demo data**, then pick **Severe cold wave (simulated)** in the scenario menu.

| Time | Screen | Say | Do |
|---|---|---|---|
| 0:00 | Overview | "Tonight Delhi drops to 2.5 °C. That meets the IMD cold-wave criterion. 980 people are expected at 14 sites and 421 of them have no blanket. We have 291 blankets we can move. Which ones go where, before dark?" | Point at the temperature curve with its thresholds, then at Tonight's numbers. Mention the simulated-data label. |
| 0:25 | Vulnerability map | "Every site is scored on cold exposure, gap, scale and how much we trust the data. The score is transparent, not a black box." | Click Azadpur Mandi to show the factor breakdown and the warning that no observation exists, so the figure is a baseline estimate. |
| 0:45 | Warmth gap radar | "A volunteer at the ISBT flyover counts 36 people and 4 blankets." | Submit a field report. The gaps recompute. |
| 1:05 | Allocation optimiser | "WarmthGrid solves an integer programme. It weights each site by priority, penalises distance, guarantees every site a fair floor, and never touches unverified stock unless I approve it." | Point out the held-back stock, run the optimiser (solved and verified in milliseconds), then open the formulation. |
| 1:35 | Impact analysis | "Same inputs, three ways. Supply is short, so everyone covers 850 people. But nearest-source leaves the worst site at 0 %. WarmthGrid gets the most vulnerable covered, 86.7 % severity-weighted, with 28 % fewer blanket-km. And where a simpler strategy wins, we show that too." | Walk the head-to-head bars. |
| 2:00 | Optimiser → Explain | "The AI coordinator explains the plan in plain language. It reads results; it can't change them." | Click Explain, then Propose dispatch plan. |
| 2:20 | Dispatch | "Nothing moves without a human. I approve, instructions go out, and stock changes only when the receiving team confirms delivery." | Approve, issue, confirm one delivery, then show the audit history. |
| 2:45 | Settings / close | "It runs on AWS: API Gateway, Lambda, DynamoDB, EventBridge refreshing the forecast every 30 minutes, SNS alerts and Bedrock. Predict the need, position the resources, protect the vulnerable." | Show the scenario cards. |

Backup: if the live forecast is unavailable, the top bar shows the fallback state. Scenarios A, B and C work fully offline.
