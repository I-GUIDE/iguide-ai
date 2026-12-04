"""Supervisor-over-peers orchestration entrypoint (the supervisor arm of the fork).

Exposed via the strategy registry (``agent_runtime.strategy``) and called by
``orchestrator_graph.orchestrate_node`` when the supervisor strategy is selected. Returns
the same ``OrchestratorState`` key set as the legacy arm so the public response contract is
path-agnostic.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from agent_runtime.streaming_trace import emit_trace_event


def run_supervisor_orchestration(query: str, chat_history: Optional[List[Any]], cfg) -> Dict[str, Any]:
    # Imported at call time so monkeypatched test doubles on agent_runtime.supervisor.graph
    # (run_supervisor / default_*_fn) are honored, and to keep import-time deps light.
    from agent_runtime.supervisor.graph import (
        default_analyze_fn,
        default_code_fn,
        default_decide_fn,
        default_search_fn,
        run_single_loop,
        run_supervisor,
    )

    # This said "Orchestrator agent started" for years. It was copied from the agents-as-tools
    # arm, where an orchestrator LLM really was wrapped over the sub-agents as tools and the
    # string was true. Here it names nothing: this function builds three peer callables and the
    # decider and hands them to run_supervisor — it calls no LLM and decides nothing. The pair
    # was asymmetric too, opening as the orchestrator and closing as the supervisor graph.
    # Renamed rather than deleted, because every node_started has a node_completed and other
    # clients read that lifecycle.
    # The arm that made it true was removed in 2026-09; see docs/agent-architecture-changes.md.
    from agent_runtime import single_loop

    # In a single-loop turn the text names the agent, not a supervisor (stage 211).
    emit_trace_event(
        "node_started",
        {"stage": "orchestrate", "message": single_loop.say("Supervisor started")},
        agent_role="supervisor",
        node="orchestrate",
    )

    if single_loop.selected():
        # One loop in place of the decider and the three peers; every check after the answer
        # is written is the same (agent_runtime/single_loop.py). Since stage 196 its turn is a
        # plain walk over the graph's nodes, not a compiled LangGraph.
        sup_state = run_single_loop(
            query,
            chat_history=chat_history,
            llm=cfg.llm,
            thread_id=cfg.thread_id,
            enabled_search_methods=cfg.enabled_search_methods,
            **single_loop.supervisor_kwargs(cfg),
        )
    else:
        sup_state = _run_peers(run_supervisor, default_decide_fn, default_search_fn,
                               default_analyze_fn, default_code_fn, query, chat_history, cfg)
    emit_trace_event(
        "node_completed",
        {"stage": "orchestrate", "message": single_loop.say("Supervisor finished")},
        agent_role="supervisor",
        node="orchestrate",
    )
    return {
        "orchestration_result": sup_state,
        "final_answer": sup_state.get("final_answer", ""),
        "available_agent_names": ["search", "analyze", "code"],
        "audit": sup_state.get("audit") or {},
    }


def _run_peers(run_supervisor, default_decide_fn, default_search_fn, default_analyze_fn,
               default_code_fn, query: str, chat_history: Optional[List[Any]], cfg) -> Dict[str, Any]:
    """The supervisor over its three peers: the default arrangement."""
    return run_supervisor(
        query,
        chat_history=chat_history,
        llm=cfg.llm,
        thread_id=cfg.thread_id,
        # The decider is built from the same skill_roots as the peers below, so its `code` and
        # `analyze` lines describe the skills those peers will actually have.
        decide_fn=default_decide_fn(llm=cfg.llm, skill_roots=cfg.skill_roots),
        search_fn=default_search_fn(
            llm=cfg.llm,
            tool_strategy=cfg.tool_strategy,
            include_mcp_tools=cfg.include_mcp_tools,
            mcp_modules=cfg.mcp_modules,
            enabled_search_methods=cfg.enabled_search_methods,
            skill_roots=cfg.skill_roots,
        ),
        analyze_fn=default_analyze_fn(
            llm=cfg.llm,
            include_mcp_tools=cfg.include_mcp_tools,
            mcp_modules=cfg.mcp_modules,
            skill_roots=cfg.skill_roots,
            code_exec=cfg.code_exec,
            input_file_ids=cfg.input_file_ids,
            # Mirrors the search_fn above: in unified mode the analyse peer owns retrieval, so
            # a request's enabledSearchMethods has to reach it or the allowlist silently
            # applies to only one of the two arms.
            enabled_search_methods=cfg.enabled_search_methods,
        ),
        code_fn=default_code_fn(
            llm=cfg.llm, skill_roots=cfg.skill_roots, code_exec=cfg.code_exec,
            input_file_ids=cfg.input_file_ids,
        ),
        # The search NODE needs the allowlist too, so its no-platform-evidence web fallback
        # respects a request that excluded web_search.
        enabled_search_methods=cfg.enabled_search_methods,
        unified_peer=getattr(cfg, "unified_peer", None),
    )
