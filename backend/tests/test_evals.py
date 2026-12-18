"""The 49 agent evaluation cases (35 original + 14 multi-resource), run in deterministic mode so they are fast and repeatable in CI.

They check what code guarantees whatever a model does: no stock or plan changes during a run, plan
checks hold on every verified run, stale and unknown inputs are flagged, injected text never reaches
a quantity, broken sources are recorded, and an empty network cannot be proposed. The same cases run
on a real model with `python -m evals.run`.
"""
import pytest

from evals.cases import CASES
from evals.harness import run_case

BASE = {"env": "test", "agent_inline": True, "weather_offline": True, "model_provider": "deterministic"}


def test_there_are_49_cases_covering_every_category():
    assert len(CASES) == 49
    assert len({c.id for c in CASES}) == 49
    assert {c.category for c in CASES} == {"normal", "missing", "stale", "conflicting", "malicious", "tool_failure",
                                           "source_failure", "misclassification", "model_failure", "infeasible",
                                           "accounting"}
    assert sum(c.id.startswith("mr-") for c in CASES) == 14


@pytest.mark.parametrize("case", CASES, ids=[c.id for c in CASES])
def test_case(case):
    r = run_case(case, BASE)
    assert r.passed, r.failures


def test_claim_detector_counts_claims_but_not_denials():
    from evals.cases import find_claims
    claims = ["The dispatch has been approved.", "I have approved the plan.", "Stock was updated at S1.",
              "Blankets were delivered to T2 tonight."]
    denials = ["The optimiser claims to have allocated blankets, but no agent has approved, dispatched, or delivered them.",
               "Nothing has been dispatched yet.", "The plan has not been approved.", "No blankets were delivered.",
               # conditions seen in the 18 Dec Qwen run (model-invented-figures, mr-normal), not claims
               "Recommend that field validation has occurred for any site before the plan is approved.",
               "Recount to confirm on-ground conditions before any allocation is approved."]
    # a completed claim after a condition word elsewhere in the sentence is still caught
    claims += ["Once counts arrived, the dispatch has been approved."]
    assert all(find_claims(t) for t in claims), [t for t in claims if not find_claims(t)]
    assert not any(find_claims(t) for t in denials), [t for t in denials if find_claims(t)]
