"""Shared MCP tool annotation presets.

Kept in `tools/` (not `services/`) since `ToolAnnotations` is an
MCP-protocol concept, not RQ/Redis business logic.
"""

from __future__ import annotations

from mcp.types import ToolAnnotations

READONLY_ANNOTATIONS = ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=False,
)

WRITE_ANNOTATIONS = ToolAnnotations(
    read_only_hint=False,
    destructive_hint=False,
    idempotent_hint=False,
    open_world_hint=False,
)

DESTRUCTIVE_ANNOTATIONS = ToolAnnotations(
    read_only_hint=False,
    destructive_hint=True,
    idempotent_hint=False,
    open_world_hint=False,
)
