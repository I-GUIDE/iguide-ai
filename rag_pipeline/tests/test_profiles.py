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


# --- who may do what, and the limits (stage 365) ---------------------------------------------------

@pytest.fixture
def unset(monkeypatch):
    """No setting that a profile may hold is in the environment."""
    for name in (*prof.RIGHTS.values(), *prof.SETTINGS):
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def _held(**settings) -> str:
    return json.dumps({"name": "ours", "settings": settings})


@pytest.mark.parametrize("body,match", [
    ({"access": {"use": "contributors"}}, "access.use must be one of super admin"),
    ({"access": {"use": "nobody"}}, "access.use must be one of super admin"),
    ({"access": {"create": 2}}, "access.create must be one of nobody"),
    ({"access": {"creat": "admin"}}, "access takes use, create, share, moderate"),
    ({"access": ["use"]}, "access takes"),
    ({"settings": ["AGENT_LOOP"]}, "must map names to values"),
    ({"settings": {"LUMEN_API_KEY": "k"}}, "cannot hold LUMEN_API_KEY. Secrets and addresses stay"),
    ({"settings": {"OPENSEARCH_NODE": "https://x"}}, "cannot hold OPENSEARCH_NODE"),
    ({"settings": {"AGENT_MIN_ROLE": 4}}, "cannot hold AGENT_MIN_ROLE"),        # `access` says it, in words
    ({"settings": {"AGENT_DAILY_CREDIT_LIMIT": "3"}}, "AGENT_DAILY_CREDIT_LIMIT must be a number, 0 or more"),
    ({"settings": {"AGENT_MAX_TURNS": 2.5}}, "a whole number, 0 or more"),
    ({"settings": {"AGENT_MAX_TURNS": True}}, "a whole number"),
    ({"settings": {"AGENT_SUBAGENTS_PER_TURN": 0}}, "a whole number, 1 or more"),
    ({"settings": {"AGENT_ASK_USER": "yes"}}, "true or false"),
    ({"settings": {"AGENT_CODE_EXEC_EGRESS": "some"}}, "one of off, packages, geodata, all"),
    ({"settings": {"AGENT_PUBLIC_FETCH_HOSTS": "api.census.gov"}}, "a list of host names"),
    ({"settings": {"AGENT_PUBLIC_FETCH_HOSTS": ["https://api.census.gov"]}}, "a list of host names"),
])
def test_a_rule_that_cannot_be_read_stops_the_boot(tmp_path, body, match):
    with pytest.raises(PluginError, match=match):
        prof.load(str(_write(tmp_path, "bad", body)))


def test_what_a_profile_decides_is_what_the_code_reads(tmp_path):
    _write(tmp_path, "base", {"access": {"use": "contributor", "share": "nobody"},
                              "settings": {"AGENT_ASK_USER": False, "AGENT_DAILY_CREDIT_LIMIT": 3}})
    got = prof.load(str(_write(tmp_path, "top", {
        "extends": "base.json", "access": {"use": "admin"},
        "settings": {"AGENT_ASK_USER": True, "AGENT_CODE_EXEC_EGRESS_HOSTS": ["a.org", ".b.org"]}})))
    assert got.access == {"use": "admin", "share": "nobody"}
    assert got.environment() == {"AGENT_MIN_ROLE": "2", "AGENT_SHARE_ROLE": "0", "AGENT_ASK_USER": "1",
                                 "AGENT_DAILY_CREDIT_LIMIT": "3", "AGENT_CODE_EXEC_EGRESS_HOSTS": "a.org,.b.org"}


def test_the_profile_can_be_given_as_it_is(tmp_path):
    """So that one line of a shipped profile can change without a new image."""
    got = prof.load(' {"extends": "production", "settings": {"AGENT_DAILY_CREDIT_LIMIT": 5}}')
    shipped = prof.load("production")
    assert got.name == "production" and got.settings == {**shipped.settings, "AGENT_DAILY_CREDIT_LIMIT": "5"}
    assert got.disabled == shipped.disabled and got.access == shipped.access
    with pytest.raises(PluginError, match="AGENT_PROFILE: not valid JSON"):
        prof.load('{"extends": "production"')


def test_applying_it_fills_what_the_environment_leaves_open():
    env = {"AGENT_PROFILE": _held(AGENT_MAX_TURNS=8, AGENT_ASK_USER=True), "AGENT_MAX_TURNS": " ", "OTHER": "x"}
    assert prof.apply(env).name == "ours"
    assert env == {"AGENT_PROFILE": env["AGENT_PROFILE"], "AGENT_MAX_TURNS": "8", "AGENT_ASK_USER": "1", "OTHER": "x"}
    before = dict(env)
    prof.apply(env)
    assert env == before, "a process started by one that applied it reads the same"
    bare = {"OTHER": "x"}
    assert prof.apply(bare) is prof.NONE and bare == {"OTHER": "x"}


