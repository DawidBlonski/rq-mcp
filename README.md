# rq-mcp

An [MCP](https://modelcontextprotocol.io) (Model Context Protocol) server for
[RQ](https://python-rq.org) (Redis Queue), allowing AI agents to inspect —
and eventually operate — RQ queues, jobs, and workers.

## Status

Early development. Only read-only inspection tools are implemented so far.
Job, worker, and queue management (retries, requeueing, purging, etc.) are
not yet available.

## Requirements

- Python 3.14+
- [uv](https://docs.astral.sh/uv/)
- A running Redis instance

## Installation

```bash
uv sync
```

## Configuration

The server connects to Redis using the `REDIS_URL` environment variable:

```bash
export REDIS_URL="redis://localhost:6379/0"
```

If unset, it defaults to `redis://localhost:6379/0`.

## Running the server

The server communicates over stdio, so it's normally launched by an MCP
client (e.g. Claude Desktop, Claude Code) rather than run standalone. To
start it directly for local testing:

```bash
uv run rq-mcp
# or
uv run python -m rq_mcp
```

## Available tools

- `get_rq_info` — Redis connection status, Redis/RQ versions, discovered
  queue names, and worker count.
- `list_queues` — all discovered queues with their name and job count.

## Running tests

```bash
uv run pytest
```

Tests mock the Redis connection and do not require a running Redis
instance.

## Linting and formatting

```bash
uv run ruff check .
uv run ruff format --check .
```

## Architecture

Simple layered `src` layout, no unnecessary abstractions:

```text
MCP Tool (tools/)
   ↓
RQ Service (services/rq_service.py)
   ↓
RQ Python API
   ↓
Redis
```

- `server.py` — builds the MCP server and registers tools.
- `config.py` — centralized configuration (currently just `REDIS_URL`).
- `tools/` — thin MCP tool functions; no Redis/RQ logic.
- `services/rq_service.py` — all Redis/RQ interaction logic.
