"""Domain model. Pydantic models double as API contracts (OpenAPI is generated
from them) and as the persistence shape for both storage back-ends."""
from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field, field_validator

ID_PATTERN = r"^[A-Za-z0-9_-]{1,64}$"


class LocationKind(str, Enum):
    SHELTER = "shelter"
    STREET = "street"
    DEPOT = "depot"


class Provenance(str, Enum):
    VERIFIED = "VERIFIED"
    ESTIMATED = "ESTIMATED"
    STALE = "STALE"
    UNKNOWN = "UNKNOWN"


class Severity(str, Enum):
    NORMAL = "NORMAL"
    COLD = "COLD"
    SEVERE = "SEVERE"


class Role(str, Enum):
    VIEWER = "viewer"
    FIELD = "field_volunteer"
    COORDINATOR = "coordinator"
    ADMIN = "admin"


# ---------------------------------------------------------------- locations
class Location(BaseModel):
    id: str
    name: str
    kind: LocationKind
    area: str
    lat: float | None = None  # None = position not yet known (real sites until a coordinator places them)
    lon: float | None = None
    capacity: int | None = None  # shelters only
    # Storage space for relief items, in load units (1.0 = one folded blanket). None = not known, so not constrained.
    storage_capacity_units: float | None = Field(default=None, gt=0, le=1_000_000)
    baseline_headcount: int | None = None  # documented prior estimate, used when no observation exists
    stock: int = 0  # blankets physically at this location
    stock_verified: bool = False
    stock_counted_at: datetime | None = None
    operational: bool = True
    simulated: bool = True
    source_note: str = "SIMULATED DATA — NOT VERIFIED FIELD OBSERVATIONS"
    version: int = 1


class Observation(BaseModel):
    id: str
    location_id: str
    headcount: int = Field(ge=0, le=5000)
    blankets_observed: int | None = Field(default=None, ge=0, le=20000)
    observed_at: datetime
    reporter: str
    verified: bool = False
    verified_by: str | None = None
    notes: str | None = None
    simulated: bool = True


class ObservationCreate(BaseModel):
    location_id: str = Field(pattern=ID_PATTERN)
    headcount: int = Field(ge=0, le=5000)
    blankets_observed: int | None = Field(default=None, ge=0, le=20000)
    observed_at: datetime | None = None
    notes: str | None = Field(default=None, max_length=500)

    @field_validator("notes")
    @classmethod
    def strip_notes(cls, v: str | None) -> str | None:
        return v.strip() if v else v


# ---------------------------------------------------------------- settings
class OperationalSettings(BaseModel):
    """Planning assumptions. All are explicit and configurable — none are hidden."""

    # Expected People = Latest Headcount + Explicit Scenario Adjustment, where the
    # adjustment is headcount × surge[kind][severity]. Prototype assumptions.
    surge_pct: dict[str, dict[str, float]] = Field(
        default_factory=lambda: {
            "shelter": {"NORMAL": 0.0, "COLD": 0.10, "SEVERE": 0.20},
            "street": {"NORMAL": 0.0, "COLD": 0.10, "SEVERE": 0.25},
        }
    )
    shelter_reserve_pct: float = Field(default=0.10, ge=0, le=1)  # stock a shelter keeps for walk-ins
    fairness_floor: float = Field(default=0.5, ge=0, le=1)  # min share of proportional coverage per site
    distance_weight: float = Field(default=0.01, ge=0, le=0.05)  # objective penalty per blanket-km
    max_route_km: float = Field(default=35.0, gt=0, le=200)
    road_factor: float = Field(default=1.3, ge=1, le=2.5)  # haversine → estimated road distance
    fresh_hours: float = Field(default=8.0, gt=0, le=72)
    stale_hours: float = Field(default=12.0, gt=0, le=168)
    approved_unverified_sources: list[str] = Field(default_factory=list)
    # Demand band for robust planning. Multipliers on expected people. These are stated
    # planning assumptions, not forecasts: low = fewer arrivals than estimated, high = more.
    demand_low: float = Field(default=0.85, ge=0.5, le=1.0)
    demand_high: float = Field(default=1.20, ge=1.0, le=2.0)
    # An approval is a decision about tonight's stock and weather; it lapses if not dispatched in time.
    approval_valid_hours: float = Field(default=6.0, gt=0, le=48)
    # ---- multi-resource planning (PLANNING ASSUMPTIONS — NOT AN OFFICIAL STANDARD)
    issue_window_days: int = Field(default=7, ge=1, le=60)  # one window for every ISSUED resource
    critical_shortage_ratio: float = Field(default=0.5, gt=0, le=1)  # net shortage / target at or above → CRITICAL
    vehicle_capacity_units: float = Field(default=400.0, gt=0, le=5000)  # one trip, in blanket-equivalent load units
    source_dispatch_capacity_units: float = Field(default=1200.0, gt=0, le=50000)  # per source per planning cycle
    incoming_horizon_hours: float = Field(default=24.0, gt=0, le=168)  # confirmed incoming counted inside this


