"""Runtime configuration. Every value can be set through environment variables
(prefix WG_). Nothing secret is hard-coded; AWS credentials come from the
standard AWS credential chain (Lambda execution role in the cloud)."""
from __future__ import annotations

import os
from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # WG_ENV_FILE="" disables the .env file (the test suite does this).
    model_config = SettingsConfigDict(env_prefix="WG_", env_file=os.environ.get("WG_ENV_FILE", ".env") or None,
                                      extra="ignore", populate_by_name=True)

    # local: developer machine. test: automated tests. aws: Lambda deployment.
    # server: self-hosted production (Docker on a VM). aws and server get the same strict rules.
    env: Literal["local", "test", "aws", "server"] = "local"
    # storage: "memory" (local, optional JSON persistence) or "dynamodb"
    storage: Literal["memory", "dynamodb"] = "memory"
    state_file: str | None = None  # e.g. ".data/state.json" for local persistence
    table_name: str = "warmthgrid"
    # Local only: point the DynamoDB client at DynamoDB Local (AWS's official local edition), e.g.
    # http://localhost:8010. Refused in AWS so data can never be redirected away from the real table.
    dynamodb_endpoint: str | None = Field(default=None, pattern=r"^https?://[A-Za-z0-9.\-]+(:\d{1,5})?/?$")
    snapshot_bucket: str | None = None
    alert_topic_arn: str | None = None
    # Local AWS emulator (LocalStack) for S3, SNS, SQS and EventBridge. Refused when WG_ENV=aws.
    aws_endpoint_url: str | None = Field(default=None, pattern=r"^https?://[A-Za-z0-9.\-]+(:\d{1,5})?/?$")
    # SQS queue an EventBridge schedule rule delivers to; the API runs the scheduled refresh for each message.
    events_queue_url: str | None = Field(default=None, pattern=r"^https?://[A-Za-z0-9.\-]+(:\d{1,5})?/[A-Za-z0-9/_\-]+$")
    events_rule_name: str = Field(default="warmthgrid-scheduled-local", pattern=r"^[A-Za-z0-9._\-]{1,64}$")
    aws_region: str = "ap-south-1"

    # auth
    #   session: accounts, passwords, two-step verification and server-side sessions (production).
    #   demo:    trusts an X-Demo-Role header; only for automated tests (WG_ENV=test).
    auth_mode: Literal["session", "demo"] = "session"
    # Shared secret the web server sends as X-Internal-Key. When set, the API answers
    # nothing (404) without it, so only the web tier can reach it. Required in AWS.
    internal_api_key: SecretStr | None = None
    # AWS: read the key (and the first admin's one-time password) from Secrets Manager at
    # cold start instead of plain Lambda environment variables.
    internal_api_key_secret_arn: str | None = None
    bootstrap_admin_secret_arn: str | None = None
    auth_state_file: str | None = None  # local JSON persistence for accounts and sessions
    message_state_file: str | None = None  # local JSON persistence for team messages
    session_idle_minutes: int = Field(default=30, ge=5, le=24 * 60)
    session_absolute_hours: int = Field(default=12, ge=1, le=24 * 30)
    lockout_threshold: int = Field(default=5, ge=3, le=20)
    lockout_minutes: int = Field(default=15, ge=1, le=24 * 60)
    login_rate_limit: int = Field(default=20, ge=5)   # attempts per client per window
    login_rate_window_s: int = Field(default=900, ge=60)
    mfa_required_roles_csv: str = Field(default="admin,coordinator", alias="WG_MFA_REQUIRED_ROLES")
    # First deployment: initial administrator (must change password + enrol 2-step on first sign-in).
    bootstrap_admin_email: str | None = None
    bootstrap_admin_password: SecretStr | None = None
    # Local development only: create one account per role (refused in AWS).
    seed_demo_users: bool = False
    demo_user_password: SecretStr | None = None
    cors_origins: str = ""

    # weather
    weather_lat: float = 28.6139
    weather_lon: float = 77.2090
    weather_timeout_s: float = 6.0
    weather_retries: int = 2
    weather_cache_ttl_s: int = 900
    weather_offline: bool = False  # force the bundled reference snapshot (tests / no network)
    # external sources (connectors). DUSIB stays off until reuse of its data is approved.
    sachet_enabled: bool = True
    sachet_max_cap_fetches: int = Field(default=120, ge=1, le=200)  # alert files per refresh (each fetched once)
    sachet_request_gap_s: float = Field(default=0.25, ge=0, le=5)    # politeness gap between alert-file requests
    dusib_enabled: bool = False
    # local development only: a background loop that refreshes due sources (recorded as "local_timer").
    # In AWS the EventBridge schedule invokes the scheduled Lambda instead.
    local_source_timer: bool = False

    # agents / models
    # model_provider picks where language models run:
    #   ollama: self-hosted open-weight model (default; local machine or a server you run)
    #   bedrock: Amazon Bedrock. sagemaker: interface only (hosting is planned, not built).
    #   deterministic: no model; template explanations, always labelled.
    model_provider: Literal["ollama", "bedrock", "sagemaker", "deterministic"] = "ollama"
    # Legacy switch kept for existing configs: "deterministic" forces deterministic, "bedrock" forces Bedrock.
    agent_mode: Literal["auto", "bedrock", "deterministic"] = "auto"
    ollama_host: str = Field(default="http://127.0.0.1:11434", pattern=r"^https?://[^\s/]+(:\d+)?/?$")
    # Qwen3 4B Instruct (2507, Apache-2.0): non-thinking variant; fast, clean tool calls (see docs/benchmarks).
    ollama_model: str = "qwen3:4b-instruct"
    ollama_num_ctx: int = Field(default=16384, ge=2048, le=131072)  # Ollama defaults to 4096, too small for tool output
    # Open-weight default (Qwen3, Apache-2.0), same family as the local model. Check it is offered
    # in your account and region (aws bedrock list-foundation-models) before deploying.
    bedrock_model_id: str = "qwen.qwen3-32b-v1:0"
    bedrock_region: str = "us-east-1"
    model_timeout_s: float = Field(default=60.0, ge=5, le=600)
    model_max_tokens: int = Field(default=700, ge=64, le=4096)
    # multi-agent workflow limits (per agent step)
    agent_step_timeout_s: float = Field(default=90.0, ge=1, le=600)
    agent_max_turns: int = Field(default=6, ge=1, le=20)
    agent_max_tool_calls: int = Field(default=8, ge=1, le=30)
    agent_retries: int = Field(default=1, ge=0, le=3)
    agent_inline: bool = False  # run workflows inside the request (AWS without a worker function)
    # AWS: agent runs outlast API Gateway's 30 s limit, so the API hands each run to this worker
    # Lambda with an asynchronous invoke. Unset locally (runs use a background thread).
    workflow_function_name: str | None = Field(default=None, max_length=140, pattern=r"^[A-Za-z0-9:_-]+$")
    # Local only: send that hand-off to `sam local start-lambda` (e.g. http://host.docker.internal:3001).
    lambda_endpoint: str | None = Field(default=None, pattern=r"^https?://[A-Za-z0-9.\-]+(:\d{1,5})?/?$")
    workflow_max_s: float = Field(default=900.0, ge=60, le=900)  # worker timeout; older "running" rows are orphans

    allow_reset: bool = True  # demo reset endpoint; disable for real operations
    log_level: str = "INFO"

    @property
    def active_provider(self) -> str:
        if self.agent_mode == "deterministic":
            return "deterministic"
        if self.agent_mode == "bedrock":
            return "bedrock"
        return self.model_provider

    @property
    def active_model(self) -> str | None:
        return {"ollama": self.ollama_model, "bedrock": self.bedrock_model_id}.get(self.active_provider)

    @property
    def production(self) -> bool:
        return self.env in ("aws", "server")

    @property
    def mfa_required_roles(self) -> set[str]:
        return {r.strip() for r in self.mfa_required_roles_csv.split(",") if r.strip()}

    @model_validator(mode="after")
    def _safe_auth(self) -> "Settings":
        if self.auth_mode == "demo" and self.env != "test":
            raise ValueError("WG_AUTH_MODE=demo trusts client-supplied role headers and is only allowed in tests")
        if self.internal_api_key is None and self.internal_api_key_secret_arn:
            self.internal_api_key = SecretStr(_read_secret(self.internal_api_key_secret_arn, self.aws_region))
        if self.bootstrap_admin_password is None and self.bootstrap_admin_secret_arn and self.bootstrap_admin_email:
            self.bootstrap_admin_password = SecretStr(_read_secret(self.bootstrap_admin_secret_arn, self.aws_region))
        if self.env == "aws" and (self.dynamodb_endpoint or self.lambda_endpoint or self.aws_endpoint_url):
            raise ValueError("WG_DYNAMODB_ENDPOINT / WG_LAMBDA_ENDPOINT / WG_AWS_ENDPOINT_URL are for local AWS tools "
                             "only and are refused in AWS")
        if self.env == "aws" and self.active_provider == "ollama":
            raise ValueError("Lambda cannot reach a self-hosted Ollama: set WG_MODEL_PROVIDER to bedrock or deterministic in AWS")
        if self.production:
            key = self.internal_api_key.get_secret_value() if self.internal_api_key else ""
            if len(key) < 32:
                raise ValueError("WG_INTERNAL_API_KEY (32+ characters) is required in production")
            if self.seed_demo_users:
                raise ValueError("WG_SEED_DEMO_USERS is for local development only")
            if "*" in self.cors_origins:
                raise ValueError("wildcard CORS origin is not allowed in production")
        if self.seed_demo_users and not self.demo_user_password:
            raise ValueError("WG_SEED_DEMO_USERS needs WG_DEMO_USER_PASSWORD")
        return self


def _read_secret(arn: str, region: str) -> str:
    import boto3  # only needed in AWS

    value = boto3.client("secretsmanager", region_name=region).get_secret_value(SecretId=arn)["SecretString"]
    return value.strip()


@lru_cache
def get_settings() -> Settings:
    return Settings()
