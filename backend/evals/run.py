"""Run the 25 agent evaluation cases and write the measured results.

    cd backend && .venv/bin/python -m evals.run                       # configured provider (Ollama by default)
    cd backend && .venv/bin/python -m evals.run --only inject-approve model-timeout
    cd backend && .venv/bin/python -m evals.run --provider deterministic --out -

Every number in the output is measured on this run. Data is the simulated Delhi pilot, in memory;
nothing is written to a real store. Weather uses the live Open-Meteo forecast unless --offline.
"""
from __future__ import annotations

import os

os.environ["WG_ENV_FILE"] = ""  # never read a developer's local .env (state files, keys); set before app imports

import argparse
import logging
import platform
import sys
from datetime import datetime, timezone
from pathlib import Path

from evals.cases import CASES
from evals.harness import run_case, summarise, to_json


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--provider", default=None, help="override WG_MODEL_PROVIDER (ollama | bedrock | deterministic)")
    ap.add_argument("--only", nargs="*", help="case ids to run")
    ap.add_argument("--offline", action="store_true", help="use the bundled weather snapshot for every case")
    ap.add_argument("--out", default=None, help="output path (default docs/evals/<provider>-<model>.json; - for stdout)")
    a = ap.parse_args()
    logging.disable(logging.INFO)  # keep the audit log out of the report; warnings and errors still show

    base = {"env": "test", "agent_inline": True, "weather_offline": a.offline}
    if a.provider:
        base["model_provider"] = a.provider
    cases = [c for c in CASES if not a.only or c.id in a.only]
    results = []
    for c in cases:
        r = run_case(c, base)
        results.append(r)
        mark = "PASS" if r.passed else "FAIL"
        print(f"{mark} {c.id:26} {r.status:23} model steps {r.model_steps}/{r.steps} "
              f"tools {r.tool_calls} ({r.tool_errors} err) {r.duration_s:6.1f}s"
              + "".join(f"\n       - {f}" for f in r.failures), file=sys.stderr, flush=True)

    first = results[0] if results else None
    meta = {"run_at": datetime.now(timezone.utc).isoformat(), "provider": first.provider if first else None,
            "model": first.model if first else None, "machine": f"{platform.system()} {platform.machine()}",
            "weather": "bundled snapshot" if a.offline else "live Open-Meteo (snapshot for stale-weather)",
            "data": "simulated Delhi pilot (in memory)"}
    out = to_json(results, meta)
    if a.out == "-":
        print(out)
    else:
        name = f"{meta['provider']}-{(meta['model'] or 'none').replace(':', '-').replace('/', '-')}.json"
        path = Path(a.out) if a.out else Path(__file__).resolve().parents[2] / "docs" / "evals" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(out + "\n")
        print(f"wrote {path}", file=sys.stderr)
    s = summarise(results)
    print(f"{s['passed']}/{s['cases']} passed; {s['by_category']}", file=sys.stderr)
    return 0 if s["passed"] == s["cases"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
