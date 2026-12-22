"""A deployment's profile (stage 153; plugin-system-plan.md, step 6).

Under test: with no profile, every plugin loads as before; a profile by name or by path; enabled
as the complete list, disabled as left out; extends, with the nearest enabled list and every
disabled on top, and tools merged key by key; AGENT_PLUGINS_DISABLED on top of the profile; an
unknown key, an unknown plugin id, both lists at once, a bad tool setting, a missing file, invalid
JSON and a cycle each stop the build; the tool limits read the profile under the environment's
settings; the plugin list says which profile left a plugin out; the shipped profiles load against
the real plugins.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent_runtime import plugins, tool_limits
from agent_runtime.plugins import catalog
from agent_runtime.plugins import profile as prof
from agent_runtime.plugins.manifest import PluginError, ToolFlags


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    for var in ("AGENT_PROFILE", "AGENT_PLUGINS_DISABLED", "AGENT_TOOL_TIMEOUTS", "AGENT_TOOL_RETRIES"):
        monkeypatch.delenv(var, raising=False)
    plugins.reset_registry()
    catalog.clear_cache()
    yield
    plugins.reset_registry()
    catalog.clear_cache()


def _write(tmp_path: Path, name: str, body) -> Path:
    path = tmp_path / f"{name}.json"
    path.write_text(json.dumps(body) if not isinstance(body, str) else body, encoding="utf-8")
    return path


def _use(monkeypatch, ref) -> plugins.PluginRegistry:
    monkeypatch.setenv("AGENT_PROFILE", str(ref))
    plugins.reset_registry()
    return plugins.registry()


def test_with_no_profile_every_plugin_loads():
    reg = plugins.registry()
    assert reg.profile is prof.NONE and not reg.left_out
    assert {"map", "create_mode", "rs_embed"} <= {p.id for p in reg.plugins()}


def test_a_profile_by_path_leaves_plugins_out(monkeypatch, tmp_path):
    path = _write(tmp_path, "lean", {"name": "lean", "plugins": {"disabled": ["terrain", "osm"]}})
    reg = _use(monkeypatch, path)
    assert reg.profile.name == "lean" and reg.left_out == frozenset({"terrain", "osm"})


def test_enabled_is_the_complete_list(monkeypatch, tmp_path):
    path = _write(tmp_path, "tiny", {"plugins": {"enabled": ["admin_boundary", "map"]}})
    reg = _use(monkeypatch, path)
    assert {p.id for p in reg.plugins()} == {"admin_boundary", "map"}
    assert reg.profile.name == "tiny"     # the file's stem when the profile names none


def test_extends_merges_key_by_key(tmp_path):
    _write(tmp_path, "base", {"name": "base", "about": "the base",
                              "plugins": {"enabled": ["admin_boundary", "map", "osm", "terrain"]},
                              "tools": {"overpass_search": {"timeout_s": 60, "retries": 1}}})
    mid = _write(tmp_path, "mid", {"name": "mid", "extends": "base.json",
                                   "plugins": {"disabled": ["osm"]},
                                   "tools": {"overpass_search": {"timeout_s": 90}}})
    top = _write(tmp_path, "top", {"name": "top", "extends": str(mid),
                                   "plugins": {"disabled": ["terrain"]}})
    got = prof.load(str(top))
    assert got.name == "top" and got.about == "the base"
    assert got.enabled == ("admin_boundary", "map", "osm", "terrain")
    assert got.disabled == ("osm", "terrain")
    assert got.tool("overpass_search") == {"timeout_s": 90, "retries": 1}
    assert [Path(p).name for p in got.paths] == ["top.json", "mid.json", "base.json"]


def test_what_an_admin_s_change_may_touch_is_a_rule_of_the_deployment(tmp_path):
    """Stage 355. All that can be graded, unless the profile says one plugin."""
    assert prof.NONE.admin_scope == "core" and prof.load(str(_write(tmp_path, "says_nothing", {}))).admin_scope == "core"
    _write(tmp_path, "release", {"admin": {"scope": "plugin"}})
    assert prof.load(str(_write(tmp_path, "beta", {"extends": "release.json"}))).admin_scope == "plugin"
    assert prof.load(str(_write(tmp_path, "dev", {"extends": "release.json", "admin": {"scope": "core"}}))).admin_scope == "core"


def test_a_later_enabled_list_starts_again(tmp_path):
    _write(tmp_path, "base", {"plugins": {"disabled": ["osm"]}})
    top = _write(tmp_path, "top", {"extends": "base.json", "plugins": {"enabled": ["map"]}})
    got = prof.load(str(top))
    assert got.enabled == ("map",) and got.disabled == ()


def test_the_environment_leaves_out_more_on_top_of_the_profile(monkeypatch, tmp_path):
    path = _write(tmp_path, "lean", {"name": "lean", "plugins": {"disabled": ["terrain"]}})
    monkeypatch.setenv("AGENT_PLUGINS_DISABLED", "osm")
    reg = _use(monkeypatch, path)
    assert reg.left_out == frozenset({"terrain", "osm"})
    rows = {r["id"]: r for r in catalog.describe(fresh=True)["plugins"]}
    assert rows["terrain"]["note"] == "left out by the lean profile"
    assert rows["osm"]["note"] == "left out by AGENT_PLUGINS_DISABLED"
    assert catalog.describe()["profile"]["name"] == "lean"


@pytest.mark.parametrize("body,match", [
    ({"name": "x", "plugin": {}}, "unknown key"),
    ({"plugins": {"enabled": ["map"], "disabled": ["osm"]}}, "give one"),
    ({"plugins": {"disabled": "map"}}, "list of plugin ids"),
    ({"tools": {"embed_zones": {"timeout": 9}}}, "takes retries, timeout_s"),
    ({"tools": {"embed_zones": {"timeout_s": -1}}}, "0 or more"),
    ({"admin": {"scope": "plugins"}}, "admin takes scope, plugin or core"),
    ({"admin": {"scopes": "plugin"}}, "admin takes scope"),
    ({"admin": "plugin"}, "admin takes scope"),
    ("{not json", "not valid JSON"),
    ([1, 2], "JSON object"),
])
def test_a_misread_profile_stops_the_build(tmp_path, body, match):
    with pytest.raises(PluginError, match=match):
        prof.load(str(_write(tmp_path, "bad", body)))


def test_an_unknown_plugin_id_stops_the_build(monkeypatch, tmp_path):
    path = _write(tmp_path, "typo", {"plugins": {"disabled": ["terain"]}})
    monkeypatch.setenv("AGENT_PROFILE", str(path))
    plugins.reset_registry()
    with pytest.raises(PluginError, match="names no plugin: terain"):
        plugins.registry()


def test_a_missing_file_and_a_cycle_stop_the_build(tmp_path):
    with pytest.raises(PluginError, match="no such file"):
        prof.load(str(tmp_path / "absent.json"))
    _write(tmp_path, "a", {"extends": "b.json"})
    _write(tmp_path, "b", {"extends": "a.json"})
    with pytest.raises(PluginError, match="extends itself"):
        prof.load(str(tmp_path / "a.json"))


def test_tool_limits_read_the_profile_under_the_environment(monkeypatch, tmp_path):
    path = _write(tmp_path, "limits", {"tools": {"overpass_search": {"timeout_s": 45, "retries": 1}}})
    _use(monkeypatch, path)
    declared = ToolFlags(timeout_s=10)
    assert tool_limits.limits_for("overpass_search", declared) == (45.0, 1, True)
    assert tool_limits.limits_for("embed_zones", declared) == (10, 0, True)
    monkeypatch.setenv("AGENT_TOOL_TIMEOUTS", "overpass_search=5")
    assert tool_limits.limits_for("overpass_search", declared) == (5.0, 1, True)


@pytest.mark.parametrize("name", sorted(p.stem for p in prof.DIRECTORY.glob("*.json")))
def test_every_shipped_profile_loads_against_the_real_plugins(monkeypatch, name):
    reg = _use(monkeypatch, name)
    assert reg.profile.name == name and reg.profile.about
    assert len(reg.plugins()) > 0


def test_the_text_only_profile_has_no_map(monkeypatch):
    from agent_runtime import client_profile

    reg = _use(monkeypatch, "text-only")
    assert not {"map", "map_control", "map_delivery"} & {p.id for p in reg.plugins()}
    assert client_profile.has_map() is False


def test_the_agents_image_carries_the_profiles():
    """The suite reads deploy/profiles from the checkout; a container reads it from the image. The
    first image built with stage 153 had no profiles, and any AGENT_PROFILE stopped its boot. Both
    halves: the Dockerfile copies the directory to where profile.DIRECTORY points inside /app, and
    .dockerignore, which excludes *.json, lets the profiles into the build context."""
    import fnmatch

    root = prof.ROOT
    rel = prof.DIRECTORY.relative_to(root).as_posix()            # deploy/profiles
    dockerfile = (root / "rag_pipeline" / "Dockerfile").read_text(encoding="utf-8")
    assert "WORKDIR /app" in dockerfile
    assert f"COPY {rel}/ ./{rel}/" in dockerfile
    ignore = [ln.strip() for ln in (root / ".dockerignore").read_text(encoding="utf-8").splitlines()
              if ln.strip() and not ln.strip().startswith("#")]
    for shipped in sorted(prof.DIRECTORY.glob("*.json")):
        path = shipped.relative_to(root).as_posix()
        excluded = False
        for pattern in ignore:          # last match wins, as Docker reads it
            negate = pattern.startswith("!")
            pat = pattern[1:] if negate else pattern
            pat = pat.lstrip("/")
            if fnmatch.fnmatch(path, pat) or fnmatch.fnmatch(path.rsplit("/", 1)[-1], pat):
                excluded = not negate
        assert not excluded, f"{path} is left out of the build context by .dockerignore"


def test_the_brief_list_says_what_is_left_out_with_nothing_resolved(monkeypatch):
    """What the page asks before it assembles itself (stage 158): ids, loaded or disabled, and the
    profile. It must not build the full catalog, which resolved every plugin's tools."""
    reg = _use(monkeypatch, "text-only")
    called = []
    monkeypatch.setattr(catalog, "_build_rows", lambda *a, **k: called.append(1) or {})
    got = catalog.brief()
    assert got["profile"] == "text-only" and not called
    states = {r["id"]: r["state"] for r in got["plugins"]}
    assert {i for i, s in states.items() if s == "disabled"} == {"map", "map_control", "map_delivery"}
    assert set(states) == set(reg.known) and set(states.values()) == {"loaded", "disabled"}


def test_the_route_serves_the_brief_list(monkeypatch):
    import api.server as server

    _use(monkeypatch, "text-only")
    body = server.app.test_client().get("/agent/plugins?brief=1").get_json()
    assert body["profile"] == "text-only"
    assert [r["id"] for r in body["plugins"] if r["state"] == "disabled"] == ["map", "map_control", "map_delivery"]
