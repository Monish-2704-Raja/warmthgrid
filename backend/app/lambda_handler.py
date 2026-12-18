"""AWS Lambda entry points.

* ``api``       – API Gateway (HTTP API) → FastAPI via Mangum.
* ``workflow``  – agent-run worker. The API saves a run and invokes this
                  function asynchronously (runs outlast API Gateway's 30 s
                  limit). Only IAM principals with lambda:InvokeFunction can call it.
* ``scheduled`` – EventBridge schedule: refresh every enabled source (Open-Meteo, SACHET, DUSIB), store a
                  situation snapshot in S3, and publish an SNS alert when the
                  night is classed SEVERE or new shortages appear.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone

from mangum import Mangum

from app.config import get_settings
from app.main import app

api = Mangum(app, lifespan="off")
log = logging.getLogger("warmthgrid.scheduled")


def workflow(event, context):  # noqa: ARG001
    wf_id, user_id, role = str(event["workflow_id"]), str(event["user_id"]), str(event["role"])
    if not wf_id.startswith("WF-") or len(wf_id) > 20:
        raise ValueError("bad workflow id")
    wf = app.state.workflows.run_handed_off(wf_id, user_id, role)
    logging.getLogger("warmthgrid.worker").info("workflow finished", extra={"workflow_id": wf.id, "status": wf.status})
    return {"ok": True, "workflow_id": wf.id, "status": wf.status}


def scheduled(event, context):  # noqa: ARG001
    import boto3

    s = get_settings()
    pf = app.state.platform
    refreshes = app.state.sources.refresh_all("schedule")  # Open-Meteo, SACHET, DUSIB (if enabled)
    pf.weather.live()
    overview = pf.overview()
    _, assessments = pf.assessments()
    snapshot = {"generated_at": datetime.now(timezone.utc).isoformat(), "overview": overview,
                "assessments": [a.model_dump(mode="json") for a in assessments],
                "note": "Operational figures are SIMULATED pilot data."}
    body = json.dumps(snapshot, default=str)
    key = None
    if s.snapshot_bucket:
        key = f"snapshots/{datetime.now(timezone.utc):%Y/%m/%d/%H%M%S}.json"
        boto3.client("s3", region_name=s.aws_region).put_object(
            Bucket=s.snapshot_bucket, Key=key, Body=body.encode(), ContentType="application/json",
            ServerSideEncryption="AES256")
    severe = overview["weather"]["severity"] == "SEVERE"
    if s.alert_topic_arn and (severe or overview["critical_locations"] > 0):
        boto3.client("sns", region_name=s.aws_region).publish(
            TopicArn=s.alert_topic_arn, Subject="WarmthGrid cold-night alert"[:100],
            Message=(f"Tonight min {overview['weather']['tonight_min_c']} °C ({overview['weather']['severity']}). "
                     f"{overview['shortage_locations']} sites short, {overview['people_without_blankets']} people "
                     f"without blankets (simulated pilot data). Review the dispatch plan in WarmthGrid."))
    log.info("scheduled refresh complete", extra={"snapshot_key": key, "severe": severe})
    return {"ok": True, "snapshot_key": key, "severity": overview["weather"]["severity"],
            "sources": [{"source": r.source_id, "outcome": r.outcome, "items": r.items, "error": r.error}
                        for r in refreshes]}
