# Data sources

Every external source goes through one connector framework (`backend/app/connectors/`).
Each refresh is stored (outcome, HTTP status, attempts, items, source time, error) and each
source reports a health status and a provenance label. A failed refresh never makes old data
look current: the last good copy keeps its original fetch time and ages into STALE.

| Status | Meaning |
|---|---|
| HEALTHY | Last refresh worked and the data is within its maximum age |
| DEGRADED | Last refresh failed; the previous good copy is still within its maximum age |
| STALE | The newest good copy is older than the maximum age |
| FAILING | No good copy, and the last refresh failed |
| NEVER_RUN | Enabled but never refreshed |
| DISABLED | Turned off (with the reason shown) |

Provenance shown next to source data: VERIFIED (fresh copy from the publisher), STALE, UNKNOWN (no copy).

## Sources

| Source | Status | Schedule / max age | What we keep | What we never do |
|---|---|---|---|---|
| Open-Meteo forecast | LIVE, recurring | 15 min / 3 h | Delhi hourly and daily forecast | Commercial use without a paid plan |
| NDMA SACHET alerts (CAP 1.2) | LIVE, recurring | 15 min / 1 h | Alerts whose own area is Delhi, status Actual, newest version only | Guess the alert type; treat fog as a cold wave |
| DUSIB shelter occupancy | LIVE, recurring (`WG_DUSIB_ENABLED=true`) | 6 h / 36 h | Shelter code, location, building type, capacity, day/night counts and report times | Store names or phone numbers; infer blanket stock or street homelessness from occupancy |
| IMD APIs | NOT IMPLEMENTED | | | Needs IP whitelisting |
| OpenStreetMap / Overpass | NOT IMPLEMENTED | | | |
| Field reports | In-app only | | Headcounts, stock, deliveries from staff | |

## Terms checks (18 Dec 2026)

- **Open-Meteo**: free API for non-commercial use with attribution; data CC BY 4.0. A paid plan is needed before commercial launch.
- **SACHET** (`sachet.ndma.gov.in`): public early-warning portal; CAP alerts are published for dissemination. robots.txt returns 404. The "RSS" URL returns an HTML list (not RSS); each item links to a CAP XML file. We read the list every 15 min and each CAP file once (cached by identifier), 0.25 s apart.
- **DUSIB** (`delhishelterboard.in/occupancy-report/`): robots.txt returns 404; the only "terms" link is a 2016 internship notice, so there are no published reuse terms. The page also shows operator names and personal phone numbers. The parser removes those blocks before reading and refuses any kept field that looks like a phone number. **Reuse approved by the WarmthGrid team on 18 Dec 2026**; the connector stays off in code unless `WG_DUSIB_ENABLED=true`.
- DUSIB's "Report Last Updated" time is when the page was generated (it matched our request time), so the source time we show is the newest headcount report on the page.

## SACHET rules

- Delhi is decided by the alert's own `areaDesc` (Delhi, NCT, दिल्ली). The sender counts only when an alert has no area, because IMD headquarters in New Delhi issues alerts for other states.
- Type comes from the CAP `event` field (headline only if the event is empty): severe cold wave, cold wave, cold day, frost → `cold`; fog → `related`; anything else → `other`.
- An alert referenced by a newer alert is dropped (superseded). Expired alerts are kept but marked inactive.
- XML is parsed with `defusedxml` (no entities, no external references); a page without the SACHET marker or without items raises a format error.

## Evidence

- Fixtures: `backend/tests/fixtures/sources/` (real captures from 18 Dec; DUSIB contact cells redacted). Delhi CAP alerts in tests are constructed on the real CAP structure, because no Delhi alert was live at capture time.
- Tests: `backend/tests/test_sources.py` (25 cases): parsing, layout changes, unsafe XML, Delhi filter, supersede, cache, failure keeps old data old, STALE after max age, DUSIB disabled, API roles.
- Live smoke test, 18 Dec 2026, two cycles 60 s apart (`docs/sources/live_smoke_2026-12-18.json`):
  - Open-Meteo: updated both times, 0.7 s each, source time 08:15 IST.
  - SACHET: cycle 1 read the list and 100 CAP files in 44.1 s; cycle 2 read the list only (0 new files) in 0.2 s. No current alert named Delhi.
- DUSIB live smoke test, 18 Dec 2026, two cycles 120 s apart (`docs/sources/dusib_live_smoke_2026-12-18.json`): 382 shelters both times (1.1 s, 0.6 s); total capacity 20,940; latest night known for 283 shelters (6,902 people), unknown for 99; 0 phone-like numbers stored. Newest headcount report 09:21 IST vs page time 09:29 IST.
- In the running app (Data Quality page): Open-Meteo, SACHET and DUSIB HEALTHY / VERIFIED, refreshed by the local timer.
- DUSIB occupancy is shown as reported. It is not attached to the simulated demo shelters, and blanket stock or street headcounts are never inferred from it.

## Live and demo data (Stage 3, 18 Dec 2026)

- A successful DUSIB refresh with new data runs `Platform.sync_dusib` (also once at startup from the last stored fetch). Each shelter becomes a real location `DUSIB-<code>` (`simulated=false`) and its latest night count a verified observation by "DUSIB", observed at DUSIB's own report time.
- Imports never overwrite a coordinator's map position or blanket count, and never create stock: a new shelter starts with stock never counted (UNKNOWN), and no position (left off the map and out of optimisation until placed; Delhi NCR bounds enforced).
- LIVE mode (scenario `REAL`) shows only `simulated=false` records; DEMO modes show only the simulated pilot. Runs and plans carry the mode's flag; a plan cannot be made from the other mode's run.
- Not inferred, ever: blanket stock, street headcounts, or shortages from occupancy. Unknown gaps stay unknown and are excluded from the optimiser with a reason.
- Tests: `backend/tests/test_live_mode.py` (7), `web/e2e/mode.spec.ts`.

## Scheduling

- AWS (template): the EventBridge schedule invokes the scheduled Lambda, which calls `refresh_all("schedule")`. Not deployed.
- Local development: `WG_LOCAL_SOURCE_TIMER=true` starts a background loop in the API that refreshes due sources, recorded with trigger `local_timer`. This is a plain timer, not EventBridge.
