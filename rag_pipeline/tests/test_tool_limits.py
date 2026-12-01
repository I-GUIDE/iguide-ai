"""A tool call's time limit and retries, declared per tool (stage 141, the plan's mount point 3)."""
from __future__ import annotations

import threading
import time

import pytest
from langchain_core.messages import ToolMessage

from agent_runtime import executor_factory as ef, plugins, tool_limits, turn_log
from agent_runtime.plugins import Plugin, PluginRegistry, ToolFlags
from agent_runtime.plugins.manifest import BOTH


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for env in (tool_limits.TIMEOUTS_ENV, tool_limits.RETRIES_ENV):
        monkeypatch.delenv(env, raising=False)
    tool_limits._ABANDONED.clear()
    yield
    tool_limits._ABANDONED.clear()


def _declare(monkeypatch, **flags):
    reg = PluginRegistry([Plugin(id="slowish", peers=BOTH, order=1, tools=lambda ctx: [], flags=flags)])
    monkeypatch.setattr(plugins, "registry", lambda: reg)


def _call(name, run, call_id="call_1"):
    with turn_log.bind(turn_log.new_log(), "analyze", None):
        return ef.run_tool_with_memo(name, {"q": call_id}, call_id, run)


def test_with_nothing_declared_the_call_is_run_as_it_was(monkeypatch):
    _declare(monkeypatch, other=ToolFlags())
    threads = []
    out = _call("plain", lambda: threads.append(threading.current_thread()) or "ok")
    assert out == "ok" and threads == [threading.current_thread()], "no helper thread"


def test_the_operator_overrides_the_declaration_and_a_bad_value_keeps_it(monkeypatch):
    flags = ToolFlags(timeout_s=30, retries=1)
    assert tool_limits.limits_for("t", flags) == (30, 1, True)
    monkeypatch.setenv(tool_limits.TIMEOUTS_ENV, "t=5, other=9")
    monkeypatch.setenv(tool_limits.RETRIES_ENV, "t=7")
    assert tool_limits.limits_for("t", flags) == (5.0, tool_limits.MAX_RETRIES, True)
    monkeypatch.setenv(tool_limits.TIMEOUTS_ENV, "t=soon")
    assert tool_limits.limits_for("t", flags)[0] == 30
    assert tool_limits.limits_for("u", None) == (None, 0, True)


def test_a_call_past_its_limit_frees_the_turn_with_a_reason(monkeypatch):
    _declare(monkeypatch, slow=ToolFlags(timeout_s=0.3))
    release = threading.Event()
    started = time.monotonic()
    out = _call("slow", lambda: release.wait(10) and "late")
    took = time.monotonic() - started
    assert took < 2, took
    assert isinstance(out, ToolMessage) and out.status == "error"
    assert "did not answer within 0.3 s" in out.content and "Try another way" in out.content
    assert tool_limits.abandoned("slow") == 1
    release.set()                                   # the service answers at last
    for _ in range(50):
        if tool_limits.abandoned("slow") == 0:
            break
        time.sleep(0.02)
    assert tool_limits.abandoned("slow") == 0, "a call that finishes is no longer counted"


def test_a_service_that_stopped_answering_does_not_collect_threads(monkeypatch):
    _declare(monkeypatch, wedged=ToolFlags(timeout_s=0.1))
    release = threading.Event()
    ran = []

    def run():
        ran.append(1)
        release.wait(10)
        return "late"

    for i in range(4):
        out = _call("wedged", run, call_id=f"call_{i}")
    assert len(ran) == tool_limits.MAX_ABANDONED, "refused once two calls are still running"
    assert "was not called" in out.content and "Do not call it again" in out.content
    release.set()


def test_the_call_runs_with_the_turns_context(monkeypatch):
    from agent_runtime import identity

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


def test_an_error_answer_and_a_time_out_are_not_retried(monkeypatch):
    _declare(monkeypatch, answers=ToolFlags(retries=2), slow=ToolFlags(retries=2, timeout_s=0.1))
    tries = {"answers": 0, "slow": 0}

    def answers():
        tries["answers"] += 1
        return '{"ok": false, "error": "no such place"}'

    def slow():
        tries["slow"] += 1
        time.sleep(1)
        return "late"

    _call("answers", answers)
    out = _call("slow", slow)
    assert tries == {"answers": 1, "slow": 1} and out.status == "error"


def test_the_time_out_is_recorded_like_any_failed_result(monkeypatch):
    _declare(monkeypatch, slow=ToolFlags(timeout_s=0.1))
    log = turn_log.new_log()
    with turn_log.bind(log, "analyze", None):
        ef.run_tool_with_memo("slow", {}, "call_1", lambda: time.sleep(1) or "late")
    [result] = [e for e in log.events if e.get("kind") == "tool_result"]
    assert result["ok"] is False and "did not answer" in result["content"]
