"""A tool declared not idempotent runs again on an identical call (stage 106).

The repeat memo answers an identical call from the turn's log while no step has produced a new
result since. That is right for a read and wrong for a call with an effect beyond its result.
"""
from agent_runtime import turn_log
from agent_runtime.executor_factory import run_tool_with_memo


def _two_calls(name):
    runs = []
    with turn_log.bind(turn_log.TurnLog(), "analyze"):
        for i in range(2):
            run_tool_with_memo(name, {"x": 1}, f"call_{i}", lambda: runs.append(1) or '{"ok": true}')
    return len(runs)


def test_an_identical_call_is_answered_from_the_log():
    assert _two_calls("memo_probe_read") == 1


def test_a_tool_marked_not_idempotent_runs_both_times():
    turn_log.mark_not_idempotent("memo_probe_effect")
    try:
        assert _two_calls("memo_probe_effect") == 2
    finally:
        turn_log._NOT_IDEMPOTENT.discard("memo_probe_effect")
