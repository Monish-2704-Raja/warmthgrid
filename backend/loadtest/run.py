"""Closed-loop load test against a running WarmthGrid API. Measures, it does not assume.

    WG_ENV_FILE= WG_ENV=test WG_AUTH_MODE=demo WG_WEATHER_OFFLINE=true WG_AGENT_MODE=deterministic .venv/bin/uvicorn app.main:app --port 8791 --workers 1
    .venv/bin/python -m loadtest.run --base http://127.0.0.1:8791 --users 20 --seconds 60

Each virtual user loops over a coordinator's mix: mostly reads (overview, assessments, map data, weather,
data quality), some field reports, and an occasional optimiser run (the SciPy MILP). It uses demo-role
headers, so it measures the API, not the web proxy or sign-in. Results are written as JSON.
Never point this at a server you do not own.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import random
import statistics
import sys
import time
from collections import defaultdict
from urllib.parse import urlparse

import httpx

COORD = {"X-Demo-Role": "coordinator", "X-Demo-User": "load-test"}
MIX = [  # (weight, name, method, path, body)
    (30, "overview", "GET", "/v1/overview", None),
    (20, "assessments", "GET", "/v1/assessments", None),
    (15, "locations", "GET", "/v1/locations", None),
    (10, "weather", "GET", "/v1/weather", None),
    (10, "data-quality", "GET", "/v1/data-quality", None),
    (10, "field-report", "POST", "/v1/observations", "report"),
    (5, "optimise", "POST", "/v1/optimizations", {"approved_unverified_sources": []}),
]
SITES = ["T1", "T2", "T3", "T4", "T5", "T6"]


def pct(v: list[float], q: float) -> float | None:
    return round(sorted(v)[min(len(v) - 1, int(q * len(v)))], 1) if v else None


async def user(client: httpx.AsyncClient, until: float, lat, codes, rng: random.Random):
    weights = [m[0] for m in MIX]
    while time.perf_counter() < until:
        _, name, method, path, body = rng.choices(MIX, weights)[0]
        if body == "report":
            body = {"location_id": rng.choice(SITES), "headcount": rng.randint(5, 60), "notes": "load test"}
        t0 = time.perf_counter()
        try:
            r = await client.request(method, path, json=body, headers=COORD)
            codes[name][str(r.status_code)] += 1
        except httpx.HTTPError as exc:
            codes[name][type(exc).__name__] += 1
        lat[name].append((time.perf_counter() - t0) * 1000)


async def main(base: str, users: int, seconds: int, out: str | None) -> dict:
    host = urlparse(base).hostname
    if host not in ("127.0.0.1", "localhost"):
        raise SystemExit("this load test only runs against a local server")
    lat: dict[str, list[float]] = defaultdict(list)
    codes: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    limits = httpx.Limits(max_connections=users, max_keepalive_connections=users)
    async with httpx.AsyncClient(base_url=base, timeout=30, limits=limits) as client:
        (await client.get("/health")).raise_for_status()
        until = time.perf_counter() + seconds
        t0 = time.perf_counter()
        await asyncio.gather(*(user(client, until, lat, codes, random.Random(i)) for i in range(users)))
        elapsed = time.perf_counter() - t0
    all_lat = [x for v in lat.values() for x in v]
    total = len(all_lat)
    failures = sum(n for c in codes.values() for k, n in c.items() if not k.startswith(("2",)))
    result = {
        "base": base, "users": users, "seconds": round(elapsed, 1), "requests": total,
        "throughput_rps": round(total / elapsed, 1), "failures": failures,
        "failure_rate": round(failures / total, 4) if total else None,
        "latency_ms": {"p50": pct(all_lat, .5), "p95": pct(all_lat, .95), "p99": pct(all_lat, .99),
                       "max": round(max(all_lat), 1) if all_lat else None},
        "by_request": {k: {"count": len(v), "p50": pct(v, .5), "p95": pct(v, .95),
                           "mean": round(statistics.fmean(v), 1), "codes": dict(codes[k])} for k, v in sorted(lat.items())},
    }
    text = json.dumps(result, indent=2)
    if out:
        with open(out, "w") as f:
            f.write(text + "\n")
    print(text)
    return result


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8791")
    ap.add_argument("--users", type=int, default=20)
    ap.add_argument("--seconds", type=int, default=60)
    ap.add_argument("--out")
    a = ap.parse_args()
    sys.exit(0 if asyncio.run(main(a.base, a.users, a.seconds, a.out))["failures"] == 0 else 1)
