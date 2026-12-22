"""The single loop: one agent, one context, one tool list, with the checks around it.

``AGENT_LOOP=single`` (or ``agentLoop: "single"`` on a request) runs a turn as one loop instead
of a supervisor routing between search, analyze and code peers. Off by default.

Why (stages 100 to 105): the peers never ran in parallel, every peer boundary was a place for an
intermediate value to be dropped, and on the harness one loop with the same checks was as
accurate and cheaper (35 to 44% faster on the six examples, 26 to 28% fewer model calls on the
other twelve tasks). What the peer split bought was the checks that run OUTSIDE the loop, and
those are kept whole: this module replaces the routing, not the verification.

What a turn is, under the flag:

* **The graph is the supervisor's own** (``run_supervisor``), so every check after the answer
  is written runs unchanged: the number scan, the grounding audit, the one re-grounding pass,
  the reference recomputations, the sources line, the verdict.
* **The route is fixed** (``decide``): run the loop once, then finish. No model is asked where
  to go, which is two model calls a turn the peers spent.
* **The loop is the framework's own** (``code_loop``, stage 94), with its end-of-turn checks
  (stage 98), over the tool list the plugin registry resolves for the analyze peer with the
  retrieval set folded in. ``request_capability`` is left out: there is no supervisor to ask.
* **The loop's last message is the answer** when the turn computed or delivered something.
  A turn that only retrieved is written by the standard answer writer (``synthesize``), which
  holds the citation contract the platform's frontend renders.

The model is shown trimmed tool schemas (``tool_schema``); ``AGENT_LOOP_TRIMMED_SCHEMAS=0`` shows
LangChain's full ones.
"""
from __future__ import annotations

import json
import logging
import os
import re
from contextvars import ContextVar, Token
from typing import Any, Callable, Dict, List, Mapping, Optional

logger = logging.getLogger(__name__)

ENV = "AGENT_LOOP"
SCHEMAS_ENV = "AGENT_LOOP_TRIMMED_SCHEMAS"
SINGLE, PEERS = "single", "peers"
CHOICES = (PEERS, SINGLE)

#: The conversation's child thread the loop keeps its history under. Its own role, not the
#: analyze peer's: the two loops store history differently, and a conversation switched from one
#: to the other must not read half of each.
THREAD_ROLE = "single"

#: Plugins the loop does not bind. ``request_capability`` asks a supervisor for another peer.
EXCLUDED_PLUGINS = ("request_capability",)

_REQUESTED: ContextVar[Optional[str]] = ContextVar("agent_loop", default=None)


def _choice(value: Any, *, where: str) -> Optional[str]:
    raw = str(value or "").strip().lower()
    if not raw:
        return None
    if raw not in CHOICES:
        # This selects the architecture a turn runs on. A typo that quietly resolves to the
        # default would make a comparison measure the same arm twice.
        raise ValueError(f"{where}={value!r} is not a loop. Expected one of: {', '.join(CHOICES)}.")
    return raw


def requested(body: Optional[Mapping[str, Any]] = None) -> Optional[str]:
    """The loop a request asks for (``agentLoop`` / ``agent_loop``), or None. Honoured in every
    mode, as ``unifiedPeer`` is: it rearranges the caller's own turn and adds no capability. Not where
    the deployment's profile settles the loop (stage 365)."""
    from agent_runtime import plugins

    if ENV in plugins.registry().profile.settings:
        return None
    body = body or {}
    value = body.get("agentLoop", body.get("agent_loop"))
    try:
        return _choice(value, where="agentLoop")
    except ValueError:
        logger.warning("ignoring agentLoop=%r: not one of %s", value, CHOICES)
        return None


def set_requested(choice: Optional[str]) -> Token:
    return _REQUESTED.set(choice)


def reset_requested(token: Optional[Token]) -> None:
    if token is not None:
        _REQUESTED.reset(token)


