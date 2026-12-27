import json
import logging
from asyncio import AbstractEventLoop
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any

request_id: ContextVar[str | None] = ContextVar("request_id", default=None)

_logger = logging.getLogger("app")


class _EventFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return json.dumps(
            {
                "timestamp": datetime.fromtimestamp(
                    record.created, timezone.utc
                ).isoformat(),
                "level": record.levelname,
                "event": record.getMessage(),
                "request_id": getattr(record, "request_id", None),
                **getattr(record, "fields", {}),
            }
        )


def configure_logging() -> None:
    if not _logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(_EventFormatter())
        _logger.addHandler(handler)
    _logger.setLevel(logging.INFO)
    _logger.propagate = False


def log_event(level: int, event: str, **fields: Any) -> None:
    _logger.log(level, event, extra={"request_id": request_id.get(), "fields": fields})


def log_async_failure(loop: AbstractEventLoop, context: dict[str, Any]) -> None:
    # Task/future representations and exception text can include raw connection details.
    error = context.get("exception")
    log_event(
        logging.ERROR,
        "async_operation_failed",
        error=type(error).__name__ if error else None,
    )
