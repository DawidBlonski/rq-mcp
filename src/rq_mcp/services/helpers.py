"""Shared response-shaping helpers: pagination, truncation, redaction.

Used by `RQService` methods to keep tool responses small, safe, and
consistent, without repeating this logic in every method.
"""

from __future__ import annotations

import json
import re
from typing import Any

MAX_LIMIT = 100
DEFAULT_LIMIT = 20
MAX_FIELD_BYTES = 2_000
MAX_RESPONSE_BYTES = 20_000

_SENSITIVE_KEY_RE = re.compile(r"(password|secret|token|api_key|authorization)", re.IGNORECASE)
REDACTED = "***REDACTED***"


def clamp_pagination(offset: int, limit: int) -> tuple[int, int]:
    """Clamp offset to >= 0 and limit to [1, MAX_LIMIT]."""
    return max(0, offset), max(1, min(limit, MAX_LIMIT))


def redact(value: Any) -> Any:
    """Recursively mask dict values whose key matches a sensitive-key pattern."""
    if isinstance(value, dict):
        return {
            key: (
                REDACTED if isinstance(val, str) and _SENSITIVE_KEY_RE.search(key) else redact(val)
            )
            for key, val in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [redact(item) for item in value]
    return value


def truncate_value(value: Any, max_bytes: int = MAX_FIELD_BYTES) -> tuple[Any, bool]:
    """Truncate a JSON-serializable value's textual form to max_bytes.

    Returns (value, truncated). If the value already fits, it is returned
    unchanged with truncated=False.
    """
    text = json.dumps(value, default=str)
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return value, False
    truncated_text = encoded[:max_bytes].decode("utf-8", errors="ignore")
    return truncated_text + "... (truncated)", True


def cap_list_response(
    payload: dict[str, Any], list_key: str, max_bytes: int = MAX_RESPONSE_BYTES
) -> dict[str, Any]:
    """Shrink payload[list_key] until the JSON-encoded payload fits max_bytes."""
    items = payload.get(list_key) or []
    while items and len(json.dumps(payload, default=str).encode("utf-8")) > max_bytes:
        items = items[: len(items) // 2]
        payload[list_key] = items
        payload["truncated"] = True
    return payload


def not_found_error(kind: str, identifier: str) -> dict[str, str]:
    """Structured error for a missing resource."""
    return {"error": f"{kind} {identifier!r} not found", "code": f"{kind.upper()}_NOT_FOUND"}


def tool_error(message: str, code: str) -> dict[str, str]:
    """Generic structured error."""
    return {"error": message, "code": code}
