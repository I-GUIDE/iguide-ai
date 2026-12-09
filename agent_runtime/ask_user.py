"""Asking the user: a question the model chooses to ask, and an approval the host demands.

Two different things, because one is the model's judgement and the other must not be
(``docs/plugin-system-plan.md``, "Asking the user"):

* **A question.** The model calls ``ask_user`` when a tool has shown it a real ambiguity (16
  places named Springfield). Off unless ``AGENT_ASK_USER`` is on.
* **An approval.** A plugin's ``before_tool`` hook answers *ask* for a call, and the host will
  not run that call until the user has approved exactly it. The model cannot skip this.

Either one **ends the turn**. The question becomes the turn's answer and travels as a
``question`` event beside it; the user's reply is an ordinary next turn. Nothing is held open
while the user decides, so a restart between the question and the reply loses nothing: what
was asked is in the conversation's action ledger (``session_memory``), and the reply is joined
to the original request when the next turn starts (``resolved_query``).

The earlier clarification gate (``clarify_policy``, stage 76) asks BEFORE any work, from the
request alone. This asks at the moment a tool shows the ambiguity, with that tool's candidates
as the options.
"""
from __future__ import annotations

import json
import logging
import os
import re
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

ENV = "AGENT_ASK_USER"
MAX_ENV = "AGENT_ASK_USER_MAX"
TOOL = "ask_user"
APPROVAL = "approval"

MAX_OPTIONS = 4
MAX_QUESTION_CHARS = 400
MAX_OPTION_CHARS = 120
APPROVE, DECLINE = "Approve", "Decline"

_TRUE = {"1", "true", "yes", "on"}
_YES_RE = re.compile(r"^\s*(approve[ds]?|yes|y|ok(ay)?|go ahead|proceed|do it|confirm(ed)?|"
                     r"sure|please do)\b[\s.!]*$", re.I)


def enabled() -> bool:
    """Whether the model is offered ``ask_user``. Off by default: a question costs a turn, and a
    client with no user behind it (a benchmark, a batch caller) can only fail on one."""
    return (os.getenv(ENV) or "").strip().lower() in _TRUE


def max_questions() -> int:
    """Questions the model may ask in one conversation before it is told to assume instead."""
    try:
        return max(0, int(os.getenv(MAX_ENV) or 3))
    except ValueError:
        return 3


# --- what was asked, kept in the conversation's ledger ----------------------------------------

def _actions(thread_id: Optional[str]) -> List[Dict[str, Any]]:
    try:
        from agent_runtime.session_memory import get_session_actions

        return list(get_session_actions(thread_id))
    except Exception:  # noqa: BLE001
        return []


def _norm(text: Any) -> str:
    return " ".join(str(text or "").lower().split())


def asked(thread_id: Optional[str]) -> List[Dict[str, Any]]:
    """The questions the model has asked in this conversation, oldest first."""
    return [r for r in _actions(thread_id) if r.get("tool") == TOOL]


def render(question: Dict[str, Any]) -> str:
    """The question as the turn's answer: what a client that draws no buttons shows."""
    lines = [str(question.get("question") or "").strip()]
    options = [o for o in (question.get("options") or []) if o.get("label")]
    if options:
        lines.append("")
        for opt in options:
            detail = f": {opt['description']}" if opt.get("description") else ""
            lines.append(f"- {opt['label']}{detail}")
    return "\n".join(lines).strip()


def _record(thread_id: Optional[str], row: Dict[str, Any]) -> None:
    try:
        from agent_runtime.session_memory import append_session_actions

        append_session_actions(thread_id, [row])
    except Exception:  # noqa: BLE001
        logger.debug("ask_user: could not record %s", row.get("tool"), exc_info=True)


