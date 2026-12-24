"""A panel button that runs one of its plugin's own tools (architecture stage 187).

plugin-system-plan.md, "Frontend contributions", level 1: a declared panel's button can do one of
three things, and until this stage it could only put a prompt in the composer. This is the second:
run a tool directly, without a model step. The plan's rule for it: "Running a tool without the
model is a new door into the tools, and it gets no rule the agent's calls do not." So the call
goes through the path every tool call of a turn takes, ``run_tool_with_memo``, inside a turn log of
its own:

- the ``before_tool`` guards (rules, user hooks, compute environment), with an *ask* answered by
  the user on the page, bound to exactly this call (``ask_user``'s approval record);
- the tool's declared time limit and retries;
- the turn log, whose result the ``after_tool`` plugins see, so the map draws the layers it
  delivers;
- and the conversation's ledger, so the agent's next turn knows what the button did.

Only a call a button declares can be run: the plugin must declare a ``tool`` button naming the
tool, and the arguments sent must be the ones that button declares. The plugin must be loaded, on
for the caller, and its gate open for this conversation, as it would be for a turn.
"""
from __future__ import annotations

import json
import logging
import uuid
from typing import Any, Dict, List, Mapping, Optional

from agent_runtime.plugins.manifest import _PLACEHOLDER_RE, field_value

logger = logging.getLogger(__name__)


#: The peer name a panel run records under, in the turn log and the ledger.
PEER = "panel"


class PanelRunError(Exception):
    status = 400

    def __init__(self, message: str, *, status: int = 400, reason: str = "") -> None:
        super().__init__(message)
        self.status, self.reason = status, reason


def _tool_buttons(plugin: Any, tool: str) -> List[Mapping[str, Any]]:
    """Every ``tool`` button of *plugin*'s panel that names *tool*: in its ``elements``, or in a
    widget's ``controls`` (stage NB1), which declare what the widget's own buttons send."""
    panel = getattr(plugin, "panel", None) or {}
    return [el for el in [*(panel.get("elements") or []), *(panel.get("controls") or [])]
            if isinstance(el, Mapping) and el.get("type") == "button" and el.get("action") == "tool"
            and el.get("tool") == tool]


def _fields(plugin: Any) -> Dict[str, Mapping[str, Any]]:
    """The panel's ``input`` fields by id, for their kinds (stage 230)."""
    panel = getattr(plugin, "panel", None) or {}
    return {el["id"]: el for el in [*(panel.get("elements") or []), *(panel.get("controls") or [])]
            if isinstance(el, Mapping) and el.get("type") == "input" and isinstance(el.get("id"), str)}


def declared_button(plugin: Any, tool: str, args: Any = None) -> Optional[Mapping[str, Any]]:
    """The ``tool`` button of *plugin*'s panel that names *tool*, or None. With *args*, the
    first such button that sends exactly those (a panel may declare two buttons for one tool:
    Run all, and Run up to a cell)."""
    buttons = _tool_buttons(plugin, tool)
    if args is None:
        return buttons[0] if buttons else None
    for button in buttons:
        try:
            _check_args(button, args, _fields(plugin))
        except PanelRunError:
            continue
        return button
    return None


def _check_args(button: Mapping[str, Any], args: Any,
                fields: Optional[Mapping[str, Mapping[str, Any]]] = None) -> Dict[str, Any]:
    declared = button.get("args") or {}
    if not isinstance(args, Mapping):
        raise PanelRunError("send args as an object")
    extra = sorted(set(args) - set(declared))
    if extra:
        raise PanelRunError(f"this button does not send {', '.join(extra)}; it sends "
                            f"{', '.join(sorted(declared)) or 'no arguments'}")
    # An argument the user left empty is not sent, so the tool's default applies.
    clean = {k: v for k, v in args.items() if v not in (None, "")}
    # A value the button declares as it is, not filled from a field, is the value it sends
    # (stage NB1): a Save button declared with action "replace" cannot be sent as "delete".
    for key, value in clean.items():
        fixed = declared[key]
        if isinstance(fixed, str) and _PLACEHOLDER_RE.search(fixed):
            # An argument that is exactly one typed field gets a value of its kind (stage 230): a
            # number as a number, a date or an area in its normal form, inside its declared range.
            # Inside longer text a placeholder is text, as before.
            whole = _PLACEHOLDER_RE.fullmatch(fixed)
            el = (fields or {}).get(whole.group(1)) if whole else None
            if el is not None and (el.get("kind") or "text") != "text":
                try:
                    clean[key] = field_value(el, value)
                except ValueError as exc:
                    raise PanelRunError(f"{el.get('label') or whole.group(1)}: {exc}") from None
            continue
        if value != fixed or type(value) is not type(fixed):
            raise PanelRunError(f"this button sends {key}={fixed!r}, not {value!r}")
    return clean


