"""Multi-resource service: ledger migration, requirements, inventory, issues, multi-resource optimisation and the
ledger dispatch lifecycle.

Inventory lifecycle for multi-resource (``ledger=True``) plans:
    PROPOSED    no stock change
    APPROVED    source stock reserved (reserved += q); version-checked, atomic with the plan
    DISPATCHED  reserved −= q and on_hand −= q at the source; the quantity is now in transit on the line
    CONFIRMED   destination on_hand += received_good + received_damaged, quarantined += received_damaged
    SHORT/FAILED  the missing quantity stays open until a coordinator reconciles it as RETURNED (back to the
                source) or LOST. Nothing is restored silently.
Every change writes an immutable StockMovement in the same transaction. Only a signed-in human with the right role can
call these methods; agents have read-only tools.
"""
from __future__ import annotations

import logging
import uuid
from collections import defaultdict
from datetime import datetime, timezone

from app.domain.models import (
    DispatchLine, DispatchPlan, DispatchStatus, Location, LocationKind, OperationalSettings, Provenance, Role,
)
from app.domain.resources import (
    DeliveryReceipt, IssueCreate, IssueRecord, MultiOptimisationRequest, MultiOptimisationRun, ReconcileAction,
    ResourceClass, ResourceStockCount, StockMovement, StockRecord, stock_id,
)
from app.engines import multi_allocation
from app.engines import resources as engine
from app.engines.assessment import classify_provenance
from app.services.repository import LEDGER_TX_LIMIT, ConflictError, NotFoundError

log = logging.getLogger("warmthgrid.resources")
OPEN_LINE = ("IN_TRANSIT",)


def _vf(msg: str):
    from app.services.platform import ValidationFailed  # local import: platform imports this module

    return ValidationFailed(msg)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10].upper()}"


def open_quantity(ln: DispatchLine) -> int:
    """Items that left the source but are neither received nor reconciled."""
    if ln.status == "IN_TRANSIT":
        return ln.quantity
    if ln.status in ("SHORT", "FAILED"):
        got = (ln.delivered_quantity or 0) + (ln.received_damaged or 0)
        return ln.quantity - got - sum(r["quantity"] for r in ln.reconciled)
    return 0


def _line_closed(ln: DispatchLine) -> bool:
    return ln.status in ("DELIVERED", "CANCELLED") or (ln.status in ("SHORT", "FAILED") and open_quantity(ln) == 0)


