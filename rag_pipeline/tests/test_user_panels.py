"""A user's own plugin may declare a panel (architecture stage 222; plugin-system-plan.md, frontend
level 1: "Panels for users' own plugins ... the declaration format is the same").

Under test: the declaration is the built-ins' (`manifest.validate_panel`), elements only, and a
tool button may run only the package's own tool, with arguments that are its parameters. A package
may be only a panel (saved prompts, map buttons): it runs nothing and is graded as checked data.
The card carries the panel of the version the user installed. A tool button runs through
`panel_run`, the path a built-in's button takes (guards, turn log, ledger), and only for a user
who installed the plugin and has it on.
"""
from __future__ import annotations

import json

import pytest

from agent_runtime import identity, panel_run, sandboxed_plugins as sp, session_memory, user_skills

ALICE = identity.User(id="http://cilogon.org/serverE/users/137206", role=4)
BOB = identity.User(id="http://cilogon.org/serverE/users/999999", role=4)
THREAD = "user-panel-thread"

PANEL = {"title": "Buffer", "slot": "composer", "elements": [
    {"type": "input", "id": "dist", "label": "Distance (m)", "placeholder": "500"},
    {"type": "button", "label": "Ask for it", "action": "prompt",
     "template": "Buffer the last layer by {dist} m and put it on the map."},
    {"type": "button", "label": "Run it", "action": "tool", "tool": "ring_buffer",
     "args": {"distance_m": "{dist}"}},
    {"type": "button", "label": "Hide buffers", "action": "map",
     "map": {"action": "hide", "layers": {"tool": "ring_buffer"}}},
]}
TOOL = {"name": "ring_buffer", "description": "Buffers a layer by a distance in metres.",
        "parameters": {"distance_m": {"type": "number", "description": "metres"}}}
SOURCE = b"def run(args, files):\n    return {'distance_m': args['distance_m']}\n"
TESTS = [{"args": {"distance_m": 5}, "expect": {"distance_m": 5}}]


def package(panel=PANEL, tool=TOOL, **extra):
    m = {"name": "ring-buffer", "description": "A buffer with its own panel.", "license": "MIT",
         "panel": panel, **({"tool": tool} if tool else {}), **extra}
    files = {"plugin.json": json.dumps(m).encode()}
    if tool:
        files.update({"tool.py": SOURCE, "tests.json": json.dumps(TESTS).encode()})
    return files


@pytest.fixture(autouse=True)
def store(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))
    monkeypatch.setenv("AGENT_CODE_EXEC_WORK_ROOT", str(tmp_path / "work"))
    (tmp_path / "work").mkdir()
    # The host's own tests pass without a sandbox here; the sandbox is not what is under test.
    monkeypatch.setattr(sp, "run_tests", lambda files: {"ok": True, "grade": 2, "results": [
        {"ok": True, "checked": True, "case": 0}]})
    session_memory.clear_session(THREAD)
    yield
    session_memory.clear_session(THREAD)


def errors(files):
    return [i["message"] for i in sp.check(files)["issues"] if i["level"] == "error"]


# --- the declaration --------------------------------------------------------------------------

def test_a_plugin_may_declare_a_panel_of_the_built_ins_shape():
    checked = sp.check(package())
    assert checked["ok"], checked["issues"]
    assert checked["panel"]["title"] == "Buffer"
    assert [e.get("action") for e in checked["panel"]["elements"] if e["type"] == "button"] == [
        "prompt", "tool", "map"]


@pytest.mark.parametrize("panel,needle", [
    ({**PANEL, "widget": "rs-embed-operations", "elements": None}, "elements only"),
    ({**PANEL, "slot": "header"}, "slot must be one of"),
    ({**PANEL, "elements": [{"type": "script", "src": "x.js"}]}, "type must be one of"),
    ({**PANEL, "elements": [*PANEL["elements"][:1], {"type": "button", "label": "X", "action": "tool",
                                                     "tool": "dem_for_region", "args": {"lat": 1}}]},
     "runs dem_for_region, which is not this plugin's tool"),
    ({**PANEL, "elements": [*PANEL["elements"][:1], {"type": "button", "label": "X", "action": "tool",
                                                     "tool": "ring_buffer", "args": {"radius": 1}}]},
     "sends radius, which is not one of ring_buffer's parameters"),
])
def test_a_bad_panel_is_refused_with_the_reason(panel, needle):
    if panel.get("elements") is None:
        panel = {k: v for k, v in panel.items() if k != "elements"}
    assert any(needle in e for e in errors(package(panel))), errors(package(panel))


def test_a_tool_button_needs_the_plugin_to_have_a_tool():
    panel = {**PANEL, "elements": PANEL["elements"][:3]}
    assert any("not this plugin's tool (it has none)" in e for e in errors(package(panel, tool=None)))


def test_a_package_may_be_only_a_panel_and_runs_nothing(monkeypatch):
    monkeypatch.setattr(sp, "run_tests", lambda files: pytest.fail("a panel is data: nothing runs"))
    panel = {**PANEL, "elements": [PANEL["elements"][0], PANEL["elements"][1], PANEL["elements"][3]]}
    record = user_skills.create(ALICE, package(panel, tool=None))
    assert record["verification"]["data_only"] is True and record["verification"]["grade"] == 2
    user_skills.set_public(ALICE, record["id"], True)
    assert user_skills.view(record, ALICE)["panel"]["title"] == "Buffer"


