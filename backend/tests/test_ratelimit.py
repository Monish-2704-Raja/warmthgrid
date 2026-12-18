"""Shared sign-in rate limit: unit behaviour with a fake table, and two instances sharing one count on DynamoDB Local."""
from __future__ import annotations

import os
import uuid

import pytest
from botocore.exceptions import ClientError

from app.config import Settings
from app.main import build_limiter, dynamodb_client
from app.services.auth import ClientLimiter
from app.services.ratelimit import DynamoLimiter


class FakeTable:
    """Implements the one conditional ADD the limiter uses, like DynamoDB does."""

    def __init__(self):
        self.items, self.fail = {}, False

    def update_item(self, TableName, Key, UpdateExpression, ConditionExpression, ExpressionAttributeValues):
        if self.fail:
            raise ClientError({"Error": {"Code": "ResourceNotFoundException", "Message": "no table"}}, "UpdateItem")
        k = (Key["PK"]["S"], Key["SK"]["S"])
        n = self.items.get(k, {}).get("n")
        if n is not None and n >= int(ExpressionAttributeValues[":lim"]["N"]):
            raise ClientError({"Error": {"Code": "ConditionalCheckFailedException", "Message": ""}}, "UpdateItem")
        self.items[k] = {"n": (n or 0) + 1, "expires": int(ExpressionAttributeValues[":exp"]["N"])}


def limiter(table, clock, limit=3, window=60):
    return DynamoLimiter("t", table, limit, window, ClientLimiter(limit, window), clock=clock)


def test_limit_is_shared_between_instances():
    table, t = FakeTable(), [1000.0]
    a, b = limiter(table, lambda: t[0]), limiter(table, lambda: t[0])
    assert [a.hit("ip:1.2.3.4"), b.hit("ip:1.2.3.4"), a.hit("ip:1.2.3.4")] == [None, None, None]
    retry = b.hit("ip:1.2.3.4")          # fourth attempt, on the other instance
    assert retry is not None and 1 <= retry <= 61
    assert a.hit("ip:5.6.7.8") is None   # another client is unaffected


def test_window_resets_and_items_expire():
    table, t = FakeTable(), [1000.0]
    a = limiter(table, lambda: t[0])
    for _ in range(3):
        a.hit("k")
    assert a.hit("k") is not None
    t[0] += 60
    assert a.hit("k") is None
    assert all(v["expires"] > 1000 for v in table.items.values())


def test_no_ip_address_is_stored():
    table = FakeTable()
    limiter(table, lambda: 1000.0).hit("ip:203.0.113.9")
    assert not any("203.0.113.9" in pk or "203.0.113.9" in sk for pk, sk in table.items)


def test_table_failure_falls_back_to_local_limit_not_to_unlimited():
    table, t = FakeTable(), [1000.0]
    table.fail = True
    a = limiter(table, lambda: t[0])
    assert [a.hit("k") for _ in range(3)] == [None, None, None]
    assert a.hit("k") is not None and a.degraded


def test_dynamodb_storage_uses_the_shared_limiter():
    s = Settings(env="test", storage="dynamodb", dynamodb_endpoint="http://localhost:8010", weather_offline=True)
    assert isinstance(build_limiter(s), DynamoLimiter)
    assert isinstance(build_limiter(Settings(env="test", weather_offline=True)), ClientLimiter)


ENDPOINT = os.environ.get("WG_TEST_DYNAMODB_ENDPOINT")


@pytest.mark.skipif(not ENDPOINT, reason="DynamoDB Local not running (set WG_TEST_DYNAMODB_ENDPOINT)")
def test_two_instances_share_one_limit_on_dynamodb_local():
    table = f"wg-rl-{uuid.uuid4().hex[:8]}"
    s = Settings(env="test", storage="dynamodb", table_name=table, dynamodb_endpoint=ENDPOINT, weather_offline=True,
                 login_rate_limit=5, login_rate_window_s=60)
    ddb = dynamodb_client(s)
    ddb.create_table(TableName=table, BillingMode="PAY_PER_REQUEST",
                     AttributeDefinitions=[{"AttributeName": "PK", "AttributeType": "S"},
                                           {"AttributeName": "SK", "AttributeType": "S"}],
                     KeySchema=[{"AttributeName": "PK", "KeyType": "HASH"}, {"AttributeName": "SK", "KeyType": "RANGE"}])
    ddb.get_waiter("table_exists").wait(TableName=table)
    try:
        a, b = build_limiter(s), dynamodb_client(s) and build_limiter(s)
        results = [(a if i % 2 else b).hit("ip:198.51.100.7") for i in range(7)]
        assert results[:5] == [None] * 5 and all(r is not None for r in results[5:]), results
        assert not a.degraded and not b.degraded
    finally:
        ddb.delete_table(TableName=table)
