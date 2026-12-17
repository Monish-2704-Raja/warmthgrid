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
