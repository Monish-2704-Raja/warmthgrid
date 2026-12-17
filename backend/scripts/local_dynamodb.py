"""Create the WarmthGrid table in DynamoDB Local (AWS's official local edition).

Same keys and TTL as infra/template.yaml. Refuses any endpoint that is not on this machine,
so it can never create or change a table in a real AWS account.

    docker compose -f infra/local/docker-compose.yml up -d dynamodb-local
    python -m scripts.local_dynamodb --endpoint http://localhost:8010 --table warmthgrid-local
"""
from __future__ import annotations

import argparse
import os
import sys
from urllib.parse import urlparse

LOCAL_HOSTS = {"localhost", "127.0.0.1", "host.docker.internal", "dynamodb-local"}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--endpoint", default="http://localhost:8010")
    ap.add_argument("--table", default="warmthgrid-local")
    ap.add_argument("--region", default="ap-south-1")
    ap.add_argument("--reset", action="store_true", help="delete and recreate the table (local data only)")
    a = ap.parse_args()
    if urlparse(a.endpoint).hostname not in LOCAL_HOSTS:
        print(f"refusing non-local endpoint {a.endpoint}", file=sys.stderr)
        return 2
    os.environ.setdefault("AWS_ACCESS_KEY_ID", "local")
    os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "local")
    import boto3

    ddb = boto3.client("dynamodb", region_name=a.region, endpoint_url=a.endpoint)
    names = ddb.list_tables()["TableNames"]
    if a.table in names and a.reset:
        ddb.delete_table(TableName=a.table)
        ddb.get_waiter("table_not_exists").wait(TableName=a.table)
        names.remove(a.table)
    if a.table not in names:
        ddb.create_table(
            TableName=a.table, BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": "PK", "AttributeType": "S"},
                                  {"AttributeName": "SK", "AttributeType": "S"}],
            KeySchema=[{"AttributeName": "PK", "KeyType": "HASH"}, {"AttributeName": "SK", "KeyType": "RANGE"}])
        ddb.get_waiter("table_exists").wait(TableName=a.table)
        ddb.update_time_to_live(TableName=a.table,
                                TimeToLiveSpecification={"AttributeName": "expires", "Enabled": True})
        print(f"created {a.table} at {a.endpoint}")
    else:
        print(f"{a.table} already exists at {a.endpoint}")
    print("tables:", ddb.list_tables()["TableNames"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
