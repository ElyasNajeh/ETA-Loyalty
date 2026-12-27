import logging
from asyncio import get_running_loop, timeout
from contextlib import asynccontextmanager
from typing import Annotated

import httpx
from asyncpg import PostgresError
from fastapi import Depends, FastAPI, HTTPException, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.config import API_V1_PREFIX, settings
from app.core.errors import FieldError, document_api_errors, error_response
from app.core.logging import configure_logging, log_async_failure, log_event
from app.core.redis import create_redis, get_redis
from app.core.request_limits import RequestBodyLimit
from app.core.responses import ProtectAPIResponses
from app.db.database import engine, get_db, verify_runtime_role
from app.features.analytics.admission import CustomerReportAdmission
from app.features.auth.route import router as auth_router
from app.features.branches import route as branch_routes
from app.features.customers import route as customer_routes
from app.features.loyalty import route as loyalty_routes
from app.features.marketing import route as marketing_routes
from app.features.marketing.admin import router as marketing_admin_router
from app.features.analytics import route as analytics_routes
from app.features.subscriptions import route as subscription_routes
from app.features.translations.route import router as translation_router
from app.features.merchants import route as merchant_routes
from app.features.rewards import route as reward_routes
from app.features.users.employee_route import router as employee_router
from app.features.users.route import router as users_router
from app.features.wallet import route as wallet_routes
from app.features.wallet.admin import router as wallet_admin_router
from app.features.wallet.management import router as merchant_wallet_router
from app.features.wallet.google import GoogleWallet, load_google_credentials
from app.features.wallet.passkit import load_credentials


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging()
    await verify_runtime_role()
    app.state.customer_report_admission = CustomerReportAdmission()
    app.state.wallet_credentials = (
        load_credentials() if settings.APPLE_WALLET_ENABLED else None
    )
    app.state.google_wallet = (
        GoogleWallet(load_google_credentials())
        if settings.GOOGLE_WALLET_ENABLED
        else None
    )
    app.state.redis = create_redis()
    # Provider GET query parameters can contain business text or a company contact address.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    app.state.provider_http = httpx.AsyncClient(
        timeout=httpx.Timeout(5, connect=3),
        limits=httpx.Limits(max_connections=12, max_keepalive_connections=4),
        follow_redirects=False,
        trust_env=False,
    )
    loop = get_running_loop()
    previous_handler = loop.get_exception_handler()
    loop.set_exception_handler(log_async_failure)
    log_event(logging.INFO, "application_started", environment=settings.APP_ENV)
    try:
        yield
    finally:
        try:
            try:
                try:
                    if app.state.google_wallet is not None:
                        await app.state.google_wallet.aclose()
                finally:
                    try:
                        await app.state.provider_http.aclose()
                    finally:
                        await app.state.redis.aclose()
            finally:
                await engine.dispose()
        finally:
            loop.set_exception_handler(previous_handler)
            log_event(logging.INFO, "application_stopped")


app = FastAPI(
    title=settings.APP_NAME,
    lifespan=lifespan,
    docs_url="/docs" if settings.docs_enabled else None,
    redoc_url="/redoc" if settings.docs_enabled else None,
    openapi_url="/openapi.json" if settings.docs_enabled else None,
)
app.add_middleware(RequestBodyLimit)


@app.get("/health/live", tags=["Health"])
async def liveness() -> dict[str, str]:
    return {"status": "ok"}


@app.get(
    "/health/ready",
    tags=["Health"],
    responses={503: {"description": "Dependency unavailable"}},
)
async def readiness(
    db: Annotated[AsyncSession, Depends(get_db)],
    redis: Annotated[Redis, Depends(get_redis)],
) -> dict[str, str]:
    dependency = "postgresql"
    try:
        async with timeout(3):
            async with db.begin():
                await db.execute(text("SELECT 1"))
            dependency = "redis"
            await redis.ping()
    except (RedisError, SQLAlchemyError, PostgresError, OSError, TimeoutError) as exc:
        log_event(
            logging.WARNING,
            "readiness_dependency_failed",
            dependency=dependency,
            error=type(exc).__name__,
        )
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Service is not ready."
        ) from None
    return {"status": "ok"}


