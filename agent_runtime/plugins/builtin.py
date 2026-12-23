"""The built-in plugins: every toolset the analyze and code loops bind, one manifest each.

Each manifest says what the two peers' builders in ``supervisor/graph.py`` used to say with a
``tools.extend`` site, an ``if`` and a comment: which factory, under which gate, in which
position. The reasons for the gates are kept here, beside the gate, because each one cost a
failed turn to learn.

Every factory is imported inside its ``tools`` function, so importing this module costs nothing
and a toolset whose optional dependency is missing costs only itself.

``order`` reproduces the positions the two builders had (stage 107 changes no tool list). They
differ between the peers in three places (QGIS, the knowledge-base tools, ``request_capability``),
so those carry one number per peer.
"""
from __future__ import annotations

import logging
from dataclasses import replace
from typing import Any, Dict, List

from agent_runtime.plugins.builtin_phrases import PHRASES
from agent_runtime.plugins.manifest import ANALYZE, BOTH, CODE, OWN_LIMIT, Plugin, ToolFlags

logger = logging.getLogger(__name__)


def _graph():
    import agent_runtime.supervisor.graph as graph

    return graph


def _named(tools: Any, names: Any) -> List[Any]:
    wanted = set(names)
    return [t for t in tools if str(getattr(t, "name", "")) in wanted]


# --- gates ----------------------------------------------------------------------------------

def _files(ctx) -> bool:
    return ctx.has_files


def _no_files(ctx) -> bool:
    return not ctx.has_files


def _code_exec_on(ctx) -> bool:
    from agent_runtime.code_execution import is_code_exec_enabled

    return ctx.code_exec if ctx.code_exec is not None else is_code_exec_enabled()


# --- the persona's slots (stage 205) --------------------------------------------------------

def _slots(*names, when=None):
    """A ``prompt_slot`` filling *names* with their built-in text
    (``supervisor.prompts.PERSONA_SLOTS``), while ``when(ctx)`` holds when given."""
    def prompt_slot(name, ctx):
        if name not in names or (when is not None and not when(ctx)):
            return None
        from agent_runtime.supervisor import prompts

        if name == "display_files":
            # How a file reaches the user: a layer on the map, or a link with no map.
            from agent_runtime.client_profile import has_map

            return prompts.display_files_slot(has_map())
        return prompts.PERSONA_SLOTS[name]

    prompt_slot.__name__ = f"prompt_slot_{'_'.join(names)}"
    return prompt_slot


# --- tools ----------------------------------------------------------------------------------

def _skills(ctx):
    from agent_runtime.skills import default_skill_roots, make_skill_tools

    # The same workspace execute_code runs in (role "codeexec"), so a loaded skill's scripts are
    # in /work for the next run. Only while code execution is on: with it off there is no run to
    # carry them into.
    session = ctx.child_thread("codeexec") if (ctx.thread_id and _code_exec_on(ctx)) else None
    return make_skill_tools(skill_roots=_skill_roots_for_turn(ctx), workspace_session=session)


def _skill_roots_for_turn(ctx):
    """The deployment's skill roots, after the skills the signed-in caller installed (stage 115).

    Installed roots go FIRST because discovery lets a later root win a name: a skill shipped with
    the deployment must never be shadowed by one a user installed. The store refuses those names
    already; this holds even if a shipped skill takes a name after a user installed theirs. With
    nobody signed in (dev, demo, the plugin list) there is nothing installed."""
    from agent_runtime import identity, user_skills
    from agent_runtime.skills import default_skill_roots

    try:
        installed = user_skills.installed_roots(identity.personal_user())
    except Exception:  # noqa: BLE001 - a broken store must not take the shipped skills down
        installed = []
    if not installed:
        return ctx.skill_roots
    return [*installed, *default_skill_roots(ctx.skill_roots)]


def _has_supervisor(ctx) -> bool:
    # A peer asks its supervisor for another peer. The single loop has neither.
    return not ctx.handles.get("single_loop")


def _request_capability(ctx):
    # The tool collects into a list its peer reads after the run, so the list goes back
    # through the context.
    tool, requests = _graph()._make_request_tool()
    ctx.handles["capability_requests"] = requests
    return [tool]


def _qgis(ctx):
    from agent_runtime.langchain_granular_tools import make_langchain_qgis_tools

    return make_langchain_qgis_tools()


def _kb(ctx):
    # The knowledge-base tools a code-writing peer holds, so it can find that the platform
    # already has a callable method for the step it is about to re-implement. The code peer
    # also keeps web search and fetch. Empty under ablation or for a chat-only client
    # (`_peer_kb_tools`).
    from agent_runtime.langchain_granular_tools import make_langchain_granular_tools

    kb = _graph()._peer_kb_tools()
    if ctx.peer == "code":
        return _named(make_langchain_granular_tools(
            enabled_search_methods=sorted(kb | {"web_search"})), kb | {"web_search", "web_fetch"})
    return _named(make_langchain_granular_tools(enabled_search_methods=sorted(kb)), kb)


