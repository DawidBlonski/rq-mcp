"""Tests for prompts.py: each guided-workflow prompt names its tools."""

from __future__ import annotations

from mcp.server.mcpserver import MCPServer

from rq_mcp.prompts import (
    capacity_check,
    diagnose_queue,
    post_deploy_check,
    register_prompts,
    triage_failed_jobs,
    why_is_job_stuck,
)


def test_diagnose_queue_names_its_tools() -> None:
    text = diagnose_queue("default")
    assert "get_queue" in text
    assert "list_workers" in text
    assert "summarize_failures" in text
    assert "default" in text


def test_triage_failed_jobs_names_its_tools() -> None:
    text = triage_failed_jobs("default", limit=50)
    assert "summarize_failures" in text
    assert "get_job_result" in text
    assert "50" in text


def test_why_is_job_stuck_names_its_tools() -> None:
    text = why_is_job_stuck("job-123")
    assert "get_job" in text
    assert "list_workers" in text
    assert "health_check" in text
    assert "job-123" in text


def test_capacity_check_names_its_tools() -> None:
    text = capacity_check()
    assert "list_queues" in text
    assert "list_workers" in text
    assert "get_queue" in text


def test_post_deploy_check_names_its_tools() -> None:
    text = post_deploy_check()
    assert "health_check" in text
    assert "summarize_failures" in text


def test_register_prompts_registers_all_five() -> None:
    server = MCPServer(name="test")
    register_prompts(server)

    names = {p.name for p in server._prompt_manager.list_prompts()}
    assert names == {
        "diagnose_queue",
        "triage_failed_jobs",
        "why_is_job_stuck",
        "capacity_check",
        "post_deploy_check",
    }
