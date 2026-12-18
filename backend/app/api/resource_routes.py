"""Multi-resource API: catalogue, inventory, movements, issues, daily requirements, multi-resource optimisation,
multi-resource dispatch proposals and reconciliation. Approve/dispatch/cancel/confirm use the existing dispatch routes."""
from __future__ import annotations

from fastapi import APIRouter, Body, Depends, Header, Path, Query, Request

from app.api.deps import envelope, get_principal
from app.api.routes import platform
from app.domain.models import DispatchCreate
from app.domain.resources import IssueCreate, MultiOptimisationRequest, ReconcileAction, ResourceStockCount
from app.engines import resources as engine
from app.services.platform import Platform, Principal
from app.services.repository import NotFoundError

router = APIRouter(prefix="/v1", dependencies=[Depends(get_principal)])
ID = r"^[A-Za-z0-9_-]{1,64}$"


@router.get("/resources")
def resource_catalogue(request: Request):
    """The eight resource categories with their policies, load units and weather rules (planning assumptions)."""
    return envelope(request, engine.catalogue())


@router.get("/resource-requirements")
def resource_requirements(request: Request, resource: list[str] | None = Query(default=None),
                          pf: Platform = Depends(platform)):
    if resource:
        bad = [r for r in resource if r not in engine.CATALOGUE_BY_ID]
        if bad:
            raise NotFoundError(f"unknown resources {bad}")
    return envelope(request, pf.resources.requirements_view(resource))


@router.get("/resource-overview")
def resource_overview(request: Request, pf: Platform = Depends(platform)):
    return envelope(request, pf.resources.overview())


@router.get("/inventory")
def inventory(request: Request, location_id: str | None = Query(default=None, pattern=ID),
              resource_id: str | None = Query(default=None, pattern=ID), pf: Platform = Depends(platform)):
    return envelope(request, pf.resources.inventory(location_id, resource_id))


@router.put("/inventory/{loc_id}/count")
def inventory_count(request: Request, body: ResourceStockCount, loc_id: str = Path(pattern=ID),
                    p: Principal = Depends(get_principal), pf: Platform = Depends(platform)):
    return envelope(request, pf.resources.record_count(p, loc_id, body))


@router.get("/inventory/movements")
def movements(request: Request, limit: int = Query(100, ge=1, le=500),
              location_id: str | None = Query(default=None, pattern=ID),
              plan_id: str | None = Query(default=None, pattern=ID), pf: Platform = Depends(platform)):
    return envelope(request, pf.resources.movements(limit, location_id, plan_id))


@router.get("/issues")
def issues(request: Request, pf: Platform = Depends(platform)):
    return envelope(request, pf.resources._issues()[:500])


@router.post("/issues", status_code=201)
def record_issue(request: Request, body: IssueCreate, idempotency_key: str | None = Header(default=None),
                 p: Principal = Depends(get_principal), pf: Platform = Depends(platform)):
    res = pf.idempotent(idempotency_key, "issue", body.model_dump(),
                        lambda: pf.resources.record_issue(p, body).model_dump(mode="json"))
    return envelope(request, res)


@router.post("/optimizations/multi", status_code=201)
def optimise_multi(request: Request, body: MultiOptimisationRequest = Body(default_factory=MultiOptimisationRequest),
                   p: Principal = Depends(get_principal), pf: Platform = Depends(platform)):
    """x[source, destination, resource] MILP with staged objectives, plus nearest and proportional baselines."""
    return envelope(request, pf.resources.optimise(p, body))


@router.get("/optimizations/multi")
def multi_runs(request: Request, limit: int = Query(20, ge=1, le=100), pf: Platform = Depends(platform)):
    return envelope(request, [{"id": r.id, "created_at": r.created_at, "scenario_id": r.scenario_id,
                               "solver_status": r.solver_status, "resources": r.resources,
                               "demand_level": r.demand_level, "by_resource": r.optimised.by_resource}
                              for r in pf.resources.runs()[:limit]])


@router.get("/optimizations/multi/{run_id}")
def multi_run(request: Request, run_id: str = Path(pattern=ID), pf: Platform = Depends(platform)):
    return envelope(request, pf.repo.get_multi_run(run_id))


@router.post("/dispatches/multi", status_code=201)
def create_multi_dispatch(request: Request, body: DispatchCreate, p: Principal = Depends(get_principal),
                          pf: Platform = Depends(platform)):
    return envelope(request, pf.resources.create_plan(p, body.run_id))


@router.post("/dispatches/{plan_id}/lines/{line_id}/reconcile")
def reconcile(request: Request, body: ReconcileAction, plan_id: str = Path(pattern=ID),
              line_id: str = Path(pattern=ID), idempotency_key: str | None = Header(default=None),
              p: Principal = Depends(get_principal), pf: Platform = Depends(platform)):
    res = pf.idempotent(idempotency_key, f"rec:{plan_id}:{line_id}", body.model_dump(),
                        lambda: pf.resources.reconcile(p, plan_id, line_id, body).model_dump(mode="json"))
    return envelope(request, res)
