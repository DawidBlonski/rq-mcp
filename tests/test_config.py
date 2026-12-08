"""Tests for config.py: mode parsing and mode_allows."""

from __future__ import annotations

import pytest

from rq_mcp.config import Mode, Settings, get_settings, mode_allows


def test_get_settings_defaults_to_readonly_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("RQ_MCP_MODE", raising=False)
    settings = get_settings()
    assert settings.mode is Mode.READONLY


def test_get_settings_reads_valid_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RQ_MCP_MODE", "write")
    settings = get_settings()
    assert settings.mode is Mode.WRITE


def test_get_settings_rejects_invalid_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RQ_MCP_MODE", "bogus")
    with pytest.raises(ValueError, match="Invalid RQ_MCP_MODE"):
        get_settings()


def test_get_settings_reads_thresholds(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RQ_MCP_WORKER_TTL_S", "111")
    monkeypatch.setenv("RQ_MCP_OLDEST_JOB_THRESHOLD_S", "222")
    monkeypatch.setenv("RQ_MCP_HIGH_FAILURE_THRESHOLD", "333")
    settings = get_settings()
    assert settings.worker_ttl_s == 111
    assert settings.oldest_job_threshold_s == 222
    assert settings.high_failure_threshold == 333


def test_get_settings_task_whitelist_path_defaults_to_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("RQ_MCP_TASK_WHITELIST", raising=False)
    settings = get_settings()
    assert settings.task_whitelist_path is None


def test_get_settings_reads_task_whitelist_path(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RQ_MCP_TASK_WHITELIST", "/tmp/whitelist.toml")
    settings = get_settings()
    assert settings.task_whitelist_path == "/tmp/whitelist.toml"


def test_get_settings_audit_log_max_defaults_to_500(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("RQ_MCP_AUDIT_LOG_MAX", raising=False)
    settings = get_settings()
    assert settings.audit_log_max == 500


def test_get_settings_reads_audit_log_max(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RQ_MCP_AUDIT_LOG_MAX", "10")
    settings = get_settings()
    assert settings.audit_log_max == 10


@pytest.mark.parametrize(
    ("current", "required", "expected"),
    [
        (Mode.READONLY, Mode.READONLY, True),
        (Mode.READONLY, Mode.WRITE, False),
        (Mode.READONLY, Mode.ADMIN, False),
        (Mode.WRITE, Mode.READONLY, True),
        (Mode.WRITE, Mode.WRITE, True),
        (Mode.WRITE, Mode.ADMIN, False),
        (Mode.ADMIN, Mode.READONLY, True),
        (Mode.ADMIN, Mode.WRITE, True),
        (Mode.ADMIN, Mode.ADMIN, True),
    ],
)
def test_mode_allows(current: Mode, required: Mode, expected: bool) -> None:
    assert mode_allows(current, required) is expected


def test_settings_is_frozen() -> None:
    settings = Settings(
        redis_url="redis://x",
        mode=Mode.READONLY,
        worker_ttl_s=1,
        oldest_job_threshold_s=1,
        high_failure_threshold=1,
        task_whitelist_path=None,
        audit_log_max=500,
    )
    with pytest.raises(AttributeError):
        settings.redis_url = "redis://y"  # type: ignore[misc]
