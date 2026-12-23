"""A tool call's time limit and retries, and Stop while a tool is waited for (stages 141 and 382)."""
from __future__ import annotations

import logging
import re
import threading
import time

import pytest
from langchain_core.messages import ToolMessage

from agent_runtime import executor_factory as ef, identity, plugins, streaming_trace, tool_limits, turn_control, turn_log
from agent_runtime.plugins import Plugin, PluginError, PluginRegistry, ToolFlags
from agent_runtime.plugins.manifest import BOTH, OWN_LIMIT


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for env in (tool_limits.TIMEOUTS_ENV, tool_limits.RETRIES_ENV):
        monkeypatch.delenv(env, raising=False)
    monkeypatch.setattr(tool_limits, "_ABANDONED", {})
    monkeypatch.setattr(turn_control, "_TURNS", {})


@pytest.fixture
def gate():
    """What a call waits for that does not answer. Opened at the end, so that no thread stays."""
    release = threading.Event()
    yield release
    release.set()


def _declare(monkeypatch, **flags):
    reg = PluginRegistry([Plugin(id="slowish", peers=BOTH, order=1, tools=lambda ctx: [], flags=flags)])
    monkeypatch.setattr(plugins, "registry", lambda: reg)
    return reg


def _call(name, run, call_id="call_1", peer="analyze"):
    with turn_log.bind(turn_log.new_log(), peer, None):
        return ef.run_tool_with_memo(name, {"q": call_id}, call_id, run)


def _until(what):
    for _ in range(200):
        if what():
            return True
        time.sleep(0.02)
    return False


# --- the limit ----------------------------------------------------------------------------------

def test_a_tool_that_declares_nothing_has_the_hosts_limit(monkeypatch, gate):
    _declare(monkeypatch, other=ToolFlags(timeout_s=OWN_LIMIT))
    assert tool_limits.limits_for("plain", plugins.registry().flags("plain")) == (tool_limits.DEFAULT_S, 0, True)
    monkeypatch.setattr(tool_limits, "DEFAULT_S", 0.2)
    assert "did not finish within 0.2 s" in _call("plain", lambda: gate.wait(20) and "late").content


def test_the_operator_overrides_the_declaration_and_a_bad_value_keeps_it(monkeypatch):
    flags = ToolFlags(timeout_s=30, retries=1)
    assert tool_limits.limits_for("t", flags) == (30, 1, True)
    monkeypatch.setenv(tool_limits.TIMEOUTS_ENV, "t=5, other=9, free=0")
    monkeypatch.setenv(tool_limits.RETRIES_ENV, "t=7")
    assert tool_limits.limits_for("t", flags) == (5.0, tool_limits.MAX_RETRIES, True)
    assert tool_limits.limits_for("free", ToolFlags())[0] is None, "0 is no limit"
    monkeypatch.setenv(tool_limits.TIMEOUTS_ENV, "t=soon")
    assert tool_limits.limits_for("t", flags)[0] == 30
    assert tool_limits.limits_for("u", None) == (None, 0, True), "no plugin's tool, and nothing set for it"


def test_a_tool_that_is_no_plugins_has_what_the_operator_set(monkeypatch, gate):
    caller = threading.current_thread()
    assert tool_limits.run_limited("u", threading.current_thread) is caller, "otherwise it is run as it is"
    monkeypatch.setenv(tool_limits.TIMEOUTS_ENV, "u=0.1")
    assert "did not finish within 0.1 s" in tool_limits.run_limited("u", lambda: gate.wait(20))


def test_a_plugin_can_set_the_limit_of_tools_it_cannot_name(monkeypatch):
    reg = _declare(monkeypatch, **{"*": ToolFlags(timeout_s=OWN_LIMIT), "named": ToolFlags(timeout_s=5)})
    reg._built_by.update(a_users_tool="slowish", named="slowish")
    assert [reg.flags(name).timeout_s for name in ("a_users_tool", "named", "somebody_elses")] == [OWN_LIMIT, 5, None]
    assert plugins.builtin.builtin_plugins()                # and it is what users' own tools have
    [users] = [p for p in plugins.builtin.builtin_plugins() if p.id == "user_plugins"]
    assert users.flags["*"].timeout_s == OWN_LIMIT
    with pytest.raises(PluginError, match="only timeout_s and retries"):     # the others make sets of names
        Plugin(id="wide", peers=BOTH, order=1, flags={"*": ToolFlags(map_only=True)})


