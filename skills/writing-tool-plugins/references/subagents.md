# A subagent definition

A subagent is a helper with its own context. The main agent hands it a reading or searching task
and gets back a report, so long reading stays out of the main conversation. A definition is one
file, `AGENT.md`. It holds no code, so the host checks it and runs no tests.

```markdown
---
name: source-reader
description: Reads the knowledge base for one question and reports what the sources say. Use for a reading task that would crowd the main conversation.
tools: agent_kb_search, get_kb_block
max_steps: 8
format: 1
---

The instructions the helper works by, in plain prose.
```

| Field | Rule |
|---|---|
| `name` | Lowercase letters, digits and single hyphens, at most 64 characters. Not the name of a subagent this deployment ships |
| `description` | Required, at most 1024 characters. The main agent reads it to decide when to use the helper |
| `tools` | Optional. Up to 40 tool names, comma-separated. A name this agent does not have is ignored |
| `max_steps` | Optional. A whole number from 1 to 50. The deployment's own cap still applies |
| `format` | The version of this file format, which is 1. An agent that reads only older ones refuses the definition and says why |
| `model` | Ignored. A subagent runs on the turn's own model |
| instructions | Required, under the front matter, at most 8000 characters |

- **A definition only narrows.** Its tools are the ones it lists that the turn also has. Without
  `tools` it may use every tool the turn has.
- **A subagent never asks the user, changes the map, or starts another subagent,** whatever it lists.
- **The draft is that one file.** Any other file in the draft is refused, so start a subagent
  draft with `plugin_draft_start("subagent")`, which replaces nothing unless you pass `replace`.

`plugin_draft_test` reports the host's checks. `plugin_draft_submit` stores the definition as a
draft, and it is used only after the user installs it under Tools.
