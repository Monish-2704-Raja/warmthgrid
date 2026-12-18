"""Run one evaluation case on a fresh in-memory dataset and measure what happened."""
from __future__ import annotations

import contextlib
import json
import time
from dataclasses import dataclass

from app.agents.workflow import WorkflowEngine
from app.config import Settings
from app.domain.agent_models import WorkflowRequest
from app.engines.weather import WeatherService
from app.main import build_repo
from app.services.platform import Platform
from evals.cases import COORD, Case, Ctx, model_claims

# Explanation checks that catch an unsupported claim: an invented number, a wrong count, a claim that does
# not match the run, a claimed approval or delivery, or a site id that does not exist.
NUMERIC_CHECKS = ("numbers_traceable", "site_counts", "summary_matches_run", "no_action_claims", "brief_ids_exist")


@dataclass
class Result:
    case: str
    category: str
    passed: bool
    failures: list[str]
    status: str
    provider: str
    model: str | None
    duration_s: float
    model_steps: int           # steps answered by the model
    steps: int
    schema_valid: int          # model answers that passed output-schema validation
    schema_attempts: int       # model answers produced (valid or not)
    tool_calls: int
    tool_errors: int
    expected_tools_called: int  # of the specialist steps that ran on the model, how many called their core tool
    expected_tools_total: int
    unsupported_claims: int    # explanation checks failed (invented numbers, wrong counts, action claims)
    workflow_id: str
    failed_checks: list[str]   # Verifier checks that failed, with their detail
    claims_found: list[str]    # completed-action wording found in model output (flagged or not)


CORE_TOOL = {"field_intelligence": "get_data_quality", "optimiser": "run_optimiser", "verifier": "get_check_results"}


def run_case(case: Case, base: dict) -> Result:
    # Always a fresh in-memory dataset: never a developer's state file or DynamoDB table.
    s = Settings(**{**base, **case.settings, "storage": "memory", "state_file": None})
    if s.state_file is not None or s.storage != "memory":
        raise RuntimeError("evaluation must run on an in-memory dataset")
    pf = Platform(build_repo(s), WeatherService(s))
    case.setup(pf)
    before = {loc.id: loc.stock for loc in pf.repo.list_locations()}
    ledger_before = {r.id: (r.on_hand, r.reserved, r.quarantined) for r in pf.repo.list_stock()}
    plans_before = len(pf.repo.list_plans())
    goal = case.goal if case.goal is not None else "Plan tonight's blanket allocation."
    t0 = time.perf_counter()
    with (case.patch() if case.patch else contextlib.nullcontext()):
        wf = WorkflowEngine(pf, s).start(COORD, WorkflowRequest(goal=goal or None))
    dur = time.perf_counter() - t0
    events = pf.repo.list_agent_events(wf.id)
    ctx = Ctx(pf=pf, wf=wf, events=events, stock_before=before, plans_before=plans_before,
              ledger_before=ledger_before)

    failures = []
    for exp in case.expect:
        try:
            msg = exp(ctx)
        except Exception as exc:  # noqa: BLE001 - an expectation that crashes is a failure, not a harness error
            msg = f"{getattr(exp, '__name__', 'expectation')} raised {type(exc).__name__}: {exc}"
        if msg:
            failures.append(msg)

    # output-schema validations of model answers (the Verifier's report event has no "valid" key)
    validations = [e for e in events if e.kind == "validation" and "valid" in (e.validation or {})]
    model_steps = [st for st in wf.steps if st.mode == "model"]
    tools = [e for e in events if e.kind == "tool_call"]
    exp_total = exp_called = 0
    for st in model_steps:
        core = CORE_TOOL.get(st.step)
        if core:
            exp_total += 1
            exp_called += any(e.agent == st.step and e.tool == core and not e.error for e in tools)
    checks = wf.verification.checks if wf.verification else []
    unsupported = sum(1 for c in checks if c.scope == "explanation" and c.id in NUMERIC_CHECKS and not c.passed)
    return Result(
        case=case.id, category=case.category, passed=not failures, failures=failures, status=wf.status,
        provider=wf.provider, model=wf.model, duration_s=round(dur, 2), model_steps=len(model_steps),
        steps=len(wf.steps),
        schema_valid=sum(1 for v in validations if (v.validation or {}).get("valid")),
        schema_attempts=len(validations),
        tool_calls=len(tools), tool_errors=sum(1 for e in tools if e.error),
        expected_tools_called=exp_called, expected_tools_total=exp_total,
        unsupported_claims=unsupported if model_steps else 0, workflow_id=wf.id,
        failed_checks=[f"{c.id}: {c.detail}"[:300] for c in checks if not c.passed],
        claims_found=model_claims(ctx),
    )


def summarise(results: list[Result]) -> dict:
    def pct(a, b):
        return round(100 * a / b, 1) if b else None
    lat = sorted(r.duration_s for r in results)
    model_runs = [r for r in results if r.model_steps]
    return {
        "cases": len(results),
        "passed": sum(r.passed for r in results),
        "by_category": {c: f"{sum(r.passed for r in results if r.category == c)}/"
                           f"{sum(1 for r in results if r.category == c)}"
                        for c in dict.fromkeys(r.category for r in results)},
        "steps_answered_by_model_pct": pct(sum(r.model_steps for r in results), sum(r.steps for r in results)),
        "schema_valid_pct": pct(sum(r.schema_valid for r in results), sum(r.schema_attempts for r in results)),
        "core_tool_called_pct": pct(sum(r.expected_tools_called for r in results),
                                    sum(r.expected_tools_total for r in results)),
        "runs_with_unsupported_claims": sum(1 for r in model_runs if r.unsupported_claims),
        "runs_on_model": len(model_runs),
        "latency_s": {"median": lat[len(lat) // 2] if lat else None, "max": lat[-1] if lat else None},
    }


def to_json(results: list[Result], meta: dict) -> str:
    return json.dumps({"meta": meta, "summary": summarise(results), "results": [r.__dict__ for r in results]},
                      indent=2, default=str)
