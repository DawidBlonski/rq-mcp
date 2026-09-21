"""Tests for services/helpers.py: pagination, redaction, truncation."""

from __future__ import annotations

from rq_mcp.services.helpers import (
    REDACTED,
    cap_list_response,
    clamp_pagination,
    not_found_error,
    redact,
    tool_error,
    truncate_value,
)


def test_clamp_pagination_defaults_within_bounds() -> None:
    assert clamp_pagination(0, 20) == (0, 20)


def test_clamp_pagination_clamps_limit_above_max() -> None:
    assert clamp_pagination(0, 500) == (0, 100)


def test_clamp_pagination_clamps_limit_below_min() -> None:
    assert clamp_pagination(0, 0) == (0, 1)
    assert clamp_pagination(0, -5) == (0, 1)


def test_clamp_pagination_clamps_negative_offset() -> None:
    assert clamp_pagination(-10, 20) == (0, 20)


def test_redact_masks_matching_keys_case_insensitive() -> None:
    value = {"password": "hunter2", "Token": "abc", "user": "dawid"}
    result = redact(value)
    assert result == {"password": REDACTED, "Token": REDACTED, "user": "dawid"}


def test_redact_recurses_into_nested_dicts_and_lists() -> None:
    value = {"kwargs": {"api_key": "xyz", "nested": [{"secret": "s3cr3t"}, {"ok": "fine"}]}}
    result = redact(value)
    assert result["kwargs"]["api_key"] == REDACTED
    assert result["kwargs"]["nested"][0]["secret"] == REDACTED
    assert result["kwargs"]["nested"][1]["ok"] == "fine"


def test_redact_leaves_non_matching_values_untouched() -> None:
    value = {"name": "job", "count": 5, "items": [1, 2, 3]}
    assert redact(value) == value


def test_truncate_value_returns_unchanged_when_small() -> None:
    value, truncated = truncate_value({"a": 1}, max_bytes=2_000)
    assert value == {"a": 1}
    assert truncated is False


def test_truncate_value_truncates_when_too_large() -> None:
    big = "x" * 10_000
    value, truncated = truncate_value(big, max_bytes=100)
    assert truncated is True
    assert isinstance(value, str)
    assert len(value.encode("utf-8")) <= 100 + len("... (truncated)")


def test_cap_list_response_shrinks_oversized_list() -> None:
    payload = {"queue": "default", "jobs": [{"id": str(i), "blob": "x" * 500} for i in range(100)]}
    result = cap_list_response(payload, "jobs", max_bytes=5_000)
    assert result["truncated"] is True
    assert len(result["jobs"]) < 100


def test_cap_list_response_leaves_small_payload_untouched() -> None:
    payload = {"queue": "default", "jobs": [{"id": "1"}]}
    result = cap_list_response(payload, "jobs", max_bytes=20_000)
    assert result["jobs"] == [{"id": "1"}]
    assert "truncated" not in result


def test_not_found_error_shape() -> None:
    error = not_found_error("job", "abc-123")
    assert error == {"error": "job 'abc-123' not found", "code": "JOB_NOT_FOUND"}


def test_tool_error_shape() -> None:
    error = tool_error("bad status", "INVALID_STATUS")
    assert error == {"error": "bad status", "code": "INVALID_STATUS"}
