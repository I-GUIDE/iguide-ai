"""The built-in plugins: which toolsets a loop binds for a turn, by gate (stage 107).

The sequences below are the two peers' binding orders, written out. They were held equal to the
hand-written builders they replaced over 248 combinations of files, client, flags and peer
(names, order, descriptions and argument schemas) before those builders were deleted. Each gate
has a reason, recorded beside it in ``agent_runtime/plugins/builtin.py``.
"""
import pytest

from agent_runtime import plugins
from agent_runtime.plugins import TurnContext
from agent_runtime.plugins.builtin import builtin_plugins

ANALYZE_NO_FILES = ["qgis", "kb", "geo_analysis", "geocode", "osm", "request_capability",
                    "admin_boundary", "map_delivery", "conversation_files", "rs_embed", "terrain",
                    "rs_embed_zonal", "code_exec", "public_data", "skills"]
ANALYZE_FILES = ["qgis", "kb", "geo_analysis", "geocode", "osm", "request_capability",
                 "admin_boundary", "file_tools", "geo_vector", "overlay", "aggregate", "temporal",
                 "spatial_stats", "rs_embed", "terrain", "rs_embed_zonal", "code_exec",
                 "public_data", "skills"]
CODE_NO_FILES = ["skills", "request_capability", "kb", "geocode", "osm", "staging", "qgis",
                 "admin_boundary", "map_delivery", "conversation_files", "rs_embed", "terrain",
                 "rs_embed_zonal", "code_exec", "public_data"]
CODE_FILES = ["skills", "request_capability", "kb", "geocode", "osm", "staging", "qgis",
              "admin_boundary", "conversation_files", "geo_vector", "overlay", "aggregate",
              "temporal", "spatial_stats", "rs_embed", "terrain", "rs_embed_zonal", "code_exec",
              "public_data"]


@pytest.fixture()
def registry():
    return plugins.PluginRegistry(builtin_plugins())


def plan(registry, peer, **ctx):
    ctx.setdefault("code_exec", True)
    return registry.plan(TurnContext(peer=peer, **ctx))


@pytest.mark.parametrize("peer,files,expected", [
    ("analyze", [], ANALYZE_NO_FILES), ("analyze", ["file_a"], ANALYZE_FILES),
    ("code", [], CODE_NO_FILES), ("code", ["file_a"], CODE_FILES),
])
def test_what_each_peer_binds_and_in_which_order(registry, peer, files, expected):
    assert plan(registry, peer, input_file_ids=files) == expected


def test_the_tools_that_make_their_own_input_are_never_gated_on_an_upload(registry):
    # admin_boundary sat inside the files gate once, and a city became a rectangle.
    for peer in ("analyze", "code"):
        open_gates = plan(registry, peer)
        for pid in ("admin_boundary", "osm", "geocode", "terrain", "rs_embed", "rs_embed_zonal"):
            assert pid in open_gates, f"{pid} is hidden from {peer} when nothing is attached"


def test_the_file_analysis_toolsets_need_a_file(registry):
    for pid in ("overlay", "aggregate", "temporal", "spatial_stats", "geo_vector"):
        assert pid not in plan(registry, "analyze") and pid in plan(registry, "analyze",
                                                                      input_file_ids=["f"])


def test_the_conversation_file_listing_is_bound_once_on_every_turn(registry):
    # analyze's full file toolset carries it when a file is attached; code has no other copy.
    assert "conversation_files" in plan(registry, "analyze")
    assert "conversation_files" not in plan(registry, "analyze", input_file_ids=["f"])
    assert "file_tools" in plan(registry, "analyze", input_file_ids=["f"])
    assert "conversation_files" in plan(registry, "code", input_file_ids=["f"])


def test_request_switches(registry):
    assert "code_exec" not in plan(registry, "analyze", code_exec=False)
    assert "mcp" in plan(registry, "analyze", include_mcp_tools=True)
    assert plan(registry, "analyze", unified=True)[-2:] == ["unified_retrieval", "skills"]
    assert "unified_retrieval" not in plan(registry, "code", unified=True)


