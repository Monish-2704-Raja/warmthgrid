"""Team messaging: role-scoped channels for coordinators and field teams.

* Channels name the roles that may read them and the roles that may post.
* Messages are plain text (rendered as text, never HTML), at most 2,000
  characters, optionally linked to a location or a dispatch plan.
* Each user has a read marker per channel; unread counts derive from it.
* Authors can delete their own messages; administrators can delete any.
  A deleted message keeps its place in the thread with its text removed, and
  the deletion is audited.
* Dispatch workflow events are posted automatically by the system.

DynamoDB layout (same table):
    PK              SK               item
    CHANNEL         <channel_id>     Channel
    MSG#<channel>   <ts>#<msg_id>    Message
    MSGID           <msg_id>         pointer {channel_id, sk}
    READ#<user_id>  <channel_id>     {"at": iso timestamp}
"""
from __future__ import annotations

import json
import os
import re
import threading
import uuid
from abc import ABC, abstractmethod
from collections import defaultdict, deque
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from app.domain.models import AuditEvent, ID_PATTERN, Role
from app.services.platform import ForbiddenError, Principal
from app.services.repository import ConflictError, NotFoundError

ALL_ROLES = [Role.VIEWER, Role.FIELD, Role.COORDINATOR, Role.ADMIN]
_CONTROL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u202a-\u202e\u2066-\u2069]")  # C0 controls + bidi overrides (Trojan Source)


def _now() -> datetime:
    return datetime.now(timezone.utc)


class MessageRef(BaseModel):
    type: Literal["location", "dispatch"]
    id: str = Field(pattern=ID_PATTERN)


class Channel(BaseModel):
    id: str
    name: str
    topic: str = ""
    read_roles: list[Role]
    post_roles: list[Role]
    created_at: datetime
    created_by: str


class Message(BaseModel):
    id: str
    channel_id: str
    author_id: str
    author_name: str
    author_role: str
    body: str
    ref: MessageRef | None = None
    kind: Literal["user", "system"] = "user"
    created_at: datetime
    deleted: bool = False


class MessageCreate(BaseModel):
    body: str = Field(min_length=1, max_length=2000)
    ref: MessageRef | None = None

    @field_validator("body")
    @classmethod
    def _clean(cls, v: str) -> str:
        v = _CONTROL.sub("", v).strip()   # strip control and bidi-override characters
        if not v:
            raise ValueError("message is empty")
        return v


class ChannelCreate(BaseModel):
    name: str = Field(min_length=2, max_length=40, pattern=r"^[a-z0-9][a-z0-9-]*$")
    topic: str = Field(default="", max_length=160)
    read_roles: list[Role] = Field(min_length=1)
    post_roles: list[Role] = Field(min_length=1)


DEFAULT_CHANNELS = [
    ("operations", "Tonight's operations for everyone on shift.", ALL_ROLES,
     [Role.FIELD, Role.COORDINATOR, Role.ADMIN]),
    ("field-reports", "Field teams report conditions; coordinators respond.",
     [Role.FIELD, Role.COORDINATOR, Role.ADMIN], [Role.FIELD, Role.COORDINATOR, Role.ADMIN]),
    ("coordinators", "Planning and approvals between coordinators.",
     [Role.COORDINATOR, Role.ADMIN], [Role.COORDINATOR, Role.ADMIN]),
]


# ---------------------------------------------------------------------- storage
class MessageStore(ABC):
    @abstractmethod
    def list_channels(self) -> list[Channel]: ...
    @abstractmethod
    def put_channel(self, c: Channel, must_not_exist: bool = False) -> None: ...
    @abstractmethod
    def add_message(self, m: Message) -> None: ...
    @abstractmethod
    def list_messages(self, channel_id: str, before: str | None, limit: int) -> list[Message]: ...
    @abstractmethod
    def messages_since(self, channel_id: str, since: datetime | None, limit: int = 100) -> list[Message]: ...
    @abstractmethod
    def get_message(self, msg_id: str) -> Message | None: ...
    @abstractmethod
    def update_message(self, m: Message) -> None: ...
    @abstractmethod
    def get_read(self, user_id: str) -> dict[str, datetime]: ...
    @abstractmethod
    def set_read(self, user_id: str, channel_id: str, at: datetime) -> None: ...