def only_looks(plugin_id: str, tool: str, args: Any) -> bool:
    """Whether this call is a read that the page repeats (a button declared ``record: false``), as the
    notebook pane's look at its kernel every few seconds. It takes none of the places that turns and
    buttons share (stage 392). Only a button of the deployment's own plugins can say so."""
    from agent_runtime import plugins

    try:
        button = declared_button(plugins.registry().get(plugin_id), tool, args)
    except Exception:  # noqa: BLE001 - a user's plugin, or none
        return False
    return bool(button) and button.get("record", True) is False


def _ledger(name: str, args: Mapping[str, Any], call_id: str, text: str) -> List[Dict[str, Any]]:
    from agent_runtime.supervisor.graph import _ledger_rows

    rows = _ledger_rows({"name": name, "args": dict(args), "tool_call_id": call_id, "content": text})
    for row in rows:
        row["via"] = PEER     # the user pressed a button; no model chose this call
    return rows


def _approval_pending(thread_id: Optional[str], key: str) -> bool:
    """Whether the latest record about this call is the question a panel run asked."""
    from agent_runtime import ask_user
    from agent_runtime.session_memory import get_session_actions

    last = None
    for row in get_session_actions(thread_id):
        if row.get("call_key") == key:
            last = row
    return bool(last) and last.get("tool") == ask_user.APPROVAL and last.get("via") == PEER


def _user_plugin(plugin_id: str, registry: Any):
    """A plugin the caller installed (stage 222), as ``run`` needs it: the panel of the version they
    installed, and the ``user_plugins`` built-in's gate and tools, which build a user's tools for a
    turn (in the sandbox). Raises ``PanelRunError``: 404 when the caller has not installed it (or
    may no longer see it), 409 when they switched it off or the deployment leaves users' tools out."""
    from types import SimpleNamespace

    from agent_runtime import identity, user_skills

    try:
        record, install, panel = user_skills.installed_panel(identity.personal_user(), plugin_id)
    except user_skills.NotFound:
        raise PanelRunError(f"no plugin {plugin_id} is loaded here", status=404) from None
    if install.get("off"):
        raise PanelRunError(f"{record.get('name') or plugin_id} is switched off for you "
                            "(Tools > Installed)", status=409, reason="switched_off")
    try:
        host = registry.get("user_plugins")
    except Exception:  # noqa: BLE001
        raise PanelRunError("users' own tools are not available on this deployment", status=409,
                            reason="gate_closed") from None
    holder = SimpleNamespace(id=plugin_id, panel=panel or {}, when=host.when, tools=host.tools,
                             enabled_by=getattr(host, "enabled_by", ""))
    return holder, record


