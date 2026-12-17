"""Model-provider selection and reachability. No test here needs a running model."""
import httpx
import pytest
from pydantic import ValidationError

from app.agents import providers
from app.agents.providers import ProviderUnavailable, build_model, clean_output, provider_status, system_prompt
from app.config import Settings as _Settings


def Settings(**kw):  # conftest forces WG_AGENT_MODE=deterministic; these tests pick providers explicitly
    kw.setdefault("agent_mode", "auto")
    return _Settings(**kw)


def test_legacy_agent_mode_still_forces_deterministic():
    assert _Settings(env="test", agent_mode="deterministic", model_provider="ollama").active_provider == "deterministic"
    assert Settings(env="test", model_provider="ollama").active_model == "qwen3:4b-instruct"


def test_lambda_refuses_local_ollama():
    with pytest.raises(ValidationError, match="Lambda cannot reach"):
        Settings(env="aws", internal_api_key="k" * 40, model_provider="ollama")
    assert Settings(env="aws", internal_api_key="k" * 40, model_provider="deterministic").active_provider == "deterministic"


def test_ollama_host_must_be_a_plain_url():
    with pytest.raises(ValidationError):
        Settings(env="test", ollama_host="file:///etc/passwd")


def test_deterministic_and_sagemaker_status():
    assert provider_status(Settings(env="test", model_provider="deterministic"), fresh=True).available
    st = provider_status(Settings(env="test", model_provider="sagemaker"), fresh=True)
    assert not st.available and "not set up" in st.reason
    with pytest.raises(ProviderUnavailable):
        build_model(Settings(env="test", model_provider="sagemaker"))


def test_ollama_unreachable_or_model_missing(monkeypatch):
    s = Settings(env="test", model_provider="ollama", ollama_host="http://127.0.0.1:9")

    def down(*a, **k):
        raise httpx.ConnectError("refused")
    monkeypatch.setattr(providers.httpx, "get", down)
    st = provider_status(s, fresh=True)
    assert not st.available and "not reachable" in st.reason

    monkeypatch.setattr(providers.httpx, "get", lambda *a, **k: httpx.Response(
        200, json={"models": [{"name": "llama3:8b"}]}, request=httpx.Request("GET", "http://x")))
    st = provider_status(s, fresh=True)
    assert not st.available and "ollama pull qwen3:4b-instruct" in st.reason


def test_qwen_prompt_and_output_cleanup():
    assert system_prompt(Settings(env="test", model_provider="ollama", ollama_model="qwen3:4b"), "Rules.").endswith("/no_think")
    assert system_prompt(Settings(env="test", model_provider="ollama"), "Rules.") == "Rules."
    assert system_prompt(Settings(env="test", model_provider="bedrock"), "Rules.") == "Rules."
    assert clean_output("<think>\nplan\n</think>\n\nAnswer.") == "Answer."


def test_status_endpoint(client):
    r = client.get("/v1/agent/status", headers={"X-Demo-Role": "viewer"})
    body = r.json()["data"]
    assert r.status_code == 200 and body["provider"] == "deterministic" and body["available"]