def test_a_call_past_its_limit_frees_the_turn_with_a_reason(monkeypatch, gate):
    _declare(monkeypatch, slow=ToolFlags(timeout_s=0.3))
    started = time.monotonic()
    out = _call("slow", lambda: gate.wait(20) and "late")
    took = time.monotonic() - started
    assert took < 2, took
    assert isinstance(out, ToolMessage) and out.status == "error"
    assert "did not finish within 0.3 s" in out.content and "try another way" in out.content
    assert tool_limits.abandoned("slow") == 1
    gate.set()                                      # the service answers at last
    assert _until(lambda: tool_limits.abandoned("slow") == 0), "a call that finishes is no longer counted"


def test_a_service_that_stopped_answering_does_not_collect_threads(monkeypatch, gate):
    _declare(monkeypatch, wedged=ToolFlags(timeout_s=0.1))
    ran = []

    def run():
        ran.append(1)
        gate.wait(20)
        return "late"

    for i in range(4):
        out = _call("wedged", run, call_id=f"call_{i}")
    assert len(ran) == tool_limits.MAX_ABANDONED, "refused once two calls are still running"
    assert "was not called" in out.content and "not call it again" in out.content
    monkeypatch.setattr(turn_control, "LEFT_S", 0.0)        # as if that were long ago
    _call("wedged", run, call_id="call_9")
    assert len(ran) == 3, "a call that never ends does not take the tool from everybody for good"


def test_the_call_runs_with_the_turns_context(monkeypatch):
    _declare(monkeypatch, who=ToolFlags(timeout_s=5))
    token = identity.set_user(identity.User(id="u1", role=4))
    try:
        out = _call("who", lambda: identity.current_user_id())
    finally:
        identity.reset_user(token)
    assert out == "u1"


def test_a_call_that_raised_is_tried_again_only_for_an_idempotent_tool(monkeypatch):
    _declare(monkeypatch, flaky=ToolFlags(retries=2), effect=ToolFlags(retries=2, idempotent=False))
    tries = {"flaky": 0, "effect": 0}

    def flaky():
        tries["flaky"] += 1
        if tries["flaky"] < 3:
            raise ConnectionError("reset")
        return "ok"

    assert _call("flaky", flaky) == "ok" and tries["flaky"] == 3

    def effect():
        tries["effect"] += 1
        raise ConnectionError("reset")

    with pytest.raises(ConnectionError):
        _call("effect", effect)
    assert tries["effect"] == 1, "a call with an effect is never sent twice"

    tries["flaky"], turn = 0, turn_control.begin(None)
    with turn_control.bound(turn), pytest.raises(turn_control.TurnCancelled):
        _call("flaky", lambda: turn_control.request_cancel(turn.id, None) and flaky())
    assert tries["flaky"] == 1, "nor does a stopped turn try again"


def test_an_error_answer_and_a_time_out_are_not_retried(monkeypatch, gate):
    _declare(monkeypatch, answers=ToolFlags(retries=2), slow=ToolFlags(retries=2, timeout_s=0.1))
    tries = {"answers": 0, "slow": 0}

    def answers():
        tries["answers"] += 1
        return '{"ok": false, "error": "no such place"}'

    def slow():
        tries["slow"] += 1
        gate.wait(20)
        return "late"

    _call("answers", answers)
    out = _call("slow", slow)
    assert tries == {"answers": 1, "slow": 1} and out.status == "error"


def test_the_time_out_is_recorded_and_shown_like_any_failed_result(monkeypatch, gate):
    _declare(monkeypatch, slow=ToolFlags(timeout_s=0.1))
    seen = []
    state = streaming_trace._TRACE_STATE.set(streaming_trace._TraceState(
        sink=seen.append, handler=None, agent_role="agent", agent_dev=True))
    log = turn_log.new_log()
    try:
        with turn_log.bind(log, "analyze", None):
            ef.run_tool_with_memo("slow", {}, "call_1", lambda: gate.wait(20) and "late")
    finally:
        streaming_trace._TRACE_STATE.reset(state)
    [result] = [e for e in log.events if e.get("kind") == "tool_result"]
    assert result["ok"] is False and "did not finish" in result["content"]
    [shown] = [e["data"] for e in seen if e["event"] == "tool_error"]     # the page's row under the call
    assert (shown["tool_name"], shown["message"]) == \
        ("slow", "did not finish within 0.1 s, so this turn goes on without it")


