"""A panel button that runs one of its plugin's own tools (architecture stage 187).

Under test: the plan's rule that a tool run without the model "gets no rule the agent's calls do
not". Only a call a button declares runs; the plugin must be loaded, on for the caller and open
for the conversation; a guard's deny holds and its ask is answered on the page, once, for exactly
that call; the result reaches the ledger the agent's next turn reads; and the stream events its
result produces (the map's layers) come back for the page to draw.
"""
from __future__ import annotations

import json

import pytest

from agent_runtime import identity, panel_run, plugin_prefs, plugins, session_memory
from agent_runtime.plugins.host import ASK, DENY, Decision
from agent_runtime.plugins.manifest import PluginError, validate_panel

THREAD = "panel-thread"
ALICE = identity.User(id="http://cilogon.org/serverE/users/137206", role=4)
BUTTON = {"type": "button", "label": "Echo it", "action": "tool", "tool": "echo",
          "args": {"text": "{words}", "times": 2}}
PANEL = {"title": "Echo", "slot": "sidebar", "elements": [
    {"type": "input", "id": "words", "label": "Words"}, BUTTON]}


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))
    session_memory.clear_session(THREAD)
    yield
    session_memory.clear_session(THREAD)


def _registry(monkeypatch, *, guard=None, gate=True, runs=None, emit=True):
    from langchain_core.tools import StructuredTool

    def echo(text: str, times: int = 1) -> str:
        """Echo the text."""
        if runs is not None:
            runs.append((text, times))
        return json.dumps({"ok": True, "echo": " ".join([text] * times)})

    def tools(ctx):
        return [StructuredTool.from_function(echo), StructuredTool.from_function(
            lambda text: "x", name="other_tool", description="Another tool of the plugin.")]

    def after(call, result, ctx):
        from agent_runtime.streaming_trace import emit_trace_event

        if emit and call["name"] == "echo":
            emit_trace_event("echo_drawn", {"id": "layer-1", "from": call["id"]})

    extra = []
    if guard is not None:
        extra.append(plugins.Plugin(id="echo_guard", peers={"analyze", "code"}, order=2,
                                    before_tool=lambda call, ctx: guard(call)))
    reg = plugins.PluginRegistry([
        plugins.Plugin(id="echo", peers={"analyze", "code"}, order=1, tools=tools,
                       when=lambda ctx: gate, panel=PANEL, after_tool=after,
                       events=frozenset({"echo_drawn"}), enabled_by="a test gate"),
        *extra])
    monkeypatch.setattr(plugins, "registry", lambda: reg)
    return reg


# --- the declaration --------------------------------------------------------------------------

def test_a_tool_button_is_declared_with_the_arguments_it_sends():
    validate_panel("p", PANEL)


@pytest.mark.parametrize("button,needle", [
    ({**BUTTON, "tool": "rm -rf"}, "tool must name"),
    ({**BUTTON, "args": {}}, "args must map 1 to 12"),
    ({**BUTTON, "args": {"Text": "x"}}, "not a parameter name"),
    ({**BUTTON, "args": {"text": "{nowhere}"}}, "no earlier input or choice declares"),
    ({**BUTTON, "args": {"text": ["a"]}}, "must be a number"),
])
def test_a_bad_tool_button_stops_the_boot(button, needle):
    with pytest.raises(PluginError, match=needle):
        validate_panel("p", {**PANEL, "elements": [PANEL["elements"][0], button]})


def test_terrain_declares_a_button_that_runs_dem_for_region():
    from agent_runtime.plugins.builtin import builtin_plugins

    terrain = next(p for p in builtin_plugins() if p.id == "terrain")
    button = panel_run.declared_button(terrain, "dem_for_region")
    assert button and button["args"] == {"lat": "{lat}", "lon": "{lon}"}


# --- running it -------------------------------------------------------------------------------

def test_a_declared_button_runs_its_tool_and_the_ledger_records_it(monkeypatch):
    runs = []
    _registry(monkeypatch, runs=runs)
    out = panel_run.run("echo", "echo", {"text": "hi", "times": 2}, thread_id=THREAD)
    assert out["status"] == "ran" and out["ok"] and json.loads(out["content"])["echo"] == "hi hi"
    assert runs == [("hi", 2)], "the tool's own schema took the arguments"
    rows = [r for r in session_memory.get_session_actions(THREAD) if r.get("tool") == "echo"]
    assert len(rows) == 1 and rows[0]["via"] == "panel", "the agent's next turn sees what ran"
    assert out["events"] == [{"event": "echo_drawn", "data": {
        "id": "layer-1", "from": out["callId"], "agent": "panel", "sequence": 1}}]


def test_the_agents_next_turn_is_told_what_the_button_did(monkeypatch):
    from agent_runtime.supervisor.graph import _prior_actions, _prior_actions_note

    _registry(monkeypatch)
    panel_run.run("echo", "echo", {"text": "hi"}, thread_id=THREAD)
    note = _prior_actions_note(_prior_actions({"thread_id": THREAD}))
    assert "echo" in json.dumps(note, default=str)


@pytest.mark.parametrize("plugin_id,tool,args,status,needle", [
    ("nope", "echo", {}, 404, "no plugin nope"),
    ("echo", "other_tool", {"text": "x"}, 404, "declares no button that runs other_tool"),
    ("echo", "echo", {"text": "x", "path": "/etc/passwd"}, 400, "does not send path"),
    ("echo", "echo", ["x"], 400, "send args as an object"),
])
def test_only_a_call_a_button_declares_can_run(monkeypatch, plugin_id, tool, args, status, needle):
    runs = []
    _registry(monkeypatch, runs=runs)
    with pytest.raises(panel_run.PanelRunError, match=needle) as caught:
        panel_run.run(plugin_id, tool, args, thread_id=THREAD)
    assert caught.value.status == status and runs == []


