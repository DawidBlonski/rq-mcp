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
variables (`REDIS_URL`, `RQ_MCP_MODE`, and the three `health_check`
thresholds — see the README's Configuration table for the full list).
`get_settings()` is the only place that reads `os.environ`, and it's the
only place `RQ_MCP_MODE` gets parsed into the `Mode` enum, so an invalid
mode value fails fast at startup rather than surfacing later as a confusing
registration bug. `mode_allows(current, required)` is the single place
that encodes "higher modes are supersets of lower ones" — `tools/*.py`
modules call it (once Phase 2/3 tools exist) to decide whether to register
a tool at all, rather than each module re-implementing the comparison.

**`services/helpers.py`** — shared, MCP-agnostic response-shaping used by
`RQService` methods: `clamp_pagination` (bounds `offset`/`limit`),
`redact` (recursively masks dict values whose key matches a
password/secret/token/api_key/authorization pattern), `truncate_value`
(caps a field's JSON size, returns a `truncated` flag), `cap_list_response`
(shrinks a list field until the whole payload fits a byte budget),
`not_found_error`/`tool_error` (structured error dicts). Kept separate
from `rq_service.py` because these are general response-shaping rules, not
RQ-specific logic — a future non-RQ service could reuse them unchanged.

**`services/audit.py`** — `log_action(tool, job_id, details)` emits one
structured JSON log line to a dedicated `rq_mcp.audit` logger. Every
write/admin method on `RQService` calls it — on success, on a rejected
attempt (e.g. `confirm` not set), and on dry runs — so there's a single,
consistent place recording what happened instead of each tool inventing
its own logging. Read-only tools never call it; there's nothing to audit
there. It also (best-effort) pushes each record onto a bounded Redis
list (`LPUSH`+`LTRIM`, capped at `RQ_MCP_AUDIT_LOG_MAX`), so the most
recent records survive process restarts and are queryable via the
read-only `get_audit_log` tool. `log_action()` has no connection of its
own -- `configure(redis_conn, max_entries)` is called once from
`RQService.__init__` to wire one up, rather than threading a connection
through every one of its call sites. A Redis failure on the push path is
swallowed (the logger call above still succeeds either way); persistence
is best-effort, not a reliability requirement for audit logging itself.

**`services/rq_service.py`** — `RQService` wraps the `redis`/`rq` Python
APIs and owns all the business logic: what counts as "connected", how a
queue's job count is derived, which fields get redacted, etc. It returns
plain `dict`/`list` structures that are already JSON-serializable, so the
tool layer doesn't need to transform anything.

**`tools/_annotations.py`** — shared `ToolAnnotations` presets
(`READONLY_ANNOTATIONS`, `WRITE_ANNOTATIONS`, `DESTRUCTIVE_ANNOTATIONS`),
so every tool's `readOnlyHint`/`destructiveHint`/etc. come from one place
instead of being hand-typed per tool.

**`tools/*.py`** — one `register_*_tools(server, service)` function per
topic (`system.py`, `queues.py`, `jobs.py`, `workers.py`, `health.py` are
always-readonly; `write.py` and `admin.py` additionally take `mode` and
early-return via `mode_allows()` if the server's mode doesn't grant
`write`/`admin`). Each tool is a small closure that calls into `RQService`
and returns its result directly. Tools contain no Redis/RQ calls
themselves — if you're writing `import redis` inside a `tools/` file,
that logic belongs in the service layer instead.

**`prompts.py`** — five MCP prompts, each a module-level pure function
returning static instruction text that names which tools to call, in
order. Module-level (not closures inside a `register_*` function) so
they're directly unit-testable without spinning up an `MCPServer`.

**`server.py`** — `create_server()` builds a `Settings`, an `RQService`
(threaded with `Settings`' thresholds), an `MCPServer`, and calls each
`register_*_tools` plus `register_prompts`. There's also a module-level
`server = create_server()` — this exists purely so `mcp dev` / the MCP
Inspector can autodiscover the server object without needing an explicit
`path:object` suffix (it looks for a top-level `mcp`, `server`, or `app`
variable). `run()` is the actual stdio entry point used by `rq-mcp` /
`python -m rq_mcp`.

## Request lifecycle

1. An MCP client (Claude Desktop, Claude Code, the Inspector, or a raw
   `ClientSession` over stdio) spawns `rq-mcp` as a subprocess and speaks
   the MCP protocol over stdin/stdout.
2. The client calls `list_tools`; `MCPServer` returns whichever tools the
   server's `RQ_MCP_MODE` registered (12 readonly always; `write.py`/
   `admin.py` add 6 more each when the mode allows — 12/18/24 total for
   readonly/write/admin — see the README's "Available tools" for the
   full list), with schemas derived from each tool function's signature
   and docstring.
3. The client calls a tool by name, e.g. `list_queues`. `MCPServer`
   invokes the corresponding closure in `tools/queues.py`.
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
  becoming a dumping ground as more tools are added — `tools/queues.py`,
  `tools/jobs.py`, `tools/workers.py`, `tools/health.py`, `tools/write.py`,
  and `tools/admin.py` all followed the original `tools/system.py`.
- **Shared helpers over per-tool logic** — pagination, redaction,
  truncation, and structured errors live once in `services/helpers.py`
  rather than being reimplemented (or, worse, inconsistently
  reimplemented) in every `RQService` method that needs them.

## Testing

- `tests/test_rq_service.py`, `tests/test_config.py`,
  `tests/test_helpers.py`, `tests/test_audit.py`, `tests/test_prompts.py`
  — mock `redis.from_url` and the `rq.Queue`/`rq.Worker`/`rq.Job` classes,
  so the suite needs no running Redis and no MCP client; fast, and cover
  most branches directly.
- `tests/test_integration.py` — runs real `RQService` methods against a
  real `redis`/`rq` API surface backed by an in-memory `fakeredis`
  instance, using RQ's non-forking `SimpleWorker` so job execution stays
  visible to the test process. Covers scenarios that are awkward to fully
  exercise with mocks (an orphaned started-job registry entry, mixed
  exception-type grouping, pagination boundaries).

There are no tests at the MCP-protocol layer itself (i.e. spawning
`rq-mcp` as a subprocess and speaking the wire protocol); the
`examples/`/`scripts/` seed data + MCP Inspector (see README "Quickstart")
are the way to exercise the full stack by hand — every tool in this
project has been manually verified against a real Redis instance this
way at least once during development.

## Roadmap

Phases 1 (readonly), 2 (`write`: enqueue/requeue/cancel), and 3 (`admin`:
delete/purge/worker shutdown/suspend) are all complete — 24 tools total,
gated by `RQ_MCP_MODE` via `mode_allows()`. Phase 2/3 tools followed the
same tools → service pattern as Phase 1 (add a method to `RQService`, add
a thin tool function in the relevant mode-gated `tools/*.py` module,
register it in `server.py`), and every write/admin action calls
`services/audit.py`'s `log_action()`, including refused/dry-run attempts.
Further work is tracked as a local ticket backlog (not published in this
repo) rather than a loose bullet list here.

## Local dev / example data

- `docker-compose.yml` — a local Redis 7 instance for development, not
  used in production or in tests.
- `examples/` — minimal scripts (`tasks.py`, `seed_queues.py`,
  `worker.py`) for a quick two-queue smoke test. Not part of the
  installable package.
- `scripts/seed_demo_data.py` (+ `seed_tasks.py`) — a richer seed covering
  every job status, two exception types, and a hand-crafted stale worker
  entry, so every tool (including `health_check`'s findings) has
  something real to show. Not part of the installable package. See the
  README's "Quickstart" section for the step-by-step walkthrough.
