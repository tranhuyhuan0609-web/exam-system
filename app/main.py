"""The API process: the V11.3 /api/v1 modules only (the V1 server-rendered site is gone; Next.js is the only UI).

Every error is JSON (FastAPI's handlers). Sign-in is a JWT (`POST /api/v1/auth/login`): no session cookie is set.
"""

from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlparse

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from starlette.middleware.base import BaseHTTPMiddleware

from app.config import get_settings
from app.db import SessionLocal
from app.modules.access.router import router as access_router
from app.modules.ai_gateway.router import router as ai_gateway_router
from app.modules.analytics.router import router as analytics_router
from app.modules.assembly.router import router as assembly_router
from app.modules.assets.router import router as assets_router
from app.modules.assignments.router import router as assignments_router
from app.modules.attempts.router import router as attempts_router
from app.modules.audit.router import router as audit_router
from app.modules.authoring.router import router as authoring_router
from app.modules.billing.router import router as billing_router
from app.modules.classes.router import router as classes_router
from app.modules.config.router import router as config_router
from app.modules.content.bank_router import bank_router as content_bank_router
from app.modules.content.router import router as content_router
from app.modules.crawler.router import router as crawler_router
from app.modules.curriculum.router import router as curriculum_router
from app.modules.dashboard.router import router as dashboard_router
from app.modules.dedup.router import router as dedup_router
from app.modules.delivery.router import router as delivery_router
from app.modules.drive_sync.router import router as drive_sync_router
from app.modules.error_notebook.router import router as error_notebook_router
from app.modules.exam_import.router import router as exam_import_router
from app.modules.explanations.router import router as explanations_router
from app.modules.extraction.router import router as extraction_router
from app.modules.flashcards.router import router as flashcards_router
from app.modules.frameworks.router import router as frameworks_router
from app.modules.generation.router import router as generation_router
from app.modules.gradebook.router import router as gradebook_router
from app.modules.grading.router import router as grading_router
from app.modules.ingestion.router import router as ingestion_router
from app.modules.ingestion.router import stream_router as ingestion_stream_router
from app.modules.knowledge_graph.router import router as knowledge_graph_router
from app.modules.layout.router import router as layout_router
from app.modules.learning_path.router import router as learning_path_router
from app.modules.mastery.router import router as mastery_router
from app.modules.notifications.router import router as notifications_router
from app.modules.outbox.router import router as outbox_router
from app.modules.parsers.router import router as parsers_router
from app.modules.practice.blueprint_router import blueprint_router as practice_blueprint_router
from app.modules.practice.blueprint_router import paper_router as practice_paper_router
from app.modules.practice.router import router as practice_router
from app.modules.privacy.public import configure_key_service
from app.modules.privacy.router import router as privacy_router
from app.modules.quality.router import router as quality_router
from app.modules.questions.router import router as questions_router
from app.modules.recommendations.router import router as recommendations_router
from app.modules.review.router import router as review_router
from app.modules.search.router import router as search_router
from app.modules.taxonomy.router import router as taxonomy_router
from app.modules.teacher_copilot.router import router as teacher_copilot_router
from app.modules.tutor.router import router as tutor_router
from app.modules.vertical_packs.router import router as vertical_packs_router
from app.platform.branding import BRAND_NAME, BRAND_SEO_DESCRIPTION
from app.platform.edge import EdgeConfig, EdgeLimits, EdgeSecurityMiddleware
from app.platform.http_security import build_security_headers
from app.platform.metrics import PrometheusMiddleware, metrics_authorized, render_metrics
from app.platform.readiness import default_checks, run_readiness
from app.platform.sliding_window import (
    MemorySlidingWindowLimiter,
    RedisSlidingWindowLimiter,
    SlidingWindowLimiter,
)

settings = get_settings()
# PII keys: the process-wide default stays in memory (dev, tests) unless KEY_SERVICE_BACKEND names a durable one.
if settings.key_service_backend.strip().lower() != "memory":
    configure_key_service(settings)
