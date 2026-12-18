"""Multi-resource domain: catalogue, stock ledger, movements, issues, requirements and multi-resource plans.

Every quantity is an aggregate count of items. No beneficiary is identified anywhere in this model.
"""
from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from app.domain.models import ID_PATTERN, Provenance

PLANNING_ASSUMPTION = "PLANNING ASSUMPTION — NOT AN OFFICIAL STANDARD"


class ResourceClass(str, Enum):
    REUSABLE = "REUSABLE"  # held at a site as a service level (blankets, mats); not consumed nightly
    ISSUED = "ISSUED"      # handed to a person and kept (jackets, socks, ...)


class ResourceDef(BaseModel):
    id: str = Field(pattern=ID_PATTERN)
    name: str
    category: str
    unit: str = "item"
    resource_class: ResourceClass
    description: str
    suitability: str  # who/where it is suitable for, in plain words
    sizes: list[str] = Field(default_factory=lambda: ["ALL"])
    reusable: bool
    issue_policy: str  # plain-language statement of the policy below
    # REUSABLE: items per expected person. ISSUED: items per eligible person per issue window.
    per_person: float = Field(gt=0, le=10)
    # ISSUED: share of expected people eligible, by site kind (street people are more exposed).
    eligible_share: dict[str, float] = Field(default_factory=dict)
    load_units: float = Field(gt=0, le=10)  # transport volume in blanket-equivalents (1 folded blanket = 1.0)
    essential: bool = True
    active: bool = True
    config_note: str = PLANNING_ASSUMPTION
    version: int = 1


class StockRecord(BaseModel):
    """Physical stock of one resource (and size) at one site.

    on_hand counts every physical item present, including quarantined ones. Items in transit are not on hand anywhere;
    they are tracked on the dispatch line. usable = on_hand − quarantined − reserved, never negative."""
    id: str
    location_id: str
    resource_id: str
    size: str = "ALL"
    condition: Literal["GOOD"] = "GOOD"
    on_hand: int = Field(ge=0)
    reserved: int = Field(default=0, ge=0)
    quarantined: int = Field(default=0, ge=0)  # damaged / awaiting inspection: never available
    incoming_confirmed: int = Field(default=0, ge=0)  # supplier deliveries confirmed for the planning horizon
    incoming_eta: datetime | None = None
    verified: bool = False
    counted_at: datetime | None = None
    source: str = "SIMULATED"
    simulated: bool = True
    version: int = 1

    @model_validator(mode="after")
    def _consistent(self):
        if self.reserved + self.quarantined > self.on_hand:
            raise ValueError(f"{self.id}: reserved ({self.reserved}) + quarantined ({self.quarantined}) exceed on_hand "
                             f"({self.on_hand})")
        return self

    @property
    def usable(self) -> int:
        return self.on_hand - self.quarantined - self.reserved


def stock_id(location_id: str, resource_id: str, size: str = "ALL") -> str:
    return f"STK-{location_id}-{resource_id}-{size}"


MovementKind = Literal[
    "MIGRATED", "COUNT", "RESERVE", "RELEASE", "DISPATCH_OUT", "RECEIVE", "RECEIVE_DAMAGED", "RETURN",
    "LOST", "ISSUE", "SCENARIO_NOTE",
]


class StockMovement(BaseModel):
    """Immutable ledger event. Never edited or deleted."""
    id: str
    at: datetime
    kind: MovementKind
    location_id: str
    resource_id: str
    size: str = "ALL"
    quantity: int = Field(ge=0)
    on_hand_after: int | None = None
    reserved_after: int | None = None
    quarantined_after: int | None = None
    plan_id: str | None = None
    line_id: str | None = None
    line_ids: list[str] = Field(default_factory=list)  # a dispatch movement covers every line from one stock record
    actor: str
    note: str | None = None
    simulated: bool = True


class IssueRecord(BaseModel):
    """Aggregate count of items handed out at a site. No names, no IDs of people."""
    id: str
    location_id: str
    resource_id: str
    size: str = "ALL"
    quantity: int = Field(ge=1, le=5000)
    issued_at: datetime
    recorded_by: str
    simulated: bool = True


class IssueCreate(BaseModel):
    location_id: str = Field(pattern=ID_PATTERN)
    resource_id: str = Field(pattern=ID_PATTERN)
    size: str = Field(default="ALL", pattern=r"^[A-Z0-9]{1,8}$")
    quantity: int = Field(ge=1, le=5000)