def _sk(m: Message) -> str:
    return f"{m.created_at.isoformat()}#{m.id}"


class MemoryMessageStore(MessageStore):
    def __init__(self, state_file: str | None = None):
        self._lock = threading.RLock()
        self._file = state_file
        self.channels: dict[str, Channel] = {}
        self.messages: dict[str, list[Message]] = defaultdict(list)
        self.reads: dict[str, dict[str, datetime]] = defaultdict(dict)
        if state_file and os.path.exists(state_file):
            with open(state_file) as f:
                doc = json.load(f)
            self.channels = {c["id"]: Channel(**c) for c in doc.get("channels", [])}
            for m in doc.get("messages", []):
                self.messages[m["channel_id"]].append(Message(**m))
            for u, r in doc.get("reads", {}).items():
                self.reads[u] = {k: datetime.fromisoformat(v) for k, v in r.items()}

    def _save(self) -> None:
        if not self._file:
            return
        os.makedirs(os.path.dirname(self._file) or ".", exist_ok=True)
        tmp = self._file + ".tmp"
        with open(tmp, "w") as f:
            json.dump({"channels": [c.model_dump(mode="json") for c in self.channels.values()],
                       "messages": [m.model_dump(mode="json") for ms in self.messages.values() for m in ms[-1000:]],
                       "reads": {u: {k: v.isoformat() for k, v in r.items()} for u, r in self.reads.items()}}, f)
        os.chmod(tmp, 0o600)
        os.replace(tmp, self._file)

    def list_channels(self):
        return sorted(self.channels.values(), key=lambda c: c.created_at)

    def put_channel(self, c, must_not_exist=False):
        with self._lock:
            if must_not_exist and c.id in self.channels:
                raise ConflictError(f"channel '{c.name}' already exists")
            self.channels[c.id] = c
            self._save()

    def add_message(self, m):
        with self._lock:
            self.messages[m.channel_id].append(m)
            self._save()

    def list_messages(self, channel_id, before, limit):
        ms = self.messages.get(channel_id, [])
        if before:
            ms = [m for m in ms if _sk(m) < before]
        return ms[-limit:]

    def messages_since(self, channel_id, since, limit=100):
        ms = self.messages.get(channel_id, [])
        return [m for m in ms if since is None or m.created_at > since][-limit:]

    def get_message(self, msg_id):
        return next((m for ms in self.messages.values() for m in ms if m.id == msg_id), None)

    def update_message(self, m):
        with self._lock:
            ms = self.messages[m.channel_id]
            for i, x in enumerate(ms):
                if x.id == m.id:
                    ms[i] = m
            self._save()

    def get_read(self, user_id):
        return dict(self.reads.get(user_id, {}))

    def set_read(self, user_id, channel_id, at):
        with self._lock:
            self.reads[user_id][channel_id] = at
            self._save()


