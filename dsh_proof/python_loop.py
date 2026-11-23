"""The single-loop control for the three-way comparison: one Python agent, no peers.

Built to differ from the dsh proof in exactly one thing — the loop — so the harness can tell
whether dsh's loop earns its second language:

* **Tools:** the same ``tool_server.analyze_tools()`` the dsh bridge serves, built per
  conversation for its attached files (75 with files, 32 without).
* **Persona:** the same ``gateway.analysis_persona_text()``.
* **Loop:** the analyze peer's own machinery — ``build_agent_executor`` with its middleware
  (repeat-call answers from the turn log, the no-progress stop, the context budget) and
  ``open_peer_session``, checkpointed on the conversation's ``analysis`` child thread.
* **Map retry:** the same one dsh's verifier plugin gives: once, when files are attached and a
  map was asked for or claimed but no layer reached it (``_MAP_NOT_DELIVERED_OBSERVATION``).
* **Checks:** the same supervisor graph around it as ``checks.run_checked_turn`` — fixed decide,
  pass-through synthesis, every check after ``do_synthesize`` unchanged.

Left out on BOTH sides, so the comparison is of loops and not of check sets: the analyze peer's
other in-peer retries (a tool failing repeatedly, an embedding-model mismatch, code shown but not
run). Either loop could host them: here as code after ``session.run``, in dsh as steering.
"""
from __future__ import annotations

import threading
from typing import Any, Callable, Dict, List, Optional

Emit = Callable[[str, Dict[str, Any]], None]


class PythonLoop:
    """Conversations, uploads and checked turns for the Python single loop."""

    kind = "python"

    def __init__(self) -> None:
        self._files: Dict[str, List[str]] = {}
        self._lock = threading.Lock()

    # -- conversations ----------------------------------------------------------------------
    @staticmethod
    def thread_key(thread_id: str, user: Optional[Any] = None) -> str:
        from agent_runtime import identity, thread_scope

        token = identity.set_user(user)
        try:
            return thread_scope.scoped(thread_id) or thread_id
        finally:
            identity._USER.reset(token)  # noqa: SLF001 - no request scope in the proof

    def input_files(self, thread_key: str) -> List[str]:
        with self._lock:
            return list(self._files.get(thread_key, []))

    def upload(self, thread_id: str, filename: str, data: bytes, *, user: Optional[Any] = None) -> Dict[str, Any]:
        """``/agent/files/upload``: stored in the caller's conversation, attached to its turns."""
        import contextvars
        import io

        from werkzeug.datastructures import FileStorage

        from agent_runtime import file_store, identity

        key = self.thread_key(thread_id, user)

        def _save() -> Dict[str, Any]:
            if user is not None:
                identity.set_user(user)
            file_store.set_session(key)
            return file_store.save_uploaded_file(FileStorage(stream=io.BytesIO(data), filename=filename))

        record = contextvars.Context().run(_save)
        with self._lock:
            ids = self._files.setdefault(key, [])
            if record["file_id"] not in ids:
                ids.append(record["file_id"])
        return record

    # -- one checked turn -------------------------------------------------------------------
    def checked_turn(self, query: str, thread_id: str, *, llm: Any, emit: Emit,
                     user: Optional[Any] = None, chat_only: bool = False,
                     chat_history: Optional[List[Any]] = None) -> Dict[str, Any]:
        from agent_runtime import file_store, identity
        from agent_runtime.supervisor.graph import run_supervisor

        key = self.thread_key(thread_id, user)
        files = self.input_files(key)
        # What the chat edge binds for a turn: the caller and the conversation.
        tok_user = identity.set_user(user)
        tok_fs = file_store.set_session(key)
        try:
            state = run_supervisor(
                query, chat_history=chat_history, llm=llm, thread_id=key,
                decide_fn=lambda state, _d: "done" if "analyze" in (state.get("actions") or []) else "analyze",
                analyze_fn=make_analyze_fn(llm, files),
                synthesize_fn=lambda _q, _e, ar, _c, _h, _n: str((ar or {}).get("summary") or ""),
                search_fn=lambda _q, _s: [],
                code_fn=lambda _q, _e, _s: {"answer": "", "executed": False,
                                            "tool_calls": [], "tool_results": []},
                do_audit=True)
        finally:
            file_store.reset_session(tok_fs)
            identity._USER.reset(tok_user)  # noqa: SLF001
        return state


def make_analyze_fn(llm: Any, input_file_ids: List[str]):
    """The single loop as an ``AnalyzeFn``: the analyze peer's executor, our tools and persona."""

    def fn(query: str, _evidence: List[Any], state: Dict[str, Any]) -> Dict[str, Any]:
        from agent_runtime.client_profile import chat_only
        from agent_runtime.executor_factory import (
            agent_config,
            build_agent_executor,
            child_thread_id,
            open_peer_session,
        )
        from agent_runtime.runtime_utils import extract_final_answer
        from agent_runtime.supervisor.graph import (
            _CLAIMS_MAP_RE,
            _MAP_NOT_DELIVERED_OBSERVATION,
            _WANTS_MAP_RE,
            _map_delivered_this_turn,
            _reground_note,
        )

        from dsh_proof.gateway import analysis_persona_text
        from dsh_proof.tool_server import analyze_tools

        thread_id = state.get("thread_id")
        tools = list(analyze_tools(input_file_ids, thread_id).values())
        executor = build_agent_executor(llm=llm, preloaded_tools=tools,
                                        system_prompt_override=analysis_persona_text(),
                                        agent_name="analysis_agent")
        # The task text, as the analyze peer receives it: the query, and on a re-grounding pass
        # the note naming what was unsupported (never folded into `query` itself).
        task = query
        note = _reground_note(state) if state.get("grounding_retries") else None
        if note:
            task = f"{query}\n\n{note}"
        session = open_peer_session(executor, agent_config(child_thread_id(thread_id, "analysis")))
        run = session.run(task)
        result: Dict[str, Any] = {
            "summary": extract_final_answer(run.resp) or "",
            "tool_calls": run.artifacts.get("tool_calls") or [],
            "tool_results": run.artifacts.get("tool_results") or [],
            "bound_tools": sorted({t.name for t in tools}),
            "bound_tool_docs": {t.name: str(t.description or "").strip().split("\n")[0][:200]
                                for t in tools},
        }
        on_map = _map_delivered_this_turn(run.artifacts)
        wants_map = bool(_WANTS_MAP_RE.search(query or "") or _CLAIMS_MAP_RE.search(result["summary"]))
        if input_file_ids and wants_map and not on_map and not chat_only():
            retry = session.run(_MAP_NOT_DELIVERED_OBSERVATION)
            result["summary"] = extract_final_answer(retry.resp) or result["summary"]
            result["tool_calls"] = list(session.turn_artifacts["tool_calls"])
            result["tool_results"] = list(session.turn_artifacts["tool_results"])
            on_map = _map_delivered_this_turn(retry.artifacts)
        result["on_map"] = bool(on_map)
        return result

    return fn