is_dev = settings.app_env.lower() in ("dev", "development", "test", "testing")


class CSRFProtectMiddleware(BaseHTTPMiddleware):
    """Enforces Origin / Referer validation on all state-modifying requests (POST, PUT, DELETE, PATCH).

    Protects all HTML form posts and AJAX endpoints against Cross-Site Request Forgery (CSRF).
    """

    SAFE_METHODS = {"GET", "HEAD", "OPTIONS", "TRACE"}

    @staticmethod
    def _is_stateless_bearer_call(request: Request) -> bool:
        """A /api/v1 call that authenticates with an explicit Bearer token and carries no session cookie.

        A bearer token is not an ambient credential (a browser never attaches it on its own), so a forged
        cross-site request cannot use it; the Next.js proxy forwards such calls with a foreign Origin.
        """
        if not request.url.path.startswith("/api/v1/"):
            return False
        if "exam_session" in request.cookies:
            return False
        if request.url.path in {"/api/v1/auth/login", "/api/v1/auth/register"}:
            return True  # carries the credentials in the body, sets no cookie: nothing ambient to forge
        return request.headers.get("authorization", "").lower().startswith("bearer ")

    async def dispatch(self, request: Request, call_next):
        if request.method not in self.SAFE_METHODS and not self._is_stateless_bearer_call(request):
            origin = request.headers.get("origin")
            referer = request.headers.get("referer")
            host = request.headers.get("host") or request.url.netloc

            if origin:
                origin_netloc = urlparse(origin).netloc
                if origin_netloc != host:
                    return Response(
                        "403 Forbidden: CSRF Origin verification failed.",
                        status_code=403,
                        media_type="text/plain",
                    )
            elif referer:
                referer_netloc = urlparse(referer).netloc
                if referer_netloc != host:
                    return Response(
                        "403 Forbidden: CSRF Referer verification failed.",
                        status_code=403,
                        media_type="text/plain",
                    )
            else:
                # Neither Origin nor Referer provided
                if not is_dev and not request.headers.get("authorization"):
                    return Response(
                        "403 Forbidden: Missing CSRF Origin or Referer header.",
                        status_code=403,
                        media_type="text/plain",
                    )
        return await call_next(request)


app = FastAPI(
    title=BRAND_NAME,
    description=BRAND_SEO_DESCRIPTION,
    version="0.1.0",
    docs_url="/docs" if is_dev else None,
    redoc_url="/redoc" if is_dev else None,
    openapi_url="/openapi.json" if is_dev else None,
)
app.add_middleware(CSRFProtectMiddleware)

# Cross-origin browser calls only for the origins listed in CORS_ALLOWED_ORIGINS (validated at start-up: never "*" or
# http:// outside dev/test). Empty: no CORS middleware, the Next.js server proxies /api/v1 same-origin. Bearer tokens,
# not cookies, authenticate these calls, so credentials are never allowed cross-origin.
if settings.cors_origin_list:
    from fastapi.middleware.cors import CORSMiddleware

    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.cors_origin_list),
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "Idempotency-Key",
            "X-Correlation-Id",
            "X-Tenant-Id",
            "X-Membership-Id",
        ],
        expose_headers=["X-Correlation-Id", "Retry-After"],
        max_age=600,
    )


def _edge_limiter() -> SlidingWindowLimiter | None:
    """EDGE_RATE_LIMIT_BACKEND: "" means off in dev/test and Redis elsewhere (with a per-worker memory fallback)."""
    backend = settings.edge_rate_limit_backend.strip().lower() or ("off" if is_dev else "redis")
    if backend == "off":
        return None
    if backend == "memory":
        return MemorySlidingWindowLimiter()
    return RedisSlidingWindowLimiter(settings.redis_url, fallback=MemorySlidingWindowLimiter())


# Request metrics (route templates only, no PII): inside the edge, so a 429 the edge refuses is not counted here.
app.add_middleware(PrometheusMiddleware)