#: The loop a turn runs on when neither the request nor ``AGENT_LOOP`` names one. The single loop
#: since stage 167 (decided 2026-12-02, on the knowledge-search measurement of stages 156 to 166
#: and the six examples of stage 109); the peers stay selectable with ``AGENT_LOOP=peers``.
DEFAULT = SINGLE


def selected() -> bool:
    """Whether this turn runs as one loop: the request's choice, else ``AGENT_LOOP``, else
    ``DEFAULT``."""
    choice = _REQUESTED.get() or _choice(os.getenv(ENV), where=ENV) or DEFAULT
    return choice == SINGLE


def trimmed_schemas() -> bool:
    return (os.getenv(SCHEMAS_ENV) or "1").strip().lower() not in ("0", "false", "no", "off")


# --- the persona ------------------------------------------------------------------------------

# Appended to the analyze peer's prompt. In the peer shape the answer was written by a
# separate step that saw only results; here the loop writes it, straight after doing the work.
# Stage 105 measured what that costs: on a task whose destination lay 9 km off the road network,
# the single loops said so and then added "the fastest time to the nearest reachable point is
# 3.4 minutes", in all five misses. The peers' answer writer never offered the substitute.
CANNOT_ANSWER_RULE = (
    "WHEN THE DATA CANNOT GIVE WHAT WAS ASKED (a destination off the network, a band the image "
    "does not have, a file that is not attached): say what is missing and what would make it "
    "answerable. A figure for a DIFFERENT quantity than the one asked (the travel time to the "
    "nearest reachable point, a value from a stand-in dataset) reads as the answer to the "
    "question, in the units the user is looking for. Leave it out of the answer and name it as "
    "something you can compute next if they want it.\n"
)

# The peers' answer writer was told this as rule 8 of SYNTHESIS_PROMPT, and the decider could
# finish without running anything. The loop is told the same thing, because it is both now.
EARLIER_WORK_RULE = (
    "WORK THIS CONVERSATION ALREADY DID: when a section headed \"What this conversation already "
    "did\" is present, it lists tool calls from earlier turns with their arguments and results, "
    "and the conversation above holds the answers given. A question about that work (which "
    "value was highest, what resolution was used, what did you save) is answered from those "
    "records: read the figure off the record or the earlier answer and say it was computed "
    "earlier. Running the analysis again to restate a result costs the user the whole analysis "
    "a second time. Run something only when the question needs a value no earlier result "
    "holds.\n"
)


def persona(turn: Any = None) -> str:
    """The single loop's persona for the turn *turn* describes (stage 205).

    Built from ``supervisor.prompts.PERSONA_TEMPLATE``: core text that holds with no plugin, and
    named slots each filled by the plugin that binds the tools it names, while the caller has it
    on (``plugins.persona_slots``, the ``prompt_slot`` attach point). Until stage 205 this was the
    analyze peer's prompt with two sentences rewritten, and it named fifteen plugin tools whether
    or not the turn had them. With every plugin on it is the same bytes as then
    (``test_persona_slots.py``), so the measured comparison of loops (stages 100 to 105) and the
    provider's prompt cache are unchanged.

    The loop's own sentences: its final message is the answer (no later step writes it), and
    there is no supervisor to ask for a capability. Two paragraphs follow, each for a habit the
    peers had that the loop carries itself, and on a turn with no map the note that there is none.
    The display slot's default is the text-only paragraph, so with no map the prompt never
    describes one (before stage 149 it said both).
    """
    from agent_runtime import client_profile, plugins
    from agent_runtime.supervisor.prompts import render_persona

    ctx = turn if turn is not None else plugins.TurnContext(peer="analyze", unified=True)
    text = render_persona(plugins.persona_slots(ctx, exclude=EXCLUDED_PLUGINS), loop=True)
    text = text + CANNOT_ANSWER_RULE + EARLIER_WORK_RULE
    # The peers' answer writer is told a chat-only client has no map (stage 63). The loop
    # writes the answer here, so it is told too. Found on the prototype server (stage 112):
    # the map tools were withheld and the answer still said "shown on the map".
    if not client_profile.has_map():
        text += client_profile.CHAT_ONLY_NOTE + "\n"
    return text


