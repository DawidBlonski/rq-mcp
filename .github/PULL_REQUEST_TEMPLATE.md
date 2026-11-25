## Summary

What does this change, and why?

## Checklist

- [ ] Tests added/updated for the behavior change (`uv run pytest`)
- [ ] `uv run ruff check .` and `uv run ruff format --check .` pass
- [ ] Docstrings updated for any tool whose behavior, parameters, or
      output shape changed (the docstring is the description an LLM
      sees)
- [ ] README's "Available tools" / `ARCHITECTURE.md` updated if this
      changes the tool surface, mode gating, or layering
- [ ] No backward-incompatible change to an existing tool's name,
      parameters, or output shape — or, if there is one, it's called
      out below
- [ ] If this touches a `write`/`admin` tool, worker control, or the
      `enqueue_task` whitelist: the security implications are described
      below

## Backward compatibility / security notes

(Delete this section if not applicable.)