def _mcp(ctx):
    from agent_runtime.langchain_mcp_tools import make_langchain_mcp_tools

    return make_langchain_mcp_tools(include_modules=ctx.mcp_modules or ["spatial_analysis_tools"])


def _geo_analysis(ctx):
    from extractors.geo_handles import make_geo_analysis_tools

    return make_geo_analysis_tools()


def _geocode(ctx):
    # Agent-side, because the code sandbox has no network.
    from agent_runtime.langchain_granular_tools import make_langchain_geocode_tools

    return make_langchain_geocode_tools()


def _osm(ctx):
    # Features by KIND in an area, written to a file the peer can measure against. Not gated on
    # an upload, for the reason admin_boundary is not: it produces its own input. Without it,
    # "schools within 1 mile of this box" was 27 geocoding calls of remembered names (stage 38).
    from agent_runtime.langchain_granular_tools import make_langchain_osm_tools

    return make_langchain_osm_tools()


def _staging(ctx):
    # The role must match execute_code's: staged files and the sandbox share one workspace.
    from agent_runtime.langchain_granular_tools import make_langchain_staging_tools

    return make_langchain_staging_tools(session_id=ctx.child_thread("codeexec"))


def _admin_boundary(ctx):
    # Never gated on an upload: not needing one is the point of the tool. It once sat inside
    # the files gate, and "the boundary of Urbana" became a rectangle on every model tried.
    from agent_runtime.admin_boundary_tools import make_admin_boundary_tools

    return make_admin_boundary_tools()


def _map_delivery(ctx):
    # With nothing attached, only the two tools that put a layer on the map from geometry the
    # peer already holds. The rest of the factory needs a vector file, and binding all of it
    # cost ~1,479 schema tokens a turn against ~299.
    from agent_runtime.langchain_geo_tools import make_langchain_geo_tools

    return _named(make_langchain_geo_tools(default_input_file_ids=None),
                  {n for n, f in TOOL_FLAGS.items() if f.map_delivery})


def _conversation_files(ctx):
    # The conversation's own file listing. Files get created without an upload (a boundary, an
    # embedding, a plot), and that is when "what have you saved?" is asked.
    from agent_runtime.langchain_file_tools import make_conversation_file_tools

    return make_conversation_file_tools()


def _conversation_files_when(ctx) -> bool:
    # The analyze peer's full file toolset carries this tool when a file is attached; the code
    # peer has no other copy.
    return ctx.peer == "code" or not ctx.has_files


def _file_tools(ctx):
    from agent_runtime.langchain_file_tools import make_langchain_file_tools

    return make_langchain_file_tools()


def _geo_vector(ctx):
    # A CSV cannot be reprojected, and a tool that cannot work is worse to offer than one that
    # is merely irrelevant: when every upload is tabular, the tools that need a vector file go.
    from agent_runtime.langchain_geo_tools import make_langchain_geo_tools

    tools = list(make_langchain_geo_tools(default_input_file_ids=ctx.file_ids_or_none()))
    if _graph()._uploads_are_tabular_only(ctx.file_ids_or_none()):
        needs_vector = {name for name, flags in GEO_VECTOR_FLAGS.items() if flags.vector_only}
        tools = [t for t in tools if str(getattr(t, "name", "")) not in needs_vector]
    return tools


def _overlay(ctx):
    from agent_runtime.analysis_overlay_tools import make_overlay_tools

    return make_overlay_tools(default_input_file_ids=ctx.file_ids_or_none())


def _aggregate(ctx):
    from agent_runtime.analysis_aggregate_tools import make_aggregate_tools

    return make_aggregate_tools(default_input_file_ids=ctx.file_ids_or_none())


def _temporal(ctx):
    from agent_runtime.analysis_temporal_tools import make_temporal_tools

    return make_temporal_tools(default_input_file_ids=ctx.file_ids_or_none())


def _spatial_stats(ctx):
    from agent_runtime.analysis_spatial_stats_tools import make_spatial_stats_tools

    return make_spatial_stats_tools(default_input_file_ids=ctx.file_ids_or_none())


def _rs_embed(ctx):
    # Not gated on files: the region can come from the map's Region tool or a place name.
    from agent_runtime.rs_embed_tools import make_rs_embed_tools

    return make_rs_embed_tools(default_input_file_ids=ctx.file_ids_or_none())


#: The terrain tools whose results are drawn on the map, which its panel's map buttons act on.
_TERRAIN_LAYER_TOOLS = ["dem_for_region", "terrain_derivative", "inundation_at_level"]


def _terrain(ctx):
    # Same footing as the embeddings: the region can be a box, a point, or a boundary this turn
    # just fetched.
    from agent_runtime.terrain_tools import make_terrain_tools

    return make_terrain_tools(default_input_file_ids=ctx.file_ids_or_none())


