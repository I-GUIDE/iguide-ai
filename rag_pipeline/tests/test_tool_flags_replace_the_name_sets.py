"""The sets of tool names the host kept beside its code are flags on the tools now (stage 204).

The maintainer's item 5 (2026-12-04): "Add ToolFlags (for example map_delivery, map_layer,
retrieval, method_source, ledger_search) and read them with plugins.tools_flagged(), as the
chat-only filter already does. Hold it with a test: the sets derived from flags equal the old
hardcoded sets over the built-ins."

So this file holds the nine sets as they stood before the change, word for word, and compares
each with what the built-in manifests now give. A tool two plugins bind must be declared the same
way by both, or which flags it has would depend on which plugin a deployment loaded. And a
plugin's own tool takes part by declaring a flag, which the sets could not do: a Market plugin
that draws on the map was not a map-delivery tool to the map check, whatever it did."""
from __future__ import annotations

import collections
import json

import pytest

from agent_runtime import client_profile, plugins
from agent_runtime.supervisor import graph as g

# The sets as they were at 725e917, before stage 204.
OLD_KB_CODE_PEER_TOOLS = {"agent_kb_search", "get_kb_block", "kb_method_search",
                          "get_method_contract"}
OLD = {
    "_MAP_DELIVERY_TOOLS": {"add_map_layer", "add_raster_layer"},
    "_MAP_LAYER_TOOLS": {"add_map_layer", "add_raster_layer", "overpass_search",
                         "spatial_search", "embed_region", "embed_zones", "fit_zone_model",
                         "admin_boundary"},
    "_RETRIEVAL_TOOLS": {"keyword_search", "semantic_search", "spatial_search",
                         "opengeodata_search", "neo4j_search", "neo4j_explore_related_nodes",
                         "neo4j_get_element_by_id", "web_search", *OLD_KB_CODE_PEER_TOOLS},
    "_METHOD_TOOLS": {"kb_method_search", "get_method_contract"},
    "_LEDGER_SEARCH_TOOLS": {
        "keyword_search", "semantic_search", "neo4j_search", "neo4j_get_element_by_id",
        "neo4j_explore_related_nodes", "spatial_search", "opengeodata_search", "agent_kb_search",
        "get_kb_block", "overpass_search", "web_search", "web_fetch", "baseline_sweep",
        "web_fallback", "related_elements", "element_lookup", "popularity_ranking"},
    "_CODE_PEER_KB_TOOLS": OLD_KB_CODE_PEER_TOOLS,
    "_VECTOR_FILE_TOOLS": {"inspect_vector", "reproject_vector", "vector_spatial_join",
                           "vector_to_geojson"},
}
# The filter blocked these literals OR'd with what was already flagged (map_control's map_action,
# stage 117), so that union is what a turn saw.
OLD_CLIENT_PROFILE = {
    "MAP_ONLY_TOOLS": {"add_map_layer", "add_raster_layer"} | {"map_action"},
    "CHAT_ONLY_BLOCKED_TOOLS": {
        "neo4j_search", "neo4j_get_element_by_id", "neo4j_explore_related_nodes",
        "agent_kb_search", "get_kb_block", "kb_method_search", "get_method_contract",
        "web_search", "web_fetch", "overpass_search"},
}


@pytest.fixture(autouse=True)
def fresh_registry():
    plugins.reset_registry()
    yield
    plugins.reset_registry()


@pytest.mark.parametrize("name", sorted(OLD))
def test_each_set_the_graph_kept_is_what_the_flags_give(name):
    assert set(getattr(g, name)) == OLD[name]


@pytest.mark.parametrize("name", sorted(OLD_CLIENT_PROFILE))
def test_each_set_the_client_profile_kept_is_what_the_flags_give(name):
    assert set(getattr(client_profile, name)) == OLD_CLIENT_PROFILE[name]


def test_the_kb_tools_of_the_capability_registry_are_the_flagged_ones():
    from agent_runtime import capability_registry

    assert set(capability_registry.KB_CODE_PEER_TOOLS) == OLD_KB_CODE_PEER_TOOLS


def test_no_set_of_names_is_left_in_the_modules_that_kept_them():
    """The old names are read through each module's __getattr__, so a module-level literal
    under one of them would be a second record that a flag no longer moves."""
    import inspect

    from agent_runtime import capability_registry

    for module, names in ((g, OLD), (client_profile, OLD_CLIENT_PROFILE),
                          (capability_registry, {"KB_CODE_PEER_TOOLS": None})):
        for name in names:
            assert name not in vars(module), f"{module.__name__}.{name} is a literal again"
        src = inspect.getsource(module)
        for name in names:
            assert f"\n{name} = " not in src and f"\n{name}: " not in src, name


