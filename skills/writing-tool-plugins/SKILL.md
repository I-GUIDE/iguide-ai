---
name: writing-tool-plugins
description: Use when the user asks for a new tool or a guard of their own for this agent, or how to write, test, fix or install one. A tool plugin is a small Python package the host tests and runs in the code sandbox.
metadata:
  tags: tools, create-mode
---

# Writing a tool plugin

A tool plugin gives this agent one new tool, or a guard on existing tools. Its code runs only in
the code sandbox, with no network. The host runs the plugin's own tests and keeps it only if they
pass. It is stored as a draft, and it becomes active only when the user installs it under Tools.

**Writing one needs create mode.** Only the user switches it on, with the Create toggle beside the
message box. Without it you have none of the `plugin_draft_*` tools: explain what the tool would
do, and tell the user to switch Create on and ask again.

## Start from a template, then change it

1. `plugin_draft_start` copies a working package into the draft: `tool` (one tool that reads a
   file) or `guard` (a check before named tools run). Both pass the host's tests as they are.
   A third template, `subagent`, is a different kind of draft: see `references/subagents.md`.
   A fourth, `view`, is a panel of the plugin's own in the user's page: see `references/views.md`.
   A fifth, `skill`, saves the steps that worked in this conversation as a procedure, with no
   code: see `references/skills.md`.
2. Change the template to the method the user asked for. Keep its shape.
3. `plugin_draft_test` runs the host's checks and the package's cases in the sandbox. A failing
   result carries `next`, which says what to do about that failure.
4. `plugin_draft_submit` stores the draft for the user to read and install.

Change one file at a time with `edit_workspace_file` on `plugin_draft/<path>`. It replaces one
exact snippet, so a fix does not resend the whole file.

**To fix or extend a tool the user already has,** start from it:
`plugin_draft_start(existing="<its name>")` copies its files into the draft. Keep its name. When
you submit, it is stored as a new version: the user's installed copy does not change until they
press Update on its row under Tools > Installed, where they can read the new version first.

## The contract, in full

A package is a folder:

| File | What it is |
|---|---|
| `plugin.json` | The name, the description, the tool's name, description and parameters |
| `tool.py` | `def run(args: dict, files: dict) -> dict` |
| `tests.json` | The cases the host runs |
| `tests/...` | Files the cases use |

- **Arguments.** `run` receives every parameter in `args`. A parameter of type `file` is a
  conversation file: its local path is in `args[param]` and in `files[param]`, the same path in
  both. Open that path. A file parameter the caller left out is in neither.
- **Result.** Return a dict of JSON values. Report a refusal as `{"error": "..."}`, not an
  exception, so the caller reads the reason.
- **Output files.** Write them under `out/`. A GeoJSON there is drawn on the user's map.
- **No network in the sandbox.** A tool that needs public data takes it as a `file` parameter, which
  works everywhere. `network` is for deployments that give code one (`references/manifest.md`).
- **Measurements.** Measure distances and areas in a metric (UTM) projection, never in degrees.
- **Tests.** At least one case needs an expected value you know is right: a worked example, a hand
  calculation, a number the user gave, or a value this conversation already produced.

## Read next, only when the task needs it

| Task | File |
|---|---|
| Fields and limits of `plugin.json`; requirements | `references/manifest.md` |
| Rules for the user's map: group new layers, colour them, hide older ones | `references/manifest.md` (Layer rules) |
| Buttons for the user: a prompt to send, a run of the tool, a change to the map's layers | `references/manifest.md` (A panel) |
| Writing cases, comparing values, the grade | `references/tests.md` |
| A test fails or the run crashes | `references/debugging.md` |
| A panel of the plugin's own: a table editor, a chart, a form | `references/views.md` |
| A guard before a tool runs, or a check on the answer | `references/hooks.md` |
| Turning this conversation's work, a repository or a paper into a tool | `references/sources.md` |
| A helper with its own context that the main agent hands work to | `references/subagents.md` |
| Saving the steps that worked here as a skill (a procedure, no code) | `references/skills.md` |

In create mode, read them with `plugin_guide`. Otherwise, read them with `load_skill`.

## What to tell the user

Say what the tool does, what the host's tests checked and the grade they gave, and that it waits
under Tools > Installed as a draft until they install it. If the last test run failed, or nothing
was submitted, say that, and name the case that failed and why.