class ResourceService:
    def __init__(self, platform):
        self.pf = platform

    @property
    def repo(self):
        return self.pf.repo

    # ------------------------------------------------------------------ migration
    def ensure_ledger(self) -> dict:
        """Idempotent and additive. (1) Every shelter/depot without a blanket record gets one copied from its
        ``Location.stock`` (same count, verification and count time). (2) If no simulated non-blanket stock exists,
        the simulated pilot stock for the other seven resources is added. Never deletes or overwrites."""
        from app.data.seed import build_resource_seed

        existing = {r.id: r for r in self.repo.list_stock()}
        now = _now()
        pairs: list[tuple[StockRecord, StockMovement | None]] = []
        locs = self.repo.list_locations()
        for loc in locs:
            if loc.kind == LocationKind.STREET:
                continue  # street "stock" is blankets observed in people's hands, not managed inventory
            sid = stock_id(loc.id, "blankets")
            if sid in existing:
                continue
            rec = StockRecord(id=sid, location_id=loc.id, resource_id="blankets", on_hand=loc.stock,
                              verified=loc.stock_verified, counted_at=loc.stock_counted_at,
                              source=f"migrated from Location.stock ({'simulated' if loc.simulated else 'real'})",
                              simulated=loc.simulated)
            pairs.append((rec, StockMovement(
                id=f"MOV-MIGRATE-{loc.id}-blankets-{now:%Y%m%d%H%M%S%f}", at=now, kind="MIGRATED",
                location_id=loc.id, resource_id="blankets", quantity=loc.stock, on_hand_after=loc.stock,
                actor="system:migration", simulated=loc.simulated,
                note="Legacy blanket stock copied into the multi-resource ledger")))
        migrated = len(pairs)
        new_issues: list[IssueRecord] = []
        if not any(r.simulated and r.resource_id != "blankets" for r in existing.values()):
            recs, issues = build_resource_seed([x for x in locs if x.simulated], now)
            pairs += [(r, None) for r in recs if r.id not in existing]
            ids = {x.id for x in self.repo.list_issues()}
            new_issues = [x for x in issues if x.id not in ids]
        seeded = len(pairs) - migrated
        for k in range(0, max(len(pairs), 1), 40):  # keep each transaction under the DynamoDB 100-item limit
            chunk = pairs[k:k + 40]
            if chunk or (k == 0 and new_issues):
                self.repo.commit_ledger([(r, None) for r, _ in chunk], [m for _, m in chunk if m is not None],
                                        new_issues if k == 0 else None)
        moves = [m for _, m in pairs if m is not None]
        res = {"blanket_records_migrated": len(moves), "simulated_records_seeded": seeded}
        if moves or seeded:
            log.info("ledger migration", extra=res)
        return res

    def reset_simulated(self) -> None:
        from app.data.seed import build_resource_seed

        locs = [x for x in self.repo.list_locations() if x.simulated]
        recs, issues = build_resource_seed(locs)
        self.repo.replace_stock(recs, issues, simulated=True)
        self.ensure_ledger()

    # ------------------------------------------------------------------ reading
    def _mode_ids(self) -> set[str]:
        return {x.id for x in self.pf.locations()}

    def stock(self) -> list[StockRecord]:
        ids = self._mode_ids()
        return [r for r in self.repo.list_stock() if r.location_id in ids]

    def ledger_plans(self) -> list[DispatchPlan]:
        return [p for p in self.pf.plans() if p.ledger]

    def _legacy_blanket_reserved(self) -> dict[str, int]:
        return self.pf._reserved()  # legacy plans hold blankets at the source until delivery

    def _ledger_blanket_reserved(self) -> dict[str, int]:
        return {r.location_id: r.reserved for r in self.repo.list_stock() if r.resource_id == "blankets"}

    def _inbound(self) -> dict[tuple[str, str], int]:
        inb: dict[tuple[str, str], int] = defaultdict(int)
        for p in self.pf.plans():
            for ln in p.lines:
                if ln.status == "IN_TRANSIT":
                    inb[(ln.destination_id, ln.resource_id)] += ln.quantity
        return inb

    def _free_storage(self) -> dict[str, float]:
        """Free storage (load units) at each site whose storage capacity was entered: capacity minus everything on
        hand, confirmed incoming and in transit to it, across all resources. Sites without a capacity are absent."""
        caps = {x.id: x.storage_capacity_units for x in self.repo.list_locations() if x.storage_capacity_units}
        if not caps:
            return {}
        used: dict[str, float] = defaultdict(float)
        for r in self.stock():
            if r.location_id in caps:
                used[r.location_id] += engine.CATALOGUE_BY_ID[r.resource_id].load_units * (
                    r.on_hand + r.incoming_confirmed)
        for (loc, rid), q in self._inbound().items():
            if loc in caps:
                used[loc] += engine.CATALOGUE_BY_ID[rid].load_units * q
        return {loc: max(0.0, cap - used[loc]) for loc, cap in caps.items()}

    def _planning_stock(self) -> list[StockRecord]:
        """Ledger stock with legacy blanket reservations added, so neither pipeline can promise the same blanket."""
        legacy = self._legacy_blanket_reserved()
        out = []
        for r in self.stock():
            extra = legacy.get(r.location_id, 0) if r.resource_id == "blankets" else 0
            if extra:
                r = r.model_copy(update={"reserved": min(r.on_hand - r.quarantined, r.reserved + extra)})
            out.append(r)
        return out

    def requirements(self, resources: list[str] | None = None, settings: OperationalSettings | None = None,
                     approved_unverified: list[str] | None = None, bands: bool = True):
        s = settings or self.repo.get_settings()
        w, a = self.pf.assessments(s)
        sc, now = self.pf.scenario(), _now()
        stock, issues, inb = self._planning_stock(), self._issues(), self._inbound()

        def at(m: float):
            return engine.requirements(a, stock, issues, inb, w, s, now, sc, resources, m, approved_unverified)

        base = at(1.0)
        if bands:
            base = engine.with_bands(base, at(s.demand_low), at(s.demand_high))
        return w, a, base

    def _issues(self) -> list[IssueRecord]:
        ids = self._mode_ids()
        return [x for x in self.repo.list_issues() if x.location_id in ids]

    def requirements_view(self, resources: list[str] | None = None) -> dict:
        w, _, reqs = self.requirements(resources)
        return {"planning_date": _now().date().isoformat(), "weather": engine.weather_inputs(w),
                "settings": {k: getattr(self.repo.get_settings(), k) for k in (
                    "issue_window_days", "critical_shortage_ratio", "shelter_reserve_pct", "demand_low",
                    "demand_high", "incoming_horizon_hours")},
                "label": engine.PLANNING_ASSUMPTION, "requirements": reqs,
                "sites": engine.site_summaries(reqs), "simulated": not self.pf.scenario().real_data}

    def inventory(self, location_id: str | None = None, resource_id: str | None = None) -> list[dict]:
        s, now = self.repo.get_settings(), _now()
        names = {x.id: x.name for x in self.pf.locations()}
        legacy = self._legacy_blanket_reserved()
        inb = self._inbound()
        out = []
        for r in sorted(self.stock(), key=lambda r: (r.location_id, r.resource_id, r.size)):
            if (location_id and r.location_id != location_id) or (resource_id and r.resource_id != resource_id):
                continue
            age = None if r.counted_at is None else round((now - r.counted_at).total_seconds() / 3600, 1)
            prov = classify_provenance(r.verified, age, s)
            lres = legacy.get(r.location_id, 0) if r.resource_id == "blankets" else 0
            out.append({**r.model_dump(mode="json"), "location_name": names.get(r.location_id, r.location_id),
                        "usable": max(0, r.usable - lres), "legacy_reserved": lres,
                        "in_transit_inbound": inb.get((r.location_id, r.resource_id), 0),
                        "provenance": prov.value, "age_hours": age,
                        "available_for_allocation": prov == Provenance.VERIFIED})
        return out

    def movements(self, limit: int = 200, location_id: str | None = None, plan_id: str | None = None) -> list:
        ids = self._mode_ids()
        out = [m for m in self.repo.list_movements(2000) if m.location_id in ids
               and (location_id is None or m.location_id == location_id) and (plan_id is None or m.plan_id == plan_id)]
        return out[:limit]

    def overview(self) -> dict:
        _, _, reqs = self.requirements(bands=False)
        per: dict[str, dict] = {}
        for r in engine.CATALOGUE:
            rs = [q for q in reqs if q.resource_id == r.id]
            per[r.id] = {"resource_id": r.id, "name": r.name, "class": r.resource_class.value,
                         "usable_stock": sum(q.usable or 0 for q in rs if q.kind != "street"),
                         "requirement": sum(q.remaining_requirement or 0 for q in rs if q.kind != "depot"),
                         "net_shortage": sum(q.net_shortage or 0 for q in rs if q.state != "UNKNOWN"),
                         "eligible_surplus": sum(q.surplus for q in rs if q.surplus_eligible),
                         "blocked_surplus": sum(q.surplus for q in rs if q.surplus and not q.surplus_eligible),
                         "critical_sites": sum(q.state == "CRITICAL_SHORTAGE" for q in rs),
                         "unknown_or_stale_sites": sum(q.state in ("UNKNOWN", "STALE") for q in rs),
                         "pending": 0, "approved": 0, "in_transit": 0, "received": 0, "damaged": 0, "open": 0}
        discrepancies = 0
        for p in self.ledger_plans():
            for ln in p.lines:
                x = per.get(ln.resource_id)
                if x is None:
                    continue
                if p.status == DispatchStatus.PROPOSED:
                    x["pending"] += ln.quantity
                elif p.status == DispatchStatus.APPROVED and ln.status == "PENDING":
                    x["approved"] += ln.quantity
                if ln.status == "IN_TRANSIT":
                    x["in_transit"] += ln.quantity
                x["received"] += ln.delivered_quantity or 0
                x["damaged"] += ln.received_damaged or 0
                x["open"] += open_quantity(ln) if ln.status in ("SHORT", "FAILED") else 0
                discrepancies += ln.discrepancy is not None
        sites = engine.site_summaries(reqs)
        return {"resources": list(per.values()), "discrepancies": discrepancies,
                "sites_by_state": {st: sum(x.state == st for x in sites) for st in engine.STATE_RANK},
                "label": engine.PLANNING_ASSUMPTION, "simulated": not self.pf.scenario().real_data}

    # ------------------------------------------------------------------ counts and issues
    def record_count(self, p, loc_id: str, body: ResourceStockCount):
        p.require(Role.COORDINATOR, action="record_stock_count")
        loc = self.pf.location(loc_id)
        if loc.kind == LocationKind.STREET:
            raise _vf("Street sites have no managed stock")
        res = engine.CATALOGUE_BY_ID.get(body.resource_id)
        if res is None:
            raise NotFoundError(f"unknown resource {body.resource_id}")
        if body.size != "ALL" and body.size not in res.sizes:
            raise _vf(f"size {body.size} is not defined for {res.id}")
        if body.quarantined > body.on_hand:
            raise _vf("quarantined cannot exceed on_hand")
        sid = stock_id(loc_id, body.resource_id, body.size)
        cur = next((r for r in self.repo.list_stock() if r.id == sid), None)
        if cur is not None and body.version != cur.version:
            raise ConflictError(f"stock record is at version {cur.version}, you sent {body.version}; reload")
        reserved = cur.reserved if cur else 0
        held = reserved + (self._legacy_blanket_reserved().get(loc_id, 0) if body.resource_id == "blankets" else 0)
        if body.on_hand - body.quarantined < held:
            raise ConflictError(f"{held} items are reserved for approved dispatches; a count of "
                                f"{body.on_hand - body.quarantined} usable cannot cover them — cancel or re-plan first")
        if body.on_hand - body.quarantined < reserved:
            raise ConflictError(f"{reserved} items are reserved for approved dispatches; a count of "
                                f"{body.on_hand - body.quarantined} usable cannot cover them — cancel or re-plan first")
        base = cur or StockRecord(id=sid, location_id=loc_id, resource_id=body.resource_id, size=body.size,
                                  on_hand=0, simulated=loc.simulated, source="coordinator count")
        new = base.model_copy(update={"on_hand": body.on_hand, "quarantined": body.quarantined, "verified": True,
                                      "counted_at": _now(), "source": f"count by {p.user_id}"})
        StockRecord.model_validate(new.model_dump())
        mv = StockMovement(id=_id("MOV"), at=_now(), kind="COUNT", location_id=loc_id, resource_id=body.resource_id,
                           size=body.size, quantity=body.on_hand, on_hand_after=body.on_hand,
                           reserved_after=reserved, quarantined_after=body.quarantined, actor=p.user_id,
                           simulated=loc.simulated, note=f"before: {cur.on_hand if cur else 'none'}")
        locs = []
        if body.resource_id == "blankets" and body.size == "ALL":
            locs = [(loc.model_copy(update={"stock": body.on_hand - body.quarantined, "stock_verified": True,
                                            "stock_counted_at": new.counted_at}), loc.version)]
        self.repo.commit_ledger([(new, cur.version if cur else None)], [mv], locations=locs)
        self.pf.audit(p, "inventory.counted", "stock", sid, resource=body.resource_id, size=body.size,
                      before=cur.on_hand if cur else None, after=body.on_hand, quarantined=body.quarantined)
        return next(r for r in self.repo.list_stock() if r.id == sid)

    def record_issue(self, p, body: IssueCreate) -> IssueRecord:
        p.require(Role.FIELD, Role.COORDINATOR, action="record_issue")
        loc = self.pf.location(body.location_id)
        res = engine.CATALOGUE_BY_ID.get(body.resource_id)
        if res is None:
            raise NotFoundError(f"unknown resource {body.resource_id}")
        if res.resource_class != ResourceClass.ISSUED:
            raise _vf(f"{res.name} are held at the site (REUSABLE), not issued to people")
        if loc.kind == LocationKind.DEPOT:
            raise _vf("Collection points do not issue items to people")
        rec = IssueRecord(id=_id("ISS"), location_id=loc.id, resource_id=res.id, size=body.size,
                          quantity=body.quantity, issued_at=_now(), recorded_by=p.user_id, simulated=loc.simulated)
        stocks, moves = [], []
        if loc.kind == LocationKind.SHELTER:
            sid = stock_id(loc.id, res.id, body.size)
            cur = next((r for r in self.repo.list_stock() if r.id == sid), None)
            if cur is None or cur.usable < body.quantity:
                raise ConflictError(f"{loc.name} has {cur.usable if cur else 'no recorded'} usable {res.name.lower()} "
                                    f"(size {body.size}); record a count first")
            new = cur.model_copy(update={"on_hand": cur.on_hand - body.quantity})
            stocks.append((new, cur.version))
            moves.append(StockMovement(id=_id("MOV"), at=_now(), kind="ISSUE", location_id=loc.id,
                                       resource_id=res.id, size=body.size, quantity=body.quantity,
                                       on_hand_after=new.on_hand, actor=p.user_id, simulated=loc.simulated))
        self.repo.commit_ledger(stocks, moves, [rec])
        self.pf.audit(p, "inventory.issued", "issue", rec.id, location_id=loc.id, resource=res.id,
                      quantity=body.quantity, size=body.size)
        return rec

    # ------------------------------------------------------------------ optimisation
    def optimise(self, p, body: MultiOptimisationRequest) -> MultiOptimisationRun:
        p.require(Role.COORDINATOR, action="run_optimisation")
        resources = list(dict.fromkeys(body.resources or [r.id for r in engine.CATALOGUE if r.active]))
        unknown = [r for r in resources if r not in engine.CATALOGUE_BY_ID]
        if unknown:
            raise _vf(f"unknown resources: {unknown}")
        s = self.repo.get_settings()
        if body.approved_unverified_sources:
            s = s.model_copy(update={"approved_unverified_sources": sorted(
                set(s.approved_unverified_sources) | set(body.approved_unverified_sources))})
        mult = {"low": s.demand_low, "base": 1.0, "high": s.demand_high}[body.demand_level]
        w, a = self.pf.assessments(s)
        sc, now = self.pf.scenario(), _now()
        reqs = engine.requirements(a, self._planning_stock(), self._issues(), self._inbound(), w, s, now, sc,
                                   resources, mult)
        coords = {x.location_id: (x.lat, x.lon) for x in a}
        sev = {x.location_id: x.severity_weight for x in a}
        r = multi_allocation.run_all(reqs, coords, sev, s, resources, self._free_storage())
        run = MultiOptimisationRun(id=_id("MRUN"), created_at=now, created_by=p.user_id, scenario_id=sc.id,
                                   planning_date=now.date().isoformat(), resources=resources,
                                   demand_level=body.demand_level, simulated=not sc.real_data, **r)
        self.repo.put_multi_run(run)
        self.pf.audit(p, "optimisation.multi_resource", "run", run.id, status=run.solver_status,
                      fallback=run.fallback_used, resources=resources, digest=run.inputs_digest,
                      fairness_relaxed=len(run.fairness_relaxed), demand_level=body.demand_level)
        return run

    def runs(self) -> list[MultiOptimisationRun]:
        real = self.pf.scenario().real_data
        return [r for r in self.repo.list_multi_runs() if r.simulated != real]

    def confirmations(self) -> dict[tuple[str, str], int]:
        out: dict[tuple[str, str], int] = defaultdict(int)
        for p in self.ledger_plans():
            evs, _ = self.repo.list_audit(500, 0, p.id)
            for e in evs:
                if e.action == "delivery.confirmed":
                    out[(p.id, e.detail.get("line_id"))] += 1
        return out

    def verification(self, run: MultiOptimisationRun | None):
        """Deterministic multi-resource checks (shared with the Verifier agent)."""
        from app.agents import verifier as V

        resources = run.resources if run else None
        s = self.repo.get_settings()
        _, _, reqs = self.requirements(resources, bands=False)
        if run and run.demand_level != "base":  # compare against the demand level the run solved for
            w, a = self.pf.assessments(s)
            mult = {"low": s.demand_low, "high": s.demand_high}[run.demand_level]
            reqs = engine.requirements(a, self._planning_stock(), self._issues(), self._inbound(), w, s, _now(),
                                       self.pf.scenario(), resources, mult)
        ids = self._mode_ids()
        stock = [r for r in self.repo.list_stock() if r.location_id in ids]
        return V.resource_checks(run, reqs, stock, self.pf.plans(), self.confirmations(), self.pf.scenario().id)

    # ------------------------------------------------------------------ dispatch lifecycle (ledger plans)
    def create_plan(self, p, run_id: str) -> DispatchPlan:
        p.require(Role.COORDINATOR, action="propose_dispatch")
        run = self.repo.get_multi_run(run_id)
        if run.simulated == self.pf.scenario().real_data:
            raise _vf(f"run {run_id} belongs to {'DEMO' if run.simulated else 'LIVE'} data")
        rejected = [w.id for w in self.repo.list_workflows(50) if w.run_id == run_id and w.status == "rejected"]
        if rejected:
            raise _vf(f"the Verifier rejected this plan in workflow {rejected[0]}")
        for other in self.repo.list_plans():
            if other.run_id == run_id and other.status in {DispatchStatus.PROPOSED, DispatchStatus.APPROVED,
                                                           DispatchStatus.DISPATCHED,
                                                           DispatchStatus.PARTIALLY_DELIVERED}:
                raise ConflictError(f"run {run_id} already has active plan {other.id} (duplicate dispatch protection)")
        if not run.optimised.lines:
            raise _vf("optimisation produced no movements — nothing to dispatch")
        failed = [c for c in self.verification(run) if not c.passed and c.severity == "error"]
        if failed:
            raise _vf("deterministic checks failed — re-run the optimiser: "
                      + "; ".join(f"{c.id}: {c.detail}" for c in failed)[:600])
        src = {(ln.source_id, ln.resource_id) for ln in run.optimised.lines}
        dispatch_items = 2 * len(src) + 1 + len({sid for sid, rid in src if rid == "blankets"})
        if dispatch_items > LEDGER_TX_LIMIT:  # approval and dispatch each commit as one transaction
            raise _vf(f"this plan draws on {len(src)} source stock records; dispatching it would need {dispatch_items} "
                      f"ledger writes in one transaction (limit {LEDGER_TX_LIMIT}). Re-run the optimiser for fewer "
                      "resources at a time.")
        names = {x.id: x.name for x in self.repo.list_locations()}
        lines = [DispatchLine(id=f"L{k + 1:02d}", source_id=ln.source_id,
                              source_name=names.get(ln.source_id, ln.source_id), destination_id=ln.destination_id,
                              destination_name=names.get(ln.destination_id, ln.destination_id),
                              quantity=ln.quantity, distance_km=ln.distance_km, resource_id=ln.resource_id,
                              load_units=ln.load_units)
                 for k, ln in enumerate(sorted(run.optimised.lines,
                                               key=lambda x: (x.source_id, x.destination_id, x.resource_id)))]
        per_r = ", ".join(f"{m.fulfilled} {m.resource_id}" for m in run.optimised.by_resource if m.fulfilled)
        plan = DispatchPlan(id=_id("DSP"), run_id=run.id, scenario_id=run.scenario_id, simulated=run.simulated,
                            status=DispatchStatus.PROPOSED, created_at=_now(), created_by=p.user_id, lines=lines,
                            ledger=True, summary=f"Multi-resource: {per_r} over {run.optimised.routes} routes "
                                                 f"({run.solver_status}).")
        plan = self.repo.put_plan(plan, None)
        self.pf.audit(p, "dispatch.proposed", "dispatch", plan.id, run_id=run.id, lines=len(lines), ledger=True)
        return plan

    def _records(self) -> dict[str, StockRecord]:
        return {r.id: r for r in self.repo.list_stock()}

    def _mirror(self, loc_updates: dict[str, int], recs: dict[str, StockRecord]) -> list[tuple[Location, int]]:
        """Keep the legacy blanket field equal to ledger usable-condition blankets (on_hand − quarantined)."""
        out = []
        for lid in loc_updates:
            loc = self.repo.get_location(lid)
            r = recs.get(stock_id(lid, "blankets"))
            if r is not None and loc.kind != LocationKind.STREET:
                out.append((loc.model_copy(update={"stock": r.on_hand - r.quarantined}), loc.version))
        return out

    def approve(self, p, plan: DispatchPlan, version: int, note: str | None) -> DispatchPlan:
        if plan.version != version:
            raise ConflictError(f"plan is at version {plan.version}, you sent {version}; reload and retry")
        if plan.status != DispatchStatus.PROPOSED:
            raise ConflictError(f"cannot approve a plan in status {plan.status.value}")
        s, now = self.repo.get_settings(), _now()
        recs = self._records()
        legacy = self._legacy_blanket_reserved()
        need: dict[str, int] = defaultdict(int)
        for ln in plan.lines:
            need[stock_id(ln.source_id, ln.resource_id)] += ln.quantity
        problems, updates, moves = [], [], []
        for sid, q in sorted(need.items()):
            r = recs.get(sid)
            if r is None:
                problems.append(f"{sid}: no stock record")
                continue
            age = None if r.counted_at is None else (now - r.counted_at).total_seconds() / 3600
            prov = classify_provenance(r.verified, age, s)
            if prov in (Provenance.STALE, Provenance.UNKNOWN) or (
                    prov != Provenance.VERIFIED and r.location_id not in s.approved_unverified_sources):
                problems.append(f"{sid}: stock is {prov.value} — recount before approving")
                continue
            avail = r.usable - (legacy.get(r.location_id, 0) if r.resource_id == "blankets" else 0)
            if avail < q:
                problems.append(f"{sid}: needs {q}, available {avail}")
                continue
            new = r.model_copy(update={"reserved": r.reserved + q})
            updates.append((new, r.version))
            moves.append(StockMovement(id=_id("MOV"), at=now, kind="RESERVE", location_id=r.location_id,
                                       resource_id=r.resource_id, quantity=q, on_hand_after=new.on_hand,
                                       reserved_after=new.reserved, plan_id=plan.id, actor=p.user_id,
                                       simulated=plan.simulated))
        if problems:
            raise ConflictError("stock changed since optimisation — re-run the optimiser. " + "; ".join(problems))
        new_plan = plan.model_copy(update={"status": DispatchStatus.APPROVED, "reviewed_by": p.user_id,
                                           "reviewed_at": now, "review_note": note})
        self.repo.commit_ledger(updates, moves, plan=(new_plan, version))
        self.pf.audit(p, "dispatch.approved", "dispatch", plan.id, from_status="PROPOSED", to="APPROVED", note=note,
                      reserved={k: v for k, v in need.items()}, ledger=True)
        return self.repo.get_plan(plan.id)

    def _release(self, p, plan: DispatchPlan, recs: dict, now: datetime, reason: str):
        updates, moves = [], []
        need: dict[str, int] = defaultdict(int)
        for ln in plan.lines:
            if ln.status == "PENDING":
                need[stock_id(ln.source_id, ln.resource_id)] += ln.quantity
        for sid, q in need.items():
            r = recs[sid]
            new = r.model_copy(update={"reserved": max(0, r.reserved - q)})
            updates.append((new, r.version))
            moves.append(StockMovement(id=_id("MOV"), at=now, kind="RELEASE", location_id=r.location_id,
                                       resource_id=r.resource_id, quantity=q, reserved_after=new.reserved,
                                       on_hand_after=new.on_hand, plan_id=plan.id, actor=p.user_id, note=reason,
                                       simulated=plan.simulated))
        return updates, moves

    def issue(self, p, plan: DispatchPlan, version: int) -> DispatchPlan:
        if plan.version != version:
            raise ConflictError(f"plan is at version {plan.version}, you sent {version}; reload and retry")
        if plan.status != DispatchStatus.APPROVED:
            raise ConflictError(f"cannot dispatch a plan in status {plan.status.value}")
        now = _now()
        recs = self._records()
        if self.pf._approval_expired(plan):
            self.pf.audit(p, "dispatch.approval_expired", "dispatch", plan.id,
                          reviewed_at=plan.reviewed_at.isoformat())
            raise ConflictError("the approval has lapsed; cancel this plan (reservations are released) and re-plan")
        work = dict(recs)
        by_record: dict[str, list] = defaultdict(list)
        for ln in plan.lines:
            by_record[stock_id(ln.source_id, ln.resource_id)].append(ln)
        moves = []
        # One DISPATCH_OUT per source stock record (listing its lines), not one per line: an eight-resource plan
        # has 100+ lines, and the whole dispatch must commit in one DynamoDB transaction (at most 100 items).
        for sid, lns in sorted(by_record.items()):
            r, q = work[sid], sum(ln.quantity for ln in lns)
            if r.reserved < q or r.on_hand - r.quarantined < q:
                raise ConflictError(f"{sid}: reservation missing or stock below the dispatched quantity")
            work[sid] = r.model_copy(update={"reserved": r.reserved - q, "on_hand": r.on_hand - q})
            moves.append(StockMovement(id=_id("MOV"), at=now, kind="DISPATCH_OUT", location_id=r.location_id,
                                       resource_id=r.resource_id, size=r.size, quantity=q,
                                       on_hand_after=work[sid].on_hand, reserved_after=work[sid].reserved,
                                       plan_id=plan.id, line_id=lns[0].id if len(lns) == 1 else None,
                                       line_ids=[ln.id for ln in lns], actor=p.user_id, simulated=plan.simulated,
                                       note="in transit to " + ", ".join(
                                           f"{ln.destination_id} ({ln.quantity})" for ln in lns)[:900]))
        changed = {k: v for k, v in work.items() if v is not recs[k]}
        lines = [ln.model_copy(update={"status": "IN_TRANSIT", "instruction": (
            f"Load {ln.quantity} {engine.CATALOGUE_BY_ID[ln.resource_id].name.lower()} at {ln.source_name}; deliver to "
            f"{ln.destination_name} (~{ln.distance_km} km est. road). Count good and damaged items on arrival.")})
            for ln in plan.lines]
        new_plan = plan.model_copy(update={"status": DispatchStatus.DISPATCHED, "lines": lines})
        mirror = self._mirror({r.location_id: 1 for r in changed.values() if r.resource_id == "blankets"}, work)
        self.repo.commit_ledger([(v, recs[k].version) for k, v in changed.items()], moves,
                                plan=(new_plan, version), locations=mirror)
        self.pf.audit(p, "dispatch.dispatched", "dispatch", plan.id, from_status="APPROVED", to="DISPATCHED",
                      ledger=True, lines=len(lines))
        return self.repo.get_plan(plan.id)

    def cancel(self, p, plan: DispatchPlan, version: int, note: str | None) -> DispatchPlan:
        if plan.version != version:
            raise ConflictError(f"plan is at version {plan.version}, you sent {version}; reload and retry")
        if plan.status not in (DispatchStatus.PROPOSED, DispatchStatus.APPROVED):
            raise ConflictError(f"cannot cancel a {plan.status.value} multi-resource plan: items already left the "
                                "source. Confirm each delivery, or reconcile missing items as RETURNED or LOST.")
        now = _now()
        updates, moves = ([], [])
        if plan.status == DispatchStatus.APPROVED:
            updates, moves = self._release(p, plan, self._records(), now, note or "plan cancelled")
        lines = [ln.model_copy(update={"status": "CANCELLED"}) for ln in plan.lines]
        new_plan = plan.model_copy(update={"status": DispatchStatus.CANCELLED, "lines": lines})
        self.repo.commit_ledger(updates, moves, plan=(new_plan, version))
        self.pf.audit(p, "dispatch.cancelled", "dispatch", plan.id, from_status=plan.status.value, to="CANCELLED",
                      note=note, released=sum(m.quantity for m in moves), ledger=True)
        return self.repo.get_plan(plan.id)

    def _plan_status(self, lines: list[DispatchLine]) -> DispatchStatus:
        return DispatchStatus.COMPLETED if all(_line_closed(ln) for ln in lines) else DispatchStatus.PARTIALLY_DELIVERED

    def confirm(self, p, plan: DispatchPlan, line_id: str, body: DeliveryReceipt) -> DispatchPlan:
        if plan.status not in (DispatchStatus.DISPATCHED, DispatchStatus.PARTIALLY_DELIVERED):
            raise ConflictError(f"plan is {plan.status.value}; deliveries can only be confirmed after dispatch")
        line = next((ln for ln in plan.lines if ln.id == line_id), None)
        if line is None:
            raise NotFoundError(f"line {line_id} not found")
        if line.status != "IN_TRANSIT":
            raise ConflictError(f"line is {line.status}; a delivery can be confirmed once "
                                "(duplicate confirmation protection)")
        got = body.received_good + body.received_damaged
        if got > line.quantity:
            raise _vf(f"received {got} exceeds dispatched {line.quantity}")
        now = _now()
        dst = self.repo.get_location(line.destination_id)
        res = engine.CATALOGUE_BY_ID[line.resource_id]
        stocks, moves, issues, locs = [], [], [], []
        if dst.kind == LocationKind.STREET:
            # outreach delivery: items go straight to people (ISSUED) or into their hands (blankets, mats)
            if res.resource_class == ResourceClass.ISSUED and body.received_good:
                issues.append(IssueRecord(id=_id("ISS"), location_id=dst.id, resource_id=res.id,
                                          quantity=body.received_good, issued_at=now, recorded_by=p.user_id,
                                          simulated=plan.simulated))
            if res.id == "blankets" and body.received_good:
                locs.append((dst.model_copy(update={"stock": dst.stock + body.received_good}), dst.version))
            moves.append(StockMovement(id=_id("MOV"), at=now, kind="RECEIVE", location_id=dst.id, resource_id=res.id,
                                       quantity=body.received_good, plan_id=plan.id, line_id=line.id,
                                       actor=p.user_id, simulated=plan.simulated,
                                       note=f"street outreach; {body.received_damaged} damaged not handed out"))
        else:
            sid = stock_id(dst.id, res.id)
            recs = self._records()
            cur = recs.get(sid)
            base = cur or StockRecord(id=sid, location_id=dst.id, resource_id=res.id, on_hand=0,
                                      simulated=plan.simulated, source="created by delivery (rest uncounted)")
            new = base.model_copy(update={"on_hand": base.on_hand + got,
                                          "quarantined": base.quarantined + body.received_damaged})
            stocks.append((new, cur.version if cur else None))
            if body.received_good:
                moves.append(StockMovement(id=_id("MOV"), at=now, kind="RECEIVE", location_id=dst.id,
                                           resource_id=res.id, quantity=body.received_good, on_hand_after=new.on_hand,
                                           quarantined_after=new.quarantined, plan_id=plan.id, line_id=line.id,
                                           actor=p.user_id, simulated=plan.simulated))
            if body.received_damaged:
                moves.append(StockMovement(id=_id("MOV"), at=now, kind="RECEIVE_DAMAGED", location_id=dst.id,
                                           resource_id=res.id, quantity=body.received_damaged,
                                           on_hand_after=new.on_hand, quarantined_after=new.quarantined,
                                           plan_id=plan.id, line_id=line.id, actor=p.user_id,
                                           simulated=plan.simulated, note="quarantined on receipt"))
            if res.id == "blankets":
                locs = self._mirror({dst.id: 1}, {**recs, sid: new})
        missing = line.quantity - got
        status = "FAILED" if got == 0 else ("DELIVERED" if missing == 0 and body.received_damaged == 0 else "SHORT")
        disc = None
        if status != "DELIVERED":
            disc = (f"dispatched {line.quantity}, received {body.received_good} good, {body.received_damaged} damaged, "
                    f"{missing} missing" + (f" — {body.note}" if body.note else ""))
        new_line = line.model_copy(update={"status": status, "delivered_quantity": body.received_good,
                                           "received_damaged": body.received_damaged, "delivered_at": now,
                                           "confirmed_by": p.user_id, "discrepancy": disc})
        lines = [new_line if ln.id == line_id else ln for ln in plan.lines]
        new_plan = plan.model_copy(update={"lines": lines, "status": self._plan_status(lines)})
        self.repo.commit_ledger(stocks, moves, issues, plan=(new_plan, plan.version), locations=locs)
        self.pf.audit(p, "delivery.confirmed", "dispatch", plan.id, line_id=line_id, resource=res.id,
                      dispatched=line.quantity, received_good=body.received_good,
                      received_damaged=body.received_damaged, missing=missing, line_status=status,
                      destination=dst.id, note=body.note, ledger=True)
        return self.repo.get_plan(plan.id)

    def reconcile(self, p, plan_id: str, line_id: str, body: ReconcileAction) -> DispatchPlan:
        p.require(Role.COORDINATOR, action="reconcile_dispatch")
        plan = self.repo.get_plan(plan_id)
        if not plan.ledger:
            raise _vf("only multi-resource plans have reconciliation")
        line = next((ln for ln in plan.lines if ln.id == line_id), None)
        if line is None:
            raise NotFoundError(f"line {line_id} not found")
        if line.status not in ("SHORT", "FAILED"):
            raise ConflictError(f"line is {line.status}; only SHORT or FAILED lines have missing items to reconcile")
        open_q = open_quantity(line)
        if body.quantity > open_q:
            raise _vf(f"only {open_q} items are open on this line")
        now = _now()
        stocks, locs = [], []
        mv = StockMovement(id=_id("MOV"), at=now, kind="RETURN" if body.outcome == "RETURNED" else "LOST",
                           location_id=line.source_id, resource_id=line.resource_id, quantity=body.quantity,
                           plan_id=plan.id, line_id=line.id, actor=p.user_id, note=body.note,
                           simulated=plan.simulated)
        if body.outcome == "RETURNED":
            recs = self._records()
            sid = stock_id(line.source_id, line.resource_id)
            cur = recs[sid]
            new = cur.model_copy(update={"on_hand": cur.on_hand + body.quantity})
            mv = mv.model_copy(update={"on_hand_after": new.on_hand})
            stocks.append((new, cur.version))
            if line.resource_id == "blankets":
                locs = self._mirror({line.source_id: 1}, {**recs, sid: new})
        new_line = line.model_copy(update={"reconciled": line.reconciled + [{
            "outcome": body.outcome, "quantity": body.quantity, "by": p.user_id, "at": now.isoformat(),
            "note": body.note}]})
        lines = [new_line if ln.id == line_id else ln for ln in plan.lines]
        new_plan = plan.model_copy(update={"lines": lines, "status": self._plan_status(lines)})
        self.repo.commit_ledger(stocks, [mv], plan=(new_plan, plan.version), locations=locs)
        self.pf.audit(p, "dispatch.reconciled", "dispatch", plan.id, line_id=line_id, outcome=body.outcome,
                      quantity=body.quantity, resource=line.resource_id, note=body.note)
        return self.repo.get_plan(plan.id)


def legacy_stock_sync(repo, loc: Location, new_stock: int, actor: str, kind: str, now: datetime,
                      plan_id: str | None = None, line_id: str | None = None):
    """For legacy blanket flows: the ledger blanket record that mirrors ``loc.stock`` after a change to it.
    Returns (stock update or None, movement or None)."""
    sid = stock_id(loc.id, "blankets")
    cur = next((r for r in repo.list_stock() if r.id == sid), None)
    if cur is None or loc.kind == LocationKind.STREET:
        return None, None
    on_hand = new_stock + cur.quarantined
    if on_hand - cur.quarantined < cur.reserved:
        raise ConflictError(f"{cur.reserved} blankets at {loc.id} are reserved by a multi-resource plan")
    new = cur.model_copy(update={"on_hand": on_hand})
    mv = StockMovement(id=_id("MOV"), at=now, kind=kind, location_id=loc.id, resource_id="blankets",
                       quantity=abs(on_hand - cur.on_hand), on_hand_after=on_hand, plan_id=plan_id, line_id=line_id,
                       actor=actor, simulated=loc.simulated, note="legacy blanket flow")
    return (new, cur.version), mv

