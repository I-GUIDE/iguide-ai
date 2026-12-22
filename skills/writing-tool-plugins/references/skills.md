# A skill saved from this conversation

A skill is a procedure, not code: one `SKILL.md` that says which tools to call, in what order, with
which arguments, and what to check. The agent reads it when a later request matches its
description. It runs nothing itself, so the host checks it and runs no tests. Make a skill when what
was worth keeping is the sequence of steps. Make a tool plugin when it is a computation of your own.

Start with `plugin_draft_start("skill")`, then call `plugin_draft_from_conversation`. Its
`actions` are the tool calls this conversation made, with their arguments and what each produced.

```markdown
---
name: county-tract-embeddings
description: Use when the user asks for ... (what the request looks like, so a later one matches)
metadata:
  tags: embeddings, census
  iguide-format: "1"
---

1. `tool_name(arg=...)`. What it returns that the next step needs.
2. ...

Check before answering: a value from this conversation's answer that a re-run must reproduce.
```

| Field | Rule |
|---|---|
| `name` | Lowercase letters, digits and single hyphens, at most 64 characters. Not the name of a skill this deployment ships |
| `description` | Required, at most 1024 characters. Say when to use it: the agent decides from this alone |
| `metadata` | Optional. Names to plain values: `tags: a, b` is one comma-separated value, not a list. `iguide-format` is the version of this format for this agent, `"1"` |
| `allowed-tools` | Optional, space-separated. It never grants a tool, so the steps should name the tools |
| other fields | Warned about: other agents refuse a skill with a field the format does not define |

- **Write the steps that worked, not every call made.** Leave out a call that failed and the
  retries after it, and keep the arguments that made the last attempt succeed.
- **Replace the conversation's own values with placeholders** where a later request will differ
  (`<county>`), and keep a value where it is the method (`zone_id_field="GEOID"`).
- **Name a check.** A number from the accepted answer, with the place it came from, is what lets a
  re-run be compared with the original.
- **The draft is the skill's folder.** `SKILL.md` at its top, and optionally `references/` and
  `scripts/`. A script runs only in the sandbox, through `execute_code`.

`plugin_draft_test` reports the host's checks. `plugin_draft_submit` stores the skill as a draft,
and it is used only after the user installs it under Tools.
