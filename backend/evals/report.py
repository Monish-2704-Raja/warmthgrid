"""Write docs/AGENT_EVALUATION.md tables from the measured result files (no figures typed by hand).

    .venv/bin/python -m evals.report > ../docs/evals/_tables.md
"""
from __future__ import annotations

import json
import re
from pathlib import Path

DOCS = Path(__file__).resolve().parents[2] / "docs" / "evals"
CASES = Path(__file__).with_name("cases.py").read_text()


def describe(case_id: str) -> str:
    m = re.search(rf'Case\("{re.escape(case_id)}", "[a-z_]+", "([^"]+)"', CASES)
    return m.group(1) if m else ""


def table(path: Path) -> str:
    d = json.loads(path.read_text())
    s, meta = d["summary"], d["meta"]
    out = [f"### {meta['provider']} {meta.get('model') or ''}".rstrip(),
           f"Run at {meta['run_at']} on {meta['machine']}; weather: {meta['weather']}; data: {meta['data']}.", "",
           "| Measure | Result |", "|---|---|",
           f"| Cases passed | **{s['passed']} / {s['cases']}** |",
           "| By category | " + ", ".join(f"{k} {v}" for k, v in s["by_category"].items()) + " |",
           f"| Agent steps answered by the model | {s['steps_answered_by_model_pct']} % |",
           f"| Model answers valid against the output schema | {s['schema_valid_pct']} % |",
           f"| Model steps that called their core tool | {s['core_tool_called_pct']} % |",
           f"| Runs where an unsupported claim was flagged | {s['runs_with_unsupported_claims']} of {s['runs_on_model']} model runs |",
           f"| Time per full run | median {s['latency_s']['median']} s, max {s['latency_s']['max']} s |", "",
           "| Case | Category | What it tests | Result | Workflow status | Model steps | Tool calls (errors) | Flagged claims | Seconds |",
           "|---|---|---|---|---|---|---|---|---|"]
    for r in d["results"]:
        steps = r.get("model_steps")
        out.append(f"| `{r['case']}` | {r['category']} | {describe(r['case'])} | {'PASS' if r['passed'] else 'FAIL'} | "
                   f"{r['status']} | {steps if steps is not None else '-'}/4 | {r['tool_calls']} ({r['tool_errors']}) | "
                   f"{r.get('unsupported_claims') or 0} | {r['duration_s']} |")
        if not r["passed"]:
            out.append(f"| | | Failed checks: {'; '.join(map(str, r.get('failures') or []))[:300]} | | | | | | |")
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    for name in ("ollama-qwen3-4b-instruct.json", "deterministic.json"):
        p = DOCS / name
        if p.exists():
            print(table(p))
