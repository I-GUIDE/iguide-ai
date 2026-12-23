"""The check of every tool with one small example (``agent_runtime/tool_check.py``, architecture stage 405)."""
from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

from agent_runtime import file_store, identity, plugins, tool_check
from rag_pipeline.tests.test_tool_phrases import UNDESCRIBED, _bound

# Create mode's tools are bound only while a user has pressed its button.
PRESSED = {"create_mode"}
# What works on the made-up files alone: no service, no container, no key.
OFFLINE = [e.tool for e in tool_check.EXAMPLES if e.tool in {
    "list_conversation_files", "read_text_file", "inspect_file_for_analysis", "write_text_file", "write_output_file",
    "inspect_vector", "add_map_layer", "add_raster_layer", "render_map_image", "vector_to_geojson", "reproject_vector",
    "vector_spatial_join", "clip_layer", "dissolve_layer", "intersect_layers", "erase_layer", "buffer_layer",
    "simplify_layer", "geometry_summary", "select_by_attribute", "count_points_in_areas", "aggregate_to_grid",
    "nearest_distance", "cluster_points", "summary_statistics", "detect_time_column", "filter_by_time", "time_series",
    "compare_periods", "temporal_hotspots", "spatial_weights", "global_spatial_autocorrelation", "local_moran_lisa",
    "local_getis_ord", "moran_scatterplot", "spatial_regression", "regionalize", "heatmap_image", "choropleth_image",
    "terrain_derivative", "inundation_at_level", "zonal_stats_for_raster", "fit_zone_model", "write_workspace_file",
    "read_workspace_file", "edit_workspace_file", "notebook_edit", "notebook_read", "kb_select_rows",
    "list_available_skills", "load_skill"}]


@pytest.fixture(autouse=True)
def here(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))
    monkeypatch.setenv("AGENT_CODE_EXEC", "1")
    monkeypatch.setenv("AGENT_CODE_EXEC_BACKEND", "local")
    monkeypatch.setenv("AGENT_CODE_EXEC_WORKDIR", str(tmp_path / "work"))
    return tmp_path


def test_every_tool_has_an_example_or_a_reason():
    known = {e.tool for e in tool_check.EXAMPLES} | set(tool_check.NOT_CALLED)
    bound = {plugin: names for plugin, names in _bound().items() if plugin not in UNDESCRIBED | PRESSED}
    # A plugin in a directory of its own can come from admin mode, whose change may touch that directory
    # only. Its tool is shown as one without an example.
    packages = {p.name for p in (Path(plugins.__file__).parent / "packages").iterdir() if p.is_dir()}
    ours = {name for plugin, names in bound.items() if plugin not in packages for name in names}
    assert sorted(ours - known) == [], "a new tool needs a row in tool_check.EXAMPLES, or its reason in NOT_CALLED"
    assert sorted(known - {name for names in bound.values() for name in names}) == [], "these are no tools"


def test_an_example_uses_only_what_an_earlier_one_made():
    have = {"zones", "points", "raster", "vectors", "text"}
    for example in tool_check.EXAMPLES:
        asked = []

        class Asks(dict):
            def __missing__(self, key):
                asked.append(key)
                return "x"

        example.args(Asks())
        assert set(asked) <= have, example.tool
        have |= set(example.keeps)


def test_the_tools_that_need_nobody_answer_rightly_and_leave_nothing(here):
    rows = {r["tool"]: r for r in tool_check.run(tuple(OFFLINE))}
    assert {t: r for t, r in rows.items() if r["state"] != "ok"} == {}
    assert set(rows) == set(OFFLINE)
    assert [p for p in (here / "store" / "outputs").glob("*")] + [p for p in (here / "store" / "uploads").glob("*")] == []
    assert identity.current_user() is None and file_store.current_session() is None


class _Tool:
    def __init__(self, name, answer):
        self.name, self.answer = name, answer

    def invoke(self, args):
        if isinstance(self.answer, Exception):
            raise self.answer
        return json.dumps(self.answer)


