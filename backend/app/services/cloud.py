"""S3 and SNS outputs, and the scheduled run that EventBridge triggers.

Where these calls go:
* Local development: WG_AWS_ENDPOINT_URL points at LocalStack, an AWS emulator on this machine.
  Those resources are EMULATED; nothing reaches real AWS, and every record says so.
* AWS: the same code calls the real services with the function's IAM role (not deployed yet).

Nothing here may fail the action that caused it: a storage or notification failure is logged and
recorded, and the dispatch, refresh or approval carries on.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from collections import deque
from datetime import datetime, timezone

from app.config import Settings

log = logging.getLogger("warmthgrid.cloud")


def _now() -> datetime:
    return datetime.now(timezone.utc)


class CloudOutputs:
    """Writes snapshots and approved plans to S3 and publishes notices to SNS."""

    NOTIFY = {  # audit action -> SNS subject. Delivery to people (email/SMS) happens only if subscribed in AWS.
        "dispatch.approved": "Dispatch plan approved",
        "dispatch.dispatched": "Dispatch on the road",
        "delivery.confirmed": "Delivery confirmed",
    }

    def __init__(self, s: Settings, platform=None):
        self.s, self.platform = s, platform
        self.bucket, self.topic = s.snapshot_bucket, s.alert_topic_arn
        self.endpoint = s.aws_endpoint_url
        self.environment = "LocalStack (emulated)" if self.endpoint else "AWS"
        self.records: deque[dict] = deque(maxlen=200)
        self._clients: dict[str, object] = {}
        self._lock = threading.Lock()

    @property
    def enabled(self) -> bool:
        return bool(self.bucket or self.topic)

    def client(self, service: str):
        with self._lock:
            if service not in self._clients:
                import boto3
                from botocore.config import Config

                # LocalStack takes placeholder credentials; never send real ones to an emulator.
                creds = {"aws_access_key_id": "test", "aws_secret_access_key": "test"} if self.endpoint else {}
                self._clients[service] = boto3.client(
                    service, region_name=self.s.aws_region, endpoint_url=self.endpoint, **creds,
                    config=Config(connect_timeout=3, read_timeout=10, retries={"max_attempts": 2, "mode": "standard"}))
            return self._clients[service]

    def _record(self, service: str, op: str, target: str, ok: bool, ref: str | None = None, error: str | None = None):
        rec = {"at": _now().isoformat(), "service": service, "operation": op, "target": target, "ok": ok,
               "ref": ref, "error": error, "environment": self.environment, "endpoint": self.endpoint or "aws"}
        self.records.appendleft(rec)
        (log.info if ok else log.warning)("cloud call", extra=rec)
        return rec

    # ------------------------------------------------------------------ S3
    def put_json(self, key: str, obj) -> str | None:
        if not self.bucket:
            return None
        try:
            r = self.client("s3").put_object(Bucket=self.bucket, Key=key, Body=json.dumps(obj, default=str).encode(),
                                             ContentType="application/json", ServerSideEncryption="AES256")
            self._record("s3", "PutObject", f"s3://{self.bucket}/{key}", True, r.get("ETag", "").strip('"'))
            return key
        except Exception as exc:  # noqa: BLE001 - recorded, never raised
            self._record("s3", "PutObject", f"s3://{self.bucket}/{key}", False, error=type(exc).__name__ + ": " + str(exc)[:200])
            return None

    # ------------------------------------------------------------------ SNS
    def publish(self, subject: str, message: str, attributes: dict[str, str] | None = None) -> str | None:
        if not self.topic:
            return None
        try:
            r = self.client("sns").publish(
                TopicArn=self.topic, Subject=subject[:100], Message=message,
                MessageAttributes={k: {"DataType": "String", "StringValue": v} for k, v in (attributes or {}).items()})
            self._record("sns", "Publish", self.topic, True, r.get("MessageId"))
            return r.get("MessageId")
        except Exception as exc:  # noqa: BLE001
            self._record("sns", "Publish", self.topic, False, error=type(exc).__name__ + ": " + str(exc)[:200])
            return None

    # ------------------------------------------------------------------ audit listener
    FAILING_AFTER = 2   # consecutive failed refreshes before a source alert (one failure is often transient)

    def on_source(self, source_id: str, before: int, after: int, rec) -> None:
        """Alert once when a source starts failing, and once when it recovers. Not on every failed poll."""
        if before < self.FAILING_AFTER <= after and before + 1 == after:
            self.publish(f"WarmthGrid source failing: {source_id}",
                         f"{source_id} has failed {after} refreshes in a row. Last error: {rec.error}. "
                         "Its last good data is shown as stale, never as current. Check Data quality.",
                         {"kind": "source_failing", "source": source_id})
        elif before >= self.FAILING_AFTER and after == 0:
            self.publish(f"WarmthGrid source recovered: {source_id}",
                         f"{source_id} refreshed successfully after {before} failed attempts.",
                         {"kind": "source_recovered", "source": source_id})

    def on_event(self, ev, p) -> None:  # noqa: ARG002 - listener signature
        subject = self.NOTIFY.get(ev.action)
        if not subject or self.platform is None:
            return
        plan = self.platform.repo.get_plan(ev.entity_id)
        if ev.action == "dispatch.approved":  # the approved plan, exactly as approved, for the record
            self.put_json(f"plans/{plan.id}/approved-v{plan.version}.json",
                          {"plan": plan.model_dump(mode="json"), "approved_by": ev.actor, "audit_event": ev.id,
                           "simulated_data": plan.simulated})
        data = "simulated demo data" if plan.simulated else "live data"
        self.publish(f"WarmthGrid: {subject}",
                     f"{subject}: plan {plan.id}, {len(plan.lines)} movements, status {plan.status.value} ({data}). "
                     f"By {ev.actor} at {ev.at:%H:%M} UTC. Open WarmthGrid for details.",
                     {"action": ev.action, "plan_id": plan.id, "data_mode": "DEMO" if plan.simulated else "LIVE"})


def scheduled_run(platform, sources, cloud: CloudOutputs, actor: str) -> dict:
    """The scheduled job: refresh every source, snapshot the situation to S3, alert by SNS on bad nights.

    Run by the Lambda (EventBridge Scheduler in AWS) or, locally, by the EventBridge queue consumer.
    """
    refreshes, not_due = sources.refresh_due("schedule", actor)
    if not refreshes:  # nothing was due: no new data, so no new snapshot and no repeat alert
        log.info("scheduled run: no source due", extra={"actor": actor, "not_due": not_due})
        return {"ok": True, "snapshot_key": None, "alert_message_id": None, "severity": None,
                "sources": [], "sources_not_due": not_due}
    overview = platform.overview()
    _, assessments = platform.assessments()
    live = overview["mode"] == "LIVE"
    snapshot = {"generated_at": _now().isoformat(), "trigger": actor, "mode": overview["mode"], "overview": overview,
                "assessments": [a.model_dump(mode="json") for a in assessments],
                "sources": [r.model_dump(mode="json") for r in refreshes], "sources_not_due": not_due,
                "note": ("Real records only; unknown values are unknown." if live
                         else "Operational figures are SIMULATED pilot data.")}
    key = cloud.put_json(f"snapshots/{_now():%Y/%m/%d/%H%M%S}.json", snapshot)
    sev = getattr(overview["weather"]["severity"], "value", overview["weather"]["severity"])
    severe = sev == "SEVERE"
    alerted = None
    if severe or overview["critical_locations"] > 0:
        alerted = cloud.publish(
            "WarmthGrid cold-night alert",
            f"Tonight min {overview['weather']['tonight_min_c']} °C ({sev}). "
            f"{overview['shortage_locations']} sites short, {overview['people_without_blankets']} people without "
            f"blankets ({'live data' if live else 'simulated pilot data'}). Review the dispatch plan in WarmthGrid.",
            {"action": "cold_night_alert", "data_mode": overview["mode"]})
    log.info("scheduled run complete", extra={"snapshot_key": key, "severe": severe, "actor": actor})
    return {"ok": True, "snapshot_key": key, "alert_message_id": alerted, "severity": sev,
            "sources": [{"source": r.source_id, "outcome": r.outcome, "items": r.items, "error": r.error}
                        for r in refreshes], "sources_not_due": not_due}


class EventBridgeQueueConsumer:
    """Local stand-in for the Lambda target: an EventBridge schedule rule delivers to an SQS queue, and this
    runs the scheduled job once per delivered event. It never runs the job on its own timer.

    Only messages that are EventBridge "Scheduled Event"s from the expected rule are acted on; anything else is
    recorded and deleted. A failing run is left on the queue and retried; after 3 receives it is dropped and
    recorded as failed.
    """

    def __init__(self, cloud: CloudOutputs, queue_url: str, rule_name: str, run):
        self.cloud, self.queue_url, self.rule_name, self.run = cloud, queue_url, rule_name, run
        self.runs: deque[dict] = deque(maxlen=100)
        self._stop = threading.Event()
        self.thread = threading.Thread(target=self._loop, name="eventbridge-consumer", daemon=True)

    def start(self):
        self.thread.start()
        return self

    def stop(self):
        self._stop.set()

    def _loop(self):
        backoff = 2.0
        while not self._stop.is_set():
            try:
                self.poll_once(wait_s=10)
                backoff = 2.0
            except Exception as exc:  # noqa: BLE001 - emulator down: say so, back off, keep trying
                log.warning("eventbridge queue unreachable", extra={"error": str(exc)[:200], "retry_in_s": backoff})
                self._stop.wait(backoff)
                backoff = min(backoff * 2, 60.0)

    def poll_once(self, wait_s: int = 0) -> int:
        sqs = self.cloud.client("sqs")
        r = sqs.receive_message(QueueUrl=self.queue_url, MaxNumberOfMessages=1, WaitTimeSeconds=wait_s,
                                VisibilityTimeout=120, AttributeNames=["ApproximateReceiveCount"])
        handled = 0
        for m in r.get("Messages", []):
            handled += 1
            self._handle(sqs, m)
        return handled

    def _handle(self, sqs, m: dict) -> None:
        started = time.monotonic()
        rec = {"received_at": _now().isoformat(), "message_id": m["MessageId"], "environment": self.cloud.environment}
        try:
            ev = json.loads(m["Body"])
        except json.JSONDecodeError:
            ev = {}
        rule_ok = any(str(x).endswith(f":rule/{self.rule_name}") for x in ev.get("resources", []))
        if ev.get("source") != "aws.events" or ev.get("detail-type") != "Scheduled Event" or not rule_ok:
            rec.update(outcome="ignored", reason="not a Scheduled Event from the expected rule")
            sqs.delete_message(QueueUrl=self.queue_url, ReceiptHandle=m["ReceiptHandle"])
            self.runs.appendleft(rec)
            log.warning("ignored queue message", extra=rec)
            return
        rec.update(event_id=ev.get("id"), event_time=ev.get("time"), rule=self.rule_name)
        try:
            result = self.run(f"eventbridge:{self.rule_name}:{ev.get('id')}")
            rec.update(outcome="ok" if result.get("sources") else "nothing_due", snapshot_key=result.get("snapshot_key"),
                       sources=result.get("sources"), sources_not_due=result.get("sources_not_due"))
            sqs.delete_message(QueueUrl=self.queue_url, ReceiptHandle=m["ReceiptHandle"])
        except Exception as exc:  # noqa: BLE001
            count = int(m.get("Attributes", {}).get("ApproximateReceiveCount", "1"))
            rec.update(outcome="failed", error=type(exc).__name__ + ": " + str(exc)[:200], attempt=count)
            if count >= 3:  # give up on this event; the next scheduled event will run again
                sqs.delete_message(QueueUrl=self.queue_url, ReceiptHandle=m["ReceiptHandle"])
                rec["dropped"] = True
            log.exception("scheduled run from eventbridge failed", extra={"event_id": ev.get("id")})
        rec["duration_s"] = round(time.monotonic() - started, 2)
        self.runs.appendleft(rec)
