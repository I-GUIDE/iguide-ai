"""The code peer's own tool-calling loop (architecture stage 94).

Phase 2 of the agent's own framework. The code peer was a ``create_agent`` graph: a LangGraph
state machine whose model step, tool step and five middleware wrappers decided, between them,
when the run ends, what the model is sent, and what a tool failure looks like. Four rules the
run depends on lived in places the loop did not own:

* **the step limit** was LangGraph's ``recursion_limit`` (60 graph steps). Reaching it raised
  ``GraphRecursionError``, which ``invoke_agent_with_payload_fallback`` turned into
  ``AgentInvocationError`` and the code node into a peer FAILURE with ``answer: ""``: every
  result the run had recorded was discarded with it;
* **the dead-end rules** (a repeated call, two steps that add nothing) were middleware that
  could only return a message from inside the model step;
* **Stop** reached the loop through a callback that LangChain's callback manager swallows
  unless the exception is a ``BaseException`` (stage 78);
* **interrupt-and-correct** (the stage 78 review) lives inside ``execute_code``, which was the
  one part that did not need the graph at all.

This module is that loop, written out: one function that calls the model, runs its tool
calls, and stops for a reason it can name. ``AGENT_CODE_LOOP=own`` selects it (the default is
``langchain``, the graph). The swap is the two executor-construction lines in
``supervisor.graph.default_code_fn``; the supervisor graph, its nodes and edges and the checkpointer are not touched.

What stays LangChain, on purpose, so the comparison measures the loop and nothing else:

* **the tools** are the same ``StructuredTool`` objects from the same factories, and
  ``accept_null_defaults`` (tool_args) keeps working: it rewrites a function's signature before
  ``StructuredTool.from_function`` infers the schema, and this loop infers nothing. A call is
  run with ``tool.invoke(tool_call, config)``, which validates the arguments against that same
  schema, fires the trace callbacks (``tool_call``, ``tool_result``, ``map_layer``) and returns
  a ``ToolMessage``;
* **the model** is whatever ``build_default_llm`` / ``build_llm`` built (the own client of
  stage 88 or ``ChatOpenAI``), called through ``bind_tools(...).invoke(...)`` with the turn's
  callbacks attached, so the stage 59 cost handler prices each call unchanged;
* **the messages** are LangChain messages, so ``extract_search_artifacts`` and
  ``extract_final_answer`` read a run exactly as they read the graph's, and the result the
  code node returns keeps its flat ``answer`` / ``tool_calls`` / ``tool_results`` shape;
* **the turn log** (``turn_log``) is still the record: the repeat memo, the progress rule and
  the brief in the system message are read from it through the same functions the middleware
  uses (``run_tool_with_memo``, ``progress_stop_text``, ``_BRIEF_HEADER``).

What the loop owns:

* **an explicit step limit**, ``AGENT_CODE_LOOP_MAX_STEPS`` model calls per run (default 30,
  the graph's 60 steps halved: a model step and a tool step were two). At the limit the run
  ENDS WITH A MESSAGE that says so and keeps every recorded result;
* **the progress rule and the repeat memo**, applied by the loop itself before each model call
  and around each tool call;
* **Stop**, checked between steps here, mid-call by the own client, and inside a code run by
  the sandbox: ``TurnCancelled`` is a ``BaseException`` nothing in this module catches;
* **what the model is sent**: the system prompt plus the turn's brief, the thread's history
  repaired (``repair_tool_call_sequence``) and trimmed to the same budget the middleware
  derives (``_derive_budget`` / ``trim_to_budget``), without rewriting the stored history;
* **tool failures**: an unknown tool and a tool exception are answered with the texts
  LangGraph's tool node uses, so the model sees what it sees today; an unparseable tool call
  (``invalid_tool_calls``) is answered with its parse error instead of being sent back as a
  call with no result;
* **the thread's history**: a process-local, bounded store keyed by the same
  ``child_thread_id(thread_id, "code")`` the graph used, so a conversation's code thread
  still accumulates across turns and is evicted at the same cap;
* **the deterministic checks at the moment the model ends** (stage 98). The supervisor checks a
  finished peer result from outside, once per turn: code handed back with no ``execute_code``
  record, a tool at a dead end, and, on the analyze peer only, a map claimed with no layer
  delivered and an embedding model named and another one run. Here the same check functions
  (imported from ``supervisor.graph``, not copied) run on the turn so far whenever a reply
  carries no tool call; a failure appends the same observation and the run CONTINUES in the same
  thread, once per check per run, inside the step limit. The session records what it handled
  (``checks_handled``) so the outside check does not challenge the same thing again.
  On this peer an outside re-run was never more expensive than a continuation: it appends the
  same observation to the same thread under the same turn-log run, so the model is sent the same
  request. What moving the checks buys is coverage: the map and model checks now guard the code
  peer, every ending is checked (including the ending of a run the outside started), and an
  unrun-code challenge no longer uses up the turn's one dead-end re-run.
  The LLM grounding audit stays outside: its value is that it does not share the answerer's
  premise. ``AGENT_CODE_LOOP_CHECKS=0`` turns the inner checks off (for before/after runs).
"""

from __future__ import annotations

import logging
import os
import re
import threading
import time
import uuid
from collections import OrderedDict
from types import SimpleNamespace
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage

from agent_runtime import conversation_log, request_errors, turn_control, turn_log

logger = logging.getLogger(__name__)

LOOP_ENV = "AGENT_CODE_LOOP"                 # own | langchain (default)
MAX_STEPS_ENV = "AGENT_CODE_LOOP_MAX_STEPS"  # model calls per run
CHECKS_ENV = "AGENT_CODE_LOOP_CHECKS"        # 0 turns the in-loop checks off (default on)
DEFAULT_MAX_STEPS = 30
EMPTY_RETRIES_ENV = "AGENT_CODE_LOOP_EMPTY_RETRIES"   # re-asks after an empty completion
DEFAULT_EMPTY_RETRIES = 2
INLINE_CHARS_ENV = "AGENT_TOOL_RESULT_INLINE_CHARS"   # a longer tool result is sent head + tail
DEFAULT_INLINE_CHARS = 16000
_HEAD_SHARE = 0.75                                     # of the inline budget; the tail gets the rest
# How the history is fitted to the context budget (stage 103).
#   trim (default): the sliding trim, and the turn's brief inside the system message, as before.
#   stable: a fixed system message, the brief as a reminder stored once per change, and
#           compaction in one-time steps, so the request prefix changes only when it must.
CONTEXT_ENV = "AGENT_CODE_LOOP_CONTEXT"
REMINDER_KEY = "iguide_reminder"
# A plugin's text before a model step (stage 140): the value is the plugin's id.
STEP_CONTEXT_KEY = "iguide_step_context"
# Plugins' notes on a tool result (stage 144): kept beside the result on its message, joined to it
# only in the request, so the history, the log and the checks read the tool's own text.
RESULT_NOTES_KEY = "iguide_result_notes"
RESULT_NOTE_HEADER = "\n\n[Note from the {plugin} plugin, not part of the tool's result]\n"
RESULT_NOTE_MAX_CHARS = 1000
STEP_CONTEXT_MAX_CHARS = 2000            # one plugin's text, at most
STEP_CONTEXT_HEADER = "[Context from the {plugin} plugin, for this step]\n"
DIGEST_KEY = "iguide_compacted"
REMINDER_HEADER = ("[Context for this run. It replaces any earlier context note in this "
                   "conversation.]")
DIGEST_HEADER = ("[Earlier turns of this conversation, compacted to keep within the context "
                 "budget. The full record is kept; a file named here can still be used by its "
                 "file_id.]")
PRUNE_OVER_CHARS = 8192        # an older tool result longer than this is pruned at compaction...
PRUNE_HEAD, PRUNE_TAIL = 4096, 1024   # ...to its start and end (DeepSeek Harness's numbers)
COMPACT_TARGET = 0.6           # after a compaction the view fits in this share of the budget

