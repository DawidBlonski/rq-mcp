---
name: Feature request
about: Propose a new tool, or a change to an existing one
title: ""
labels: enhancement
---

**What problem does this solve?**
What are you trying to do with rq-mcp that isn't currently possible, or
is awkward today?

**Proposed change**
A new tool, or a change to an existing tool's parameters/behavior. If
it's a new tool: which mode should it belong to (`readonly`/`write`/
`admin`) and why?

**Alternatives considered**
Is there already a way to do this with existing tools (possibly
combined via a prompt)? If so, what's insufficient about it?

**Security/compatibility considerations**
Does this touch destructive operations, worker control, or the
`enqueue_task` whitelist? Does it change an existing tool's output
shape in a way that could break an existing integration?
