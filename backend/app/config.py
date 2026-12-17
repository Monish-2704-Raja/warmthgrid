"""Runtime configuration. Every value can be set through environment variables
(prefix WG_). Nothing secret is hard-coded; AWS credentials come from the
standard AWS credential chain (Lambda execution role in the cloud)."""
from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="WG_", env_file=".env", extra="ignore")

    env: Literal["local", "test", "aws"] = "local"
    # storage: "memory" (local, optional JSON persistence) or "dynamodb"
    storage: Literal["memory", "dynamodb"] = "memory"
    state_file: str | None = None  # e.g. ".data/state.json" for local persistence
    table_name: str = "warmthgrid"
    snapshot_bucket: str | None = None
    alert_topic_arn: str | None = None
    aws_region: str = "ap-south-1"

    # auth: "demo" trusts the X-Demo-Role header (local only);
    # "jwt" reads role claims injected by the API Gateway Cognito/JWT authorizer.
    auth_mode: Literal["demo", "jwt"] = "demo"
    # Header-based demo roles are refused in AWS unless explicitly allowed
    # (a private hackathon demo stack with EnableAuth=false).
    allow_demo_auth_in_aws: bool = False
    cors_origins: str = "http://localhost:3000"

    # weather
    weather_lat: float = 28.6139
    weather_lon: float = 77.2090
    weather_timeout_s: float = 6.0
    weather_retries: int = 2
    weather_cache_ttl_s: int = 900
    weather_offline: bool = False  # force the bundled reference snapshot (tests / no network)

    # agent
    agent_mode: Literal["auto", "bedrock", "deterministic"] = "auto"
    bedrock_model_id: str = "us.anthropic.claude-sonnet-4-20250514-v1:0"
    bedrock_region: str = "us-east-1"

    allow_reset: bool = True  # demo reset endpoint; disable for real operations
    log_level: str = "INFO"

    @model_validator(mode="after")
    def _safe_auth(self) -> "Settings":
        if self.env == "aws" and self.auth_mode == "demo" and not self.allow_demo_auth_in_aws:
            raise ValueError("WG_AUTH_MODE=demo trusts client-supplied role headers; use jwt in AWS "
                             "or set WG_ALLOW_DEMO_AUTH_IN_AWS=true for a private demo stack")
        if "*" in self.cors_origins and self.env == "aws":
            raise ValueError("wildcard CORS origin is not allowed in AWS")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