@app.exception_handler(RequestValidationError)
async def redact_validation_input(
    request: Request, exc: RequestValidationError
) -> Response:
    if request.url.path.startswith("/apple-wallet/v1/"):
        return Response(status_code=400)
    issues = exc.errors()
    invalid_keys = {
        error["loc"][:-1] for error in issues if error["loc"][-1:] == ("[key]",)
    }
    errors = []
    for error in issues:
        kind = error["type"]
        location = error["loc"][:1] if kind == "extra_forbidden" else error["loc"]
        for index in range(len(location)):
            if location[: index + 1] in invalid_keys:
                location = location[:index]
                break
        message = "Invalid value." if kind == "value_error" else error["msg"]
        errors.append({"type": kind, "loc": location, "msg": message})
    fields = [
        FieldError(
            field=".".join(str(part) for part in error["loc"][1:]),
            code=error["type"],
            message=error["msg"],
        )
        for error in errors
    ]
    return error_response(request, HTTPException(422, errors), fields=fields)


@app.exception_handler(StarletteHTTPException)
async def http_error(request: Request, exc: StarletteHTTPException) -> Response:
    return error_response(request, exc)


app.add_middleware(ProtectAPIResponses)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["Content-Type"],
    expose_headers=["Content-Disposition", "Retry-After", "X-Request-ID"],
)
app.include_router(users_router, prefix=API_V1_PREFIX)
app.include_router(auth_router, prefix=API_V1_PREFIX)
app.include_router(translation_router, prefix=API_V1_PREFIX)
app.include_router(merchant_routes.platform_router, prefix=API_V1_PREFIX)
app.include_router(merchant_routes.owner_router, prefix=API_V1_PREFIX)
app.include_router(merchant_routes.employee_branding_router, prefix=API_V1_PREFIX)
app.include_router(branch_routes.platform_router, prefix=API_V1_PREFIX)
app.include_router(branch_routes.tenant_router, prefix=API_V1_PREFIX)
app.include_router(employee_router, prefix=API_V1_PREFIX)
app.include_router(customer_routes.staff_router, prefix=API_V1_PREFIX)
app.include_router(customer_routes.support_router, prefix=API_V1_PREFIX)
app.include_router(customer_routes.registration_router, prefix=API_V1_PREFIX)
app.include_router(customer_routes.public_router, prefix=API_V1_PREFIX)
app.include_router(loyalty_routes.staff_router, prefix=API_V1_PREFIX)
app.include_router(loyalty_routes.support_router, prefix=API_V1_PREFIX)
app.include_router(reward_routes.router, prefix=API_V1_PREFIX)
app.include_router(reward_routes.support_router, prefix=API_V1_PREFIX)
app.include_router(wallet_routes.router, prefix=API_V1_PREFIX)
app.include_router(marketing_routes.owner_router, prefix=API_V1_PREFIX)
app.include_router(marketing_routes.support_router, prefix=API_V1_PREFIX)
app.include_router(subscription_routes.platform_router, prefix=API_V1_PREFIX)
app.include_router(wallet_admin_router, prefix=API_V1_PREFIX)
app.include_router(merchant_wallet_router, prefix=API_V1_PREFIX)
app.include_router(marketing_admin_router, prefix=API_V1_PREFIX)
app.include_router(subscription_routes.merchant_router, prefix=API_V1_PREFIX)
app.include_router(subscription_routes.owner_router, prefix=API_V1_PREFIX)
app.include_router(analytics_routes.router, prefix=API_V1_PREFIX)
app.include_router(wallet_routes.protocol)
document_api_errors(app)