@pytest.mark.parametrize("name", ["slow", "outer"])
def test_a_call_that_ends_after_its_turn_went_on_tells_the_page_nothing(monkeypatch, gate, name):
    """Its row would stand under another call's, and its file beside an answer that has none."""
    _declare(monkeypatch, slow=ToolFlags(timeout_s=0.1), outer=ToolFlags(timeout_s=0.1), inner=ToolFlags())
    seen, ended = [], threading.Event()

    def late():
        gate.wait(20)
        streaming_trace.emit_trace_event("tool_result", {"tool_name": name, "download_url": "/agent/files/f/download"})
        ended.set()

    run = {"slow": late,        # and a call made by such a call, as a subagent's are
           "outer": lambda: ef.run_tool_with_memo("inner", {}, "call_2", late)}[name]
    state = streaming_trace._TRACE_STATE.set(streaming_trace._TraceState(
        sink=seen.append, handler=None, agent_role="agent", agent_dev=True))
    try:
        _call(name, run)
        gate.set()
        assert ended.wait(5)
        streaming_trace.emit_trace_event("tool_result", {"tool_name": "next"})      # the turn itself goes on
    finally:
        streaming_trace._TRACE_STATE.reset(state)
    assert [(e["event"], e["data"]["tool_name"]) for e in seen] == [("tool_error", name), ("tool_result", "next")]


def test_a_call_that_was_given_up_on_ends_at_its_next_look_at_stop(monkeypatch, gate):
    """It would compute on for nobody, and its tool is refused while two such calls run."""
    _declare(monkeypatch, loops=ToolFlags(timeout_s=0.1))

    def loops():
        while not gate.is_set():
            turn_control.raise_if_cancelled()
            time.sleep(0.01)

    assert "did not finish" in _call("loops", loops).content
    assert _until(lambda: tool_limits.abandoned("loops") == 0)


def test_admin_modes_engine_keeps_to_limits_of_its_own(monkeypatch):
    """One of its tools starts an agent, which nobody would end if the call were given up on."""
    _declare(monkeypatch, plain=ToolFlags(timeout_s=0.01))      # a plugin's tool of the same name
    threads = []

    def run():
        threads.append(threading.current_thread())
        time.sleep(0.1)
        return "ok"

    assert _call("plain", run, peer="admin") == "ok" and threads == [threading.current_thread()]


# --- Stop ---------------------------------------------------------------------------------------

@pytest.fixture
def turn(monkeypatch):
    """A turn of Ana's that works, one at a time for each person."""
    monkeypatch.setattr(tool_limits, "GRACE_S", 0.3)
    monkeypatch.setattr(turn_control, "POLL_S", 0.05)
    monkeypatch.setattr(turn_control, "WAIT_S", 0.02)
    monkeypatch.setenv("AGENT_MAX_TURNS_PER_USER", "1")
    handle = turn_control.begin("ana")
    assert _waits(handle) is None
    with turn_control.bound(handle):
        yield handle


def _waits(handle):
    """Why the turn has no place, or None when it has taken one."""
    return next(turn_control.wait_for_place(handle), None)


def _stop_soon(turn):
    threading.Timer(0.1, turn_control.request_cancel, [turn.id, "ana"]).start()


@pytest.mark.parametrize("limit", [None, OWN_LIMIT, 0], ids=["the default", "its own", "none"])
def test_stop_ends_the_wait_for_any_tool(monkeypatch, turn, gate, limit):
    _declare(monkeypatch, service=ToolFlags(timeout_s=limit))
    _stop_soon(turn)
    began = time.monotonic()
    with pytest.raises(turn_control.TurnCancelled):
        _call("service", lambda: gate.wait(20) and "late")
    assert time.monotonic() - began < 3
    assert tool_limits.abandoned("service") == 0, "it says nothing about the service, which others go on using"


