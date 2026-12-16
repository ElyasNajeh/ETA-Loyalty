from fastapi import HTTPException
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

_STANDARD_BODY_BYTES = 64 * 1024
MAX_UPLOAD_BYTES = 10 * 1024 * 1024
_MAX_IMPORT_REQUEST_BYTES = MAX_UPLOAD_BYTES + 64 * 1024


class RequestBodyLimit:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] not in {"POST", "PUT", "PATCH", "DELETE"}:
            await self.app(scope, receive, send)
            return

        limit = _MAX_IMPORT_REQUEST_BYTES if scope["path"].endswith("/import") else _STANDARD_BODY_BYTES
        for name, value in scope["headers"]:
            if name != b"content-length" or not value.isdigit():
                continue
            digits = value.lstrip(b"0") or b"0"
            if len(digits) > len(str(limit)) or int(digits) > limit:
                response = JSONResponse({"detail": "The request body exceeds the size limit."}, 413)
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
