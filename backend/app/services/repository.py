"""Persistence. Two interchangeable back-ends behind one interface:

* MemoryRepository  – local development/tests; optional JSON file persistence.
* DynamoRepository  – AWS; single-table design with conditional writes and
                      TransactWriteItems for multi-item inventory changes.

Concurrency contract: every mutable aggregate (Location, DispatchPlan) carries
an integer ``version``. Writers pass the version they read; a mismatch raises
ConflictError (optimistic locking). Delivery confirmation changes the plan and
two locations atomically.
"""
from __future__ import annotations

import json
import os
import threading
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from typing import Any

from app.domain.agent_models import AgentEvent, Workflow
from app.domain.models import (
    AuditEvent, DemandEstimate, DispatchPlan, Location, Observation, OperationalSettings, OptimisationRun,
)
from app.domain.resources import IssueRecord, MultiOptimisationRun, StockMovement, StockRecord


class ConflictError(Exception):
    pass


from app.connectors.base import SourceRefresh, SourceState  # noqa: E402


class NotFoundError(Exception):
    pass


class Repository(ABC):
    # locations
    @abstractmethod
    def list_locations(self) -> list[Location]: ...
    @abstractmethod
    def get_location(self, loc_id: str) -> Location: ...
    @abstractmethod
    def put_location(self, loc: Location, expected_version: int | None) -> Location: ...
    # observations
    @abstractmethod
    def list_observations(self, location_id: str | None = None) -> list[Observation]: ...
    @abstractmethod
    def get_observation(self, obs_id: str) -> Observation: ...
    @abstractmethod
    def put_observation(self, obs: Observation) -> None: ...
    # config
    @abstractmethod
    def get_settings(self) -> OperationalSettings: ...
    @abstractmethod
    def put_settings(self, s: OperationalSettings) -> None: ...
    @abstractmethod
    def get_scenario(self) -> str: ...
    @abstractmethod
    def put_scenario(self, scenario_id: str) -> None: ...
    # runs & plans
    @abstractmethod
    def put_run(self, run: OptimisationRun) -> None: ...
    @abstractmethod
    def get_run(self, run_id: str) -> OptimisationRun: ...
    @abstractmethod
    def list_runs(self) -> list[OptimisationRun]: ...
    @abstractmethod
    def get_plan(self, plan_id: str) -> DispatchPlan: ...
    @abstractmethod
    def list_plans(self) -> list[DispatchPlan]: ...
    @abstractmethod
    def put_plan(self, plan: DispatchPlan, expected_version: int | None) -> DispatchPlan: ...
    @abstractmethod
    def commit_delivery(self, plan: DispatchPlan, plan_version: int,
                        locations: list[tuple[Location, int]]) -> None:
        """Atomically write the plan and the changed locations, each conditional on its version."""
    # audit & idempotency
    @abstractmethod
    def add_audit(self, ev: AuditEvent) -> None: ...
    @abstractmethod
    def list_audit(self, limit: int, offset: int, entity_id: str | None = None) -> tuple[list[AuditEvent], int]: ...
    @abstractmethod
    def get_idempotent(self, key: str) -> dict | None: ...
    @abstractmethod
    def put_idempotent(self, key: str, record: dict) -> bool:
        """Store only if absent. Returns False if the key already exists."""
    # agent workflows: execution history, kept across data resets like the audit log
    @abstractmethod
    def put_workflow(self, wf: Workflow) -> None: ...
    @abstractmethod
    def get_workflow(self, wf_id: str) -> Workflow: ...
    @abstractmethod
    def list_workflows(self, limit: int = 50) -> list[Workflow]: ...
    @abstractmethod
    def add_agent_event(self, ev: AgentEvent) -> None: ...
    @abstractmethod
    def list_agent_events(self, wf_id: str) -> list[AgentEvent]: ...

    # external sources: append-only refresh history plus the last good payload per source
    @abstractmethod
    def add_source_refresh(self, rec: SourceRefresh) -> None: ...
    @abstractmethod
    def list_source_refreshes(self, source_id: str, limit: int = 50) -> list[SourceRefresh]: ...
    @abstractmethod
    def get_source_state(self, source_id: str) -> SourceState | None: ...
    @abstractmethod
    def put_source_state(self, state: SourceState) -> None: ...

    # demand estimates: what the engine expected per site, scored later against new headcounts
    @abstractmethod
    def add_demand_estimates(self, items: list[DemandEstimate]) -> None: ...
    @abstractmethod
    def list_demand_estimates(self, limit: int = 5000) -> list[DemandEstimate]: ...

    @abstractmethod
    def reset(self, locations: list[Location], observations: list[Observation]) -> None: ...

    # -- multi-resource ledger. Stock records are version-checked; movements and issues are write-once.
    @abstractmethod
    def list_stock(self) -> list[StockRecord]: ...
    @abstractmethod
    def list_movements(self, limit: int = 500) -> list[StockMovement]: ...
    @abstractmethod
    def list_issues(self) -> list[IssueRecord]: ...
    @abstractmethod
    def commit_ledger(self, stocks: list[tuple[StockRecord, int | None]], movements: list[StockMovement],
                      issues: list[IssueRecord] | None = None, plan: tuple[DispatchPlan, int | None] | None = None,
                      locations: list[tuple[Location, int]] | None = None) -> None:
        """All-or-nothing: stock records (expected version, None = must not exist), new movements and issues,
        an optional plan write and optional location writes (the legacy blanket mirror)."""
    @abstractmethod
    def replace_stock(self, records: list[StockRecord], issues: list[IssueRecord], simulated: bool) -> None:
        """Demo reset only: replace the simulated (or real) stock records and issues. Movements are kept."""
    @abstractmethod
    def put_multi_run(self, run: MultiOptimisationRun) -> None: ...
    @abstractmethod
    def get_multi_run(self, run_id: str) -> MultiOptimisationRun: ...
    @abstractmethod
    def list_multi_runs(self) -> list[MultiOptimisationRun]: ...