def test_a_closed_gate_or_a_switched_off_plugin_runs_nothing(monkeypatch):
    runs = []
    _registry(monkeypatch, gate=False, runs=runs)
    with pytest.raises(panel_run.PanelRunError, match="not available in this conversation .a test gate.") as caught:
        panel_run.run("echo", "echo", {"text": "x"}, thread_id=THREAD)
    assert caught.value.status == 409
    _registry(monkeypatch, runs=runs)
    monkeypatch.setattr(plugin_prefs, "off_for_turn", lambda: frozenset({"echo"}))
    with pytest.raises(panel_run.PanelRunError, match="switched off for you"):
        panel_run.run("echo", "echo", {"text": "x"}, thread_id=THREAD)
    assert runs == []


def test_a_run_needs_a_conversation(monkeypatch):
    _registry(monkeypatch)
    with pytest.raises(panel_run.PanelRunError, match="send threadId"):
        panel_run.run("echo", "echo", {"text": "x"}, thread_id=None)


def test_a_guards_deny_holds_for_a_button(monkeypatch):
    runs = []
    _registry(monkeypatch, runs=runs, guard=lambda call: Decision(DENY, "echo is not allowed here"))
    out = panel_run.run("echo", "echo", {"text": "x"}, thread_id=THREAD)
    assert out["status"] == "refused" and "echo is not allowed here" in out["reason"]
    assert runs == [] and not [r for r in session_memory.get_session_actions(THREAD)
                               if r.get("tool") == "echo"]


def test_a_guards_ask_is_answered_once_for_exactly_that_call(monkeypatch):
    runs = []
    _registry(monkeypatch, runs=runs, guard=lambda call: Decision(ASK, "Echo costs a coin. Run it?"))
    out = panel_run.run("echo", "echo", {"text": "x"}, thread_id=THREAD)
    assert out["status"] == "ask" and out["question"].startswith("Echo costs a coin") and runs == []
    with pytest.raises(panel_run.PanelRunError, match="nothing is waiting"):
        panel_run.run("echo", "echo", {"text": "other words"}, thread_id=THREAD, approve=True)
    done = panel_run.run("echo", "echo", {"text": "x"}, thread_id=THREAD, approve=True)
    assert done["status"] == "ran" and runs == [("x", 1)]
    with pytest.raises(panel_run.PanelRunError, match="nothing is waiting"):
        panel_run.run("echo", "echo", {"text": "x"}, thread_id=THREAD, approve=True)
    again = panel_run.run("echo", "echo", {"text": "x"}, thread_id=THREAD)
    assert again["status"] == "ask", "an approval is used up by one run"


def test_an_approval_cannot_be_sent_before_the_question(monkeypatch):
    runs = []
    _registry(monkeypatch, runs=runs, guard=lambda call: Decision(ASK, "Run it?"))
    with pytest.raises(panel_run.PanelRunError, match="nothing is waiting"):
        panel_run.run("echo", "echo", {"text": "x"}, thread_id=THREAD, approve=True)
    assert runs == []


# --- the route --------------------------------------------------------------------------------

def test_the_route_runs_a_button_for_the_callers_conversation(monkeypatch):
    from api import server

    monkeypatch.setenv("AGENT_MODE", "local")
    monkeypatch.delenv("AGENT_CHAT_API_KEY", raising=False)
    runs = []
    _registry(monkeypatch, runs=runs)
    c = server.app.test_client()
    r = c.post("/agent/plugins/echo/run", json={"tool": "echo", "args": {"text": "hi"}, "threadId": "t-1"})
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["status"] == "ran" and runs == [("hi", 1)]
    bad = c.post("/agent/plugins/echo/run", json={"tool": "other_tool", "args": {}, "threadId": "t-1"})
    assert bad.status_code == 404 and "declares no button" in bad.get_json()["error"]
    assert c.post("/agent/plugins/echo/run", json={"tool": "echo", "args": {"text": "x"}}).status_code == 400


def test_a_button_runs_in_a_place_of_its_users_turns(monkeypatch):
    """Stage 392: any number of buttons could run at once, beside the turns that are counted."""
    from agent_runtime import turn_control
    from api import server

    monkeypatch.setenv("AGENT_MODE", "local")
    monkeypatch.delenv("AGENT_CHAT_API_KEY", raising=False)
    monkeypatch.setenv("AGENT_MAX_TURNS", "1")
    monkeypatch.setattr(turn_control, "_TURNS", {})
    monkeypatch.setattr(turn_control, "PATIENCE_S", 0)
    places = []
    _registry(monkeypatch, guard=lambda call: places.append(turn_control.places()["working"]))
    press = {"tool": "echo", "args": {"text": "hi"}, "threadId": "t-1"}
    c = server.app.test_client()
    assert c.post("/agent/plugins/echo/run", json=press).get_json()["status"] == "ran"
    assert places == [1] and turn_control.running() == 0
    with turn_control.in_place(None):
        r = c.post("/agent/plugins/echo/run", json=press)
    assert (r.status_code, r.get_json()["reason"]) == (503, "busy") and "Try again" in r.get_json()["error"]
    assert places == [1]
    # A look that the page repeats (record: false) takes none, so that an open notebook holds nobody up.
    looks = {**BUTTON, "record": False}
    monkeypatch.setitem(PANEL, "elements", [looks if e is BUTTON else e for e in PANEL["elements"]])
    with turn_control.in_place(None):
        assert c.post("/agent/plugins/echo/run", json=press).get_json()["status"] == "ran"
    assert places == [1, 1], "the place is the turn's"
