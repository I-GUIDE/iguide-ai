"""The core's boundary (architecture stage 366).

The core is what every turn needs whatever plugins are loaded: the modules of ``CORE``, and what the
single loop uses of the modules of ``SHARED``, which hold older code too, the frozen old agents above
all. Every tool is a plugin's. So the core asks what a tool's manifest declares and never looks for
its name, and it imports no plugin's module.

Where it still does is in ``NAMED`` and ``IMPORTED``, grouped by how each one will go. Both are exact,
so they only get shorter: a new name or import fails, and so does an entry that is no longer true.
Nothing moves until the old agents are deleted. Then the code moves once, and

    python -m rag_pipeline.tests.test_core_boundary

prints what stays, which is what the loop uses of each shared module.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

#: Paths are from ``agent_runtime/``, or from the repository for what is outside it.
CORE = {
    # a turn
    "agent_chat_service.py": "a chat request, from its body to the events of its answer",
    "orchestrator_graph.py": "a greeting, a question about the agent, or work",
    "single_loop.py": "the loop's prompt, its tools, and who writes the answer",
    "code_loop.py": "the engine: ask the model, run what it calls, keep the history",
    "turn_log.py": "the one record of what a turn did",
    "turn_control.py": "Stop, and how many turns run at once",
    "streaming_trace.py": "the events of a turn, and what it cost",
    "runtime_utils.py": "reading a model's reply",
    "ask_user.py": "a question or an approval that ends the turn",
    "clarify_policy.py": "when to ask and when to state an assumption",
    "capabilities.py": "the answer to 'what can you do'",
    # the model
    "model_client.py": "the agent's own chat client",
    "model_client_langchain.py": "the same client for code that wants LangChain's",
    "model_proxy.py": "the gateway's model proxy, from the agent's side",
    "model_pricing.py": "what a call cost",
    "llm_timeout.py": "how long a call may take",
    "request_errors.py": "what happens when a call fails",
    "lumen_failover.py": "another model when Lumen's coins run low",
    "lumen_coins.py": "what a Lumen call cost in coins",
    "anvil_tool_probe.py": "which AnvilGPT models can call a tool",
    "chat_claude_cli.py": "a model for development on a laptop",
    "rag_pipeline/llm_claude_cli.py": "the program behind it",
    "fork_safe.py": "starting another program",
    # the conversation
    "conversation_log.py": "a conversation's record on disk",
    "session_memory.py": "earlier turns, and what they did",
    "rewind.py": "editing an earlier message",
    "pushed_memory.py": "a history the gateway hands in",
    "thread_scope.py": "whose conversation a thread id names",
    "file_store.py": "the conversation's files",
    "lineage.py": "where a file or a number came from",
    "rag_pipeline/trace_mapping.py": "a turn's trace, cut to what the search cluster takes",
    # who is calling, and which deployment this is
    "identity.py": "who the caller is",
    "access.py": "what they may do",
    "usage_limit.py": "what they may spend in a day",
    "client_profile.py": "whether the client has a map",
    "deployment_mode.py": "which kind of deployment this is",
    "platform_endpoints.py": "which platform it talks to",
    "extraction_flag.py": "whether the knowledge base's extracted methods are on",
    # what a plugin attaches to
    "plugins/__init__.py": "the plugin host, as the core asks it",
    "plugins/manifest.py": "what a plugin declares",
    "plugins/hookspecs.py": "the points it attaches to",
    "plugins/context.py": "what it is told about a turn",
    "plugins/host.py": "the registry",
    "plugins/profile.py": "which plugins a deployment runs",
    "plugins/local.py": "a machine owner's own plugins",
    "plugins/catalog.py": "the list of plugins a person reads",
    "plugin_prefs.py": "what a user switched off",
    "panel_run.py": "a panel's button that runs a tool",
    "tool_args.py": "a null argument means the default",
    "tool_limits.py": "how long a tool may take",
    "tool_phrases.py": "what a call is doing, in words",
    "tool_schema.py": "a tool's parameters as the model sees them",
    # the checks on an answer
    "answer_checks.py": "what counts as a claim about the map",
    "facts.py": "the figures of a turn, and of its answer",
    "units.py": "units",
    "agreement.py": "two runs that give the same figure",
    "claim_checker.py": "a disputed claim, checked with code",
    "evidence_quality.py": "the audit, and the order of evidence",
    "verdict.py": "one statement from all checks",
    "source_catalog.py": "the data sources, and which one a result came from",
}

#: These hold older code too. Of them, what the single loop uses is the core's.
SHARED = {
    "supervisor/graph.py": "a turn's steps, the checks after the answer, and what earlier turns did",
    "supervisor/prompts.py": "the persona, and the answer writer's prompt",
    "supervisor/evidence_subgraph.py": "reading a retrieved document, and the link to it",
    "supervisor/orchestration.py": "which loop runs the turn",
    "strategy.py": "a request's settings",
    "graph_runtime.py": "a query, run or streamed",
    "executor_factory.py": "which model answers",
    "capability_registry.py": "what a reader of evidence can do with it",
    "prompts.py": "the prompt of an agent that is given none",
    "rag_pipeline/memory_module.py": "conversations in the search cluster",
}

#: Where the old agents begin. What only these reach is theirs, and goes with them.
OLD_AGENTS = {
    "supervisor/graph.py": ("default_decide_fn", "default_search_fn", "default_analyze_fn", "default_code_fn",
                            "build_supervisor_graph", "run_supervisor"),
    "supervisor/orchestration.py": ("_run_peers",),
}

#: The core names a plugin's tool here: {how it will go: {place: tools}}.
NAMED = {
    "the tool's manifest can say it (ToolFlags)": {
        "single_loop.py:_READERS": "execute_code read_text_file read_workspace_file",
        "single_loop.py:_retrieval_only": "list_available_skills load_skill web_fetch",
        "code_loop.py:OwnPeerSession": "execute_code request_capability",
        "runtime_utils.py:_selected_skill_names": "load_skill",
        "capabilities.py:collect_capability_inventory": "load_skill",
        "lineage.py:record_result": "execute_code stage_element stage_url",
        "source_catalog.py:EGRESS_RUN_TOOLS": "execute_code",
        "supervisor/graph.py:_executing_tools": "execute_code",
        "supervisor/graph.py:_code_run_summary": "execute_code",
        "supervisor/graph.py:_code_step_summary": "execute_code",
        "supervisor/graph.py:_execution_note": "execute_code",
        "supervisor/graph.py:_scope_to_used_runs": "execute_code",
        "supervisor/graph.py:_ungated_record": "execute_code",
        "supervisor/graph.py:_evidence_from_artifacts": "kb_method_search",
    },
    "the tool's plugin can give the text": {
        "agent_chat_service.py:_augment_user_input_with_file_ids": "execute_code write_output_file",
        "code_loop.py:OUTCOME_UNKNOWN_TEXT": "inspect_vector list_conversation_files",
        "code_loop.py:TRUNCATED_NOTE": "execute_code read_text_file",
        "file_store.py:managed_path_record": "write_output_file",
        "supervisor/graph.py:_PRODUCER_PROMPT": "execute_code",
        "supervisor/graph.py:_tool_stuck_observation": "add_map_layer execute_code",
        "supervisor/graph.py:_CODE_NOT_RUN_OBSERVATION": "execute_code",
        "supervisor/graph.py:_CODE_NOT_RUN_BLOCKED_OBSERVATION": "execute_code",
        "supervisor/evidence_subgraph.py:_render_extracted": "execute_code kb_method_search stage_element",
        "supervisor/prompts.py:SYNTHESIS_PROMPT": "execute_code render_map_image reverse_geocode",
        "supervisor/prompts.py:PERFORMANCE_RULE": "inspect_vector",
        "supervisor/prompts.py:DISPLAY_FILES_MAP": "execute_code vector_to_geojson",
        "supervisor/prompts.py:DISPLAY_FILES_TEXT": "execute_code vector_to_geojson",
        # Each slot is filled by its plugin (stage 205); only the words are kept in this file.
        "supervisor/prompts.py:PERSONA_SLOTS":
            "execute_code geocode_places heatmap_image inspect_vector list_conversation_files "
            "qgis_map_image qgis_metric_buffer render_map_image reproject_vector reverse_geocode "
            "vector_spatial_join vector_to_geojson",
    },
    "it is about a plugin's own results, and belongs to the plugin": {
        "source_catalog.py:CATALOG":
            "admin_boundary agent_kb_search compare_regions dem_for_region embed_region embed_zones "
            "geocode_places get_kb_block keyword_search neo4j_search overpass_search reverse_geocode "
            "semantic_search spatial_search web_fetch web_search",
        "supervisor/graph.py:_answer_sources": "fetch_public_data stage_element stage_url",
        "supervisor/graph.py:_web_titles": "web_search",
        "supervisor/graph.py:_web_fallback_evidence": "web_fetch web_search",
        "supervisor/graph.py:_MAP_NOT_DELIVERED_OBSERVATION":
            "add_map_layer choropleth_image heatmap_image render_map_image",
        "supervisor/graph.py:_MODEL_MISMATCH_OBSERVATION": "embed_region embed_zones",
    },
    "it goes with the old agents": {
        "single_loop.py:EXCLUDED_PLUGINS": "request_capability",
        "supervisor/prompts.py:_PEER_ASK": "request_capability",
        "prompts.py:DEFAULT_AGENT_PROMPT": "list_conversation_files",
    },
    "it goes with the platform's chat-only client": {
        "client_profile.py:CHAT_ONLY_SEARCH_METHODS":
            "keyword_search opengeodata_search semantic_search spatial_search",
    },
    "it stays: asking the user is the core's own": {
        "ask_user.py:TOOL": "ask_user",
        "ask_user.py:_record": "ask_user",
    },
}

#: The core imports a module outside it here: {how it will go: {place: modules}}.
IMPORTED = {
    "the plugin can answer it, through its manifest or a hook": {
        "agent_chat_service.py:_normalize_enabled_search_methods": "search_methods.py",
        "graph_runtime.py:run_agent_query": "rag_pipeline/search/web_utils.py skills.py",
        "graph_runtime.py:stream_agent_query_events": "rag_pipeline/search/web_utils.py skills.py",
        "capabilities.py:_registry_areas": "langchain_mcp_tools.py",
        "capabilities.py:_surface_contexts": "langchain_mcp_tools.py",
        "capabilities.py:_switch_note": "plugins/packages/tool_availability/__init__.py",
        "capabilities.py:_user_surface": "create_mode.py map_control.py",
        "capabilities.py:collect_capability_inventory": "code_execution.py langchain_mcp_tools.py skills.py",
        "capability_registry.py:skills_available": "skills.py",
        "plugins/catalog.py:_build": "create_mode.py map_control.py",
        "plugins/catalog.py:_contexts": "langchain_mcp_tools.py",
        "panel_run.py:_user_plugin": "user_skills.py",
        "claim_checker.py:run_checks": "code_execution.py",
    },
    "it is about a plugin's own results, and belongs to the plugin": {
        "supervisor/graph.py:_delivers_layer": "map_layers.py",
        "supervisor/graph.py:_ledger_rows": "map_layers.py",
        "supervisor/graph.py:_map_delivered_this_turn": "map_layers.py",
        "supervisor/graph.py:_prior_actions": "map_control.py",
        "supervisor/graph.py:_known_embedding_models": "rs_embed_tools.py",
        "supervisor/graph.py:_merge_dedup": "rag_pipeline/search/utils.py",
        "supervisor/graph.py:_web_fallback_evidence":
            "langchain_granular_tools.py rag_pipeline/search/web.py rag_pipeline/search/web_fetch.py "
            "rag_pipeline/search/web_utils.py",
        "supervisor/graph.py:make_nodes": "rag_pipeline/search/web_utils.py reference_checks.py",
    },
    "it goes with the old agents": {
        "executor_factory.py:prepare_peer_tools": "tool_policy.py",
    },
    "it stays: this is where the plugins are loaded": {
        "plugins/host.py:registry": "plugins/builtin.py plugins/packages/__init__.py",
        "plugins/local.py:discover_local": "plugins/packages/__init__.py",
    },
    "it stays: the gateway's proxy in the agent's own process, on a laptop": {
        "model_proxy.py:_start_local": "gateway/model_proxy/server.py",
    },
}


class Module:
    """One file: its top-level definitions, and what the names it imports stand for."""

    def __init__(self, path: str):
        self.path = path
        source = next(p for p in (ROOT / "agent_runtime" / path, ROOT / path) if p.is_file())
        self.package = source.relative_to(ROOT).parts[:-1]
        self.defs: dict[str, list[ast.stmt]] = {"": []}      # "" holds what is not a definition
        self.names: dict[str, tuple[str, str]] = {}          # an imported name -> (module, name there)
        tree = ast.parse(source.read_text(encoding="utf-8"))
        for stmt in tree.body:
            for name in _defined(stmt):
                self.defs.setdefault(name, []).append(stmt)
        for node in ast.walk(tree):
            self.names.update(self._imported(node))

    def _imported(self, node: ast.AST) -> dict[str, tuple[str, str]]:
        """{name: (module, name there)} of what an import brings in from this repository; the second
        is "" where the name is the module."""
        found = {}
        for alias in node.names if isinstance(node, (ast.Import, ast.ImportFrom)) else ():
            if isinstance(node, ast.Import):
                module, name = _file_of(alias.name.split(".")), ""
            else:
                base = [*self.package[:len(self.package) - node.level + 1]] if node.level else []
                base += node.module.split(".") if node.module else []
                module, name = _file_of([*base, alias.name]), ""
                if not module:
                    module, name = _file_of(base), alias.name
            if module:
                found[alias.asname or alias.name] = (module, name)
        return found

    def uses(self, name: str) -> set[tuple[str, str]]:
        """What the definition ``name`` refers to, as (module, name there)."""
        found = set()
        for node in (n for stmt in self.defs[name] for n in ast.walk(stmt)):
            found.update(self._imported(node).values())
            if isinstance(node, ast.Name) and node.id in self.names:
                found.add(self.names[node.id])
            elif isinstance(node, ast.Name) and node.id in self.defs:
                found.add((self.path, node.id))
            elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
                module, there = self.names.get(node.value.id, ("", ""))
                if module and not there:
                    found.add((module, node.attr))
        return found


def _defined(stmt: ast.stmt) -> list[str]:
    if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return [stmt.name]
    if isinstance(stmt, (ast.Assign, ast.AnnAssign)):
        targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
        return [n.id for target in targets for n in ast.walk(target) if isinstance(n, ast.Name)] or [""]
    return [] if isinstance(stmt, (ast.Import, ast.ImportFrom)) else [""]


def _file_of(dotted: list[str]) -> str | None:
    """The file of this repository that a dotted module name stands for."""
    for path in ("/".join(dotted) + ".py", "/".join([*dotted, "__init__.py"])):
        if len(dotted) > 1 and (ROOT / path).is_file():
            return path.removeprefix("agent_runtime/")
    return None


def read_core() -> tuple[dict[str, Module], set[tuple[str, str]]]:
    """The modules, and every definition of the core as (module, name): all of ``CORE``, and what that
    reaches in ``SHARED``, stopping where the old agents begin."""
    modules = {path: Module(path) for path in [*CORE, *SHARED]}
    core: set[tuple[str, str]] = set()
    todo = [(path, name) for path in CORE for name in modules[path].defs]
    while todo:
        path, name = todo.pop()
        if path not in modules or (path, name) in core or name in OLD_AGENTS.get(path, ()):
            continue
        module = modules[path]
        if name in module.defs:
            core.add((path, name))
            todo += [(path, ""), *module.uses(name)]         # "": what runs when it is imported
        elif name in module.names:
            todo.append(module.names[name])                  # handed on from another module
        elif "__getattr__" in module.defs:
            todo.append((path, "__getattr__"))
    return modules, core


@pytest.fixture(scope="module")
def core():
    return read_core()


@pytest.fixture(scope="module")
def tools() -> set[str]:
    """Every tool a plugin binds, those that are off in the tests included."""
    from rag_pipeline.tests.test_tool_phrases import UNDESCRIBED, _bound

    bound = {name for plugin, names in _bound().items() if plugin not in UNDESCRIBED for name in names}
    return bound | set().union(*listed(NAMED).values())


def tools_named(stmts: list[ast.stmt], tools: set[str]) -> set[str]:
    """The tools whose names are in the strings of ``stmts``, docstrings left out: those are for people.
    A name that is one plain word ("regionalize") counts only where it is the whole string."""
    nodes = [node for stmt in stmts for node in ast.walk(stmt)]
    docs = {id(node.value) for node in nodes if isinstance(node, ast.Expr)}
    said = {node.value for node in nodes
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs}
    words = {word for text in said for word in re.findall(r"\w+", text)}
    return {tool for tool in tools if (tool in words if "_" in tool else tool in said)}


def listed(table: dict[str, dict[str, str]]) -> dict[str, set[str]]:
    return {place: set(what.split()) for places in table.values() for place, what in places.items()}


def differences(found: dict[str, set[str]], table: dict[str, dict[str, str]]) -> tuple[dict, dict]:
    """({place: what the list does not have}, {place: what only the list has})."""
    known = listed(table)
    return ({p: sorted(w - known.get(p, set())) for p, w in found.items() if w - known.get(p, set())},
            {p: sorted(w - found.get(p, set())) for p, w in known.items() if w - found.get(p, set())})


def test_the_core_names_no_plugins_tool(core, tools):
    modules, places = core
    found = {f"{path}:{name}": tools_named(modules[path].defs[name], tools) for path, name in places}
    for path in sorted((ROOT / "api").rglob("*.py")):        # the routes are the core's too
        found[str(path.relative_to(ROOT))] = tools_named(ast.parse(path.read_text(encoding="utf-8")).body, tools)
    new, gone = differences(found, NAMED)
    assert not new, (
        f"the core names a plugin's tool: {new}. Ask what the tool's manifest declares instead (ToolFlags, "
        "plugins.tools_flagged), or let its plugin do it: prompt_slot and prompt_sections give the model text, "
        "result_note adds to a result, turn_end_check checks the answer (agent_runtime/plugins/hookspecs.py)")
    assert not gone, f"no longer true, so take it off NAMED: {gone}"


def test_the_core_imports_no_plugins_module(core):
    modules, places = core
    found = {f"{path}:{name}": {target for target, _ in modules[path].uses(name) if target not in modules}
             for path, name in places}
    new, gone = differences(found, IMPORTED)
    assert not new, (
        f"the core imports a module outside it: {new}. If every turn needs that module whatever plugins are "
        "loaded, it is the core's: add it to CORE, with what it is for. If it is a plugin's, reach it through "
        "the manifest or a hook (agent_runtime/plugins/hookspecs.py)")
    assert not gone, f"no longer true, so take it off IMPORTED: {gone}"


def test_what_the_lists_name_is_there():
    from agent_runtime import plugins

    gone = [f"{path}:{name}" for path, names in OLD_AGENTS.items() for name in names if name not in Module(path).defs]
    assert not gone, (f"the old agents are gone ({gone}): move what is left of SHARED into the core's own modules, "
                      "then SHARED and OLD_AGENTS can go")
    describes = [plugin.describe for plugin in plugins.registry().plugins() if plugin.describe]
    named = set().union(*listed(NAMED).values())
    assert not [tool for tool in named if not any(d(tool, {}, str) for d in describes)], "not a tool any more"


if __name__ == "__main__":
    modules, places = read_core()
    for path in SHARED:
        lines = {name: sum(s.end_lineno - s.lineno + 1 for s in stmts) for name, stmts in modules[path].defs.items()}
        stays = [name for name in lines if name and (path, name) in places]
        print(f"\n{path}: the loop uses {len(stays)} of {len(lines)} definitions, "
              f"{sum(lines[name] for name in stays)} of {sum(lines.values())} lines")
        print(*(f"  {name}" for name in stays), sep="\n")
