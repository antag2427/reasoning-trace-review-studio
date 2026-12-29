"""Structured application logging with conservative secret redaction."""
from __future__ import annotations

import json
import logging
import re
from contextlib import suppress
from datetime import UTC, datetime

_SECRET_PATTERNS = (
    re.compile(r"(?i)(authorization\s*[:=]\s*)(?:Bearer\s+)?([^\s,;]+)"),
    re.compile(r"(?i)((?:password(?:_hash)?|secret(?:_key)?|api[_-]?key|access[_-]?token|token)\s*[:=]\s*)([^\s,;]+)"),
    re.compile(r"(?i)((?:rtrs_session|rtrs_csrf)=)([^;\s]+)"),
    re.compile(r"(?i)(\bBearer\s+)[A-Za-z0-9._~+/-]+=*"),
)


def redact_secrets(value: str) -> str:
    result = value
    for pattern in _SECRET_PATTERNS:
        result = pattern.sub(r"\1[REDACTED]", result)
    return result


class SecretRedactionFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        # Never emit the original value if arbitrary log arguments fail to format.
        message = "[log message redacted after formatting error]"
        with suppress(Exception):
            message = redact_secrets(record.getMessage())
        record.msg = message
        record.args = ()
        return True


class JsonLogFormatter(logging.Formatter):
    def formatException(self, exc_info) -> str:
        return redact_secrets(super().formatException(exc_info))

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat().replace("+00:00", "Z"),
            "level": record.levelname,
            "logger": record.name,
            "message": redact_secrets(record.getMessage()),
        }
        for key in ("request_id", "method", "path", "status_code", "duration_ms", "event", "exception_type", "job_id", "item_id"):
            value = getattr(record, key, None)
            if value is not None:
                payload[key] = value
        if record.exc_info and not getattr(record, "exception_type", None):
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def configure_logging(level: str = "INFO") -> None:
    logger = logging.getLogger("rtrs")
    logger.setLevel(getattr(logging, level.upper(), logging.INFO))
    logger.propagate = False
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.addFilter(SecretRedactionFilter())
        handler.setFormatter(JsonLogFormatter())
        logger.addHandler(handler)
