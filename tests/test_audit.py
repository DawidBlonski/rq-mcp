"""Tests for services/audit.py."""

from __future__ import annotations

import json
import logging

import pytest

from rq_mcp.services.audit import log_action


def test_log_action_emits_json_parseable_record(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, logger="rq_mcp.audit"):
        log_action("enqueue_task", "job-1", {"func_name": "tasks.add"})

    assert len(caplog.records) == 1
    record = json.loads(caplog.records[0].message)
    assert record["tool"] == "enqueue_task"
    assert record["job_id"] == "job-1"
    assert record["details"] == {"func_name": "tasks.add"}
    assert "timestamp" in record


def test_log_action_uses_dedicated_audit_logger(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, logger="rq_mcp.audit"):
        log_action("cancel_job", None, {})

    assert caplog.records[0].name == "rq_mcp.audit"


def test_log_action_handles_none_job_id(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, logger="rq_mcp.audit"):
        log_action("suspend_workers", None, {"confirm": True})

    record = json.loads(caplog.records[0].message)
    assert record["job_id"] is None
