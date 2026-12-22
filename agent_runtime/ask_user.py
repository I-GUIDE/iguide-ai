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

**What the card shows is what the user approves, and what runs** (stage 363). A question shows a
command or code whole (``code_block``) and a path or a name as one (``code_span``), so nothing the
model wrote reads as the host's own words, and nothing on the way to the user rewrites code. Once
approved, the single loop makes the call itself (``TurnLog.approved_call``).

The earlier clarification gate (``clarify_policy``, stage 76) asks BEFORE any work, from the
request alone. This asks at the moment a tool shows the ambiguity, with that tool's candidates
as the options.
"""
from __future__ import annotations

import json
import logging
import os
import re
import unicodedata
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

ENV = "AGENT_ASK_USER"
MAX_ENV = "AGENT_ASK_USER_MAX"
TOOL = "ask_user"
APPROVAL = "approval"

MAX_OPTIONS = 4
MAX_QUESTION_CHARS = 400
MAX_OPTION_CHARS = 120
APPROVE, DECLINE = "Approve", "Decline"
#: How much code a question shows. More than this is said to be missing, never cut in silence.
SHOWN_CHARS = 20_000

_TRUE = {"1", "true", "yes", "on"}
_YES = (r"(?:approve[ds]?|yes|yep|y|ok(?:ay)?|go ahead|proceed|do it|run it|confirm(?:ed)?|sure|"
        r"please do)")
#: A plain yes, and nothing beside it but more of the same ("yes, go ahead"; "ok, thanks"). Any
#: other word may be a condition, so it is not one.
_YES_RE = re.compile(rf"^\s*{_YES}\b(?:[\s,.!]+(?:{_YES}|please|thanks|thank you)\b)*[\s,.!]*$", re.I)
#: The note the chat service puts under the user's words when the conversation has files.
_FILES_NOTE_RE = re.compile(
    r"\n\n(?:Attached|Uploaded) files are available to the agent via local file tools\.")
#: The note of a granted approval at the end of a request. Its call has been made by the time a
#: later question keeps the request, so it is not part of that.
_GRANTED_RE = re.compile(r'\n\n\(You asked the user to approve a step: "[^\n]*" They APPROVED it\b.*\Z', re.S)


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


def _visible(text: str) -> str:
    """*text* with the characters that do not show, or that reorder a line, written out."""
    return "".join(c if c in "\n\t" or unicodedata.category(c) not in ("Cc", "Cf", "Zl", "Zp")
                   else f"\\u{ord(c):04x}" for c in text)


def code_span(text: Any) -> str:
    """A path, a folder or a name in a question's sentence: as code, on one line."""
    return "`" + " ".join(_visible(str(text or "")).replace("`", "\\u0060").split()) + "`"


def code_block(code: Any, language: str = "") -> str:
    """A command or code in a question: whole, in a fenced block that nothing inside it can end.
    The user approves what they read here, and what runs is the code itself."""
    text = str(code or "")
    left = len(text) - SHOWN_CHARS
    shown = _visible(text[:SHOWN_CHARS])
    fence = "`" * max(3, 1 + max((len(run) for run in re.findall(r"`+", shown)), default=0))
    more = f"\n\n**{left:,} more characters are not shown here.**" if left > 0 else ""
    return f"{fence}{language}\n{shown}\n{fence}{more}"


def _record(thread_id: Optional[str], row: Dict[str, Any]) -> None:
    try:
        from agent_runtime.session_memory import append_session_actions

        append_session_actions(thread_id, [row])
    except Exception:  # noqa: BLE001
        logger.debug("ask_user: could not record %s", row.get("tool"), exc_info=True)


def record_question(thread_id: Optional[str], question: Dict[str, Any], original_query: str) -> None:
    """Keep what was asked, so the next turn can join the reply to the request it belongs to."""
    kind = APPROVAL if question.get("kind") == APPROVAL else TOOL
    request = _GRANTED_RE.sub("", _apart(original_query)[0])
    _record(thread_id, {"tool": kind, "question": question.get("question"),
                        "options": [o.get("label") for o in question.get("options") or []],
                        "rendered": render(question), "call_key": question.get("call_key"),
                        "call": question.get("call"),
                        "original_query": request[:4000]})


