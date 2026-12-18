"""In-process operational metrics: request rate, errors and latency per route, sign-in refusals.

Counts are per API instance and reset on restart. In AWS the same signals come from CloudWatch
(Lambda and HTTP API metrics, plus log metric filters in infra/template.yaml); this module is what
an operator can read locally and what the ops endpoint shows.
"""
from __future__ import annotations

import threading
import time
from collections import defaultdict, deque


def _pct(values: list[float], q: float) -> float | None:
    if not values:
        return None
    v = sorted(values)
    return round(v[min(len(v) - 1, int(q * len(v)))], 1)


class Metrics:
    SAMPLE = 500   # latency samples kept per route

    def __init__(self):
        self.started = time.time()
        self._lock = threading.Lock()
        self.requests: dict[tuple[str, str], dict[str, int]] = defaultdict(lambda: defaultdict(int))
        self.latency: dict[tuple[str, str], deque[float]] = defaultdict(lambda: deque(maxlen=self.SAMPLE))
        self.events: dict[str, int] = defaultdict(int)

    def record_request(self, method: str, route: str, status: int, ms: float) -> None:
        key = (method, route)
        with self._lock:
            self.requests[key][f"{status // 100}xx"] += 1
            self.latency[key].append(ms)

    def count(self, event: str) -> None:
        with self._lock:
            self.events[event] += 1

    def snapshot(self) -> dict:
        with self._lock:
            routes = []
            for (method, route), by in self.requests.items():
                lat = list(self.latency[(method, route)])
                total = sum(by.values())
                routes.append({"method": method, "route": route, "requests": total, "by_status": dict(by),
                               "errors_5xx": by.get("5xx", 0), "p50_ms": _pct(lat, 0.5), "p95_ms": _pct(lat, 0.95)})
            total = sum(r["requests"] for r in routes)
            errors = sum(r["errors_5xx"] for r in routes)
            return {"uptime_s": round(time.time() - self.started), "requests": total, "errors_5xx": errors,
                    "error_rate": round(errors / total, 4) if total else 0.0, "events": dict(self.events),
                    "routes": sorted(routes, key=lambda r: -r["requests"])[:30]}
