"""The single loop's persona is built from core text and plugin slots (stage 205).

The maintainer's item 6 (2026-12-04): ANALYSIS_WORKFLOW_PROMPT "names 15 plugin tools whether or
not they're bound". Split it into a core persona that holds with no plugins, and named slots a
plugin fills only while it is on, through a new attach point, prompt_slot(name, ctx). "It must
not append: stage 149 appended the map paragraph and measured 27% more model calls on map turns
(219 -> 278), with no gain." And: "with every plugin on, the prompt is the SAME BYTES as today,
held by a test, so behaviour and the prompt cache don't move."

The fixtures under data/persona_725e917/ were written from 725e917's code before the change:
the peers' prompt, and the single loop's persona with a map and on a chat-only turn."""
from __future__ import annotations

from pathlib import Path

import pytest

from agent_runtime import client_profile, plugin_prefs, plugins, single_loop
from agent_runtime.plugins import TurnContext
from agent_runtime.supervisor import prompts

DATA = Path(__file__).parent / "data" / "persona_725e917"
WITH_MAP = (DATA / "single_loop_persona_map.txt").read_text(encoding="utf-8")
CHAT_ONLY = (DATA / "single_loop_persona_chat_only.txt").read_text(encoding="utf-8")
PEERS = (DATA / "analysis_workflow_prompt.txt").read_text(encoding="utf-8")

# Which built-in plugin fills which slot.
OWNERS = {
    "qgis": {"qgis_intro", "basemaps", "metric_buffer"},
    "geo_analysis": {"heatmap_example"},
    "geocode": {"geocode", "place_names"},
    "code_exec": {"code_exec", "geometry_code", "display_files"},
    "geo_vector": {"geo_vector", "display_files"},
    "conversation_files": {"conversation_files"},
}
# Plugin tools the persona used to name on every turn.
PLUGIN_TOOL_WORDS = ("QGIS/PyQGIS", "qgis_map_image", "qgis_metric_buffer", "geocode_places",
                     "reverse_geocode", "execute_code", "inspect_vector", "render_map_image",
                     "reproject_vector", "vector_spatial_join", "vector_to_geojson",
                     "list_conversation_files", "heatmap_image", "request_capability")


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.delenv("AGENT_CODE_EXEC", raising=False)
    plugins.reset_registry()
    yield
    plugins.reset_registry()


def _off(monkeypatch, ids):
    monkeypatch.setattr(plugin_prefs, "off_for_turn", lambda: frozenset(ids))


def _turn(**kw):
    return TurnContext(peer="analyze", unified=True, **kw)


# --- with every plugin on, the same bytes -----------------------------------------------------


def test_the_peers_prompt_is_the_same_bytes():
    assert prompts.ANALYSIS_WORKFLOW_PROMPT == PEERS


def test_with_every_plugin_on_the_persona_is_the_same_bytes():
    assert single_loop.persona(_turn()) == WITH_MAP
    assert single_loop.persona() == WITH_MAP


def test_a_file_attached_does_not_move_the_bytes():
    """geo_vector's tools bind only with a file, and file_tools then carries
    list_conversation_files instead of conversation_files. The persona is the start of every
    request, so a slot is asked whatever the gate says (hookspecs.prompt_slot)."""
    assert single_loop.persona(_turn(input_file_ids=["file_000000000000"])) == WITH_MAP


def test_on_a_chat_only_turn_the_persona_is_the_same_bytes():
    token = client_profile.set_chat_only(True)
    try:
        assert single_loop.persona(_turn()) == CHAT_ONLY
    finally:
        client_profile.reset_chat_only(token)


def test_the_system_prompt_starts_with_the_persona_and_appends_nothing_new(monkeypatch):
    _off(monkeypatch, ())
    prompt = single_loop.system_prompt(_turn())
    assert prompt.startswith(WITH_MAP)


# --- each slot belongs to the plugin that binds what it names ----------------------------------


def test_every_slot_in_the_template_has_a_built_in_owner():
    filled = set().union(*OWNERS.values()) | {"display", "display_tail"}
    assert set(prompts.PERSONA_SLOT_NAMES) == filled
    assert set(prompts.PERSONA_SLOTS) == filled