def test_a_tool_that_looks_at_stop_itself_gives_its_result(monkeypatch, turn):
    """As a code run does: it kills what it started, and says so."""
    _declare(monkeypatch, runs_code=ToolFlags(timeout_s=OWN_LIMIT))

    def run():
        assert _until(turn_control.cancel_requested)
        return turn_control.STOPPED

    _stop_soon(turn)
    assert _call("runs_code", run) == turn_control.STOPPED


def test_a_limit_that_comes_before_the_grace_is_over_still_ends_the_turn(monkeypatch, turn, gate):
    monkeypatch.setattr(tool_limits, "GRACE_S", 30.0)
    _declare(monkeypatch, service=ToolFlags(timeout_s=0.5))
    _stop_soon(turn)
    with pytest.raises(turn_control.TurnCancelled):
        _call("service", lambda: gate.wait(20) and "late")


def test_what_a_stopped_turn_left_running_keeps_its_users_place(monkeypatch, turn, gate):
    _declare(monkeypatch, service=ToolFlags())
    _stop_soon(turn)
    with pytest.raises(turn_control.TurnCancelled):
        _call("service", lambda: gate.wait(20) and "late")
    turn_control.end(turn)
    assert turn_control.places() == {"working": 0, "waiting": 0}, "an update does not wait for it"
    again = turn_control.begin("ana")
    assert _waits(again) == "Waiting for a step that you stopped to end"
    assert _waits(turn_control.begin("ben")) is None, "somebody else's question works"
    monkeypatch.setenv("AGENT_MAX_TURNS", "2")      # Ben's question and what Ana left behind
    assert _waits(turn_control.begin("eve")) == "Waiting for a free place, 1 before you"
    gate.set()                                      # the call returns
    assert _until(lambda: _waits(again) is None) and again.place == "working"


def test_what_never_ends_keeps_no_place_for_good(monkeypatch, turn):
    monkeypatch.setattr(turn_control, "LEFT_S", 0.0)
    assert turn_control.leave_behind().place == "left"
    turn_control.end(turn)
    assert _waits(turn_control.begin("ana")) is None


def test_a_turn_without_a_place_leaves_none_behind(monkeypatch, gate):
    """An admin's run has a handle for Stop, and takes no place."""
    monkeypatch.setattr(tool_limits, "GRACE_S", 0.1)
    _declare(monkeypatch, service=ToolFlags())
    handle = turn_control.begin("ana")
    with turn_control.bound(handle):
        _stop_soon(handle)
        with pytest.raises(turn_control.TurnCancelled):
            _call("service", lambda: gate.wait(20) and "late")
    assert list(turn_control._TURNS) == [handle.id]


# --- what the calls took ------------------------------------------------------------------------

def test_each_call_is_a_line_of_the_log_that_the_command_reads(monkeypatch, caplog, gate):
    _declare(monkeypatch, quick=ToolFlags(), slow=ToolFlags(timeout_s=0.1), runs_code=ToolFlags(timeout_s=OWN_LIMIT),
             open_ended=ToolFlags(timeout_s=0))
    with caplog.at_level(logging.INFO, logger=tool_limits.logger.name):
        _call("quick", lambda: "ok")
        with pytest.raises(ZeroDivisionError):
            _call("quick", lambda: 1 / 0)
        _call("slow", lambda: gate.wait(20) and "late")
    lines = [r.getMessage() for r in caplog.records]
    said = [line for line in lines if line.startswith("tool call: ")]
    assert [re.sub(r"[0-9.]+ s", "N s", line) for line in said] == [
        "tool call: quick took N s, answered", "tool call: quick took N s, raised", "tool call: slow took N s, given up"]
    said += [f"Dec 23 10:00:0{i} vm agent-api[7]: 2026-12-23 INFO tool call: runs_code took {i * 10}.00 s, answered"
             for i in range(1, 6)] + ["tool call: open_ended took 3.00 s, stopped", "something else"]
    table = [line.split() for line in tool_limits.summary(said).splitlines()]
    assert table[0] == "tool calls median 95 % longest limit raised given up stopped".split()
    assert table[1] == ["runs_code", "5", "30.0", "50.0", "50.0", "its", "own"]
    rows = {row[0]: row[1:] for row in table[1:]}
    assert rows["quick"] == ["2", "0.0", "0.0", "0.0", "300", "1"]
    assert rows["slow"] == ["1", "0.1", "1"], "a call given up on says nothing about how long the tool takes"
    assert rows["open_ended"] == ["1", "none", "1"]
    assert tool_limits.summary(["nothing"]) == "No line of a tool call was read."