def _rs_embed_zonal(ctx):
    # Not gated on files either: admin_boundary can produce the polygon layer mid-turn, and a
    # gate here would hide the tool that consumes it.
    from agent_runtime.rs_embed_tools import make_rs_embed_zonal_tools

    return make_rs_embed_zonal_tools(default_input_file_ids=ctx.file_ids_or_none())


def _rs_embed_zonal_before_tool(call, ctx):
    # On its number of tiles, a large sweep is the user's to approve and a very large one refused (stage 381).
    if call.get("name") != "embed_zones":
        return None
    from agent_runtime import zone_sweeps
    from agent_runtime.plugins.host import Decision

    found = zone_sweeps.before_tool(call)
    return Decision(*found) if found else None


def _code_exec(ctx):
    # One workspace per conversation, shared by both peers and by the staging tools: the role
    # string is the key, and deployed conversations already use it.
    from agent_runtime.langchain_exec_tools import make_code_execution_tools

    return make_code_execution_tools(default_input_file_ids=ctx.file_ids_or_none(),
                                     session_id=ctx.child_thread("codeexec"))


def _public_data(ctx):
    # Public data reaches the code through the agent, not through a network in the sandbox. The
    # factory binds nothing unless AGENT_PUBLIC_FETCH is on, and counts fetches per turn.
    from agent_runtime.public_data_tools import make_public_data_tools

    return make_public_data_tools()


def _public_data_note(call, result, ctx):
    """After code that looked for a network in the sandbox: how its data can get there (stage 368)."""
    from agent_runtime import code_execution, public_data_tools

    if not public_data_tools.is_enabled() or code_execution.went_without(result) != "network":
        return None
    return ("fetch_public_data downloads a file from the public sources that it lists into this conversation, "
            "and code reads it from there (execute_code's input_files). It needs no approval.")


def _map_control(ctx):
    from agent_runtime.map_control import make_map_control_tools

    return make_map_control_tools()


def _map_control_when(ctx) -> bool:
    # Only when the client sent the map's layers: an older client, a chat-only caller and the
    # harness send none, and a tool acting on a map nobody described could only guess.
    from agent_runtime import map_control

    return map_control.offered()


def _user_plugins(ctx):
    """The sandboxed tool plugins the signed-in caller installed (stage 121), each a tool whose
    code runs in the sandbox, in the conversation's workspace."""
    from agent_runtime import identity, sandboxed_plugins, user_skills

    session = ctx.child_thread("codeexec") if ctx.thread_id else None
    tools = []
    for record, files in user_skills.installed_plugins(identity.personal_user()):
        if not record.get("tool"):
            continue  # hooks only (stage 123): it guards or checks, and binds no tool
        try:
            tools.append(sandboxed_plugins.make_tool(record, files, session))
        except Exception:  # noqa: BLE001 - one broken plugin must not take the turn's tools down
            logger.warning("user plugin %s could not be built", record.get("id"), exc_info=True)
    return tools


def _user_plugins_when(ctx) -> bool:
    # Code execution on, and a signed-in caller with a tool plugin installed: a turn with none
    # binds nothing here, and its plan is the one it always was.
    if not _code_exec_on(ctx):
        return False
    from agent_runtime import identity, user_skills

    try:
        return user_skills.has_installed_plugins(identity.personal_user())
    except Exception:  # noqa: BLE001
        return False


def _create_mode_tools(ctx):
    from agent_runtime.create_mode import make_create_tools

    return make_create_tools(ctx.child_thread("codeexec") if ctx.thread_id else None, ctx.thread_id)


def _create_mode_on(ctx) -> bool:
    # Only the user enters create mode (the request's createMode); never a subagent; and a draft is
    # tested in the sandbox, so code execution must be on.
    from agent_runtime import create_mode

    return create_mode.on() and _code_exec_on(ctx) and int(getattr(ctx, "depth", 0) or 0) == 0


def _create_mode_note(ctx):
    # Asked only while the gate above is open, so the note and the draft tools arrive together.
    from agent_runtime import create_mode

    return create_mode.NOTE


def _create_mode_check(turn):
    from agent_runtime import create_mode

    return create_mode.unstored_submit(turn)


def _subagents(ctx):
    from agent_runtime.subagents import make_subagent_tools

    return make_subagent_tools(ctx)


def _subagents_on(ctx) -> bool:
    from agent_runtime import subagents

    return subagents.enabled() and int(getattr(ctx, "depth", 0) or 0) == 0


def _ask_user(ctx):
    from agent_runtime.ask_user import make_ask_user_tools

    return make_ask_user_tools(ctx.thread_id)


def _ask_user_on(ctx) -> bool:
    from agent_runtime import ask_user

    return ask_user.enabled()


def _rules_before_tool(call, ctx):
    from agent_runtime import rules
    from agent_runtime.plugins.host import Decision

    found = rules.tool_verdict(call.get("name"), call.get("args"), rules.rules_for_turn())
    return Decision(found["verdict"], found["reason"]) if found else None


def _rules_answer_check(turn):
    from agent_runtime import rules

    return rules.answer_observation(turn, rules.rules_for_turn())