LEDGER_TX_LIMIT = 100  # DynamoDB TransactWriteItems maximum


# ======================================================================= memory
class MemoryRepository(Repository):
    def __init__(self, state_file: str | None = None):
        self._lock = threading.RLock()
        self._file = state_file
        self.locations: dict[str, Location] = {}
        self.observations: dict[str, Observation] = {}
        self.settings = OperationalSettings()
        self.scenario = "LIVE"
        self.runs: dict[str, OptimisationRun] = {}
        self.plans: dict[str, DispatchPlan] = {}
        self.audit: list[AuditEvent] = []
        self.idem: dict[str, dict] = {}
        self.workflows: dict[str, Workflow] = {}
        self.agent_events: dict[str, list[AgentEvent]] = {}
        self.source_refreshes: dict[str, list[SourceRefresh]] = {}
        self.source_states: dict[str, SourceState] = {}
        self.demand_estimates: list[DemandEstimate] = []
        self.stock: dict[str, StockRecord] = {}
        self.movements: list[StockMovement] = []
        self.issues: dict[str, IssueRecord] = {}
        self.multi_runs: dict[str, MultiOptimisationRun] = {}
        if state_file and os.path.exists(state_file):
            self._load()

    # -- persistence helpers
    def _save(self) -> None:
        if not self._file:
            return
        os.makedirs(os.path.dirname(self._file) or ".", exist_ok=True)
        doc = {
            "locations": [x.model_dump(mode="json") for x in self.locations.values()],
            "observations": [x.model_dump(mode="json") for x in self.observations.values()],
            "settings": self.settings.model_dump(mode="json"), "scenario": self.scenario,
            "runs": [x.model_dump(mode="json") for x in self.runs.values()],
            "plans": [x.model_dump(mode="json") for x in self.plans.values()],
            "audit": [x.model_dump(mode="json") for x in self.audit[-2000:]],
            "workflows": [x.model_dump(mode="json") for x in self.workflows.values()],
            "agent_events": {k: [e.model_dump(mode="json") for e in v] for k, v in self.agent_events.items()},
            "source_refreshes": {k: [r.model_dump(mode="json") for r in v] for k, v in self.source_refreshes.items()},
            "source_states": {k: v.model_dump(mode="json") for k, v in self.source_states.items()},
            "demand_estimates": [x.model_dump(mode="json") for x in self.demand_estimates],
            "stock": [x.model_dump(mode="json") for x in self.stock.values()],
            "movements": [x.model_dump(mode="json") for x in self.movements],
            "issues": [x.model_dump(mode="json") for x in self.issues.values()],
            "multi_runs": [x.model_dump(mode="json") for x in self.multi_runs.values()],
        }
        tmp = self._file + ".tmp"
        with open(tmp, "w") as f:
            json.dump(doc, f)
        os.replace(tmp, self._file)

    def _load(self) -> None:
        with open(self._file) as f:  # type: ignore[arg-type]
            doc = json.load(f)
        self.locations = {x["id"]: Location(**x) for x in doc["locations"]}
        self.observations = {x["id"]: Observation(**x) for x in doc["observations"]}
        self.settings = OperationalSettings(**doc["settings"])
        self.scenario = doc["scenario"]
        self.runs = {x["id"]: OptimisationRun(**x) for x in doc["runs"]}
        self.plans = {x["id"]: DispatchPlan(**x) for x in doc["plans"]}
        self.audit = [AuditEvent(**x) for x in doc["audit"]]
        self.workflows = {x["id"]: Workflow(**x) for x in doc.get("workflows", [])}
        self.agent_events = {k: [AgentEvent(**e) for e in v] for k, v in doc.get("agent_events", {}).items()}
        self.source_refreshes = {k: [SourceRefresh(**r) for r in v] for k, v in doc.get("source_refreshes", {}).items()}
        self.source_states = {k: SourceState(**v) for k, v in doc.get("source_states", {}).items()}
        self.demand_estimates = [DemandEstimate(**x) for x in doc.get("demand_estimates", [])]
        self.stock = {x["id"]: StockRecord(**x) for x in doc.get("stock", [])}
        self.movements = [StockMovement(**x) for x in doc.get("movements", [])]
        self.issues = {x["id"]: IssueRecord(**x) for x in doc.get("issues", [])}
        self.multi_runs = {x["id"]: MultiOptimisationRun(**x) for x in doc.get("multi_runs", [])}

    def is_empty(self) -> bool:
        return not self.locations

    # -- locations
    def list_locations(self):
        with self._lock:
            return [x.model_copy(deep=True) for x in self.locations.values()]

    def get_location(self, loc_id):
        with self._lock:
            if loc_id not in self.locations:
                raise NotFoundError(f"location {loc_id} not found")
            return self.locations[loc_id].model_copy(deep=True)

    def _check_loc(self, loc: Location, expected_version: int | None):
        cur = self.locations.get(loc.id)
        if expected_version is not None and (cur is None or cur.version != expected_version):
            raise ConflictError(f"location {loc.id} was modified concurrently")

    def put_location(self, loc, expected_version):
        with self._lock:
            self._check_loc(loc, expected_version)
            new = loc.model_copy(update={"version": (expected_version or loc.version - 1) + 1})
            self.locations[loc.id] = new
            self._save()
            return new.model_copy(deep=True)

    # -- observations
    def list_observations(self, location_id=None):
        with self._lock:
            obs = [o for o in self.observations.values() if location_id is None or o.location_id == location_id]
            return sorted(obs, key=lambda o: o.observed_at, reverse=True)

    def get_observation(self, obs_id):
        with self._lock:
            if obs_id not in self.observations:
                raise NotFoundError(f"observation {obs_id} not found")
            return self.observations[obs_id].model_copy(deep=True)

    def put_observation(self, obs):
        with self._lock:
            self.observations[obs.id] = obs
            self._save()

    # -- config
    def get_settings(self):
        with self._lock:
            return self.settings.model_copy(deep=True)

    def put_settings(self, s):
        with self._lock:
            self.settings = s
            self._save()

    def get_scenario(self):
        return self.scenario

    def put_scenario(self, scenario_id):
        with self._lock:
            self.scenario = scenario_id
            self._save()

    # -- runs
    def put_run(self, run):
        with self._lock:
            self.runs[run.id] = run
            if len(self.runs) > 100:  # bounded history locally
                for k in sorted(self.runs, key=lambda k: self.runs[k].created_at)[:-100]:
                    del self.runs[k]
            self._save()

    def get_run(self, run_id):
        with self._lock:
            if run_id not in self.runs:
                raise NotFoundError(f"optimisation run {run_id} not found")
            return self.runs[run_id]

    def list_runs(self):
        with self._lock:
            return sorted(self.runs.values(), key=lambda r: r.created_at, reverse=True)

    # -- plans
    def get_plan(self, plan_id):
        with self._lock:
            if plan_id not in self.plans:
                raise NotFoundError(f"dispatch plan {plan_id} not found")
            return self.plans[plan_id].model_copy(deep=True)

    def list_plans(self):
        with self._lock:
            return sorted((p.model_copy(deep=True) for p in self.plans.values()), key=lambda p: p.created_at, reverse=True)

    def put_plan(self, plan, expected_version):
        with self._lock:
            cur = self.plans.get(plan.id)
            if expected_version is None:
                if cur is not None:
                    raise ConflictError(f"plan {plan.id} already exists")
                new = plan.model_copy(update={"version": 1})
            else:
                if cur is None or cur.version != expected_version:
                    raise ConflictError(f"plan {plan.id} was modified concurrently (expected v{expected_version})")
                new = plan.model_copy(update={"version": expected_version + 1})
            self.plans[plan.id] = new
            self._save()
            return new.model_copy(deep=True)

    def commit_delivery(self, plan, plan_version, locations):
        with self._lock:  # all-or-nothing under one lock
            cur = self.plans.get(plan.id)
            if cur is None or cur.version != plan_version:
                raise ConflictError("plan was modified concurrently")
            for loc, v in locations:
                self._check_loc(loc, v)
            for loc, v in locations:
                self.locations[loc.id] = loc.model_copy(update={"version": v + 1})
            self.plans[plan.id] = plan.model_copy(update={"version": plan_version + 1})
            self._save()

    # -- audit
    def add_audit(self, ev):
        with self._lock:
            self.audit.append(ev)
            self._save()

    def list_audit(self, limit, offset, entity_id=None):
        with self._lock:
            evs = [e for e in reversed(self.audit) if entity_id is None or e.entity_id == entity_id]
            return evs[offset:offset + limit], len(evs)

    # -- idempotency
    def get_idempotent(self, key):
        return self.idem.get(key)

    def put_idempotent(self, key, record):
        with self._lock:
            if key in self.idem:
                return False
            self.idem[key] = record
            return True

    # -- agent workflows
    _WF_KEEP = 50

    def put_workflow(self, wf):
        with self._lock:
            self.workflows[wf.id] = wf
            if len(self.workflows) > self._WF_KEEP:
                for k in sorted(self.workflows, key=lambda k: self.workflows[k].created_at)[:-self._WF_KEEP]:
                    del self.workflows[k]
                    self.agent_events.pop(k, None)
            self._save()

    def get_workflow(self, wf_id):
        with self._lock:
            if wf_id not in self.workflows:
                raise NotFoundError(f"workflow {wf_id} not found")
            return self.workflows[wf_id]

    def list_workflows(self, limit=50):
        with self._lock:
            return sorted(self.workflows.values(), key=lambda w: w.created_at, reverse=True)[:limit]

    def add_agent_event(self, ev):
        with self._lock:
            self.agent_events.setdefault(ev.workflow_id, []).append(ev)
            self._save()

    def list_agent_events(self, wf_id):
        with self._lock:
            return sorted(self.agent_events.get(wf_id, []), key=lambda e: e.seq)

    # -- external sources (kept across data resets)
    _SRC_KEEP = 500

    def add_source_refresh(self, rec):
        with self._lock:
            lst = self.source_refreshes.setdefault(rec.source_id, [])
            lst.append(rec)
            del lst[:-self._SRC_KEEP]
            self._save()

    def list_source_refreshes(self, source_id, limit=50):
        with self._lock:
            return sorted(self.source_refreshes.get(source_id, []), key=lambda r: r.started_at, reverse=True)[:limit]

    def get_source_state(self, source_id):
        with self._lock:
            st = self.source_states.get(source_id)
            return st.model_copy(deep=True) if st else None

    def put_source_state(self, state):
        with self._lock:
            self.source_states[state.source_id] = state.model_copy(deep=True)
            self._save()

    def add_demand_estimates(self, items):
        with self._lock:
            self.demand_estimates.extend(x.model_copy() for x in items)
            del self.demand_estimates[:-5000]
            self._save()

    def list_demand_estimates(self, limit=5000):
        with self._lock:
            return sorted(self.demand_estimates, key=lambda e: e.estimated_at)[-limit:]

    def reset(self, locations, observations):
        with self._lock:
            self.locations = {x.id: x for x in locations}
            self.observations = {x.id: x for x in observations}
            self.settings = OperationalSettings()
            self.scenario = "LIVE"
            self.runs, self.plans, self.idem = {}, {}, {}
            self.demand_estimates = []  # tied to the observations being replaced
            # audit history is append-only and survives a data reset
            self._save()

    # -- multi-resource ledger
    def list_stock(self):
        with self._lock:
            return [x.model_copy(deep=True) for x in self.stock.values()]

    def list_movements(self, limit=500):
        with self._lock:
            return sorted(self.movements, key=lambda m: m.at, reverse=True)[:limit]

    def list_issues(self):
        with self._lock:
            return sorted(self.issues.values(), key=lambda x: x.issued_at, reverse=True)

    def commit_ledger(self, stocks, movements, issues=None, plan=None, locations=None):
        # Same limit as DynamoDB's TransactWriteItems, so a change too large for DynamoDB also fails in tests.
        if len(stocks) + len(movements) + len(issues or []) + (plan is not None) + len(locations or []) > LEDGER_TX_LIMIT:
            raise ConflictError(f"ledger change too large for one transaction (max {LEDGER_TX_LIMIT} items)")
        with self._lock:  # validate everything first, then apply: all-or-nothing
            for rec, v in stocks:
                cur = self.stock.get(rec.id)
                if v is None and cur is not None:
                    raise ConflictError(f"stock record {rec.id} already exists")
                if v is not None and (cur is None or cur.version != v):
                    raise ConflictError(f"stock record {rec.id} was modified concurrently")
            ids = {m.id for m in self.movements}
            if any(m.id in ids for m in movements):
                raise ConflictError("movement already recorded")
            if any(x.id in self.issues for x in (issues or [])):
                raise ConflictError("issue already recorded")
            if plan is not None:
                pl, pv = plan
                cur = self.plans.get(pl.id)
                if (pv is None and cur is not None) or (pv is not None and (cur is None or cur.version != pv)):
                    raise ConflictError(f"plan {pl.id} was modified concurrently")
            for loc, v in locations or []:
                self._check_loc(loc, v)
            for rec, v in stocks:
                self.stock[rec.id] = rec.model_copy(update={"version": (v or 0) + 1})
            self.movements.extend(movements)
            del self.movements[:-20000]
            for x in issues or []:
                self.issues[x.id] = x
            if plan is not None:
                pl, pv = plan
                self.plans[pl.id] = pl.model_copy(update={"version": (pv or 0) + 1})
            for loc, v in locations or []:
                self.locations[loc.id] = loc.model_copy(update={"version": v + 1})
            self._save()

    def replace_stock(self, records, issues, simulated):
        with self._lock:
            self.stock = {k: v for k, v in self.stock.items() if v.simulated != simulated}
            self.stock.update({r.id: r for r in records})
            self.issues = {k: v for k, v in self.issues.items() if v.simulated != simulated}
            self.issues.update({x.id: x for x in issues})
            self._save()

    def put_multi_run(self, run):
        with self._lock:
            self.multi_runs[run.id] = run
            if len(self.multi_runs) > 100:
                for k in sorted(self.multi_runs, key=lambda k: self.multi_runs[k].created_at)[:-100]:
                    del self.multi_runs[k]
            self._save()

    def get_multi_run(self, run_id):
        with self._lock:
            if run_id not in self.multi_runs:
                raise NotFoundError(f"multi-resource run {run_id} not found")
            return self.multi_runs[run_id]

    def list_multi_runs(self):
        with self._lock:
            return sorted(self.multi_runs.values(), key=lambda r: r.created_at, reverse=True)