# The checks run where the model ends, and what each one is called in ``checks_handled``.
CHECK_CODE_NOT_RUN = "code_not_run"
CHECK_DEAD_END = "tool_dead_end"
CHECK_MAP_CLAIM = "map_not_delivered"
CHECK_MODEL_MISMATCH = "model_mismatch"
CHECK_UNKEPT_PROMISE = "promise_without_action"
CHECK_TOOL_MARKUP = "tool_call_as_text"
TOOL_MARKUP_OBSERVATION = (
    "Your reply contains a tool call written as text ({names}). Text is not a call: nothing ran, "
    "and the user would see the markup. {about}")
TOOL_MARKUP_UNBOUND = (
    "No tool named {missing} is in your tool list this turn; the user may have switched it off "
    "under Tools > Installed > Built-in tools. Answer from what you already know, or say plainly "
    "that the tool is not available.")
TOOL_MARKUP_BOUND = "Make the call through the tool interface, or answer without it."

# A reply that ends by announcing a step ("Let me geocode both places first.") in a turn that has
# made no tool call (stage 201). A reply with no tool call ends the turn, so the step never
# happens. Read on the last sentence only, and not for the phrases that close an answer ("let me
# know") or introduce one ("let me explain").
_PROMISE_RE = re.compile(
    r"^(?:(?:ok(?:ay)?|sure|alright|all right|great|right|now|next|first|then|so)[,!.]?\s+)*"
    r"(?:let me|let's|let us|i'll|i will|i'm going to|i am going to|i shall)\s+"
    r"(?:(?:now|first|then|next|quickly|also|go ahead and|start by|begin by)\s+)*"
    r"(?!(?:know|explain|be|clarify|summari[sz]e|note|say|add|put|answer|repeat|recap|"
    r"emphasi[sz]e|mention|need|wait|leave|stop|end)\b)[a-z]+",
    re.I)
_SENTENCE_END_RE = re.compile(r"(?<=[.!?:])\s+")
UNKEPT_PROMISE_OBSERVATION = (
    "Your reply announces a step (\"{promise}\") but makes no tool call. A reply without a tool "
    "call ends the turn: the user receives this text and nothing after it. Either make the call "
    "now, or answer from what you already know. If the tool you would need is not in your tool "
    "list, say plainly that it is not available this turn; the user may have switched it off "
    "under Tools > Installed > Built-in tools.")


def unkept_promise(answer: str) -> Optional[str]:
    """The announcing sentence a reply ends on, or None."""
    sentences = [x.strip() for x in _SENTENCE_END_RE.split(str(answer or "").strip()) if x.strip()]
    if not sentences:
        return None
    last = sentences[-1].lstrip("*_#> ").strip()
    return last if _PROMISE_RE.match(last) else None

# LangGraph's tool node's own words (langgraph.prebuilt.tool_node), so a failure reads the same
# to the model under either loop.
INVALID_TOOL_NAME_TEXT = "Error: {requested_tool} is not a valid tool, try one of [{available_tools}]."
TOOL_ERROR_TEXT = "Error: {error}\n Please fix your mistakes."
# A tool call left without a result (Stop or a crash between calls). Worded after DeepSeek
# Harness's repair (core/session/src/repair.ts): what to do next depends on whether the call may
# already have had its effect, and only the record can say whether it started.
OUTCOME_UNKNOWN_TEXT = ("Error: this tool call was interrupted after it started, and its outcome "
                        "is unknown: it may or may not have completed. Retry it only if it is "
                        "read-only or safe to repeat; if it may have written files or started "
                        "work, first check what exists now (list_conversation_files, "
                        "inspect_vector) before running it again.")
NOT_STARTED_TEXT = ("Error: this tool call was interrupted before it started, so it had no "
                    "effect. Retry it if it is still needed.")
TRUNCATED_NOTE = ("\n\n[... {omitted:,} characters of this result are not shown here; the start "
                  "and the end are. The full result is saved as {filename} (file_id {file_id}). "
                  "Read it with read_text_file(path=\"{file_id}\", max_chars=...), or open it in "
                  "execute_code by its file_id to search or parse it. ...]\n\n")

_LOGGED: List[bool] = []


def loop_choice() -> str:
    """``own`` or ``langchain``: which loop runs the code peer."""
    value = (os.getenv(LOOP_ENV) or "").strip().lower()
    return "own" if value == "own" else "langchain"


def selected() -> bool:
    return loop_choice() == "own"


def max_steps() -> int:
    raw = (os.getenv(MAX_STEPS_ENV) or "").strip()
    try:
        return max(1, int(raw)) if raw else DEFAULT_MAX_STEPS
    except ValueError:
        logger.warning("%s=%r is not a number; using %d", MAX_STEPS_ENV, raw, DEFAULT_MAX_STEPS)
        return DEFAULT_MAX_STEPS


def empty_retries() -> int:
    try:
        return max(0, min(5, int(os.getenv(EMPTY_RETRIES_ENV) or DEFAULT_EMPTY_RETRIES)))
    except ValueError:
        return DEFAULT_EMPTY_RETRIES


def inline_chars() -> int:
    """Longest tool result sent whole; 0 or negative sends every result whole."""
    try:
        return int(os.getenv(INLINE_CHARS_ENV) or DEFAULT_INLINE_CHARS)
    except ValueError:
        return DEFAULT_INLINE_CHARS


def is_empty_completion(ai: Any) -> bool:
    """A reply that ENDED (finish ``stop``) with no text and no tool call.

    It is a failed request, not the model's answer: retried, the same request usually answers.
    DeepSeek Harness maps it to a retryable EMPTY_RESPONSE in both of its adapters for the same
    reason. Before this, the loop read it as the model ending and the run returned
    ``answer: ""``. A ``length`` finish is not this: resending the same request would hit the same
    ceiling, so it is left to end the run as before.
    """
    if getattr(ai, "tool_calls", None) or getattr(ai, "invalid_tool_calls", None):
        return False
    content = getattr(ai, "content", "")
    if isinstance(content, list):
        content = "".join(str(b.get("text", "")) if isinstance(b, dict) else str(b) for b in content)
    if str(content or "").strip():
        return False
    finish = (getattr(ai, "response_metadata", None) or {}).get("finish_reason")
    return finish in (None, "stop")


def fill_unanswered_tool_calls(messages: List[BaseMessage], *, issued: Optional[set] = None,
                               started: Optional[set] = None) -> List[BaseMessage]:
    """*messages* with a result for every tool call that has none.

    ``repair_tool_call_sequence`` drops an assistant message if ANY of its calls lacks a result,
    and then drops its siblings' results as orphans, so after a Stop between two calls the next
    request forgot the calls that DID run (an ``embed_zones`` over 1,140 tiles, an
    ``execute_code`` that wrote files) and the model could run them again. Here each missing
    result is supplied instead, right after the assistant message's own results, so call and
    result stay adjacent. "Not started" only for a call this session ISSUED and never dispatched
    (Stop between the model's reply and the call); for anything else, a call that started, or one
    from an earlier turn that left no record here, "outcome unknown", the safe reading. Returns a
    new list; the stored history is not touched.
    """
    answered = {getattr(m, "tool_call_id", None) for m in messages if isinstance(m, ToolMessage)}
    out: List[BaseMessage] = []
    pending: List[ToolMessage] = []
    for msg in messages:
        if pending and not isinstance(msg, ToolMessage):
            out.extend(pending)
            pending = []
        out.append(msg)
        if isinstance(msg, AIMessage):
            for call in getattr(msg, "tool_calls", None) or []:
                cid = call.get("id")
                if cid and cid not in answered:
                    text = (NOT_STARTED_TEXT if cid in (issued or ()) and cid not in (started or ())
                            else OUTCOME_UNKNOWN_TEXT)
                    pending.append(ToolMessage(content=text, tool_call_id=cid,
                                               name=call.get("name") or "", status="error"))
    out.extend(pending)
    return out


def stable_context() -> bool:
    return (os.getenv(CONTEXT_ENV) or "trim").strip().lower() == "stable"


