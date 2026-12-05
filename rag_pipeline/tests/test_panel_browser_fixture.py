"""The plugin list the panels browser check serves is the panels that ship (architecture stage 283).

``map-ui-prototype/scripts/panels-browser.ts`` drives the real page against a fake agent API whose
``GET /agent/plugins`` is ``scripts/fixtures/panel-plugins.json``. A walk over a stale copy would
pass while the shipped panel changed, so each row's panel is held equal to its plugin's manifest,
and the rows are exactly the built-ins whose panel the page draws above the composer from data it
does not fetch: rs-embed's widget and terrain's elements.
"""
from __future__ import annotations

import json
from pathlib import Path

from agent_runtime import plugins

FIXTURE = Path(__file__).resolve().parents[2] / "map-ui-prototype" / "scripts" / "fixtures" / "panel-plugins.json"
WALKED = ("rs_embed", "terrain")


def test_each_served_panel_is_its_manifests():
    rows = json.loads(FIXTURE.read_text(encoding="utf-8"))["plugins"]
    known = plugins.registry().known
    assert [r["id"] for r in rows] == list(WALKED)
    for row in rows:
        assert row["panel"] == dict(known[row["id"]].panel), (
            f"{row['id']}'s panel changed; regenerate {FIXTURE.name} from GET /agent/plugins")
        assert row["state"] == "on" and row["panel"]["slot"] == "composer"


def test_the_walk_reads_what_the_terrain_panel_declares():
    """The check types a place, picks Slope and expects the template filled in; those names come
    from the manifest, so a renamed field shows here as well as in the browser."""
    panel = dict(plugins.registry().known["terrain"].panel)
    by_type = {}
    for el in panel["elements"]:
        by_type.setdefault(el["type"], []).append(el)
    assert any(e["label"] == "Place" and e["id"] == "place" for e in by_type["input"])
    assert any(e["label"] == "Show" and any(o["value"] == "slope" for o in e["options"]) for e in by_type["choice"])
    assert any(e["label"] == "Put it on the map"
               and e["template"] == "Show the {product} of the terrain around {place} on the map."
               for e in by_type["button"])
    script = (FIXTURE.parents[1] / "panels-browser.ts").read_text(encoding="utf-8")
    assert "Show the slope of the terrain around Urbana, Illinois on the map." in script