def _owners(monkeypatch):
    """{tool name: {plugin id: ToolFlags or None}} over every context a turn can have."""
    from agent_runtime.plugins import TurnContext

    monkeypatch.setenv("AGENT_EXTRACTION", "1")  # the method tools bind only with it
    out = collections.defaultdict(dict)
    for p in plugins.registry().plugins():
        if p.tools is None or p.id == "mcp":
            continue
        for peer in sorted(p.peers):
            for files in ([], ["file_000000000000"]):
                try:
                    tools = p.tools(TurnContext(peer=peer, unified=True, input_file_ids=files))
                except Exception:  # noqa: BLE001 - a plugin that cannot build here binds nothing
                    continue
                for t in tools or []:
                    out[str(t.name)][p.id] = p.flags.get(str(t.name))
    return out


def test_a_tool_two_plugins_bind_is_declared_the_same_way_by_both(monkeypatch):
    """add_map_layer is bound by map_delivery and by geo_vector; web_search by kb and by the
    single loop's retrieval set. A flag only one of them declared would leave the tool unflagged
    in a deployment that loaded the other alone: a chat-only turn would be offered it."""
    owners = _owners(monkeypatch)
    assert {"map_delivery", "geo_vector"} <= set(owners["add_map_layer"])
    assert {"kb", "unified_retrieval"} <= set(owners["web_search"])
    flagged = {name for name, by in owners.items() if any(f is not None for f in by.values())}
    differ = {name: by for name, by in owners.items()
              if name in flagged and len(set(by.values())) > 1}
    assert not differ, differ


def test_every_name_in_a_set_is_a_tool_some_plugin_binds(monkeypatch):
    owners = _owners(monkeypatch)
    for name in ("_MAP_DELIVERY_TOOLS", "_MAP_LAYER_TOOLS", "_RETRIEVAL_TOOLS", "_METHOD_TOOLS",
                 "_CODE_PEER_KB_TOOLS", "_VECTOR_FILE_TOOLS"):
        assert set(getattr(g, name)) <= set(owners), name
    assert set(g._LEDGER_SEARCH_TOOLS) - set(owners) == set(g._LEDGER_SEARCH_SOURCES), \
        "only the frozen search peer's source names are not tools"


# --- a plugin's own tool takes part by declaring a flag -------------------------------------


@pytest.fixture()
def a_drawing_plugin(monkeypatch):
    from langchain_core.tools import tool

    from agent_runtime.plugins import builtin
    from agent_runtime.plugins.manifest import BOTH, Plugin, ToolFlags

    @tool
    def draw_flood_extent(place: str) -> str:
        """Draws the flood extent of a place on the map."""
        return "{}"

    @tool
    def search_flood_reports(query: str) -> str:
        """Searches flood reports."""
        return "{}"

    real = builtin.builtin_plugins
    monkeypatch.setattr(builtin, "builtin_plugins", lambda: [*real(), Plugin(
        id="flood_maps", peers=BOTH, order=990,
        tools=lambda ctx: [draw_flood_extent, search_flood_reports],
        about="a plugin added for this test",
        flags={"draw_flood_extent": ToolFlags(map_only=True, map_delivery=True, map_layer=True),
               "search_flood_reports": ToolFlags(retrieval=True, ledger_search=True,
                                                 chat_only_blocked=True)})])
    plugins.reset_registry()
    yield


def test_a_plugins_drawing_tool_counts_for_the_map_check(a_drawing_plugin):
    """The map plugin's check asks whether the loop could deliver a layer at all. With the
    name sets, a plugin's own drawing tool never could, so an answer claiming a layer it had
    not drawn went unchecked."""
    from agent_runtime.plugins.packages.map import map_claim_check

    assert "draw_flood_extent" in g._MAP_DELIVERY_TOOLS
    assert "draw_flood_extent" in g._MAP_LAYER_TOOLS
    turn = {"tools_bound": ["draw_flood_extent"], "answer": "The flood extent layer is on the map.",
            "tool_calls": [], "tool_results": []}

    class Ctx:
        handles = {"single_loop": True}

    assert map_claim_check(turn, Ctx()) == g._MAP_NOT_DELIVERED_OBSERVATION


def test_a_plugins_search_tool_is_evidence_and_a_ledger_search(a_drawing_plugin):
    hit = {"title": "1993 Mississippi flood report", "url": "https://example.org/r",
           "abstract": "Levee failures along the river."}
    docs = g._evidence_from_artifacts({"tool_results": [
        {"name": "search_flood_reports", "tool_call_id": "c1",
         "content": json.dumps({"results": [hit], "count": 1})}]})
    assert [d.get("title") for d in docs if isinstance(d, dict)] == [hit["title"]] or any(
        "1993 Mississippi" in json.dumps(d, default=str) for d in docs)
    assert "search_flood_reports" in g._LEDGER_SEARCH_TOOLS


def test_a_plugins_flagged_tools_leave_a_chat_only_turn(a_drawing_plugin):
    assert "draw_flood_extent" in client_profile.MAP_ONLY_TOOLS
    assert "search_flood_reports" in client_profile.CHAT_ONLY_BLOCKED_TOOLS