class ResourceStockCount(BaseModel):
    resource_id: str = Field(pattern=ID_PATTERN)
    size: str = Field(default="ALL", pattern=r"^[A-Z0-9]{1,8}$")
    on_hand: int = Field(ge=0, le=100000)
    quarantined: int = Field(default=0, ge=0, le=100000)
    version: int | None = None  # None only when the record does not exist yet


# ---------------------------------------------------------------- requirements
ShortageState = Literal["CRITICAL_SHORTAGE", "MODERATE_SHORTAGE", "ADEQUATE", "SURPLUS", "UNKNOWN", "STALE"]
STATE_RANK = {"CRITICAL_SHORTAGE": 0, "UNKNOWN": 1, "STALE": 2, "MODERATE_SHORTAGE": 3, "ADEQUATE": 4, "SURPLUS": 5}


class ResourceRequirement(BaseModel):
    location_id: str
    location_name: str
    kind: str
    resource_id: str
    resource_class: ResourceClass
    planning_date: str
    expected_people: int | None
    eligible_people: int | None
    target: int | None  # REUSABLE: target stock incl. reserve; ISSUED: issue target in the window
    reserve: int
    issued_in_window: int
    remaining_requirement: int | None
    on_hand: int | None
    usable: int | None
    reserved: int
    quarantined: int
    incoming_confirmed: int
    in_transit_inbound: int
    projected_supply: int | None
    net_shortage: int | None
    surplus: int
    surplus_eligible: bool
    surplus_block_reason: str | None
    stock_provenance: Provenance
    stock_age_hours: float | None
    state: ShortageState
    explanation: str
    weather_adjustments: list[str]
    data_complete: bool
    low: int | None = None
    high: int | None = None
    simulated: bool = True


class SiteResourceSummary(BaseModel):
    location_id: str
    location_name: str
    kind: str
    state: ShortageState
    explanation: str
    critical_resources: list[str]
    unknown_resources: list[str]


# ---------------------------------------------------------------- multi-resource optimisation
class MultiAllocationLine(BaseModel):
    source_id: str
    destination_id: str
    resource_id: str
    quantity: int
    distance_km: float
    load_units: float
    demand_addressed: int  # the destination's net shortage of this resource
    priority: str  # destination state for this resource
    fairness: str
    reason: str
    compromise: str | None = None


class ResourceMetrics(BaseModel):
    resource_id: str
    demand: int
    supply: int
    fulfilled: int
    unmet: int
    coverage_pct: float
    item_km: float
    load_km: float
    utilisation_pct: float
    fairness_jain: float
    critical_sites_total: int
    critical_sites_unresolved: int


class MultiStrategyResult(BaseModel):
    strategy: Literal["nearest", "proportional", "optimised"]
    label: str
    lines: list[MultiAllocationLine]
    by_resource: list[ResourceMetrics]
    routes: int
    load_km: float


class MultiOptimisationRun(BaseModel):
    id: str
    kind: Literal["multi_resource"] = "multi_resource"
    created_at: datetime
    created_by: str
    scenario_id: str
    planning_date: str
    resources: list[str]
    solver: str
    solver_status: str  # "optimal" only when every stage solved to optimality
    stages: list[dict]
    fallback_used: bool
    fallback_reason: str | None
    fairness_relaxed: list[dict]
    limiting_constraints: list[str]
    runtime_ms: float
    formulation: dict
    inputs_digest: str
    optimised: MultiStrategyResult
    baselines: dict[str, MultiStrategyResult]
    excluded_sources: list[dict]
    excluded_destinations: list[dict]
    demand_level: Literal["low", "base", "high"] = "base"
    simulated: bool = True


class MultiOptimisationRequest(BaseModel):
    resources: list[str] | None = Field(default=None, max_length=20)
    demand_level: Literal["low", "base", "high"] = "base"
    approved_unverified_sources: list[str] = Field(default_factory=list, max_length=50)


class DeliveryReceipt(BaseModel):
    """Multi-resource delivery confirmation: what actually arrived, split by condition."""
    received_good: int = Field(ge=0, le=20000)
    received_damaged: int = Field(default=0, ge=0, le=20000)
    note: str | None = Field(default=None, max_length=500)


class ReconcileAction(BaseModel):
    """Close the open (missing / failed) quantity of a dispatched line. Only a human can do this."""
    outcome: Literal["RETURNED", "LOST"]
    quantity: int = Field(ge=1, le=20000)
    note: str = Field(min_length=3, max_length=500)
