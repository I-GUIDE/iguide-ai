"""A failed model request of the single loop, answered by a plugin (stage 142, the plan's mount
point 2).

Under test: with no plugin answering, a failure ends the run as before, after one request; a
``retry`` sends the same request again; a ``compact`` sends a smaller one, fitted to a budget
derived from the refusal; a compaction that cannot shrink the request, a time-out, and a session
that was not given the turn (the frozen peers, a subagent) each leave the failure standing; the
host caps the attempts; ``fail``, a raise, an answer that is not an action, a closed gate and a
plugin switched off each read as no recovery; the first answer in binding order wins. And the
recognition of a provider's "too long" in three providers' wording.
"""
from __future__ import annotations

import json
from typing import Any, List

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from langchain_core.tools import tool

from agent_runtime import code_loop, conversation_log as clog, plugin_prefs, plugins, request_errors, turn_log
from agent_runtime.code_loop import OwnPeerSession
from agent_runtime.executor_factory import payload_cost
from agent_runtime.llm_timeout import LLMCallTimeout
from agent_runtime.plugins import Plugin, PluginRegistry, TurnContext
from agent_runtime.plugins.manifest import BOTH

LUMEN = ("Error code: 400 - {'error': {'message': 'Input length (140018 tokens) exceeds the maximum "
         "allowed length (136737 tokens). Use a shorter input or enable --allow-auto-truncate.', "
         "'type': 'BadRequestError'}}")
ANVIL = "Error code: 400 - Input length (66,275) exceeds model's maximum context length (65,536)"
OPENAI = ("This model's maximum context length is 128000 tokens. However, your messages resulted "
          "in 130123 tokens. Please reduce the length of the messages.")


class ProviderError(Exception):
    def __init__(self, message: str, status: int = 400, code: str = None) -> None:
        super().__init__(message)
        self.status_code = status
        self.code = code


class Fake(GenericFakeChatModel):
    model_name: str = "deepseek-v4-flash"
    seen: List[List[Any]] = []
    failures: List[BaseException] = []

    def bind_tools(self, tools, **kwargs):  # noqa: ANN001, ANN003
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):  # noqa: ANN001
        Fake.seen.append(list(messages))
        if Fake.failures:
            raise Fake.failures.pop(0)
        return super()._generate(messages, stop=stop, run_manager=run_manager, **kwargs)


@tool
def read_report(name: str) -> str:
    """Reads a long report."""
    return json.dumps({"ok": True, "text": "lorem ipsum dolor sit amet " * 4000})


@pytest.fixture(autouse=True)
def _clean(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path))
    monkeypatch.setattr(request_errors, "RETRY_PAUSE_S", 0.0)
    Fake.seen, Fake.failures = [], []
    code_loop.THREADS.clear()
    code_loop.COMPACTIONS.clear()
    clog.forget_cache()
    yield
    code_loop.THREADS.clear()


def _use(monkeypatch, *plugin_list):
    reg = PluginRegistry(list(plugin_list))
    monkeypatch.setattr(plugins, "registry", lambda: reg)
    return reg


def _answering(action, *, pid="recover", order=1, seen=None, **kw):
    def hook(error, ctx):
        if seen is not None:
            seen.append((dict(error), ctx.handles.get("attempt")))
        return action
    return Plugin(id=pid, peers=BOTH, order=order, on_request_error=hook, **kw)


def _turn():
    return TurnContext(peer="analyze", thread_id="conv")


def _session(turn, script, thread="conv::single"):
    return OwnPeerSession(Fake(messages=iter(script)), [read_report], "SYSTEM", thread,
                          step_context=turn)


def _run(session, query="what does it say"):
    with turn_log.bind(turn_log.new_log(), "analyze", None):
        return session.run(query)


def _long_thread(turn):
    """A first turn that read a long report, so the thread has something older to drop."""
    first = _session(turn, [AIMessage(content="", tool_calls=[{"name": "read_report",
                                                                "args": {"name": "a"},
                                                                "id": "call_1", "type": "tool_call"}]),
                            AIMessage(content="It is long.")])
    _run(first, "read report a")
    Fake.seen = []


def test_with_no_plugin_answering_the_failure_ends_the_run_after_one_request(monkeypatch):
    _use(monkeypatch, Plugin(id="toolset", peers=BOTH, order=1, tools=lambda ctx: []))
    Fake.failures = [ProviderError(LUMEN)]
    with pytest.raises(ProviderError):
        _run(_session(_turn(), [AIMessage(content="never")]))
    assert len(Fake.seen) == 1


def test_retry_sends_the_same_request_again(monkeypatch):
    seen = []
    _use(monkeypatch, _answering("retry", seen=seen))
    Fake.failures = [ProviderError("Service Unavailable", status=503)]
    session = _session(_turn(), [AIMessage(content="the answer")])
    run = _run(session)
    assert run.answer == "the answer"
    assert len(Fake.seen) == 2 and Fake.seen[0] == Fake.seen[1]
    assert seen == [({"type": "ProviderError", "status": 503, "code": None,
                      "message": "Service Unavailable"}, 0)]
    assert session.recoveries == 1 and session.budget_cap is None