def system_prompt(turn: Any) -> str:
    """The loop's system prompt for one turn: the persona, then what the turn's plugins add
    (create mode's note while it is on) and the host's note about built-ins the caller switched
    off (``plugins.with_sections``, stage 137). Those two were appended here by name."""
    from agent_runtime import plugins

    return plugins.with_sections(persona(turn), turn, exclude=EXCLUDED_PLUGINS)


# --- a refusal that still hands over a figure -------------------------------------------------
#
# The persona's CANNOT_ANSWER_RULE is a statement, and a statement was not enough. Live,
# 2026-11-30, with the rule in the prompt: "Best the network can do: the fastest path ... to the
# node nearest the destination is 3.4 minutes", drawn on the map as "Fastest path (3.4 min)",
# and two paragraphs later "I did not substitute a stand-in figure". In the peer shape a separate
# writer composed the answer from the results and left that figure out, 12 times of 12. The loop
# writes its own answer, so the answer is checked where it ends, once.

_CANNOT_RE = re.compile(
    r"\b(?:cannot|can ?not|can't|could not|couldn't|unable to|not possible|impossible|"
    r"unreachable|not reachable|off the network|outside the network|not attached|"
    r"(?:does|do)(?: not|n't) (?:contain|include|have))\b", re.I)
# How an answer introduces the figure it gives in place of the one asked for.
_STAND_IN_RE = re.compile(
    r"\b(?:instead|stand-?in|substitut\w*|as a proxy|for (?:context|reference)|"
    r"(?:nearest|closest|farthest|furthest) reachable|"
    r"closest (?:the|this) [\w ]{1,30}? (?:gets|comes)|"
    r"best (?:the|this) [\w ]{1,30}? can do|"
    r"what (?:the|this) [\w ]{1,30}? \*{0,2}can\*{0,2} (?:\w+ )?do|"
    r"what (?:is|IS) computable|what I can compute)\b", re.I)

_STAND_IN_REACH = 300      # characters after the introducing words

STAND_IN_OBSERVATION = (
    "Your answer says that what was asked cannot be computed from this data, and it also reports "
    "a figure for a different question: {figures}. A reader takes a figure in the units they "
    "asked for as the answer, whatever the sentence around it says. Write the answer again "
    "without that figure: say what is missing, what would make the question answerable, and "
    "name the other quantity, WITHOUT its value, as something you can compute if they want it. "
    "If a layer on the "
    "map shows that other result, say plainly that it is not the route or value that was asked "
    "for. Keep the figures that explain WHY it cannot be answered (how far the point lies from "
    "the data). Do not call a tool for this. If the figure does answer a part of what was "
    "asked, keep it and say which part.")


def stand_in_figures(answer: str) -> List[str]:
    """The figures an answer that declines the request gives in place of the one asked for:
    stated numbers in a sentence that introduces a stand-in. Empty when the answer does not
    decline, or declines cleanly."""
    from agent_runtime import facts

    text = str(answer or "")
    if not _CANNOT_RE.search(text):
        return []
    # A figure counts when it follows the words that introduce it: in the same sentence, or
    # within a few lines after them. Answers put the figure in a list item under the heading
    # ("What the network can do:" then "- Travel time: 3.43 minutes").
    spans = [(m.start(), m.end() + _STAND_IN_REACH) for m in _STAND_IN_RE.finditer(text)]
    if not spans:
        return []
    found = [q.text.strip() for q in facts.quantities(text)
             if facts.is_claim(q) and q.unit
             and (_STAND_IN_RE.search(q.sentence or "")
                  or any(a <= q.start <= b for a, b in spans))]
    return list(dict.fromkeys(found))[:4]