class DynamoMessageStore(MessageStore):
    def __init__(self, table_name: str, region: str, client: Any | None = None):
        import boto3

        self.ddb = client or boto3.client("dynamodb", region_name=region)
        self.table = table_name

    def _item(self, pk, sk, body) -> dict:
        return {"PK": {"S": pk}, "SK": {"S": sk}, "data": {"S": json.dumps(body, default=str)}}

    def _query(self, pk, forward=True, limit=None, upper=None, lower=None) -> list[dict]:
        cond, vals = "PK = :p", {":p": {"S": pk}}
        if upper:
            cond += " AND SK < :u"
            vals[":u"] = {"S": upper}
        elif lower:
            cond += " AND SK > :l"
            vals[":l"] = {"S": lower}
        kw = {"TableName": self.table, "KeyConditionExpression": cond, "ExpressionAttributeValues": vals,
              "ScanIndexForward": forward}
        if limit:
            kw["Limit"] = limit
        out = []
        while True:
            r = self.ddb.query(**kw)
            out += [json.loads(i["data"]["S"]) for i in r["Items"]]
            if "LastEvaluatedKey" not in r or (limit and len(out) >= limit):
                return out
            kw["ExclusiveStartKey"] = r["LastEvaluatedKey"]

    def list_channels(self):
        return sorted((Channel(**d) for d in self._query("CHANNEL")), key=lambda c: c.created_at)

    def put_channel(self, c, must_not_exist=False):
        kw = {"TableName": self.table, "Item": self._item("CHANNEL", c.id, c.model_dump(mode="json"))}
        if must_not_exist:
            kw["ConditionExpression"] = "attribute_not_exists(PK)"
        try:
            self.ddb.put_item(**kw)
        except self.ddb.exceptions.ConditionalCheckFailedException as exc:
            raise ConflictError(f"channel '{c.name}' already exists") from exc

    def add_message(self, m):
        sk = _sk(m)
        self.ddb.transact_write_items(TransactItems=[
            {"Put": {"TableName": self.table, "Item": self._item(f"MSG#{m.channel_id}", sk, m.model_dump(mode="json"))}},
            {"Put": {"TableName": self.table, "Item": self._item("MSGID", m.id, {"channel_id": m.channel_id, "sk": sk})}},
        ])

    def list_messages(self, channel_id, before, limit):
        rows = self._query(f"MSG#{channel_id}", forward=False, limit=limit, upper=before)
        return list(reversed([Message(**d) for d in rows[:limit]]))

    def messages_since(self, channel_id, since, limit=100):
        rows = self._query(f"MSG#{channel_id}", forward=False, limit=limit,
                           lower=since.isoformat() + "~" if since else None)
        return [Message(**d) for d in rows]

    def get_message(self, msg_id):
        r = self.ddb.get_item(TableName=self.table, Key={"PK": {"S": "MSGID"}, "SK": {"S": msg_id}})
        if "Item" not in r:
            return None
        ptr = json.loads(r["Item"]["data"]["S"])
        r = self.ddb.get_item(TableName=self.table, Key={"PK": {"S": f"MSG#{ptr['channel_id']}"}, "SK": {"S": ptr["sk"]}})
        return Message(**json.loads(r["Item"]["data"]["S"])) if "Item" in r else None

    def update_message(self, m):
        self.ddb.put_item(TableName=self.table, Item=self._item(f"MSG#{m.channel_id}", _sk(m), m.model_dump(mode="json")))

    def get_read(self, user_id):
        r = self.ddb.query(TableName=self.table, KeyConditionExpression="PK = :p",
                           ExpressionAttributeValues={":p": {"S": f"READ#{user_id}"}})
        return {i["SK"]["S"]: datetime.fromisoformat(json.loads(i["data"]["S"])["at"]) for i in r["Items"]}

    def set_read(self, user_id, channel_id, at):
        self.ddb.put_item(TableName=self.table, Item=self._item(f"READ#{user_id}", channel_id, {"at": at.isoformat()}))


# ---------------------------------------------------------------------- service
class SlowDown(Exception):
    pass


