"""Fields plugins add to an upload's record, and the core's routes naming no map (stage 157;
plugin-system-plan.md, step 4: "no file under agent_runtime/supervisor/ or api/ names a map tool
or a map event", held here for api/)."""
from __future__ import annotations

import io
import re
import tokenize
from pathlib import Path

from agent_runtime import plugins
from agent_runtime.map_layers import file_layer_id
from agent_runtime.plugins import Plugin, PluginRegistry
from agent_runtime.plugins.manifest import BOTH

ROOT = Path(__file__).resolve().parents[2]
MAP_NAMES = re.compile(r"\b(?:add_map_layer|add_raster_layer|map_action|map_layers?|map_control|"
                       r"mapState|map_state|MAP_LAYER|MAP_ACTION)\b")


def test_the_map_gives_an_upload_the_id_of_its_layer():
    record = plugins.registry().add_upload_fields({"file_id": "file_0123456789ab", "filename": "a.geojson"})
    assert record["layer_id"] == file_layer_id("file_0123456789ab")


def test_a_field_the_record_has_is_kept_and_a_raise_adds_nothing():
    reg = PluginRegistry([
        Plugin(id="first", peers=BOTH, order=1, upload_fields=lambda r: {"filename": "x", "extra": 1}),
        Plugin(id="noisy", peers=BOTH, order=2, upload_fields=lambda r: 1 / 0),
    ])
    record = reg.add_upload_fields({"file_id": "file_0123456789ab", "filename": "a.geojson"})
    assert record == {"file_id": "file_0123456789ab", "filename": "a.geojson", "extra": 1}


def test_without_the_map_an_upload_gets_no_layer_id():
    from agent_runtime.plugins.builtin import builtin_plugins
    from agent_runtime.plugins.packages import discover

    reg = PluginRegistry([*builtin_plugins(), *discover()], disabled=["map"])
    assert "layer_id" not in reg.add_upload_fields({"file_id": "file_0123456789ab"})


def _code_without_comments_or_docstrings(path: Path) -> str:
    """The file's code: comments and docstrings dropped, other strings kept (a log line counts)."""
    out = []
    tokens = list(tokenize.generate_tokens(io.StringIO(path.read_text(encoding="utf-8")).readline))
    prev = None
    for tok in tokens:
        if tok.type == tokenize.COMMENT:
            continue
        if tok.type == tokenize.STRING and (prev is None or prev.type in (tokenize.INDENT, tokenize.NEWLINE,
                                                                           tokenize.NL, tokenize.DEDENT)):
            prev = tok
            continue                       # a docstring or a bare string statement
        out.append(tok.string)
        if tok.type not in (tokenize.NL, tokenize.COMMENT):
            prev = tok
    return " ".join(out)


def test_no_code_under_api_names_a_map_tool_event_or_module():
    named = {}
    for path in sorted((ROOT / "api").rglob("*.py")):
        found = sorted(set(MAP_NAMES.findall(_code_without_comments_or_docstrings(path))))
        if found:
            named[str(path.relative_to(ROOT))] = found
    assert named == {}, f"the core's routes name the map: {named}"
