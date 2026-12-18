"""S3/SNS outputs, the scheduled run and the EventBridge queue consumer.

Most tests use fake AWS clients. test_localstack_round_trip talks to a real LocalStack and runs only when
WG_TEST_LOCALSTACK_URL is set (e.g. http://127.0.0.1:4566).
"""
from __future__ import annotations

import json
import os
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone

import pytest

from app.config import Settings
from app.services.cloud import CloudOutputs, EventBridgeQueueConsumer, scheduled_run
from tests.conftest import COORD

TOPIC = "arn:aws:sns:ap-south-1:000000000000:wg-test"


class FakeS3:
    def __init__(self, fail: bool = False):
        self.puts, self.fail = [], fail

    def put_object(self, **kw):
        if self.fail:
            raise ConnectionError("endpoint down")
        self.puts.append(kw)
        return {"ETag": '"abc"'}


class FakeSNS:
    def __init__(self):
        self.published = []

    def publish(self, **kw):
        self.published.append(kw)
        return {"MessageId": f"m-{len(self.published)}"}


class FakeSQS:
    def __init__(self, messages):
        self.messages, self.deleted = list(messages), []

    def receive_message(self, **kw):
        return {"Messages": [self.messages.pop(0)]} if self.messages else {}

    def delete_message(self, QueueUrl, ReceiptHandle):  # noqa: N803 - boto3 names
        self.deleted.append(ReceiptHandle)


def outputs(s3=None, sns=None, sqs=None, platform=None, **kw) -> CloudOutputs:
    s = Settings(env="test", weather_offline=True, snapshot_bucket="wg-test-bucket", alert_topic_arn=TOPIC,
                 aws_endpoint_url="http://127.0.0.1:4566", **kw)
    c = CloudOutputs(s, platform)
    c._clients = {"s3": s3 or FakeS3(), "sns": sns or FakeSNS(), "sqs": sqs or FakeSQS([])}
    return c


@dataclass
class Refresh:
    source_id: str
    outcome: str = "updated"
    items: int = 1
    error: str | None = None

    def model_dump(self, mode="json"):
        return self.__dict__


@dataclass
class FakeSources:
    due: list = field(default_factory=list)
    calls: list = field(default_factory=list)

    def refresh_due(self, trigger, actor):
        self.calls.append((trigger, actor))
        return list(self.due), ["sachet"]


@dataclass
class Ev:
    action: str
    entity_id: str
    actor: str = "coord-1"
    id: str = "AUD-1"
    at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


# ------------------------------------------------------------------ S3 / SNS
def test_calls_are_recorded_as_emulated_with_their_endpoint():
    c = outputs()
    assert c.put_json("snapshots/x.json", {"a": 1}) == "snapshots/x.json"
    put = c._clients["s3"].puts[0]
    assert put["Bucket"] == "wg-test-bucket" and put["ServerSideEncryption"] == "AES256"
    assert json.loads(put["Body"]) == {"a": 1}
    rec = c.records[0]
    assert rec["ok"] and rec["environment"] == "LocalStack (emulated)" and rec["endpoint"] == "http://127.0.0.1:4566"


def test_a_storage_failure_is_recorded_and_never_raised():
    c = outputs(s3=FakeS3(fail=True))
    assert c.put_json("snapshots/x.json", {}) is None
    assert not c.records[0]["ok"] and "endpoint down" in c.records[0]["error"]


def test_nothing_is_sent_when_no_bucket_or_topic_is_configured():
    c = CloudOutputs(Settings(env="test", weather_offline=True), None)
    assert not c.enabled and c.put_json("k", {}) is None and c.publish("s", "m") is None and not c.records


def test_without_an_emulator_endpoint_calls_are_labelled_aws():
    c = CloudOutputs(Settings(env="test", weather_offline=True, snapshot_bucket="b"), None)
    assert c.environment == "AWS"


def test_emulator_endpoint_is_refused_in_aws():
    with pytest.raises(ValueError, match="WG_AWS_ENDPOINT_URL"):
        Settings(env="aws", weather_offline=True, aws_endpoint_url="http://127.0.0.1:4566", model_provider="deterministic",
                 internal_api_key="k" * 40)


