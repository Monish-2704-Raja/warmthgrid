"""Application service layer: orchestrates engines, enforces the dispatch
state machine, inventory invariants, idempotency and audit logging."""
from __future__ import annotations

import hashlib
import json
import logging
import uuid
from datetime import datetime, timedelta, timezone

from app.data.seed import build_seed
from app.security import cedar_authz
from app.domain.models import (
    Assessment, AuditEvent, DeliveryConfirm, DemandEstimate, DispatchLine, DispatchPlan, DispatchStatus, Location, LocationKind,
    Observation, ObservationCreate, OperationalSettings, OptimisationRun, Role, WeatherSnapshot,
)
from app.engines import allocation
from app.engines.assessment import assess
from app.engines.scenarios import SCENARIOS, get_scenario, mode_of
from app.engines.weather import WeatherService
from app.services.repository import ConflictError, NotFoundError, Repository

log = logging.getLogger("warmthgrid.platform")


class ForbiddenError(Exception):
    def __init__(self, message: str, action: str | None = None, layer: str | None = None):
        super().__init__(message)
        self.action, self.layer = action, layer


class ValidationFailed(Exception):
    pass


class Principal:
    """The caller. ``user_id`` is what the audit log records (the account email
    in session mode). ``account``/``session_hash`` are set for signed-in users."""

    def __init__(self, user_id: str, role: Role, account=None, session_hash: str | None = None,
                 restriction: str | None = None):
        self.user_id, self.role = user_id, role
        self.account, self.session_hash, self.restriction = account, session_hash, restriction

    def require(self, *roles: Role, action: str) -> None:
        """Both checks must allow: the role list here, and the Cedar policy for ``action``."""
        if self.role not in roles and self.role != Role.ADMIN:
            raise ForbiddenError(f"role '{self.role.value}' may not perform this action", action, "role")
        d = cedar_authz.decide(self.user_id, self.role.value, action, restricted=bool(self.restriction))
        if not d.allowed:
            raise ForbiddenError(f"policy refused '{action}': {d.reason}", action, "cedar")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10].upper()}"


ACTIVE_PLAN_STATES = {DispatchStatus.PROPOSED, DispatchStatus.APPROVED, DispatchStatus.DISPATCHED,
                      DispatchStatus.PARTIALLY_DELIVERED}


