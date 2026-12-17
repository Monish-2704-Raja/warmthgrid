"""FastAPI application factory. Runs locally under uvicorn and on AWS Lambda via Mangum."""
from __future__ import annotations

import logging
import time
import uuid

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.deps import Unauthenticated, configure_logging, envelope
from app.api.routes import router
from app.config import Settings, get_settings
from app.data.seed import build_seed
from app.engines.weather import WeatherService
from app.services.platform import ForbiddenError, Platform, ValidationFailed
from app.services.repository import ConflictError, DynamoRepository, MemoryRepository, NotFoundError, Repository

log = logging.getLogger("warmthgrid.api")
MAX_BODY = 64 * 1024


def build_repo(s: Settings) -> Repository:
    if s.storage == "dynamodb":
        repo = DynamoRepository(s.table_name, s.aws_region)
        if not repo.list_locations():
            locs, obs = build_seed()
            repo.reset(locs, obs)
        return repo
    repo = MemoryRepository(s.state_file)
    if repo.is_empty():
        locs, obs = build_seed()
        repo.reset(locs, obs)
    return repo


def create_app(settings: Settings | None = None, repo: Repository | None = None,
               weather: WeatherService | None = None) -> FastAPI:
    s = settings or get_settings()
    configure_logging(s.log_level)
    app = FastAPI(title="WarmthGrid API", version="1.0.0",
                  description="Winter-relief intelligence: weather, warmth gaps, LP allocation, human-approved dispatch. "
                              "Operational data is SIMULATED pilot data.")
    app.state.platform = Platform(repo or build_repo(s), weather or WeatherService(s))
    app.add_middleware(CORSMiddleware, allow_origins=[o.strip() for o in s.cors_origins.split(",") if o.strip()],
                       allow_methods=["GET", "POST", "PUT"], allow_credentials=False,
                       allow_headers=["Content-Type", "Authorization", "If-Match", "Idempotency-Key",
                                      "X-Demo-Role", "X-Demo-User", "X-Request-Id"])

    @app.middleware("http")
    async def request_context(request: Request, call_next):
        rid = request.headers.get("x-request-id", "")
        request.state.request_id = rid if 0 < len(rid) <= 64 and rid.replace("-", "").isalnum() else str(uuid.uuid4())
        if int(request.headers.get("content-length") or 0) > MAX_BODY:
            return JSONResponse(envelope(request, error={"code": "PAYLOAD_TOO_LARGE", "message": "Request body too large"}),
                                status_code=413)
        t0 = time.perf_counter()
        response = await call_next(request)
        response.headers.update({"X-Request-Id": request.state.request_id, "X-Content-Type-Options": "nosniff",
                                 "X-Frame-Options": "DENY", "Cache-Control": "no-store",
                                 "Referrer-Policy": "no-referrer"})
        log.info("request", extra={"method": request.method, "path": request.url.path, "status": response.status_code,
                                   "ms": round((time.perf_counter() - t0) * 1000, 1),
                                   "request_id": request.state.request_id})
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
        return err(request, 403, "FORBIDDEN", str(exc))

    @app.exception_handler(Unauthenticated)
    async def _ua(request: Request, exc: Unauthenticated):
        return err(request, 401, "UNAUTHORIZED", str(exc))

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception):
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
        return JSONResponse(envelope(request, {"status": status, "checks": checks, "env": s.env,
                                               "storage": s.storage, "auth_mode": s.auth_mode}),
                            status_code=200 if status == "ok" else 503)

    app.include_router(router)
    return app


app = create_app()
