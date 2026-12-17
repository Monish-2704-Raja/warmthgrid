"""Make a local-only copy of the built SAM template for `sam local start-api` / `start-lambda`.

Run with SAM CLI's own Python (it parses CloudFormation tags):
    "$(dirname $(readlink -f $(which sam)))/../libexec/bin/python3" infra/local/make_local_template.py
It reads infra/.aws-sam/build/template.yaml (from `sam build`) and writes
infra/.aws-sam/build/template.local.yaml (git-ignored), where every function's settings point
at tools on this machine: DynamoDB Local (Docker, port 8010), `sam local start-lambda` (port 3001)
for the agent worker, and Ollama (port 11434). No AWS account or credentials are used, and the
deployable template.yaml is not changed.
"""
from __future__ import annotations

import secrets
import sys
from pathlib import Path

from samcli.yamlhelper import yaml_dump, yaml_parse

ROOT = Path(__file__).resolve().parents[2]
BUILT = ROOT / "infra" / ".aws-sam" / "build" / "template.yaml"
OUT = BUILT.with_name("template.local.yaml")
HOST = "host.docker.internal"  # Docker Desktop's name for this Mac, seen from a container


def demo_password() -> str:
    env = ROOT / "backend" / ".env"
    for line in env.read_text().splitlines() if env.exists() else []:
        if line.startswith("WG_DEMO_USER_PASSWORD="):
            return line.split("=", 1)[1].strip()
    sys.exit("backend/.env has no WG_DEMO_USER_PASSWORD: run the app locally once first (README)")


def main() -> None:
    if not BUILT.exists():
        sys.exit("run `sam build` in infra/ first")
    t = yaml_parse(BUILT.read_text())
    key = secrets.token_urlsafe(36)
    local = {
        "WG_ENV": "local",  # local endpoints are refused when WG_ENV=aws
        "WG_STORAGE": "dynamodb", "WG_TABLE_NAME": "warmthgrid-local",
        "WG_DYNAMODB_ENDPOINT": f"http://{HOST}:8010",
        "WG_AWS_REGION": "ap-south-1",
        "WG_INTERNAL_API_KEY": key, "WG_INTERNAL_API_KEY_SECRET_ARN": "", "WG_BOOTSTRAP_ADMIN_SECRET_ARN": "",
        "WG_SNAPSHOT_BUCKET": "", "WG_ALERT_TOPIC_ARN": "",
        "WG_MODEL_PROVIDER": "ollama", "WG_OLLAMA_HOST": f"http://{HOST}:11434",
        "WG_SEED_DEMO_USERS": "true", "WG_DEMO_USER_PASSWORD": demo_password(),
        "WG_LOG_LEVEL": "INFO",
        "AWS_ACCESS_KEY_ID": "local", "AWS_SECRET_ACCESS_KEY": "local",
    }
    t.setdefault("Globals", {}).setdefault("Function", {})["Environment"] = {"Variables": dict(local)}
    extra = {
        "ApiFunction": {"WG_WORKFLOW_FUNCTION_NAME": "WorkflowFunction", "WG_LAMBDA_ENDPOINT": f"http://{HOST}:3001"},
        "WorkflowFunction": {},
        "ScheduledFunction": {"WG_AGENT_MODE": "deterministic"},
    }
    for name, add in extra.items():
        props = t["Resources"][name]["Properties"]
        props["Environment"] = {"Variables": {**local, **add}}
        props.pop("ReservedConcurrentExecutions", None)
    OUT.write_text(yaml_dump(t))
    OUT.chmod(0o600)
    (OUT.parent / "local-internal-key.txt").write_text(key)  # for the web server's WG_INTERNAL_API_KEY
    print(f"wrote {OUT.relative_to(ROOT)} (git-ignored)")


if __name__ == "__main__":
    main()