def _previous_question(thread_id: Optional[str]) -> Optional[Dict[str, Any]]:
    """The question the PREVIOUS turn ended on, or None when it ended on an answer."""
    try:
        from agent_runtime.runtime_utils import sanitize_answer_links
        from agent_runtime.session_memory import get_session_history

        history = get_session_history(thread_id)
    except Exception:  # noqa: BLE001
        return None
    said = _norm(history[-1].get("answer")) if history else ""
    # The newest that is what the turn said. A panel's button may have asked something since (it is
    # answered on the page, stage 187), so the newest of all is not always the one waiting.
    for row in reversed(_actions(thread_id)):
        if said and row.get("tool") in (TOOL, APPROVAL) and row.get("rendered") \
                and _norm(sanitize_answer_links(row["rendered"])) == said:
            return row
    return None


def waiting(thread_id: Optional[str]) -> bool:
    """Whether the previous turn ended on a question, so what the user says now may answer it."""
    from agent_runtime import clarify_policy

    return _previous_question(thread_id) is not None \
        or clarify_policy.resolved_query("", thread_id) is not None


def _apart(query: Any) -> Tuple[str, str]:
    """The user's own words, and the note about the conversation's files under them (or "")."""
    text = str(query or "")
    note = _FILES_NOTE_RE.search(text)
    return (text[:note.start()].strip(), text[note.start():]) if note else (text.strip(), "")


NO_ANSWER_RULE = (
    "If their answer does not supply what you asked for (\"I don't know\", \"whatever you "
    "think\", \"I don't have one\"), do not put a choice or an input of your own in its place "
    "as if they had given it: say what is still missing and what you can do without it.")


def resolved_query(query: str, thread_id: Optional[str], log: Any = None) -> Optional[str]:
    """The original request with the user's reply, on the turn right after a question.

    The reply is a fragment ("the one in Illinois"). The peers work from the query, so given the
    fragment alone they cannot tell what it answers (measured for the clarification gate,
    stage 76: 8 steps spent on "the place names are not available in my current context").
    Returns None when the previous turn did not end on a question.

    An approval that the reply grants is recorded here, bound to the exact call it was asked
    for: ``approved`` reads it when the call is made. In a single-loop turn *log* gets that call and
    the loop makes it. The frozen peers' model is asked to issue it again, as it was before.

    The note about the conversation's files is not part of the reply. Read as one, it made
    "Approve" no longer a plain yes, so in a conversation with a file nothing could be approved
    (stage 363). It goes once, last, because the reply may have brought the file that was asked for.
    """
    last = _previous_question(thread_id)
    if last is None:
        return None
    original = str(last.get("original_query") or "").strip()
    reply, files = _apart(query)
    if last.get("tool") == APPROVAL:
        from agent_runtime import single_loop

        granted = bool(_YES_RE.match(reply))
        _record(thread_id, {"tool": "approval_reply", "call_key": last.get("call_key"),
                            "granted": granted})
        call = last.get("call") or {}
        if granted and log is not None and single_loop.selected():
            log.approved_call = call
            outcome = ("They APPROVED it, and the call was made for you exactly as they saw it. Its "
                       "result comes next: continue the request from there.")
        elif granted:
            outcome = (f"They APPROVED it. Issue exactly this call again, with the same "
                       f"arguments, and continue: {call.get('name')}"
                       f"({json.dumps(call.get('args') or {}, ensure_ascii=True, default=str)})")
        else:
            outcome = (f"They did NOT approve it (they said: \"{reply}\"). Do not make that "
                       "call. Continue without it, or say what cannot be done without it.")
        # The question's first line: the code under it is in the call, and in the history.
        asked_for = str(last.get("question") or "").strip().split("\n")[0]
        return (f"{original}\n\n(You asked the user to approve a step: \"{asked_for}\" "
                f"{outcome}){files}")
    return (f"{original}\n\n(You asked the user: \"{last.get('question')}\" "
            f"They answered: \"{reply}\". {NO_ANSWER_RULE}){files}")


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