# ======================================================================= dynamodb
class DynamoRepository(Repository):
    """Single-table design.

    PK            SK                   item
    LOC           <loc_id>             Location            (version-conditional)
    OBS           <ts>#<obs_id>        Observation         (GSI-free: small pilot partition)
    CFG           SETTINGS | SCENARIO  configuration
    RUN           <run_id>             OptimisationRun
    PLAN          <plan_id>            DispatchPlan        (version-conditional)
    WF            <workflow_id>        agent Workflow
    WFEV#<wf_id>  <seq>                AgentEvent          (append-only, write-once)
    SRC#<source>  <ts>#<refresh_id>    SourceRefresh       (append-only, write-once)
    SRCSTATE      <source>             SourceState         (last good payload + failure count)
    AUDIT#<date>  <ts>#<event_id>      AuditEvent          (append-only)
    STOCK         <stock_id>           StockRecord         (version-conditional; one per site, resource, size)
    MOV           <ts>#<movement_id>   StockMovement       (append-only, write-once)
    ISSUE         <ts>#<issue_id>      IssueRecord         (aggregate counts, write-once)
    MRUN          <run_id>             MultiOptimisationRun
    IDEM          <key>                idempotency record  (TTL attribute ``expires``)
    """

    def __init__(self, table_name: str, region: str, client: Any | None = None):
        import boto3

        self.ddb = client or boto3.client("dynamodb", region_name=region)
        self.table = table_name
        from boto3.dynamodb.types import TypeDeserializer, TypeSerializer

        self._ser, self._de = TypeSerializer(), TypeDeserializer()

    # -- low level
    def _item(self, pk: str, sk: str, body: dict, version: int | None = None, **extra) -> dict:
        item = {"PK": pk, "SK": sk, "data": json.dumps(body, default=str), **extra}
        if version is not None:
            item["version"] = version
        return {k: self._ser.serialize(v) for k, v in item.items()}

    def _get(self, pk: str, sk: str) -> dict | None:
        r = self.ddb.get_item(TableName=self.table, Key={"PK": {"S": pk}, "SK": {"S": sk}}, ConsistentRead=True)
        return json.loads(r["Item"]["data"]["S"]) if "Item" in r else None

    def _query(self, pk: str, forward: bool = True, limit: int | None = None) -> list[dict]:
        out, kwargs = [], {"TableName": self.table, "KeyConditionExpression": "PK = :p",
                           "ExpressionAttributeValues": {":p": {"S": pk}}, "ScanIndexForward": forward}
        while True:
            r = self.ddb.query(**kwargs)
            out += [json.loads(i["data"]["S"]) for i in r["Items"]]
            if "LastEvaluatedKey" not in r or (limit and len(out) >= limit):
                return out
            kwargs["ExclusiveStartKey"] = r["LastEvaluatedKey"]

    def _put(self, pk, sk, body, version=None, expected_version=None, must_not_exist=False, **extra):
        kw: dict = {"TableName": self.table, "Item": self._item(pk, sk, body, version, **extra)}
        if must_not_exist:
            kw["ConditionExpression"] = "attribute_not_exists(PK)"
        elif expected_version is not None:
            kw["ConditionExpression"] = "version = :v"
            kw["ExpressionAttributeValues"] = {":v": {"N": str(expected_version)}}
        try:
            self.ddb.put_item(**kw)
        except self.ddb.exceptions.ConditionalCheckFailedException as exc:
            raise ConflictError(f"{pk}/{sk} was modified concurrently") from exc

    # -- locations
    def list_locations(self):
        return [Location(**d) for d in self._query("LOC")]

    def get_location(self, loc_id):
        d = self._get("LOC", loc_id)
        if d is None:
            raise NotFoundError(f"location {loc_id} not found")
        return Location(**d)

    def put_location(self, loc, expected_version):
        new = loc.model_copy(update={"version": (expected_version or loc.version - 1) + 1})
        self._put("LOC", loc.id, new.model_dump(mode="json"), new.version, expected_version)
        return new

    # -- observations
    def list_observations(self, location_id=None):
        obs = [Observation(**d) for d in self._query("OBS", forward=False)]
        return [o for o in obs if location_id is None or o.location_id == location_id]

    def get_observation(self, obs_id):
        for o in self.list_observations():
            if o.id == obs_id:
                return o
        raise NotFoundError(f"observation {obs_id} not found")

    def put_observation(self, obs):
        self._put("OBS", f"{obs.observed_at.isoformat()}#{obs.id}", obs.model_dump(mode="json"))

    # -- config
    def get_settings(self):
        d = self._get("CFG", "SETTINGS")
        return OperationalSettings(**d) if d else OperationalSettings()

    def put_settings(self, s):
        self._put("CFG", "SETTINGS", s.model_dump(mode="json"))

    def get_scenario(self):
        d = self._get("CFG", "SCENARIO")
        return d["id"] if d else "LIVE"

    def put_scenario(self, scenario_id):
        self._put("CFG", "SCENARIO", {"id": scenario_id})

    # -- runs
    def put_run(self, run):
        self._put("RUN", run.id, run.model_dump(mode="json"))

    def get_run(self, run_id):
        d = self._get("RUN", run_id)
        if d is None:
            raise NotFoundError(f"optimisation run {run_id} not found")
        return OptimisationRun(**d)

    def list_runs(self):
        return sorted((OptimisationRun(**d) for d in self._query("RUN")), key=lambda r: r.created_at, reverse=True)

    # -- plans
    def get_plan(self, plan_id):
        d = self._get("PLAN", plan_id)
        if d is None:
            raise NotFoundError(f"dispatch plan {plan_id} not found")
        return DispatchPlan(**d)

    def list_plans(self):
        return sorted((DispatchPlan(**d) for d in self._query("PLAN")), key=lambda p: p.created_at, reverse=True)

    def put_plan(self, plan, expected_version):
        if expected_version is None:
            new = plan.model_copy(update={"version": 1})
            self._put("PLAN", plan.id, new.model_dump(mode="json"), 1, must_not_exist=True)
        else:
            new = plan.model_copy(update={"version": expected_version + 1})
            self._put("PLAN", plan.id, new.model_dump(mode="json"), new.version, expected_version)
        return new

    def commit_delivery(self, plan, plan_version, locations):
        items = []
        newp = plan.model_copy(update={"version": plan_version + 1})
        items.append({"Put": {"TableName": self.table, "Item": self._item("PLAN", plan.id, newp.model_dump(mode="json"), newp.version),
                              "ConditionExpression": "version = :v",
                              "ExpressionAttributeValues": {":v": {"N": str(plan_version)}}}})
        for loc, v in locations:
            nl = loc.model_copy(update={"version": v + 1})
            items.append({"Put": {"TableName": self.table, "Item": self._item("LOC", loc.id, nl.model_dump(mode="json"), nl.version),
                                  "ConditionExpression": "version = :v",
                                  "ExpressionAttributeValues": {":v": {"N": str(v)}}}})
        try:
            self.ddb.transact_write_items(TransactItems=items)
        except self.ddb.exceptions.TransactionCanceledException as exc:
            raise ConflictError("delivery conflicted with a concurrent update; re-read and retry") from exc

    # -- audit
    def add_audit(self, ev):
        self._put(f"AUDIT#{ev.at.date().isoformat()}", f"{ev.at.isoformat()}#{ev.id}", ev.model_dump(mode="json"))

    def list_audit(self, limit, offset, entity_id=None):
        today = datetime.now(timezone.utc).date()
        from datetime import timedelta

        evs: list[AuditEvent] = []
        for d in range(14):  # recent two weeks
            evs += [AuditEvent(**x) for x in self._query(f"AUDIT#{(today - timedelta(days=d)).isoformat()}", forward=False)]
        if entity_id:
            evs = [e for e in evs if e.entity_id == entity_id]
        return evs[offset:offset + limit], len(evs)

    # -- idempotency
    def get_idempotent(self, key):
        return self._get("IDEM", key)

    def put_idempotent(self, key, record):
        import time

        try:
            self._put("IDEM", key, record, must_not_exist=True, expires=int(time.time()) + 86400)
            return True
        except ConflictError:
            return False

    # -- agent workflows (PK WF / WFEV#<id>)
    def put_workflow(self, wf):
        self._put("WF", wf.id, wf.model_dump(mode="json"))

    def get_workflow(self, wf_id):
        d = self._get("WF", wf_id)
        if d is None:
            raise NotFoundError(f"workflow {wf_id} not found")
        return Workflow(**d)

    def list_workflows(self, limit=50):
        return sorted((Workflow(**d) for d in self._query("WF")), key=lambda w: w.created_at, reverse=True)[:limit]

    def add_agent_event(self, ev):
        self._put(f"WFEV#{ev.workflow_id}", f"{ev.seq:05d}", ev.model_dump(mode="json"), must_not_exist=True)

    def list_agent_events(self, wf_id):
        return [AgentEvent(**d) for d in self._query(f"WFEV#{wf_id}")]

    # -- external sources (PK SRC#<id> / SRCSTATE)
    def add_source_refresh(self, rec):
        self._put(f"SRC#{rec.source_id}", f"{rec.started_at.isoformat()}#{rec.id}", rec.model_dump(mode="json"),
                  must_not_exist=True)

    def list_source_refreshes(self, source_id, limit=50):
        return [SourceRefresh(**d) for d in self._query(f"SRC#{source_id}", forward=False, limit=limit)[:limit]]

    def add_demand_estimates(self, items):
        for e in items:
            self._put("DEMAND", f"{e.estimated_at.isoformat()}#{e.id}", e.model_dump(mode="json"), must_not_exist=True)

    def list_demand_estimates(self, limit=5000):
        return [DemandEstimate(**d) for d in self._query("DEMAND", forward=False, limit=limit)[:limit]][::-1]

    def get_source_state(self, source_id):
        d = self._get("SRCSTATE", source_id)
        return SourceState(**d) if d else None

    def put_source_state(self, state):
        self._put("SRCSTATE", state.source_id, state.model_dump(mode="json"))

    def reset(self, locations, observations):
        for pk in ("LOC", "OBS", "RUN", "PLAN", "IDEM", "CFG", "DEMAND"):
            r = self.ddb.query(TableName=self.table, KeyConditionExpression="PK = :p",
                               ExpressionAttributeValues={":p": {"S": pk}}, ProjectionExpression="PK, SK")
            for it in r["Items"]:
                self.ddb.delete_item(TableName=self.table, Key={"PK": it["PK"], "SK": it["SK"]})
        for loc in locations:
            self._put("LOC", loc.id, loc.model_dump(mode="json"), loc.version)
        for o in observations:
            self.put_observation(o)

    # -- multi-resource ledger (STOCK / MOV / ISSUE / MRUN)
    def list_stock(self):
        return [StockRecord(**d) for d in self._query("STOCK")]

    def list_movements(self, limit=500):
        return [StockMovement(**d) for d in self._query("MOV", forward=False, limit=limit)][:limit]

    def list_issues(self):
        return [IssueRecord(**d) for d in self._query("ISSUE", forward=False)]

    def _cond_put(self, pk, sk, body, version, expected):
        item = {"TableName": self.table, "Item": self._item(pk, sk, body, version)}
        if expected is None:
            item["ConditionExpression"] = "attribute_not_exists(PK)"
        else:
            item["ConditionExpression"] = "version = :v"
            item["ExpressionAttributeValues"] = {":v": {"N": str(expected)}}
        return {"Put": item}

    def commit_ledger(self, stocks, movements, issues=None, plan=None, locations=None):
        items = []
        for rec, v in stocks:
            new = rec.model_copy(update={"version": (v or 0) + 1})
            items.append(self._cond_put("STOCK", rec.id, new.model_dump(mode="json"), new.version, v))
        for m in movements:
            items.append(self._cond_put("MOV", f"{m.at.isoformat()}#{m.id}", m.model_dump(mode="json"), None, None))
        for x in issues or []:
            items.append(self._cond_put("ISSUE", f"{x.issued_at.isoformat()}#{x.id}", x.model_dump(mode="json"),
                                        None, None))
        if plan is not None:
            pl, pv = plan
            new = pl.model_copy(update={"version": (pv or 0) + 1})
            items.append(self._cond_put("PLAN", pl.id, new.model_dump(mode="json"), new.version, pv))
        for loc, v in locations or []:
            nl = loc.model_copy(update={"version": v + 1})
            items.append(self._cond_put("LOC", loc.id, nl.model_dump(mode="json"), nl.version, v))
        if len(items) > LEDGER_TX_LIMIT:
            raise ConflictError(f"ledger change too large for one transaction (max {LEDGER_TX_LIMIT} items)")
        if not items:
            return
        try:
            self.ddb.transact_write_items(TransactItems=items)
        except self.ddb.exceptions.TransactionCanceledException as exc:
            raise ConflictError("ledger change conflicted with a concurrent update; re-read and retry") from exc

    def replace_stock(self, records, issues, simulated):
        for d in self._query("STOCK"):
            if d.get("simulated", True) == simulated:
                self.ddb.delete_item(TableName=self.table, Key={"PK": {"S": "STOCK"}, "SK": {"S": d["id"]}})
        for d in self._query("ISSUE"):
            if d.get("simulated", True) == simulated:
                self.ddb.delete_item(TableName=self.table, Key={"PK": {"S": "ISSUE"},
                                                                "SK": {"S": f"{IssueRecord(**d).issued_at.isoformat()}#{d['id']}"}})
        for r in records:
            self._put("STOCK", r.id, r.model_dump(mode="json"), r.version)
        for x in issues:
            self._put("ISSUE", f"{x.issued_at.isoformat()}#{x.id}", x.model_dump(mode="json"))

    def put_multi_run(self, run):
        self._put("MRUN", run.id, run.model_dump(mode="json"))

    def get_multi_run(self, run_id):
        d = self._get("MRUN", run_id)
        if d is None:
            raise NotFoundError(f"multi-resource run {run_id} not found")
        return MultiOptimisationRun(**d)

    def list_multi_runs(self):
        return sorted((MultiOptimisationRun(**d) for d in self._query("MRUN")), key=lambda r: r.created_at,
                      reverse=True)