# ---------------------------------------------------------------- weather
class WeatherSnapshot(BaseModel):
    source: Literal["open-meteo", "reference-snapshot", "scenario"]
    simulated: bool
    fetched_at: datetime
    forecast_for: str
    latitude: float
    longitude: float
    current_temp_c: float | None
    apparent_temp_c: float | None
    humidity_pct: float | None
    wind_kmh: float | None
    weather_code: int | None
    weather_label: str
    tonight_min_c: float
    today_max_c: float
    daily: list[dict]
    hourly: list[dict]
    severity: Severity
    severity_basis: str
    imd_reference: Literal["NONE", "COLD_WAVE", "SEVERE_COLD_WAVE"]
    imd_basis: str
    stale: bool = False
    note: str | None = None


# ---------------------------------------------------------------- assessments
class ValueWithProvenance(BaseModel):
    value: float | None
    provenance: Provenance
    as_of: datetime | None = None
    age_hours: float | None = None
    note: str | None = None


class ScoreFactor(BaseModel):
    key: str
    label: str
    raw: float
    normalised: float
    weight: float
    contribution: float
    explanation: str


class Assessment(BaseModel):
    location_id: str
    name: str
    kind: LocationKind
    area: str
    lat: float | None
    lon: float | None
    headcount: ValueWithProvenance
    scenario_adjustment: int | None
    expected_people: int | None
    stock: ValueWithProvenance
    gap: int | None
    gap_status: Literal["SHORTAGE", "COVERED", "UNKNOWN", "SOURCE"]
    surplus: int
    supply_eligible: bool
    supply_block_reason: str | None
    priority_score: float | None
    priority_tier: Literal["CRITICAL", "HIGH", "MODERATE", "LOW", "N/A"]
    factors: list[ScoreFactor]
    severity_weight: float
    confidence: float
    warnings: list[str]
    simulated: bool


# ---------------------------------------------------------------- optimisation
class AllocationLine(BaseModel):
    source_id: str
    destination_id: str
    quantity: int
    distance_km: float


class StrategyMetrics(BaseModel):
    strategy: Literal["nearest", "proportional", "optimised"]
    label: str
    people_expected: int
    people_covered: int
    people_uncovered: int
    blankets_moved: int
    blanket_km: float
    route_km: float
    routes: int
    shortage_locations: int
    utilisation_pct: float
    fairness_jain: float
    min_coverage_pct: float
    severity_weighted_coverage_pct: float


class StrategyResult(BaseModel):
    metrics: StrategyMetrics
    lines: list[AllocationLine]