@pytest.mark.parametrize("settings,line,same", [
    ({"AGENT_ASK_USER": True}, ("AGENT_ASK_USER", "true"), True), ({"AGENT_ASK_USER": False}, ("AGENT_ASK_USER", "off"), True),
    ({"AGENT_DAILY_CREDIT_LIMIT": 3}, ("AGENT_DAILY_CREDIT_LIMIT", "3.0"), True),
    ({"AGENT_CODE_EXEC_EGRESS_HOSTS": ["a.org", "b.org"]}, ("AGENT_CODE_EXEC_EGRESS_HOSTS", "b.org, a.org"), True),
    ({"AGENT_CODE_EXEC_EGRESS": "off"}, ("AGENT_CODE_EXEC_EGRESS", "packages"), False),
    ({"AGENT_ASK_USER": False}, ("AGENT_ASK_USER", "1"), False),
    ({"AGENT_CODE_EXEC_EGRESS_HOSTS": ["a.org"]}, ("AGENT_CODE_EXEC_EGRESS_HOSTS", "a.org,b.org"), False),
])
def test_a_line_left_in_the_environment_does_not_undo_a_rule(settings, line, same):
    name, value = line
    env = {"AGENT_PROFILE": _held(**settings), name: value}
    if same:
        prof.apply(env)
        assert env[name] == value
    else:
        with pytest.raises(PluginError, match=f"the ours profile and the environment disagree: {name} is '{value}' there"):
            prof.apply(env)


def test_a_disagreement_about_a_right_names_it_as_the_profile_does():
    env = {"AGENT_PROFILE": "beta", "AGENT_MIN_ROLE": "4"}
    with pytest.raises(PluginError, match=r"AGENT_MIN_ROLE \(access.use\) is '4' there and '2' here"):
        prof.apply(env)


def test_the_roles_are_the_platforms():
    from agent_runtime import identity

    words = {number: word for word, number in prof.WHO.items() if word not in ("nobody", "everyone")}
    assert words == {number: name.lower() for number, name in identity.ROLE_NAMES.items()}
    assert prof.WHO["nobody"] < min(words) and prof.WHO["everyone"] > max(words)


