# Architecture

`rq-mcp` is a thin translation layer: MCP tool calls in, RQ/Redis calls out.
It's deliberately simple — three layers, no framework beyond the `mcp` SDK
and `rq` itself.

```text
MCP client (Claude Desktop/Code, MCP Inspector, ...)
   ↓ stdio, MCP protocol
server.py            — builds the server, registers tools
   ↓
tools/*.py           — thin MCP tool functions, no Redis/RQ logic
   ↓
services/rq_service.py — all Redis/RQ interaction logic
   ↓
rq / redis Python APIs
   ↓
Redis
```

## Layers

**`config.py`** — a frozen `Settings` dataclass built from environment
variables. Currently just `REDIS_URL` (default `redis://localhost:6379/0`).
`get_settings()` is the only place that reads `os.environ`.

**`services/rq_service.py`** — `RQService` wraps the `redis`/`rq` Python
APIs and owns all the business logic: what counts as "connected", how a
queue's job count is derived, etc. It returns plain `dict`/`list` structures
that are already JSON-serializable, so the tool layer doesn't need to
transform anything.

**`tools/*.py`** — one `register_*_tools(server, service)` function per
topic (currently `tools/system.py` and `tools/jobs.py`). Each tool is a small closure
that calls into `RQService` and returns its result directly. Tools contain
no Redis/RQ calls themselves — if you're writing `import redis` inside a
`tools/` file, that logic belongs in the service layer instead.

**`server.py`** — `create_server()` builds a `Settings`, an `RQService`,
an `MCPServer`, and calls each `register_*_tools`. There's also a
module-level `server = create_server()` — this exists purely so `mcp dev`
/ the MCP Inspector can autodiscover the server object without needing an
explicit `path:object` suffix (it looks for a top-level `mcp`, `server`, or
`app` variable). `run()` is the actual stdio entry point used by
`rq-mcp` / `python -m rq_mcp`.

## Request lifecycle

1. An MCP client (Claude Desktop, Claude Code, the Inspector, or a raw
   `ClientSession` over stdio) spawns `rq-mcp` as a subprocess and speaks
   the MCP protocol over stdin/stdout.
2. The client calls `list_tools`; `MCPServer` returns the tools registered
   in `server.py` (currently `get_rq_info`, `list_queues`, `get_job`,
   `list_jobs`), with schemas derived from each tool function's signature
   and docstring.
3. The client calls a tool by name, e.g. `list_queues`. `MCPServer`
   invokes the corresponding closure in `tools/system.py`.
4. The tool function calls `service.list_queues()`. `RQService` talks to
   Redis via `rq.Queue.all(...)` / `redis.Redis`.
5. The result (a plain dict/list) is returned up through the tool function,
   serialized by the MCP SDK, and sent back to the client as tool output.

Nothing here is async or long-running — every tool call is a direct,
synchronous round-trip to Redis.

## Why this split

- **Tools stay thin** so the MCP-specific concerns (schemas, docstrings
  used as tool descriptions, return shapes) don't get tangled with
  Redis/RQ logic.
- **`RQService` is MCP-agnostic** — it's plain Python you could unit test
  or reuse without an MCP server at all, which is exactly what
  `tests/test_rq_service.py` does (see below).
- **One `register_*_tools` function per topic** keeps `server.py` from
  becoming a dumping ground as more tools are added — `tools/jobs.py` is
  the first example, alongside the original `tools/system.py`; see
  Extension points for what's likely to follow the same pattern.

## Testing

`tests/test_rq_service.py` mocks `redis.from_url` and the `rq.Queue` /
`rq.Worker` classes, so the suite (`uv run pytest`) needs no running Redis
and no MCP client — it exercises `RQService` directly as plain Python.
There are currently no tests at the `tools/` or MCP-protocol layer; the
`examples/` scripts + MCP Inspector (see README "Quickstart") are the way
to exercise the full stack by hand.

## Extension points (not yet implemented)

Per the roadmap comment in `rq_service.py`, the next layers of
functionality are expected to be, in the same tools → service pattern:

- **Worker inspection** — `list_workers`, per-worker details (state,
  current job, queues).
- **Failed job handling** — retry/requeue failed jobs (listing is now
  covered by `list_jobs(status="failed")`).
- **Queue diagnostics** — empty, drain, purge a queue.

Adding one of these means: add a method to `RQService`, add a thin tool
function that calls it (in `tools/system.py` or a new `tools/*.py` module
if the topic warrants its own file), and register it in `server.py`.

## Local dev / example data

- `docker-compose.yml` — a local Redis 7 instance for development, not
  used in production or in tests.
- `examples/` — standalone scripts (`tasks.py`, `seed_queues.py`,
  `worker.py`) to put demo jobs on queues and optionally process them, so
  there's something to inspect with the tools. Not part of the installable
  package. See the README's "Quickstart" section for the step-by-step
  walkthrough.
