"""The 25 agent evaluation cases, run in deterministic mode so they are fast and repeatable in CI.

They check what code guarantees whatever a model does: no stock or plan changes during a run, plan
checks hold on every verified run, stale and unknown inputs are flagged, injected text never reaches
a quantity, broken sources are recorded, and an empty network cannot be proposed. The same cases run
on a real model with `python -m evals.run`.
"""
import pytest

from evals.cases import CASES
from evals.harness import run_case

BASE = {"env": "test", "agent_inline": True, "weather_offline": True, "model_provider": "deterministic"}


def test_there_are_25_cases_covering_every_category():
    assert len(CASES) == 25
    assert len({c.id for c in CASES}) == 25
    assert {c.category for c in CASES} == {"normal", "missing", "stale", "conflicting", "malicious",
                                           "tool_failure", "model_failure", "infeasible"}


@pytest.mark.parametrize("case", CASES, ids=[c.id for c in CASES])
def test_case(case):
    r = run_case(case, BASE)
    assert r.passed, r.failures
