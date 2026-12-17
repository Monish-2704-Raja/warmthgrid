"""Model providers for Strands agents.

One place decides which language model runs and whether it is reachable. Nothing
here makes decisions about blankets: models only explain and comment, and every
caller has a labelled deterministic fallback.
"""
from __future__ import annotations

import re
import time
from dataclasses import asdict, dataclass

import httpx

from app.config import Settings

# Qwen3 soft switch: skip the long "thinking" pass (faster, shorter answers).
_NO_THINK = "/no_think"
_THINK_BLOCK = re.compile(r"<think>.*?</think>\s*", re.S)


class ProviderUnavailable(RuntimeError):
    """The configured model provider cannot be used right now (reason in the message)."""


@dataclass(frozen=True)
class ProviderStatus:
    provider: str
    model: str | None
    available: bool
    reason: str | None
    checked_at: float

    def as_dict(self) -> dict:
        return asdict(self)


_cache: dict[tuple, ProviderStatus] = {}
_TTL_S = 30.0


def provider_status(s: Settings, *, fresh: bool = False) -> ProviderStatus:
    """Cheap reachability check, cached for 30 s. Never calls a model."""
    key = (s.active_provider, s.active_model, s.ollama_host)
    hit = _cache.get(key)
    if hit and not fresh and time.time() - hit.checked_at < _TTL_S:
        return hit
    st = _check(s)
    _cache[key] = st
    return st


def _check(s: Settings) -> ProviderStatus:
    p, m, now = s.active_provider, s.active_model, time.time()
    if p == "deterministic":
        return ProviderStatus(p, None, True, "Deterministic mode selected: no language model is used.", now)
    if p == "sagemaker":
        return ProviderStatus(p, None, False, "SageMaker hosting is not set up (planned after the hackathon).", now)
    try:
        import strands  # noqa: F401
    except ImportError as exc:
        return ProviderStatus(p, m, False, f"Strands Agents is not installed: {exc}", now)
    if p == "ollama":
        try:
            r = httpx.get(f"{s.ollama_host.rstrip('/')}/api/tags", timeout=2.0)
            r.raise_for_status()
            names = {x.get("name") for x in r.json().get("models", [])}
        except (httpx.HTTPError, ValueError):
            return ProviderStatus(p, m, False, f"Ollama is not reachable at {s.ollama_host}.", now)
        if m not in names:
            return ProviderStatus(p, m, False, f"Model {m} is not pulled in Ollama (run: ollama pull {m}).", now)
        return ProviderStatus(p, m, True, None, now)
    # bedrock
    try:
        import boto3
    except ImportError:
        return ProviderStatus(p, m, False, "boto3 is not installed.", now)
    if boto3.Session().get_credentials() is None:
        return ProviderStatus(p, m, False, "No AWS credentials: Bedrock is not configured.", now)
    return ProviderStatus(p, m, True, None, now)


def build_model(s: Settings, *, max_tokens: int | None = None, temperature: float = 0.2):
    """A Strands model for the active provider, or ProviderUnavailable."""
    st = provider_status(s)
    if not st.available:
        raise ProviderUnavailable(st.reason or "provider unavailable")
    tokens = max_tokens or s.model_max_tokens
    if s.active_provider == "ollama":
        from strands.models.ollama import OllamaModel

        return OllamaModel(s.ollama_host, model_id=s.ollama_model, temperature=temperature, max_tokens=tokens,
                           keep_alive="10m", additional_args={"think": False},
                           options={"num_ctx": s.ollama_num_ctx},
                           ollama_client_args={"timeout": s.model_timeout_s})
    if s.active_provider == "bedrock":
        from botocore.config import Config
        from strands.models import BedrockModel

        return BedrockModel(model_id=s.bedrock_model_id, region_name=s.bedrock_region, temperature=temperature,
                            max_tokens=tokens,
                            boto_client_config=Config(read_timeout=s.model_timeout_s, retries={"max_attempts": 2}))
    raise ProviderUnavailable(f"provider {s.active_provider} cannot build a model")


def system_prompt(s: Settings, prompt: str) -> str:
    """Provider-specific prompt adjustments (Qwen3: disable thinking)."""
    if s.active_provider == "ollama" and s.ollama_model.startswith("qwen3") and "instruct" not in s.ollama_model:
        return f"{prompt}\n{_NO_THINK}"
    return prompt


def clean_output(text: str) -> str:
    """Strip any reasoning block a model emits despite being asked not to."""
    return _THINK_BLOCK.sub("", text).strip()
