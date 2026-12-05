"""A failed model request is kept and can be replayed line by line (architecture stage 278).

No request leaves the process: the session's model raises, and the replay's stream is a list.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from gis_harness import admin_replay as AR
from gis_harness import replay_request as RR


def test_engine_log_keeps_the_request_that_raised_and_takes_its_wrapper_off(tmp_path):
    from langchain_core.messages import HumanMessage, SystemMessage
    from langchain_core.tools import StructuredTool

    from agent_runtime import code_loop

    def read_repo_file(path: str) -> str:
        """Read a file."""
        return ""

    def invoke(messages, config=None):
        raise RuntimeError("Upstream error. Please try again.")

    session = SimpleNamespace(_bound=SimpleNamespace(invoke=invoke),
                              llm=SimpleNamespace(model_name="deepseek-v4-flash", temperature=0.0),
                              tools=[StructuredTool.from_function(read_repo_file)])
    original = code_loop.OwnPeerSession._ask
    log = tmp_path / "A1.engine.log"
    with AR.engine_log(log):
        with pytest.raises(RuntimeError):
            code_loop.OwnPeerSession._ask(session, SystemMessage(content="sys"), [HumanMessage(content="go")], {}, 1)
    assert code_loop.OwnPeerSession._ask is original
    saved = json.loads((tmp_path / "A1.failed_request.json").read_text())
    assert saved["model"] == "deepseek-v4-flash" and saved["error"].startswith("RuntimeError: Upstream error")
    assert saved["temperature"] == 0.0      # stage 285: the hang reproduced only at the engine's 0.0
    assert [m["role"] for m in saved["messages"]] == ["system", "user"]
    assert saved["tools"][0]["function"]["name"] == "read_repo_file"


def test_a_request_that_answers_is_not_kept(tmp_path):
    from langchain_core.messages import AIMessage, SystemMessage

    from agent_runtime import code_loop

    session = SimpleNamespace(_bound=SimpleNamespace(invoke=lambda m, config=None: AIMessage(content="ok")),
                              llm=None, tools=[])
    with AR.engine_log(tmp_path / "S1.engine.log"):
        code_loop.OwnPeerSession._ask(session, SystemMessage(content="s"), [], {}, 1)
    assert not (tmp_path / "S1.failed_request.json").exists()


def test_each_line_of_the_stream_is_classified():
    assert RR.classify(": keep-alive")[0] == "comment"
    assert RR.classify('data: {"choices":[{"delta":{"reasoning_content":"hmm"}}]}') == ("reasoning", 3)
    assert RR.classify('data: {"choices":[{"delta":{"content":"hi"}}]}') == ("content", 2)
    assert RR.classify('data: {"choices":[{"delta":{"tool_calls":[{"index":0}]}}]}')[0] == "tool_call"
    assert RR.classify('data: {"error":{"message":"Upstream error"}}')[0] == "error"
    assert RR.classify("data: [DONE]")[0] == "done" and RR.classify("")[0] == "blank"


def test_a_replay_times_each_line_and_says_how_the_stream_ended(tmp_path, monkeypatch):
    monkeypatch.setattr(RR, "_endpoint", lambda base: ("https://lumen.example/v1", "lumen-secret-key"))
    ticks = iter([0, 1.0, 2.0, 300.0, 600.5, 600.6])
    sent = {}

    def lines(url, key, body, max_seconds):
        sent.update(url=url, body=body)
        yield ": keep-alive"
        yield 'data: {"choices":[{"delta":{"reasoning_content":"abcd"}}]}'
        yield ": keep-alive"
        yield 'data: {"error":{"message":"Upstream error. Please try again."}}'

    request = {"model": "deepseek-v4-flash", "messages": [{"role": "user", "content": "go"}],
               "tools": [{"type": "function", "function": {"name": "t"}}]}
    out = tmp_path / "A1.replay.jsonl"
    got = RR.replay(request, out=out, max_seconds=900, base_url=None, model=None, lines=lines,
                    clock=lambda: next(ticks))
    assert sent["url"] == "https://lumen.example/v1/chat/completions"
    assert sent["body"]["stream"] is True and sent["body"]["tools"] == request["tools"]
    assert got["ended"] == "error" and got["counts"] == {"comment": 2, "reasoning": 1, "error": 1}
    assert got["first_s"]["reasoning"] == 2.0 and got["reasoning_chars"] == 4
    assert got["error"]["message"].startswith("Upstream error") and got["last_line_s"] == 600.5
    assert len(out.read_text().splitlines()) == 4
    assert "lumen-secret-key" not in json.dumps(got) and "lumen-secret-key" not in out.read_text()


def test_a_replay_sends_the_saved_temperature_unless_told_otherwise(monkeypatch):
    """A1 hung at the engine's temperature 0 and answered at the provider's default (stage 285)."""
    monkeypatch.setattr(RR, "_endpoint", lambda base: ("https://lumen.example/v1", "k"))
    bodies = []

    def lines(url, key, body, max_seconds):
        bodies.append(body)
        yield "data: [DONE]"

    request = {"model": "m", "messages": [{"role": "user", "content": "go"}], "temperature": 0.0}
    got = [RR.replay(request, out=None, max_seconds=5, base_url=None, model=None, lines=lines, temperature=t)
           for t in (None, "0.7", RR.DEFAULT)]
    assert [b.get("temperature", "absent") for b in bodies] == [0.0, 0.7, "absent"]
    assert [g["temperature"] for g in got] == [0.0, 0.7, "default"]
    bodies.clear()
    RR.replay({"model": "m", "messages": []}, out=None, max_seconds=5, base_url=None, model=None, lines=lines)
    assert "temperature" not in bodies[0]          # an older saved request: none, as before