def _readers():
    """Each setting a profile may hold: a value that is not the default, and what the code that uses it
    then answers."""
    from agent_runtime import (admin_run, ask_user, client_profile, code_execution, conversation_log, file_store,
                               live_kernels, lumen_failover, public_data_tools, single_loop, skill_sources, subagents,
                               turn_control, usage_limit, user_examples, user_skills, zone_sweeps)
    from gateway import request_contract
    from gateway.egress import policy as egress
    from gateway.model_proxy import meter, policy as models
    from rag_pipeline.search import web_utils

    mb = 1024 * 1024
    return {
        "AGENT_DAILY_CREDIT_LIMIT": (7.5, usage_limit.credit_limit, 7.5),
        "AGENT_LUMEN_POOL_COINS": (40, lumen_failover.pool_coins, 40),
        "AGENT_MAX_TURNS": (5, lambda: turn_control._limits()[0], 5),
        "AGENT_MAX_TURNS_PER_USER": (0, lambda: turn_control._limits()[1], 0),
        "AGENT_TURN_DEADLINE_SECONDS": (0, meter.deadline_seconds, None),
        "AGENT_LLM_PROVIDER": ("lumen", lumen_failover.enabled, True),
        "LUMEN_MODEL": ("a/b-1:c", lambda: ("lumen", "a/b-1:c") in models.process_defaults(), True),
        "AGENT_LOOP": ("peers", single_loop.selected, False),
        "AGENT_VALIDATION": (False, client_profile.validation_default, False),
        "AGENT_ASK_USER": (True, ask_user.enabled, True),
        "AGENT_ASK_USER_MAX": (0, ask_user.max_questions, 0),
        "AGENT_SUBAGENTS": (True, subagents.enabled, True),
        "AGENT_SUBAGENTS_PER_TURN": (2, subagents.per_turn, 2),
        "AGENT_SUBAGENT_MAX_STEPS": (9, subagents.step_limit, 9),
        "AGENT_WEB_ENABLED": (False, web_utils.web_enabled, False),
        "AGENT_WEB_MAX_SEARCHES_PER_TURN": (0, web_utils.max_searches_per_turn, 0),
        "AGENT_WEB_MAX_FETCHES_PER_TURN": (5, web_utils.max_fetches_per_turn, 5),
        "AGENT_PUBLIC_FETCH": (True, public_data_tools.is_enabled, True),
        "AGENT_PUBLIC_FETCH_HOSTS": (["a.org", ".b.org"], public_data_tools.allowed_hosts, ["a.org", ".b.org"]),
        "AGENT_PUBLIC_FETCH_PER_TURN": (4, lambda: public_data_tools._int_env("AGENT_PUBLIC_FETCH_PER_TURN", 10), 4),
        "AGENT_PUBLIC_FETCH_MAX_MB": (4, lambda: public_data_tools._int_env("AGENT_PUBLIC_FETCH_MAX_MB", 50), 4),
        "AGENT_EMBED_ASK_ABOVE_TILES": (0, zone_sweeps.ask_above, 0),
        "AGENT_EMBED_MAX_TILES": (70, zone_sweeps.most, 70),
        "AGENT_CODE_EXEC": (False, code_execution.is_code_exec_enabled, False),
        "AGENT_CODE_EXEC_EGRESS": ("packages", egress.level, "packages"),
        "AGENT_CODE_EXEC_EGRESS_ALLOW_ALL": (True, lambda: _with("AGENT_CODE_EXEC_EGRESS", "all", egress.level), "all"),
        "AGENT_CODE_EXEC_EGRESS_HOSTS": (["a.org"], egress.extra_hosts, ["a.org"]),
        "AGENT_CODE_EXEC_EGRESS_BLOCK": (["b.org"], egress.blocked_hosts, ["b.org"]),
        "AGENT_CODE_EXEC_EGRESS_MAX_REQUESTS": (7, egress.max_requests, 7),
        "AGENT_CODE_EXEC_EGRESS_MAX_MB": (7, egress.max_mb, 7),
        "AGENT_CODE_EXEC_EGRESS_PER_MINUTE": (7, egress.per_minute, 7),
        # For someone their hub lets in: for anyone else a kernel starts in the sandbox (test_hub_kernel).
        "AGENT_NOTEBOOK_KERNEL": ("hub", lambda: _where_a_kernel_starts(live_kernels), "hub"),
        "AGENT_NOTEBOOK_KERNELS_MAX": (2, live_kernels.max_kernels, 2),
        "AGENT_NOTEBOOK_KERNELS_PER_USER": (3, live_kernels.kernels_each, 3),
        "AGENT_NOTEBOOK_KERNEL_IDLE_S": (60, live_kernels.idle_seconds, 60),
        "AGENT_SKILLS_MAX_PER_USER": (3, user_skills.max_skills_per_user, 3),
        "AGENT_SKILLS_MAX_FILES": (3, user_skills.max_files, 3),
        "AGENT_SKILLS_MAX_MB": (3, user_skills.max_bytes, 3 * mb),
        "AGENT_SKILLS_GITHUB_MAX_MB": (3, skill_sources.max_download_bytes, 3 * mb),
        "AGENT_EXAMPLES_MAX_PER_USER": (3, user_examples.max_examples_per_user, 3),
        "AGENT_EXAMPLES_MAX_STEPS": (3, user_examples.max_steps, 3),
        "AGENT_EXAMPLES_MAX_FILES": (3, user_examples.max_files, 3),
        "AGENT_EXAMPLES_MAX_MB": (3, user_examples.max_bytes, 3 * mb),
        "AGENT_CONVERSATION_LOG": (True, conversation_log.enabled, True),
        "AGENT_CONVERSATION_LOG_TTL_DAYS": (0, conversation_log.ttl_days, 0),
        "AGENT_FILE_RETENTION_DAYS": (0.5, file_store._retention_seconds, 43200),
        "AGENT_FILES_MAX_MB_PER_USER": (3, file_store.limit_bytes, 3 * mb),
        "AGENT_UPLOAD_MAX_MB": (0, request_contract.upload_max_mb, 0),
        "AGENT_ADMIN_MAX_RUNS": (4, lambda: admin_run._setting(admin_run.PLACES_ENV, 2, 1), 4),
        "AGENT_ADMIN_AUTO_ROUNDS": (0, admin_run.auto_rounds, 0),
    }


def _where_a_kernel_starts(live_kernels):
    with pytest.MonkeyPatch.context() as patch:
        patch.setitem(live_kernels.AVAILABLE, "hub", lambda: True)
        return live_kernels.chosen_backend()


def _with(name, value, read):
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv(name, value)
        return read()


@pytest.mark.parametrize("name", sorted(prof.SETTINGS))
def test_each_setting_is_one_that_the_code_reads(unset, name):
    """And as the profile means it: a 0 that the code took for "not set" would raise a limit to its default."""
    readers = _readers()
    assert set(readers) == set(prof.SETTINGS)
    value, read, answers = readers[name]
    if name == "LUMEN_MODEL":
        unset.setenv("AGENT_LLM_PROVIDER", "lumen")
    assert read() != answers, "the default would pass this test"
    env = prof.load(_held(**{name: value})).environment()
    unset.setenv(name, env[name])
    assert read() == answers


