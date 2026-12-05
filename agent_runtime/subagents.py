"""Subagents: the loop hands a self-contained piece of work to a child loop (plugin-system-plan.md,
"Subagents"; architecture stage 120).

A subagent is the loop engine (``code_loop.OwnPeerSession``) run again, with its own context, a
narrower tool list and a smaller step budget. It returns a short report, which the parent reads as
a tool result. This pays where a piece of work is independent and only a summary has to come back,
such as reading a repository or a paper, or searches that return a lot of text. It does not pay for
a step of a chain (boundary, then embed, then fit, then map), which needs the previous step's file
and settings (AGENTS.md, "Why this workload is a poor fit for multiple agents").

The host enforces the limits:

- **No recursion.** The child's ``TurnContext`` has ``depth=1``, and the ``subagents`` plugin's
  gate closes there, so a subagent never has ``spawn_subagent``.
- **No tool the parent lacks.** The child's tools are the parent's, resolved by the same registry
  and gates, filtered to the definition's list.
- **The parent's guards apply.** Every call takes the path every call takes
  (``executor_factory.run_tool_with_memo``): ``before_tool`` rules, the repeat memo, the turn's
  log. The child shares the turn's log, so its calls are in the conversation's ledger.
- **No questions to the user** and **no map**: ``ask_user``, ``map_action`` and the layer tools
  are never given to a child. A child that needs the user says so in its report.
- **Budgets.** Each child has a step cap (``AGENT_SUBAGENT_MAX_STEPS``, 12), and each turn a cap on
  children (``AGENT_SUBAGENTS_PER_TURN``, 3). Children run one at a time.
- **Off by default** (``AGENT_SUBAGENTS=1``), until a measurement says it helps.

Definitions are data: a name, a description the parent reads to choose, instructions, and the
tools the child may use. ``reader`` is built in. A user's own definitions are kept, shared and
installed through the skills store (kind ``agent``, one ``AGENT.md``; stage 130), and the ones the
turn's user installed are offered beside the built-in. A definition only narrows: its tools are
intersected with the parent's, its step cap cannot exceed the deployment's, and its instructions
come before the host's report rule, which has the last word.
"""
from __future__ import annotations

import json
import logging
import os
from typing import Any, Dict, List, Mapping, Optional

logger = logging.getLogger(__name__)

ENV = "AGENT_SUBAGENTS"
STEPS_ENV = "AGENT_SUBAGENT_MAX_STEPS"
PER_TURN_ENV = "AGENT_SUBAGENTS_PER_TURN"
TOOL = "spawn_subagent"
MAX_REPORT = 6000

# Tools a child never gets, whatever its definition says.
NEVER = frozenset({TOOL, "ask_user", "map_action", "add_map_layer", "add_raster_layer",
                   "request_capability"})

REPORT_RULE = (
    "\n\nYOU ARE A SUBAGENT. Another agent gave you this task and reads your final message as a "
    "tool result; the user does not see it. Your final message is a REPORT: what you found, with "
    "the sources or file ids it came from, and what you could not find. Be concise; the caller "
    "has limited room. You cannot ask the user anything and cannot draw on the map. If the task "
    "needs something only the user can give, say so in the report and stop.")

DEFINITIONS: Dict[str, Dict[str, Any]] = {
    "reader": {
        "description": "Reads and searches so you do not have to: knowledge-base blocks, web "
                       "pages, the conversation's files. Give it a question and where to look; "
                       "it returns a short report with sources. Use it when the reading is long "
                       "and only the gist matters to you.",
        "instructions": "You read and search to answer one question. Use the knowledge base, web "
                        "search and fetch, and the conversation's files. Quote figures exactly as "
                        "the source gives them and name the source of each.",
        "tools": ["agent_kb_search", "get_kb_block", "kb_method_search", "get_method_contract",
                  "keyword_search", "semantic_search", "web_search", "web_fetch",
                  # The file tools' real names. Until stage 130 this listed
                  # "read_conversation_file" and "inspect_file", which no plugin binds, so the
                  # reader could list a conversation's files and not read one.
                  "list_conversation_files", "read_text_file", "inspect_file_for_analysis",
                  "inspect_vector", "load_skill", "list_available_skills"],
    },
}


def enabled() -> bool:
    return (os.getenv(ENV) or "").strip().lower() in ("1", "true", "yes", "on")


def _int_env(name: str, default: int) -> int:
    try:
        return max(1, int(os.getenv(name) or default))
    except ValueError:
        return default


def step_limit() -> int:
    return _int_env(STEPS_ENV, 12)


def per_turn() -> int:
    return _int_env(PER_TURN_ENV, 3)


def _spawned_this_turn() -> int:
    from agent_runtime import turn_log

    log = turn_log.active()
    return int(getattr(log, "subagents_spawned", 0) or 0) if log is not None else 0


def _note_spawn() -> int:
    from agent_runtime import turn_log

    log = turn_log.active()
    n = _spawned_this_turn() + 1
    if log is not None:
        setattr(log, "subagents_spawned", n)
    return n


MAX_USER_DEFINITIONS = 12


def definitions_for(user: Any = None) -> Dict[str, Dict[str, Any]]:
    """The definitions a turn may use: the built-in ones, then the ones its user installed. A
    built-in name is never shadowed (the store refuses the name, and this skips it regardless)."""
    out: Dict[str, Dict[str, Any]] = dict(DEFINITIONS)
    try:
        from agent_runtime import identity, user_skills

        mine = user_skills.installed_agents(user if user is not None else identity.personal_user())
    except Exception:  # noqa: BLE001 - the store unreadable: the built-ins still work
        logger.warning("subagents: the user's definitions could not be read", exc_info=True)
        mine = []
    for d in mine[:MAX_USER_DEFINITIONS]:
        if d["name"] in out:
            continue
        out[d["name"]] = {"description": d["description"], "instructions": d["instructions"],
                          "tools": d["tools"], "max_steps": d.get("max_steps"),
                          "author": d.get("author") or "", "user": True}
    return out


