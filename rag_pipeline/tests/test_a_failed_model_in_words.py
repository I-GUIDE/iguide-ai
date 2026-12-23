"""What the user reads when the model fails (stage 394): what happened, whether asking again helps, and what
the turn had done by then. Never the exception's own text, which holds whatever the service sent."""

from __future__ import annotations

import uuid

import httpx
import openai
import pytest

from agent_runtime import request_errors, single_loop, turn_log
from agent_runtime.llm_timeout import LLMCallTimeout
from agent_runtime.model_proxy import ModelProxyRefusal
from agent_runtime.supervisor import graph as g

INSIDE = "CUDA out of memory on node 7"


def _status(code: int, text: str = INSIDE) -> openai.APIStatusError:
    request = httpx.Request("POST", "http://model.example/v1/chat/completions")
    return openai.APIStatusError(f"Error code: {code} - {text}", response=httpx.Response(code, request=request),
                                 body={"error": {"message": text}})


FAILURES = {
    "a server error": (_status(500), "failed. Ask again in a few minutes", False),
    "a proxy's page": (_status(502, "<html><h1>Bad gateway</h1></html>"), "failed. Ask again in a few minutes", False),
    "too many requests": (_status(429), "too many requests right now", False),
    "a key that is not accepted": (_status(401), "asking again does not help", True),
    "an account without money": (_status(402), "asking again does not help", True),
    "a model that is gone": (_status(404), "not offered any more", True),
    "a request that is too long": (_status(400, "maximum context length is 65536 tokens"), "too long for the model",
                                   False),
    "a time-out": (LLMCallTimeout("Model call timed out after 240 s with no answer from x (10.0.0.7)"),
                   "did not answer in time", True),
    "a limit of the user's": (ModelProxyRefusal("You have used today's 3 credits."),
                              "You have used today's 3 credits.", True),
    "a fault of ours": (KeyError("/srv/agent/secret_path"), "Something went wrong inside the agent (KeyError)", False),
}


@pytest.mark.parametrize("name", list(FAILURES))
def test_a_failure_is_told_in_words(name):
    exc, words, lasting = FAILURES[name]
    said = request_errors.for_user(exc)
    assert words in said
    for inside in (INSIDE, "Error code", "<html>", "10.0.0.7", "secret_path"):
        assert inside not in said
    assert request_errors.lasting(exc) is lasting


def test_a_403_that_is_not_the_models_does_not_end_the_turn():
    """A tool's own HTTP error carries a status too, and the model can still answer."""
    exc = RuntimeError("forbidden")
    exc.status_code = 403
    assert not request_errors.lasting(exc)


def _turn(fail, *, tool=False, llm=None, query="Find datasets about flooding on I-GUIDE"):
    asked = []

    def model(prompt):
        asked.append(prompt)
        return llm(prompt) if llm else ""

    def analyze(_q, _evidence, _state):
        if tool:
            log = turn_log.active()
            for i, (name, content) in enumerate([("write_workspace_file", '{"ok": true, "path": "a.txt"}'),
                                                 ("read_workspace_file", '{"ok": false, "error": "no such file"}')]):
                where = dict(peer="analyze", run=turn_log.active_run(), name=name, args={"path": f"{i}.txt"},
                             call_id=f"c{i}")
                log.record_call(**where)
                log.record_result(**where, content=content)
        if isinstance(fail, BaseException):
            raise fail
        return {"summary": "", "tool_calls": [], "tool_results": []}

    def write(*_a, **_k):
        asked.append("the writer")
        if isinstance(fail, BaseException):
            raise fail
        return ""

    state = g.run_single_loop(query, analyze_fn=analyze, llm=model, synthesize_fn=write, do_rerank=False,
                              do_audit=False, unified_peer=True, decide_fn=single_loop.decide,
                              search_fn=single_loop._no_search, code_fn=single_loop._no_code,
                              thread_id=f"t-{uuid.uuid4()}")
    return state, asked


@pytest.mark.parametrize("asks", [dict(query="What is a choropleth map?"), dict(tool=True), {}])
def test_a_model_that_is_out_of_reach_is_not_asked_once_more(asks):
    """Neither for general knowledge nor to write from what the turn has."""
    state, asked = _turn(FAILURES["a time-out"][0], **asks)
    assert state["final_answer"].startswith("I could not answer this. The model did not answer in time.")
    assert asked == []
    assert "unanswered" not in state


@pytest.mark.parametrize("name", ["a server error", "a time-out"])
def test_the_answer_names_the_steps_that_were_done(name):
    state, _ = _turn(FAILURES[name][0], tool=True)
    answer = state["final_answer"]
    assert "ask me to go on" in answer and "- Writing 0.txt" in answer
    assert "1.txt" not in answer, "a step that failed was not done"
    assert "nothing on the topic" not in answer and INSIDE not in answer
    assert "failed during this turn" not in answer, "the answer says it already"
    assert state["distilled"]["answer"] == answer


def test_the_log_still_has_what_the_service_sent(caplog):
    state, _ = _turn(_status(500))
    assert INSIDE in state["peer_failures"][0]["error"] and INSIDE in caplog.text
    assert INSIDE not in state["final_answer"]


@pytest.mark.parametrize("tool", [False, True])
def test_an_empty_reply_is_not_an_empty_knowledge_base(tool):
    state, _ = _turn(None, tool=tool)
    answer = state["final_answer"]
    assert answer.startswith("I could not answer this. The model sent back an empty reply.")
    assert "no matching content" not in answer
    assert ("- Writing 0.txt" in answer) is tool


def test_what_the_page_shows_while_it_works_is_in_words_too(monkeypatch):
    seen = []
    monkeypatch.setattr(g, "emit_trace_event", lambda kind, payload=None, **_k: seen.append((kind, payload)))
    _turn(_status(500), tool=True)
    said = [p["message"] for _, p in seen if (p or {}).get("status") == "error"]
    assert len(said) == 2 and all("Ask again in a few minutes" in s and INSIDE not in s for s in said)
