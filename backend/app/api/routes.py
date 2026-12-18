from __future__ import annotations

from fastapi import APIRouter, Body, Depends, Header, Path, Query, Request
from pydantic import BaseModel, Field

from app.api.deps import envelope, get_principal
from app.config import get_settings
from app.domain.agent_models import WorkflowRequest
from app.domain.models import (
    DeliveryConfirm, DispatchCreate, ExplanationRequest, ObservationCreate, OperationalSettings, OptimisationRequest,
    ReviewAction, Role,
)
from app.engines import agent
from app.engines.scenarios import SCENARIOS
from app.services.platform import Platform, Principal, ValidationFailed
from app.services.repository import NotFoundError

# Every data route needs a signed-in principal, including reads. get_principal caches on
# request.state, so routes that also take it as a parameter resolve it once.
router = APIRouter(prefix="/v1", dependencies=[Depends(get_principal)])
ID = r"^[A-Za-z0-9_-]{1,64}$"


def platform(request: Request) -> Platform:
    return request.app.state.platform


def _version(if_match: str | None) -> int:
    if not if_match:
        raise ValidationFailed("If-Match header with the plan version is required")
    try:
        return int(if_match.strip('W/"'))
    except ValueError as exc:
        raise ValidationFailed("If-Match must be an integer version") from exc


def _page(items: list, limit: int, offset: int) -> tuple[list, dict]:
    return items[offset:offset + limit], {"pagination": {"limit": limit, "offset": offset, "total": len(items),
                                                         "hasNext": offset + limit < len(items)}}


# ------------------------------------------------------------------ situational picture
@router.get("/overview")
def overview(request: Request, pf: Platform = Depends(platform)):
    return envelope(request, pf.overview())


@router.get("/weather")
def weather(request: Request, refresh: bool = False, pf: Platform = Depends(platform)):
    if refresh:
        pf.weather.live(force=True)
    live = pf.weather.live()
    return envelope(request, {"active": pf.weather_now(), "live": live, "scenario": pf.scenario().id,
                              "last_error": pf.weather.last_error})


@router.get("/scenarios")
def scenarios(request: Request, pf: Platform = Depends(platform)):
    return envelope(request, {"active": pf.scenario().id, "mode": pf.mode(),
                              "items": [s.model_dump() for s in SCENARIOS.values()]})


class ScenarioSelect(BaseModel):
    scenario_id: str = Field(pattern=r"^(REAL|LIVE|A|B|C|D|E|F)$")  # every id in SCENARIOS


@router.put("/scenario")
def set_scenario(request: Request, body: ScenarioSelect, p: Principal = Depends(get_principal),
                 pf: Platform = Depends(platform)):
    return envelope(request, pf.set_scenario(p, body.scenario_id))


@router.get("/locations")
def locations(request: Request, pf: Platform = Depends(platform)):
    return envelope(request, pf.locations())


class Position(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)


@router.put("/locations/{loc_id}/position")
def set_position(request: Request, body: Position, loc_id: str = Path(pattern=ID),
                 if_match: str | None = Header(default=None), p: Principal = Depends(get_principal),
                 pf: Platform = Depends(platform)):
    return envelope(request, pf.set_position(p, loc_id, body.lat, body.lon, _version(if_match)))


class StorageCapacity(BaseModel):
    storage_capacity_units: float | None = Field(default=None, gt=0, le=1_000_000)  # None clears it


@router.put("/locations/{loc_id}/storage-capacity")
def set_storage_capacity(request: Request, body: StorageCapacity, loc_id: str = Path(pattern=ID),
                         if_match: str | None = Header(default=None), p: Principal = Depends(get_principal),
                         pf: Platform = Depends(platform)):
    return envelope(request, pf.set_storage_capacity(p, loc_id, body.storage_capacity_units, _version(if_match)))


class StockCount(BaseModel):
    stock: int = Field(ge=0, le=100000)


@router.put("/locations/{loc_id}/stock-count")
def stock_count(request: Request, body: StockCount, loc_id: str = Path(pattern=ID),
                if_match: str | None = Header(default=None), p: Principal = Depends(get_principal),
                pf: Platform = Depends(platform)):
    return envelope(request, pf.record_stock_count(p, loc_id, body.stock, _version(if_match)))


@router.get("/assessments")
def assessments(request: Request, pf: Platform = Depends(platform)):
    w, a = pf.assessments()
    return envelope(request, {"weather_severity": w.severity, "tonight_min_c": w.tonight_min_c,
                              "scenario": pf.scenario().id, "items": a})


@router.get("/data-quality")
def data_quality(request: Request, pf: Platform = Depends(platform)):
    return envelope(request, pf.data_quality())


