# Contributing

Thanks for considering a contribution to `rq-mcp`. This project is small
and deliberately simple — the goal of any change should be to keep it
that way.

Forking is welcome — the MIT license already permits it. This document
just describes how to get a change back into *this* repo via PR, if
that's what you want to do; nothing here requires it.

## Setting up

```bash
git clone https://github.com/DawidBlonski/rq-mcp.git
cd rq-mcp
uv sync
```

Requires Python 3.14+ and [uv](https://docs.astral.sh/uv/). `uv sync`
installs both runtime and dev dependencies (pytest, ruff, fakeredis,
the `mcp` CLI extra).

For anything that needs a real Redis (manual testing, the Inspector,
the example scripts — not the test suite, which mocks or uses
`fakeredis`):

```bash
docker compose up -d
# ...
docker compose down -v
```

## Running tests

```bash
uv run pytest
```

No running Redis required — `tests/test_rq_service.py` and friends mock
the Redis connection, and `tests/test_integration.py` uses an in-memory
`fakeredis` instance. See "Running tests" in the [README](README.md) for
what each layer covers.

## Linting and formatting

```bash
uv run ruff check .
uv run ruff format --check .    # or `ruff format .` to apply
```

CI runs both of these plus `pytest` on every push/PR to `main` (see
[`.github/workflows/ci.yml`](.github/workflows/ci.yml)) — a PR won't
pass unless all three are clean.

## Trying it interactively (MCP Inspector)

```bash
docker compose up -d
uv run python scripts/seed_demo_data.py
uv run mcp dev src/rq_mcp/server.py
```

This opens a browser UI where you can call tools directly without an AI
client. See the README's "Quickstart" section for the full walkthrough,
including how to try `write`/`admin`-mode tools via `RQ_MCP_MODE`.

## Before opening a PR

- **Tests**: add or update tests for any behavior change.
  `tests/test_rq_service.py` is the main place for service-layer logic;
  mode-gating changes belong in `test_write_mode_gating.py` /
  `test_admin_mode_gating.py`.
- **Docs**: if you change a tool's behavior, parameters, or output
  shape, update its docstring (the docstring *is* the tool description
  an LLM sees) and the corresponding entry in the README's "Available
  tools" section. If you touch the mode-gating or layering, check
  [`ARCHITECTURE.md`](ARCHITECTURE.md) still matches reality.
- **Backward compatibility**: this is an MCP server other people may
  already have configured against a running Redis. Prefer additive
  changes; if a tool's name, parameters, or output shape must change,
  call that out explicitly in the PR description.
- **Security implications**: if the change touches a `write`/`admin`
  tool, the `enqueue_task` whitelist, or worker control, say so in the
  PR — see the README's "Security model" and "Safe deployment"
  sections for the framing to keep consistent with.
- **New MCP tools**: follow the existing `tools/*.py` → `RQService`
  split (see "Why this split" in `ARCHITECTURE.md`) — tools stay thin,
  Redis/RQ logic lives in the service layer. Pick the right mode module
  (`system.py`/`queues.py`/`jobs.py`/`workers.py`/`health.py` for
  read-only, `write.py`, `admin.py`), and add `confirm`/`dry_run`
  parameters to anything destructive, matching the existing tools.

## Reporting bugs / requesting features

Use the issue templates under
[`.github/ISSUE_TEMPLATE/`](.github/ISSUE_TEMPLATE/). Include your RQ
and Redis versions for anything that looks environment-specific — this
project tracks a specific `rq` version range (see `pyproject.toml`) and
some behavior (documented under "RQ gotchas worth knowing" in the
README) is version-sensitive.
