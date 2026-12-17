"""Storage for accounts, sessions and login challenges.

Kept apart from the operational repository so restoring the demo dataset never
touches accounts. Session and challenge tokens are stored only as SHA-256
hashes: a leaked table does not yield usable session cookies.

DynamoDB layout (same single table, distinct partitions):

    PK                 SK             item
    USER               <user_id>      UserRecord          (version-conditional)
    USEREMAIL          <email>        {"user_id": ...}    (uniqueness guard)
    SESSION            <token_hash>   SessionRecord       (TTL ``expires``)
    USESS#<user_id>    <token_hash>   pointer for listing a user's sessions
    CHALLENGE          <token_hash>   ChallengeRecord     (TTL ``expires``)
"""
from __future__ import annotations

import json
import os
import threading
from abc import ABC, abstractmethod
from typing import Any

from app.domain.auth_models import ChallengeRecord, SessionRecord, UserRecord
from app.services.repository import ConflictError


class AuthStore(ABC):
    @abstractmethod
    def get_user(self, user_id: str) -> UserRecord | None: ...
    @abstractmethod
    def get_user_by_email(self, email: str) -> UserRecord | None: ...
    @abstractmethod
    def list_users(self) -> list[UserRecord]: ...
    @abstractmethod
    def create_user(self, u: UserRecord) -> None: ...
    @abstractmethod
    def update_user(self, u: UserRecord, expected_version: int) -> UserRecord: ...

    @abstractmethod
    def put_session(self, s: SessionRecord) -> None: ...
    @abstractmethod
    def get_session(self, token_hash: str) -> SessionRecord | None: ...
    @abstractmethod
    def delete_session(self, token_hash: str) -> None: ...
    @abstractmethod
    def list_sessions(self, user_id: str) -> list[SessionRecord]: ...

    @abstractmethod
    def put_challenge(self, c: ChallengeRecord) -> None: ...
    @abstractmethod
    def get_challenge(self, token_hash: str) -> ChallengeRecord | None: ...
    @abstractmethod
    def delete_challenge(self, token_hash: str) -> None: ...

    def delete_user_sessions(self, user_id: str, keep: str | None = None) -> int:
        n = 0
        for s in self.list_sessions(user_id):
            if s.token_hash != keep:
                self.delete_session(s.token_hash)
                n += 1
        return n


class MemoryAuthStore(AuthStore):
    def __init__(self, state_file: str | None = None):
        self._lock = threading.RLock()
        self._file = state_file
        self.users: dict[str, UserRecord] = {}
        self.sessions: dict[str, SessionRecord] = {}
        self.challenges: dict[str, ChallengeRecord] = {}
        if state_file and os.path.exists(state_file):
            with open(state_file) as f:
                doc = json.load(f)
            self.users = {u["id"]: UserRecord(**u) for u in doc.get("users", [])}
            self.sessions = {s["token_hash"]: SessionRecord(**s) for s in doc.get("sessions", [])}

    def _save(self) -> None:
        if not self._file:
            return
        os.makedirs(os.path.dirname(self._file) or ".", exist_ok=True)
        tmp = self._file + ".tmp"
        with open(tmp, "w") as f:
            json.dump({"users": [u.model_dump(mode="json") for u in self.users.values()],
                       "sessions": [s.model_dump(mode="json") for s in self.sessions.values()]}, f)
        os.chmod(tmp, 0o600)
        os.replace(tmp, self._file)

    def get_user(self, user_id):
        return self.users.get(user_id)

    def get_user_by_email(self, email):
        email = email.lower()
        return next((u for u in self.users.values() if u.email == email), None)

    def list_users(self):
        return sorted(self.users.values(), key=lambda u: u.created_at)

    def create_user(self, u):
        with self._lock:
            if u.id in self.users or self.get_user_by_email(u.email):
                raise ConflictError("an account with this email already exists")
            self.users[u.id] = u
            self._save()

    def update_user(self, u, expected_version):
        with self._lock:
            cur = self.users.get(u.id)
            if cur is None or cur.version != expected_version:
                raise ConflictError("the account was modified concurrently; reload and retry")
            new = u.model_copy(update={"version": expected_version + 1})
            self.users[u.id] = new
            self._save()
            return new

    def put_session(self, s):
        with self._lock:
            self.sessions[s.token_hash] = s
            self._save()

    def get_session(self, token_hash):
        return self.sessions.get(token_hash)

    def delete_session(self, token_hash):
        with self._lock:
            if self.sessions.pop(token_hash, None) is not None:
                self._save()

    def list_sessions(self, user_id):
        return [s for s in self.sessions.values() if s.user_id == user_id]

    def put_challenge(self, c):
        self.challenges[c.token_hash] = c

    def get_challenge(self, token_hash):
        return self.challenges.get(token_hash)

    def delete_challenge(self, token_hash):
        self.challenges.pop(token_hash, None)


