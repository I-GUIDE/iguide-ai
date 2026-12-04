"""A note when a tool fails the same way again in a turn (architecture stage 144;
plugin-system-plan.md, mount point 4).

Measured in stage 143's harness runs: one turn sent eight `execute_code` calls that each failed
with "Cannot connect to the Docker daemon", and fifteen turns made 81 failed calls. Each failure
was reported, but each one alone: nothing told the model that the error it was reading was the one
it had already read, so it changed the arguments and tried again.

From the second failure of a tool with the same error in the same turn, this plugin appends a note
saying so: which error, how many times, and that changing the arguments has not changed it. It
says what is the case and leaves the choice to the model (AGENTS.md, "Capability statements, not
mandates"). The tool's result is not changed: the note is joined to it only in the request, and
the history, the turn's log and the checks read the result as the tool wrote it.

It binds no tool, so there is nothing for a user to switch off.
"""
from __future__ import annotations

import re
from typing import Any, Mapping, Optional

from agent_runtime.plugins.manifest import BOTH, Plugin

#: The note starts at this many failures of one tool with one error in a turn.
FROM_FAILURE = 2

NOTE = ("{tool} has failed {count} times in this turn with the same error: \"{error}\". Changing "
        "its arguments has not changed that so far, which points to a cause outside the call (a "
        "service, the sandbox, or the data it reads). Other tools may reach the same result "
        "another way, and if none can, the answer can say that this step could not be done and "
        "why.")


def signature(error: Any) -> str:
    """The part of an error that names its cause, with numbers blanked: a traceback's last line,
    else the first line."""
    lines = [ln.strip() for ln in str(error or "").splitlines() if ln.strip()]
    if not lines:
        return ""
    line = lines[-1] if any(ln.startswith("Traceback") for ln in lines) else lines[0]
    line = re.sub(r"\d+", "#", line)
    return re.sub(r"\s+", " ", line)[:160]


def result_note(call: Mapping[str, Any], result: Mapping[str, Any], ctx: Any) -> Optional[str]:
    from agent_runtime import turn_log

    parsed = turn_log.parse_result(result.get("content"), result.get("status"))
    if parsed["ok"] or parsed.get("finding"):
        # A finding is the tool doing its job: tests that ran and failed are not "a cause outside
        # the call". Admin mode's run_package_tests got this note on a deliberate failure on the
        # prototype server (2026-12-04, stage 187.1).
        return None
    sig = signature(parsed["error"])
    log = turn_log.active()
    if not sig or log is None:
        return None
    name = str(call.get("name") or "")
    count = sum(1 for e in log.results()
                if e.get("tool") == name and not e.get("ok") and e.get("memo_of") is None
                and signature(e.get("error")) == sig)
    if count < FROM_FAILURE:
        return None
    return NOTE.format(tool=name, count=count, error=sig)


PLUGIN = Plugin(
    id="repeated_failure", peers=BOTH, order=99,
    result_note=result_note,
    about="tells the model when a tool has failed the same way again in a turn",
)