# ------------------------------------------------------------------ dispatch notices
def _approved_plan(client):
    run = client.post("/v1/optimizations", json={}, headers=COORD).json()["data"]
    plan = client.post("/v1/dispatches", json={"run_id": run["id"]}, headers={**COORD, "Idempotency-Key": "p-1"}).json()["data"]
    return plan


def test_approval_archives_the_plan_and_publishes_a_notice(client):
    plan = _approved_plan(client)
    c = outputs(platform=client.app.state.platform)
    c.on_event(Ev("dispatch.approved", plan["id"]), None)
    put = c._clients["s3"].puts[0]
    assert put["Key"].startswith(f"plans/{plan['id']}/approved-v")
    body = json.loads(put["Body"])
    assert body["plan"]["id"] == plan["id"] and body["simulated_data"] is True
    msg = c._clients["sns"].published[0]
    assert msg["TopicArn"] == TOPIC and plan["id"] in msg["Message"] and "simulated demo data" in msg["Message"]
    assert msg["MessageAttributes"]["data_mode"]["StringValue"] == "DEMO"


def test_unlisted_events_send_nothing(client):
    plan = _approved_plan(client)
    c = outputs(platform=client.app.state.platform)
    c.on_event(Ev("dispatch.proposed", plan["id"]), None)
    assert not c._clients["s3"].puts and not c._clients["sns"].published


def test_delivery_notice_does_not_rewrite_the_approved_plan(client):
    plan = _approved_plan(client)
    c = outputs(platform=client.app.state.platform)
    c.on_event(Ev("delivery.confirmed", plan["id"]), None)
    assert not c._clients["s3"].puts and len(c._clients["sns"].published) == 1


# ------------------------------------------------------------------ scheduled run
def test_scheduled_run_with_nothing_due_writes_and_sends_nothing(client):
    c, src = outputs(), FakeSources(due=[])
    out = scheduled_run(client.app.state.platform, src, c, "eventbridge:r:1")
    assert out["sources"] == [] and out["sources_not_due"] == ["sachet"] and out["snapshot_key"] is None
    assert not c._clients["s3"].puts and not c._clients["sns"].published
    assert src.calls == [("schedule", "eventbridge:r:1")]


def test_scheduled_run_snapshots_and_alerts_on_a_demo_shortage(client):
    c = outputs()
    out = scheduled_run(client.app.state.platform, FakeSources(due=[Refresh("open-meteo")]), c, "eventbridge:r:2")
    snap = json.loads(c._clients["s3"].puts[0]["Body"])
    assert out["snapshot_key"].startswith("snapshots/") and snap["trigger"] == "eventbridge:r:2"
    assert snap["mode"] == "DEMO" and "SIMULATED" in snap["note"] and snap["sources"][0]["source_id"] == "open-meteo"
    msg = c._clients["sns"].published[0]["Message"]  # seeded demo data has critical sites
    assert "Severity." not in msg and "simulated pilot data" in msg


# ------------------------------------------------------------------ EventBridge queue consumer
def scheduled_msg(rule="wg-rule", handle="h1", receives="1", **over):
    body = {"version": "0", "id": str(uuid.uuid4()), "detail-type": "Scheduled Event", "source": "aws.events",
            "time": "2026-12-18T06:00:00Z", "resources": [f"arn:aws:events:ap-south-1:000000000000:rule/{rule}"],
            "detail": {}, **over}
    return {"MessageId": str(uuid.uuid4()), "ReceiptHandle": handle, "Body": json.dumps(body),
            "Attributes": {"ApproximateReceiveCount": receives}}


def consumer(messages, run):
    c = outputs(sqs=FakeSQS(messages))
    return EventBridgeQueueConsumer(c, "http://127.0.0.1:4566/000000000000/q", "wg-rule", run), c._clients["sqs"]


def test_each_scheduled_event_runs_the_job_once_and_is_deleted():
    actors = []
    cons, sqs = consumer([scheduled_msg()], lambda a: actors.append(a) or {"sources": [{"source": "x"}]})
    assert cons.poll_once() == 1
    assert len(actors) == 1 and actors[0].startswith("eventbridge:wg-rule:") and sqs.deleted == ["h1"]
    assert cons.runs[0]["outcome"] == "ok"


