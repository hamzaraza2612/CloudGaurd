import logging
import time
import uuid
from collections import Counter

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .config import get_settings
from .deps import require_platform_admin
from .logging_setup import request_id_var, setup_logging
from .routers import agent, alerts, apm, auth, billing, infra, logs, monitoring, observe, oncall, orgs, overview, platform, servers

setup_logging()
log = logging.getLogger("cloudguard.api")
COUNTERS: Counter = Counter()


def create_app() -> FastAPI:
    s = get_settings()
    app = FastAPI(
        title="CloudGuard API",
        version="0.1.0",
        docs_url=None if s.is_production else "/api/docs",
        openapi_url="/api/openapi.json",
        redoc_url=None,
    )
    if s.cors_origins:
        app.add_middleware(
            CORSMiddleware, allow_origins=[o.strip() for o in s.cors_origins.split(",") if o.strip()], allow_credentials=True,
            allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE"], allow_headers=["content-type", "x-csrf-token"],
        )

    @app.middleware("http")
    async def request_context(request: Request, call_next):
        rid = request.headers.get("x-request-id", "")
        rid = rid if rid and len(rid) <= 64 and rid.replace("-", "").isalnum() else uuid.uuid4().hex
        request.state.request_id = rid
        token = request_id_var.set(rid)
        start = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            COUNTERS["requests_5xx"] += 1
            log.exception("unhandled error", extra={"path": request.url.path})
            response = JSONResponse({"detail": "Internal server error", "request_id": rid}, status_code=500)
        finally:
            request_id_var.reset(token)
        ms = round((time.perf_counter() - start) * 1000, 1)
        path = request.url.path
        COUNTERS["requests_total"] += 1
        if response.status_code >= 500:
            COUNTERS["requests_5xx"] += 1
        elif response.status_code >= 400:
            COUNTERS["requests_4xx"] += 1
        if path.startswith("/api/v1/agent/"):
            COUNTERS["agent_requests"] += 1
            if "/logs/" in path and response.status_code >= 400:
                COUNTERS["log_upload_failures"] += 1
        COUNTERS["latency_ms_sum"] += ms
        response.headers["X-Request-ID"] = rid
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers.setdefault("Cache-Control", "no-store")
        if ms > 1000 or response.status_code >= 500:
            log.warning("slow or failed request", extra={"path": path, "status": response.status_code, "ms": ms})
        return response

    @app.exception_handler(RequestValidationError)
    async def validation_handler(request: Request, exc: RequestValidationError):
        errors = [{"loc": [str(x) for x in e.get("loc", [])], "msg": e.get("msg")} for e in exc.errors()][:20]
        return JSONResponse({"detail": "Invalid request", "errors": errors}, status_code=422)

    for r in (platform, auth, orgs, servers, agent, logs, alerts, billing, monitoring, apm, observe, overview, oncall, infra):
        app.include_router(r.router)

    @app.get("/api/v1/internal/metrics", tags=["platform"])
    def internal_metrics(_=Depends(require_platform_admin)):
        return dict(COUNTERS)

    @app.get("/api/v1/{path:path}", include_in_schema=False)
    def unknown(path: str):
        raise HTTPException(status_code=404, detail="Not found")

    return app


app = create_app()