# --- the declarations ---------------------------------------------------------------------------

@pytest.fixture
def every_tool(tmp_path, monkeypatch):
    """Every tool that the single loop can bind, by name, with what its plugin declares."""
    for name, value in {"AGENT_FILE_STORAGE_ROOT": tmp_path / "store", "AGENT_CODE_EXEC_WORK_ROOT": tmp_path / "work",
                        "AGENT_QGIS_ENABLED": "1", "AGENT_SUBAGENTS": "1", "AGENT_PUBLIC_FETCH": "1", "AGENT_ASK_USER": "1",
                        "AGENT_EXTRACTION": "1", "RS_EMBED_URL": "http://127.0.0.1:9", "AGENT_MODE": "local",
                        "AGENT_PLATFORM_JUPYTER_URL": "http://127.0.0.1:9", "AGENT_PLATFORM_JUPYTER_USER": "alice",
                        "AGENT_PLATFORM_JUPYTER_TOKEN": "x", "AGENT_NOTEBOOK_KERNEL": "hub"}.items():
        monkeypatch.setenv(name, str(value))
    context = plugins.TurnContext(peer="analyze", unified=True, thread_id="t", input_file_ids=["file_000000000000"],
                                  handles={"single_loop": True})
    registry = plugins.registry()
    return {tool.name: (tool, registry.flags(tool.name)) for tool in registry.resolve_tools(context)}


def test_a_tool_that_is_told_how_long_it_may_take_keeps_that_limit(every_tool):
    """The host's default would cut it off before the time that the call asked for."""
    told = {name for name, (tool, _) in every_tool.items() if any("timeout" in arg or "seconds" in arg for arg in tool.args)}
    assert {"execute_code", "notebook_run", "notebook_execute", "qgis_processing_run", "hub_shell", "hub_run_code",
            "notebook_test_on_platform"} <= told
    assert [name for name in told if every_tool[name][1].timeout_s != OWN_LIMIT] == []


def test_what_waits_for_minutes_without_being_told_keeps_its_own_limit_too():
    """A service that computes, a query sent to six mirrors in turn, a whole agent, a package's tests."""
    slow = {"embed_region", "embed_zones", "segment_region", "embedding_change", "compare_regions", "predict_for_region",
            "predict_from_package", "overpass_search", "spawn_subagent", "plugin_draft_test", "plugin_draft_submit",
            "hub_fetch", "hub_save", "hub_conda_kernel"}
    flags = plugins.registry().flags
    assert [name for name in sorted(slow) if flags(name).timeout_s != OWN_LIMIT] == []


def test_the_hosts_limit_for_those_is_longer_than_any_they_set_themselves():
    from agent_runtime import code_execution, rs_embed_tools, sandboxed_plugins, zone_sweeps
    from agent_runtime.plugins.packages.notebook import kernel_tools
    from agent_runtime.plugins.packages.platform_jupyter import TOTAL_SECONDS, hub_conda, hub_project, hub_run
    from rag_pipeline import qgis_headless_tools

    longest = max(code_execution.MAX_TIMEOUT + code_execution.DEFAULT_INSTALL_TIMEOUT, sandboxed_plugins.RUN_SECONDS,
                  zone_sweeps.TIMEOUT_S, rs_embed_tools._TIMEOUT_S, kernel_tools.MAX_CALL_SECONDS, TOTAL_SECONDS,
                  hub_conda.SECONDS, hub_project.SHELL_MAX_SECONDS, hub_run.MAX_SECONDS,
                  qgis_headless_tools._bounded_timeout(10 ** 9, default=1))
    assert tool_limits.DEFAULT_S < 2 * longest < OWN_LIMIT