class MessagingService:
    def __init__(self, store: MessageStore, audit_sink, rate_per_minute: int = 30):
        self.store = store
        self._audit = audit_sink
        self.rate = rate_per_minute
        self._sent: dict[str, deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def ensure_defaults(self) -> None:
        existing = {c.name for c in self.store.list_channels()}
        for name, topic, read, post in DEFAULT_CHANNELS:
            if name not in existing:
                try:
                    self.store.put_channel(Channel(id=f"CH-{name}", name=name, topic=topic, read_roles=read,
                                                   post_roles=post, created_at=_now(), created_by="system"),
                                           must_not_exist=True)
                except ConflictError:
                    pass

    @staticmethod
    def _who(p: Principal) -> tuple[str, str]:
        if p.account is not None:
            return p.account.id, p.account.name
        return p.user_id, p.user_id

    def _can_read(self, c: Channel, p: Principal) -> bool:
        return p.role in c.read_roles or p.role == Role.ADMIN

    def _channel(self, channel_id: str, p: Principal) -> Channel:
        c = next((x for x in self.store.list_channels() if x.id == channel_id), None)
        if c is None or not self._can_read(c, p):
            raise NotFoundError("channel not found")   # don't reveal channels you can't read
        return c

    def channels(self, p: Principal) -> list[dict]:
        uid, _ = self._who(p)
        reads = self.store.get_read(uid)
        out = []
        for c in self.store.list_channels():
            if not self._can_read(c, p):
                continue
            last_read = reads.get(c.id)
            unread = [m for m in self.store.messages_since(c.id, last_read) if m.author_id != uid and not m.deleted]
            latest = self.store.list_messages(c.id, None, 1)
            out.append({**c.model_dump(mode="json"), "unread": len(unread),
                        "can_post": p.role in c.post_roles or p.role == Role.ADMIN,
                        "last_message": latest[0].model_dump(mode="json") if latest else None})
        return out

    def create_channel(self, p: Principal, body: ChannelCreate) -> Channel:
        p.require(Role.ADMIN, action="manage_channels")
        c = Channel(id=f"CH-{body.name}", name=body.name, topic=body.topic, read_roles=sorted(set(body.read_roles)),
                    post_roles=sorted(set(body.post_roles)), created_at=_now(), created_by=p.user_id)
        self.store.put_channel(c, must_not_exist=True)
        self._audit(p, "channel.created", "channel", c.id, name=c.name)
        return c

    def messages(self, p: Principal, channel_id: str, before: str | None, limit: int) -> list[Message]:
        self._channel(channel_id, p)
        return [self._redact(m) for m in self.store.list_messages(channel_id, before, limit)]

    @staticmethod
    def _redact(m: Message) -> Message:
        return m.model_copy(update={"body": "", "ref": None}) if m.deleted else m

    def post(self, p: Principal, channel_id: str, body: MessageCreate) -> Message:
        c = self._channel(channel_id, p)
        if p.role not in c.post_roles and p.role != Role.ADMIN:
            raise ForbiddenError(f"role '{p.role.value}' may read but not post in #{c.name}")
        uid, name = self._who(p)
        self._throttle(uid)
        m = Message(id=f"MSG-{uuid.uuid4().hex[:12].upper()}", channel_id=c.id, author_id=uid, author_name=name,
                    author_role=p.role.value, body=body.body, ref=body.ref, created_at=_now())
        self.store.add_message(m)
        self.store.set_read(uid, c.id, m.created_at)
        return m

    def _throttle(self, uid: str) -> None:
        import time
        now = time.monotonic()
        with self._lock:
            q = self._sent[uid]
            while q and now - q[0] > 60:
                q.popleft()
            if len(q) >= self.rate:
                raise SlowDown("You're sending messages too quickly. Wait a moment and try again.")
            q.append(now)

    def mark_read(self, p: Principal, channel_id: str) -> None:
        self._channel(channel_id, p)
        uid, _ = self._who(p)
        self.store.set_read(uid, channel_id, _now())

    def delete(self, p: Principal, channel_id: str, msg_id: str) -> Message:
        self._channel(channel_id, p)
        m = self.store.get_message(msg_id)
        if m is None or m.channel_id != channel_id or m.deleted:
            raise NotFoundError("message not found")
        uid, _ = self._who(p)
        if m.kind == "system" or (m.author_id != uid and p.role != Role.ADMIN):
            raise ForbiddenError("you can only delete your own messages")
        m = m.model_copy(update={"deleted": True})
        self.store.update_message(m)
        self._audit(p, "message.deleted", "message", m.id, channel_id=channel_id, author=m.author_id)
        return self._redact(m)

    # ------------------------------------------------------------------ system posts
    _EVENTS = {
        "dispatch.proposed": "proposed dispatch plan {id} ({lines} movements) for review.",
        "dispatch.approved": "approved dispatch plan {id}. Vehicles can be loaded.",
        "dispatch.rejected": "rejected dispatch plan {id}.",
        "dispatch.dispatched": "marked dispatch plan {id} as on the road.",
        "dispatch.cancelled": "cancelled dispatch plan {id}.",
        "delivery.confirmed": "confirmed delivery of {quantity} blankets on plan {id}.",
    }

    def on_event(self, ev: AuditEvent, p: Principal) -> None:
        tpl = self._EVENTS.get(ev.action)
        if not tpl:
            return
        who = p.account.name if p.account is not None else p.user_id
        text = f"{who} " + tpl.format(id=ev.entity_id, lines=ev.detail.get("lines", "?"),
                                      quantity=ev.detail.get("quantity", "?"))
        self.store.add_message(Message(id=f"MSG-{uuid.uuid4().hex[:12].upper()}", channel_id="CH-operations",
                                       author_id="system", author_name="WarmthGrid", author_role="system",
                                       body=text, ref=MessageRef(type="dispatch", id=ev.entity_id),
                                       kind="system", created_at=_now()))