class Platform:
    def __init__(self, repo: Repository, weather: WeatherService):
        self.repo, self.weather = repo, weather
        self.sources = None  # SourceService, attached by the app; agents read its health and alerts only
        self.listeners: list = []   # called with each AuditEvent (e.g. messaging system posts)
        from app.services.resources import ResourceService

        self.resources = ResourceService(self)
        self.resources.ensure_ledger()  # idempotent blanket migration + simulated multi-resource stock

    # ------------------------------------------------------------------ audit
    def audit(self, p: Principal, action: str, entity: str, entity_id: str, **detail) -> None:
        ev = AuditEvent(id=_id("EVT"), at=_now(), actor=p.user_id, role=p.role.value, action=action,
                        entity=entity, entity_id=entity_id, detail=detail)
        self.repo.add_audit(ev)
        for fn in self.listeners:
            try:
                fn(ev, p)
            except Exception:  # noqa: BLE001 - a notification failure must never fail the action
                log.exception("audit listener failed", extra={"action": action})
        log.info("audit", extra={"action": action, "entity": entity, "entity_id": entity_id, "actor": p.user_id})

    # ------------------------------------------------------------------ idempotency
    def idempotent(self, key: str | None, scope: str, payload: dict, fn):
        """Run fn once per (scope, key). Same key + same payload → stored result; different payload → conflict."""
        if not key:
            return fn()
        if len(key) > 128:
            raise ValidationFailed("Idempotency-Key too long")
        full = f"{scope}:{key}"
        fp = hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()
        existing = self.repo.get_idempotent(full)
        if existing:
            if existing["fingerprint"] != fp:
                raise ConflictError("Idempotency-Key reused with a different request body")
            return existing["result"]
        result = fn()
        self.repo.put_idempotent(full, {"fingerprint": fp, "result": result})
        return result

    # ------------------------------------------------------------------ situational picture
    def scenario(self):
        return get_scenario(self.repo.get_scenario())

    def mode(self) -> str:
        """LIVE = real records only; DEMO = the simulated pilot dataset."""
        return mode_of(self.scenario())

    def locations(self) -> list[Location]:
        """Locations of the current mode. Real and simulated records are never mixed."""
        real = self.scenario().real_data
        return [x for x in self.repo.list_locations() if x.simulated != real]

    def location(self, loc_id: str) -> Location:
        loc = self.repo.get_location(loc_id)
        if loc.simulated == self.scenario().real_data:
            raise NotFoundError(f"location {loc_id} is not part of {self.mode()} data")
        return loc

    def weather_now(self) -> WeatherSnapshot:
        return self.weather.for_scenario(self.scenario())

    def latest_observations(self) -> dict[str, Observation]:
        latest: dict[str, Observation] = {}
        ids = {x.id for x in self.locations()}
        for o in self.repo.list_observations():  # newest first
            if o.location_id in ids:
                latest.setdefault(o.location_id, o)
        return latest

    def assessments(self, settings: OperationalSettings | None = None) -> tuple[WeatherSnapshot, list[Assessment]]:
        w = self.weather_now()
        s = settings or self.repo.get_settings()
        return w, assess(self.locations(), self.latest_observations(), w, self.scenario(), s, _now())

    def overview(self) -> dict:
        w, a = self.assessments()
        plans = self.plans()
        sites = [x for x in a if x.kind != LocationKind.DEPOT]
        known = [x for x in sites if x.expected_people is not None]
        lines = [ln for p in plans for ln in p.lines]
        return {
            "scenario": self.scenario().model_dump(),
            "weather": {"severity": w.severity, "tonight_min_c": w.tonight_min_c, "source": w.source,
                        "simulated": w.simulated, "imd_reference": w.imd_reference, "fetched_at": w.fetched_at,
                        "stale": w.stale, "current_temp_c": w.current_temp_c, "label": w.weather_label},
            "registered_locations": {"total": len(a), "shelters": sum(x.kind == LocationKind.SHELTER for x in a),
                                     "street": sum(x.kind == LocationKind.STREET for x in a),
                                     "depots": sum(x.kind == LocationKind.DEPOT for x in a)},
            "people_expected": sum(x.expected_people or 0 for x in known),
            "people_without_blankets": sum(x.gap or 0 for x in known),
            "unknown_demand_sites": sum(x.gap_status == "UNKNOWN" for x in sites),
            "inventory": {"total_blankets": sum(int(x.stock.value or 0) for x in a),
                          "dispatchable_verified": sum(x.surplus for x in a if x.supply_eligible),
                          "blocked_unverified": sum(x.surplus for x in a if x.surplus and not x.supply_eligible)},
            "shortage_locations": sum(x.gap_status == "SHORTAGE" for x in a),
            "critical_locations": sum(x.priority_tier == "CRITICAL" for x in a),
            "pending_approvals": sum(p.status == DispatchStatus.PROPOSED for p in plans),
            "in_transit_lines": sum(ln.status == "IN_TRANSIT" for ln in lines),
            "confirmed_deliveries": sum(ln.status == "DELIVERED" for ln in lines),
            "blankets_delivered": sum(ln.delivered_quantity or 0 for ln in lines if ln.status == "DELIVERED"),
            "data_warnings": sum(len(x.warnings) for x in a),
            "simulated_data": not self.scenario().real_data,
            "mode": self.mode(),
            "unplaced_locations": sum(x.lat is None or x.lon is None for x in a),
        }

    def data_quality(self) -> dict:
        _, a = self.assessments()
        s = self.repo.get_settings()
        counts: dict[str, dict[str, int]] = {"headcount": {}, "stock": {}}
        for x in a:
            counts["headcount"][x.headcount.provenance.value] = counts["headcount"].get(x.headcount.provenance.value, 0) + 1
            counts["stock"][x.stock.provenance.value] = counts["stock"].get(x.stock.provenance.value, 0) + 1
        issues = [{"location_id": x.location_id, "name": x.name, "kind": x.kind, "confidence": x.confidence,
                   "headcount": x.headcount, "stock": x.stock, "warnings": x.warnings}
                  for x in sorted(a, key=lambda x: x.confidence)]
        ids = {x.location_id for x in a}
        pending = [o for o in self.repo.list_observations() if not o.verified and o.location_id in ids]
        return {"thresholds": {"fresh_hours": s.fresh_hours, "stale_hours": s.stale_hours},
                "provenance_counts": counts, "locations": issues,
                "unverified_reports": [o.model_dump(mode="json") for o in pending[:50]],
                "weather": {"source": self.weather.last_error is None and "open-meteo" or "fallback",
                            "last_error": self.weather.last_error},
                "mean_confidence": round(sum(x.confidence for x in a) / len(a), 3) if a else None}

    # ------------------------------------------------------------------ observations
    def submit_observation(self, p: Principal, body: ObservationCreate) -> Observation:
        p.require(Role.FIELD, Role.COORDINATOR, action="submit_field_report")
        loc = self.location(body.location_id)
        if loc.kind == LocationKind.DEPOT:
            raise ValidationFailed("Collection points have no residents; submit stock counts instead")
        observed_at = body.observed_at or _now()
        if observed_at.tzinfo is None:
            observed_at = observed_at.replace(tzinfo=timezone.utc)
        if observed_at > _now():
            raise ValidationFailed("observed_at cannot be in the future")
        if loc.kind != LocationKind.STREET and body.blankets_observed is not None:
            raise ValidationFailed("Managed inventory changes only through delivery confirmation or a stock count")
        obs = Observation(id=_id("OBS"), location_id=loc.id, headcount=body.headcount,
                          blankets_observed=body.blankets_observed, observed_at=observed_at, reporter=p.user_id,
                          verified=False, notes=body.notes, simulated=loc.simulated)
        self.repo.put_observation(obs)
        if loc.kind == LocationKind.STREET and body.blankets_observed is not None:
            # a street count is an observation of blankets in people's hands, not managed stock
            self.repo.put_location(loc.model_copy(update={"stock": body.blankets_observed}), loc.version)
        self.audit(p, "observation.submitted", "observation", obs.id, location_id=loc.id, headcount=obs.headcount,
                   blankets_observed=obs.blankets_observed)
        return obs

    def verify_observation(self, p: Principal, obs_id: str) -> Observation:
        p.require(Role.COORDINATOR, action="verify_field_report")
        obs = self.repo.get_observation(obs_id)
        if obs.verified:
            raise ConflictError("observation already verified")
        obs = obs.model_copy(update={"verified": True, "verified_by": p.user_id})
        self.repo.put_observation(obs)
        self.audit(p, "observation.verified", "observation", obs.id, location_id=obs.location_id)
        return obs

    def record_stock_count(self, p: Principal, loc_id: str, stock: int, version: int) -> Location:
        p.require(Role.COORDINATOR, action="record_stock_count")
        loc = self.location(loc_id)
        if loc.kind == LocationKind.STREET:
            raise ValidationFailed("Street sites have no managed stock; submit a field observation")
        from app.services.resources import legacy_stock_sync

        if loc.version != version:
            raise ConflictError(f"location {loc_id} was modified concurrently")
        held = self._reserved().get(loc_id, 0)
        if stock < held:
            raise ConflictError(f"{held} blankets here are reserved for approved dispatches; a count of {stock} cannot "
                                "cover them — cancel or re-plan first")
        now = _now()
        upd, mv = legacy_stock_sync(self.repo, loc, stock, p.user_id, "COUNT", now)
        new = loc.model_copy(update={"stock": stock, "stock_verified": True, "stock_counted_at": now})
        if upd is not None:
            rec = upd[0].model_copy(update={"verified": True, "counted_at": now})
            self.repo.commit_ledger([(rec, upd[1])], [mv], locations=[(new, version)])
            new = self.repo.get_location(loc_id)
        else:
            new = self.repo.put_location(new, version)
        self.audit(p, "inventory.counted", "location", loc_id, before=loc.stock, after=stock)
        return new

    def set_position(self, p: Principal, loc_id: str, lat: float, lon: float, version: int) -> Location:
        """A coordinator places a site on the map (real DUSIB shelters arrive without coordinates)."""
        p.require(Role.COORDINATOR, action="set_site_position")
        loc = self.location(loc_id)
        if not (28.2 <= lat <= 29.0 and 76.7 <= lon <= 77.6):
            raise ValidationFailed("position must be inside the Delhi NCR area")
        new = self.repo.put_location(loc.model_copy(update={"lat": round(lat, 6), "lon": round(lon, 6)}), version)
        self.audit(p, "location.positioned", "location", loc_id, before=[loc.lat, loc.lon], after=[new.lat, new.lon])
        return new

    def set_storage_capacity(self, p: Principal, loc_id: str, units: float | None, version: int) -> Location:
        """A coordinator enters a site's verified storage space (load units), or clears it (None = not constrained)."""
        p.require(Role.COORDINATOR, action="set_storage_capacity")
        loc = self.location(loc_id)
        if loc.kind == LocationKind.STREET:
            raise ValidationFailed("street sites hold no stock, so they have no storage capacity")
        new = self.repo.put_location(loc.model_copy(update={"storage_capacity_units": units}), version)
        self.audit(p, "location.storage_capacity", "location", loc_id, before=loc.storage_capacity_units, after=units)
        return new

    def sync_dusib(self, payload: dict) -> dict:
        """Load DUSIB shelters as real locations and their latest reported night counts as headcounts.

        Never touches blanket stock (unknown until counted) and never creates street sites. Coordinates and stock
        counts set by coordinators are kept. Publisher counts are recorded as verified observations by DUSIB."""
        from app.connectors.dusib import latest_night

        existing = {x.id: x for x in self.repo.list_locations()}
        seen_obs = {o.id for o in self.repo.list_observations()}
        added = updated = new_obs = 0
        for sh in payload.get("shelters", []):
            code = sh["ns_code"]
            lid = f"DUSIB-{code}"
            fields = {"name": sh["location"][:160] or f"DUSIB shelter {code}", "area": sh["building_type"].title(),
                      "capacity": sh["capacity"], "simulated": False,
                      "source_note": f"DUSIB occupancy report, shelter {code} (real data)"}
            cur = existing.get(lid)
            if cur is None:
                self.repo.put_location(Location(id=lid, kind=LocationKind.SHELTER, stock=0, stock_verified=False,
                                                stock_counted_at=None, **fields), None)
                added += 1
            elif any(getattr(cur, k) != v for k, v in fields.items()):
                self.repo.put_location(cur.model_copy(update=fields), cur.version)
                updated += 1
            ln = latest_night(sh)
            if ln and ln["night"] is not None and ln["night_reported_at"]:
                oid = f"OBS-DUSIB-{code}-{ln['date']}"
                if oid not in seen_obs:
                    self.repo.put_observation(Observation(
                        id=oid, location_id=lid, headcount=min(ln["night"], 5000),
                        observed_at=datetime.fromisoformat(ln["night_reported_at"]), reporter="DUSIB",
                        verified=True, verified_by="DUSIB (publisher)", simulated=False,
                        notes=f"Night occupancy for {ln['date']} from the DUSIB report"))
                    new_obs += 1
        log.info("dusib sync", extra={"added": added, "updated": updated, "observations": new_obs})
        return {"added": added, "updated": updated, "observations": new_obs}

    # ------------------------------------------------------------------ settings & scenarios
    def set_scenario(self, p: Principal, scenario_id: str) -> dict:
        p.require(Role.COORDINATOR, action="set_data_mode")
        if scenario_id not in SCENARIOS:
            raise ValidationFailed(f"unknown scenario {scenario_id}")
        before = self.repo.get_scenario()
        self.repo.put_scenario(scenario_id)
        self.audit(p, "scenario.changed", "scenario", scenario_id, before=before)
        return SCENARIOS[scenario_id].model_dump()

    def update_settings(self, p: Principal, s: OperationalSettings) -> OperationalSettings:
        p.require(Role.COORDINATOR, action="update_settings")
        if s.stale_hours < s.fresh_hours:
            raise ValidationFailed("stale_hours must be ≥ fresh_hours")
        ids = {x.id for x in self.repo.list_locations()}
        unknown = set(s.approved_unverified_sources) - ids
        if unknown:
            raise ValidationFailed(f"unknown source ids: {sorted(unknown)}")
        before = self.repo.get_settings()
        self.repo.put_settings(s)
        self.audit(p, "settings.updated", "settings", "operational",
                   changed={k: v for k, v in s.model_dump().items() if before.model_dump().get(k) != v})
        return s

    # ------------------------------------------------------------------ optimisation
    def optimise(self, p: Principal, approved_unverified: list[str]) -> OptimisationRun:
        p.require(Role.COORDINATOR, action="run_optimisation")
        s = self.repo.get_settings()
        if approved_unverified:
            s = s.model_copy(update={"approved_unverified_sources":
                                     sorted(set(s.approved_unverified_sources) | set(approved_unverified))})
        _, a = self.assessments(s)
        r = allocation.run_all(a, s)
        run = OptimisationRun(id=_id("RUN"), created_at=_now(), created_by=p.user_id,
                              scenario_id=self.scenario().id, simulated=not self.scenario().real_data, **r)
        self.repo.put_run(run)
        self.audit(p, "optimisation.run", "run", run.id, solver=run.solver, status=run.solver_status,
                   fallback=run.fallback_used, approved_unverified=approved_unverified, digest=run.inputs_digest)
        return run

    def robust_plan(self, p: Principal, approved_unverified: list[str]):
        """Solve the MILP at low, base and high demand and test every plan at all three levels."""
        from app.engines import robust

        p.require(Role.COORDINATOR, action="run_optimisation")
        s = self.repo.get_settings()
        if approved_unverified:
            s = s.model_copy(update={"approved_unverified_sources":
                                     sorted(set(s.approved_unverified_sources) | set(approved_unverified))})
        w, sc, locs, obs, now = self.weather_now(), self.scenario(), self.locations(), \
            self.latest_observations(), _now()

        def assess_at(m: float):
            return assess(locs, obs, w, sc.model_copy(update={"headcount_multiplier": sc.headcount_multiplier * m}),
                          s, now)

        def persist(level, mult, r):
            run = OptimisationRun(id=_id("RUN"), created_at=_now(), created_by=p.user_id, scenario_id=sc.id,
                                  demand_level=level, demand_multiplier=mult, simulated=not sc.real_data, **r)
            self.repo.put_run(run)
            return run.id

        res = robust.analyse(assess_at, s, sc.id, persist)
        self._record_estimates(assess_at(1.0), s, obs, res.recommended_run_id, not sc.real_data)
        self.audit(p, "optimisation.robust", "run", res.recommended_run_id or "-", recommended=res.recommended,
                   best_overall=res.best_overall, approved_unverified=approved_unverified,
                   levels={a.level: a.multiplier for a in res.assumptions})
        return res

    def _record_estimates(self, sites, s: OperationalSettings, obs: dict, run_id: str | None, simulated: bool):
        """Keep each site's low/base/high estimate so it can be scored against the next headcount."""
        now = _now()
        items = []
        for a in sites:
            if a.expected_people is None or a.kind.value == "depot":
                continue
            o = obs.get(a.location_id)
            items.append(DemandEstimate(
                id=_id("DEM"), run_id=run_id, location_id=a.location_id, estimated_at=now,
                basis_observation_id=o.id if o else None, basis_observed_at=o.observed_at if o else None,
                low=round(a.expected_people * s.demand_low), base=a.expected_people,
                high=round(a.expected_people * s.demand_high), simulated=simulated))
        if items:
            self.repo.add_demand_estimates(items)

    def demand_evaluation(self, max_lag_hours: float = 48.0):
        """Score stored estimates against headcounts reported after them (current mode only)."""
        from app.engines import demand_eval

        real = self.scenario().real_data
        est = [e for e in self.repo.list_demand_estimates() if e.simulated != real]
        obs = [o for o in self.repo.list_observations() if o.simulated != real]
        return demand_eval.evaluate(est, obs, max_lag_hours)

    def experiment(self, p: Principal, seed: int = 20261218, test_samples: int = 300):
        """Compare nearest, proportional, MILP, robust pick and CVaR-MILP on identical sampled inputs."""
        from app.engines import experiments

        p.require(Role.COORDINATOR, action="run_optimisation")
        s = self.repo.get_settings()
        w, sc, locs, obs, now = self.weather_now(), self.scenario(), self.locations(), \
            self.latest_observations(), _now()

        def assess_at(m: float):
            return assess(locs, obs, w, sc.model_copy(update={"headcount_multiplier": sc.headcount_multiplier * m}),
                          s, now)

        res = experiments.run_experiment(assess_at, s, sc.id, seed=seed, test_samples=test_samples)
        res.update(id=_id("EXP"), created_at=_now(), created_by=p.user_id, simulated=not sc.real_data)
        self.audit(p, "optimisation.experiment", "experiment", res["id"], inputs_digest=res["inputs_digest"],
                   lowest_tail_risk=res["lowest_tail_risk"])
        return res

    def plans(self):
        """Dispatch plans of the current mode."""
        real = self.scenario().real_data
        return [x for x in self.repo.list_plans() if x.simulated != real]

    def runs(self):
        real = self.scenario().real_data
        return [x for x in self.repo.list_runs() if x.simulated != real]

    # ------------------------------------------------------------------ dispatch workflow
    def _reserved(self, exclude_plan: str | None = None) -> dict[str, int]:
        """Blankets committed to approved-but-undelivered lines, per source."""
        res: dict[str, int] = {}
        for plan in self.repo.list_plans():
            if plan.id == exclude_plan or plan.status not in {DispatchStatus.APPROVED, DispatchStatus.DISPATCHED,
                                                               DispatchStatus.PARTIALLY_DELIVERED}:
                continue
            if self._approval_expired(plan):
                continue  # a lapsed approval no longer holds stock
            for ln in plan.lines:
                if ln.status in ("PENDING", "IN_TRANSIT"):
                    res[ln.source_id] = res.get(ln.source_id, 0) + ln.quantity
        return res

    def create_plan(self, p: Principal, run_id: str) -> DispatchPlan:
        p.require(Role.COORDINATOR, action="propose_dispatch")
        run = self.repo.get_run(run_id)
        rejected = [w.id for w in self.repo.list_workflows(50) if w.run_id == run_id and w.status == "rejected"]
        if rejected:
            raise ValidationFailed(f"the Verifier rejected this plan in workflow {rejected[0]}; it cannot be dispatched")
        for other in self.repo.list_plans():
            if other.run_id == run_id and other.status in ACTIVE_PLAN_STATES:
                raise ConflictError(f"run {run_id} already has active plan {other.id} (duplicate dispatch protection)")
        if not run.optimised.lines:
            raise ValidationFailed("optimisation produced no movements — nothing to dispatch")
        if run.simulated == self.scenario().real_data:
            raise ValidationFailed(f"run {run_id} belongs to {'DEMO' if run.simulated else 'LIVE'} data; switch mode first")
        names = {x.id: x.name for x in self.repo.list_locations()}
        lines = [DispatchLine(id=f"L{k + 1:02d}", source_id=ln.source_id, source_name=names.get(ln.source_id, ln.source_id),
                              destination_id=ln.destination_id, destination_name=names.get(ln.destination_id, ln.destination_id),
                              quantity=ln.quantity, distance_km=ln.distance_km)
                 for k, ln in enumerate(run.optimised.lines)]
        m = run.optimised.metrics
        plan = DispatchPlan(id=_id("DSP"), run_id=run.id, scenario_id=run.scenario_id, simulated=run.simulated, status=DispatchStatus.PROPOSED,
                            created_at=_now(), created_by=p.user_id, lines=lines,
                            summary=(f"{m.blankets_moved} blankets over {m.routes} routes; covers {m.people_covered}/"
                                     f"{m.people_expected} expected people; {m.shortage_locations} sites still short."))
        plan = self.repo.put_plan(plan, None)
        self.audit(p, "dispatch.proposed", "dispatch", plan.id, run_id=run.id, lines=len(lines))
        return plan

    def _transition(self, p: Principal, plan_id: str, version: int, allowed: set[DispatchStatus],
                    to: DispatchStatus, action: str, note: str | None = None, mutate=None) -> DispatchPlan:
        plan = self.repo.get_plan(plan_id)
        if plan.version != version:
            raise ConflictError(f"plan is at version {plan.version}, you sent {version}; reload and retry")
        if plan.status not in allowed:
            raise ConflictError(f"cannot {action} a plan in status {plan.status.value}")
        upd = {"status": to}
        if mutate:
            upd.update(mutate(plan))
        new = self.repo.put_plan(plan.model_copy(update=upd), version)
        self.audit(p, f"dispatch.{action}", "dispatch", plan_id, from_status=plan.status.value, to=to.value, note=note)
        return new

    def approve(self, p: Principal, plan_id: str, version: int, note: str | None) -> DispatchPlan:
        p.require(Role.COORDINATOR, action="approve_dispatch")
        plan = self.repo.get_plan(plan_id)
        if plan.ledger:
            return self.resources.approve(p, plan, version, note)
        reserved = self._reserved(exclude_plan=plan_id)
        for r in self.repo.list_stock():  # blankets reserved by multi-resource plans are not available either
            if r.resource_id == "blankets" and r.reserved:
                reserved[r.location_id] = reserved.get(r.location_id, 0) + r.reserved
        locs = {x.id: x for x in self.repo.list_locations()}
        need: dict[str, int] = {}
        for ln in plan.lines:
            need[ln.source_id] = need.get(ln.source_id, 0) + ln.quantity
        short = [f"{sid}: needs {q}, available {locs[sid].stock - reserved.get(sid, 0)}"
                 for sid, q in need.items() if locs[sid].stock - reserved.get(sid, 0) < q]
        if short:
            raise ConflictError("stock changed since optimisation — re-run the optimiser. " + "; ".join(short))
        return self._transition(p, plan_id, version, {DispatchStatus.PROPOSED}, DispatchStatus.APPROVED, "approved", note,
                                lambda pl: {"reviewed_by": p.user_id, "reviewed_at": _now(), "review_note": note})

    def reject(self, p: Principal, plan_id: str, version: int, note: str | None) -> DispatchPlan:
        p.require(Role.COORDINATOR, action="reject_dispatch")
        return self._transition(p, plan_id, version, {DispatchStatus.PROPOSED}, DispatchStatus.REJECTED, "rejected", note,
                                lambda pl: {"reviewed_by": p.user_id, "reviewed_at": _now(), "review_note": note})

    def _approval_expired(self, plan: DispatchPlan) -> bool:
        if plan.status != DispatchStatus.APPROVED or plan.reviewed_at is None:
            return False
        hours = self.repo.get_settings().approval_valid_hours
        return _now() - plan.reviewed_at > timedelta(hours=hours)

    def issue(self, p: Principal, plan_id: str, version: int) -> DispatchPlan:
        p.require(Role.COORDINATOR, action="issue_dispatch")
        plan = self.repo.get_plan(plan_id)
        if plan.ledger:
            return self.resources.issue(p, plan, version)
        if self._approval_expired(plan):
            self.audit(p, "dispatch.approval_expired", "dispatch", plan_id, reviewed_at=plan.reviewed_at.isoformat())
            raise ConflictError(f"the approval from {plan.reviewed_at:%d %b %H:%M} UTC has lapsed "
                                f"({self.repo.get_settings().approval_valid_hours:g} h limit); cancel this plan and "
                                "re-run the optimiser so it reflects current stock")

        def mutate(pl: DispatchPlan):
            return {"lines": [ln.model_copy(update={
                "status": "IN_TRANSIT",
                "instruction": f"Load {ln.quantity} blankets at {ln.source_name}; deliver to {ln.destination_name} "
                               f"(~{ln.distance_km} km est. road). Confirm the count on arrival."}) for ln in pl.lines]}

        return self._transition(p, plan_id, version, {DispatchStatus.APPROVED}, DispatchStatus.DISPATCHED, "dispatched",
                                mutate=mutate)

    def cancel(self, p: Principal, plan_id: str, version: int, note: str | None) -> DispatchPlan:
        p.require(Role.COORDINATOR, action="cancel_dispatch")
        plan = self.repo.get_plan(plan_id)
        if plan.ledger:
            return self.resources.cancel(p, plan, version, note)

        def mutate(pl: DispatchPlan):
            return {"lines": [ln if ln.status == "DELIVERED" else ln.model_copy(update={"status": "CANCELLED"})
                              for ln in pl.lines]}

        return self._transition(p, plan_id, version, {DispatchStatus.PROPOSED, DispatchStatus.APPROVED,
                                                      DispatchStatus.DISPATCHED, DispatchStatus.PARTIALLY_DELIVERED},
                                DispatchStatus.CANCELLED, "cancelled", note, mutate)

    def confirm_delivery(self, p: Principal, plan_id: str, line_id: str, body: DeliveryConfirm) -> DispatchPlan:
        p.require(Role.FIELD, Role.COORDINATOR, action="confirm_delivery")
        plan = self.repo.get_plan(plan_id)
        if plan.ledger:
            from app.domain.resources import DeliveryReceipt

            return self.resources.confirm(p, plan, line_id, DeliveryReceipt(
                received_good=body.delivered_quantity, received_damaged=body.received_damaged or 0, note=body.note))
        if plan.status not in {DispatchStatus.DISPATCHED, DispatchStatus.PARTIALLY_DELIVERED}:
            raise ConflictError(f"plan is {plan.status.value}; deliveries can only be confirmed after dispatch")
        line = next((ln for ln in plan.lines if ln.id == line_id), None)
        if line is None:
            raise NotFoundError(f"line {line_id} not found")
        if line.status == "DELIVERED":
            raise ConflictError("delivery already confirmed for this line (duplicate delivery protection)")
        if line.status != "IN_TRANSIT":
            raise ConflictError(f"line is {line.status}")
        if body.received_damaged:
            raise ValidationFailed("damaged-on-receipt is recorded only on multi-resource plans")
        if body.delivered_quantity > line.quantity:
            raise ValidationFailed(f"delivered quantity {body.delivered_quantity} exceeds dispatched {line.quantity}")
        src = self.repo.get_location(line.source_id)
        dst = self.repo.get_location(line.destination_id)
        if src.stock < body.delivered_quantity:
            raise ConflictError(f"source {src.id} holds only {src.stock} blankets")
        q = body.delivered_quantity
        new_lines = [ln.model_copy(update={"status": "DELIVERED", "delivered_quantity": q, "delivered_at": _now(),
                                           "confirmed_by": p.user_id}) if ln.id == line_id else ln for ln in plan.lines]
        done = all(ln.status in ("DELIVERED", "CANCELLED") for ln in new_lines)
        new_plan = plan.model_copy(update={"lines": new_lines, "status": DispatchStatus.COMPLETED if done
                                           else DispatchStatus.PARTIALLY_DELIVERED})
        from app.services.resources import legacy_stock_sync

        now = _now()
        new_src = src.model_copy(update={"stock": src.stock - q})
        new_dst = dst.model_copy(update={"stock": dst.stock + q})
        ledger = [legacy_stock_sync(self.repo, new_src, new_src.stock, p.user_id, "DISPATCH_OUT", now, plan_id, line_id),
                  legacy_stock_sync(self.repo, new_dst, new_dst.stock, p.user_id, "RECEIVE", now, plan_id, line_id)]
        self.repo.commit_ledger([u for u, _ in ledger if u is not None], [m for _, m in ledger if m is not None],
                                plan=(new_plan, plan.version),
                                locations=[(new_src, src.version), (new_dst, dst.version)])
        self.audit(p, "delivery.confirmed", "dispatch", plan_id, line_id=line_id, quantity=q,
                   dispatched=line.quantity, source=src.id, source_stock_after=src.stock - q,
                   destination=dst.id, destination_stock_after=dst.stock + q, note=body.note)
        return self.repo.get_plan(plan_id)

    # ------------------------------------------------------------------ admin
    def reset_demo(self, p: Principal) -> None:
        p.require(Role.ADMIN, action="reset_demo_data")
        locs, obs = build_seed()
        # real records (DUSIB shelters, real reports, coordinator positions and counts) survive a demo reset
        real = [x for x in self.repo.list_locations() if not x.simulated]
        real_ids = {x.id for x in real}
        real_obs = [o for o in self.repo.list_observations() if o.location_id in real_ids]
        real_runs = [r for r in self.repo.list_runs() if not r.simulated]
        real_plans = [x for x in self.repo.list_plans() if not x.simulated]
        self.repo.reset(locs + real, obs + real_obs)
        for r in real_runs:
            self.repo.put_run(r)
        for x in real_plans:  # versions restart at 1; any open edit gets a conflict and reloads
            self.repo.put_plan(x, None)
        self.resources.reset_simulated()  # simulated multi-resource stock back to the seed; movements are kept
        self.audit(p, "demo.reset", "system", "seed")
