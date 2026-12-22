"""Auto approval for hub commands (stage 329): a Market plugin, off until a user installs it, and
then on only in the conversations where they press its composer toggle.

Without it, every ``hub_shell`` command asks the user (``platform_jupyter``'s guard). With it on,
a command the rules in ``classify.py`` read as only reading (``ls``, ``grep``, ``git log``,
``pip list`` ...) runs without the card. Everything else still asks, with the reason auto
approval left it to the user: a command that deletes, writes, installs, uses the network, runs
code or reads where keys are kept, and one the rules cannot read. A deployment may name an
auditing model (``audit.py``) for the last kind; it can approve only those, never a command a
rule held.

How it answers another plugin's question: ``platform_jupyter`` marks its shell ask with a kind,
``hub_shell``, and the host lets an allow of the same kind answer it (``host.Decision.kind``).
Nothing else is answered: a rule's ask, a user's guard, a run of code, a conda env, an
overwrite, a delete and a revert stay the user's. This plugin's own asks carry no kind.

Why the reads tier adds no reach: ``hub_read`` and ``hub_files`` already read any file of the
hub without asking. What it saves is a card for ``ls``/``grep``/``git status``. The place that
could turn a read into something else is the user's configuration and ``PATH``, which
``hub_write`` can change without asking, so while it is on a write there is asked
(``classify.write_target``).

Bypass (stage 331) is the second level the user can choose in the same conversation: almost
every command runs without asking. What still asks is ``classify.bypass_hold``: a recursive
delete aimed at the home folder, the root or the parent, a command that asks for other
privileges, reads keys or prints the environment, leaves the hub (ssh, git push, an upload, a
publish), pipes text into a shell or runs a download, throws away work git keeps (reset --hard,
clean -f), erases a disk, stops the machine or every process, schedules commands, or writes a
startup file. The check is lexical: it stops a mistake, not a model set on hiding what it runs,
and the page says so when the user picks it.

Limits: at most ``PER_TURN`` commands a turn go without asking (``PER_TURN_BYPASS`` in bypass);
the next asks.
"""
from __future__ import annotations

import contextvars
import logging
import weakref
from typing import Any, Dict, Mapping, Optional

from agent_runtime.plugins.manifest import ANALYZE, Plugin

from . import audit, classify

logger = logging.getLogger(__name__)

FIELDS = frozenset({"autoApprove", "auto_approve"})
EVENT = "auto_approved"
#: The kind of ask this plugin answers: platform_jupyter's hub command (``SHELL_KIND`` there).
KIND = "hub_shell"
#: Commands a turn may run without asking; the next one asks.
PER_TURN = 25
PER_TURN_BYPASS = 100
#: The two levels: ``reads`` (stage 329) and ``bypass`` (stage 331).
READS, BYPASS = "reads", "bypass"
#: Where a command that names no folder runs.
HOME = "your home folder"

_ON: contextvars.ContextVar[str] = contextvars.ContextVar("auto_approve_on", default="")
_PER_TURN: "weakref.WeakKeyDictionary[Any, Dict[str, Any]]" = weakref.WeakKeyDictionary()


def _level(value: Any) -> str:
    if value is True or value == READS:
        return READS
    return BYPASS if value == BYPASS else ""


def read_request(body: Mapping[str, Any]) -> Mapping[str, Any]:
    for name in FIELDS:
        level = _level(body.get(name))
        if level:
            return {"autoApprove": level}
    return {}


def bind_request(fields: Mapping[str, Any]) -> Any:
    token = _ON.set(_level(fields.get("autoApprove")))
    return lambda: _ON.reset(token)


def level() -> str:
    """The level the user chose for this conversation's turn: ``reads``, ``bypass`` or ""."""
    return _ON.get()


def on() -> bool:
    """Whether the user turned auto approval on for this conversation's turn."""
    return bool(_ON.get())


def _turn() -> Optional[Dict[str, Any]]:
    """This turn's record: what was approved, by call id. Keyed by the turn's event log, since
    every call gets a fresh TurnContext (as ``sandboxed_hooks`` does)."""
    from agent_runtime import turn_log

    log = turn_log.active()
    if log is None:
        return None
    try:
        return _PER_TURN.setdefault(log, {"approved": {}})
    except TypeError:
        return None


def _folder(args: Mapping[str, Any]) -> str:
    return str(args.get("cwd") or "").strip().strip("/") or HOME


def question(command: str, folder: str, why: str, mode: str = READS) -> str:
    from agent_runtime.ask_user import code_block, code_span

    who = "Bypass" if mode == BYPASS else "Auto approval"
    place = folder if folder == HOME else code_span(folder)
    return (f"Run this command on your JupyterHub, as you, in {place}?\n\n{code_block(command, 'sh')}\n\n"
            f"{who} left this one to you: {why}.")