class Compaction:
    """One thread's compaction: what is sent instead of the record, changed only at a compaction.

    ``replaced`` maps a message id to the content sent in its place (a pruned tool result);
    ``elided`` lists the ids folded into ``digest``, which is sent once, where the first of them
    stood. The stored history is never rewritten.
    """

    def __init__(self) -> None:
        self.replaced: Dict[str, str] = {}
        self.elided: List[str] = []
        self.digest = ""
        self.events = 0


class _CompactionStore:
    def __init__(self, max_threads: int = 500) -> None:
        self._items: "OrderedDict[str, Compaction]" = OrderedDict()
        self._lock = threading.Lock()
        self.max_threads = max_threads

    def get(self, key: Optional[str]) -> Compaction:
        if not key:
            return Compaction()
        with self._lock:
            item = self._items.get(key)
            if item is None:
                item = self._items[key] = Compaction()
            self._items.move_to_end(key)
            while len(self._items) > self.max_threads:
                self._items.popitem(last=False)
        # The conversation's log may hold a later compaction than this process does: after a
        # restart, or when another worker served the turn that compacted (conversation_log).
        logged = conversation_log.stream_compaction(key)
        if logged and logged["events"] > item.events:
            item.replaced = dict(logged["replaced"])
            item.elided = list(logged["elided"])
            item.digest = logged["digest"]
            item.events = logged["events"]
        return item

    def save(self, key: Optional[str]) -> None:
        """Record the thread's compaction as it now stands, so the next process sends the same
        view. Called once per compaction, never per request."""
        if not key:
            return
        with self._lock:
            item = self._items.get(key)
        if item is not None:
            conversation_log.save_compaction(key, replaced=item.replaced, elided=item.elided,
                                             digest=item.digest, events=item.events)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()

    def forget(self, key: str) -> None:
        """Start a thread uncompacted, in this process (a rewind cut it, stage 183)."""
        with self._lock:
            self._items.pop(key, None)


COMPACTIONS = _CompactionStore()


class _SpillStore:
    """Which long tool results were already saved, per THREAD, bounded.

    Per thread, not per session: the loop opens a new session every turn, and a result saved again
    gets a new file_id, so the pointer text changed each turn and broke the prompt cache at the
    first long result. Measured (stage 103, multi-turn, no compaction): the first call of turns
    2-6 fell from 75% to 52% cached as the conversation grew.
    """

    def __init__(self, max_items: int = 5000) -> None:
        self._items: "OrderedDict[tuple, Dict[str, str]]" = OrderedDict()
        self._lock = threading.Lock()
        self.max_items = max_items

    def get(self, key: tuple) -> Optional[Dict[str, str]]:
        with self._lock:
            return self._items.get(key)

    def put(self, key: tuple, value: Dict[str, str]) -> None:
        with self._lock:
            self._items[key] = value
            while len(self._items) > self.max_items:
                self._items.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()


SPILLS = _SpillStore()


def _text(content: Any) -> str:
    if isinstance(content, list):
        return "".join(str(b.get("text", "")) if isinstance(b, dict) else str(b) for b in content)
    return str(content or "")


def _is_marked(msg: Any, key: str) -> bool:
    return bool((getattr(msg, "additional_kwargs", None) or {}).get(key))


def _turn_segments(messages: List[BaseMessage]) -> List[List[BaseMessage]]:
    """Whole turns, oldest first: a turn starts at a user message that follows the model or a
    tool, so a reminder and its question stay together and no tool call is split from its
    result."""
    segments: List[List[BaseMessage]] = []
    for msg in messages:
        # A plugin's step context (stage 140) arrives mid-turn, after a tool's result: it belongs
        # to the turn it was added in, not the start of another.
        starts = (isinstance(msg, HumanMessage) and not _is_marked(msg, STEP_CONTEXT_KEY)
                  and (not segments or not isinstance(segments[-1][-1], HumanMessage)))
        if starts or not segments:
            segments.append([msg])
        else:
            segments[-1].append(msg)
    return segments


def _digest_lines(segment: List[BaseMessage]) -> List[str]:
    """One compacted turn, deterministically: what was asked, what ran (with the files it made),
    what was answered. No model call: it costs nothing and reads the same on every request."""
    asked = next((_text(m.content) for m in segment
                  if isinstance(m, HumanMessage) and not _is_marked(m, REMINDER_KEY)
                  and not _is_marked(m, DIGEST_KEY) and not _is_marked(m, STEP_CONTEXT_KEY)), "")
    lines = [f"- Asked: {asked.strip()[:300]!r}"] if asked else []
    ran = []
    results = {getattr(m, "tool_call_id", None): m for m in segment if isinstance(m, ToolMessage)}
    for m in segment:
        for call in (getattr(m, "tool_calls", None) or []) if isinstance(m, AIMessage) else []:
            args = ", ".join(f"{k}={str(v)[:40]!r}" for k, v in list((call.get("args") or {}).items())[:3])
            made = ""
            res = results.get(call.get("id"))
            if res is not None:
                body = _text(res.content)
                ids = re.findall(r'"file_id":\s*"(file_[0-9a-f]{12})"', body)
                names = re.findall(r'"filename":\s*"([^"]{1,80})"', body)
                if ids:
                    made = " -> " + ", ".join(f"{i}" + (f" ({n})" if n else "")
                                              for i, n in zip(ids[:3], (names + [""] * 3)[:3]))
                elif '"ok": false' in body:
                    made = " -> failed"
            ran.append(f"{call.get('name')}({args}){made}")
    if ran:
        lines.append("  Ran: " + "; ".join(ran[:12]) + (" ..." if len(ran) > 12 else ""))
    answer = next((_text(m.content) for m in reversed(segment)
                   if isinstance(m, AIMessage) and _text(m.content).strip()), "")
    if answer:
        lines.append(f"  Answered: {answer.strip()[:600]!r}")
    return lines


def checks_enabled() -> bool:
    return (os.getenv(CHECKS_ENV) or "").strip().lower() not in ("0", "false", "no", "off")


def step_limit_text(limit: int) -> str:
    """What a run ended by the step limit returns as its answer."""
    return (f"[Stopped: this run reached its limit of {limit} model calls without a final "
            "answer. The results recorded above are what it produced.]")


# --- the thread store -------------------------------------------------------------------------
class ThreadStore:
    """Each code thread's messages, least-recently-used threads evicted past a cap
    (``AGENT_CHECKPOINT_MAX_THREADS``, default 500).

    Process-local by default, the same contract as ``BoundedInMemorySaver``: multi-turn
    continuity then needs sticky sessions across workers, and a restart ends every thread.

    With ``AGENT_CONVERSATION_LOG=1`` the conversation's log is the record (stage 135): ``put``
    appends what the run added, and ``get`` returns the log's history, so a thread continues
    after a restart, after eviction, and on a worker that never served it. Memory is then only
    what is used when the log cannot be read, and holds few threads (``KEPT_IN_MEMORY``).
    """

    def __init__(self, max_threads: Optional[int] = None) -> None:
        if max_threads is None:
            try:
                max_threads = max(1, int(os.getenv("AGENT_CHECKPOINT_MAX_THREADS", "500")))
            except (TypeError, ValueError):
                max_threads = 500
        self.max_threads = max_threads
        self._threads: "OrderedDict[str, List[BaseMessage]]" = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: str) -> List[BaseMessage]:
        with self._lock:
            messages = self._threads.get(key)
            if messages is not None:
                self._threads.move_to_end(key)
            held = list(messages or [])
        logged = conversation_log.stream_messages(key)
        if logged is None:
            return held
        # Memory wins only when it is the log plus more: a run whose write to the log failed.
        ids = lambda ms: [getattr(m, "id", None) for m in ms]  # noqa: E731
        if len(held) > len(logged) and ids(held)[:len(logged)] == ids(logged):
            return held
        return logged

    def put(self, key: str, messages: Sequence[BaseMessage]) -> None:
        most = conversation_log.KEPT_IN_MEMORY if conversation_log.enabled() else self.max_threads
        with self._lock:
            self._threads[key] = list(messages)
            self._threads.move_to_end(key)
            while len(self._threads) > min(most, self.max_threads):
                self._threads.popitem(last=False)
        conversation_log.save_messages(key, messages)

    def clear(self) -> None:
        with self._lock:
            self._threads.clear()

    # -- rewinding (stage 183) -----------------------------------------------------------------
    def keys_of(self, conversation: str) -> List[str]:
        """The loop threads this process holds for a conversation (``<conversation>::<label>``)."""
        with self._lock:
            return self._keys_of(conversation)

    def _keys_of(self, conversation: str) -> List[str]:
        prefix = f"{conversation}{conversation_log.SEPARATOR}"
        return [k for k in self._threads if k.startswith(prefix)]

    def lengths(self, conversation: str) -> Dict[str, int]:
        """Each held thread's length, by its label: what a turn's mark records."""
        with self._lock:
            return {conversation_log.split(k)[1]: len(self._threads[k])
                    for k in self._keys_of(conversation)}

    def cut(self, conversation: str, lengths: Mapping[str, int]) -> None:
        """Cut each held thread back to the length a mark recorded (0 for one begun after it),
        and start it uncompacted. Memory only: the log is cut by its own ``rewind`` event."""
        for key in self.keys_of(conversation):
            keep = int(lengths.get(conversation_log.split(key)[1], 0))
            with self._lock:
                if key in self._threads:
                    del self._threads[key][keep:]
            COMPACTIONS.forget(key)

    def forget(self, conversation: str) -> None:
        """Drop this process's copy of a conversation's threads; its log is the record."""
        for key in self.keys_of(conversation):
            with self._lock:
                self._threads.pop(key, None)
            COMPACTIONS.forget(key)


