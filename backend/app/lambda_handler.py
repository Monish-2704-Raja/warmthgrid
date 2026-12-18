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

import logging

from mangum import Mangum

from app.main import app

api = Mangum(app, lifespan="off")


def workflow(event, context):  # noqa: ARG001
    wf_id, user_id, role = str(event["workflow_id"]), str(event["user_id"]), str(event["role"])
    if not wf_id.startswith("WF-") or len(wf_id) > 20:
        raise ValueError("bad workflow id")
    wf = app.state.workflows.run_handed_off(wf_id, user_id, role)
    logging.getLogger("warmthgrid.worker").info("workflow finished", extra={"workflow_id": wf.id, "status": wf.status})
    return {"ok": True, "workflow_id": wf.id, "status": wf.status}


def scheduled(event, context):  # noqa: ARG001
    """EventBridge Scheduler target: refresh sources, snapshot to S3, alert by SNS (see app.services.cloud)."""
    from app.services.cloud import scheduled_run

    rule = str((event or {}).get("resources", ["scheduler"])[0]).rsplit("/", 1)[-1][:64]
    return scheduled_run(app.state.platform, app.state.sources, app.state.cloud,
                         f"eventbridge:{rule}:{(event or {}).get('id', 'unknown')}")