def record_question(thread_id: Optional[str], question: Dict[str, Any], original_query: str) -> None:
    """Keep what was asked, so the next turn can join the reply to the request it belongs to."""
    kind = APPROVAL if question.get("kind") == APPROVAL else TOOL
    _record(thread_id, {"tool": kind, "question": question.get("question"),
                        "options": [o.get("label") for o in question.get("options") or []],
                        "rendered": render(question), "call_key": question.get("call_key"),
                        "call": question.get("call"),
                        "original_query": str(original_query or "")[:4000]})


def _previous_question(thread_id: Optional[str],
                       chat_history: Optional[List[Any]] = None) -> Optional[Dict[str, Any]]:
    """The question the PREVIOUS turn ended on, or None when it ended on an answer.

    The previous turn's answer is read from ``chat_history``, the history this turn was given,
    when there is one (``session_memory.previous_answer``): where the conversation is saved to
    the conversation store, the session store never holds the turn, and an approval was never
    granted (stage 323)."""
    try:
        from agent_runtime.session_memory import previous_answer

        answer = previous_answer(thread_id, chat_history)
    except Exception:  # noqa: BLE001
        return None
    rows = [r for r in _actions(thread_id) if r.get("tool") in (TOOL, APPROVAL)]
    if not rows or answer is None:
        return None
    last = rows[-1]
    if _norm(answer) != _norm(last.get("rendered")):
        return None
    return last


NO_ANSWER_RULE = (
    "If their answer does not supply what you asked for (\"I don't know\", \"whatever you "
    "think\", \"I don't have one\"), do not put a choice or an input of your own in its place "
    "as if they had given it: say what is still missing and what you can do without it.")


def resolved_query(query: str, thread_id: Optional[str],
                   chat_history: Optional[List[Any]] = None) -> Optional[str]:
    """The original request with the user's reply, on the turn right after a question.

    The reply is a fragment ("the one in Illinois"). The peers work from the query, so given the
    fragment alone they cannot tell what it answers (measured for the clarification gate,
    stage 76: 8 steps spent on "the place names are not available in my current context").
    Returns None when the previous turn did not end on a question.

    An approval that the reply grants is recorded here, bound to the exact call it was asked
    for: ``approved`` reads it when the call is issued again.

    The reply is read without the attachment notes the chat service appends: with a file
    attached, "Approve" arrives followed by a paragraph naming it, and read whole it is not a yes
    (stage 323). The notes are kept on the joined request, so the model still has the file ids.
    """
    last = _previous_question(thread_id, chat_history)
    if last is None:
        return None
    original = str(last.get("original_query") or "").strip()
    from agent_runtime.attachment_notes import split

    reply, notes = split(query)
    tail = f"\n\n{notes}" if notes and notes not in original else ""
    if last.get("tool") == APPROVAL:
        granted = bool(_YES_RE.match(reply))
        _record(thread_id, {"tool": "approval_reply", "call_key": last.get("call_key"),
                            "granted": granted})
        call = last.get("call") or {}
        if granted:
            outcome = (f"They APPROVED it. Issue exactly this call again, with the same "
                       f"arguments, and continue: {call.get('name')}"
                       f"({json.dumps(call.get('args') or {}, ensure_ascii=True, default=str)})")
        else:
            outcome = (f"They did NOT approve it (they said: \"{reply}\"). Do not make that "
                       "call. Continue without it, or say what cannot be done without it.")
        return (f"{original}\n\n(You asked the user to approve a step: "
                f"\"{last.get('question')}\" {outcome}){tail}")
    return (f"{original}\n\n(You asked the user: \"{last.get('question')}\" "
            f"They answered: \"{reply}\". {NO_ANSWER_RULE}){tail}")


def approved(thread_id: Optional[str], call_key: str) -> bool:
    """Whether the user has approved exactly this call (tool and arguments) in this
    conversation. An approval is for one call: issuing it uses it up."""
    granted = False
    for row in _actions(thread_id):
        if row.get("call_key") != call_key:
            continue
        if row.get("tool") == "approval_reply":
            granted = bool(row.get("granted"))
        elif row.get("tool") == "approval_used":
            granted = False
    return granted