def stand_in_check(turn: Mapping[str, Any]) -> Optional[str]:
    """The ``turn_end_check`` of the single loop: an observation when the answer declines the
    request and still hands over a stand-in figure. Only where the loop writes the final answer;
    under the peers a separate writer does, and it never showed this."""
    if not selected():
        return None
    figures = stand_in_figures(str(turn.get("answer") or ""))
    return STAND_IN_OBSERVATION.format(figures=", ".join(figures)) if figures else None


# --- what the trace says (stage 211) -----------------------------------------------------------

#: The visible text of the trace in a single-loop turn, by the peers' text it replaces. The
#: wrapper, the triage and the supervisor graph are shared with the peers, and their labels
#: described a supervisor routing between peers: "Supervisor started", "Next: analyze", "Running
#: analysis workflow". On the prototype a user read that as the multi-agent version running.
#: Only the text changes; event names, stages, nodes and routes stay, because clients read the
#: lifecycle by them. The frozen peers keep their labels.
TRACE: Dict[str, str] = {
    "Routing the request": "Reading the request",
    "Routed to the full agent": "Handing it to the agent",
    "Routed to a direct answer": "Answering directly",
    "Routed to the capability summary": "Answering from the list of tools",
    "Supervisor started": "Agent started",
    "Next: analyze": "The agent takes the request",
    "Running analysis workflow": "Working with its tools",
    "Analysis workflow complete": "Done with its tools",
    "Next: done": "The agent is done",
    "Supervisor finished": "Turn finished",
    "Running analyze, asked for by synthesize": "Running the agent again, asked for by the answer check",
}

#: Texts that carry a detail after a fixed opening; the opening is reworded and the detail kept.
TRACE_OPENINGS: Dict[str, str] = {
    "analyze peer failed: ": "The agent's run failed: ",
    "answer not grounded — re-running analyze to establish: ":
        "answer not grounded — the agent runs again to establish: ",
}


def say(text: str) -> str:
    """The trace text for this turn: ``text`` itself for the peers, its single-loop wording
    otherwise. A text the table does not name is the same in both."""
    if not selected():
        return text
    if text in TRACE:
        return TRACE[text]
    for opening, instead in TRACE_OPENINGS.items():
        if text.startswith(opening):
            return instead + text[len(opening):]
    return text


# --- the fixed route --------------------------------------------------------------------------

def decide(state: Mapping[str, Any], _distilled: Any = None) -> str:
    """Run the loop once, then finish. A re-grounding pass does not come through here: the
    supervisor fulfils a queued need before it consults the decider."""
    return "done" if "analyze" in (state.get("actions") or []) else "analyze"


def earlier_results(thread_id: Optional[str]) -> List[Dict[str, Any]]:
    """The tool results the single loop's stored history holds for this conversation, in the
    shape of a turn's ``tool_results`` (stage 199).

    A follow-up answered from what the loop read in an earlier turn states the figures as the
    tool gave them (232.85 m), while the ledger keeps curated, rounded facts (232.9). These are
    what the model saw, so the number scan reads them too. Tool results only: the model's own
    earlier messages are not a source. Never raises; no history is an empty list."""
    if not thread_id:
        return []
    try:
        from langchain_core.messages import ToolMessage

        from agent_runtime import code_loop
        from agent_runtime.executor_factory import child_thread_id

        history = code_loop.THREADS.get(child_thread_id(thread_id, THREAD_ROLE))
    except Exception:  # noqa: BLE001 - the scan goes on without them
        return []
    return [{"name": str(getattr(m, "name", "") or "tool"), "tool_call_id": m.tool_call_id,
             "content": m.content if isinstance(m.content, str) else str(m.content)}
            for m in history or [] if isinstance(m, ToolMessage)]


# --- the loop ---------------------------------------------------------------------------------

