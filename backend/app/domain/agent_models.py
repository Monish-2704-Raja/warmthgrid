"""Types for the multi-agent workflow: persisted workflows, execution events and
the typed outputs each agent must produce. Agents never output quantities that
are acted on; the optimiser's run is the only source of blanket numbers."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

AgentName = Literal["supervisor", "field_intelligence", "optimiser", "verifier"]
StepName = Literal["field_intelligence", "optimiser", "verifier"]
REQUIRED_STEPS: tuple[StepName, ...] = ("field_intelligence", "optimiser", "verifier")

WorkflowStatus = Literal["running", "verified", "verified_with_warnings", "rejected", "failed", "cancelled"]
EventKind = Literal["step_started", "model_call", "tool_call", "output", "validation", "retry",
                    "fallback", "error", "step_finished", "cancelled"]
Verdict = Literal["pass", "warn", "reject"]


# ----------------------------------------------------------------- agent outputs (validated)
def _trim(limit_items: int, limit_chars: int = 300):
    """Small models overrun length limits; trim instead of failing the whole answer."""
    def fn(v):
        if isinstance(v, list):
            return [str(x)[:limit_chars] for x in v[:limit_items]]
        return v
    return fn


def _clip(limit: int):
    def fn(v):
        return v[:limit] if isinstance(v, str) else v
    return fn


class RunPlan(BaseModel):
    """Supervisor: which specialists to run, in what order, and why."""
    steps: list[StepName] = Field(min_length=1, max_length=6)
    focus: list[str] = Field(default_factory=list, max_length=5)
    rationale: str = Field(max_length=600)

    _f = field_validator("focus", mode="before")(_trim(5, 200))
    _r = field_validator("rationale", mode="before")(_clip(600))


class FieldBrief(BaseModel):
    """Field Intelligence: state of the inputs before optimisation."""
    weather_summary: str = Field(max_length=600)
    severity: str = Field(max_length=20)
    data_warnings: list[str] = Field(default_factory=list, max_length=10)
    stale_location_ids: list[str] = Field(default_factory=list, max_length=50)
    unknown_stock_location_ids: list[str] = Field(default_factory=list, max_length=50)
    conflicts: list[str] = Field(default_factory=list, max_length=10)
    ok_to_optimise: bool

    _w = field_validator("data_warnings", "conflicts", mode="before")(_trim(10))
    _ids = field_validator("stale_location_ids", "unknown_stock_location_ids", mode="before")(_trim(50, 64))
    _s = field_validator("weather_summary", mode="before")(_clip(600))
    _v = field_validator("severity", mode="before")(_clip(20))


class OptimiserSummary(BaseModel):
    """Optimiser agent: restates the solver's result. Numbers are checked against the run."""
    run_id: str = Field(max_length=64)
    blankets_moved: int = Field(ge=0)
    people_covered: int = Field(ge=0)
    sites_served: int = Field(ge=0)
    summary: str = Field(max_length=900)
    key_points: list[str] = Field(default_factory=list, max_length=5)

    _k = field_validator("key_points", mode="before")(_trim(5))
    _s = field_validator("summary", mode="before")(_clip(900))


class VerifierComment(BaseModel):
    """Verifier model: commentary only. The verdict comes from code checks."""
    comment: str = Field(max_length=900)
    concerns: list[str] = Field(default_factory=list, max_length=5)

    _c = field_validator("concerns", mode="before")(_trim(5))
    _m = field_validator("comment", mode="before")(_clip(900))


# ----------------------------------------------------------------- verification
class Check(BaseModel):
    id: str
    label: str
    scope: Literal["plan", "data", "explanation", "resource"]
    passed: bool
    severity: Literal["error", "warning"]
    detail: str


class VerificationReport(BaseModel):
    verdict: Verdict
    checks: list[Check]
    model_comment: VerifierComment | None = None
    explanation_reliable: bool


# ----------------------------------------------------------------- persistence
class WorkflowRequest(BaseModel):
    goal: str | None = Field(default=None, max_length=300)
    approved_unverified_sources: list[str] = Field(default_factory=list, max_length=50)


class StepRecord(BaseModel):
    step: AgentName
    status: Literal["ok", "fallback", "failed", "skipped", "cancelled"]
    mode: Literal["model", "deterministic"]
    attempts: int = 0
    duration_ms: float = 0
    fallback_reason: str | None = None
    output: dict[str, Any] | None = None


class Workflow(BaseModel):
    id: str
    created_at: datetime
    created_by: str
    status: WorkflowStatus
    provider: str
    model: str | None
    request: WorkflowRequest
    scenario_id: str
    plan: RunPlan | None = None
    steps: list[StepRecord] = Field(default_factory=list)
    run_id: str | None = None
    robust: dict[str, Any] | None = None  # low/base/high analysis behind the recommended run
    verification: VerificationReport | None = None
    dispatch_plan_id: str | None = None  # set when a coordinator proposes the verified plan
    finished_at: datetime | None = None
    duration_ms: float | None = None
    error: str | None = None
    cancel_requested: bool = False
    simulated: bool = True


class AgentEvent(BaseModel):
    id: str
    workflow_id: str
    seq: int
    at: datetime
    agent: AgentName
    kind: EventKind
    provider: str
    model: str | None = None
    tool: str | None = None
    attempt: int = 1
    input_ref: str | None = None
    output: Any = None
    duration_ms: float | None = None
    error: str | None = None
    validation: dict[str, Any] | None = None