class DynamoAuthStore(AuthStore):
    def __init__(self, table_name: str, region: str, client: Any | None = None):
        import boto3

        self.ddb = client or boto3.client("dynamodb", region_name=region)
        self.table = table_name

    def _key(self, pk: str, sk: str) -> dict:
        return {"PK": {"S": pk}, "SK": {"S": sk}}

    def _get(self, pk: str, sk: str) -> dict | None:
        r = self.ddb.get_item(TableName=self.table, Key=self._key(pk, sk), ConsistentRead=True)
        return json.loads(r["Item"]["data"]["S"]) if "Item" in r else None

    def _item(self, pk: str, sk: str, body: dict, **extra) -> dict:
        item = {**self._key(pk, sk), "data": {"S": json.dumps(body, default=str)}}
        for k, v in extra.items():
            item[k] = {"N": str(v)}
        return item

    def _query(self, pk: str) -> list[dict]:
        out, kw = [], {"TableName": self.table, "KeyConditionExpression": "PK = :p",
                       "ExpressionAttributeValues": {":p": {"S": pk}}}
        while True:
            r = self.ddb.query(**kw)
            out += [json.loads(i["data"]["S"]) for i in r["Items"]]
            if "LastEvaluatedKey" not in r:
                return out
            kw["ExclusiveStartKey"] = r["LastEvaluatedKey"]

    # users
    def get_user(self, user_id):
        d = self._get("USER", user_id)
        return UserRecord(**d) if d else None

    def get_user_by_email(self, email):
        d = self._get("USEREMAIL", email.lower())
        return self.get_user(d["user_id"]) if d else None

    def list_users(self):
        return sorted((UserRecord(**d) for d in self._query("USER")), key=lambda u: u.created_at)

    def create_user(self, u):
        try:
            self.ddb.transact_write_items(TransactItems=[
                {"Put": {"TableName": self.table, "Item": self._item("USEREMAIL", u.email, {"user_id": u.id}),
                         "ConditionExpression": "attribute_not_exists(PK)"}},
                {"Put": {"TableName": self.table, "Item": self._item("USER", u.id, u.model_dump(mode="json"), version=u.version),
                         "ConditionExpression": "attribute_not_exists(PK)"}},
            ])
        except self.ddb.exceptions.TransactionCanceledException as exc:
            raise ConflictError("an account with this email already exists") from exc

    def update_user(self, u, expected_version):
        new = u.model_copy(update={"version": expected_version + 1})
        try:
            self.ddb.put_item(TableName=self.table, Item=self._item("USER", u.id, new.model_dump(mode="json"), version=new.version),
                              ConditionExpression="version = :v", ExpressionAttributeValues={":v": {"N": str(expected_version)}})
        except self.ddb.exceptions.ConditionalCheckFailedException as exc:
            raise ConflictError("the account was modified concurrently; reload and retry") from exc
        return new

    # sessions
    def put_session(self, s):
        exp = int(s.expires_at.timestamp())
        self.ddb.transact_write_items(TransactItems=[
            {"Put": {"TableName": self.table, "Item": self._item("SESSION", s.token_hash, s.model_dump(mode="json"), expires=exp)}},
            {"Put": {"TableName": self.table, "Item": self._item(f"USESS#{s.user_id}", s.token_hash, {"token_hash": s.token_hash}, expires=exp)}},
        ])

    def get_session(self, token_hash):
        d = self._get("SESSION", token_hash)
        return SessionRecord(**d) if d else None

    def delete_session(self, token_hash):
        s = self.get_session(token_hash)
        self.ddb.delete_item(TableName=self.table, Key=self._key("SESSION", token_hash))
        if s:
            self.ddb.delete_item(TableName=self.table, Key=self._key(f"USESS#{s.user_id}", token_hash))

    def list_sessions(self, user_id):
        out = []
        for p in self._query(f"USESS#{user_id}"):
            s = self.get_session(p["token_hash"])
            if s:
                out.append(s)
        return out

    # challenges
    def put_challenge(self, c):
        self.ddb.put_item(TableName=self.table, Item=self._item("CHALLENGE", c.token_hash, c.model_dump(mode="json"),
                                                                expires=int(c.expires_at.timestamp())))

    def get_challenge(self, token_hash):
        d = self._get("CHALLENGE", token_hash)
        return ChallengeRecord(**d) if d else None

    def delete_challenge(self, token_hash):
        self.ddb.delete_item(TableName=self.table, Key=self._key("CHALLENGE", token_hash))