def make_loop_fn(*, llm: Optional[Any], input_file_ids: Optional[List[str]] = None,
                 code_exec: Optional[bool] = None, include_mcp_tools: bool = False,
                 mcp_modules: Optional[List[str]] = None,
                 skill_roots: Optional[List[str]] = None,
                 enabled_search_methods: Optional[List[str]] = None) -> Callable[..., Dict[str, Any]]:
    """The single loop, in the shape the supervisor graph calls its analyze peer."""

    def fn(query: str, evidence: List[Any], state: Dict[str, Any]) -> Dict[str, Any]:
        from agent_runtime import ask_user, code_loop, plugins, turn_log
        from agent_runtime.executor_factory import child_thread_id
        from agent_runtime.runtime_utils import extract_final_answer
        from agent_runtime.supervisor.graph import (
            _map_delivered_earlier,
            _map_delivered_this_turn,
            _prior_actions,
            _prior_actions_note,
            _reground_note,
        )

        thread_id = state.get("thread_id")
        turn = plugins.TurnContext(
            peer="analyze", thread_id=thread_id, input_file_ids=list(input_file_ids or []),
            code_exec=code_exec, include_mcp_tools=include_mcp_tools, mcp_modules=mcp_modules,
            skill_roots=skill_roots, enabled_search_methods=enabled_search_methods,
            unified=True)
        turn.handles["llm"] = llm   # a subagent runs on the turn's own model (stage 120)
        # Plugins that act only in this loop ask for this (stage 149): the peers share its
        # `peer` name and must not get, say, the map's prompt section twice.
        turn.handles["single_loop"] = True
        registry = plugins.registry()
        tools = registry.resolve_tools(turn, exclude=EXCLUDED_PLUGINS)
        # Once a turn, before the prompt is built, so a plugin's section can say what went and
        # why (stage 143). Remove-only; the frozen peers do not ask.
        tools = registry.restrict(tools, turn, exclude=EXCLUDED_PLUGINS)
        prior = _prior_actions(state)
        # The task as the analyze peer receives it: the request, what earlier turns did (the
        # ledger outlives the context trim), and on a re-grounding pass what was unsupported.
        # Never folded into `query` itself, which the map and model checks read.
        parts = [query]
        for note in (_prior_actions_note(prior), _reground_note(state)):
            if note:
                parts.append(note)
        session = code_loop.open_session(
            llm=llm, tools=tools, system_prompt_override=system_prompt(turn),
            thread_key=child_thread_id(thread_id, THREAD_ROLE), skill_roots=skill_roots,
            task=query, map_on_screen=_map_delivered_earlier(prior),
            agent_name="agent", trimmed_schemas=trimmed_schemas(),
            # Plugins may add text before each step of this loop (stage 140).
            step_context=turn)
        # The call the user approved in this message, once: a re-grounding pass comes here again.
        log = turn_log.active()
        approved = log.approved_call if log is not None else None
        if approved:
            log.approved_call = None
        run = session.run("\n\n".join(parts), first_call=approved)
        bound = [t for t in session.tools if getattr(t, "name", "")]
        result: Dict[str, Any] = {
            "summary": extract_final_answer(run.resp) or "",
            "tool_calls": run.artifacts.get("tool_calls") or [],
            "tool_results": run.artifacts.get("tool_results") or [],
            "bound_tools": sorted({str(t.name) for t in bound}),
            # The long results this run saved to files and showed the model only in part.
            "saved_results": sorted(getattr(session, "saved_results", None) or ()),
            "bound_tool_docs": {str(t.name): str(getattr(t, "description", "") or "")
                                .strip().split("\n")[0][:200] for t in bound},
        }
        question = ask_user.pending()
        if question:
            # The run ended on a question for the user: the turn is waiting, not finished.
            result["question"] = question
            result["summary"] = ask_user.render(question)
            return result
        result["on_map"] = bool(_map_delivered_this_turn(run.artifacts))
        return result

    return fn


# --- who writes the answer --------------------------------------------------------------------