def run(plugin_id: str, tool: str, args: Any, *, thread_id: Optional[str],
        approve: bool = False, code_exec: Optional[bool] = None) -> Dict[str, Any]:
    """Run *tool* of *plugin_id* for the conversation *thread_id* (already scoped to the caller).

    Returns ``{status, ...}``: ``ran`` with the tool's ``content`` and the stream ``events`` its
    result produced (the map's layers); ``refused`` with the reason; or ``ask`` with the question a
    guard asks, which the page shows and answers by sending the same call with ``approve``.
    Raises ``PanelRunError`` for a call no button declares, or a plugin that is not available.
    """
    from agent_runtime import ask_user, plugins, turn_log
    from agent_runtime.executor_factory import NOT_RUN_ASKED, NOT_RUN_WAITING, run_tool_with_memo
    from agent_runtime.plugin_prefs import off_for_turn
    from agent_runtime.session_memory import append_session_actions
    from agent_runtime.streaming_trace import trace_context

    if not thread_id:
        raise PanelRunError("a panel run belongs to a conversation: send threadId")
    registry = plugins.registry()
    own = None
    try:
        plugin = registry.get(plugin_id)
    except Exception:  # noqa: BLE001
        # A user's own plugin (stage 222): the panel of the version the caller installed.
        plugin, own = _user_plugin(plugin_id, registry)
    buttons = _tool_buttons(plugin, tool)
    if not buttons:
        raise PanelRunError(f"{plugin_id} declares no button that runs {tool}", status=404)
    button = declared_button(plugin, tool, args)
    # No button sends these: the refusal of the one that sends these argument names says why (a
    # pinned value, stage 210.2), else the first one's (a name no button sends).
    named = [b for b in buttons if isinstance(args, Mapping) and set(args) <= set(b.get("args") or {})]
    clean = _check_args(button or (named or buttons)[0], args, _fields(plugin))
    if plugin_id in off_for_turn() or (own is not None and "user_plugins" in off_for_turn()):
        raise PanelRunError(f"{plugin_id} is switched off for you (Tools > Installed)",
                            status=409, reason="switched_off")
    ctx = plugins.TurnContext(peer="analyze", thread_id=thread_id, code_exec=code_exec, unified=True)
    ctx.handles["single_loop"] = True
    try:
        open_ = plugin.when(ctx)
    except Exception:  # noqa: BLE001 - a gate that raises reads as closed
        open_ = False
    if own is not None:
        # Only this plugin's own tool, built as a turn of its owner builds it (the sandbox).
        made = plugin.tools(ctx) if open_ and own.get("tool") == tool else []
    else:
        made = registry.resolve_tools(ctx) if open_ else []
    found = [t for t in made if getattr(t, "name", None) == tool]
    if not found:
        raise PanelRunError(f"{tool} is not available in this conversation"
                            + (f" ({plugin.enabled_by})" if getattr(plugin, "enabled_by", "") else ""),
                            status=409, reason="gate_closed")
    target = found[0]
    key = turn_log.call_key(tool, clean)
    if approve:
        if not _approval_pending(thread_id, key):
            raise PanelRunError("nothing is waiting for approval for this call", status=409,
                                reason="no_question")
        append_session_actions(thread_id, [{"tool": "approval_reply", "call_key": key,
                                            "granted": True, "via": PEER}])

    log = turn_log.new_log()
    log.thread_id = thread_id
    call_id = f"panel_{uuid.uuid4().hex[:12]}"
    events: List[Dict[str, Any]] = []
    with trace_context(lambda _item: None, recorder=events.append, agent_role="panel"):
        with turn_log.bind(log, PEER):
            result = run_tool_with_memo(tool, clean, call_id, lambda: target.invoke(clean))
    content = getattr(result, "content", result)
    text = content if isinstance(content, str) else json.dumps(content, default=str)
    question = getattr(log, "question", None)
    if question or text in (NOT_RUN_ASKED, NOT_RUN_WAITING):
        question = dict(question or {})
        question.setdefault("call_key", key)
        record = dict(question)
        ask_user.record_question(thread_id, record, f"(the {plugin_id} panel's {button.get('label')} button)")
        append_session_actions(thread_id, [{"tool": ask_user.APPROVAL, "call_key": key, "via": PEER}])
        logger.info("Panel run asks first: %s.%s", plugin_id, tool)
        return {"status": "ask", "question": question.get("question") or f"Run {tool}?",
                "tool": tool, "args": clean}
    if getattr(result, "status", None) == "error" and text.startswith("NOT RUN:"):
        logger.info("Panel run refused: %s.%s", plugin_id, tool)
        return {"status": "refused", "reason": text, "tool": tool}
    if (button or {}).get("record", True) is not False:
        # A button declared record: false (a status poll) leaves no row: the agent's next turn
        # would read the same answer once per poll.
        append_session_actions(thread_id, _ledger(tool, clean, call_id, text))
    logger.info("Panel run: %s.%s (%d event(s))", plugin_id, tool, len(events))
    return {"status": "ran", "tool": tool, "args": clean, "callId": call_id,
            "ok": getattr(result, "status", None) != "error", "content": text,
            "events": [{"event": e.get("event"), "data": e.get("data")} for e in events
                       if e.get("event") in registry.stream_events()]}


__all__ = ["PEER", "PanelRunError", "declared_button", "only_looks", "run"]
