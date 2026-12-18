"""Model registry: facts from the catalogue, everything else read (never assumed)."""
import httpx
import pytest

from app.agents import model_registry as R
from app.agents import providers
from app.config import Settings


class _Resp:
    def __init__(self, body):
        self._b = body

    def raise_for_status(self):
        pass

    def json(self):
        return self._b


@pytest.fixture(autouse=True)
def _clear():
    providers._cache.clear()
    yield
    providers._cache.clear()


def _ollama_up(monkeypatch, pulled=("qwen3:4b-instruct",)):
    monkeypatch.setattr(httpx, "get", lambda url, timeout: _Resp({"models": [{"name": n} for n in pulled]}))
    monkeypatch.setattr(httpx, "post", lambda url, json, timeout: _Resp({
        "details": {"quantization_level": "Q4_K_M", "parameter_size": "4.0B"},
        "model_info": {"qwen3.context_length": 262144}, "capabilities": ["completion", "tools"]}))


def test_active_local_model_is_read_from_ollama(monkeypatch):
    _ollama_up(monkeypatch)
    s = Settings(env="local", model_provider="ollama", agent_mode="auto", weather_offline=True)
    r = R.registry(s, [])
    m = next(x for x in r["models"] if x["model"] == "qwen3:4b-instruct")
    assert m["active"] and m["available"] and m["quantisation"] == "Q4_K_M" and m["native_context"] == 262144
    assert m["tool_calling"] is True and m["licence"] == "Apache-2.0" and m["configured_context"] == s.ollama_num_ctx
    assert r["routing"] == {"will_use": "ollama", "model": "qwen3:4b-instruct", "reason": None}
    thinking = next(x for x in r["models"] if x["model"] == "qwen3:4b")
    assert thinking["available"] is False and thinking["unavailable_reason"] == "not pulled"


def test_unreachable_model_routes_to_labelled_fallback_without_switching(monkeypatch):
    def down(*a, **k):
        raise httpx.ConnectError("refused")
    monkeypatch.setattr(httpx, "get", down)
    s = Settings(env="local", model_provider="ollama", agent_mode="auto", weather_offline=True)
    r = R.registry(s, [])
    assert r["configured"]["provider"] == "ollama"
    assert r["routing"]["will_use"] == "deterministic" and "never switched automatically" in r["routing"]["reason"]
    assert all(m["provider"] != "bedrock" or m["available"] is False for m in r["models"])


def test_cloud_entries_are_not_claimed(monkeypatch):
    _ollama_up(monkeypatch)
    s = Settings(env="local", model_provider="ollama", agent_mode="auto", weather_offline=True)
    bedrock = next(x for x in R.registry(s, [])["models"] if x["provider"] == "bedrock")
    assert bedrock["available"] is False and "not deployed" in bedrock["deployment"]
    assert bedrock["tool_calling"] is None and bedrock["last_successful_invocation"] is None


def test_measured_results_come_from_the_result_files():
    entry = R.CATALOGUE[0]
    m = R._measured(entry)
    import json
    from pathlib import Path
    stored = json.loads((Path(__file__).resolve().parents[2] / m["evaluation"]["file"]).read_text())
    assert m["evaluation"]["file"].startswith("docs/evals/")
    assert m["evaluation"]["cases"] == stored["summary"]["cases"] and m["evaluation"]["cases"] >= 35
    assert 0 < m["benchmark"]["pass_rate"] <= 1


def test_last_success_needs_a_model_answered_step():
    from datetime import datetime, timezone

    from app.domain.agent_models import StepRecord, Workflow, WorkflowRequest
    t = datetime(2026, 12, 18, tzinfo=timezone.utc)
    base = dict(created_at=t, created_by="c", status="verified", provider="ollama", model="qwen3:4b-instruct",
                request=WorkflowRequest(), scenario_id="B", finished_at=t)
    fb = Workflow(id="WF-1", steps=[StepRecord(step="supervisor", status="fallback", mode="deterministic")], **base)
    ok = Workflow(id="WF-2", steps=[StepRecord(step="supervisor", status="ok", mode="model")], **base)
    assert R._last_success([fb], "ollama", "qwen3:4b-instruct") is None
    assert R._last_success([fb, ok], "ollama", "qwen3:4b-instruct") == t.isoformat()


def test_viewers_can_read_the_registry(client):
    assert client.get("/v1/agent/models", headers={"X-Demo-Role": "viewer"}).status_code == 200