_FILE_ID = re.compile(r"\bfile_[0-9a-f]{8,}\b")
#: Tools that read a file back; one that reads only this turn's own saved results looked it up.
_READERS = frozenset({"execute_code", "read_text_file", "read_workspace_file"})


def _reads_back(call: Dict[str, Any], result: Optional[Dict[str, Any]], saved: set) -> bool:
    """Whether a call only read back a long result this turn saved (``code_loop._clip``): it names
    one of those files, no other file, and its result introduces no file or layer of its own."""
    if str(call.get("name") or "") not in _READERS or not saved:
        return False
    named = set(_FILE_ID.findall(json.dumps(call.get("args") or {}, default=str)))
    if not named or not named <= saved:
        return False
    if result is None:
        return True
    return not (_files_made(result) - saved)


def _files_made(result: Dict[str, Any]) -> set:
    """The files and layers a call's result says it made. A result with an ``artifacts`` list
    (``execute_code``) is read from that list, leaving out the run's own saved program (``kind:
    "source"``, which ``langchain_exec_tools._record_outputs`` also skips). Every run has one, so
    counting it made a read-back computing every time (K01 on the prototype server, stage 166).
    Printed output is not read, so a file id the read-back prints is not a file it made. Any other
    result: every file or layer id in its text (``turn_log.parse_result``)."""
    content = result.get("content")
    body = content
    if isinstance(content, str) and content.lstrip().startswith("{"):
        try:
            body = json.loads(content)
        except ValueError:
            body = None
    if isinstance(body, dict) and isinstance(body.get("artifacts"), list):
        made = set()
        for art in body["artifacts"]:
            if isinstance(art, dict) and art.get("kind") != "source":
                made.update(str(art[k]) for k in ("file_id", "layer_id") if art.get(k))
        return made
    from agent_runtime.turn_log import parse_result

    return set(parse_result(content, result.get("status")).get("artifacts") or [])


def _retrieval_only(analysis_results: Any) -> bool:
    """Whether the loop's turn only LOOKED THINGS UP: every tool it called was a retrieval, a
    method lookup, a page fetch or a skill load, or failed, or only read back a search result the
    turn had saved to a file. A turn that ran any other tool and got a result computed or
    delivered something, and its own last message is the account of that.

    A failed call computed nothing (stage 159). On the prototype server's knowledge-search run
    (2026-12-01, K01), six searches gathered 42 documents, then one ``execute_code`` call failed
    to start; the call made the turn count as computing, and the loop's working note ("The docker
    sandbox isn't available, but I already have the key content … Let me compile the findings.")
    shipped as the answer, with bold titles and no links.

    Nor did a read-back (stage 164). The same question on the next run (2026-12-02): after seven
    searches the loop opened the saved OpenGeoData result in ``execute_code`` and printed its first
    8,000 characters, which the truncation note offers. The call worked, the turn counted as
    computing, and the working note shipped again, with no link."""
    from agent_runtime.supervisor.graph import _METHOD_TOOLS, _RETRIEVAL_TOOLS
    from agent_runtime.turn_log import parse_result

    lookups = _RETRIEVAL_TOOLS | _METHOD_TOOLS | {"web_fetch", "load_skill", "list_available_skills"}
    if not isinstance(analysis_results, dict):
        return False
    calls = [c for c in (analysis_results.get("tool_calls") or []) if isinstance(c, dict)]
    names = {str(c.get("name") or "") for c in calls}
    if not names or not (names & lookups):
        return False
    results = [r for r in (analysis_results.get("tool_results") or []) if isinstance(r, dict)]
    if not results:
        return names <= lookups
    saved = {str(f) for f in (analysis_results.get("saved_results") or [])}
    by_id = {str(r.get("tool_call_id") or ""): r for r in results}
    for call in calls:
        name = str(call.get("name") or "")
        if name in lookups:
            continue
        result = by_id.get(str(call.get("id") or call.get("tool_call_id") or ""))
        if result is not None and not parse_result(result.get("content"), result.get("status")).get("ok"):
            continue                      # failed: computed nothing
        if _reads_back(call, result, saved):
            continue                      # read a saved search result: looked it up
        if result is None and not any(str(r.get("name") or "") == name for r in results):
            continue                      # never ran
        if result is None:
            # No id to pair by: the name's results decide, as before stage 164.
            if any(str(r.get("name") or "") == name
                   and parse_result(r.get("content"), r.get("status")).get("ok") for r in results):
                return False
            continue
        return False
    return True