def _user_hooks_before_tool(call, ctx):
    from agent_runtime import sandboxed_hooks
    from agent_runtime.plugins.host import Decision

    found = sandboxed_hooks.before_tool(call, ctx)
    return Decision(found[0], found[1], f"user_hooks:{found[2]}") if found else None


def _user_hooks_answer_check(turn, ctx):
    from agent_runtime import sandboxed_hooks

    return sandboxed_hooks.answer_check(turn, ctx)


def _compute_env_tools(ctx):
    from agent_runtime import compute_env

    return compute_env.make_tools()


def _compute_env_when(ctx) -> bool:
    # Code runs have network to widen (the deployment's egress is on) and there is a signed-in
    # user whose environment it is.
    from agent_runtime import compute_env, identity

    try:
        return compute_env.ceiling() != "off" and identity.personal_user() is not None
    except Exception:  # noqa: BLE001
        return False


def _compute_env_before_tool(call, ctx):
    # The agent never adds a host itself: every request goes to the user on an approval card,
    # bound to that exact call (stage 108).
    if call.get("name") != "request_network_host":
        return None
    from agent_runtime import compute_env
    from agent_runtime.plugins.host import Decision

    return Decision("ask", compute_env.approval(call))


def _compute_env_note(ctx):
    # Empty unless the user's runs carry keys or GET only (stage 294), so other turns' prompts
    # are the bytes they were.
    from agent_runtime import compute_env

    try:
        return compute_env.keys_note()
    except Exception:  # noqa: BLE001
        return ""


def _stand_in_check(turn):
    from agent_runtime import single_loop

    return single_loop.stand_in_check(turn)


def _unified_retrieval(ctx):
    # One agent, one tool list: the retrieval set the search peer owns, folded in.
    from agent_runtime.langchain_granular_tools import make_langchain_granular_tools

    return make_langchain_granular_tools(include_file_tools=False, enabled_search_methods=ctx.enabled_search_methods)


# Needs a vector file to do anything. add_map_layer and render_map_image are deliberately absent:
# they work from geometry the peer already holds.
# The remote-sensing tools whose every call goes to the rs-embed service (stage 143). Not
# align_embedding_colors, which recolours packages already in the file store, and not
# fit_zone_model, whose fit runs in this process. One that computes may take minutes, and has the
# client's own limit for each request (RS_EMBED_TIMEOUT_S).
RS_EMBED_SERVICE_FLAGS = {
    **{name: ToolFlags(service="rs_embed") for name in (
        "list_embedding_models", "list_prediction_heads", "list_embedding_packages")},
    **{name: ToolFlags(service="rs_embed", timeout_s=OWN_LIMIT) for name in (
        "embed_region", "segment_region", "embedding_change", "compare_regions",
        "predict_for_region", "predict_from_package")}}

GEO_VECTOR_FLAGS = {name: ToolFlags(vector_only=True) for name in
                     ("inspect_vector", "reproject_vector", "vector_spatial_join",
                      "vector_to_geojson")}

# QGIS works in a container that is killed at the call's own timeout_sec (stage 370).
_QGIS_TOOLS = ("qgis_processing_help", "qgis_processing_run", "qgis_metric_buffer",
               "pyqgis_layer_summary", "qgis_map_image")

# What the host does with a tool's result, declared once per tool (stage 204). These replaced
# seven sets of names in supervisor/graph.py and client_profile.py. A tool two plugins bind takes
# its flags from here in both (``_flags``), so the two cannot disagree; the parity test holds
# the sets these give to the ones they replaced.
_MAP_TOOL = ToolFlags(map_only=True, map_delivery=True, map_layer=True)
_SEARCH = ToolFlags(retrieval=True, ledger_search=True)
# Not for a chat-only client: graph, knowledge-base and web hits do not fit its cards (stage 71).
_OFF_PLATFORM_SEARCH = ToolFlags(retrieval=True, ledger_search=True, chat_only_blocked=True)
_GRAPH = replace(_OFF_PLATFORM_SEARCH, service="graph")
_KB_SEARCH = ToolFlags(retrieval=True, ledger_search=True, kb_source=True, chat_only_blocked=True)
_KB_METHOD = ToolFlags(retrieval=True, method_source=True, kb_source=True, chat_only_blocked=True)
TOOL_FLAGS = {
    "add_map_layer": _MAP_TOOL,
    "add_raster_layer": _MAP_TOOL,
    "admin_boundary": ToolFlags(map_layer=True, service="census"),
    # Its own limit: six mirrors, each asked for as long as the query itself may take.
    "overpass_search": ToolFlags(ledger_search=True, map_layer=True, chat_only_blocked=True, timeout_s=OWN_LIMIT),
    "keyword_search": replace(_SEARCH, service="search"),
    "semantic_search": replace(_SEARCH, service="search embedding"),
    "opengeodata_search": _SEARCH,
    "spatial_search": ToolFlags(retrieval=True, ledger_search=True, map_layer=True, service="search"),
    "neo4j_search": _GRAPH,
    "neo4j_get_element_by_id": _GRAPH,
    "neo4j_explore_related_nodes": _GRAPH,
    "web_search": _OFF_PLATFORM_SEARCH,
    "web_fetch": ToolFlags(ledger_search=True, chat_only_blocked=True),
    "agent_kb_search": _KB_SEARCH,
    "get_kb_block": _KB_SEARCH,
    "kb_method_search": _KB_METHOD,
    "get_method_contract": _KB_METHOD,
    **RS_EMBED_SERVICE_FLAGS,
    "embed_region": ToolFlags(service="rs_embed", map_layer=True, timeout_s=OWN_LIMIT),
    "embed_zones": ToolFlags(service="rs_embed", map_layer=True, timeout_s=OWN_LIMIT),
    "fit_zone_model": ToolFlags(map_layer=True),
    "dem_for_region": ToolFlags(service="elevation"),
    **{name: ToolFlags(timeout_s=OWN_LIMIT) for name in _QGIS_TOOLS},
}


