"""Connector framework: one adapter per external source.

Each connector declares its source (official URL, publisher, terms note), schedule, timeout, retry
policy and schema version, and implements ``collect``: fetch, validate and normalise. The
``SourceService`` runs connectors, records every refresh attempt (success or failure) and keeps
the last good payload with its fetch time and source time. A failed refresh never refreshes the
stored payload's age: old data stays old and is reported STALE once it passes ``max_age_s``.

A parser that no longer matches its page raises ``SourceFormatError``. That is recorded as a
failed refresh with the reason, never guessed around.
"""
from __future__ import annotations

import logging
import time
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal

import httpx
from pydantic import BaseModel, Field

from app.config import Settings

log = logging.getLogger("warmthgrid.sources")

USER_AGENT = "WarmthGrid/1.0 (winter-relief coordination prototype; polite polling)"
MAX_BYTES = 5 * 1024 * 1024


class SourceFormatError(ValueError):
    """The response no longer matches the documented format. Fail loudly; never guess."""


class SourceFetchError(RuntimeError):
    """Network failure, timeout or an HTTP error status after all retries."""


@dataclass(frozen=True)
class ConnectorSpec:
    id: str
    name: str
    publisher: str
    url: str
    schedule_s: int            # how often a scheduler should refresh it (no faster than the source changes)
    max_age_s: int             # older than this, stored data is STALE
    schema_version: str
    terms: str                 # what we checked about reuse, in one or two sentences
    kind: Literal["forecast", "alerts", "occupancy"]
    timeout_s: float = 15.0
    retries: int = 2


class SourceRefresh(BaseModel):
    """One refresh attempt. Append-only: the refresh history of a source."""
    id: str
    source_id: str
    trigger: Literal["manual", "schedule", "local_timer", "test"]
    started_at: datetime
    finished_at: datetime
    ok: bool
    outcome: Literal["updated", "not_modified", "error", "disabled"]
    http_status: int | None = None
    attempts: int = 0
    items: int | None = None
    source_time: datetime | None = None
    schema_version: str
    endpoint: str
    error: str | None = None
    actor: str | None = None


class SourceState(BaseModel):
    """Last good payload of a source plus failure bookkeeping."""
    source_id: str
    schema_version: str
    fetched_at: datetime | None = None       # last time the payload was confirmed current
    source_time: datetime | None = None      # when the source itself says the data is from
    payload: dict[str, Any] = Field(default_factory=dict)
    etag: str | None = None
    last_modified: str | None = None
    last_attempt_at: datetime | None = None
    last_error: str | None = None
    consecutive_failures: int = 0


@dataclass
class Collected:
    payload: dict[str, Any]
    items: int
    source_time: datetime | None
    http_status: int | None
    attempts: int
    etag: str | None = None
    last_modified: str | None = None
    not_modified: bool = False
    extra_requests: int = 0


@dataclass
class HttpResult:
    status: int
    text: str
    headers: dict[str, str] = field(default_factory=dict)
    attempts: int = 1


class Connector(ABC):
    spec: ConnectorSpec

    def __init__(self, settings: Settings, client: httpx.Client | None = None):
        self.settings = settings
        self.client = client

    def enabled(self) -> tuple[bool, str | None]:
        """(enabled, reason when not)."""
        return True, None

    @abstractmethod
    def collect(self, prev: SourceState | None) -> Collected: ...

    # ------------------------------------------------------------------ http
    def http_get(self, url: str, headers: dict[str, str] | None = None) -> HttpResult:
        """GET with timeout, bounded retries on network errors / 429 / 5xx, and a size cap."""
        hdrs = {"User-Agent": USER_AGENT, **(headers or {})}
        client = self.client or httpx.Client(timeout=self.spec.timeout_s, follow_redirects=False)
        last: Exception | None = None
        try:
            for attempt in range(1, self.spec.retries + 2):
                try:
                    r = client.get(url, headers=hdrs, timeout=self.spec.timeout_s)
                    if r.status_code == 429 or r.status_code >= 500:
                        raise SourceFetchError(f"HTTP {r.status_code}")
                    if r.status_code == 304:
                        return HttpResult(304, "", dict(r.headers), attempt)
                    if r.status_code != 200:
                        # 4xx other than 429 will not improve on retry
                        raise SourceFetchError(f"HTTP {r.status_code}") from None
                    if len(r.content) > MAX_BYTES:
                        raise SourceFormatError(f"response is {len(r.content)} bytes, over the {MAX_BYTES} cap")
                    return HttpResult(200, r.text, dict(r.headers), attempt)
                except SourceFetchError as exc:
                    last = exc
                    if "HTTP 4" in str(exc) and "429" not in str(exc):
                        raise
                except httpx.HTTPError as exc:
                    last = SourceFetchError(f"{type(exc).__name__}: {exc}")
                if attempt <= self.spec.retries:
                    time.sleep(min(0.5 * 2 ** (attempt - 1), 4.0))
            raise last or SourceFetchError("request failed")
        finally:
            if self.client is None:
                client.close()


def new_refresh_id() -> str:
    return "SR-" + uuid.uuid4().hex[:12].upper()


def utcnow() -> datetime:
    return datetime.now(timezone.utc)
