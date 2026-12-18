"""DynamoDB repository against moto's in-process DynamoDB emulator."""
import os

import boto3
import pytest
from moto import mock_aws

from app.data.seed import build_seed
from app.domain.models import DispatchLine, DispatchPlan, DispatchStatus
from app.services.repository import ConflictError, DynamoRepository


@pytest.fixture
def ddb():
    os.environ.update(AWS_ACCESS_KEY_ID="testing", AWS_SECRET_ACCESS_KEY="testing", AWS_DEFAULT_REGION="ap-south-1")
    with mock_aws():
        c = boto3.client("dynamodb", region_name="ap-south-1")
        c.create_table(TableName="wg", BillingMode="PAY_PER_REQUEST",
                       AttributeDefinitions=[{"AttributeName": "PK", "AttributeType": "S"},
                                             {"AttributeName": "SK", "AttributeType": "S"}],
                       KeySchema=[{"AttributeName": "PK", "KeyType": "HASH"}, {"AttributeName": "SK", "KeyType": "RANGE"}])
        repo = DynamoRepository("wg", "ap-south-1", client=c)
        locs, obs = build_seed()
        repo.reset(locs, obs)
        yield repo


def test_roundtrip(ddb):
    assert len(ddb.list_locations()) == 17
    assert len(ddb.list_observations()) == 12
    assert ddb.get_scenario() == "LIVE"
    ddb.put_scenario("B")
    assert ddb.get_scenario() == "B"


def test_conditional_location_update(ddb):
    loc = ddb.get_location("D1")
    ddb.put_location(loc.model_copy(update={"stock": 10}), loc.version)
    with pytest.raises(ConflictError):
        ddb.put_location(loc.model_copy(update={"stock": 5}), loc.version)  # stale version
    assert ddb.get_location("D1").stock == 10


def test_transactional_delivery(ddb):
    from datetime import datetime, timezone

    plan = DispatchPlan(id="DSP-1", run_id="RUN-1", scenario_id="B", status=DispatchStatus.DISPATCHED,
                        created_at=datetime.now(timezone.utc), created_by="t",
                        lines=[DispatchLine(id="L01", source_id="D1", source_name="a", destination_id="T1",
                                            destination_name="b", quantity=5, distance_km=1.0)])
    plan = ddb.put_plan(plan, None)
    src, dst = ddb.get_location("D1"), ddb.get_location("T1")
    ddb.commit_delivery(plan, plan.version, [(src.model_copy(update={"stock": src.stock - 5}), src.version),
                                             (dst.model_copy(update={"stock": dst.stock + 5}), dst.version)])
    assert ddb.get_location("D1").stock == src.stock - 5
    # replaying with stale versions must fail atomically and change nothing
    with pytest.raises(ConflictError):
        ddb.commit_delivery(plan, plan.version, [(src.model_copy(update={"stock": 0}), src.version)])
    assert ddb.get_location("D1").stock == src.stock - 5


def test_idempotency_record_once(ddb):
    assert ddb.put_idempotent("k", {"fingerprint": "a", "result": 1})
    assert not ddb.put_idempotent("k", {"fingerprint": "b", "result": 2})
    assert ddb.get_idempotent("k")["fingerprint"] == "a"


def test_auth_store_roundtrip(ddb):
    from datetime import datetime, timedelta, timezone

    from app.domain.auth_models import SessionRecord, UserRecord
    from app.domain.models import Role
    from app.services.auth_store import DynamoAuthStore

    st = DynamoAuthStore("wg", "ap-south-1", client=ddb.ddb)
    now = datetime.now(timezone.utc)
    u = UserRecord(id="USR-1", email="a@example.org", name="A", role=Role.ADMIN, password_hash="x",
                   password_changed_at=now, created_at=now)
    st.create_user(u)
    with pytest.raises(ConflictError):  # email uniqueness enforced by the guard item
        st.create_user(u.model_copy(update={"id": "USR-2"}))
    assert st.get_user_by_email("A@example.org").id == "USR-1"
    st.update_user(u.model_copy(update={"name": "B"}), 1)
    with pytest.raises(ConflictError):
        st.update_user(u.model_copy(update={"name": "C"}), 1)  # stale version
    st.put_session(SessionRecord(token_hash="h1", user_id="USR-1", created_at=now, last_seen_at=now,
                                 expires_at=now + timedelta(hours=1)))
    assert [s.token_hash for s in st.list_sessions("USR-1")] == ["h1"]
    assert st.delete_user_sessions("USR-1") == 1 and st.get_session("h1") is None
    ddb.reset([], [])                       # operational reset never touches accounts
    assert st.get_user("USR-1").name == "B"