def test_the_deployment_default_decides_code_execution_when_the_request_is_silent(registry, monkeypatch):
    for value, bound in (("0", False), ("1", True)):
        monkeypatch.setenv("AGENT_CODE_EXEC", value)
        assert ("code_exec" in registry.plan(TurnContext(peer="analyze"))) is bound


def test_sandbox_and_staging_share_one_workspace_key():
    # The role string is the key of the conversation's workspace: staged files and the sandbox
    # that reads them must name the same one.
    import inspect

    from agent_runtime.plugins import builtin

    for fn in (builtin._code_exec, builtin._staging):
        assert 'child_thread("codeexec")' in inspect.getsource(fn)


def test_a_tabular_upload_loses_only_the_tools_that_need_a_vector_file(monkeypatch):
    import agent_runtime.supervisor.graph as graph

    registry = plugins.PluginRegistry(builtin_plugins())
    seen = {}
    for tabular in (False, True):
        monkeypatch.setattr(graph, "_uploads_are_tabular_only", lambda ids, t=tabular: t)
        ctx = TurnContext(peer="analyze", input_file_ids=["file_a"], code_exec=False)
        seen[tabular] = {t.name for t in registry.resolve_tools(ctx)}
    assert seen[False] - seen[True] == set(graph._VECTOR_FILE_TOOLS)
    assert set(graph._VECTOR_FILE_TOOLS) == registry.tool_names_flagged("vector_only")


def test_no_two_built_in_plugins_bind_one_tool_name():
    # resolve_tools raises on a duplicate, so resolving every combination is the assertion.
    registry = plugins.PluginRegistry(builtin_plugins())
    for peer in ("analyze", "code"):
        for files in ([], ["file_a"]):
            for unified in (False, True):
                ctx = TurnContext(peer=peer, input_file_ids=files, code_exec=True,
                                  unified=unified, thread_id="t")
                tools = registry.resolve_tools(ctx)
                names = [t.name for t in tools]
                assert len(names) == len(set(names))


def test_the_capability_request_list_comes_back_through_the_context():
    ctx = TurnContext(peer="analyze", code_exec=False)
    tools = plugins.PluginRegistry(builtin_plugins()).resolve_tools(ctx)
    request = next(t for t in tools if t.name == "request_capability")
    request.invoke({"capability": "search", "reason": "need a dataset"})
    assert ctx.handles["capability_requests"] == [{"capability": "search",
                                                   "reason": "need a dataset"}]


def test_a_disabled_plugin_is_neither_bound_nor_described(monkeypatch):
    from agent_runtime import capability_registry

    monkeypatch.setenv("AGENT_PLUGINS_DISABLED", "terrain")
    plugins.reset_registry()
    try:
        assert "terrain" not in plugins.registry().plan(TurnContext(peer="analyze"))
        assert "elevation and terrain" not in capability_registry.describe("analyze")
    finally:
        monkeypatch.delenv("AGENT_PLUGINS_DISABLED")
        plugins.reset_registry()
    assert "elevation and terrain" in capability_registry.describe("analyze")


def test_a_profile_that_misspells_a_plugin_stops_at_first_use(monkeypatch):
    monkeypatch.setenv("AGENT_PLUGINS_DISABLED", "terrian")
    plugins.reset_registry()
    try:
        with pytest.raises(plugins.PluginError, match="terrian"):
            plugins.registry()
    finally:
        monkeypatch.delenv("AGENT_PLUGINS_DISABLED")
        plugins.reset_registry()


def test_the_supervisor_is_told_what_the_manifests_say():
    from agent_runtime.capability_registry import CAPABILITIES

    told = {peer: [t.factory for t in toolsets] for peer, toolsets in CAPABILITIES.items()}
    assert told["analyze"][:3] == ["make_langchain_geocode_tools", "make_langchain_osm_tools",
                                   "make_admin_boundary_tools"]
    assert "make_langchain_staging_tools" in told["code"]
    assert "make_langchain_staging_tools" not in told["analyze"]
    assert "make_langchain_mcp_tools" in told["analyze"] and "make_langchain_mcp_tools" not in told["code"]
