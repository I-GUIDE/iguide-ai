"""The plugin list a person reads (stage 110): ``GET /agent/plugins`` and the settings panel.

Read-only. It says what each plugin is, whether it is on in this deployment and on which turns,
and the tools it binds, by asking the registry what it would bind.
"""
import pytest

from agent_runtime import plugins
from agent_runtime.plugins import catalog
from agent_runtime.plugins.builtin import builtin_plugins
from agent_runtime.plugins.packages import discover


def every_plugin_id() -> set:
    """builtin.py's manifests and each plugin that lives in a package directory (stage 131). These
    two tests compared against builtin.py alone, so ANY new package failed them: found by the
    first real run of the admin gate (stage 133), where it made the plugin-only scope impossible
    to pass."""
    return {p.id for p in builtin_plugins()} | {p.id for p in discover()}


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    for var in ("AGENT_PLUGINS_DISABLED", "AGENT_ASK_USER", "AGENT_PUBLIC_FETCH", "AGENT_LOOP",
                "AGENT_UNIFIED_PEER", "AGENT_INCLUDE_MCP_TOOLS"):
        monkeypatch.delenv(var, raising=False)
    plugins.reset_registry()
    catalog.clear_cache()
    yield
    plugins.reset_registry()
    catalog.clear_cache()


def rows():
    return {r["id"]: r for r in catalog.describe(fresh=True)["plugins"]}


def test_every_plugin_has_a_row_and_a_line_saying_what_it_is():
    listed = rows()
    assert set(listed) == every_plugin_id()
    for row in listed.values():
        assert row["state"] in ("on", "off", "disabled")
        assert row["about"].strip(), f"{row['id']} has nothing to tell a reader"
        assert row["loops"] and set(row["loops"]) <= {"analyze", "code"}
        if row["state"] != "on":
            assert row["note"].strip(), f"{row['id']} is {row['state']} with no reason given"


def test_the_gate_is_read_by_asking_the_registry():
    listed = rows()
    assert listed["admin_boundary"]["state"] == "on"
    assert listed["admin_boundary"]["when"] == "every turn"
    assert listed["admin_boundary"]["tools"] == ["admin_boundary"]
    assert listed["overlay"]["when"] == "when a file is attached"
    assert listed["map_delivery"]["when"] == "when no file is attached"
    assert set(listed["map_delivery"]["tools"]) == {"add_map_layer", "add_raster_layer"}
    # rs-embed is two plugins, both bound whether or not a file is attached.
    assert listed["rs_embed"]["when"] == listed["rs_embed_zonal"]["when"] == "every turn"
    assert "embed_zones" in listed["rs_embed_zonal"]["tools"]


def test_a_plugin_waiting_on_a_setting_says_which(monkeypatch):
    monkeypatch.setenv("AGENT_LOOP", "peers")       # unified retrieval is the single loop's
    listed = rows()
    assert listed["ask_user"]["state"] == "off" and "AGENT_ASK_USER=1" in listed["ask_user"]["note"]
    assert listed["public_data"]["state"] == "off"
    assert "AGENT_PUBLIC_FETCH=1" in listed["public_data"]["note"]
    assert listed["unified_retrieval"]["state"] == "off"
    monkeypatch.setenv("AGENT_ASK_USER", "1")
    monkeypatch.setenv("AGENT_LOOP", "single")
    listed = rows()
    assert listed["ask_user"]["state"] == "on" and listed["ask_user"]["tools"] == ["ask_user"]
    assert listed["unified_retrieval"]["state"] == "on"
    assert "keyword_search" in listed["unified_retrieval"]["tools"]


def test_a_plugin_left_out_by_the_profile_is_listed_as_disabled(monkeypatch):
    monkeypatch.setenv("AGENT_PLUGINS_DISABLED", "terrain,rs_embed")
    plugins.reset_registry()
    listed = rows()
    for plugin_id in ("terrain", "rs_embed"):
        assert listed[plugin_id]["state"] == "disabled"
        assert listed[plugin_id]["tools"] == []
        assert "AGENT_PLUGINS_DISABLED" in listed[plugin_id]["note"]
    assert listed["rs_embed_zonal"]["state"] == "on"
    counts = catalog.describe()["counts"]
    assert counts["disabled"] == 2 and sum(counts.values()) == len(listed)


def test_a_check_is_listed_as_a_check_with_no_tools():
    row = rows()["stand_in_answer"]
    assert row["kind"] == "check" and row["tools"] == [] and row["state"] == "on"
    assert "single-loop" in row["when"]