def test_the_card_carries_the_panel_of_the_installed_version():
    record = user_skills.create(ALICE, package())
    user_skills.set_public(ALICE, record["id"], True)
    user_skills.install(BOB, record["id"])
    renamed = {**PANEL, "title": "Buffer v2"}
    user_skills.update(ALICE, record["id"], package(renamed))
    bob = next(i for i in user_skills.list_for(BOB)["installed"] if i["id"] == record["id"])
    assert user_skills.view(bob, BOB)["panel"]["title"] == "Buffer", "Bob's installed version"
    assert user_skills.view(user_skills.get(ALICE, record["id"]), ALICE)["panel"]["title"] == "Buffer v2"


# --- a tool button, pressed ---------------------------------------------------------------------

def _fake_sandbox(monkeypatch, runs):
    from langchain_core.tools import StructuredTool

    def make_tool(record, files, session):
        def call(distance_m: float) -> str:
            runs.append((record["id"], distance_m))
            return json.dumps({"ok": True, "distance_m": distance_m})
        return StructuredTool.from_function(call, name=record["tool"], description="buffer")

    monkeypatch.setattr(sp, "make_tool", make_tool)


def _press(user, plugin_id, args, **kw):
    token = identity.set_user(user)
    try:
        return panel_run.run(plugin_id, "ring_buffer", args, thread_id=THREAD, code_exec=True, **kw)
    finally:
        identity.reset_user(token)


def test_a_user_s_tool_button_runs_their_installed_tool_and_the_ledger_records_it(monkeypatch):
    runs = []
    _fake_sandbox(monkeypatch, runs)
    record = user_skills.create(ALICE, package())
    out = _press(ALICE, record["id"], {"distance_m": "250"})
    assert out["status"] == "ran" and out["ok"], out
    assert runs == [(record["id"], 250.0)]
    rows = session_memory.get_session_actions(THREAD)
    assert rows and rows[-1]["tool"] == "ring_buffer" and rows[-1].get("via") == "panel"


def test_only_the_call_the_button_declares_can_run(monkeypatch):
    runs = []
    _fake_sandbox(monkeypatch, runs)
    record = user_skills.create(ALICE, package())
    with pytest.raises(panel_run.PanelRunError):
        _press(ALICE, record["id"], {"distance_m": "1", "layer": "x"})
    assert runs == []


def test_someone_who_has_not_installed_it_runs_nothing(monkeypatch):
    runs = []
    _fake_sandbox(monkeypatch, runs)
    record = user_skills.create(ALICE, package())
    user_skills.set_public(ALICE, record["id"], True)
    with pytest.raises(panel_run.PanelRunError) as err:
        _press(BOB, record["id"], {"distance_m": "1"})
    assert err.value.status == 404 and runs == []


def test_a_switched_off_plugin_runs_nothing(monkeypatch):
    runs = []
    _fake_sandbox(monkeypatch, runs)
    record = user_skills.create(ALICE, package())
    user_skills.set_on(ALICE, record["id"], False)
    with pytest.raises(panel_run.PanelRunError) as err:
        _press(ALICE, record["id"], {"distance_m": "1"})
    assert err.value.status == 409 and err.value.reason == "switched_off" and runs == []


def test_a_user_s_button_uses_the_panel_of_the_installed_version(monkeypatch):
    """Bob installed the version whose button sends distance_m; Alice's edit to a button that sends
    nothing he can match must not change what his press may run."""
    runs = []
    _fake_sandbox(monkeypatch, runs)
    record = user_skills.create(ALICE, package())
    user_skills.set_public(ALICE, record["id"], True)
    user_skills.install(BOB, record["id"])
    pinned = {**PANEL, "elements": [PANEL["elements"][0], {**PANEL["elements"][2], "args": {"distance_m": 10}}]}
    user_skills.update(ALICE, record["id"], package(pinned))
    assert _press(BOB, record["id"], {"distance_m": "75"})["status"] == "ran"
    with pytest.raises(panel_run.PanelRunError):
        _press(BOB, record["id"], {"distance_m": "10"} | {"x": 1})


def test_create_mode_tests_a_panel_as_data():
    from agent_runtime import create_mode

    create_mode._LAST_FAILURE.clear()
    t = {x.name: x for x in create_mode.make_create_tools("conv::codeexec")}
    call = lambda tool, **kw: json.loads(t[tool].invoke(kw))  # noqa: E731
    panel = {**PANEL, "elements": [PANEL["elements"][0], PANEL["elements"][1]]}
    token = identity.set_user(ALICE)
    try:
        assert call("plugin_draft_start")["ok"]
        for path in list(call("plugin_draft_read").get("draft_files") or []):
            if path != "plugin.json":
                call("plugin_draft_write", path=path, content="")
        manifest = package(panel, tool=None)["plugin.json"].decode()
        assert call("plugin_draft_write", path="plugin.json", content=manifest)["ok"]
        tested = call("plugin_draft_test")
        assert tested["ok"] and tested["kind"] == "panel" and tested["panel"]["title"] == "Buffer", tested
    finally:
        identity.reset_user(token)


def test_a_user_s_panel_may_show_its_own_tool_s_result_as_a_table():
    table = {"type": "table", "tool": "ring_buffer", "columns": [{"key": "distance_m", "label": "Distance"}]}
    assert sp.check(package({**PANEL, "elements": [*PANEL["elements"], table]}))["ok"]
    other = {**table, "tool": "dem_for_region"}
    assert any("no tool button of this panel runs" in e
               for e in errors(package({**PANEL, "elements": [*PANEL["elements"], other]})))
