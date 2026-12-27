import logging
from time import perf_counter
from uuid import uuid4

from fastapi import HTTPException, Request
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.errors import error_response
from app.core.logging import log_event, request_id


class ProtectAPIResponses:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        identifier = uuid4().hex
        token = request_id.set(identifier)
        started = perf_counter()
        status_code = None

        async def send_headers(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
                headers = MutableHeaders(scope=message)
                headers["X-Request-ID"] = identifier
                headers["Cache-Control"] = "no-store"
                headers["X-Content-Type-Options"] = "nosniff"
                headers["X-Frame-Options"] = "DENY"
                headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
            await send(message)

        try:
            try:
                await self.app(scope, receive, send_headers)
            except Exception as exc:
                log_event(logging.ERROR, "request_failed", error=type(exc).__name__)
                if status_code is not None:
                    raise
                response = error_response(
                    Request(scope), HTTPException(500, "An unexpected error occurred.")
                )
                await response(scope, receive, send_headers)
        finally:
            if status_code is not None:
                log_event(
                    logging.WARNING if status_code in {401, 403, 429} else logging.INFO,
                    "request_completed",
                    method=scope["method"],
                    route=getattr(scope.get("route"), "path", None),
                    status=status_code,
                    duration_ms=round((perf_counter() - started) * 1000, 2),
                )
            request_id.reset(token)