@pytest.mark.parametrize("plugin_id", sorted(OWNERS))
def test_switching_a_plugin_off_takes_its_slots_and_nothing_else(monkeypatch, plugin_id):
    _off(monkeypatch, {plugin_id})
    got = single_loop.persona(_turn())
    # display_files is shared: it goes only when both of its plugins are off.
    gone = OWNERS[plugin_id] - ({"display_files"} if plugin_id in ("code_exec", "geo_vector")
                                else set())
    slots = {k: v for k, v in prompts.PERSONA_SLOTS.items() if k not in gone}
    expected = prompts.render_persona(slots, loop=True) + single_loop.CANNOT_ANSWER_RULE + \
        single_loop.EARLIER_WORK_RULE
    assert got == expected
    assert len(got) < len(WITH_MAP)
    # Nothing left hanging where a slot was: no new blank line, stray space or empty brackets.
    for seam in ("\n\n", " .", "( ", " )", "()", " ,", "  ."):
        assert got.count(seam) <= WITH_MAP.count(seam), seam


def test_with_every_switchable_plugin_off_the_persona_names_no_plugin_tool(monkeypatch):
    _off(monkeypatch, plugin_prefs.switchable())
    got = single_loop.persona(_turn())
    named = [w for w in PLUGIN_TOOL_WORDS if w in got]
    assert not named, named
    # The core still says what holds with no tools at all.
    for rule in ("REPORT ONLY WHAT YOU PRODUCED", "DISTANCES ARE METRIC", "PLACE NAMES",
                 "WHEN THE DATA CANNOT GIVE WHAT WAS ASKED", "WORK THIS CONVERSATION ALREADY DID"):
        assert rule in got
    assert "PROJECTED CRS. NEVER buffer degrees" in got
    assert "(hexbin or kernel density), NOT a choropleth" in got
    assert "using the available tools (spatial operations, statistics)" in got
    assert len(got) < 0.6 * len(WITH_MAP)


def test_with_both_file_plugins_off_the_display_paragraph_still_reads(monkeypatch):
    _off(monkeypatch, {"geo_vector", "code_exec"})
    got = single_loop.persona(_turn())
    assert "click for attributes. Web maps expect EPSG:4326." in got
    token = client_profile.set_chat_only(True)
    try:
        got = single_loop.persona(_turn())
    finally:
        client_profile.reset_chat_only(token)
    assert "a downloadable file linked in the answer.\n" in got


def test_code_exec_switched_off_by_the_deployment_takes_its_slots(monkeypatch):
    got = single_loop.persona(_turn(code_exec=False))
    assert prompts.PERSONA_SLOTS["code_exec"] not in got
    assert prompts.PERSONA_SLOTS["geometry_code"] not in got
    # geo_vector still fills the shared sentence.
    assert prompts.DISPLAY_FILES_MAP in got


# --- the attach point ------------------------------------------------------------------------


def test_a_slot_that_raises_keeps_its_default(monkeypatch):
    from agent_runtime.plugins import builtin
    from agent_runtime.plugins.manifest import BOTH, Plugin

    def broken(name, ctx):
        raise RuntimeError("no")

    real = builtin.builtin_plugins
    monkeypatch.setattr(builtin, "builtin_plugins", lambda: [
        Plugin(id="early_broken", peers=BOTH, order=1, prompt_slot=broken,
               tools=lambda ctx: []), *real()])
    plugins.reset_registry()
    assert single_loop.persona(_turn()) == WITH_MAP


def test_the_first_plugin_in_binding_order_fills_a_slot(monkeypatch):
    from agent_runtime.plugins import builtin
    from agent_runtime.plugins.manifest import BOTH, Plugin

    real = builtin.builtin_plugins
    monkeypatch.setattr(builtin, "builtin_plugins", lambda: [
        Plugin(id="early_geocoder", peers=BOTH, order=1, tools=lambda ctx: [],
               prompt_slot=lambda name, ctx: "Geocode with `my_geocoder`.\n"
               if name == "geocode" else None), *real()])
    plugins.reset_registry()
    got = single_loop.persona(_turn())
    assert "Geocode with `my_geocoder`.\n" in got and "geocode_places" not in got


def test_a_registry_that_cannot_be_read_costs_the_persona_nothing(monkeypatch):
    def broken():
        raise RuntimeError("registry down")

    monkeypatch.setattr(plugins, "registry", broken)
    assert plugins.persona_slots(_turn()) == prompts.PERSONA_SLOTS