def child_tools(parent: Any, definition: Mapping[str, Any]) -> List[Any]:
    """The parent turn's tools, resolved again at depth 1 and filtered to the definition. A
    definition that lists no tools gets all of them; none ever gets a tool in ``NEVER``."""
    from dataclasses import replace

    from agent_runtime import plugins

    ctx = replace(parent, depth=1, handles={})
    listed = definition.get("tools")
    resolved = [t for t in plugins.registry().resolve_tools(ctx) if getattr(t, "name", "") not in NEVER]
    if listed is None:
        return resolved
    wanted = set(listed)
    return [t for t in resolved if getattr(t, "name", "") in wanted]


def run_child(parent: Any, agent: str, task: str, files: Optional[List[str]] = None) -> Dict[str, Any]:
    """Run one subagent to the end and return its report."""
    from agent_runtime import code_loop
    from agent_runtime.executor_factory import child_thread_id
    from agent_runtime.runtime_utils import extract_final_answer

    known = definitions_for()
    definition = known.get(str(agent or "").strip())
    if definition is None:
        return {"ok": False, "error": f"no subagent named {agent!r}",
                "agents": {k: v["description"] for k, v in known.items()}}
    task = str(task or "").strip()
    if not task:
        return {"ok": False, "error": "give the subagent a task"}
    if _spawned_this_turn() >= per_turn():
        return {"ok": False, "error": f"this turn has started {per_turn()} subagents, the limit; "
                "do the rest yourself"}
    n = _note_spawn()
    tools = child_tools(parent, definition)
    llm = (parent.handles or {}).get("llm")
    brief = task
    if files:
        brief += "\n\nFiles the caller pointed to: " + ", ".join(str(f) for f in files[:20])
    allowed = {getattr(t, "name", "") for t in tools}

    def prepare(found: List[Any], **kwargs: Any) -> List[Any]:
        # A child binds exactly its definition's tools: measured live (stage 130), a definition
        # listing four file tools ran with six, list_available_skills and load_skill among them,
        # added by the peers' preparation. That append is gone (stage 198); the filter stays so
        # anything preparation adds later cannot widen a child either.
        from agent_runtime.executor_factory import prepare_peer_tools

        return [t for t in prepare_peer_tools(found, **kwargs) if getattr(t, "name", "") in allowed]

    session = code_loop.open_session(
        llm=llm, tools=tools, prepare=prepare,
        system_prompt_override=definition["instructions"] + REPORT_RULE,
        thread_key=child_thread_id(parent.thread_id, f"sub-{agent}-{n}") if parent.thread_id else None,
        task=task, agent_name=f"subagent_{agent}",
        # A definition may ask for fewer steps than the deployment allows, never more.
        step_limit=min(int(definition.get("max_steps") or step_limit()), step_limit()))
    # The child's events, its model calls among them, carry its own agent label (stage 256), so a
    # turn's record tells the parent's context from the child's: "fewer tokens in the main
    # context" is measured from those labels.
    from agent_runtime.streaming_trace import trace_agent

    with trace_agent(f"subagent_{agent}"):
        run = session.run(brief)
    report = (extract_final_answer(run.resp) or "").strip()
    calls = run.artifacts.get("tool_calls") or []
    out: Dict[str, Any] = {
        "ok": bool(report), "agent": agent,
        "report": report[:MAX_REPORT] + ("…" if len(report) > MAX_REPORT else ""),
        "tools_used": [str(c.get("name")) for c in calls if isinstance(c, Mapping)],
        "steps": session.steps,
    }
    if not report:
        out["error"] = "the subagent ended without a report"
    return out


DESCRIPTION_HEAD = (
    "Hand a self-contained piece of work to a subagent with its own context, and get back a "
    "short report. Worth it when the work is long reading or searching and only its gist matters "
    "to you; not worth it for a step whose file or settings the next step needs (do that "
    "yourself). The subagent cannot ask the user or draw on the map, and cannot start another. "
    "Subagents: ")


def make_subagent_tools(parent: Any) -> List[Any]:
    from langchain_core.tools import StructuredTool

    from agent_runtime.tool_args import accept_null_defaults

    def spawn_subagent(agent: str, task: str, files: Optional[List[str]] = None) -> str:
        try:
            result = run_child(parent, agent, task, files)
        except Exception as exc:  # noqa: BLE001 - a child's failure is a result, not the turn's end
            logger.exception("subagent %s failed", agent)
            result = {"ok": False, "agent": agent, "error": f"{type(exc).__name__}: {exc}"}
        return json.dumps(result, ensure_ascii=True, default=str)

    catalog = "; ".join(
        f"{name}: {str(d['description'])[:300]}" + (" (installed by the user)" if d.get("user") else "")
        for name, d in definitions_for().items())
    return [StructuredTool.from_function(func=accept_null_defaults(spawn_subagent), name=TOOL,
                                         description=DESCRIPTION_HEAD + catalog)]


__all__ = ["DEFINITIONS", "ENV", "NEVER", "TOOL", "child_tools", "definitions_for", "enabled",
           "make_subagent_tools",
           "per_turn", "run_child", "step_limit"]
