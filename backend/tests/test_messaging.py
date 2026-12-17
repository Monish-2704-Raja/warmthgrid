"""Team messaging: role-scoped channels, unread counts, deletion rules, input hygiene,
rate limiting, and automatic dispatch notices."""
from tests.conftest import COORD, FIELD, VIEWER

ADMIN = {"X-Demo-Role": "admin", "X-Demo-User": "admin-1"}


def chans(client, h):
    return {c["name"]: c for c in client.get("/v1/channels", headers=h).json()["data"]}


def test_channels_are_scoped_by_role(client):
    assert set(chans(client, VIEWER)) == {"operations"}
    assert set(chans(client, FIELD)) == {"operations", "field-reports"}
    assert set(chans(client, COORD)) == {"operations", "field-reports", "coordinators"}
    assert chans(client, VIEWER)["operations"]["can_post"] is False
    # a channel you can't read is indistinguishable from one that doesn't exist
    assert client.get("/v1/channels/CH-coordinators/messages", headers=FIELD).status_code == 404


def test_post_read_unread_flow(client):
    r = client.post("/v1/channels/CH-field-reports/messages", headers=FIELD,
                    json={"body": "Flyover at Sarai Kale Khan: 30 people, 5 blankets.", "ref": {"type": "location", "id": "T1"}})
    assert r.status_code == 201 and r.json()["data"]["ref"]["id"] == "T1"
    assert chans(client, COORD)["field-reports"]["unread"] == 1
    assert chans(client, FIELD)["field-reports"]["unread"] == 0      # your own message isn't unread
    client.post("/v1/channels/CH-field-reports/read", headers=COORD)
    assert chans(client, COORD)["field-reports"]["unread"] == 0


def test_viewer_cannot_post_and_body_is_validated(client):
    assert client.post("/v1/channels/CH-operations/messages", headers=VIEWER, json={"body": "hi"}).status_code == 403
    assert client.post("/v1/channels/CH-operations/messages", headers=COORD, json={"body": "   "}).status_code == 400
    assert client.post("/v1/channels/CH-operations/messages", headers=COORD, json={"body": "x" * 2001}).status_code == 400
    r = client.post("/v1/channels/CH-operations/messages", headers=COORD, json={"body": "ok‮gnp.exe\x07"})
    assert r.json()["data"]["body"] == "okgnp.exe"                     # bidi override and control chars stripped
    assert client.post("/v1/channels/CH-operations/messages", headers=COORD,
                       json={"body": "x", "ref": {"type": "location", "id": "../etc"}}).status_code == 400


def test_delete_rules_and_audit(client, repo):
    mid = client.post("/v1/channels/CH-operations/messages", headers=FIELD, json={"body": "wrong site"}).json()["data"]["id"]
    assert client.post(f"/v1/channels/CH-operations/messages/{mid}/delete", headers=COORD).status_code == 403
    r = client.post(f"/v1/channels/CH-operations/messages/{mid}/delete", headers=FIELD)
    assert r.status_code == 200 and r.json()["data"]["deleted"] and r.json()["data"]["body"] == ""
    listed = client.get("/v1/channels/CH-operations/messages", headers=VIEWER).json()["data"]
    assert next(m for m in listed if m["id"] == mid)["body"] == ""
    assert any(e.action == "message.deleted" for e in repo.audit)


def test_admin_creates_channel_with_valid_name(client):
    body = {"name": "south-delhi", "topic": "South zone", "read_roles": ["coordinator"], "post_roles": ["coordinator"]}
    assert client.post("/v1/channels", headers=COORD, json=body).status_code == 403
    assert client.post("/v1/channels", headers=ADMIN, json=body).status_code == 201
    assert client.post("/v1/channels", headers=ADMIN, json=body).status_code == 409
    assert client.post("/v1/channels", headers=ADMIN, json={**body, "name": "<script>"}).status_code == 400


def test_rate_limit(client):
    codes = [client.post("/v1/channels/CH-operations/messages", headers=COORD, json={"body": f"m{i}"}).status_code
             for i in range(32)]
    assert codes.count(201) == 30 and codes[-1] == 429


def test_pagination_cursor(client):
    for i in range(5):
        client.post("/v1/channels/CH-coordinators/messages", headers=COORD, json={"body": f"n{i}"})
    r = client.get("/v1/channels/CH-coordinators/messages?limit=2", headers=COORD).json()
    assert [m["body"] for m in r["data"]] == ["n3", "n4"] and r["meta"]["next_before"]
    r2 = client.get("/v1/channels/CH-coordinators/messages", params={"limit": 2, "before": r["meta"]["next_before"]},
                    headers=COORD).json()
    assert [m["body"] for m in r2["data"]] == ["n1", "n2"]
    assert client.get("/v1/channels/CH-coordinators/messages?before=x' OR 1=1", headers=COORD).status_code == 400


def test_dispatch_events_post_system_messages(client):
    run = client.post("/v1/optimizations", headers=COORD, json={}).json()["data"]
    client.post("/v1/dispatches", headers=COORD, json={"run_id": run["id"]})
    msgs = client.get("/v1/channels/CH-operations/messages", headers=VIEWER).json()["data"]
    sysm = [m for m in msgs if m["kind"] == "system"]
    assert sysm and "proposed dispatch plan" in sysm[-1]["body"] and sysm[-1]["ref"]["type"] == "dispatch"
    assert client.post(f"/v1/channels/CH-operations/messages/{sysm[-1]['id']}/delete", headers=ADMIN).status_code == 403