def _is_stop_notice(text: str) -> bool:
    """Whether the loop's last message is the host's own notice that it stopped the run (the
    progress rule or the step limit), not an answer the model wrote. Shipped as the answer it
    read "[Stopped: the last 2 steps added nothing new ...]" to the user (live, 2026-11-30,
    U01); the peers never showed it because a separate writer always answered."""
    return str(text or "").lstrip().startswith("[Stopped:")


#: How many documents the answer writer reads on a retrieval-only turn of this loop, and how much
#: of each (stage 165). The peers' writer reads 8 of 2,500 characters: about the same request.
WRITER_DOCUMENTS = 24
WRITER_DOCUMENT_CHARS = 1200


def _is_web(doc: Any) -> bool:
    src = doc.get("document") if isinstance(doc, dict) and isinstance(doc.get("document"), dict) else doc
    if not isinstance(src, dict):
        return False
    return "web" in {str(src.get(k) or "").strip().lower() for k in ("source", "source_system", "element_type")}


def _ranked_for_writer(query: str, evidence: List[Any], llm: Optional[Any] = None) -> List[Any]:
    """The turn's evidence in the order the answer writer should read it.

    The writer reads the first ``WRITER_DOCUMENTS``. The loop's evidence arrives in the order its
    searches ran, so the writer read whatever came back first. K07 on the prototype server
    (2026-12-02, "extreme heat in Chicago"): 46 documents, 14 about Chicago, the first searches
    OpenGeoData's, and the writer saw New York and CDC records only and answered that nothing was
    specific to Chicago (stage 162).

    Two rules, both the peers' (stage 163), and a wider window (stage 165):
    - **Sources are fused by rank** (``rrf_order``): each search's own order, interleaved, so the
      top of every search reaches the writer. Stage 162 used the LLM reranker instead. It made the
      single loop's ten questions take 66% longer (346 s to 573 s), and it put web pages first: K07
      then cited eight external pages and none of the platform's own Chicago elements, and K10
      recommended commercial sheet-music sites.
    - **Web pages come after the platform's evidence,** unless that evidence does not cover the
      question (``_platform_evidence_is_unhelpful``), which is when the peers' search node brings
      the web in at all. OpenGeoData records are not web pages: the platform draws them as cards.
    - **The writer reads more of it** (``WRITER_DOCUMENTS``, stage 165): 24 documents of 1,200
      characters, where the peers' writer reads 8 of 2,500, about the same request. Under fusion
      each search gets a share of the places, and with six searches 8 places were one or two each:
      K07's keyword search, mostly Chicago, got its top one through. Stage 164 sorted by the
      question's rarer terms instead, and K01 then cited the three documents that contained the
      string "houston" (a county in Alabama, a Phoenix paper, a seven-city census notebook) while
      the three Harvey inundation layers sank. Choosing among documents is the writer model's job;
      the window gives it the documents to choose from.

    Only the writer's copy is reordered; the turn's evidence, which the client draws its sources
    from and the audit reads, keeps its order. Any failure leaves the order as it came."""
    if len(evidence) <= WRITER_DOCUMENTS:
        return evidence
    try:
        from agent_runtime.evidence_quality import rrf_order
        from agent_runtime.supervisor.graph import _platform_evidence_is_unhelpful

        def order(docs: List[Any]) -> List[Any]:
            return rrf_order(list(docs))

        web = [d for d in evidence if _is_web(d)]
        rest = [d for d in evidence if not _is_web(d)]
        if not web or not rest or _platform_evidence_is_unhelpful(evidence, query):
            return order(evidence)
        return order(rest) + order(web)
    except Exception:  # noqa: BLE001 - an order is never worth the answer
        logger.warning("could not order the evidence for the answer writer", exc_info=True)
        return evidence


