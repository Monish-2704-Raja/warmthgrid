"""Runs connectors, records every refresh, and reports health and provenance."""
from __future__ import annotations

import logging
import threading
from datetime import datetime
from typing import Any

from app.connectors.base import (
    Connector, SourceFetchError, SourceFormatError, SourceRefresh, SourceState, new_refresh_id, utcnow,
)

log = logging.getLogger("warmthgrid.sources")


class UnknownSource(KeyError):
    pass


class SourceService:
    def __init__(self, repo, connectors: list[Connector], on_update: dict | None = None):
        self.repo = repo
        # source_id -> callable(payload); run after a successful refresh with new data
        self.on_update = on_update or {}
        self.listeners: list = []   # fn(source_id, failures_before, failures_after, refresh): e.g. alerting
        self.connectors = {c.spec.id: c for c in connectors}
        self._locks = {c.spec.id: threading.Lock() for c in connectors}

    def _get(self, source_id: str) -> Connector:
        if source_id not in self.connectors:
            raise UnknownSource(source_id)
        return self.connectors[source_id]

    # ------------------------------------------------------------------ refresh
    def refresh(self, source_id: str, trigger: str = "manual", actor: str | None = None) -> SourceRefresh:
        c = self._get(source_id)
        on, why = c.enabled()
        started = utcnow()
        if not on:
            rec = SourceRefresh(id=new_refresh_id(), source_id=source_id, trigger=trigger, started_at=started,
                                finished_at=utcnow(), ok=False, outcome="disabled", schema_version=c.spec.schema_version,
                                endpoint=c.spec.url, error=why, actor=actor)
            self.repo.add_source_refresh(rec)
            return rec
        if not self._locks[source_id].acquire(blocking=False):
            raise RuntimeError(f"a refresh of {source_id} is already running")
        try:
            prev = self.repo.get_source_state(source_id)
            state = prev or SourceState(source_id=source_id, schema_version=c.spec.schema_version)
            if prev and prev.schema_version != c.spec.schema_version:
                state = SourceState(source_id=source_id, schema_version=c.spec.schema_version)  # old cache shape
            state.last_attempt_at = started
            before = state.consecutive_failures
            try:
                got = c.collect(state if state.payload else None)
            except (SourceFetchError, SourceFormatError) as exc:
                kind = "format changed" if isinstance(exc, SourceFormatError) else "fetch failed"
                state.last_error = f"{kind}: {exc}"[:500]
                state.consecutive_failures += 1
                self.repo.put_source_state(state)  # payload and fetched_at untouched: old data stays old
                rec = SourceRefresh(id=new_refresh_id(), source_id=source_id, trigger=trigger, started_at=started,
                                    finished_at=utcnow(), ok=False, outcome="error", schema_version=c.spec.schema_version,
                                    endpoint=c.spec.url, error=state.last_error, actor=actor)
                self.repo.add_source_refresh(rec)
                log.warning("source refresh failed", extra={"source": source_id, "error": state.last_error,
                                                           "consecutive_failures": state.consecutive_failures})
                self._notify(source_id, before, state.consecutive_failures, rec)
                return rec
            now = utcnow()
            if not got.not_modified:
                state.payload, state.source_time = got.payload, got.source_time
                state.etag, state.last_modified = got.etag, got.last_modified
            state.fetched_at, state.last_error, state.consecutive_failures = now, None, 0
            self.repo.put_source_state(state)
            rec = SourceRefresh(id=new_refresh_id(), source_id=source_id, trigger=trigger, started_at=started,
                                finished_at=now, ok=True, outcome="not_modified" if got.not_modified else "updated",
                                http_status=got.http_status, attempts=got.attempts, items=got.items,
                                source_time=got.source_time, schema_version=c.spec.schema_version,
                                endpoint=c.spec.url, actor=actor)
            self.repo.add_source_refresh(rec)
            self._notify(source_id, before, 0, rec)
            hook = self.on_update.get(source_id)
            if hook and not got.not_modified:
                try:
                    hook(got.payload)
                except Exception:  # noqa: BLE001 - the refresh is recorded; a failed import is logged, not hidden
                    log.exception("source import failed", extra={"source": source_id})
            return rec
        finally:
            self._locks[source_id].release()

    def _notify(self, source_id: str, before: int, after: int, rec: SourceRefresh) -> None:
        for fn in self.listeners:
            try:
                fn(source_id, before, after, rec)
            except Exception:  # noqa: BLE001 - a broken listener never fails the refresh
                log.exception("source listener failed", extra={"source": source_id})

    def due(self, source_id: str, now: datetime | None = None) -> bool:
        c = self._get(source_id)
        last = (self.repo.list_source_refreshes(source_id, 1) or [None])[0]
        return last is None or ((now or utcnow()) - last.started_at).total_seconds() >= c.spec.schedule_s

    def start_local_timer(self, interval_s: float = 60.0) -> threading.Thread:
        """Local development only: refresh enabled sources when due. Not EventBridge; recorded as local_timer."""
        stop = threading.Event()

        def loop():
            while not stop.is_set():
                for sid, c in self.connectors.items():
                    if c.enabled()[0] and self.due(sid):
                        try:
                            self.refresh(sid, "local_timer")
                        except Exception:  # noqa: BLE001 - keep the loop alive; the failure is logged
                            log.exception("local timer refresh failed", extra={"source": sid})
                stop.wait(interval_s)

        t = threading.Thread(target=loop, name="wg-source-timer", daemon=True)
        t.stop = stop  # type: ignore[attr-defined]
        t.start()
        return t

    def refresh_due(self, trigger: str = "schedule", actor: str | None = None) -> tuple[list[SourceRefresh], list[str]]:
        """Refresh only sources whose own schedule says they are due; however often the caller fires,
        no source is polled faster than it changes. Returns (refreshes, ids skipped as not yet due)."""
        due = [sid for sid in self.connectors if self.due(sid)]
        skipped = [sid for sid in self.connectors if sid not in due]
        out = []
        for sid in due:
            try:
                out.append(self.refresh(sid, trigger, actor))
            except RuntimeError as exc:  # already running elsewhere
                log.info("refresh skipped", extra={"source": sid, "reason": str(exc)})
                skipped.append(sid)
        return out, skipped

    def refresh_all(self, trigger: str = "schedule", actor: str | None = None) -> list[SourceRefresh]:
        out = []
        for sid in self.connectors:
            try:
                out.append(self.refresh(sid, trigger, actor))
            except RuntimeError as exc:  # already running elsewhere
                log.info("refresh skipped", extra={"source": sid, "reason": str(exc)})
        return out

    # ------------------------------------------------------------------ health and provenance
    def health(self, source_id: str, now: datetime | None = None) -> dict[str, Any]:
        c = self._get(source_id)
        now = now or utcnow()
        on, why = c.enabled()
        st = self.repo.get_source_state(source_id)
        last = (self.repo.list_source_refreshes(source_id, 1) or [None])[0]
        age = (now - st.fetched_at).total_seconds() if st and st.fetched_at else None
        if not on:
            status = "DISABLED"
        elif st is None or st.fetched_at is None:
            status = "FAILING" if st and st.consecutive_failures else "NEVER_RUN"
        elif age is not None and age > c.spec.max_age_s:
            status = "STALE"
        elif st.consecutive_failures:
            status = "DEGRADED"
        else:
            status = "HEALTHY"
        prov = "UNKNOWN" if age is None else ("STALE" if age > c.spec.max_age_s else "VERIFIED")
        return {
            "id": c.spec.id, "name": c.spec.name, "publisher": c.spec.publisher, "url": c.spec.url,
            "kind": c.spec.kind, "schedule_s": c.spec.schedule_s, "max_age_s": c.spec.max_age_s,
            "timeout_s": c.spec.timeout_s, "retries": c.spec.retries, "schema_version": c.spec.schema_version,
            "terms": c.spec.terms, "enabled": on, "disabled_reason": why, "status": status,
            "provenance": prov, "fetched_at": st.fetched_at if st else None,
            "source_time": st.source_time if st else None, "age_s": round(age) if age is not None else None,
            "last_error": st.last_error if st else None,
            "consecutive_failures": st.consecutive_failures if st else 0,
            "last_refresh": last,
        }

    def all_health(self) -> list[dict[str, Any]]:
        return [self.health(sid) for sid in self.connectors]

    def data(self, source_id: str) -> tuple[dict[str, Any] | None, dict[str, Any]]:
        """(payload or None, health). Callers must show the provenance from health, never assume current."""
        h = self.health(source_id)
        st = self.repo.get_source_state(source_id)
        return (st.payload if st and st.fetched_at else None), h

    def history(self, source_id: str, limit: int = 50) -> list[SourceRefresh]:
        self._get(source_id)
        return self.repo.list_source_refreshes(source_id, limit)
