# rq-mcp

[![CI](https://github.com/DawidBlonski/rq-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/DawidBlonski/rq-mcp/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

Let an AI agent inspect, diagnose, and (optionally) operate your
[RQ](https://python-rq.org) (Redis Queue) queues, jobs, and workers over
[MCP](https://modelcontextprotocol.io) — instead of you tailing logs and
running one-off scripts by hand.

What an agent can do with it, depending on the server's mode (see
"Modes" below):

- **Diagnose** — list queues/jobs/workers, inspect a specific job's
  status and result, group failures by function + exception type, run a
  `health_check` across queues/workers/Redis itself.
- **Act** (`write` mode) — enqueue a pre-approved function, requeue
  failed jobs, cancel a queued job, stop one that's running.
- **Intervene** (`admin` mode) — delete jobs, clear a status registry,
  empty a queue, shut down or globally suspend workers — all gated
  behind `confirm=True`/`dry_run=True`.

Read-only, no mutation capability, is the default — nothing above
`readonly` is exposed unless you explicitly opt in via `RQ_MCP_MODE`.

## Status

Phase 1 (read-only), Phase 2 (write: enqueue/requeue/cancel), and Phase 3
(admin: delete/purge/worker shutdown) are all complete — 24 tools total.
See "Modes" below and "Available tools" for the full surface.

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

All configuration is via environment variables.

| Variable | Default | Purpose |
|---|---|---|
| `REDIS_URL` | `redis://localhost:6379/0` | Redis connection string |
| `RQ_MCP_MODE` | `readonly` | `readonly`, `write`, or `admin` — see "Modes" below |
| `RQ_MCP_WORKER_TTL_S` | `420` | `health_check`'s `WORKER_STALE_HEARTBEAT` threshold (matches RQ's own default worker TTL) |
| `RQ_MCP_OLDEST_JOB_THRESHOLD_S` | `300` | `health_check`'s `OLDEST_JOB_TOO_OLD` threshold |
| `RQ_MCP_HIGH_FAILURE_THRESHOLD` | `50` | `health_check`'s `HIGH_FAILURE_COUNT` threshold |
| `RQ_MCP_TASK_WHITELIST` | unset | Path to a TOML file listing functions `enqueue_task` may enqueue (`write` mode) — see [`examples/task_whitelist.toml`](examples/task_whitelist.toml). Unset/missing/unparseable all mean "nothing is enqueueable" (fails closed). |
| `RQ_MCP_AUDIT_LOG_MAX` | `500` | Max entries the bounded Redis audit-log list (`get_audit_log`) keeps; older entries are trimmed |

```bash
export REDIS_URL="redis://localhost:6379/0"
```

### Modes

`RQ_MCP_MODE` gates which tools get registered: `readonly` (default)
exposes only inspection tools (12); `write` adds enqueue/requeue/cancel
tools (6 more, 18 total); `admin` adds delete/purge/worker-shutdown tools
(6 more, 24 total). Modes are cumulative — `admin` gets `write` and
`readonly` tools too.

**`admin` mode grants genuinely destructive capabilities** — permanently
deleting jobs, wiping entire status registries, emptying queues, shutting
down or globally suspending workers. Don't set `RQ_MCP_MODE=admin` against
a Redis instance you don't want an AI agent able to disrupt.

> [!WARNING]
> `suspend_workers` is **global**, not scoped to a queue or a single
> worker: it stops *every* RQ worker sharing that Redis connection from
> picking up new jobs, regardless of which queue(s) they listen to. This
> is RQ's own suspend mechanism (`rq.suspension`), not something rq-mcp
> narrows down. `resume_workers` undoes it (also globally); an optional
> `ttl` on `suspend_workers` can auto-expire the suspension.

## Quickstart: trying it out locally

This spins up Redis, puts demo data on a couple of queues, and lets you call
the MCP tools interactively through the
[MCP Inspector](https://modelcontextprotocol.io/docs/tools/inspector) — no
AI client required.

```bash
# 1. Start Redis
docker compose up -d

# 2. Seed demo data across every job/queue/worker state
uv run python scripts/seed_demo_data.py

# 3. Launch the server with the MCP Inspector (opens a browser UI)
uv run mcp dev src/rq_mcp/server.py
```

`scripts/seed_demo_data.py` (see "Local dev / example data" below) seeds
queued, scheduled, deferred, finished, and failed jobs (two different
exception types, so `summarize_failures` has something to group), plus a
fake stale worker entry so `health_check` reports a finding out of the box.
For a lighter touch — just a couple of queued jobs — use
`examples/seed_queues.py` instead.

In the Inspector UI, connect and use "List Tools" to see the tools for
your current `RQ_MCP_MODE` (see "Available tools" below), and "List
Prompts" for the 5 guided workflows. `mcp dev` requires the `cli` extra,
which is already included as a dev dependency.

`list_jobs`/`summarize_failures`/`list_scheduled_jobs` are how you discover
job IDs to pass to `get_job`/`get_job_result` — none of the seed scripts
print them directly.

Optionally, run a real worker in another terminal so jobs keep getting
processed live, and so you have a live worker to inspect with
`list_workers`/`get_worker` (this is on top of `seed_demo_data.py`'s
built-in one-shot processing — a live worker keeps running afterward):

```bash
uv run python examples/worker.py
```

See [`examples/`](examples/) and [`scripts/`](scripts/) for the job
definitions and seed scripts.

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

### Using it with Claude Desktop or Claude Code

Point the client at `uv run rq-mcp` inside this project directory, with
`REDIS_URL`/`RQ_MCP_MODE` set via the server's `env`. For Claude Desktop,
add this to `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "rq-mcp": {
      "command": "uv",
      "args": ["run", "--directory", "/absolute/path/to/rq-mcp", "rq-mcp"],
      "env": {
        "REDIS_URL": "redis://localhost:6379/0",
        "RQ_MCP_MODE": "readonly"
      }
    }
  }
}
```

For Claude Code, the equivalent is `claude mcp add rq-mcp -- uv run
--directory /absolute/path/to/rq-mcp rq-mcp` (add `-e` flags, or a
project-level `.mcp.json`, to set the same env vars). Start at
`RQ_MCP_MODE=readonly` and only raise it once you've read "Security
model" and "Safe deployment" below.

## Available tools

### Read-only (`readonly` mode and above)

All 14 of these are read-only (`readOnlyHint: true`).

**System**
- `get_rq_info` — Redis connection status, Redis/RQ versions, discovered
  queue names, and worker count.
- `redis_info` — selected Redis `INFO` fields (`used_memory`, `maxmemory`,
  `maxmemory_policy`, `evicted_keys`, `connected_clients`, per-database key
  counts), by section (defaults to memory/clients/stats/keyspace).
- `get_audit_log` — the most recent write/admin audit-log records
  (newest first) from the bounded Redis list every `log_action()` call
  persists to, optionally filtered by `tool` and/or `job_id`.

**Queues**
- `list_queues` — per queue: job counts by status (queued, started,
  finished, failed, deferred, scheduled, canceled) and worker count.
- `get_queue` — the same per-queue detail plus the oldest queued job's age
  in seconds and `default_timeout`.

**Jobs**
- `get_job` — full details for a single job by ID (status, origin queue,
  function name, redacted/truncated args/kwargs/meta, timeout, ttl,
  dependency IDs, worker name, lifecycle timestamps), or `null` if the job
  doesn't exist.
- `get_job_result` — a job's result or exception info, truncated to
  `max_bytes` (default 2000), or `null` if the job doesn't exist.
- `list_jobs` — jobs in a queue filtered by status, paginated
  (`offset`/`limit`, max 100 per page), with a total count.
- `summarize_failures` — a queue's failed jobs grouped by function name +
  exception type: count, an example job ID, first/last failure time.
- `list_scheduled_jobs` — a queue's scheduled jobs: ID, function name,
  scheduled time, paginated.
- `get_job_dependents` — jobs waiting on a given job (the inverse of
  `get_job`'s `dependency_ids`): ID, function name, status, up to `limit`
  (default 200), plus the total dependent count. `null` if the job
  doesn't exist.

**Workers**
- `list_workers` — every registered worker (optionally filtered by queue):
  name, state, queues, current job ID, heartbeat + age, job counters.
- `get_worker` — full details for a single worker by name (state, hostname,
  IP, PID, queues, current job ID, timestamps, job counters, total working
  time), or `null` if it isn't currently registered.

**Health**
- `health_check` — runs six diagnostics across queues/workers/Redis and
  returns `{"ok": bool, "findings": [...]}`. Finding codes:
  `QUEUE_NO_WORKERS`, `WORKER_STALE_HEARTBEAT`, `ORPHANED_STARTED_JOB`,
  `OLDEST_JOB_TOO_OLD`, `REDIS_EVICTION_RISK`, `HIGH_FAILURE_COUNT`.

### Write (`write` mode and above)

Mutate job state, but nothing here deletes data or touches workers.

- `list_task_functions` — the enqueue whitelist loaded from
  `RQ_MCP_TASK_WHITELIST` (name, description, args per entry).
- `enqueue_task` — enqueue a whitelisted function by dotted name
  (`func_name` must be in `list_task_functions`'s output — nothing else
  can be enqueued), immediately or scheduled via `at`/`in_seconds`.
- `requeue_job` — requeue a single failed job.
- `requeue_failed` — bulk-requeue a queue's failed jobs, optionally
  filtered by function name/exception type; `dry_run=True` by default.
- `cancel_job` — cancel a queued/scheduled/deferred job.
- `cancel_queued` — bulk-cancel a queue's queued jobs, optionally
  filtered by function name; `dry_run=True` by default. Scheduled/
  deferred jobs are out of scope — use `cancel_job` for those.
- `stop_running_job` — send a stop signal to a currently-executing job.

### Admin (`admin` mode only)

**Destructive.** `delete_job`/`clear_registry`/`empty_queue`/
`shutdown_worker`/`suspend_workers` all require `confirm=True` to
actually act (or `dry_run=True` to preview the affected count first,
which needs no confirmation). `resume_workers` needs neither.

- `delete_job` — permanently delete a single job.
- `clear_registry` — permanently delete every job in one queue's status
  registry (started/finished/failed/deferred/scheduled/canceled).
- `empty_queue` — permanently delete every queued job in a queue.
- `shutdown_worker` — send a shutdown command to one named worker.
- `suspend_workers` — **global**: stop every worker on this Redis from
  picking up new jobs (see the warning above).
- `resume_workers` — undo `suspend_workers` (also global); no
  confirmation needed.

## Available prompts

Five guided read-only diagnostic workflows, each naming which tools above
to call, in order, and what to conclude from the results:

- `diagnose_queue(queue_name)`
- `triage_failed_jobs(queue_name, limit)`
- `why_is_job_stuck(job_id)`
- `capacity_check()`
- `post_deploy_check()`

## Real usage example

**Diagnosing a stuck queue (`readonly` mode — every call below is a real
tool, nothing hypothetical):**

> **User:** Why are jobs stuck in the `payments` queue?
>
> **Agent:**
> 1. `get_queue(name="payments")` → 47 queued, 0 started, oldest queued
>    job is 34 minutes old.
> 2. `list_workers(queue="payments")` → `[]` — no worker is currently
>    listening to this queue.
> 3. `health_check()` → finding `QUEUE_NO_WORKERS` for `payments`,
>    confirming the same thing independently.
> 4. `summarize_failures(queue_name="payments")` → no failures — jobs
>    aren't erroring, they're just never being picked up.
>
> **Agent's conclusion:** The `payments` queue has 47 jobs waiting but no
> worker process is listening to it — that's why nothing is progressing.
> This isn't a code or data problem; a worker needs to be started against
> the `payments` queue. This matches the `diagnose_queue` /
> `why_is_job_stuck` prompts above almost exactly, since that's the same
> reasoning they encode.

**Requeuing and admin intervention (`write`/`admin` mode — riskier,
shown with the guardrails intact):**

> **User:** Retry the failed jobs in `payments` that failed with a
> timeout, and clear out the ones that are just permanently broken.
>
> **Agent:**
> 1. `summarize_failures(queue_name="payments")` → groups by function +
>    exception type, e.g. 12× `charge_card` / `TimeoutError`, 3×
>    `charge_card` / `InvalidCardError`.
> 2. `requeue_failed(queue_name="payments", exc_type="TimeoutError",
>    dry_run=True)` → previews the 12 timeout jobs it *would* requeue.
> 3. `requeue_failed(queue_name="payments", exc_type="TimeoutError",
>    dry_run=False)` → actually requeues them (`write` mode).
> 4. For the 3 `InvalidCardError` jobs — genuinely broken, not
>    transient — `delete_job(job_id=..., dry_run=True)` previews each
>    delete, then `delete_job(job_id=..., confirm=True)` (`admin` mode)
>    permanently removes it.
>
> This is exactly the kind of step where a human should be in the loop:
> `dry_run`/`confirm` are there so nothing destructive happens silently,
> but they don't replace judgment about which failures are really
> "permanently broken" versus worth investigating first.

## Security model

`RQ_MCP_MODE` controls which tools are *registered at all* — a
`readonly` server has no `delete_job` tool to call, not just a blocked
one. It's a capability-control layer over which tools exist, not a
general-purpose security boundary (see "Safe deployment" below for what
it doesn't cover).

| Mode | Inspection | Job mutations | Destructive operations | Worker control |
|---|---|---|---|---|
| `readonly` (default) | All 12 tools | None | None | Inspect only (`list_workers`, `get_worker`) |
| `write` | Inherited | `enqueue_task` (whitelist-only, see below), `requeue_job`/`requeue_failed`, `cancel_job`/`cancel_queued`, `stop_running_job` | None | Same as `readonly` — can stop a job a worker is running, but can't shut down or suspend the worker itself |
| `admin` | Inherited | Inherited | `delete_job`, `clear_registry`, `empty_queue` — all gated behind `confirm=True` (or `dry_run=True` to preview) | `shutdown_worker` (single worker); `suspend_workers`/`resume_workers` (**global** — every worker on this Redis, not just one queue) |

Two things worth calling out explicitly:

- **`enqueue_task` is whitelist-only.** Even in `write`/`admin` mode, it
  can only enqueue functions listed in the file at
  `RQ_MCP_TASK_WHITELIST` (see [`examples/task_whitelist.toml`](examples/task_whitelist.toml)
  for the format) — an unset, missing, or unparseable whitelist means
  *nothing* is enqueueable. There is no way to enqueue an arbitrary
  dotted function name.
- **`suspend_workers` is global, not scoped.** It stops every RQ worker
  sharing that Redis connection, regardless of which queue(s) they
  listen to — see the warning under "Modes" above.

## Safe deployment

`RQ_MCP_MODE` gates which tools exist; it is **not** a substitute for
actual access control. Keep in mind:

- **The server acts with the permissions of whatever process runs it.**
  There's no separate authorization layer beyond the mode gate — if the
  Redis user in `REDIS_URL` can delete keys, and the mode is `admin`, an
  agent calling `delete_job` can delete keys. rq-mcp does not add its
  own Redis auth/ACLs.
- **Never point `RQ_MCP_MODE=write`/`admin` at a production Redis
  instance without deliberately choosing to.** Start at `readonly`
  (the default) and raise the mode only when the task genuinely needs
  it — least privilege, not "admin because it's easier."
- **`suspend_workers` can take down unrelated production queues.** It's
  RQ's own global suspend mechanism (`rq.suspension`), not something
  rq-mcp scopes down — one call, made against the wrong Redis instance,
  stops every worker on it, not just the one the agent was asked about.
- **`confirm=True` is a safety valve against silent action, not a
  human-in-the-loop guarantee.** An agent can set `confirm=True` itself;
  it doesn't force a person to approve first. If you need an actual
  human-approval step before destructive calls, that has to be enforced
  by whatever's orchestrating the agent, not by rq-mcp.
- **Restrict Redis's own network exposure and access control**
  independently of this server — bind it to a private network, use
  Redis ACLs/auth, and don't rely on `RQ_MCP_MODE` as your only line of
  defense.
- **Audit logging is a log line plus a bounded Redis list, not a
  tamper-proof trail.** Every write/admin call (success, rejection, or
  dry run) goes through `services/audit.py`'s `log_action()`, which
  both emits to the `rq_mcp.audit` logger and (best-effort) pushes onto
  a Redis list capped at `RQ_MCP_AUDIT_LOG_MAX` entries (default 500),
  queryable via `get_audit_log`. Useful for after-the-fact review, but
  it's ordinary application logging and a plain Redis list, not a
  signed or immutable record — anyone with Redis admin access can edit
  or clear it.

## Running tests

```bash
uv run pytest
```

Two layers of tests, neither requiring a running Redis instance:

- `tests/test_rq_service.py`, `tests/test_config.py`, `tests/test_helpers.py`,
  `tests/test_audit.py`, `tests/test_prompts.py` — mock the Redis
  connection (`unittest.mock`); fast, cover most branches directly.
- `tests/test_integration.py` — runs real `RQService` methods against a
  real `redis`/`rq` API surface backed by an in-memory
  [`fakeredis`](https://github.com/cunla/fakeredis-py) instance (using
  RQ's non-forking `SimpleWorker` so job execution stays visible to the
  test process). Covers scenarios that are awkward to fully exercise with
  mocks: an orphaned started-job registry entry (real composite-key
  format), mixed-exception grouping, and pagination boundaries.

## Linting and formatting

```bash
uv run ruff check .
uv run ruff format --check .
```

## Architecture

Simple layered `src` layout, no unnecessary abstractions. See
[`ARCHITECTURE.md`](ARCHITECTURE.md) for the full layer breakdown, request
lifecycle, and shared helpers (pagination, redaction, truncation).

## Contributing

Issues and PRs are welcome — see [`CONTRIBUTING.md`](CONTRIBUTING.md)
for environment setup, test/lint commands, and what a PR is expected to
cover.

## Local dev / example data

- `docker-compose.yml` — a local Redis 7 instance for development, not used
  in production or in tests.
- `examples/` — minimal scripts (`tasks.py`, `seed_queues.py`,
  `worker.py`) for a quick two-queue smoke test. Not part of the
  installable package.
- `scripts/seed_demo_data.py` (+ `seed_tasks.py`) — a richer seed covering
  every job status, two distinct exception types, and a hand-crafted stale
  worker entry, so every Phase 1 tool (including `health_check`'s findings
  and `summarize_failures`'s grouping) has something real to show. Not
  part of the installable package.

## RQ gotchas worth knowing

A few things discovered while building this that aren't obvious from RQ's
own docs:

- **`Queue`'s `default_timeout` isn't persisted to Redis.** It's a
  Python-side constructor default (180s) that only exists in the process
  that created the `Queue` object — `get_queue`'s `default_timeout` field
  reflects *this server's* default, not necessarily what any given
  producer used (each job's own `.timeout`, exposed via `get_job`, is the
  real source of truth per job).
- **`worker.queue_names()` is a method, not a property** in `rq==2.12.0` —
  easy to get wrong since many other worker fields are plain attributes.
- **`worker.get_current_job_id()` does a live Redis round trip** every
  call; it isn't populated by `Worker.all()`'s bulk `refresh()`.
- **RQ doesn't expose a structured exception class**, only the raw
  traceback text (`Result.exc_string`) — `summarize_failures` parses the
  traceback's last line by convention (`ExceptionType: message`).
- **`StartedJobRegistry.add()` raises `NotImplementedError`** in this RQ
  version (an unimplemented base-class stub); entries are written directly
  via `ZADD` with a `"{job_id}:{execution_id}"` composite key internally by
  the worker. Relevant if you ever need to hand-craft a started-registry
  entry (as `scripts/seed_demo_data.py`'s tests do).
- **`fakeredis` doesn't implement the `INFO` command** — `get_info()` and
  `redis_info()` degrade gracefully against it (their existing
  `RedisError` handling), but don't expect real memory/stats data from
  integration tests.
- **A non-forking `SimpleWorker` burst-processing several jobs in one
  long-lived process intermittently failed to re-resolve later jobs'
  function imports** in this environment (Python 3.14 / rq 2.12.0) when
  the task module was only importable via a bare `sys.path[0]`-relative
  script directory (not a proper package). Not fully root-caused; worked
  around by using the regular forking `Worker` wherever multiple real
  jobs need to run outside of `fakeredis`-backed tests (see
  `scripts/seed_demo_data.py`).