def test_multi_resource_ledger_on_dynamodb(ddb):
    """The full ledger lifecycle on the single-table design: migration, reserve, dispatch, receipt, conflicts."""
    from app.config import Settings
    from app.domain.models import Role
    from app.domain.resources import DeliveryReceipt, MultiOptimisationRequest, stock_id
    from app.engines.weather import WeatherService
    from app.services.platform import Platform, Principal

    pf = Platform(ddb, WeatherService(Settings(weather_offline=True)))
    assert len([r for r in ddb.list_stock() if r.resource_id == "blankets"]) == 10
    assert len(ddb.list_stock()) == 80 and len(ddb.list_issues()) == 5
    assert pf.resources.ensure_ledger() == {"blanket_records_migrated": 0, "simulated_records_seeded": 0}
    c = Principal("coord-1", Role.COORDINATOR)
    run = pf.resources.optimise(c, MultiOptimisationRequest(resources=["blankets", "jackets"]))
    assert ddb.get_multi_run(run.id).id == run.id
    plan = pf.resources.create_plan(c, run.id)
    plan = pf.approve(c, plan.id, plan.version, "ok")
    assert sum(r.reserved for r in ddb.list_stock()) == sum(ln.quantity for ln in plan.lines)
    plan = pf.issue(c, plan.id, plan.version)
    ln = plan.lines[0]
    plan = pf.resources.confirm(c, plan, ln.id, DeliveryReceipt(received_good=ln.quantity))
    kinds = {m.kind for m in ddb.list_movements(500)}
    assert {"MIGRATED", "RESERVE", "DISPATCH_OUT", "RECEIVE"} <= kinds
    r = next(x for x in ddb.list_stock() if x.id == stock_id("S1", "mats"))
    with pytest.raises(ConflictError):  # stale version is refused atomically
        ddb.commit_ledger([(r.model_copy(update={"on_hand": 1}), r.version - 1)], [])
    pf.reset_demo(Principal("admin", Role.ADMIN))
    assert sum(r.reserved for r in ddb.list_stock()) == 0 and len(ddb.list_issues()) == 5


def test_eight_resource_cold_wave_dispatch_fits_one_dynamodb_transaction(ddb):
    """Scenario B with all eight resources has 100+ lines. Approval and dispatch must each commit atomically
    within DynamoDB's 100-item transaction limit (dispatch once needed 140 items and failed on DynamoDB)."""
    from app.config import Settings
    from app.domain.models import DispatchStatus, Role
    from app.domain.resources import DeliveryReceipt, MultiOptimisationRequest
    from app.engines.weather import WeatherService
    from app.services.platform import Platform, Principal

    pf = Platform(ddb, WeatherService(Settings(weather_offline=True)))
    c = Principal("coord-1", Role.COORDINATOR)
    pf.set_scenario(c, "B")
    run = pf.resources.optimise(c, MultiOptimisationRequest())
    plan = pf.resources.create_plan(c, run.id)
    assert len(plan.lines) > 100 and len({ln.resource_id for ln in plan.lines}) == 8
    plan = pf.approve(c, plan.id, plan.version, "ok")
    plan = pf.issue(c, plan.id, plan.version)
    assert plan.status == DispatchStatus.DISPATCHED
    out = [m for m in ddb.list_movements(2000) if m.kind == "DISPATCH_OUT" and m.plan_id == plan.id]
    assert sorted(i for m in out for i in m.line_ids) == sorted(ln.id for ln in plan.lines)
    assert sum(m.quantity for m in out) == sum(ln.quantity for ln in plan.lines)
    ln = plan.lines[-1]
    plan = pf.resources.confirm(c, plan, ln.id, DeliveryReceipt(received_good=ln.quantity))
    assert plan.status == DispatchStatus.PARTIALLY_DELIVERED
