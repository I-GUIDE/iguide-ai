"""Stage 322: every tool call is sent with what it is doing, in words, from the plugin that binds
the tool (``agent_runtime/tool_phrases.py``, ``Plugin.describe``).

The page used to build those words from its own table, which had to list every tool. The notebook
plugin came later and was missing, so its steps read ``Notebook read · "file_0edebcffbb03"``
(stage 321). These tests hold the contract: each bound tool has a phrase from its own plugin, a
file is named only for a caller who may read it, and nothing here can cost the call.
"""
from __future__ import annotations

import pytest

from agent_runtime import tool_phrases as tp
from agent_runtime.plugins import builtin, catalog
from agent_runtime.plugins.host import PluginRegistry, registry
from agent_runtime.plugins.manifest import ANALYZE, Plugin, PluginError

FILES = {"file_885af7d38fd5": {"filename": "buildings.geojson"},
         "file_2437c7f294d7": {"filename": "a.ipynb"}}


@pytest.fixture
def files(monkeypatch):
    """get_file_record as the owner check answers it: a record for the caller's own ids only."""
    monkeypatch.setattr("agent_runtime.file_store.get_file_record", lambda fid: FILES.get(fid))


# Tools whose plugin's gate is closed in the test configuration, so the catalog lists none of
# them. Named here, each with its plugin, so they are held to the same rule.
GATED = {
    "qgis": ["qgis_processing_help", "qgis_processing_run", "qgis_metric_buffer", "qgis_map_image",
             "pyqgis_layer_summary"],
    "staging": ["stage_url", "stage_element", "list_staged_inputs"],
    "kb": ["kb_method_search", "get_method_contract"],
    "public_data": ["fetch_public_data"],
    "subagents": ["spawn_subagent"],
    "ask_user": ["ask_user"],
    "compute_env": ["request_network_host"],
    "platform_jupyter": ["notebook_test_on_platform", "hub_files", "hub_fetch", "hub_save",
                         "hub_sendable", "hub_manage", "hub_read", "hub_write", "hub_edit",
                         "hub_shell", "hub_kernels", "hub_run_code", "hub_conda_kernel"],
    "look_at_image": ["look_at_image"],
    "paper_search": ["paper_search"],
}
# Tools whose names are not ours to know: whatever an MCP server lists, and users' own tools.
UNDESCRIBED = {"mcp", "user_plugins"}


def _bound() -> dict:
    """``{plugin: [tool names]}`` as the plugin list reports what each plugin binds."""
    out: dict = {}
    for row in (catalog.describe() or {}).get("plugins", []):
        names = [t["name"] if isinstance(t, dict) else t for t in row.get("tools", [])]
        out[row["id"]] = names
    for plugin_id, names in GATED.items():
        out.setdefault(plugin_id, [])
        out[plugin_id] = sorted(set(out[plugin_id]) | set(names))
    return out


def test_every_bound_tool_is_described_by_its_own_plugin():
    reg = registry()
    missing = []
    for plugin_id, names in _bound().items():
        if plugin_id in UNDESCRIBED or plugin_id not in {p.id for p in reg.plugins()}:
            continue
        describe = reg.get(plugin_id).describe
        for name in names:
            said = describe(name, {}, lambda v: str(v)) if describe else None
            if not said:
                missing.append(f"{plugin_id}.{name}")
    assert not missing, ("each plugin describes the tools it binds (Plugin.describe, stage 322); "
                         f"undescribed: {missing}")


def test_a_plugin_answers_only_for_its_own_tools():
    reg = registry()
    for plugin in reg.plugins():
        if plugin.describe is None:
            continue
        assert plugin.describe("not_a_tool_anyone_binds", {}, str) is None, plugin.id


def test_the_bound_list_is_not_empty():
    # Guards the test above against passing because the catalog returned nothing.
    assert sum(len(v) for v in _bound().values()) >= 100


