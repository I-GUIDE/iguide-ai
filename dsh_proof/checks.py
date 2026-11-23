"""The current stack's answer checks, run around a dsh turn by the supervisor graph itself.

The answer checks are not one function: synthesis runs the number scan, cuts figures no tool can
produce, may send the turn back for a re-grounding pass, guards untraceable figures, runs the
grounding audit and the invariant gate's findings, sanitises links, corrects artifact claims,
renders ONE verdict banner, and appends the Sources line (``synthesize_node`` /
``_synthesize_core`` in ``supervisor/graph.py``). Copying that would drift the day it changed.
So this module runs ``build_supervisor_graph`` with three of its workers replaced:

* ``decide_fn`` routes to ``analyze`` once and then ``done``: no routing model call. A
  re-grounding pass still routes back, because synthesis queues it as a need.
* ``analyze_fn`` is the dsh turn. It returns the analyze peer's result shape (``summary``,
  ``tool_calls``, ``tool_results``), which the graph ingests into the turn log exactly as it does
  a CLI peer's (``TurnLog.ingest``), so the fact set the checks read is built the same way.
* ``synthesize_fn`` returns the dsh loop's answer unchanged. There is no second composition; the
  loop's last message is the answer, and everything after ``do_synthesize`` runs as it does now.

That is the shape CLAUDE.md recommends ("collapse the peers into one loop ... keep the checks
around it"): one loop, and verification outside it.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

Emit = Callable[[str, Dict[str, Any]], None]


def run_checked_turn(gw: Any, query: str, thread_id: str, *, llm: Any, emit: Emit,
                     user: Optional[Any] = None, chat_only: bool = False,
                     chat_history: Optional[List[Any]] = None) -> Dict[str, Any]:
    """One dsh turn, checked and composed by the supervisor's own synthesis. Returns the final
    supervisor state; ``final_answer`` is what the user reads."""
    from agent_runtime.supervisor.graph import _reground_note, run_supervisor

    turns: List[Any] = []

    def decide(state: Dict[str, Any], _distilled: Dict[str, Any]) -> str:
        return "done" if "analyze" in (state.get("actions") or []) else "analyze"

    def analyze(q: str, _evidence: List[Any], state: Dict[str, Any]) -> Dict[str, Any]:
        # A re-grounding pass: the dsh session already holds the first pass, so the follow-up
        # message is the note the analyze peer would have been given beside the query.
        text = q
        if state.get("grounding_retries"):
            note = _reground_note(state)
            text = note or q
        result = gw.turn(text, thread_id, user=user, chat_only=chat_only, emit=emit,
                         emit_result=False)
        n = len(turns)
        turns.append(result)
        if getattr(result, "finish_reason", None) == "error":
            # A turn dsh ended on an error is a failed peer, not an answer: the text it leaves is
            # whatever the model had streamed so far ("Let me inspect it."). Raising hands it to
            # the supervisor's own peer-failure path (_run_peer -> peer_failures), which answers
            # from what the turn did and says what failed — what the current stack does when a
            # peer's model call fails.
            raise RuntimeError(f"dsh turn ended with an error: {getattr(result, 'error', None) or 'unknown'}")
        calls, results = [], []
        for i, rec in enumerate(result.records):
            cid = f"dsh_{n}_{i}"
            calls.append({"id": cid, "name": rec["name"], "args": rec.get("arguments") or {}})
            results.append({"tool_call_id": cid, "name": rec["name"],
                            "content": rec.get("content")})
        out = {"summary": result.answer, "tool_calls": calls, "tool_results": results}
        # The bound tools and their one-line docs, as default_analyze_fn returns them. The number
        # scan's producer check (_producing_tools) asks the model which bound tool could produce
        # an unsupported figure; given no docs it skips that call and treats every figure as
        # producible. Measured: with the docs passed, dsh's producer checks went from 0 to 14 in
        # 18 tasks, but its re-grounding passes stayed at 10 (against 6 for both Python loops),
        # so the missing docs were NOT the cause of that gap, as first assumed. Still passed,
        # because the checks should see what the analyze peer gives them.
        docs = gw.tool_docs() if hasattr(gw, "tool_docs") else {}
        if docs:
            out["bound_tools"] = sorted(docs)
            out["bound_tool_docs"] = docs
        return out

    def synthesize(_q, _evidence, ar, _cr, _history, _note) -> str:
        return str((ar or {}).get("summary") or "")

    def no_search(_q, _state):
        return []

    def no_code(_q, _evidence, _state):
        return {"answer": "", "executed": False, "tool_calls": [], "tool_results": []}

    state = run_supervisor(query, chat_history=chat_history, llm=llm, thread_id=thread_id,
                           decide_fn=decide, analyze_fn=analyze, synthesize_fn=synthesize,
                           search_fn=no_search, code_fn=no_code, do_audit=True)
    state["dsh_turns"] = turns
    return state
