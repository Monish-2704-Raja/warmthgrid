"""Run one real agent workflow on the simulated pilot data and print what happened.

    cd backend && .venv/bin/python -m scripts.run_workflow [--scenario B] [--goal "..."]
"""
from __future__ import annotations

import argparse
import json

from app.agents.workflow import WorkflowEngine
from app.config import Settings
from app.domain.agent_models import WorkflowRequest
from app.domain.models import Role
from app.engines.weather import WeatherService
from app.main import build_repo
from app.services.platform import Platform, Principal


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--scenario", default="LIVE", choices=["LIVE", "A", "B", "C", "D", "E", "F"])
    ap.add_argument("--goal", default="Plan tonight's blanket allocation.")
    ap.add_argument("--multi", action="store_true", help="first run the eight-resource optimiser, as a coordinator would")
    args = ap.parse_args()
    s = Settings(env="test", agent_mode="auto", weather_offline=True, agent_inline=True)
    pf = Platform(build_repo(s), WeatherService(s))
    coord = Principal("script", Role.COORDINATOR)
    if args.scenario != "LIVE":
        pf.set_scenario(coord, args.scenario)
    if args.multi:
        from app.domain.resources import MultiOptimisationRequest
        mr = pf.resources.optimise(coord, MultiOptimisationRequest())
        print(f"multi-resource run {mr.id}: {mr.solver_status}, {len(mr.optimised.lines)} lines")
    wf = WorkflowEngine(pf, s).start(coord, WorkflowRequest(goal=args.goal))
    print(f"{wf.id} status={wf.status} provider={wf.provider} model={wf.model} {wf.duration_ms:.0f} ms run={wf.run_id}")
    for st in wf.steps:
        print(f"  {st.step:19} {st.status:8} {st.mode:13} attempts={st.attempts} {st.duration_ms:7.0f} ms"
              f"{'  reason: ' + st.fallback_reason if st.fallback_reason else ''}")
    for e in pf.repo.list_agent_events(wf.id):
        if e.error:
            print(f"  event {e.seq} {e.agent} {e.kind} attempt={e.attempt}: {e.error[:200]}")
    tools = [e.tool for e in pf.repo.list_agent_events(wf.id) if e.kind == "tool_call"]
    print("  tool calls:", ", ".join(tools))
    v = wf.verification
    print(f"  verdict={v.verdict} explanation_reliable={v.explanation_reliable}")
    for c in v.checks:
        if not c.passed:
            print(f"    FAILED {c.severity:7} {c.id}: {c.detail}")
    print("  optimiser says:", json.dumps(next(x.output for x in wf.steps if x.step == "optimiser"))[:600])
    print("  verifier comment:", v.model_comment.comment if v.model_comment else None)


if __name__ == "__main__":
    main()