def make_synthesize_fn(llm: Optional[Any] = None) -> Callable[..., str]:
    """Who writes the answer of a single-loop turn.

    The loop does, when the turn computed or delivered something: its last message is passed
    through, and the checks that follow hold it to the turn's record. The standard answer writer
    does when the turn only retrieved documents, because citing a knowledge element as a
    titled link, and the two-section layout for related elements, are a contract with the
    platform's frontend that lives in ``SYNTHESIS_PROMPT``; it is then given the evidence and not
    the loop's draft, as the peers' search route gives it. A call that failed does not make a turn
    one that computed. It also writes when the loop left no text at all, or was stopped by the
    host before it wrote an answer.
    """
    from agent_runtime.supervisor.graph import default_synthesize_fn

    writer = default_synthesize_fn(llm)
    wide = default_synthesize_fn(llm, evidence_limit=WRITER_DOCUMENTS,
                                 evidence_max_chars=WRITER_DOCUMENT_CHARS)

    def fn(query: str, evidence: List[Any], analysis_results: Any, code_result: Any,
           chat_history: Optional[List[Any]] = None,
           prior_actions_note: Optional[str] = None) -> str:
        summary = str((analysis_results or {}).get("summary") or "") \
            if isinstance(analysis_results, dict) else ""
        retrieval = bool(evidence) and _retrieval_only(analysis_results)
        if summary.strip() and not _is_stop_notice(summary) and not retrieval:
            return summary
        if retrieval:
            # The writer is given the evidence alone, as on the peers' search route. Handed the
            # loop's own draft as well, it followed the draft: K04 on the prototype server
            # (2026-12-01) had 38 documents, every one with a url, and a draft citing bold titles,
            # and the sent answer cited bold titles with no link (stage 159).
            return wide(query, _ranked_for_writer(query, evidence, llm), None, code_result,
                        chat_history, prior_actions_note)
        return writer(query, evidence, analysis_results, code_result, chat_history,
                      prior_actions_note)

    return fn


def _no_search(_query: str, _state: Any) -> List[Any]:
    return []


def _no_code(_query: str, _evidence: Any, _state: Any) -> Dict[str, Any]:
    return {"answer": "", "executed": False, "tool_calls": [], "tool_results": []}


def supervisor_kwargs(cfg: Any) -> Dict[str, Any]:
    """What ``run_supervisor`` is handed in place of the decider and the three peers.

    ``unified_peer`` is on: the loop holds the retrieval tools, so the documents it finds become
    the turn's evidence the way the unified peer's do, and there is no search peer to route to.
    """
    return {
        "decide_fn": decide,
        "analyze_fn": make_loop_fn(
            llm=cfg.llm, input_file_ids=cfg.input_file_ids, code_exec=cfg.code_exec,
            include_mcp_tools=cfg.include_mcp_tools, mcp_modules=cfg.mcp_modules,
            skill_roots=cfg.skill_roots, enabled_search_methods=cfg.enabled_search_methods),
        "search_fn": _no_search,
        "code_fn": _no_code,
        "synthesize_fn": make_synthesize_fn(cfg.llm),
        "unified_peer": True,
    }


__all__ = ["STAND_IN_OBSERVATION", "stand_in_check", "stand_in_figures", "CANNOT_ANSWER_RULE", "CHOICES", "EARLIER_WORK_RULE", "ENV", "PEERS", "SCHEMAS_ENV",
           "SINGLE", "decide", "earlier_results", "make_loop_fn", "make_synthesize_fn", "persona", "requested",
           "reset_requested", "selected", "set_requested", "supervisor_kwargs", "trimmed_schemas"]