def test_the_mcp_tools_are_not_fetched_for_a_settings_page(monkeypatch):
    import agent_runtime.langchain_mcp_tools as mcp

    def fetch(*a, **k):
        raise AssertionError("the plugin list called the MCP server")

    monkeypatch.setattr(mcp, "make_langchain_mcp_tools", fetch)
    row = rows()["mcp"]
    assert row["state"] == "on" and row["tools"] == [] and "MCP server" in row["note"]
    monkeypatch.setenv("AGENT_INCLUDE_MCP_TOOLS", "0")
    assert rows()["mcp"]["state"] == "off"


@pytest.mark.parametrize("loop, files_when", [("single", "when no file is attached"),
                                              ("peers", "every turn")])
def test_the_list_describes_turns_the_default_loop_has(loop, files_when, monkeypatch, caplog):
    """A turn that cannot be resolved is logged and left out, so the list still answers. Stage 336
    broke one that no request makes, a code-peer turn marked as the single loop's, and only the log
    said so (stage 336.1)."""
    monkeypatch.setenv("AGENT_LOOP", loop)
    plugins.reset_registry()
    with caplog.at_level("ERROR", logger="agent_runtime.plugins.catalog"):
        listed = rows()
    assert [r.getMessage() for r in caplog.records if r.name == "agent_runtime.plugins.catalog"] == []
    # With a file attached, the single loop's copy of this tool comes from the file tools.
    assert listed["conversation_files"]["when"] == files_when


def test_a_turn_that_cannot_be_resolved_costs_only_itself(monkeypatch):
    registry = plugins.registry()
    real = registry.resolve_tools
    monkeypatch.setattr(registry, "resolve_tools",
                        lambda ctx, **kw: 1 / 0 if ctx.has_files else real(ctx, **kw))
    assert rows()["admin_boundary"]["when"] == "when no file is attached"


def test_a_tool_no_turn_gets_is_not_listed_as_on(monkeypatch):
    """What a turn's model gets is what is left after ``prepare_peer_tools`` (stage 369)."""
    row = rows()["request_capability"]
    assert row["state"] == "off" and row["tools"] == [] and "no supervisor" in row["note"]
    monkeypatch.setenv("AGENT_LOOP", "peers")
    assert rows()["request_capability"]["state"] == "on"
    monkeypatch.setenv("AGENT_PLUGINS_DISABLED", "map")
    plugins.reset_registry()
    listed = rows()
    assert listed["map_control"]["state"] == "off" and "draw on the map" in listed["map_control"]["note"]
    assert "inspect_vector" in listed["geo_vector"]["tools"] and "add_map_layer" not in listed["geo_vector"]["tools"]


def test_the_list_is_cached_and_reading_it_changes_nothing():
    loaded = [p.id for p in plugins.registry().plugins()]
    first = catalog.describe(fresh=True)
    assert catalog.describe() is first, "built again inside the cache window"
    assert [p.id for p in plugins.registry().plugins()] == loaded


def test_the_endpoint_serves_the_list(monkeypatch):
    from api import server

    monkeypatch.setenv("AGENT_MODE", "dev")
    body = server.app.test_client().get("/agent/plugins")
    assert body.status_code == 200
    data = body.get_json()
    assert {r["id"] for r in data["plugins"]} == every_plugin_id()
    assert data["disabled_setting"] == "AGENT_PLUGINS_DISABLED"


def test_the_endpoint_answers_even_when_the_list_cannot_be_built(monkeypatch):
    from api import server

    def boom(**kwargs):
        raise RuntimeError("registry unreadable")

    monkeypatch.setattr(catalog, "describe", boom)
    data = server.app.test_client().get("/agent/plugins").get_json()
    assert data["plugins"] == [] and "registry unreadable" in data["error"]


def test_create_mode_is_listed_as_there_to_enter_not_as_off(monkeypatch):
    """Its gate is the user's toggle, so the list reads it as a turn with the toggle on (stage
    152): on where it can be entered, off without code execution, disabled when left out. Read
    with the toggle off it was "off" on every deployment, and the page could not hide its button
    where it does not exist."""
    from agent_runtime import create_mode, map_control

    row = rows()["create_mode"]
    assert row["state"] == "on" and "Create toggle" in row["when"]
    assert create_mode.on() is False, "the list's reading must not leave create mode on"
    assert map_control.state() is None, "nor say that the page sent its map"
    monkeypatch.setenv("AGENT_CODE_EXEC", "0")
    assert rows()["create_mode"]["state"] == "off"
    monkeypatch.setenv("AGENT_PLUGINS_DISABLED", "create_mode")
    plugins.reset_registry()
    assert rows()["create_mode"]["state"] == "disabled"
