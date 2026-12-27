from http import HTTPStatus
from typing import Any

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.config import API_V1_PREFIX
from app.core.logging import request_id


class FieldError(BaseModel):
    field: str
    code: str
    message: str


class ErrorBody(BaseModel):
    code: str
    message: str
    request_id: str
    detail: str | dict[str, Any] | list[dict[str, Any]]
    field_errors: list[FieldError] | None = None


STATUS_CODES = {
    400: "BAD_REQUEST",
    401: "AUTHENTICATION_REQUIRED",
    403: "INSUFFICIENT_PERMISSIONS",
    404: "RESOURCE_NOT_FOUND",
    405: "METHOD_NOT_ALLOWED",
    409: "BUSINESS_CONFLICT",
    413: "CONTENT_TOO_LARGE",
    415: "UNSUPPORTED_MEDIA_TYPE",
    422: "VALIDATION_ERROR",
    429: "RATE_LIMIT_EXCEEDED",
    500: "INTERNAL_SERVER_ERROR",
    503: "SERVICE_UNAVAILABLE",
}


class APIError(HTTPException):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(status, message)
        self.code = code


def error_response(
    request: Request,
    error: StarletteHTTPException,
    *,
    fields: list[FieldError] | None = None,
) -> Response:
    headers = dict(error.headers or {})
    if request.url.path.startswith("/apple-wallet/v1/"):
        return Response(status_code=error.status_code, headers=headers)
    if error.status_code == 401:
        headers.setdefault("WWW-Authenticate", "APIKey")
    detail = error.detail
    problem = detail if isinstance(detail, dict) else {}
    message = problem.get("message") or (
        detail if isinstance(detail, str) else "The submitted data is invalid."
    )
    code = problem.get("code") or getattr(
        error, "code", STATUS_CODES.get(error.status_code, "REQUEST_FAILED")
    )
    body = ErrorBody(
        code=code,
        message=message,
        request_id=request_id.get() or "",
        detail=detail,
        field_errors=fields,
    )
    return JSONResponse(
        status_code=error.status_code,
        content=body.model_dump(exclude_none=True),
        headers=headers,
    )


def document_api_errors(app: FastAPI) -> None:
    original = app.openapi

    def openapi():
        schema = original()
        components = schema.setdefault("components", {}).setdefault("schemas", {})
        body = ErrorBody.model_json_schema(ref_template="#/components/schemas/{model}")
        components.update(body.pop("$defs", {}))
        components["ErrorBody"] = body
        content = {
            "application/json": {"schema": {"$ref": "#/components/schemas/ErrorBody"}}
        }
        for path, item in schema.get("paths", {}).items():
            if not path.startswith(f"{API_V1_PREFIX}/"):
                continue
            for operation in item.values():
                if not isinstance(operation, dict) or "responses" not in operation:
                    continue
                responses = operation["responses"]
                if operation.get("security") and all(operation["security"]):
                    responses.setdefault(
                        "401", {"description": HTTPStatus.UNAUTHORIZED.phrase}
                    )
                    responses.setdefault(
                        "403", {"description": HTTPStatus.FORBIDDEN.phrase}
                    )
                if "requestBody" in operation:
                    responses.setdefault(
                        "413",
                        {"description": HTTPStatus.REQUEST_ENTITY_TOO_LARGE.phrase},
                    )
                for status, response in responses.items():
                    if status.isdigit() and int(status) in STATUS_CODES:
                        response["content"] = content
                responses.setdefault(
                    "default",
                    {"description": "Other application errors", "content": content},
                )
        return schema

    app.openapi = openapi