def test_compact_sends_a_smaller_request_fitted_to_the_refusal(monkeypatch):
    _use(monkeypatch, _answering("compact"))
    turn = _turn()
    _long_thread(turn)
    Fake.failures = [ProviderError(LUMEN)]
    session = _session(turn, [AIMessage(content="the answer")])
    run = _run(session)
    assert run.answer == "the answer"
    first, second = Fake.seen
    sent = payload_cost(first[1:])
    assert session.budget_cap == int(sent * (136737 / 140018) * request_errors.COMPACT_MARGIN)
    assert payload_cost(second[1:]) < payload_cost(first[1:])
    assert payload_cost(second[1:]) <= session.budget_cap
    # The question being answered is still the last thing sent.
    assert second[-1].content == "what does it say"


def test_a_compaction_that_cannot_shrink_the_request_leaves_the_failure(monkeypatch):
    _use(monkeypatch, _answering("compact"))
    monkeypatch.setenv("AGENT_CONTEXT_BUDGET_TOKENS", "-1")     # the operator disabled fitting
    turn = _turn()
    _long_thread(turn)
    Fake.failures = [ProviderError(LUMEN)]
    with pytest.raises(ProviderError):
        _run(_session(turn, [AIMessage(content="never")]))
    assert len(Fake.seen) == 1


def test_the_host_caps_the_attempts(monkeypatch):
    seen = []
    _use(monkeypatch, _answering("retry", seen=seen))
    Fake.failures = [ProviderError("Bad Gateway", status=502) for _ in range(5)]
    with pytest.raises(ProviderError):
        _run(_session(_turn(), [AIMessage(content="never")]))
    assert len(Fake.seen) == 1 + request_errors.MAX_RECOVERIES
    assert [attempt for _, attempt in seen] == list(range(request_errors.MAX_RECOVERIES))


def test_a_time_out_is_never_asked_about(monkeypatch):
    seen = []
    _use(monkeypatch, _answering("retry", seen=seen))
    Fake.failures = [LLMCallTimeout("no answer within 240 s", seconds=240)]
    with pytest.raises(LLMCallTimeout):
        _run(_session(_turn(), [AIMessage(content="never")]))
    assert seen == [] and len(Fake.seen) == 1


def test_a_session_not_given_the_turn_does_not_ask(monkeypatch):
    seen = []
    _use(monkeypatch, _answering("retry", seen=seen))
    Fake.failures = [ProviderError("Bad Gateway", status=502)]
    with pytest.raises(ProviderError):
        _run(_session(None, [AIMessage(content="never")]))
    assert seen == []


@pytest.mark.parametrize("make", [
    lambda: _answering("fail"),
    lambda: _answering("switch models"),
    lambda: Plugin(id="recover", peers=BOTH, order=1,
                   on_request_error=lambda error, ctx: 1 / 0),
    lambda: _answering("retry", when=lambda ctx: False),
], ids=["fail", "not-an-action", "raises", "gate-closed"])
def test_answers_that_are_no_recovery(monkeypatch, make):
    _use(monkeypatch, make())
    Fake.failures = [ProviderError("Bad Gateway", status=502)]
    with pytest.raises(ProviderError):
        _run(_session(_turn(), [AIMessage(content="never")]))
    assert len(Fake.seen) == 1


def test_a_plugin_the_caller_switched_off_is_not_asked(monkeypatch):
    seen = []
    _use(monkeypatch, _answering("retry", seen=seen))
    monkeypatch.setattr(plugin_prefs, "off_for_turn", lambda: frozenset({"recover"}))
    Fake.failures = [ProviderError("Bad Gateway", status=502)]
    with pytest.raises(ProviderError):
        _run(_session(_turn(), [AIMessage(content="never")]))
    assert seen == []


def test_the_first_answer_in_binding_order_wins(monkeypatch):
    later = []
    _use(monkeypatch, _answering("retry", pid="late", order=5, seen=later),
         _answering(None, pid="quiet", order=1),
         _answering("fail", pid="first", order=3))
    Fake.failures = [ProviderError("Bad Gateway", status=502)]
    with pytest.raises(ProviderError):
        _run(_session(_turn(), [AIMessage(content="never")]))
    assert later == []


@pytest.mark.parametrize("message,status,code,lengths", [
    (LUMEN, 400, None, (140018, 136737)),
    (ANVIL, 400, None, (66275, 65536)),
    (OPENAI, 400, "context_length_exceeded", (130123, 128000)),
    ("Request too large", 400, "context_length_exceeded", None),
])
def test_a_providers_too_long_is_recognised(message, status, code, lengths):
    error = request_errors.describe(ProviderError(message, status, code))
    assert request_errors.is_context_overflow(error)
    assert request_errors.reported_lengths(error) == lengths


@pytest.mark.parametrize("message,status", [
    ("Invalid tool call: missing argument 'name'", 400),
    ("Rate limit reached", 429),
    ("maximum context length exceeded upstream", 500),
])
def test_other_failures_are_not_read_as_too_long(message, status):
    assert not request_errors.is_context_overflow(request_errors.describe(ProviderError(message, status)))


def test_without_lengths_the_budget_is_a_share_of_what_was_sent():
    error = request_errors.describe(ProviderError("prompt is too long", 400))
    assert request_errors.compacted_budget(error, 10_000) == int(10_000 * request_errors.COMPACT_BLIND)
