"""FastAPI application factory. Runs locally under uvicorn and on AWS Lambda via Mangum."""
from __future__ import annotations

import os

import logging
import time
import uuid

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

import hmac

from app.api.auth_routes import router as auth_router
from app.api.message_routes import router as message_router
from app.api.deps import ActionRequired, Unauthenticated, configure_logging, envelope
from app.api.routes import router
from app.api.source_routes import router as source_router
from app.config import Settings, get_settings
from app.data.seed import build_seed
from app.connectors.dusib import DusibConnector
from app.connectors.open_meteo import OpenMeteoConnector
from app.connectors.sachet import SachetConnector
from app.connectors.service import SourceService
from app.engines.weather import WeatherService
from app.domain.models import Role
from app.services.auth import AuthError, AuthService, PolicyError, RateLimited
from app.services.metrics import Metrics
from app.services.auth_store import AuthStore, DynamoAuthStore, MemoryAuthStore
from app.services.messaging import DynamoMessageStore, MemoryMessageStore, MessageStore, MessagingService, SlowDown
from app.services.cloud import CloudOutputs, EventBridgeQueueConsumer, scheduled_run
from app.api.resource_routes import router as resource_router
from app.services.platform import ForbiddenError, Platform, ValidationFailed
from app.services.repository import ConflictError, DynamoRepository, MemoryRepository, NotFoundError, Repository

log = logging.getLogger("warmthgrid.api")
MAX_BODY = 64 * 1024


def dynamodb_client(s: Settings):
    """One boto3 client for every DynamoDB store; DynamoDB Local when WG_DYNAMODB_ENDPOINT is set."""
    import boto3

    if s.dynamodb_endpoint:
        # DynamoDB Local accepts any credentials; set placeholders only if none are configured.
        os.environ.setdefault("AWS_ACCESS_KEY_ID", "local")
        os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "local")
        return boto3.client("dynamodb", region_name=s.aws_region, endpoint_url=s.dynamodb_endpoint)
    return boto3.client("dynamodb", region_name=s.aws_region)


def build_repo(s: Settings) -> Repository:
    if s.storage == "dynamodb":
        repo = DynamoRepository(s.table_name, s.aws_region, client=dynamodb_client(s))
        if not repo.list_locations():
            locs, obs = build_seed()
            repo.reset(locs, obs)
        return repo
    repo = MemoryRepository(s.state_file)
    if repo.is_empty():
        locs, obs = build_seed()
        repo.reset(locs, obs)
    return repo


def build_auth_store(s: Settings) -> AuthStore:
    if s.storage == "dynamodb":
        return DynamoAuthStore(s.table_name, s.aws_region, client=dynamodb_client(s))
    return MemoryAuthStore(s.auth_state_file)


def build_limiter(s: Settings):
    """Sign-in limiter: shared through DynamoDB when the app stores data there, in-process otherwise."""
    from app.services.auth import ClientLimiter
    from app.services.ratelimit import DynamoLimiter
    local = ClientLimiter(s.login_rate_limit, s.login_rate_window_s)
    if s.storage == "dynamodb":
        return DynamoLimiter(s.table_name, dynamodb_client(s), s.login_rate_limit, s.login_rate_window_s, local)
    return local


def build_message_store(s: Settings) -> MessageStore:
    if s.storage == "dynamodb":
        return DynamoMessageStore(s.table_name, s.aws_region, client=dynamodb_client(s))
    return MemoryMessageStore(s.message_state_file)


def seed_accounts(auth: AuthService, s: Settings) -> None:
    """Local development: one account per role with a shared known password, so the
    app can be explored without an invite flow. Refused in AWS by Settings."""
    if not s.seed_demo_users or not s.demo_user_password:
        return
    pw = s.demo_user_password.get_secret_value()
    for email, name, role in [("admin@example.org", "Asha Verma", Role.ADMIN),
                              ("coordinator@example.org", "Rohan Mehta", Role.COORDINATOR),
                              ("field@example.org", "Imran Qureshi", Role.FIELD),
                              ("viewer@example.org", "Neha Kapoor", Role.VIEWER)]:
        auth.ensure_user(email, name, role, pw)


def bootstrap_admin(auth: AuthService, s: Settings) -> None:
    """First deployment: create the initial administrator from env if no accounts exist.
    The password is a one-time value; the admin must change it and enrol 2-step on first sign-in."""
    email, pw = s.bootstrap_admin_email, s.bootstrap_admin_password
    if email and pw and not auth.store.list_users():
        auth.ensure_user(email, "Administrator", Role.ADMIN, pw.get_secret_value(), must_change=True)