def _flags(*names: str) -> Dict[str, ToolFlags]:
    return {name: TOOL_FLAGS[name] for name in names}


_KB_TOOLS = ("agent_kb_search", "get_kb_block", "kb_method_search", "get_method_contract")
_RETRIEVAL_SET = ("keyword_search", "semantic_search", "opengeodata_search", "spatial_search",
                  "neo4j_search", "neo4j_get_element_by_id", "neo4j_explore_related_nodes",
                  "web_search", "web_fetch", "overpass_search", "admin_boundary") + _KB_TOOLS


def builtin_plugins() -> List[Plugin]:
    """A fresh list of manifests. Each call returns new objects, so two registries never share
    one (pluggy marks the functions; the manifests hold no other state)."""
    return [
        # The code peer lists its skill tools first. The analyze peer's arrive last: for a
        # preloaded list `prepare_peer_tools` appended them, and this keeps that position.
        Plugin(id="skills", describe=PHRASES["skills"], peers=BOTH, order={"code": 10, "analyze": 230}, tools=_skills,
               factory="make_skill_tools",
               summary="loading packaged skills: step-by-step instructions for particular "
                       "analyses",
               summary_order=170, requires_skills=True),
        Plugin(id="request_capability", describe=PHRASES["request_capability"], peers=BOTH, order={"analyze": 70, "code": 20},
               tools=_request_capability, when=_has_supervisor,
               about="lets a peer ask the supervisor for another peer's help",
               enabled_by="the supervisor's peers only; the single loop has no supervisor to ask"),
        Plugin(id="qgis", describe=PHRASES["qgis"], peers=BOTH, order={"analyze": 10, "code": 75}, tools=_qgis,
               factory="make_langchain_qgis_tools", flags=_flags(*_QGIS_TOOLS),
               prompt_slot=_slots("qgis_intro", "basemaps", "metric_buffer"), summary="QGIS/PyQGIS processing algorithms",
               summary_order=100),
        Plugin(id="kb", describe=PHRASES["kb"], peers=BOTH, order={"analyze": 20, "code": 30}, tools=_kb,
               factory="make_langchain_granular_tools",
               flags=_flags(*_KB_TOOLS, "web_search", "web_fetch"),
               summary="retrieving datasets, publications and notebooks",
               extraction_summary=("the extracted method library — callable functions from "
                                   "platform elements with their contracts and pinned import "
                                   "lines"),
               summary_order=130),
        Plugin(id="mcp", peers=ANALYZE, order=30, tools=_mcp, yields=True,
               when=lambda ctx: bool(ctx.include_mcp_tools),
               enabled_by="a request's includeMcpTools, else AGENT_INCLUDE_MCP_TOOLS (on by "
                          "default); its tools are whatever the MCP server lists",
               factory="make_langchain_mcp_tools",
               summary="external MCP tools, including a live QGIS instance", summary_order=200),
        Plugin(id="geo_analysis", describe=PHRASES["geo_analysis"], peers=ANALYZE, order=40, tools=_geo_analysis,
               factory="make_geo_analysis_tools", prompt_slot=_slots("heatmap_example"), summary="general GIS and geospatial analysis",
               summary_order=180),
        Plugin(id="geocode", describe=PHRASES["geocode"], peers=BOTH, order=50, tools=_geocode,
               factory="make_langchain_geocode_tools",
               prompt_slot=_slots("geocode", "place_names"),
               summary="geocoding a place name or address to coordinates, and naming the place "
                       "at coordinates",
               summary_order=10),
        Plugin(id="osm", describe=PHRASES["osm"], peers=BOTH, order=60, tools=_osm, factory="make_langchain_osm_tools",
               flags=_flags("overpass_search"),
               summary="finding real-world features of a kind inside an area from live "
                       "OpenStreetMap (schools, hospitals, parks, rivers, roads) as a file to "
                       "measure against",
               summary_order=20),
        Plugin(id="staging", describe=PHRASES["staging"], peers=CODE, order=65, tools=_staging,
               factory="make_langchain_staging_tools",
               summary="staging a platform dataset into the code sandbox (by element id or URL) "
                       "so extracted loaders and methods can read it",
               summary_order=180, requires_extraction=True),
        Plugin(id="admin_boundary", describe=PHRASES["admin_boundary"], peers=BOTH, order=80, tools=_admin_boundary,
               factory="make_admin_boundary_tools",
               flags=_flags("admin_boundary"),
               summary="fetching an administrative boundary (city, county, state, census tract) "
                       "as real geometry",
               summary_order=30),
        Plugin(id="map_delivery", describe=PHRASES["map_delivery"], peers=BOTH, order=90, tools=_map_delivery, when=_no_files,
               factory="make_langchain_geo_tools",
               about="putting a vector or raster result on the map when no file is attached "
                     "(with a file, the vector toolset carries these two tools)",
               flags=_flags("add_map_layer", "add_raster_layer")),
        # Not idempotent: 'list' after a 'hide' must read the map as it is now, so an identical
        # call is never answered from the turn's log. Map-only: a chat-only turn has no map.
        # No factory, like ask_user: it is not a capability to route work by, and the decider is
        # not told of it. The loop that has a map in hand binds it.
        Plugin(id="map_control", describe=PHRASES["map_control"], peers=BOTH, order=95, tools=_map_control, when=_map_control_when,
               flags={"map_action": ToolFlags(map_only=True, idempotent=False)},
               about="showing, hiding, removing, renaming, reordering and zooming to the layers "
                     "already on the user's map",
               enabled_by="the map UI, which sends the map's layers with each request"),
        Plugin(id="conversation_files", describe=PHRASES["conversation_files"], peers=BOTH, order=100, tools=_conversation_files,
               when=_conversation_files_when, factory="make_conversation_file_tools",
               prompt_slot=_slots("conversation_files"),
               summary="listing the files this conversation has produced", summary_order=140),
        Plugin(id="file_tools", describe=PHRASES["file_tools"], peers=ANALYZE, order=110, tools=_file_tools, when=_files,
               factory="make_langchain_file_tools",
               # Its toolset carries list_conversation_files while a file is attached, which is
               # when conversation_files' own gate closes.
               prompt_slot=_slots("conversation_files", when=_files),
               summary="reading and writing uploaded files",
               summary_order=190),
        Plugin(id="geo_vector", describe=PHRASES["geo_vector"], peers=BOTH, order=120, tools=_geo_vector, when=_files,
               factory="make_langchain_geo_tools",
               # The paragraph is for an uploaded file and says so: filled without one too, so the
               # persona's bytes do not move when a file is attached.
               prompt_slot=_slots("geo_vector", "display_files"),
               summary="vector inspection, plotting, reprojection and GeoJSON handling",
               summary_order=90,
               flags={**GEO_VECTOR_FLAGS, **_flags("add_map_layer", "add_raster_layer")}),
        Plugin(id="overlay", describe=PHRASES["overlay"], peers=BOTH, order=130, tools=_overlay, when=_files,
               factory="make_overlay_tools",
               summary="overlay, buffer, clip, dissolve and intersection", summary_order=50),
        Plugin(id="aggregate", describe=PHRASES["aggregate"], peers=BOTH, order=140, tools=_aggregate, when=_files,
               factory="make_aggregate_tools",
               summary="aggregating and summarising features by area or attribute",
               summary_order=60),
        Plugin(id="temporal", describe=PHRASES["temporal"], peers=BOTH, order=150, tools=_temporal, when=_files,
               factory="make_temporal_tools", summary="temporal analysis and change over time",
               summary_order=70),
        Plugin(id="spatial_stats", describe=PHRASES["spatial_stats"], peers=BOTH, order=160, tools=_spatial_stats, when=_files,
               factory="make_spatial_stats_tools",
               summary="spatial statistics, autocorrelation and clustering", summary_order=80),
        # Loud on failure: a NameError from a bad edit once removed all nine remote-sensing
        # tools, and the turn answered "I have no way to embed a region", which from outside
        # looked like the service being down.
        # Its panel is a widget the map UI ships: the operations, model chips and season logic are
        # too particular to say as elements. The manifest declares it, so the UI keeps no list of
        # plugin ids (stage 118).
        Plugin(id="rs_embed", describe=PHRASES["rs_embed"], peers=BOTH, order=170, tools=_rs_embed, loud=True,
               factory="make_rs_embed_tools", flags=_flags(*RS_EMBED_SERVICE_FLAGS),
               summary="remote-sensing foundation-model embeddings for a map region",
               summary_order=110,
               panel={"title": "Satellite embeddings", "slot": "composer",
                      "widget": "rs-embed-operations"}),
        # The first panel declared as elements (stage 118): two fields and buttons that put a
        # question built from them in the composer, for the user to read and send.
        Plugin(id="terrain", describe=PHRASES["terrain"], peers=BOTH, order=180, tools=_terrain, factory="make_terrain_tools",
               flags=_flags("dem_for_region"),
               summary="elevation and terrain: a DEM for a bounding box or shape, slope and "
                       "aspect, zonal statistics over a raster, inundation at a water level",
               summary_order=40,
               panel={"title": "Terrain", "slot": "composer", "elements": [
                   {"type": "text", "text": "Elevation from USGS 3DEP, for places in the United "
                                            "States."},
                   {"type": "input", "id": "place", "label": "Place",
                    "placeholder": "Urbana, Illinois"},
                   {"type": "choice", "id": "product", "label": "Show",
                    "options": [{"value": "hillshade", "label": "Hillshade"},
                                {"value": "slope", "label": "Slope"},
                                {"value": "aspect", "label": "Aspect"},
                                {"value": "elevation", "label": "Elevation"}],
                    "default": "hillshade"},
                   {"type": "button", "label": "Put it on the map", "action": "prompt",
                    "template": "Show the {product} of the terrain around {place} on the map."},
                   {"type": "button", "label": "Flood at 3 m", "action": "prompt",
                    "template": "Show which ground around {place} would be under water if the "
                                "water rose 3 m above its lowest point, on the map."},
                   # The first button that runs a tool directly, with no model step (stage 187):
                   # the call takes the agent's path (guards, turn log, ledger, the map's layer).
                   {"type": "text", "text": "Or straight from a point, without asking the agent:"},
                   {"type": "input", "id": "lat", "label": "Latitude", "placeholder": "40.11"},
                   {"type": "input", "id": "lon", "label": "Longitude", "placeholder": "-88.21"},
                   {"type": "button", "label": "Elevation here", "action": "tool",
                    "tool": "dem_for_region", "args": {"lat": "{lat}", "lon": "{lon}"}},
                   # What that press fetched, in the panel as well as on the map (stage 223).
                   {"type": "table", "tool": "dem_for_region", "label": "Elevation fetched",
                    "columns": [{"key": "min_m", "label": "Lowest (m)"},
                                {"key": "max_m", "label": "Highest (m)"},
                                {"key": "mean_m", "label": "Mean (m)"},
                                {"key": "ground_resolution_m", "label": "Pixel (m)"}]},
                   # Buttons that change layers already on the map (stage 221). The page applies
                   # them as it applies a press in the layer panel; nothing reaches the server.
                   # What is on the map, each with its switch (stage 226), above the buttons
                   # that act on all of them at once.
                   {"type": "layers", "label": "Terrain layers on the map",
                    "layers": {"tool": _TERRAIN_LAYER_TOOLS}},
                   {"type": "button", "label": "Only terrain", "action": "map",
                    "map": {"action": "show_only", "layers": {"tool": _TERRAIN_LAYER_TOOLS}}},
                   {"type": "button", "label": "Hide terrain", "action": "map",
                    "map": {"action": "hide", "layers": {"tool": _TERRAIN_LAYER_TOOLS}}},
               ]}),
        Plugin(id="rs_embed_zonal", describe=PHRASES["rs_embed_zonal"], peers=BOTH, order=190, tools=_rs_embed_zonal,
               factory="make_rs_embed_zonal_tools", before_tool=_rs_embed_zonal_before_tool,
               flags=_flags("embed_zones", "fit_zone_model"),
               summary="segmenting a region into look-alike zones from those embeddings",
               summary_order=120),
        Plugin(id="code_exec", describe=PHRASES["code_exec"], peers=BOTH, order=200, tools=_code_exec, when=_code_exec_on,
               enabled_by="AGENT_CODE_EXEC (on by default; 0 turns it off)",
               factory="make_code_execution_tools",
               # A run is killed at its own limit, which the operator sets (AGENT_CODE_EXEC_MAX_TIMEOUT).
               flags={"execute_code": ToolFlags(timeout_s=OWN_LIMIT)},
               prompt_slot=_slots("code_exec", "geometry_code", "display_files",
                                  when=_code_exec_on), summary="running code in a sandbox",
               summary_order=150),
        Plugin(id="public_data", describe=PHRASES["public_data"], peers=BOTH, order=210, tools=_public_data,
               factory="make_public_data_tools", result_note=_public_data_note,
               summary="downloading public data (Census boundaries and tables, USGS elevation, "
                       "OpenStreetMap) from approved sources as files for that code",
               summary_order=160, requires_flag="AGENT_PUBLIC_FETCH"),
        Plugin(id="unified_retrieval", describe=PHRASES["unified_retrieval"], peers=ANALYZE, order=220, tools=_unified_retrieval,
               when=lambda ctx: bool(ctx.unified), yields=True,
               factory="make_langchain_granular_tools",
               flags=_flags(*_RETRIEVAL_SET, *_QGIS_TOOLS),
               about="the search peer's retrieval tools, folded into the one agent that also "
                     "analyses",
               enabled_by="turns run as a unified agent or as the single loop; under the "
                          "default peers the search peer holds these tools"),
        # Users' own tools (stage 121): code that runs only in the sandbox, installed per user.
        # yields: a tool whose name is already bound is dropped, never a duplicate-name error.
        Plugin(id="user_plugins", peers=BOTH, order=245, tools=_user_plugins, when=_user_plugins_when,
               yields=True, flags={"*": ToolFlags(timeout_s=OWN_LIMIT)},     # each runs as a code run does
               about="tools the signed-in user installed, written by them or shared with them; "
                     "their code runs only in the sandbox",
               enabled_by="code execution, and a signed-in user who installed a tool plugin"),
        # Create mode (stage 122): drafting a tool plugin, only when the user switched it on.
        # None idempotent: each write, test and submit acts, and a read must see the latest write.
        Plugin(id="create_mode", describe=PHRASES["create_mode"], peers=BOTH, order=250, tools=_create_mode_tools, when=_create_mode_on,
               prompt_sections=_create_mode_note, turn_end_check=_create_mode_check, right="create",
               flags={**{name: ToolFlags(idempotent=False) for name in
                         ("plugin_draft_write", "plugin_draft_read", "plugin_gallery_search",
                          "plugin_draft_from_conversation", "plugin_source_repository",
                          "plugin_draft_start")},
                      # Both run the draft's tests in the sandbox, and open its page in a browser.
                      **{name: ToolFlags(idempotent=False, timeout_s=OWN_LIMIT) for name in
                         ("plugin_draft_test", "plugin_draft_submit")}},
               about="writing a tool plugin for the user: draft, test in the sandbox, submit as a "
                     "draft they read and install",
               enabled_by="code execution (a draft is tested in the sandbox); then each turn the "
                          "user switches it on with the composer's Create toggle"),
        # A child loop for long reading (stage 120). Off unless AGENT_SUBAGENTS is on; never at
        # depth 1, so a subagent cannot start another. Not idempotent: each call is a new run.
        Plugin(id="subagents", describe=PHRASES["subagents"], peers=ANALYZE, order=235, tools=_subagents, when=_subagents_on,
               # Every model and tool call of it has a limit, and so has the number of its steps.
               flags={"spawn_subagent": ToolFlags(idempotent=False, timeout_s=OWN_LIMIT)},
               about="handing long reading or searching to a subagent with its own context, "
                     "which reports back",
               enabled_by="AGENT_SUBAGENTS=1"),
        # Last in both lists, so switching it on moves no other tool. Off unless AGENT_ASK_USER
        # is on: a question costs the user a turn, and a caller with no user behind it can only
        # fail on one. Never answered from the turn's log: asking is its effect.
        Plugin(id="ask_user", describe=PHRASES["ask_user"], peers=BOTH, order=240, tools=_ask_user, when=_ask_user_on,
               flags={"ask_user": ToolFlags(idempotent=False)},
               about="asking the user one question, with up to four options, when only they "
                     "can settle something",
               enabled_by="AGENT_ASK_USER=1"),
        # A check, not a toolset: the first implementation of the `turn_end_check` hook. It
        # speaks only where the loop writes the final answer (agent_runtime/single_loop.py).
        # Rules written as data (stage 119): the deployment's file and each signed-in user's own.
        # A rule only restricts, so neither source can loosen the other.
        Plugin(id="rules", peers=BOTH, order=910, before_tool=_rules_before_tool,
               turn_end_check=_rules_answer_check,
               about="rules written as data: ask before or refuse a tool call whose arguments "
                     "match, or check that the answer mentions something after a tool ran",
               enabled_by="AGENT_RULES_FILE, and each signed-in user's own rules (Tools tab)"),
        # Each user's compute environment (stage 124): the agent may ask for one more host for the
        # user's code runs, and only the user's approval adds it.
        Plugin(id="compute_env", describe=PHRASES["compute_env"], peers=BOTH, order=255, tools=_compute_env_tools, when=_compute_env_when,
               before_tool=_compute_env_before_tool, prompt_sections=_compute_env_note,
               flags={"request_network_host": ToolFlags(idempotent=False)},
               about="asking the user to let their code runs reach one more public host; only "
                     "their approval adds it",
               enabled_by="code-run egress (AGENT_CODE_EXEC_EGRESS) and a signed-in user"),
        # Users' hooks (stage 123): guards and answer checks from plugins the signed-in user
        # installed, run in the sandbox. A guard that fails denies; a check that fails is silent.
        Plugin(id="user_hooks", peers=BOTH, order=920, before_tool=_user_hooks_before_tool,
               turn_end_check=_user_hooks_answer_check,
               about="guards and answer checks the signed-in user installed as plugins; their code "
                     "runs only in the sandbox",
               enabled_by="a signed-in user who installed a plugin with hooks"),
        Plugin(id="stand_in_answer", peers=BOTH, order=900, turn_end_check=_stand_in_check,
               about="a check on the finished answer: when it says the request cannot be met "
                     "and still gives a figure for a different question, the model gets one "
                     "retry",
               enabled_by="single-loop turns, where the loop writes the final answer"),
    ]
