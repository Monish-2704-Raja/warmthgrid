"""Backup and restore, proven by restoring and then running the app on the restored data."""
from __future__ import annotations

import json
import os
import stat
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app, dynamodb_client
from app.ops import backup as B

from .conftest import COORD


def local_settings(d: Path, **kw) -> Settings:
    return Settings(env="test", weather_offline=True, agent_mode="deterministic", agent_inline=True, auth_mode="demo",
                    state_file=str(d / "state.json"), auth_state_file=str(d / "auth.json"),
                    message_state_file=str(d / "messages.json"), **kw)


def report(client, loc="T1", headcount=41):
    r = client.post("/v1/observations", headers=COORD,
                    json={"location_id": loc, "headcount": headcount, "notes": "backup test"})
    assert r.status_code in (200, 201), r.text
    return r.json()["data"]["id"]


def test_local_backup_restores_and_the_app_reads_it(tmp_path):
    live = tmp_path / "live"
    live.mkdir()
    s = local_settings(live)
    obs_id = report(TestClient(create_app(s)))

    out = B.make_backup(s, tmp_path / "backups")
    assert stat.S_IMODE(out.stat().st_mode) == 0o700
    assert all(stat.S_IMODE(p.stat().st_mode) == 0o600 for p in out.iterdir())
    assert B.verify(out)["files_ok"]

    target = tmp_path / "restored"
    m = json.loads((out / "manifest.json").read_text())
    assert B.restore_files(out, m, target)["read_back_matches"]
    with pytest.raises(SystemExit, match="refusing to overwrite"):
        B.restore_files(out, m, target)

    restored = TestClient(create_app(local_settings(target)))
    ids = [o["id"] for o in restored.get("/v1/observations", headers=COORD).json()["data"]]
    assert obs_id in ids


def test_a_damaged_backup_is_detected_and_not_restored(tmp_path):
    live = tmp_path / "live"
    live.mkdir()
    s = local_settings(live)
    report(TestClient(create_app(s)))
    out = B.make_backup(s, tmp_path / "backups")
    p = out / "state.json"
    os.chmod(p, 0o600)
    p.write_text(p.read_text().replace("backup test", "tampered!!!"))
    assert B.verify(out) == {"id": out.name, "storage": "memory", "files_ok": False, "bad_files": ["state.json"]}
    with pytest.raises(SystemExit, match="damaged"):
        B.main(["restore", str(out), "--state-dir", str(tmp_path / "x")])


def test_backup_refuses_when_nothing_is_configured(tmp_path):
    with pytest.raises(SystemExit, match="nothing to back up"):
        B.make_backup(Settings(env="test", weather_offline=True), tmp_path / "b")


ENDPOINT = os.environ.get("WG_TEST_DYNAMODB_ENDPOINT")


def _table(ddb, name):
    ddb.create_table(TableName=name, BillingMode="PAY_PER_REQUEST",
                     AttributeDefinitions=[{"AttributeName": "PK", "AttributeType": "S"},
                                           {"AttributeName": "SK", "AttributeType": "S"}],
                     KeySchema=[{"AttributeName": "PK", "KeyType": "HASH"}, {"AttributeName": "SK", "KeyType": "RANGE"}])
    ddb.get_waiter("table_exists").wait(TableName=name)


@pytest.mark.skipif(not ENDPOINT, reason="DynamoDB Local not running (set WG_TEST_DYNAMODB_ENDPOINT)")
def test_dynamodb_backup_restores_into_a_new_table_and_the_app_runs_on_it(tmp_path):
    src, dst = f"wg-bk-{uuid.uuid4().hex[:8]}", f"wg-rs-{uuid.uuid4().hex[:8]}"
    common = dict(env="test", weather_offline=True, agent_mode="deterministic", agent_inline=True, auth_mode="demo",
                  storage="dynamodb", dynamodb_endpoint=ENDPOINT)
    s = Settings(table_name=src, **common)
    ddb = dynamodb_client(s)
    _table(ddb, src)
    _table(ddb, dst)
    try:
        client = TestClient(create_app(s))          # seeds the table
        obs_id = report(client)
        ddb.put_item(TableName=src, Item={"PK": {"S": "RATE#abc"}, "SK": {"S": "W#0"}, "n": {"N": "3"}})

        out = B.make_backup(s, tmp_path / "backups", ddb)
        m = json.loads((out / "manifest.json").read_text())
        assert m["items"] > 20 and "RATE" not in m["counts_by_kind"]
        assert B.verify(out)["items_ok"]

        result = B.restore_dynamodb(ddb, out, m, dst)
        assert result == {"restored_items": m["items"], "expected_items": m["items"], "read_back_matches": True}
        with pytest.raises(SystemExit, match="refusing to restore"):
            B.restore_dynamodb(ddb, out, m, dst)

        restored = TestClient(create_app(Settings(table_name=dst, **common)))
        ids = [o["id"] for o in restored.get("/v1/observations", headers=COORD).json()["data"]]
        assert obs_id in ids
        assert restored.get("/v1/assessments", headers=COORD).status_code == 200
    finally:
        ddb.delete_table(TableName=src)
        ddb.delete_table(TableName=dst)
