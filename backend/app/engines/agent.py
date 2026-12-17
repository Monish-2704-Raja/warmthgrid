"""Engine 6 — Agentic relief coordinator (Strands Agents + Amazon Bedrock).

The agent is an *explainer*. Its tools are read-only views of data the
deterministic engines already computed; it has no tool that can change
inventory, headcounts, plans or approvals. Human approval stays mandatory.

If Bedrock is not configured or fails, a deterministic, template-based
explanation built from the same facts is returned (mode="deterministic").
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone

from app.config import Settings
from app.domain.models import Assessment, Explanation, OptimisationRun, WeatherSnapshot

log = logging.getLogger("warmthgrid.agent")

SYSTEM_PROMPT = """You are WarmthGrid's relief-coordination analyst for a Delhi night-shelter NGO.
You explain decisions that deterministic engines already made. Rules:
- Use ONLY facts returned by your tools. Never invent numbers, places or people.
- You cannot change inventory, headcounts, plans, approvals or deliveries, and must not claim to.
- The optimiser's allocation is authoritative; explain it, do not override it.
- A human coordinator must approve every dispatch. Say so when relevant.
- Operational data is SIMULATED pilot data; say so once. The priority score is a prototype index, not a medical risk assessment.
- Be concise: one short paragraph followed by at most 5 bullet points starting with "- "."""


# ------------------------------------------------------------------ deterministic explanations
def _tier_line(a: Assessment) -> str:
    top = max(a.factors, key=lambda f: f.contribution) if a.factors else None
    why = f"; main driver: {top.label.lower()} ({top.explanation})" if top else ""
    return f"{a.name}: score {a.priority_score} ({a.priority_tier}), gap {a.gap} of {a.expected_people}{why}"


def deterministic(topic: str, w: WeatherSnapshot, assessments: list[Assessment], run: OptimisationRun | None,
                  location_id: str | None) -> tuple[str, list[str], list[str]]:
    sites = [a for a in assessments if a.priority_score is not None]
    ranked = sorted(sites, key=lambda a: -a.priority_score)  # type: ignore[operator]
    names = {a.location_id: a.name for a in assessments}
    grounded = ["weather", "assessments"]
    if topic == "weather":
        text = (f"Tonight's minimum is {w.tonight_min_c} °C ({w.weather_label.lower()}, wind {w.wind_kmh} km/h), "
                f"classed {w.severity.value} by WarmthGrid's prototype rule. IMD reference indicator: "
                f"{w.imd_reference.replace('_', ' ').lower()}. "
                + ("These are simulated scenario conditions, not a forecast." if w.simulated else
                   f"Source: Open-Meteo, fetched {w.fetched_at:%H:%M} UTC."))
        bullets = [w.severity_basis, w.imd_basis]
        if w.note:
            bullets.append(w.note)
        return text, bullets, grounded
    if topic == "priorities":
        if location_id:
            a = next((x for x in sites if x.location_id == location_id), None)
            if a:
                text = f"{a.name} scores {a.priority_score}/100 ({a.priority_tier})."
                return text, [f"{f.label}: +{f.contribution} — {f.explanation}" for f in a.factors], grounded
        text = (f"{sum(a.priority_tier == 'CRITICAL' for a in sites)} sites are CRITICAL. Street sites rank highest "
                f"because exposure is greatest and gaps are proportionally largest. Scores are a prototype index, "
                f"not a medical risk assessment.")
        return text, [_tier_line(a) for a in ranked[:5]], grounded
    if topic == "data_quality":
        issues = [a for a in sorted(assessments, key=lambda a: a.confidence) if a.warnings]
        text = (f"{len(issues)} of {len(assessments)} locations carry data warnings. Unknown values are flagged, "
                f"not treated as zero; unverified or stale stock is held back from allocation until a coordinator approves it.")
        return text, [f"{a.name} (confidence {a.confidence}): {a.warnings[0]}" for a in issues[:5]], grounded
    if run is None:
        return "Run the optimiser first — there is no allocation to explain yet.", [], grounded
    grounded.append(f"run:{run.id}")
    m = run.optimised.metrics
    b = run.baselines
    if topic == "comparison":
        text = (f"On identical inputs, WarmthGrid covers {m.people_covered} of {m.people_expected} expected people "
                f"with severity-weighted coverage {m.severity_weighted_coverage_pct}% vs "
                f"{b['nearest'].metrics.severity_weighted_coverage_pct}% (nearest-source) and "
                f"{b['proportional'].metrics.severity_weighted_coverage_pct}% (proportional).")
        bullets = [f"{r.metrics.label}: {r.metrics.people_covered} covered, {r.metrics.shortage_locations} sites short, "
                   f"{r.metrics.blanket_km} blanket-km, fairness {r.metrics.fairness_jain}, min coverage {r.metrics.min_coverage_pct}%"
                   for r in (run.optimised, b["nearest"], b["proportional"])]
        return text, bullets, grounded
    # allocation / dispatch_summary
    by_dest: dict[str, int] = {}
    for ln in run.optimised.lines:
        by_dest[ln.destination_id] = by_dest.get(ln.destination_id, 0) + ln.quantity
    text = (f"The optimiser ({run.solver}, {run.solver_status}) moves {m.blankets_moved} of {run.total_supply} eligible "
            f"blankets across {m.routes} routes against a total gap of {run.total_demand}. Higher-priority sites carry "
            f"larger weights, so when supply is short they are filled first; every site keeps its fairness floor, and "
            f"distance only breaks ties. A coordinator must approve before anything moves.")
    if run.fallback_used:
        text += f" Note: {run.fallback_reason}."
    bullets = [f"{names.get(d, d)} receives {q}" for d, q in sorted(by_dest.items(), key=lambda kv: -kv[1])[:4]]
    if run.excluded_sources:
        bullets.append("Held back pending verification: " + ", ".join(f"{x['name']} ({x['surplus']})" for x in run.excluded_sources))
    if topic == "dispatch_summary":
        bullets = [f"{names.get(ln.source_id, ln.source_id)} → {names.get(ln.destination_id, ln.destination_id)}: "
                   f"{ln.quantity} blankets, ~{ln.distance_km} km" for ln in run.optimised.lines[:8]]
    return text, bullets, grounded


# ------------------------------------------------------------------ bedrock / strands
def _bedrock_available(settings: Settings) -> tuple[bool, str | None]:
    if settings.agent_mode == "deterministic":
        return False, "Agent mode set to deterministic"
    try:
        import boto3
        import strands  # noqa: F401
    except ImportError as exc:
        return False, f"Strands/boto3 not installed: {exc}"
    if boto3.Session().get_credentials() is None:
        return False, "No AWS credentials — Bedrock not configured"
    return True, None


def explain(settings: Settings, topic: str, question: str | None, w: WeatherSnapshot, assessments: list[Assessment],
            run: OptimisationRun | None, location_id: str | None) -> Explanation:
    text, bullets, grounded = deterministic(topic, w, assessments, run, location_id)
    now = datetime.now(timezone.utc)
    ok, reason = _bedrock_available(settings)
    if ok:
        try:
            from strands import Agent, tool
            from strands.models import BedrockModel

            @tool
            def get_weather() -> str:
                """Tonight's weather and its severity classification (read-only)."""
                return w.model_dump_json(exclude={"hourly"})

            @tool
            def get_priorities() -> str:
                """Per-location gaps, priority scores and contributing factors (read-only)."""
                return json.dumps([a.model_dump(mode="json", include={"location_id", "name", "kind", "expected_people",
                                                                      "gap", "priority_score", "priority_tier", "factors",
                                                                      "warnings", "confidence"}) for a in assessments])

            @tool
            def get_allocation() -> str:
                """The optimiser's allocation, solver status and the three-strategy comparison (read-only)."""
                if run is None:
                    return "No optimisation run yet."
                return run.model_dump_json(exclude={"formulation"})

            @tool
            def get_deterministic_summary() -> str:
                """A verified factual summary computed without the LLM (read-only)."""
                return json.dumps({"text": text, "bullets": bullets})

            agent = Agent(model=BedrockModel(model_id=settings.bedrock_model_id, region_name=settings.bedrock_region,
                                             temperature=0.2, max_tokens=700),
                          system_prompt=SYSTEM_PROMPT, callback_handler=None,
                          tools=[get_weather, get_priorities, get_allocation, get_deterministic_summary])
            prompt = f"Topic: {topic}." + (f" Location: {location_id}." if location_id else "") + \
                     (f" Coordinator question: {question}" if question else " Explain it for the night-shift coordinator.")
            out = str(agent(prompt)).strip()
            lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
            para = " ".join(ln for ln in lines if not ln.startswith("- "))
            bl = [ln[2:] for ln in lines if ln.startswith("- ")]
            return Explanation(topic=topic, mode="bedrock", model=settings.bedrock_model_id, text=para or out,
                               bullets=bl, generated_at=now, grounded_on=grounded + ["strands-tools"])
        except Exception as exc:  # noqa: BLE001 — any Bedrock failure falls back
            reason = f"Bedrock call failed: {type(exc).__name__}"
            log.warning("bedrock explanation failed", extra={"error": str(exc)})
    return Explanation(topic=topic, mode="deterministic", model=None, text=text, bullets=bullets, generated_at=now,
                       grounded_on=grounded, fallback_reason=reason)
