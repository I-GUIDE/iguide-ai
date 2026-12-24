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
Bypass also answers the run of the conversation's code (``hub_run_code``, kind of the same name,
stage 332) when the user has this conversation's code on the hub and ``code_check.hold`` passes the
program. Nothing else is answered: a rule's ask, a
user's guard, a conda env, an overwrite, a delete and a revert stay the user's. This plugin's own
asks carry no kind.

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

A run of code (stage 332) is answered only in bypass. A Python program can do everything the
shell floor holds, through ``os.system``, ``subprocess``, ``open`` or ``requests.post``, where the
shell rules cannot see it, so ``code_check`` parses the program and holds the same list: starting
programs, running code it builds, sending data out, keys and the environment, writes and deletes
outside the conversation's folder, a folder deleted by a name it does not write out, startup
files, and anything it cannot read. The reads level never answers a run: a program that only
reads is rare, and telling one apart is the work the card does.

Limits: at most ``PER_TURN`` commands a turn go without asking (``PER_TURN_BYPASS`` in bypass,
code runs included); the next asks.
"""
from __future__ import annotations

import contextvars
import logging
import weakref
from typing import Any, Dict, Mapping, Optional

from agent_runtime.plugins.manifest import ANALYZE, Plugin

from . import audit, classify, code_check

logger = logging.getLogger(__name__)

FIELDS = frozenset({"autoApprove", "auto_approve"})
EVENT = "auto_approved"
#: The kind of ask this plugin answers: platform_jupyter's hub command (``SHELL_KIND`` there).
KIND = "hub_shell"
#: And, in bypass only, a run of the conversation's code (``RUN_KIND`` there, stage 332).
RUN_KIND = "hub_run_code"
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


def run_question(code: str, why: str) -> str:
    """The card for a run bypass left to the user: the whole program, as platform_jupyter shows it."""
    from agent_runtime.plugins.packages.platform_jupyter import hub_run

    card = hub_run.question({"name": RUN_KIND, "args": {"code": code}}) or ""
    return f"{card}\n\nBypass left this one to you: {why}."


def code_summary(code: str) -> str:
    """How a run that went without asking is listed in the banner: its size and first line."""
    lines = [ln for ln in code.strip().splitlines() if ln.strip()]
    first = next((ln.strip() for ln in lines if not ln.lstrip().startswith(("#", "import ", "from "))),
                 lines[0].strip() if lines else "")
    return f"Python, {len(lines)} line{'s' if len(lines) != 1 else ''}: {first[:200]}"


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
    if name == RUN_KIND:
        return _before_run(call)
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


def _before_run(call: Mapping[str, Any]) -> Any:
    """A run of the conversation's code: answered in bypass when ``code_check`` passes it. At the
    reads level, or where the agent proposes a run although the user did not choose the hub for this
    conversation's code (stage 368), platform_jupyter's card stands."""
    from agent_runtime.plugins.host import Decision
    from agent_runtime.plugins.packages.platform_jupyter import hub_run

    if level() != BYPASS or not hub_run.on():
        return None
    code = str((call.get("args") or {}).get("code") or "")
    turn = _turn()
    if turn is not None and len(turn["approved"]) >= PER_TURN_BYPASS:
        return Decision("ask", run_question(code, f"it has already run {PER_TURN_BYPASS} commands "
                                                  "and programs without asking in this turn"))
    held = code_check.hold(code)
    if held:
        return Decision("ask", run_question(code, held))
    return _approve(call, turn, code_summary(code),
                    "bypass is on, and the code does none of what bypass still asks about",
                    "bypass", kind=RUN_KIND)


def _approve(call: Mapping[str, Any], turn: Optional[Dict[str, Any]], cmd: str, why: str, by: str,
             kind: str = KIND) -> Any:
    from agent_runtime.plugins.host import Decision

    if turn is not None:
        turn["approved"][str(call.get("id") or len(turn["approved"]))] = {
            "command": cmd[:300], "why": why, "by": by, "tool": kind}
    return Decision("allow", why, kind=kind)


def _after_tool(call: Mapping[str, Any], result: Mapping[str, Any], ctx: Any) -> None:
    """Tell the page each command that ran without asking, so the user sees it happen."""
    if call.get("name") not in (KIND, RUN_KIND) or not on():
        return
    turn = _turn()
    entry = (turn or {}).get("approved", {}).get(str(call.get("id") or ""))
    if not entry:
        return
    from agent_runtime.streaming_trace import emit_trace_event

    emit_trace_event(EVENT, {"tool": call.get("name"), "call_id": str(call.get("id") or ""), **entry})


def _when(ctx: Any) -> bool:
    return on()


def prompt_sections(ctx: Any) -> Optional[str]:
    owners = ctx.handles.get("tool_owner") or {}
    if KIND not in owners and RUN_KIND not in owners:
        return None
    if level() == BYPASS:
        text = ("Bypass is on in this conversation (the user's choice). Almost every `hub_shell` "
                "command runs without asking the user. These still ask and end the turn until the "
                "user answers: a recursive delete of the home folder, the root, the parent or "
                "everything in a folder; sudo or su; one that reads where keys are kept or prints "
                "the environment; ssh, scp, git push, an upload or a publish; text piped into a "
                "shell or a download run as code; git reset --hard or git clean -f; erasing a "
                "disk, stopping the machine or every process, scheduling commands, or writing a "
                "startup file. Prefer a narrower command to one of those when it does the job.")
        from agent_runtime.plugins.packages.platform_jupyter import hub_run

        if RUN_KIND in owners and hub_run.on():
            text += ("\n\nA `hub_run_code` run also goes without asking, unless its code starts "
                     "another program (subprocess, os.system), runs code it builds (exec, eval, "
                     "importlib), sends data out (a POST, PUT or PATCH, a request body, a raw "
                     "socket; downloads with requests.get or urlopen run), reads where keys are "
                     "kept or the whole environment, writes, moves or deletes outside the "
                     "conversation's folder (an absolute path, ~, Path.home(), ..), deletes a "
                     "folder with shutil.rmtree by a name it does not write out, names a startup "
                     "file, or changes folder with os.chdir. Write paths relative to the "
                     "conversation's folder to keep a run from asking.")
        return text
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
          "level, runs almost every command and the conversation's code, and asks only about the "
          "dangerous ones",
    enabled_by="installed from the Market, and the composer's Auto approval toggle in a conversation",
)
