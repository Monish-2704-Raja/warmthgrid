"""Compact model registry: what each provider/model is, whether it can run now, and how it measured.

Static facts (licence, deployment state, why a model is or is not used) live in CATALOGUE and are
reviewed by people. Everything else is read, never assumed:
- availability: the same reachability check the workflow uses (providers.provider_status),
  plus Ollama's /api/tags for non-active local models;
- quantisation, context length, tool support: Ollama's /api/show for local models;
- latency and evaluation results: the measured files in docs/benchmarks and docs/evals;
- last successful invocation: the newest stored workflow in which the model answered a step.

Routing never switches provider on its own. If the configured model is unavailable the run uses
the labelled deterministic fallback, and this registry says so.
"""
from __future__ import annotations

import json
from pathlib import Path

import httpx

from app.agents.providers import provider_status
from app.config import Settings

DOCS = Path(__file__).resolve().parents[3] / "docs"

CATALOGUE: list[dict] = [
    {"provider": "ollama", "model": "qwen3:4b-instruct", "family": "Qwen3 4B Instruct (2507)", "licence": "Apache-2.0",
     "source": "ollama.com/library/qwen3 (Alibaba Qwen open weights)", "deployment": "local (Ollama on this Mac)",
     "role": "default local model", "benchmark": "benchmarks/ollama-qwen3-4b-instruct.json",
     "evaluation": "evals/ollama-qwen3-4b-instruct.json"},
    {"provider": "ollama", "model": "qwen3:4b", "family": "Qwen3 4B (thinking)", "licence": "Apache-2.0",
     "source": "ollama.com/library/qwen3", "deployment": "local (pulled, not used)",
     "role": "rejected: emits long thinking text before tool calls; slower and less reliable output in our tasks"},
    {"provider": "bedrock", "model": "qwen.qwen3-32b-v1:0", "family": "Qwen3 32B on Amazon Bedrock", "licence": "Apache-2.0",
     "source": "Amazon Bedrock model catalogue", "deployment": "not deployed (no AWS account)",
     "role": "intended AWS-hosted model; code path exists, never invoked"},
    {"provider": "sagemaker", "model": None, "family": "SageMaker endpoint", "licence": None,
     "source": None, "deployment": "interface only (not built)", "role": "planned"},
    {"provider": "deterministic", "model": None, "family": "No language model (rule-based steps)", "licence": "project code",
     "source": "app/agents/workflow.py fallbacks", "deployment": "always available", "role": "labelled fallback"},
]


def _read(rel: str | None) -> dict | None:
    if not rel:
        return None
    p = DOCS / rel
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return None


def _measured(entry: dict) -> dict:
    out: dict = {}
    b = _read(entry.get("benchmark"))
    if b:
        out["benchmark"] = {"file": f"docs/{entry['benchmark']}", "run_at": b.get("run_at"),
                            "pass_rate": b.get("pass_rate"), "tool_call_rate": b.get("tool_call_rate"),
                            "schema_valid_rate": b.get("schema_valid_rate"), "latency_s": b.get("latency_s")}
    e = _read(entry.get("evaluation"))
    if e:
        s = e.get("summary", {})
        out["evaluation"] = {"file": f"docs/{entry['evaluation']}", "run_at": e.get("meta", {}).get("run_at"),
                             "passed": s.get("passed"), "cases": s.get("cases"),
                             "schema_valid_pct": s.get("schema_valid_pct"),
                             "workflow_latency_s": s.get("latency_s")}
    return out


def _ollama(s: Settings) -> tuple[set[str] | None, dict[str, dict]]:
    """Pulled model names and /api/show details; (None, {}) when Ollama is unreachable."""
    base = s.ollama_host.rstrip("/")
    try:
        r = httpx.get(f"{base}/api/tags", timeout=2.0)
        r.raise_for_status()
        names = {x.get("name") for x in r.json().get("models", [])}
    except (httpx.HTTPError, ValueError):
        return None, {}
    shown: dict[str, dict] = {}
    for e in CATALOGUE:
        if e["provider"] != "ollama" or e["model"] not in names:
            continue
        try:
            d = httpx.post(f"{base}/api/show", json={"model": e["model"]}, timeout=3.0).json()
        except (httpx.HTTPError, ValueError):
            continue
        ctx = next((v for k, v in (d.get("model_info") or {}).items() if k.endswith(".context_length")), None)
        shown[e["model"]] = {"quantisation": (d.get("details") or {}).get("quantization_level"),
                             "parameters": (d.get("details") or {}).get("parameter_size"),
                             "native_context": ctx, "capabilities": d.get("capabilities")}
    return names, shown


def _last_success(workflows, provider: str, model: str | None) -> str | None:
    for wf in workflows:  # newest first
        if wf.provider == provider and wf.model == model and any(st.mode == "model" and st.status == "ok"
                                                                  for st in wf.steps):
            return (wf.finished_at or wf.created_at).isoformat()
    return None


def registry(s: Settings, workflows) -> dict:
    active = provider_status(s)
    names, shown = _ollama(s) if s.ollama_host else (None, {})
    models = []
    for e in CATALOGUE:
        is_active = e["provider"] == s.active_provider and (e["model"] == s.active_model or e["model"] is None)
        if is_active:
            avail, why = active.available, active.reason
        elif e["provider"] == "ollama":
            avail = bool(names and e["model"] in names)
            why = None if avail else ("Ollama not reachable" if names is None else "not pulled")
        elif e["provider"] == "deterministic":
            avail, why = True, None
        else:
            avail, why = False, "not configured"
        info = shown.get(e["model"] or "", {})
        models.append({
            **{k: e.get(k) for k in ("provider", "model", "family", "licence", "source", "deployment", "role")},
            "active": is_active, "available": avail, "unavailable_reason": why,
            "quantisation": info.get("quantisation"), "parameters": info.get("parameters"),
            "native_context": info.get("native_context"),
            "configured_context": s.ollama_num_ctx if e["provider"] == "ollama" else None,
            "tool_calling": ("tools" in (info.get("capabilities") or [])) if info else None,  # None = not verified
            "last_successful_invocation": _last_success(workflows, e["provider"], e["model"]),
            "measured": _measured(e),
        })
    will_use = s.active_provider if active.available else "deterministic"
    return {
        "configured": {"provider": s.active_provider, "model": s.active_model},
        "routing": {"will_use": will_use, "model": s.active_model if active.available else None,
                    "reason": None if active.available else
                    f"{active.reason} Agent steps will use the labelled deterministic fallback; "
                    "the provider is never switched automatically."},
        "models": models,
    }