def write_question(path: str) -> str:
    from agent_runtime.ask_user import code_span

    return (f"Write {code_span(path)} on your JupyterHub? Auto approval asks before a write there, because a "
            "file in that place changes what later commands run (a program on your PATH, a "
            "startup or configuration file, a repository's .git).")


def _before_tool(call: Dict[str, Any], ctx: Any) -> Any:
    from agent_runtime.plugins.host import Decision

    if not on():
        return None
    name = call.get("name")
    if name != KIND:
        target = classify.write_target(call)
        return Decision("ask", write_question(target)) if target else None
    args = call.get("args") or {}
    cmd = str(args.get("command") or "").strip()
    folder = _folder(args)
    turn = _turn()
    mode = level()
    limit = PER_TURN_BYPASS if mode == BYPASS else PER_TURN
    if turn is not None and len(turn["approved"]) >= limit:
        return Decision("ask", question(cmd, folder, f"it has already run {limit} commands "
                                                     "without asking in this turn", mode))
    if mode == BYPASS:
        held = classify.bypass_hold(cmd)
        if held:
            return Decision("ask", question(cmd, folder, held, BYPASS))
        reads = classify.command(cmd)
        why = reads.why if reads.kind == classify.READS else "bypass is on, and it is none of what bypass still asks about"
        return _approve(call, turn, cmd, why, "bypass")
    verdict = classify.command(cmd)
    by = "rules"
    if verdict.kind == classify.UNKNOWN:
        judged = audit.judge(cmd, folder)
        if judged is None:
            return Decision("ask", question(cmd, folder, f"its rules cannot tell what it does ({verdict.why})"))
        reads_only, why = judged
        if not reads_only:
            return Decision("ask", question(cmd, folder, f"the auditing model did not find that it "
                                                         f"only reads ({why or verdict.why})"))
        verdict, by = classify.Verdict(classify.READS, f"the auditing model judged it reads only: {why}"), "audit"
    if verdict.kind == classify.HOLD:
        return Decision("ask", question(cmd, folder, verdict.why))
    return _approve(call, turn, cmd, verdict.why, by)


def _approve(call: Mapping[str, Any], turn: Optional[Dict[str, Any]], cmd: str, why: str, by: str) -> Any:
    from agent_runtime.plugins.host import Decision

    if turn is not None:
        turn["approved"][str(call.get("id") or len(turn["approved"]))] = {
            "command": cmd[:300], "why": why, "by": by}
    return Decision("allow", why, kind=KIND)


def _after_tool(call: Mapping[str, Any], result: Mapping[str, Any], ctx: Any) -> None:
    """Tell the page each command that ran without asking, so the user sees it happen."""
    if call.get("name") != KIND or not on():
        return
    turn = _turn()
    entry = (turn or {}).get("approved", {}).get(str(call.get("id") or ""))
    if not entry:
        return
    from agent_runtime.streaming_trace import emit_trace_event

    emit_trace_event(EVENT, {"tool": KIND, "call_id": str(call.get("id") or ""), **entry})


def _when(ctx: Any) -> bool:
    return on()


def prompt_sections(ctx: Any) -> Optional[str]:
    if KIND not in (ctx.handles.get("tool_owner") or {}):
        return None
    if level() == BYPASS:
        return ("Bypass is on in this conversation (the user's choice). Almost every `hub_shell` "
                "command runs without asking the user. These still ask and end the turn until the "
                "user answers: a recursive delete of the home folder, the root, the parent or "
                "everything in a folder; sudo or su; one that reads where keys are kept or prints "
                "the environment; ssh, scp, git push, an upload or a publish; text piped into a "
                "shell or a download run as code; git reset --hard or git clean -f; erasing a "
                "disk, stopping the machine or every process, scheduling commands, or writing a "
                "startup file. Prefer a narrower command to one of those when it does the job.")
    return ("Auto approval is on in this conversation (the user's choice). A `hub_shell` command "
            "that only reads (ls, cat, head, grep, find without -exec, git status/log/diff, pip "
            "list, conda list) runs without asking the user. Any other command asks the user and "
            "ends the turn until they answer: one that writes, deletes, moves, installs, uses the "
            "network, runs code or a script, uses variables or substitutions, or reads where keys "
            "are kept. hub_read, hub_write and hub_edit read and change files without a command.")


PLUGIN = Plugin(
    id="auto_approve", peers=ANALYZE, order=204, when=_when, offer="install",
    before_tool=_before_tool, after_tool=_after_tool, prompt_sections=prompt_sections,
    request_fields=FIELDS, read_request=read_request, bind_request=bind_request,
    events=frozenset({"auto_approved"}),
    about="runs JupyterHub commands that only read (ls, grep, git log ...) without asking, in the "
          "conversations where you turn it on; anything else still asks you. Bypass, the second "
          "level, runs almost every command and asks only about the dangerous ones",
    enabled_by="installed from the Market, and the composer's Auto approval toggle in a conversation",
)