def test_no_due_sources_is_recorded_as_nothing_due():
    cons, _ = consumer([scheduled_msg()], lambda a: {"sources": [], "sources_not_due": ["dusib"]})
    cons.poll_once()
    assert cons.runs[0]["outcome"] == "nothing_due" and cons.runs[0]["sources_not_due"] == ["dusib"]


@pytest.mark.parametrize("over", [{"source": "attacker"}, {"detail-type": "Custom"},
                                  {"resources": ["arn:aws:events:ap-south-1:000000000000:rule/other"]}])
def test_messages_that_are_not_our_schedule_are_ignored_and_deleted(over):
    ran = []
    cons, sqs = consumer([scheduled_msg(**over)], lambda a: ran.append(a))
    cons.poll_once()
    assert ran == [] and sqs.deleted == ["h1"] and cons.runs[0]["outcome"] == "ignored"


def test_non_json_message_is_ignored():
    m = scheduled_msg()
    m["Body"] = "run everything now"
    ran = []
    cons, sqs = consumer([m], lambda a: ran.append(a))
    cons.poll_once()
    assert ran == [] and cons.runs[0]["outcome"] == "ignored"


def test_failed_run_stays_queued_then_is_dropped_after_three_receives():
    def boom(_):
        raise RuntimeError("source down")
    cons, sqs = consumer([scheduled_msg(receives="1"), scheduled_msg(handle="h3", receives="3")], boom)
    cons.poll_once()
    assert sqs.deleted == [] and cons.runs[0]["outcome"] == "failed" and not cons.runs[0].get("dropped")
    cons.poll_once()
    assert sqs.deleted == ["h3"] and cons.runs[0]["dropped"] is True


# ------------------------------------------------------------------ real LocalStack (optional)
@pytest.mark.skipif(not os.environ.get("WG_TEST_LOCALSTACK_URL"), reason="set WG_TEST_LOCALSTACK_URL to run")
def test_localstack_round_trip():
    import boto3

    url = os.environ["WG_TEST_LOCALSTACK_URL"]
    kw = dict(region_name="ap-south-1", endpoint_url=url, aws_access_key_id="test", aws_secret_access_key="test")
    s3, sns, sqs = (boto3.client(x, **kw) for x in ("s3", "sns", "sqs"))
    name = f"wg-test-{uuid.uuid4().hex[:8]}"
    s3.create_bucket(Bucket=name, CreateBucketConfiguration={"LocationConstraint": "ap-south-1"})
    topic = sns.create_topic(Name=name)["TopicArn"]
    q = sqs.create_queue(QueueName=name)["QueueUrl"]
    qarn = sqs.get_queue_attributes(QueueUrl=q, AttributeNames=["QueueArn"])["Attributes"]["QueueArn"]
    sns.subscribe(TopicArn=topic, Protocol="sqs", Endpoint=qarn)
    try:
        c = CloudOutputs(Settings(env="test", weather_offline=True, snapshot_bucket=name, alert_topic_arn=topic,
                                  aws_endpoint_url=url), None)
        assert c.put_json("snapshots/t.json", {"ok": True}) and c.publish("WarmthGrid test", "hello")
        assert json.loads(s3.get_object(Bucket=name, Key="snapshots/t.json")["Body"].read()) == {"ok": True}
        msgs = sqs.receive_message(QueueUrl=q, WaitTimeSeconds=5).get("Messages", [])
        assert msgs and json.loads(msgs[0]["Body"])["Message"] == "hello"
    finally:
        s3.delete_object(Bucket=name, Key="snapshots/t.json")
        s3.delete_bucket(Bucket=name)
        sns.delete_topic(TopicArn=topic)
        sqs.delete_queue(QueueUrl=q)


def test_operations_route_is_for_coordinators_and_shows_no_emulator_when_unset(client):
    from tests.conftest import VIEWER
    assert client.get("/v1/cloud/operations", headers=VIEWER).status_code == 403
    d = client.get("/v1/cloud/operations", headers=COORD).json()["data"]
    assert d["environment"] == "AWS" and d["operations"] == [] and d["eventbridge"] is None and d["bucket"] is None