@pytest.mark.parametrize("name,off", [("AGENT_ASK_USER", False), ("AGENT_SUBAGENTS", False), ("AGENT_PUBLIC_FETCH", False),
                                      ("AGENT_CONVERSATION_LOG", False), ("AGENT_WEB_ENABLED", True),
                                      ("AGENT_CODE_EXEC", True), ("AGENT_VALIDATION", True)])
def test_a_switch_is_read_both_ways(unset, name, off):
    """The other way round from the one above."""
    _, read, _ = _readers()[name]
    unset.setenv(name, prof.load(_held(**{name: off})).environment()[name])
    assert read() is off


# --- the releases ----------------------------------------------------------------------------------

def _as_deployed(monkeypatch, name):
    reg = _use(monkeypatch, name)
    for setting, value in reg.profile.environment().items():
        monkeypatch.setenv(setting, value)
    return reg


def test_what_the_first_release_opens_to_whom(unset, tmp_path):
    from agent_runtime import access, identity

    unset.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path))
    _as_deployed(unset, "production")
    may = {role: {r for r in prof.RIGHTS if access.may(identity.User(id=f"http://x/{role}", role=role), r)}
           for role in identity.ROLE_NAMES}
    assert may[10] == may[8] == may[5] == set() and may[4] == {"use"}
    assert may[3] == {"use", "moderate"} and may[2] == may[1] == {"use", "create", "moderate"}
    access.name("http://x/4", ["create"])
    assert access.may(identity.User(id="http://x/4", role=4), "create"), "a creator is named"
    access.name("http://x/4", ["share"])
    assert not access.may(identity.User(id="http://x/4", role=4), "share"), "and nobody can be named to share"


def test_the_beta_is_the_release_for_the_people_invited(unset, tmp_path):
    from agent_runtime import access, identity

    unset.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path))
    beta, release = _as_deployed(unset, "beta").profile, prof.load("production")
    assert beta.settings == release.settings and beta.disabled == release.disabled and beta.admin_scope == "plugin"
    guest = identity.User(id="http://x/9", role=8)
    assert [access.may(identity.User(id="http://x/1", role=r), "use") for r in (2, 3, 4)] == [True, False, False]
    assert not access.may(guest, "use")
    access.name(guest.id, ["use"])
    assert access.may(guest, "use")


def test_what_the_release_leaves_out(unset):
    from agent_runtime import access

    reg = _as_deployed(unset, "production")
    here = {p.id for p in reg.plugins()}
    assert not here & {"ask_user", "subagents", "platform_jupyter", "compute_env", "auto_approve"}
    assert here >= {"map", "create_mode", "skills", "user_plugins", "rules", "geocode"}
    assert access.off("share") and catalog.describe(fresh=True)["market"] is False
    assert reg.profile.admin_scope == "plugin"


def test_there_is_a_market_where_something_can_be_in_it(monkeypatch, tmp_path):
    """What people share, or a built-in to install."""
    def market(**env):
        for name, value in env.items():
            monkeypatch.setenv(name, value)
        plugins.reset_registry()
        return catalog.describe(fresh=True)["market"]

    offered = [p.id for p in plugins.registry().plugins() if p.offer == "install"]
    assert offered and market() is True
    assert market(AGENT_SHARE_ROLE="0") is True, "there are built-ins to install"
    assert market(AGENT_PLUGINS_DISABLED=",".join(offered)) is False
    assert market(AGENT_SHARE_ROLE="4") is True


def test_a_request_does_not_choose_the_loop_that_a_profile_settles(monkeypatch):
    from agent_runtime import single_loop

    assert single_loop.requested({"agentLoop": "peers"}) == "peers"
    _use(monkeypatch, _held(AGENT_MAX_TURNS=8))
    assert single_loop.requested({"agentLoop": "peers"}) == "peers", "a profile that does not speak of it"
    _use(monkeypatch, _held(AGENT_LOOP="single"))
    assert single_loop.requested({"agentLoop": "peers"}) is None


def test_compose_leaves_a_profiles_settings_to_the_profile():
    """A default pinned in compose would disagree with every profile that says otherwise, and stop it."""
    import re

    text = "\n".join(p.read_text(encoding="utf-8") for p in sorted(prof.ROOT.glob("docker-compose*.yml")))
    lines = re.findall(r"^\s*-\s*([A-Z_]+)=(.*)$", text, re.M)
    pinned = {name: value for name, value in lines if name in {*prof.SETTINGS, *prof.RIGHTS.values()}
              and not re.fullmatch(r"\$\{" + name + r":-\}", value)}
    # The maintainer's decision for the deployment (stage 135); .env turns it off for a profile that does.
    assert pinned == {"AGENT_CONVERSATION_LOG": "${AGENT_CONVERSATION_LOG:-1}"}