@pytest.mark.parametrize("tool,args,want", [
    ("notebook_read", {"path": "file_2437c7f294d7"}, "Reading the notebook a.ipynb"),
    ("notebook_edit", {"path": "a.ipynb", "action": "replace", "index": 2}, "Editing cell 3 of the notebook a.ipynb"),
    ("notebook_edit", {"path": "a.ipynb", "action": "delete", "index": 0}, "Deleting cell 1 of the notebook a.ipynb"),
    ("notebook_edit", {"path": "a.ipynb", "action": "insert"}, "Adding a cell at the end of the notebook a.ipynb"),
    ("notebook_execute", {"path": "a.ipynb", "cells": "2-5"}, "Running cells 3–6 of the notebook a.ipynb"),
    ("notebook_run", {"path": "a.ipynb", "upto": 6}, "Running the notebook a.ipynb up to cell 7"),
    ("inspect_vector", {"file_id": "file_885af7d38fd5"}, "Inspecting buildings.geojson"),
    ("vector_spatial_join", {"left_file_id": "file_885af7d38fd5", "right_file_id": "file_2437c7f294d7",
                             "predicate": "intersects"},
     "Joining buildings.geojson with a.ipynb (intersects)"),
    ("execute_code", {"purpose": "To count hotels."}, "Executing code to count hotels"),
    ("execute_code", {"code": "import x\n# Walk each block\nx = 1"}, "Executing code: Walk each block"),
    ("overpass_search", {"feature": "hotels", "place": "Waikiki"}, "Searching OpenStreetMap for hotels in Waikiki"),
    ("web_search", {"query": "shapely prepare"}, "Searching the web for “shapely prepare”"),
    ("map_action", {"action": "hide", "layers": ["schools"]}, "Hiding schools"),
    ("hub_shell", {"command": "ls"}, "Running “ls” on your hub"),
    ("audit_answer_grounding", {}, "Checking the answer against the evidence"),
    ("mcp__platform__find_datasets", {"query": "flood"}, "Find datasets · “flood”"),
    ("a_users_tool", {"path": "file_885af7d38fd5"}, "A users tool · buildings.geojson"),
])
def test_phrases(files, tool, args, want):
    assert tp.phrase_for(tool, args) == want


def test_another_users_file_reads_as_its_bare_id(files):
    # get_file_record answers None for an id the caller may not read; the name must not leak.
    assert tp.phrase_for("inspect_vector", {"file_id": "file_000000000000"}) == "Inspecting file_000000000000"


def test_args_sent_as_json_text_are_read(files):
    assert tp.phrase_for("inspect_vector", '{"file_id": "file_885af7d38fd5"}') == "Inspecting buildings.geojson"


def test_a_failing_lookup_or_describer_still_gives_words(monkeypatch):
    def boom(_fid):
        raise RuntimeError("store down")

    monkeypatch.setattr("agent_runtime.file_store.get_file_record", boom)
    assert tp.phrase_for("inspect_vector", {"file_id": "file_885af7d38fd5"}) == "Inspecting file_885af7d38fd5"

    def raises(tool, args, name):
        raise ValueError("bad describer")

    reg = PluginRegistry([Plugin(id="broken", peers=ANALYZE, order=1, describe=raises)])
    assert reg.describe_call("anything", {}, str) is None


def test_the_plugin_that_bound_a_tool_answers_first():
    a = Plugin(id="a_first", peers=ANALYZE, order=1, describe=lambda t, args, n: "from a",
               tools=lambda ctx: [])
    b = Plugin(id="b_binds", peers=ANALYZE, order=2, describe=lambda t, args, n: "from b",
               tools=lambda ctx: [])
    reg = PluginRegistry([a, b])
    assert reg.describe_call("shared", {}, str) == "from a"      # nobody bound it yet: id order
    reg._built_by["shared"] = "b_binds"
    assert reg.describe_call("shared", {}, str) == "from b"


def test_describe_must_be_callable():
    with pytest.raises(PluginError):
        Plugin(id="bad", peers=ANALYZE, order=1, describe="Inspecting")


def test_every_tool_call_event_carries_a_phrase(files):
    from agent_runtime import streaming_trace

    seen = []
    state = streaming_trace._TraceState(sink=seen.append, handler=None, agent_role="agent", agent_dev=True)
    token = streaming_trace._TRACE_STATE.set(state)
    try:
        streaming_trace.emit_trace_event("tool_call", {"name": "inspect_vector",
                                                       "args": {"file_id": "file_885af7d38fd5"}})
        streaming_trace.emit_trace_event("tool_call", {"tool_calls": [{"name": "web_search",
                                                                       "args": {"query": "x"}}]})
        streaming_trace.emit_trace_event("tool_call", {"name": "web_search", "args": {"query": "x"},
                                                       "phrase": "kept as given"})
        streaming_trace.emit_trace_event("tool_result", {"name": "web_search"})
    finally:
        streaming_trace._TRACE_STATE.reset(token)
    by = [(i["event"], i["data"].get("phrase")) for i in seen]
    assert by == [("tool_call", "Inspecting buildings.geojson"),
                  ("tool_call", "Searching the web for “x”"),
                  ("tool_call", "kept as given"), ("tool_result", None)]


def test_builtin_tables_cover_exactly_their_manifests():
    ids = {p.id for p in builtin.builtin_plugins()}
    from agent_runtime.plugins.builtin_phrases import PHRASES

    assert set(PHRASES) <= ids, sorted(set(PHRASES) - ids)
    for plugin in builtin.builtin_plugins():
        if plugin.id in PHRASES:
            assert plugin.describe is PHRASES[plugin.id], plugin.id
