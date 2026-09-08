"""rq-mcp: an MCP server for inspecting and operating RQ queues."""

from rq_mcp.server import run

__all__ = ["run"]


def main() -> None:
    run()
