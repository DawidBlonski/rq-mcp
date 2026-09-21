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
- A running Redis instance (a `docker-compose.yml` is provided for local dev)
- [Docker](https://docs.docker.com/get-docker/) — only needed if you use the
  provided `docker-compose.yml` instead of your own Redis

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

## Quickstart: trying it out locally

This spins up Redis, puts some example jobs on a couple of queues, and lets
you call the MCP tools interactively through the
[MCP Inspector](https://modelcontextprotocol.io/docs/tools/inspector) —
no AI client required.

```bash
# 1. Start Redis
docker compose up -d

# 2. Put some example jobs on the "default" and "reports" queues
uv run python examples/seed_queues.py

# 3. Launch the server with the MCP Inspector (opens a browser UI)
uv run mcp dev src/rq_mcp/server.py
```

In the Inspector UI, connect and use "List Tools" to see `get_rq_info`,
`list_queues`, `get_job`, `list_jobs`, `list_workers`, and `get_worker`,
then run them to see the seeded data. `mcp dev` requires the `cli` extra,
which is already included as a dev dependency.

`seed_queues.py` doesn't print job IDs, but that's fine — call `list_jobs`
(e.g. `queue_name="default", status="queued"`) to see the seeded jobs and
copy an `id` from the response, then pass it to `get_job` to see its full
details.

Optionally, run the example worker in another terminal so jobs actually get
processed instead of just sitting queued, and so you have a live worker to
inspect with `list_workers`/`get_worker`:

```bash
uv run python examples/worker.py
```

It processes the seeded jobs (a few seconds) and then keeps running,
waiting for more — call `list_workers` any time afterward to see it in the
`idle` state, or call `get_worker` with the name shown in `list_workers`'s
output. To catch it in the `busy` state instead, re-run `seed_queues.py`
and immediately call `list_workers`/`get_worker` while `slow_task` is still
running.

See [`examples/`](examples/) for the job definitions and scripts.

When you're done:

```bash
docker compose down -v
```

## Running the server

Outside of the Inspector, the server communicates over stdio, so it's
normally launched by an MCP client (e.g. Claude Desktop, Claude Code) rather
than run standalone. To start it directly:

```bash
uv run rq-mcp
# or
uv run python -m rq_mcp
```

## Available tools

- `get_rq_info` — Redis connection status, Redis/RQ versions, discovered
  queue names, and worker count.
- `list_queues` — all discovered queues with their name and job count.
- `get_job` — full details for a single job by ID (status, origin queue,
  function name, args/kwargs, result, exception info, lifecycle
  timestamps), or `null` if the job doesn't exist.
- `list_jobs` — jobs in a queue filtered by status (queued, started,
  finished, failed, deferred, scheduled, canceled), with a total count.
- `list_workers` — summary of every registered worker (name, state,
  queues it listens to, current job ID if any, and job counters).
- `get_worker` — full details for a single worker by name (state,
  hostname, IP, PID, queues, current job ID, timestamps, job counters,
  total working time), or `null` if it isn't currently registered.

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

Simple layered `src` layout, no unnecessary abstractions. See
[`ARCHITECTURE.md`](ARCHITECTURE.md) for the full layer breakdown, request
lifecycle, and extension points for upcoming tools.
