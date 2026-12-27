import re

from fastapi import HTTPException
from starlette.requests import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.config import API_V1_PREFIX
from app.core.errors import error_response

_STANDARD_BODY_BYTES = 64 * 1024
MAX_IMAGE_BYTES = 4 * 1024 * 1024
_IMAGE_UPLOAD = re.compile(
    rf"{API_V1_PREFIX}/(?:(?:merchants/[0-9a-fA-F-]{{32,36}}|my/merchant)/logo"
    r"|my/rewards/[0-9a-fA-F-]{32,36}/image|my/merchant/card-design/strip-image"
    r"|my/branches/[0-9a-fA-F-]{32,36}/card-design)/?",
)


class RequestBodyLimit:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] not in {
            "POST",
            "PUT",
            "PATCH",
            "DELETE",
        }:
            await self.app(scope, receive, send)
            return

        limit = (
            MAX_IMAGE_BYTES + _STANDARD_BODY_BYTES
            if scope["method"] == "PUT" and _IMAGE_UPLOAD.fullmatch(scope["path"])
            else _STANDARD_BODY_BYTES
        )
        for name, value in scope["headers"]:
            if name != b"content-length" or not value.isdigit():
                continue
            digits = value.lstrip(b"0") or b"0"
            if len(digits) > len(str(limit)) or int(digits) > limit:
                response = error_response(
                    Request(scope),
                    HTTPException(413, "The request body exceeds the size limit."),
                )
                await response(scope, receive, send)
                return

        size = 0

        async def bounded_receive() -> Message:
            nonlocal size
            message = await receive()
            size += len(message.get("body", b""))
            if size > limit:
                raise HTTPException(413, "The request body exceeds the size limit.")
            return message

        await self.app(scope, bounded_receive, send)
