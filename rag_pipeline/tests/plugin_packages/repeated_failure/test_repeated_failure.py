"""The repeated_failure plugin (stage 144): from the second failure of a tool with the same error
in a turn, the model is told so; a first failure, a different error, a success and a repeat
answered from the record are not counted."""
from __future__ import annotations

import json

from agent_runtime import turn_log
from agent_runtime.plugins import TurnContext, packages
from agent_runtime.plugins.catalog import _kind
from agent_runtime.plugins.packages import repeated_failure as rf

DOCKER = json.dumps({"ok": False, "exit_code": None, "stdout": "",
                     "stderr": "Cannot connect to the Docker daemon at unix:///var/run/docker.sock. "
                               "Is the docker daemon running?\n"})


def _result(log, name, args, content, status=None, memo_of=None):
    log.record_result(peer="analyze", run=None, name=name, args=args, call_id=None,
                      content=content, status=status, memo_of=memo_of)
    return rf.result_note({"name": name, "args": args, "id": "c"},
                          {"content": content, "status": status}, TurnContext(peer="analyze"))


def test_the_second_failure_with_the_same_error_is_noted():
    log = turn_log.new_log()
    with turn_log.bind(log, "analyze", None):
        assert _result(log, "execute_code", {"code": "a"}, DOCKER) is None
        note = _result(log, "execute_code", {"code": "b"}, DOCKER)
    assert note.startswith("execute_code has failed 2 times in this turn with the same error: "
                           "\"Cannot connect to the Docker daemon")
    assert "Changing its arguments has not changed that" in note


def test_a_different_error_a_success_and_another_tool_are_not_counted():
    log = turn_log.new_log()
    with turn_log.bind(log, "analyze", None):
        _result(log, "execute_code", {"code": "a"}, DOCKER)
        assert _result(log, "execute_code", {"code": "b"},
                       json.dumps({"ok": False, "stderr": "NameError: name 'gpd' is not defined"})) is None
        assert _result(log, "execute_code", {"code": "c"}, json.dumps({"ok": True})) is None
        assert _result(log, "web_fetch", {"url": "u"}, json.dumps({"ok": False, "stderr": DOCKER})) is None


def test_a_repeat_answered_from_the_record_is_not_a_new_failure():
    log = turn_log.new_log()
    with turn_log.bind(log, "analyze", None):
        _result(log, "execute_code", {"code": "a"}, DOCKER)
        assert _result(log, "execute_code", {"code": "a"}, DOCKER, memo_of=1) is None


def test_the_signature_is_a_tracebacks_last_line_with_numbers_blanked():
    tb = 'Traceback (most recent call last):\n  File "x.py", line 12, in <module>\nKeyError: 42\n'
    assert rf.signature(tb) == "KeyError: #"
    assert rf.signature("HTTP 503 from 10.0.0.1\nmore") == "HTTP # from #.#.#.#"
    assert rf.signature("") == ""


def test_it_is_discovered_as_guidance_that_binds_nothing():
    assert "repeated_failure" in {p.id for p in packages.discover()}
    assert rf.PLUGIN.tools is None and _kind(rf.PLUGIN) == "guidance"
