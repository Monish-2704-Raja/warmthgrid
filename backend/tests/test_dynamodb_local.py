"""The real DynamoDB code path against DynamoDB Local (AWS's official local edition, run in Docker).

Skipped unless WG_TEST_DYNAMODB_ENDPOINT points at a running DynamoDB Local, e.g.
    docker compose -f infra/local/docker-compose.yml up -d dynamodb-local
    WG_TEST_DYNAMODB_ENDPOINT=http://localhost:8010 pytest tests/test_dynamodb_local.py
Each test uses a fresh, uniquely named table and deletes it afterwards.
"""
import os
import urllib.request
import uuid

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.data.seed import build_seed
from app.engines.weather import WeatherService
from app.main import create_app, dynamodb_client
from app.services.auth_store import DynamoAuthStore
from app.services.messaging import DynamoMessageStore
from app.services.repository import DynamoRepository
from tests.conftest import COORD
from tests import test_api

ENDPOINT = os.environ.get("WG_TEST_DYNAMODB_ENDPOINT")


def _reachable(url: str | None) -> bool:
    if not url:
        return False
    try:
        urllib.request.urlopen(url, timeout=2)  # noqa: S310 - local test endpoint
    except Exception as exc:  # DynamoDB Local answers a bare GET with HTTP 400: that still means "up"
        return getattr(exc, "code", None) is not None
    return True


pytestmark = pytest.mark.skipif(not _reachable(ENDPOINT), reason="DynamoDB Local not running")


@pytest.fixture
def local_client():
    table = f"wg-test-{uuid.uuid4().hex[:8]}"
    s = Settings(weather_offline=True, agent_mode="deterministic", env="test", auth_mode="demo",
                 storage="dynamodb", table_name=table, dynamodb_endpoint=ENDPOINT, agent_inline=True)
    ddb = dynamodb_client(s)
    ddb.create_table(TableName=table, BillingMode="PAY_PER_REQUEST",
                     AttributeDefinitions=[{"AttributeName": "PK", "AttributeType": "S"},
                                           {"AttributeName": "SK", "AttributeType": "S"}],
                     KeySchema=[{"AttributeName": "PK", "KeyType": "HASH"}, {"AttributeName": "SK", "KeyType": "RANGE"}])
    ddb.get_waiter("table_exists").wait(TableName=table)
    repo = DynamoRepository(table, s.aws_region, client=ddb)
    locs, obs = build_seed()
    repo.reset(locs, obs)
    app = create_app(s, repo, WeatherService(s), DynamoAuthStore(table, s.aws_region, client=ddb),
                     DynamoMessageStore(table, s.aws_region, client=ddb))
    try:
        yield TestClient(app), repo
    finally:
        ddb.delete_table(TableName=table)


def test_complete_coordinator_workflow_on_dynamodb_local(local_client):
    client, _ = local_client
    test_api.test_complete_workflow(client)  # the same 10-step test the in-memory store passes


def test_agent_run_events_and_proposal_persist_in_dynamodb_local(local_client):
    client, repo = local_client
    r = client.post("/v1/agent/workflows", json={"goal": "street sites"}, headers=COORD)
    assert r.status_code == 202, r.text
    wf = r.json()["data"]
    assert wf["status"] in ("verified", "verified_with_warnings")
    detail = client.get(f"/v1/agent/workflows/{wf['id']}").json()["data"]
    kinds = [e["kind"] for e in detail["events"]]
    assert kinds[0] == "step_started" and kinds.count("step_finished") == 4
    assert [e["seq"] for e in detail["events"]] == sorted(e["seq"] for e in detail["events"])
    assert repo.get_workflow(wf["id"]).verification is not None  # read straight from the table
    plan = client.post(f"/v1/agent/workflows/{wf['id']}/propose", headers=COORD)
    assert plan.status_code == 201, plan.text
    assert client.post(f"/v1/agent/workflows/{wf['id']}/propose", headers=COORD).status_code == 409


def test_multi_resource_ledger_on_dynamodb_local(local_client):
    """The multi-resource ledger lifecycle (migration, reserve, dispatch, receipt, stale-version conflict, reset)
    on real DynamoDB Local: the same assertions as the moto test, against AWS's own local engine."""
    from tests.test_dynamo import test_multi_resource_ledger_on_dynamodb
    _, repo = local_client
    test_multi_resource_ledger_on_dynamodb(repo)



def test_multi_resource_short_delivery_over_http_on_dynamodb_local(local_client):
    """Multi-item dispatch through the API on DynamoDB Local: approve, dispatch, short receipt, reconcile as lost."""
    from tests.test_multi_resource import test_api_end_to_end
    client, _ = local_client
    test_api_end_to_end(client)


def test_eight_resource_cold_wave_dispatch_on_dynamodb_local(local_client):
    from tests.test_dynamo import test_eight_resource_cold_wave_dispatch_fits_one_dynamodb_transaction
    _, repo = local_client
    test_eight_resource_cold_wave_dispatch_fits_one_dynamodb_transaction(repo)