THREADS = ThreadStore()


def _with_id(message: BaseMessage) -> BaseMessage:
    if getattr(message, "id", None) is None:
        message.id = str(uuid.uuid4())
    return message


# --- the session --------------------------------------------------------------------------------
class OwnPeerSession:
    """One code thread for the duration of one turn, with ``PeerSession``'s face: ``run()``
    returns what THAT invocation produced, ``turn_artifacts`` accumulates the turn."""

    def __init__(self, llm: Any, tools: Sequence[Any], system_prompt: str,
                 thread_key: Optional[str], agent_name: Optional[str] = "code_agent", *,
                 task: Optional[str] = None, map_on_screen: bool = False,
                 trimmed_schemas: bool = False, step_limit: Optional[int] = None,
                 step_context: Optional[Any] = None,
                 request_errors: Optional[Any] = None) -> None:
        self.llm = llm
        # The turn as plugins see it, when this session asks them for step context (stage 140)
        # and about a failed model request (stage 142). Only the single loop passes one: the
        # peers are frozen, and a subagent is not asked.
        self.step_context_turn = step_context
        # A turn asked about failed model requests only, never for step context (stage 217):
        # admin mode's engine, where one provider blip cost a whole run.
        self.request_error_turn = request_errors
        # A tighter cap than AGENT_CODE_MAX_STEPS for this session alone: a subagent's budget
        # (agent_runtime/subagents.py). None keeps the deployment's.
        self.step_limit = step_limit
        # create_agent(name=...) puts the agent's name on every reply it stores, and the name is
        # SENT on each later request ("name": "code_agent" on the assistant message). The loop
        # does the same, so both loops send the model byte-identical requests (stage 94; held by
        # a test, and what record-and-replay depends on).
        self.agent_name = agent_name
        self.tools: List[Any] = list(tools)
        self.system_prompt = system_prompt
        self.thread_key = thread_key
        # The "<session>::<peer>" label the per-call instrumentation files a session under when it
        # has no thread (admin mode's engine, stage 173.1), else its calls read "supervisor".
        self.instrument_thread: Optional[str] = None
        # Shown each message the loop adds (a reply, a tool's result, a check's observation), as
        # it is added: admin mode's live timeline (stage 174). Never sees the request and cannot
        # change the message; an observer that raises is logged and ignored.
        self.observer: Optional[Callable[[BaseMessage], None]] = None
        self._by_name: Dict[str, Any] = {str(getattr(t, "name", "")): t for t in self.tools}
        # What the MODEL is shown. The loop runs calls through self.tools either way, so each
        # call is still validated by its tool's own schema; trimming only shortens the request
        # (agent_runtime/tool_schema.py: about 4,000 tokens a call on the full tool list).
        if self.tools and trimmed_schemas:
            from agent_runtime.tool_schema import trimmed_tool_payload

            self._bound = llm.bind_tools(trimmed_tool_payload(self.tools))
        else:
            self._bound = llm.bind_tools(self.tools) if self.tools else llm
        self.turn_artifacts: Dict[str, List[Dict[str, Any]]] = {"tool_calls": [], "tool_results": []}
        self.steps = 0          # model calls made by this session's runs
        self.empty_retries = 0  # re-asks after an empty completion
        self.recoveries = 0     # failed model requests sent again on a plugin's answer (stage 142)
        # A lower message budget than the derived one, set when a plugin answered a provider's
        # "too long" with ``compact``. Kept for the rest of this session.
        self.budget_cap: Optional[int] = None
        self._issued: set = set()       # tool call ids the model issued in this session
        self._dispatched: set = set()   # ...and those the loop actually started
        # File ids of the long results this session saved and pointed the model at (_clip). A
        # call that only reads one back looked something up; it computed nothing (stage 164).
        self.saved_results: set = set()
        # For the in-loop checks. ``task`` is what the user asked (the model check reads the
        # model named THERE, not in the evidence appended to the peer's query); without it the
        # run's own query is read. ``map_on_screen``: a layer from an earlier turn is still on
        # the user's map, so "on the map" can be true with no layer added this turn.
        self.task = task
        self.map_on_screen = bool(map_on_screen)
        # Which checks failed in the loop and were answered there, this turn. The supervisor's
        # outside checks read it so the same failure is not challenged twice.
        self.checks_handled: set = set()
        # Checks the session's owner adds, ``(name, check)``: ``check(answer)`` returns an
        # observation, or None when the ending reply passes. Run first, before the supervisor's,
        # and whatever the turn's validation setting, because the owner asked for them; each
        # once a run, like the others. Admin mode's engine uses one for the gate's rules that
        # need no test run (stage 188). A check that raises is skipped.
        self.own_checks: List[tuple] = []

    # -- the public face ------------------------------------------------------------------
    def run(self, query: str, *, chat_history: Optional[List[Any]] = None,
            first_call: Optional[Dict[str, Any]] = None) -> Any:
        """One run on *query*. ``first_call`` is a call the user has just approved: it is made as it
        was approved, before the model is asked anything (stage 363). A model asked to repeat it can
        change a character of it, and then the user is asked again, or leave it out."""
        from agent_runtime.executor_factory import PeerRun
        from agent_runtime.runtime_utils import extract_final_answer, extract_search_artifacts

        history = THREADS.get(self.thread_key) if self.thread_key else []
        start = len(history)
        self._run_ids = set()
        if stable_context():
            # The brief rides in the history, stored once per change, so the system message
            # stays the same on every request of the thread (dsh's runtime-context reminder).
            from agent_runtime.executor_factory import _BRIEF_HEADER

            brief = turn_log.active_brief()
            if brief:
                note = REMINDER_HEADER + _BRIEF_HEADER + brief
                last = next((m for m in reversed(history) if _is_marked(m, REMINDER_KEY)), None)
                if last is None or _text(last.content) != note:
                    history.append(_with_id(HumanMessage(content=note,
                                                         additional_kwargs={REMINDER_KEY: True})))
        history.append(_with_id(HumanMessage(content=query)))
        self._run_ids = {getattr(m, "id", None) for m in history[start:]}
        try:
            if first_call:
                self._make(history, first_call)
            self._loop(history, start)
        finally:
            # What ran is kept even when the run ends by Stop or a model failure: the next turn
            # of this thread continues from a repaired history, as the graph's did.
            if self.thread_key:
                THREADS.put(self.thread_key, history)
        scoped = {"messages": history[start:]}
        artifacts = extract_search_artifacts(scoped)
        for key in ("tool_calls", "tool_results"):
            self.turn_artifacts[key].extend(artifacts.get(key) or [])
        return PeerRun(resp={"messages": list(history)}, artifacts=artifacts,
                       answer=extract_final_answer(scoped) or "")

    def _make(self, history: List[BaseMessage], call: Dict[str, Any]) -> None:
        """A call that the host makes, kept in the history as one of the model's."""
        from agent_runtime.streaming_trace import attach_streaming_callbacks

        call = {"name": call.get("name"), "args": call.get("args") or {}, "type": "tool_call",
                "id": f"call_{uuid.uuid4().hex[:24]}"}
        self._issued.add(call["id"])
        for make in (lambda: AIMessage(content="", tool_calls=[call], name=self.agent_name),
                     lambda: self._run_call(call, attach_streaming_callbacks({}))):
            history.append(_with_id(make()))
            self._observe(history[-1])

    # -- the loop -------------------------------------------------------------------------
    def _loop(self, history: List[BaseMessage], start: int = 0) -> None:
        from agent_runtime.executor_factory import finish_instrumentation, progress_stop_text
        from agent_runtime.streaming_trace import attach_streaming_callbacks

        log, run = turn_log.active(), turn_log.active_run()
        # A session's own limit is its limit; the process default applies only without one. Capped
        # by the default, admin mode's 60 steps were 30, and stage 201's replay ran out mid-edit.
        limit = self.step_limit or max_steps()
        fired: set = set()      # checks that already continued THIS run: each gets one
        for step in range(1, limit + 1):
            turn_control.raise_if_cancelled()
            if log is not None and getattr(log, "question", None):
                # A question is waiting for the user: the run ends on it, with no further model
                # call and no end-of-turn check (agent_runtime/ask_user.py).
                from agent_runtime import ask_user

                history.append(_with_id(AIMessage(content=ask_user.render(log.question))))
                return
            if log is not None:
                try:
                    log.close_step(run)
                    if log.exhausted(run):
                        # The owner's own check is asked first, once (stage 310): the progress
                        # rule ended admin runs before their end-of-run check could say the change
                        # lacked its test and its entry, and the gate refused them a grade later.
                        owed = self._own_check(history, start, fired) if step < limit else None
                        if owed is None:
                            logger.warning("code loop run %s ended: %d consecutive steps added "
                                           "nothing", run, turn_log.PROGRESS_LIMIT)
                            history.append(_with_id(AIMessage(content=progress_stop_text())))
                            return
                        fired.add(owed[0])
                        self.checks_handled.add(owed[0])
                        log.forgive(run)
                        history.append(_with_id(HumanMessage(content=owed[1])))
                        self._observe(history[-1])
                except Exception:  # noqa: BLE001 - progress accounting must never cost the call
                    pass
            self._add_step_context(history, start, step)
            system = self._system_message()
            messages = self._request_messages(system, history)
            config = attach_streaming_callbacks({})
            self.steps += 1
            logger.info("code loop: step %d/%d, %d message(s), %d tool(s) bound",
                        step, limit, len(messages), len(self.tools))
            recoveries = 0
            while True:
                record = self._instrumentation(system, messages)
                try:
                    reply = self._ask(system, messages, config, step)
                    break
                except Exception as exc:
                    finish_instrumentation(record, error=exc)
                    action = self._recovery(exc, messages, recoveries)
                    if action is None:
                        raise
                    recoveries += 1
                    self.recoveries += 1
                    self.steps += 1
                    turn_control.raise_if_cancelled()
                    if action == request_errors.RETRY:
                        time.sleep(request_errors.RETRY_PAUSE_S)
                        turn_control.raise_if_cancelled()
                    else:
                        from agent_runtime.executor_factory import payload_cost

                        smaller = self._request_messages(system, history)
                        if payload_cost(smaller) >= payload_cost(messages):
                            logger.warning("code loop: compaction left the request no smaller; "
                                           "the failure stands")
                            raise
                        messages = smaller
            ai = reply if isinstance(reply, AIMessage) else AIMessage(content=str(reply))
            if self.agent_name and not ai.name:
                ai.name = self.agent_name
            finish_instrumentation(record, ai)
            history.append(_with_id(ai))
            self._observe(ai)
            calls = list(getattr(ai, "tool_calls", None) or [])
            self._issued.update(c.get("id") for c in calls if c.get("id"))
            invalid = list(getattr(ai, "invalid_tool_calls", None) or [])
            if not calls and not invalid:
                # The model is ending. Run the supervisor's checks on the turn so far; a failure
                # becomes one more step of this run. Only with a step left to spend, so the limit
                # stays the limit: with none, the run ends here and the outside check applies as
                # it always did.
                failed = self._final_check(history, start, fired) if step < limit else None
                if failed is None:
                    return
                fired.add(failed[0])
                self.checks_handled.add(failed[0])
                history.append(_with_id(HumanMessage(content=failed[1])))
                self._observe(history[-1])
                continue
            for bad in invalid:
                history.append(_with_id(ToolMessage(
                    content=TOOL_ERROR_TEXT.format(error=bad.get("error") or "invalid tool call"),
                    tool_call_id=bad.get("id") or str(uuid.uuid4()),
                    name=bad.get("name") or "", status="error")))
            for call in calls:
                history.append(_with_id(self._run_call(call, config)))
                self._observe(history[-1])
        logger.warning("code loop run %s ended at its step limit (%d model calls)", run, limit)
        history.append(_with_id(AIMessage(content=step_limit_text(limit))))

    def _observe(self, message: BaseMessage) -> None:
        if self.observer is None:
            return
        try:
            self.observer(message)
        except Exception:  # noqa: BLE001 - watching a run must never cost it
            logger.warning("code loop: the observer failed", exc_info=True)

    def _ask(self, system: SystemMessage, messages: List[BaseMessage], config: Any,
             step: int) -> Any:
        """One model request. An empty completion is re-asked with the same request, nothing
        appended, up to empty_retries() times; each re-ask is a model call, counted in
        self.steps."""
        reply = self._bound.invoke([system, *messages], config=config)
        for attempt in range(empty_retries()):
            candidate = reply if isinstance(reply, AIMessage) else AIMessage(content=str(reply))
            if not is_empty_completion(candidate):
                break
            logger.warning("code loop: empty completion on step %d; re-asking (%d/%d)",
                           step, attempt + 1, empty_retries())
            self.empty_retries += 1
            self.steps += 1
            turn_control.raise_if_cancelled()
            reply = self._bound.invoke([system, *messages], config=config)
        return reply

    def _recovery(self, exc: BaseException, messages: List[BaseMessage],
                  attempt: int) -> Optional[str]:
        """What to do about a failed model request (stage 142): ``retry`` or ``compact``, or None
        to let the failure end the turn as it did before.

        Asked only of the single loop's session, never about a fatal failure, and at most
        ``MAX_RECOVERIES`` times for one request. ``compact`` lowers this session's budget to fit
        the failure and is refused when the request could not get smaller: sending the same
        thing again would fail the same way. Never raises."""
        turn = self.step_context_turn or self.request_error_turn
        if turn is None or attempt >= request_errors.MAX_RECOVERIES or request_errors.fatal(exc):
            return None
        try:
            from agent_runtime import plugins

            registry = plugins.registry()
            if not registry.has_request_error():
                return None
            error = request_errors.describe(exc)
            turn.handles["attempt"] = attempt
            answer = registry.request_error(error, turn)
            if answer is None or answer[0] == request_errors.FAIL:
                return None
            action, plugin_id = answer
            if action == request_errors.COMPACT:
                from agent_runtime import executor_factory as ef

                sent = ef.payload_cost(messages)
                cap = request_errors.compacted_budget(error, sent)
                if self.budget_cap is not None and cap >= self.budget_cap:
                    cap = int(self.budget_cap * request_errors.COMPACT_BLIND)
                if cap >= sent:
                    logger.warning("code loop: %s asked to compact, but the request cannot get "
                                   "smaller than it was; the failure stands", plugin_id)
                    return None
                self.budget_cap = cap
            logger.warning("code loop: model request failed (%s %s); %s answered %s (%d of %d)%s",
                           error["type"], error["status"] or "", plugin_id, action, attempt + 1,
                           request_errors.MAX_RECOVERIES,
                           f"; budget now {self.budget_cap}" if action == request_errors.COMPACT else "")
            return action
        except Exception:  # noqa: BLE001 - deciding must never replace the original failure
            logger.exception("code loop: on_request_error could not be decided")
            return None

    def _budget(self, request: Any) -> int:
        """The message budget for a request: the derived one, or less once a compaction was
        asked for after a provider refused a request as too long (stage 142)."""
        from agent_runtime import executor_factory as ef

        budget = ef._derive_budget(request)
        return min(budget, self.budget_cap) if self.budget_cap is not None else budget

    def _add_step_context(self, history: List[BaseMessage], start: int, step: int) -> None:
        """What plugins add before this step (stage 140), appended to the history as marked
        messages, so the record and the conversation log hold exactly what the model was sent.

        A plugin's text goes in only when it differs from the last text that plugin added in this
        thread: an unchanged note is not repeated every step, and the request's prefix does not
        move. Never raises: a note that cannot be added is left out."""
        turn = self.step_context_turn
        if turn is None:
            return
        try:
            from agent_runtime import plugins

            registry = plugins.registry()
            if not registry.has_step_context():
                return
            calls, results = [], {}
            for m in history[start:]:
                if isinstance(m, ToolMessage):
                    results[m.tool_call_id] = getattr(m, "status", None) != "error"
            for m in history[start:]:
                for c in (getattr(m, "tool_calls", None) or []) if isinstance(m, AIMessage) else []:
                    calls.append({"name": c.get("name"), "args": c.get("args") or {},
                                  "ok": results.get(c.get("id"))})
            turn.handles["step"] = step
            turn.handles["calls"] = calls
            for plugin_id, text in registry.step_context(turn):
                text = text.strip()[:STEP_CONTEXT_MAX_CHARS]
                last = next((m for m in reversed(history)
                             if (getattr(m, "additional_kwargs", None) or {}).get(STEP_CONTEXT_KEY) == plugin_id), None)
                content = STEP_CONTEXT_HEADER.format(plugin=plugin_id) + text
                if last is not None and _text(last.content) == content:
                    continue
                history.append(_with_id(HumanMessage(content=content,
                                                     additional_kwargs={STEP_CONTEXT_KEY: plugin_id})))
        except Exception:  # noqa: BLE001 - a plugin's note must never cost the step
            logger.exception("code loop: step context could not be added")

    def _own_check(self, history: List[BaseMessage], start: int,
                   fired: set) -> Optional[tuple]:
        """``(check, observation)`` for the first of the owner's checks that has not continued
        this run and fails now, or None. Asked when the run is ending, by the model's choice or by
        the progress rule."""
        if not self.own_checks:
            return None
        answer_now = ""
        try:
            from agent_runtime.runtime_utils import extract_final_answer

            answer_now = extract_final_answer({"messages": history[start:]}) or ""
        except Exception:  # noqa: BLE001
            pass
        for name, check in self.own_checks:
            if name in fired:
                continue
            try:
                observation = check(answer_now)
            except Exception:  # noqa: BLE001 - a check must never cost the answer
                logger.warning("code loop: own check %s skipped", name, exc_info=True)
                continue
            if observation:
                logger.info("code loop run %s: %s check failed; continuing the run",
                            turn_log.active_run(), name)
                return name, str(observation)
        return None

    def _final_check(self, history: List[BaseMessage], start: int,
                     fired: set) -> Optional[tuple]:
        """``(check, observation)`` for the first supervisor check the ending reply fails, or None.

        In the outside order: code handed back unrun, a tool at a dead end, a map claimed and not
        delivered, a named embedding model that did not run.

        The predicates and the observation texts are ``supervisor.graph``'s own, imported, so the
        inner check and the outside one cannot drift apart. Each reads the TURN so far (earlier
        runs of this session plus this one), the same record the outside check reads after a
        retry. The gates are the outside checks' gates: the code check needs ``execute_code``
        bound; the map and model checks are skipped for a peer that asked for another capability
        (it is stopping legitimately), and the map check for a chat-only client (no map) and for
        a peer that cannot deliver a layer (nothing to tell it to call).
        """
        owed = self._own_check(history, start, fired)
        if owed is not None:
            return owed
        if not checks_enabled():
            return None
        from agent_runtime.client_profile import has_map
        from agent_runtime.runtime_utils import extract_final_answer, extract_search_artifacts
        from agent_runtime.streaming_trace import emit_trace_event
        from agent_runtime.supervisor import graph as g

        scoped = {"messages": history[start:]}
        answer = extract_final_answer(scoped) or ""
        now = extract_search_artifacts(scoped)
        turn = {key: list(self.turn_artifacts[key]) + list(now.get(key) or [])
                for key in ("tool_calls", "tool_results")}
        blocked = g._called_tool(turn, "request_capability")
        names = set(self._by_name)

        def failed(check: str, event: str, observation: str, **payload: Any) -> tuple:
            emit_trace_event(event, {"stage": "code", "in_loop": True, **payload}, node="code")
            logger.info("code loop run %s: %s check failed; continuing the run",
                        turn_log.active_run(), check)
            return check, observation

        try:
            # In the core, not a plugin: with every plugin switched off a plugin's check is gone,
            # and that is the turn that produced it (stage 201). The single loop only.
            single = self.step_context_turn is not None and bool(
                (getattr(self.step_context_turn, "handles", None) or {}).get("single_loop"))
            # A call written as text (stage 203): with no tools bound the server parses nothing,
            # and the model's template arrives as the answer. Whatever the turn did before.
            if CHECK_TOOL_MARKUP not in fired and single:
                from agent_runtime.runtime_utils import tool_markup_names

                written = tool_markup_names(answer)
                if written:
                    missing = [n for n in written if n not in names]
                    shown = ", ".join(n for n in missing if n != "?") or "by that name"
                    about = TOOL_MARKUP_UNBOUND.format(missing=shown) if missing else TOOL_MARKUP_BOUND
                    return failed(
                        CHECK_TOOL_MARKUP, "tool_call_as_text",
                        TOOL_MARKUP_OBSERVATION.format(names=", ".join(written), about=about),
                        tools=written, bound=not missing,
                        message="the answer holds a tool call written as text; continuing the run")
            if CHECK_UNKEPT_PROMISE not in fired and single and not turn["tool_calls"]:
                promise = unkept_promise(answer)
                if promise:
                    return failed(
                        CHECK_UNKEPT_PROMISE, "promise_without_action",
                        UNKEPT_PROMISE_OBSERVATION.format(promise=promise[:160]),
                        message="the answer announces a step and no tool was called; "
                                "continuing the run")
            if (CHECK_CODE_NOT_RUN not in fired and "execute_code" in names
                    and not g._has_execution_record(turn)
                    # The single loop's deliverable is prose, layers or a snippet: a fence must
                    # declare a programming language, as on the analyze peer (stage 262).
                    and g._ships_unrun_code(answer, any_fence=not single)):
                return failed(
                    CHECK_CODE_NOT_RUN, "code_not_executed",
                    g._CODE_NOT_RUN_BLOCKED_OBSERVATION if blocked else g._CODE_NOT_RUN_OBSERVATION,
                    blocked_on_capability=blocked,
                    message="code returned without an execute_code record; continuing the run")
            # A tool failing the same way twice, with no successful run beside it: the code
            # peer's outside rule and its conditions. Not in the stage's first brief, but the
            # only one of these checks the harness archive shows firing on the code peer (T04,
            # T09).
            if CHECK_DEAD_END not in fired and not blocked and not g._execution_outcome(turn)[0]:
                stuck = g._repeatedly_failed_tools(turn)
                if stuck:
                    return failed(
                        CHECK_DEAD_END, "tool_dead_end", g._tool_stuck_observation(stuck, names),
                        tools=sorted(stuck),
                        message=f"{', '.join(sorted(stuck))} failed repeatedly; handing the "
                                "peer the observation and an alternative route; continuing the run")
            # The single loop's map check is the map plugin's (stage 149); this one is the frozen
            # peers'.
            if (CHECK_MAP_CLAIM not in fired and self.step_context_turn is None
                    and not blocked and not self.map_on_screen
                    and names & set(g._MAP_DELIVERY_TOOLS) and has_map()
                    and g._affirms_map(answer)
                    and not g._map_delivered_this_turn(turn)):
                return failed(
                    CHECK_MAP_CLAIM, "map_layer_not_delivered", g._MAP_NOT_DELIVERED_OBSERVATION,
                    message="answer claims a map layer but none was delivered; continuing the run")
            if CHECK_MODEL_MISMATCH not in fired and not blocked:
                task = self.task if self.task is not None else (
                    history[start].content if len(history) > start else "")
                used = g._models_used(turn)
                wanted = g._models_named_in(str(task or "")) - used
                if len(wanted) == 1 and used:
                    asked, ran = next(iter(wanted)), ", ".join(sorted(used))
                    return failed(
                        CHECK_MODEL_MISMATCH, "embedding_model_mismatch",
                        g._MODEL_MISMATCH_OBSERVATION.format(wanted=asked, used=ran),
                        requested=asked, used=ran,
                        message=f"asked for {asked}, ran {ran}; continuing the run")
            # Then the checks plugins contribute (the `turn_end_check` hook, stage 107), in
            # their declared order. The same budget: each fires at most once a run.
            from agent_runtime import plugins

            task = self.task if self.task is not None else (
                history[start].content if len(history) > start else "")
            # The single loop's own turn context when there is one, so a check can tell its loop
            # (stage 149); and what a map check reads beside the answer.
            ctx = self.step_context_turn or plugins.TurnContext(
                peer=turn_log.active_peer() or "code",
                thread_id=getattr(turn_log.active(), "thread_id", None))
            raised = plugins.registry().turn_end_checks(
                {"answer": answer, "task": str(task or ""), **turn,
                 "tools_bound": sorted(names), "map_on_screen": self.map_on_screen,
                 "blocked": blocked},
                ctx, fired=fired)
            if raised is not None:
                return failed(raised[0], "turn_end_check", raised[1], raised_by=raised[0],
                              message=f"{raised[0]} raised an observation; continuing the run")
        except Exception:  # noqa: BLE001 - a check must never cost the answer it is checking
            logger.debug("code loop: final-answer check skipped", exc_info=True)
        return None

    def _instrumentation(self, system: SystemMessage, messages: List[BaseMessage]) -> Dict[str, Any]:
        """The same ``turn_instrumentation`` record and toolset catalog line the middleware
        logs, under the thread key the graph would have used, so the harness's toolset check
        and the per-call instrumentation read both loops alike."""
        from agent_runtime import executor_factory as ef

        if not ef._instrumentation_enabled():
            return {}
        request = SimpleNamespace(model=self.llm, system_message=system, tools=self.tools,
                                  messages=messages)
        return ef.instrumentation_record(
            thread=self.thread_key or self.instrument_thread or "", model=self.llm, tools=self.tools, messages=messages,
            system_message=system, ceiling=lambda: ef._derive_budget(request))

    def _system_message(self) -> SystemMessage:
        from agent_runtime.executor_factory import _BRIEF_HEADER

        if stable_context():
            return SystemMessage(content=self.system_prompt)
        brief = turn_log.active_brief()
        content = self.system_prompt + (_BRIEF_HEADER + brief if brief else "")
        return SystemMessage(content=content)

    def _request_messages(self, system: SystemMessage,
                          history: List[BaseMessage]) -> List[BaseMessage]:
        """The history as sent: repaired and under the budget. The stored history is untouched."""
        from agent_runtime import executor_factory as ef
        from agent_runtime.runtime_utils import repair_tool_call_sequence

        messages, _ = repair_tool_call_sequence(fill_unanswered_tool_calls(
            list(history), issued=self._issued, started=self._dispatched))
        if stable_context() and ef._context_budget() >= 0:
            return self._stable_request(system, history, messages)
        messages = [self._inline(m) for m in messages]
        if ef._context_budget() < 0:              # explicitly disabled
            return messages
        try:
            request = SimpleNamespace(model=self.llm, system_message=system, tools=self.tools,
                                      messages=messages)
            trimmed = ef.trim_to_budget(messages, self._budget(request))
        except Exception:  # noqa: BLE001 - counting must never break a call
            logger.debug("code loop: budget trim skipped", exc_info=True)
            return messages
        return trimmed if trimmed is not None else messages

    def _stable_request(self, system: SystemMessage, history: List[BaseMessage],
                        messages: List[BaseMessage]) -> List[BaseMessage]:
        """The history as sent under compaction in one-time steps (stage 103).

        The view is the record with this thread's compaction applied. Only when it no longer fits
        the budget is the compaction extended, once: older tool results pruned to their start and
        end, then, if that is not enough, the oldest whole turns folded into a digest until the
        view fits in COMPACT_TARGET of the budget, leaving room to grow before the next one.
        Between compactions every request starts with the same messages, so the provider's prompt
        cache keeps them; the sliding trim moved its cut every step once a thread was over budget.
        The current run is never pruned or folded; if it alone exceeds the budget, the sliding
        trim is the fallback.
        """
        from agent_runtime import executor_factory as ef

        state = COMPACTIONS.get(self.thread_key)
        current = getattr(self, "_run_ids", set()) or set()

        def view() -> List[BaseMessage]:
            out: List[BaseMessage] = []
            placed = False
            elided = set(state.elided)
            for m in messages:
                mid = getattr(m, "id", None)
                if mid in elided:
                    if not placed and state.digest:
                        out.append(HumanMessage(content=state.digest, id=f"digest-{state.events}",
                                                additional_kwargs={DIGEST_KEY: True}))
                        placed = True
                    continue
                if mid in state.replaced and isinstance(m, ToolMessage):
                    m = m.model_copy(update={"content": state.replaced[mid]})
                out.append(self._inline(m))
            return out

        try:
            budget = self._budget(SimpleNamespace(model=self.llm, system_message=system,
                                                  tools=self.tools, messages=messages))
            cost = ef.payload_cost
            sent = view()
            if cost(sent) <= budget:
                return sent
            state.events += 1
            older = [m for m in messages if getattr(m, "id", None) not in current]
            for m in older:
                mid, body = getattr(m, "id", None), _text(getattr(m, "content", ""))
                if isinstance(m, ToolMessage) and mid and mid not in state.replaced \
                        and len(body) > PRUNE_OVER_CHARS:
                    state.replaced[mid] = (body[:PRUNE_HEAD]
                                           + f"\n[... {len(body) - PRUNE_HEAD - PRUNE_TAIL:,} "
                                             "characters pruned at compaction ...]\n"
                                           + body[-PRUNE_TAIL:])
            sent = view()
            target = int(budget * COMPACT_TARGET)
            if cost(sent) > target:
                remaining = [m for m in older if getattr(m, "id", None) not in set(state.elided)]
                lines = state.digest.split("\n")[1:] if state.digest else []
                for segment in _turn_segments(remaining):
                    state.elided.extend(getattr(m, "id", None) for m in segment
                                        if getattr(m, "id", None))
                    lines.extend(_digest_lines(segment))
                    state.digest = DIGEST_HEADER + "\n" + "\n".join(lines)
                    sent = view()
                    if cost(sent) <= target:
                        break
            logger.info("code loop: compaction %d on %s: %d result(s) pruned, %d message(s) "
                        "folded; view %d of budget %d", state.events, self.thread_key,
                        len(state.replaced), len(state.elided), cost(sent), budget)
            COMPACTIONS.save(self.thread_key)
            if cost(sent) > budget:
                trimmed = ef.trim_to_budget(sent, budget)
                return trimmed if trimmed is not None else sent
            return sent
        except Exception:  # noqa: BLE001 - fitting the context must never break a call
            logger.debug("code loop: stable context fell back to the record", exc_info=True)
            return [self._inline(m) for m in messages]

    def _inline(self, msg: BaseMessage) -> BaseMessage:
        """A tool result as sent: cut to its start and end when long (``_clip``), then followed by
        the plugins' notes on it (stage 144), which are never cut. The message in the history is
        not changed."""
        sent = self._clip(msg)
        notes = (getattr(msg, "additional_kwargs", None) or {}).get(RESULT_NOTES_KEY) \
            if isinstance(msg, ToolMessage) else None
        if not notes or not isinstance(sent.content, str):
            return sent
        text = sent.content + "".join(
            RESULT_NOTE_HEADER.format(plugin=n.get("plugin")) + str(n.get("text") or "")
            for n in notes if isinstance(n, dict))
        return sent.model_copy(update={"content": text})

    def _clip(self, msg: BaseMessage) -> BaseMessage:
        """A tool result as sent: whole up to inline_chars(), else its start and end with a
        pointer to the full text, saved once to the conversation's files.

        The cap is on what the MODEL reads, never on the record: the stored history, the turn
        log and the supervisor's checks (the map-delivery predicate, the number scan) read the
        whole result. ``code_execution._clip`` keeps only the first 20,000 characters of output,
        which loses a traceback's last line behind a page of warnings; head plus tail keeps it.
        If the full text cannot be saved, the result is sent whole, as before.
        """
        limit = inline_chars()
        content = getattr(msg, "content", None)
        if limit <= 0 or not isinstance(msg, ToolMessage) or not isinstance(content, str) \
                or len(content) <= limit:
            return msg
        cid = str(msg.tool_call_id or uuid.uuid4())
        key = (self.thread_key or f"session-{id(self)}", cid)
        saved = SPILLS.get(key)
        if saved is None and self.thread_key:
            # Saved by an earlier process: the same file, so the request reads the same.
            saved = conversation_log.stream_spill(self.thread_key, cid)
            if saved is not None:
                SPILLS.put(key, saved)
        if saved is None:
            try:
                from agent_runtime import file_store

                safe = re.sub(r"[^A-Za-z0-9_]+", "_", str(msg.name or "tool"))[:40]
                rec = file_store.create_output_file(
                    f"tool_result_{safe}_{re.sub(r'[^A-Za-z0-9]+', '', cid)[-10:]}.txt", content)
                saved = {"file_id": str(rec.get("file_id")), "filename": str(rec.get("filename"))}
            except Exception:  # noqa: BLE001 - an unsaved result is sent whole
                logger.debug("code loop: could not save a long tool result", exc_info=True)
                return msg
            SPILLS.put(key, saved)
            if self.thread_key:
                conversation_log.save_spill(self.thread_key, cid, saved)
        if saved.get("file_id"):
            self.saved_results.add(str(saved["file_id"]))
        head = int(limit * _HEAD_SHARE)
        tail = max(0, limit - head)
        note = TRUNCATED_NOTE.format(omitted=len(content) - head - tail, **saved)
        return msg.model_copy(update={"content": content[:head] + note + content[-tail:]})

    def _run_call(self, call: Dict[str, Any], config: Dict[str, Any]) -> ToolMessage:
        from agent_runtime import lineage
        from agent_runtime.executor_factory import run_tool_with_memo

        name = str(call.get("name") or "")
        args = call.get("args") if isinstance(call.get("args"), dict) else {}
        call_id = call.get("id") or str(uuid.uuid4())
        turn_control.raise_if_cancelled()
        self._dispatched.add(call_id)
        tool = self._by_name.get(name)
        if tool is None:
            return ToolMessage(
                content=INVALID_TOOL_NAME_TEXT.format(
                    requested_tool=name, available_tools=", ".join(self._by_name)),
                tool_call_id=call_id, name=name, status="error")

        def invoke() -> Any:
            return tool.invoke({"name": name, "args": args, "id": call_id, "type": "tool_call"},
                               config=config)

        with lineage.calling(call_id, name, args, description=getattr(tool, "description", None)):
            try:
                result = run_tool_with_memo(name, args, call_id, invoke)
            except Exception as exc:  # noqa: BLE001 - the model gets the error, as under the graph
                return ToolMessage(content=TOOL_ERROR_TEXT.format(error=repr(exc)),
                                   tool_call_id=call_id, name=name, status="error")
        if not isinstance(result, ToolMessage):
            result = ToolMessage(content=result if isinstance(result, str) else str(result),
                                 tool_call_id=call_id, name=name)
        self._add_result_notes(result, {"name": name, "args": args, "id": call_id})
        return result

    def _add_result_notes(self, msg: ToolMessage, call: Dict[str, Any]) -> None:
        """Ask the plugins for notes on this result (stage 144) and keep them on the message,
        beside its content. Only the single loop's session asks. Never raises."""
        turn = self.step_context_turn
        if turn is None:
            return
        try:
            from agent_runtime import plugins

            registry = plugins.registry()
            if not registry.has_result_note():
                return
            content = msg.content if isinstance(msg.content, str) else str(msg.content)
            notes = [{"plugin": pid, "text": text.strip()[:RESULT_NOTE_MAX_CHARS]}
                     for pid, text in registry.result_notes(
                         call, {"content": content, "status": getattr(msg, "status", None)}, turn)]
            if notes:
                msg.additional_kwargs = {**(msg.additional_kwargs or {}), RESULT_NOTES_KEY: notes}
                logger.info("code loop: %s added a note to %s's result",
                            ", ".join(n["plugin"] for n in notes), call.get("name"))
        except Exception:  # noqa: BLE001 - a note must never cost the result
            logger.exception("code loop: result notes could not be added")