def use_approval(thread_id: Optional[str], call_key: str) -> None:
    _record(thread_id, {"tool": "approval_used", "call_key": call_key})


def approval_question(call: Dict[str, Any], reason: str, call_key: str) -> Dict[str, Any]:
    """The question the host asks before a call a plugin will not let run unapproved."""
    return {"kind": APPROVAL, "question": (reason or f"Run {call.get('name')}?").strip(),
            "options": [{"label": APPROVE}, {"label": DECLINE}],
            "call": {"name": call.get("name"), "args": call.get("args") or {}},
            "call_key": call_key}


# --- the pending question of the turn in progress --------------------------------------------

def set_pending(question: Dict[str, Any]) -> bool:
    """Make *question* the one this turn ends on. False when the turn already has one, or when
    there is no turn to end (a tool run outside the supervisor)."""
    from agent_runtime import turn_log

    log = turn_log.active()
    if log is None or getattr(log, "question", None):
        return False
    log.question = dict(question)
    return True


def pending() -> Optional[Dict[str, Any]]:
    from agent_runtime import turn_log

    log = turn_log.active()
    return getattr(log, "question", None) if log is not None else None


# --- the tool ---------------------------------------------------------------------------------

DESCRIPTION = (
    "Ask the user ONE question when something the answer depends on is open and only they can "
    "settle it: a name that matches several real places, a choice between methods or parameters "
    "that give materially different results, an input they have not attached. Give 2 to 4 "
    "`options` when the choices are known (a tool's candidates, the main alternatives); the user "
    "can also answer in their own words. Asking ENDS this turn: their reply arrives as the next "
    "message, so ask before doing work that depends on the answer, not after. Do not ask about "
    "something with a conventional default, something the request or the conversation already "
    "settles, or something you can find out with a tool (a file's columns, a place's "
    "coordinates). Each question costs the user a turn.")


def make_ask_user_tools(thread_id: Optional[str]) -> List[Any]:
    """``ask_user(question, options)``. The limits are the host's: one question per turn, never
    the same question twice in a conversation, and at most ``max_questions`` in all."""
    from langchain_core.tools import StructuredTool

    def ask_user(question: str, options: Optional[List[str]] = None) -> str:
        text = " ".join(str(question or "").split())
        if not text:
            return json.dumps({"ok": False, "error": "question is empty"})
        if len(text) > MAX_QUESTION_CHARS:
            return json.dumps({"ok": False, "error": f"question is longer than "
                               f"{MAX_QUESTION_CHARS} characters; ask one short question"})
        labels = [" ".join(str(o or "").split())[:MAX_OPTION_CHARS] for o in (options or [])]
        labels = list(dict.fromkeys(o for o in labels if o))
        if len(labels) > MAX_OPTIONS:
            return json.dumps({"ok": False, "error": f"at most {MAX_OPTIONS} options; group the "
                               "rest, or let the user answer in their own words",
                               "options_given": len(labels)})
        earlier = asked(thread_id)
        if any(_norm(r.get("question")) == _norm(text) for r in earlier):
            return json.dumps({"ok": False, "error": "you already asked the user this in this "
                               "conversation. Their reply is in the conversation; use it, or "
                               "state the assumption you are making and continue."})
        if len(earlier) >= max_questions():
            return json.dumps({"ok": False, "error": f"you have asked {len(earlier)} questions "
                               "in this conversation, which is the limit. State the assumption "
                               "you are making and continue."})
        if not set_pending({"kind": TOOL, "question": text,
                            "options": [{"label": o} for o in labels]}):
            return json.dumps({"ok": False, "error": "a question is already waiting for the "
                               "user this turn, or there is no user to ask. Stop here."})
        return json.dumps({"ok": True, "asked": True,
                           "note": "The question has been sent to the user and this turn ends "
                                   "here. Their reply arrives as the next message."})

    from agent_runtime.tool_args import accept_null_defaults

    return [StructuredTool.from_function(func=accept_null_defaults(ask_user), name=TOOL,
                                         description=DESCRIPTION)]
