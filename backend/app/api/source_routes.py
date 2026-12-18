"""External sources: health, refresh history, manual refresh, Delhi alerts and shelter occupancy."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Path, Query, Request

from app.api.deps import envelope, get_principal
from app.connectors import dusib, sachet
from app.connectors.service import SourceService, UnknownSource
from app.domain.models import Role
from app.services.platform import Principal
from app.services.repository import ConflictError, NotFoundError

router = APIRouter(prefix="/v1", dependencies=[Depends(get_principal)])
SID = r"^[a-z0-9-]{2,32}$"


def sources(request: Request) -> SourceService:
    return request.app.state.sources


def _known(svc: SourceService, source_id: str) -> None:
    if source_id not in svc.connectors:
        raise NotFoundError(f"source {source_id} not found")


@router.get("/sources")
def list_sources(request: Request, svc: SourceService = Depends(sources)):
    return envelope(request, svc.all_health())


@router.get("/sources/{source_id}/refreshes")
def source_refreshes(request: Request, source_id: str = Path(pattern=SID), limit: int = Query(default=20, ge=1, le=100),
                     svc: SourceService = Depends(sources)):
    _known(svc, source_id)
    return envelope(request, svc.history(source_id, limit))


@router.post("/sources/{source_id}/refresh")
def refresh_source(request: Request, source_id: str = Path(pattern=SID), p: Principal = Depends(get_principal),
                   svc: SourceService = Depends(sources)):
    """Refresh one source now. Coordinators and admins; every attempt is recorded and audited."""
    p.require(Role.COORDINATOR, action="refresh_source")
    _known(svc, source_id)
    try:
        rec = svc.refresh(source_id, "manual", actor=p.user_id)
    except UnknownSource as exc:
        raise NotFoundError(f"source {source_id} not found") from exc
    except RuntimeError as exc:
        raise ConflictError(str(exc)) from exc
    request.app.state.platform.audit(p, "source.refresh", "source", source_id, outcome=rec.outcome,
                                     items=rec.items, error=rec.error)
    return envelope(request, {"refresh": rec, "health": svc.health(source_id)})


@router.get("/alerts")
def delhi_alerts(request: Request, svc: SourceService = Depends(sources)):
    """Official SACHET alerts whose area or sender is Delhi. Provenance comes from the source health."""
    payload, health = svc.data("sachet")
    alerts = sachet.active_alerts(payload) if payload else []
    return envelope(request, {"alerts": alerts, "source": health,
                              "checked_feed_items": (payload or {}).get("feed_items"),
                              "unchecked_items": (payload or {}).get("unchecked_items")})


@router.get("/shelter-occupancy")
def shelter_occupancy(request: Request, svc: SourceService = Depends(sources)):
    """DUSIB published occupancy (people in shelters), when the connector is enabled. Never blanket stock."""
    payload, health = svc.data("dusib")
    if not payload:
        return envelope(request, {"shelters": [], "source": health, "report_updated_at": None})
    rows = []
    for s in payload["shelters"]:
        ln = dusib.latest_night(s)
        rows.append({"ns_code": s["ns_code"], "location": s["location"], "building_type": s["building_type"],
                     "capacity": s["capacity"], "latest_night": ln["night"] if ln else None,
                     "latest_night_date": ln["date"] if ln else None,
                     "reported_at": ln["night_reported_at"] if ln else None})
    return envelope(request, {"shelters": rows, "source": health, "report_updated_at": payload["report_updated_at"],
                              "dates": payload["dates"]})


@router.get("/cloud/operations")
def cloud_operations(request: Request, p: Principal = Depends(get_principal)):
    """Recent S3/SNS calls and EventBridge-triggered runs, with where they went (LocalStack or AWS)."""
    p.require(Role.COORDINATOR, action="view_operations")  # names buckets and topics: not for every viewer
    cloud, consumer = request.app.state.cloud, request.app.state.events_consumer
    return envelope(request, {
        "environment": cloud.environment, "endpoint": cloud.endpoint or "aws", "bucket": cloud.bucket,
        "topic": cloud.topic, "operations": list(cloud.records)[:50],
        "eventbridge": None if consumer is None else {"rule": consumer.rule_name, "queue": consumer.queue_url,
                                                      "runs": list(consumer.runs)[:20]}})


@router.get("/ops/metrics")
def ops_metrics(request: Request, p: Principal = Depends(get_principal)):
    """This instance's request rate, errors and latency per route, sign-in refusals, source health, agent runs."""
    p.require(Role.COORDINATOR, action="view_operations")
    app = request.app
    wfs = app.state.platform.repo.list_workflows(100)
    by_status: dict[str, int] = {}
    for w in wfs:
        by_status[w.status] = by_status.get(w.status, 0) + 1
    limiter = app.state.auth.limiter
    return envelope(request, {
        **app.state.metrics.snapshot(),
        "scope": "this API instance since it started; CloudWatch covers all instances in AWS",
        "sign_in_limiter": {"kind": type(limiter).__name__, "shared": type(limiter).__name__ == "DynamoLimiter",
                            "degraded": bool(getattr(limiter, "degraded", False))},
        "sources": [{"id": h["id"], "status": h["status"], "consecutive_failures": h.get("consecutive_failures"),
                     "fetched_at": h["fetched_at"]} for h in app.state.sources.all_health()],
        "agent_workflows_last_100": by_status,
    })