def open_session(*, llm: Optional[Any], tools: Sequence[Any], system_prompt_override: str,
                 thread_key: Optional[str], skill_roots: Optional[List[str]] = None,
                 prepare: Optional[Callable[..., List[Any]]] = None,
                 task: Optional[str] = None, map_on_screen: bool = False,
                 agent_name: Optional[str] = "code_agent",
                 trimmed_schemas: bool = False,
                 step_limit: Optional[int] = None,
                 step_context: Optional[Any] = None,
                 request_errors: Optional[Any] = None) -> OwnPeerSession:
    """A session over the same prepared tools and prompt ``build_agent_executor`` would bind."""
    from agent_runtime.executor_factory import (
        build_default_llm, peer_system_prompt, prepare_peer_tools,
    )

    if not _LOGGED:
        _LOGGED.append(True)
        logger.info("code loop: own (AGENT_CODE_LOOP=own, code_loop.py)")
    prepared = (prepare or prepare_peer_tools)(list(tools), skill_roots=skill_roots)
    return OwnPeerSession(llm or build_default_llm(), prepared,
                          peer_system_prompt(system_prompt_override), thread_key,
                          agent_name=agent_name, task=task, map_on_screen=map_on_screen,
                          trimmed_schemas=trimmed_schemas, step_limit=step_limit,
                          step_context=step_context, request_errors=request_errors)


__all__ = ["CHECKS_ENV", "CHECK_CODE_NOT_RUN", "CHECK_DEAD_END", "CHECK_MAP_CLAIM",
           "CHECK_TOOL_MARKUP", "CHECK_UNKEPT_PROMISE", "TOOL_MARKUP_OBSERVATION",
           "UNKEPT_PROMISE_OBSERVATION", "unkept_promise",
           "CHECK_MODEL_MISMATCH", "DEFAULT_MAX_STEPS", "LOOP_ENV", "MAX_STEPS_ENV",
           "OwnPeerSession", "THREADS", "ThreadStore", "checks_enabled", "loop_choice",
           "max_steps", "open_session", "selected", "step_limit_text"]