# ------------------------------------------------------------------ observations
@router.get("/observations")
def observations(request: Request, location_id: str | None = Query(default=None, pattern=ID),
                 limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0), pf: Platform = Depends(platform)):
    ids = {x.id for x in pf.locations()}  # current mode only
    items, meta = _page([o for o in pf.repo.list_observations(location_id) if o.location_id in ids], limit, offset)
    return envelope(request, items, **meta)


@router.post("/observations", status_code=201)
def submit_observation(request: Request, body: ObservationCreate, p: Principal = Depends(get_principal),
                       idempotency_key: str | None = Header(default=None), pf: Platform = Depends(platform)):
    res = pf.idempotent(idempotency_key, f"obs:{p.user_id}", body.model_dump(mode="json"),
                        lambda: pf.submit_observation(p, body).model_dump(mode="json"))
    return envelope(request, res)


@router.post("/observations/{obs_id}/verify")
def verify_observation(request: Request, obs_id: str, p: Principal = Depends(get_principal),
                       pf: Platform = Depends(platform)):
    return envelope(request, pf.verify_observation(p, obs_id))


# ------------------------------------------------------------------ settings
@router.get("/agent/status")
def agent_status(request: Request, fresh: bool = Query(default=False)):
    """Which model provider and model are active, and whether they are reachable right now."""
    from app.agents.providers import provider_status

    return envelope(request, provider_status(request.app.state.settings, fresh=fresh).as_dict())


@router.get("/agent/models")
def agent_models(request: Request, pf: Platform = Depends(platform)):
    """Model registry: licence, deployment state, availability, measured latency and evaluation, last use."""
    from app.agents.model_registry import registry

    return envelope(request, registry(request.app.state.settings, pf.repo.list_workflows(50)))


# ------------------------------------------------------------------ agent workflows
@router.post("/agent/workflows", status_code=202)
def start_workflow(request: Request, body: WorkflowRequest = Body(default_factory=WorkflowRequest),
                   p: Principal = Depends(get_principal)):
    """Start Supervisor -> Field Intelligence -> Optimiser -> Verifier. Coordinators only."""
    return envelope(request, request.app.state.workflows.start(p, body))


@router.get("/agent/workflows")
def list_workflows(request: Request, limit: int = Query(default=20, ge=1, le=50), pf: Platform = Depends(platform)):
    return envelope(request, pf.repo.list_workflows(limit))


@router.get("/agent/workflows/{wf_id}")
def get_workflow(request: Request, wf_id: str = Path(pattern=ID), pf: Platform = Depends(platform)):
    return envelope(request, {"workflow": pf.repo.get_workflow(wf_id), "events": pf.repo.list_agent_events(wf_id)})


@router.post("/agent/workflows/{wf_id}/cancel")
def cancel_workflow(request: Request, wf_id: str = Path(pattern=ID), p: Principal = Depends(get_principal)):
    return envelope(request, request.app.state.workflows.cancel(p, wf_id))


@router.post("/agent/workflows/{wf_id}/propose", status_code=201)
def propose_workflow(request: Request, wf_id: str = Path(pattern=ID), p: Principal = Depends(get_principal)):
    """Create a PROPOSED dispatch plan from a verified workflow. A coordinator still has to approve it."""
    return envelope(request, request.app.state.workflows.propose(p, wf_id))


@router.get("/settings")
def get_settings_route(request: Request, pf: Platform = Depends(platform)):
    return envelope(request, pf.repo.get_settings())


@router.put("/settings")
def put_settings(request: Request, body: OperationalSettings, p: Principal = Depends(get_principal),
                 pf: Platform = Depends(platform)):
    return envelope(request, pf.update_settings(p, body))


# ------------------------------------------------------------------ optimisation
@router.post("/optimizations", status_code=201)
def optimise(request: Request, body: OptimisationRequest = Body(default_factory=OptimisationRequest),
             p: Principal = Depends(get_principal), pf: Platform = Depends(platform)):
    return envelope(request, pf.optimise(p, body.approved_unverified_sources))


@router.post("/optimizations/robust", status_code=201)
def robust(request: Request, body: OptimisationRequest = Body(default_factory=OptimisationRequest),
           p: Principal = Depends(get_principal), pf: Platform = Depends(platform)):
    """Low/base/high demand: solve each, test every plan at every level, recommend the best worst case."""
    return envelope(request, pf.robust_plan(p, body.approved_unverified_sources))


@router.post("/optimizations/experiment", status_code=201)
def experiment(request: Request, seed: int = Query(20261218, ge=0, le=2**31 - 1),
               samples: int = Query(300, ge=50, le=1000), p: Principal = Depends(get_principal),
               pf: Platform = Depends(platform)):
    """Same inputs, five strategies, sampled demand/stock uncertainty, CVaR of unmet people, sensitivity sweeps."""
    return envelope(request, pf.experiment(p, seed, samples))