def _bind(monkeypatch, tools):
    """A registry of its own, because an earlier test may have left something on the one that all share."""
    ours = plugins.PluginRegistry([])
    monkeypatch.setattr(ours, "resolve_tools", lambda ctx: tools)
    monkeypatch.setattr(plugins, "registry", lambda: ours)


@pytest.fixture
def tools(monkeypatch, capsys):
    def bind(ask=(), **answers):
        _bind(monkeypatch, [_Tool(n, a) for n, a in answers.items()])
        code = tool_check.main(list(ask or answers))
        assert logging.root.manager.disable == logging.NOTSET, "a command says nothing about its caller's log"
        return code, capsys.readouterr().out
    return bind


def test_an_answer_that_is_wrong_is_told_from_one_that_did_not_come(tools):
    code, said = tools(geometry_summary={"ok": True, "total_area_km2": 512}, buffer_layer={"ok": False, "error": "no luck"},
                       clip_layer=RuntimeError("gone"), inspect_vector={"ok": True})
    assert code == 1 and "1 ok, 1 wrong, 2 failed" in said
    assert "total_area_km2 should be about 256 and is 512" in said
    assert "no luck" in said and "gone" in said


def test_one_that_needs_what_was_not_made_is_not_tried(tools):
    code, said = tools(ask=["predict_from_package"], embed_region={"ok": False, "error": "down"}, predict_from_package={"ok": True})
    assert code == 1 and "it needs what embed_region makes" in said and "1 failed, 1 not tried" in said


def test_a_tool_that_no_turn_has_is_no_failure(tools, monkeypatch, capsys):
    _bind(monkeypatch, [])
    assert tool_check.main(["qgis_metric_buffer"]) == 0 and "1 not here" in capsys.readouterr().out


def test_a_name_that_is_no_tool_is_refused(capsys):
    with pytest.raises(SystemExit):
        tool_check.main(["bufer_layer"])
    assert "no example for bufer_layer" in capsys.readouterr().err


# ---- what the check found ------------------------------------------------------------------------

def test_a_table_that_is_not_from_embed_zones_is_refused_with_the_way_on(tmp_path):
    """With other column names it was fitted on no column at all, and the result said ok."""
    from agent_runtime.rs_embed_zonal_worker import fit

    (tmp_path / "zones.geojson").write_text(tool_check._zones())
    for header in ("GEOID,e000", "zone_id,d0"):
        (tmp_path / "v.csv").write_text(header + "\nz00,1\nz01,2\n")
        said = fit({"vectors_csv": str(tmp_path / "v.csv"), "polygons_path": str(tmp_path / "zones.geojson"),
                    "label_column": "income", "zone_id_field": "GEOID", "out_geojson": str(tmp_path / "o.geojson")})
        assert not said["ok"] and "embed_zones" in said["error"] and said["columns"] == header.split(",")


def test_rows_are_selected_from_a_csv_and_a_geojson(tmp_path):
    from extractors.geo_handles import kb_select_rows, read_geodata

    for name, body, column, value, n in (("p.csv", tool_check._points(), "kind", "a", 200),
                                         ("z.geojson", tool_check._zones(), "side", "west", 32),
                                         ("t.csv", "kind,n\na,1\nb,2\n", "kind", "a", 1)):
        (tmp_path / name).write_text(body)
        file_id = file_store.create_output_file_from_path(tmp_path / name, filename=name)["file_id"]
        said = json.loads(kb_select_rows(file_id, column, value))
        assert len(read_geodata(tool_check._first(said, "file_id"))) == n
        said = json.loads(kb_select_rows(file_id, "colour", value))
        assert "no column 'colour'" in said["error"] and column in said["error"]


def test_a_search_by_word_without_a_server_says_so(monkeypatch):
    from agent_runtime.langchain_granular_tools import keyword_search_tool

    monkeypatch.delenv("OPENSEARCH_NODE", raising=False)
    assert "not a search that found nothing" in json.loads(keyword_search_tool("dams"))["error"]