# Added last = outermost: a refused request never reaches CSRF, a route or the database; every response (429s and
# CSRF 403s included) carries the security headers. HSTS only where the API is served over HTTPS.
app.add_middleware(
    EdgeSecurityMiddleware,
    config=EdgeConfig(
        security_headers=build_security_headers(hsts_enabled=not is_dev) if settings.security_headers_enabled else {},
        limiter=_edge_limiter(),
        limits=EdgeLimits(
            anonymous_per_window=settings.edge_rate_limit_anonymous_per_minute,
            authenticated_per_window=settings.edge_rate_limit_authenticated_per_minute,
            window_seconds=60.0,
        ),
        trusted_proxies=settings.trusted_proxies,
    ),
)
# Local storage only: question figures and 2-page PDF previews are public; uploads and pages are never mounted.
if settings.storage_backend == "local":
    _figures = Path(settings.data_dir) / "media" / "figures"
    _figures.mkdir(parents=True, exist_ok=True)
    app.mount("/media/figures", StaticFiles(directory=_figures), name="figures")
    _previews = Path(settings.data_dir) / "media" / "previews"
    _previews.mkdir(parents=True, exist_ok=True)
    app.mount("/media/previews", StaticFiles(directory=_previews), name="previews")

# V11.3 /api/v1 modules (JWT bearer auth; tenant context bound per transaction for RLS).
for _module_router in (
    outbox_router,
    taxonomy_router,
    curriculum_router,
    assets_router,
    ingestion_router,
    ingestion_stream_router,
    config_router,
    access_router,
    privacy_router,
    content_router,
    content_bank_router,  # after content_router: /content/{id} would swallow /content/published
    authoring_router,
    ai_gateway_router,
    audit_router,
    parsers_router,
    layout_router,
    extraction_router,
    review_router,
    quality_router,
    questions_router,
    dedup_router,
    exam_import_router,
    search_router,
    frameworks_router,
    assembly_router,
    delivery_router,
    attempts_router,
    grading_router,
    knowledge_graph_router,
    dashboard_router,
    learning_path_router,
    practice_router,
    practice_paper_router,
    practice_blueprint_router,
    error_notebook_router,
    classes_router,
    assignments_router,
    gradebook_router,
    notifications_router,
    flashcards_router,
    tutor_router,
    explanations_router,
    crawler_router,
    drive_sync_router,
    generation_router,
    mastery_router,
    recommendations_router,
    teacher_copilot_router,
    analytics_router,
    billing_router,
    vertical_packs_router,
):
    app.include_router(_module_router)


@app.get("/health")
async def health() -> dict:
    return {"status": "ok"}


@app.get("/health/db")
async def health_db() -> dict:
    async with SessionLocal() as session:
        await session.execute(text("SELECT 1"))
    return {"status": "ok", "database": "up"}


@app.get("/api/v1/health/ready")
async def health_ready() -> JSONResponse:
    """Deep readiness (load balancer / Kubernetes / staging): PostgreSQL, and Redis / Vault when this process uses
    them. 200 when all are reachable (Vault unsealed), 503 otherwise; `/health` stays the dependency-free liveness."""
    report = await run_readiness(default_checks(settings, SessionLocal))
    return JSONResponse(
        report.as_json(), status_code=200 if report.ready else 503, headers={"Cache-Control": "no-store"}
    )


@app.get("/metrics", include_in_schema=False)
async def metrics(request: Request) -> Response:
    """Prometheus exposition (route templates and status classes only). Bearer METRICS_TOKEN outside dev/test."""
    if not metrics_authorized(request.headers.get("authorization"), settings.metrics_token.strip()):
        return Response(
            "401 Unauthorized", status_code=401, media_type="text/plain", headers={"WWW-Authenticate": "Bearer"}
        )
    body, content_type = render_metrics()
    return Response(body, media_type=content_type, headers={"Cache-Control": "no-store"})


@app.get("/api/time")
async def server_time() -> dict:
    """Authoritative server clock. Clients use it to compute their offset; client time is never trusted."""
    return {"server_time": datetime.now(UTC).isoformat()}
