"""Sign-in rate limiting shared by every API instance.

``ClientLimiter`` (in auth.py) counts attempts in one process. That is enough on one machine, but
behind several Lambda instances each one keeps its own count. ``DynamoLimiter`` keeps the count in
the app's DynamoDB table instead, so all instances share one limit per client.

Fixed window: one item per (client, window), incremented with a conditional ``ADD`` that refuses
once the limit is reached, and expired by the table's TTL. A fixed window allows up to twice the
limit across a window boundary; per-account lockout still applies on top of it.

Client keys are hashed before storage, so no IP address is written to the table.
"""
from __future__ import annotations

import hashlib
import logging
import time
from typing import Any, Protocol

log = logging.getLogger("warmthgrid.ratelimit")


class Limiter(Protocol):
    def hit(self, key: str) -> int | None:
        """Record one attempt. None if allowed, otherwise seconds until the client may try again."""


class DynamoLimiter:
    def __init__(self, table: str, client: Any, limit: int, window_s: int, fallback: Limiter,
                 clock=time.time):
        self.table, self.ddb, self.limit, self.window = table, client, limit, window_s
        self.fallback, self.clock = fallback, clock
        self.degraded = False     # True after a DynamoDB error, until the next successful call

    @staticmethod
    def _pk(key: str) -> str:
        return "RATE#" + hashlib.sha256(key.encode()).hexdigest()[:32]

    def hit(self, key: str) -> int | None:
        now = self.clock()
        start = int(now // self.window) * self.window
        end = start + self.window
        try:
            self.ddb.update_item(
                TableName=self.table,
                Key={"PK": {"S": self._pk(key)}, "SK": {"S": f"W#{start}"}},
                UpdateExpression="ADD n :one SET expires = :exp",
                ConditionExpression="attribute_not_exists(n) OR n < :lim",
                ExpressionAttributeValues={":one": {"N": "1"}, ":lim": {"N": str(self.limit)},
                                           ":exp": {"N": str(end + 60)}},
            )
        except Exception as exc:  # noqa: BLE001
            code = getattr(exc, "response", {}).get("Error", {}).get("Code")
            if code == "ConditionalCheckFailedException":
                self.degraded = False
                return max(1, int(end - now) + 1)
            # The table is unreachable: keep limiting in this process rather than letting every attempt through.
            if not self.degraded:
                log.error("shared rate limiter unavailable, using in-process limit: %s", code or type(exc).__name__)
            self.degraded = True
            return self.fallback.hit(key)
        self.degraded = False
        return None
