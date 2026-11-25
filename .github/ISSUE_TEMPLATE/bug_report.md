---
name: Bug report
about: Something in rq-mcp isn't working as documented
title: ""
labels: bug
---

**Describe the bug**
What happened, and what did you expect instead?

**Steps to reproduce**
The tool call(s) and, if relevant, the queue/job/worker state that
triggered it. Redacted `get_job`/`list_jobs` output is often the
fastest way to show this.

**Environment**
- `rq-mcp` version / commit:
- `rq` version (`uv run python -c "import rq; print(rq.__version__)"`):
- Redis version:
- `RQ_MCP_MODE`:
- Python version:

**Additional context**
Anything else — logs, `health_check()` output, whether this reproduces
against `fakeredis`/the example seed data or only against your own
Redis.