class OptimisationRun(BaseModel):
    id: str
    created_at: datetime
    created_by: str
    scenario_id: str
    solver: str
    solver_status: str
    fallback_used: bool
    fallback_reason: str | None
    runtime_ms: float
    formulation: dict
    inputs_digest: str
    optimised: StrategyResult
    baselines: dict[str, StrategyResult]
    excluded_sources: list[dict]
    excluded_destinations: list[dict]
    total_supply: int
    total_demand: int
    demand_level: Literal["low", "base", "high"] = "base"
    demand_multiplier: float = 1.0
    simulated: bool = True


class DemandEstimate(BaseModel):
    """One site's demand band as computed at planning time, kept to score it against later headcounts."""
    id: str
    run_id: str | None
    location_id: str
    estimated_at: datetime
    basis_observation_id: str | None  # the headcount the estimate was built from
    basis_observed_at: datetime | None
    low: int
    base: int
    high: int
    simulated: bool = True


class OptimisationRequest(BaseModel):
    approved_unverified_sources: list[str] = Field(default_factory=list, max_length=50)


# ---------------------------------------------------------------- dispatch
class DispatchStatus(str, Enum):
    PROPOSED = "PROPOSED"
    APPROVED = "APPROVED"
    DISPATCHED = "DISPATCHED"
    PARTIALLY_DELIVERED = "PARTIALLY_DELIVERED"
    COMPLETED = "COMPLETED"
    REJECTED = "REJECTED"
    CANCELLED = "CANCELLED"


class DispatchLine(BaseModel):
    id: str
    source_id: str
    source_name: str
    destination_id: str
    destination_name: str
    quantity: int
    distance_km: float
    status: Literal["PENDING", "IN_TRANSIT", "DELIVERED", "SHORT", "FAILED", "CANCELLED"] = "PENDING"
    resource_id: str = "blankets"
    load_units: float | None = None
    delivered_quantity: int | None = None  # received in usable condition
    received_damaged: int | None = None  # received but quarantined at the destination
    reconciled: list[dict] = Field(default_factory=list)  # explicit RETURNED / LOST closures of missing items
    discrepancy: str | None = None
    delivered_at: datetime | None = None
    confirmed_by: str | None = None
    instruction: str | None = None


class DispatchPlan(BaseModel):
    id: str
    run_id: str
    scenario_id: str
    status: DispatchStatus
    created_at: datetime
    created_by: str
    reviewed_by: str | None = None
    reviewed_at: datetime | None = None
    review_note: str | None = None
    lines: list[DispatchLine]
    summary: str | None = None
    version: int = 1
    simulated: bool = True
    # True for multi-resource plans: stock is reserved on approval and leaves the source on dispatch (ledger).
    # False for legacy blanket plans, whose stock moves at delivery confirmation (kept for compatibility).
    ledger: bool = False


class DispatchCreate(BaseModel):
    run_id: str = Field(pattern=ID_PATTERN)


class ReviewAction(BaseModel):
    note: str | None = Field(default=None, max_length=500)


class DeliveryConfirm(BaseModel):
    delivered_quantity: int = Field(ge=0, le=20000)  # received in usable condition
    received_damaged: int = Field(default=0, ge=0, le=20000)  # multi-resource plans only: quarantined on receipt
    note: str | None = Field(default=None, max_length=500)


class AuditEvent(BaseModel):
    id: str
    at: datetime
    actor: str
    role: str
    action: str
    entity: str
    entity_id: str
    detail: dict = Field(default_factory=dict)


class ExplanationRequest(BaseModel):
    topic: Literal["allocation", "priorities", "weather", "data_quality", "dispatch_summary", "comparison"]
    run_id: str | None = Field(default=None, pattern=ID_PATTERN)
    location_id: str | None = Field(default=None, pattern=ID_PATTERN)
    question: str | None = Field(default=None, max_length=500)


class Explanation(BaseModel):
    topic: str
    mode: Literal["ollama", "bedrock", "sagemaker", "deterministic"]
    model: str | None
    text: str
    bullets: list[str]
    generated_at: datetime
    grounded_on: list[str]
    fallback_reason: str | None = None