def create_app(settings: Settings | None = None, repo: Repository | None = None,
               weather: WeatherService | None = None, auth_store: AuthStore | None = None,
               message_store: MessageStore | None = None) -> FastAPI:
    s = settings or get_settings()
    configure_logging(s.log_level)
    docs = s.env == "local"
    app = FastAPI(title="WarmthGrid API", version="1.0.0",
                  docs_url="/docs" if docs else None, redoc_url=None, openapi_url="/openapi.json" if docs else None,
                  description="Winter-relief intelligence: weather, warmth gaps, LP allocation, human-approved dispatch. "
                              "Operational data is SIMULATED pilot data.")
    app.state.settings = s
    app.state.platform = Platform(repo or build_repo(s), weather or WeatherService(s))
    from app.agents.workflow import WorkflowEngine

    app.state.workflows = WorkflowEngine(app.state.platform, s)
    app.state.sources = SourceService(app.state.platform.repo, [
        OpenMeteoConnector(s, app.state.platform.weather), SachetConnector(s), DusibConnector(s)],
        on_update={"dusib": app.state.platform.sync_dusib})
    if s.dusib_enabled:  # load real shelters from the last stored fetch, without waiting for the next refresh
        st = app.state.platform.repo.get_source_state("dusib")
        if st and st.payload:
            try:
                app.state.platform.sync_dusib(st.payload)
            except Exception:  # noqa: BLE001 - startup must not fail on a bad stored payload; it is logged
                log.exception("dusib import at startup failed")
    app.state.cloud = CloudOutputs(s, app.state.platform)
    if app.state.cloud.enabled:
        app.state.platform.listeners.append(app.state.cloud.on_event)
        app.state.sources.listeners.append(app.state.cloud.on_source)
    app.state.events_consumer = None
    if s.events_queue_url and s.env == "local":  # EventBridge (LocalStack) drives refreshes; no local timer
        app.state.events_consumer = EventBridgeQueueConsumer(
            app.state.cloud, s.events_queue_url, s.events_rule_name,
            lambda actor: scheduled_run(app.state.platform, app.state.sources, app.state.cloud, actor)).start()
    elif s.local_source_timer and s.env == "local":
        app.state.source_timer = app.state.sources.start_local_timer()
    app.state.auth = AuthService(s, auth_store or build_auth_store(s), app.state.platform.repo,
                                 limiter=build_limiter(s) if auth_store is None else None)
    app.state.messaging = MessagingService(message_store or build_message_store(s), app.state.platform.audit)
    app.state.messaging.ensure_defaults()
    app.state.platform.listeners.append(app.state.messaging.on_event)
    seed_accounts(app.state.auth, s)
    bootstrap_admin(app.state.auth, s)
    internal_key = s.internal_api_key.get_secret_value().encode() if s.internal_api_key else None
    # The browser never calls this API directly (the web tier proxies it), so CORS is
    # only opened for explicitly listed origins, e.g. a local tool during development.
    origins = [o.strip() for o in s.cors_origins.split(",") if o.strip()]
    if origins:
        app.add_middleware(CORSMiddleware, allow_origins=origins, allow_methods=["GET", "POST", "PUT"],
                           allow_credentials=False,
                           allow_headers=["Content-Type", "If-Match", "Idempotency-Key", "X-Request-Id"])
    app.state.platform.sources = app.state.sources

    app.state.metrics = Metrics()

    @app.middleware("http")
    async def request_context(request: Request, call_next):
        rid = request.headers.get("x-request-id", "")
        request.state.request_id = rid if 0 < len(rid) <= 64 and rid.replace("-", "").isalnum() else str(uuid.uuid4())
        if internal_key is not None and request.url.path != "/health":
            supplied = request.headers.get("x-internal-key", "").encode()
            if not hmac.compare_digest(supplied, internal_key):
                # Indistinguishable from a missing route: the API is not public.
                return JSONResponse({"detail": "Not Found"}, status_code=404)
        if int(request.headers.get("content-length") or 0) > MAX_BODY:
            return JSONResponse(envelope(request, error={"code": "PAYLOAD_TOO_LARGE", "message": "Request body too large"}),
                                status_code=413)
        t0 = time.perf_counter()
        response = await call_next(request)
        response.headers.update({"X-Request-Id": request.state.request_id, "X-Content-Type-Options": "nosniff",
                                 "X-Frame-Options": "DENY", "Cache-Control": "no-store",
                                 "Referrer-Policy": "no-referrer",
                                 "Strict-Transport-Security": "max-age=63072000; includeSubDomains",
                                 "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'"})
        ms = round((time.perf_counter() - t0) * 1000, 1)
        route = getattr(request.scope.get("route"), "path", None) or "unmatched"   # template, not the raw path
        app.state.metrics.record_request(request.method, route, response.status_code, ms)
        log.info("request", extra={"method": request.method, "path": request.url.path, "route": route,
                                   "status": response.status_code, "ms": ms, "request_id": request.state.request_id})
        return response

    def err(request: Request, status: int, code: str, message: str, details=None):
        return JSONResponse(envelope(request, error={"code": code, "message": message, "details": details or []}),
                            status_code=status)

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError):
        details = [{"field": ".".join(str(x) for x in e["loc"][1:]), "reason": e["type"], "message": e["msg"]}
                   for e in exc.errors()]
        return err(request, 400, "VALIDATION_ERROR", "Request validation failed", details)

    @app.exception_handler(ValidationFailed)
    async def _vf(request: Request, exc: ValidationFailed):
        return err(request, 422, "UNPROCESSABLE_ENTITY", str(exc))

    @app.exception_handler(NotFoundError)
    async def _nf(request: Request, exc: NotFoundError):
        return err(request, 404, "NOT_FOUND", str(exc))

    @app.exception_handler(ConflictError)
    async def _cf(request: Request, exc: ConflictError):
        return err(request, 409, "CONFLICT", str(exc))

    @app.exception_handler(ForbiddenError)
    async def _fb(request: Request, exc: ForbiddenError):
        p = getattr(request.state, "principal", None)
        if p is not None and exc.action:  # every refused action is in the audit history, with the layer that refused it
            try:
                request.app.state.platform.audit(p, "authz.denied", "action", exc.action, layer=exc.layer,
                                                 reason=str(exc), path=request.url.path)
            except Exception:  # noqa: BLE001 - recording a denial must never turn it into a 500
                log.exception("could not audit a denied action")
        return err(request, 403, "FORBIDDEN", str(exc))

    @app.exception_handler(Unauthenticated)
    async def _ua(request: Request, exc: Unauthenticated):
        return err(request, 401, "UNAUTHORIZED", str(exc))

    @app.exception_handler(AuthError)
    async def _auth(request: Request, exc: AuthError):
        app.state.metrics.count(f"auth.{exc.code.lower()}")
        r = err(request, 401, exc.code, str(exc))
        if exc.code == "SESSION_EXPIRED":
            r.headers["X-Clear-Session"] = "1"
        return r

    @app.exception_handler(RateLimited)
    async def _rl(request: Request, exc: RateLimited):
        app.state.metrics.count("auth.rate_limited")
        r = err(request, 429, "RATE_LIMITED", str(exc))
        r.headers["Retry-After"] = str(exc.retry_after)
        return r

    @app.exception_handler(SlowDown)
    async def _sd(request: Request, exc: SlowDown):
        r = err(request, 429, "RATE_LIMITED", str(exc))
        r.headers["Retry-After"] = "30"
        return r

    @app.exception_handler(PolicyError)
    async def _pe(request: Request, exc: PolicyError):
        return err(request, 400, "POLICY_ERROR", str(exc),
                   [{"field": "", "reason": "policy", "message": m} for m in exc.details])

    @app.exception_handler(ActionRequired)
    async def _ar(request: Request, exc: ActionRequired):
        msg = {"password_change": "Set a new password to continue.",
               "mfa_enrollment": "Turn on two-step verification to continue."}.get(exc.reason, "Finish setting up your account.")
        return err(request, 403, "ACTION_REQUIRED", msg, [{"field": "", "reason": exc.reason, "message": msg}])

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception):
        app.state.metrics.count("unhandled_error")
        log.exception("unhandled error", extra={"request_id": getattr(request.state, "request_id", None)})
        return err(request, 500, "INTERNAL_ERROR", "An unexpected error occurred")

    @app.get("/health")
    def health(request: Request):
        pf: Platform = app.state.platform
        checks = {"storage": "ok", "weather_cache": "ok" if pf.weather.last_error is None else "degraded"}
        try:
            pf.repo.get_scenario()
        except Exception:  # noqa: BLE001
            checks["storage"] = "error"
        status = "ok" if checks["storage"] == "ok" else "error"
        return JSONResponse(envelope(request, {"status": status, "checks": checks}),
                            status_code=200 if status == "ok" else 503)

    app.include_router(auth_router)
    app.include_router(message_router)
    app.include_router(resource_router)  # before the generic /dispatches/{plan_id}/{action} route
    app.include_router(router)
    app.include_router(source_router)
    return app


app = create_app()