@router.get("/evaluations/demand")
def demand_evaluation(request: Request, max_lag_hours: float = Query(48.0, gt=0, le=168),
                      pf: Platform = Depends(platform)):
    """Stored demand estimates scored against headcounts reported after them (current mode only)."""
    return envelope(request, pf.demand_evaluation(max_lag_hours))


@router.get("/optimizations")
def runs(request: Request, limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0),
         pf: Platform = Depends(platform)):
    items, meta = _page([{"id": r.id, "created_at": r.created_at, "scenario_id": r.scenario_id, "solver": r.solver,
                          "solver_status": r.solver_status, "runtime_ms": r.runtime_ms, "metrics": r.optimised.metrics}
                         for r in pf.runs()], limit, offset)
    return envelope(request, items, **meta)


@router.get("/optimizations/{run_id}")
def run(request: Request, run_id: str, pf: Platform = Depends(platform)):
    return envelope(request, pf.repo.get_run(run_id))


# ------------------------------------------------------------------ dispatch
@router.post("/dispatches", status_code=201)
def create_dispatch(request: Request, body: DispatchCreate, p: Principal = Depends(get_principal),
                    pf: Platform = Depends(platform)):
    return envelope(request, pf.create_plan(p, body.run_id))


@router.get("/dispatches")
def dispatches(request: Request, limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0),
               pf: Platform = Depends(platform)):
    items, meta = _page(pf.plans(), limit, offset)
    return envelope(request, items, **meta)


@router.get("/dispatches/{plan_id}")
def dispatch(request: Request, plan_id: str, pf: Platform = Depends(platform)):
    return envelope(request, pf.repo.get_plan(plan_id))


@router.post("/dispatches/{plan_id}/{action}")
def dispatch_action(request: Request, plan_id: str, action: str,
                    body: ReviewAction = Body(default_factory=ReviewAction),
                    if_match: str | None = Header(default=None), idempotency_key: str | None = Header(default=None),
                    p: Principal = Depends(get_principal), pf: Platform = Depends(platform)):
    handlers = {"approve": lambda v: pf.approve(p, plan_id, v, body.note),
                "reject": lambda v: pf.reject(p, plan_id, v, body.note),
                "issue": lambda v: pf.issue(p, plan_id, v),
                "cancel": lambda v: pf.cancel(p, plan_id, v, body.note)}
    if action not in handlers:
        raise NotFoundError(f"unknown action {action}")
    v = _version(if_match)
    res = pf.idempotent(idempotency_key, f"dsp:{plan_id}:{action}", {"v": v, "note": body.note},
                        lambda: handlers[action](v).model_dump(mode="json"))
    return envelope(request, res)


@router.post("/dispatches/{plan_id}/lines/{line_id}/deliveries")
def confirm_delivery(request: Request, plan_id: str, line_id: str, body: DeliveryConfirm,
                     idempotency_key: str | None = Header(default=None), p: Principal = Depends(get_principal),
                     pf: Platform = Depends(platform)):
    res = pf.idempotent(idempotency_key, f"dlv:{plan_id}:{line_id}", body.model_dump(),
                        lambda: pf.confirm_delivery(p, plan_id, line_id, body).model_dump(mode="json"))
    return envelope(request, res)


# ------------------------------------------------------------------ audit & agent
@router.get("/audit-events")
def audit(request: Request, limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
          entity_id: str | None = Query(default=None, pattern=ID), p: Principal = Depends(get_principal),
          pf: Platform = Depends(platform)):
    p.require(Role.VIEWER, Role.FIELD, Role.COORDINATOR, action="view_audit")
    items, total = pf.repo.list_audit(limit, offset, entity_id)
    return envelope(request, items, pagination={"limit": limit, "offset": offset, "total": total,
                                                "hasNext": offset + limit < total})


@router.post("/explanations")
def explain(request: Request, body: ExplanationRequest, pf: Platform = Depends(platform)):
    w, a = pf.assessments()
    run = pf.repo.get_run(body.run_id) if body.run_id else next(iter(pf.runs()), None)
    return envelope(request, agent.explain(get_settings(), body.topic, body.question, w, a, run, body.location_id))


@router.post("/admin/reset")
def reset(request: Request, p: Principal = Depends(get_principal), pf: Platform = Depends(platform)):
    if not request.app.state.settings.allow_reset:
        raise ValidationFailed("restoring the pilot dataset is disabled in this environment")
    pf.reset_demo(p)
    return envelope(request, {"reset": True, "data": "SIMULATED pilot dataset restored"})
