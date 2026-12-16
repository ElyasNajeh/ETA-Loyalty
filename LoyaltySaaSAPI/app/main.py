import logging
from asyncio import timeout
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from redis.asyncio import Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff
from redis.exceptions import RedisError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.middleware.base import RequestResponseEndpoint

from app.core.config import settings
from app.core.request_limits import RequestBodyLimit
from app.db.db import engine, get_db
from app.features.admins.route import router as admins_router
from app.features.auth.route import router as auth_router
from app.features.auth.rate_limit import get_login_redis
from app.features.dashboard.route import router as dashboard_router
from app.features.expense_categories.route import router as expense_categories_router
from app.features.expenses.route import router as expenses_router
from app.features.livestock.route import router as livestock_router
from app.features.partner_accounts.route import router as partner_accounts_router
from app.features.partners.route import router as partners_router
from app.features.receipts.route import router as receipts_router
from app.features.revenues.route import router as revenues_router

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.login_redis = Redis.from_url(
        settings.REDIS_URL,
        socket_connect_timeout=2,
        socket_timeout=2,
        # Replaying a timed-out Lua call could count a single failure twice.
        retry=Retry(NoBackoff(), 0),
    )
    try:
        yield
    finally:
        try:
            await app.state.login_redis.aclose()
        finally:
            await engine.dispose()


app = FastAPI(
    title=settings.APP_NAME,
    lifespan=lifespan,
    docs_url="/docs" if settings.API_DOCS_ENABLED else None,
    redoc_url="/redoc" if settings.API_DOCS_ENABLED else None,
    openapi_url="/openapi.json" if settings.API_DOCS_ENABLED else None,
)
app.add_middleware(RequestBodyLimit)


@app.get("/health/live", tags=["Health"])
async def liveness() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/health/ready", tags=["Health"], responses={503: {"description": "Dependency unavailable"}})
async def readiness(
    db: Annotated[AsyncSession, Depends(get_db)],
    redis: Annotated[Redis, Depends(get_login_redis)],
) -> dict[str, str]:
    try:
        async with timeout(3):
            async with db.begin():
                await db.execute(text("SELECT 1"))
            await redis.ping()
    except (RedisError, SQLAlchemyError, OSError, TimeoutError):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Service is not ready.") from None
    return {"status": "ok"}


@app.exception_handler(RequestValidationError)
async def redact_validation_input(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    errors = [
        {key: error[key] for key in ("type", "loc", "msg")}
        for error in exc.errors()
    ]
    return JSONResponse(status_code=422, content={"detail": errors})


@app.middleware("http")
async def protect_api_responses(
    request: Request, call_next: RequestResponseEndpoint
) -> Response:
    try:
        response = await call_next(request)
    except Exception as exc:
        # Exception text and tracebacks can contain SQL parameters or credentials.
        logger.error("Unexpected application error (%s)", type(exc).__name__)
        response = JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"detail": "An unexpected error occurred."},
        )
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    return response


app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
    expose_headers=["Content-Disposition", "Retry-After", "WWW-Authenticate"],
)
app.include_router(expense_categories_router)
app.include_router(expenses_router)
app.include_router(admins_router)
app.include_router(auth_router)
app.include_router(partners_router)
app.include_router(revenues_router)
app.include_router(receipts_router)
app.include_router(livestock_router)
app.include_router(partner_accounts_router)
app.include_router(dashboard_router)
