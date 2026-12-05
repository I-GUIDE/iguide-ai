"""The code peer's own tool-calling loop (stage 94), beside the create_agent graph it replaces.

Two kinds of test. The loop's own rules: an explicit step limit that ends with a message, the
progress rule and the repeat memo read from the turn log, Stop between steps, the brief in the
system message, the budget trim, a bounded thread history, and tool failures worded as the graph
words them. And parity: the same scripted model and the same tools, run once through the real
``create_agent`` graph with the real middleware and once through the loop, produce the same flat
``tool_calls`` / ``tool_results`` / ``answer`` the code node returns.
"""

from __future__ import annotations

import json
import threading
import time
from typing import Any, Dict, List

import pytest
from langchain.agents import create_agent
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import StructuredTool, tool
from langgraph.checkpoint.memory import InMemorySaver

from agent_runtime import code_loop, executor_factory as ef, streaming_trace as st, turn_control, turn_log
from agent_runtime.code_loop import OwnPeerSession, ThreadStore
from agent_runtime.tool_args import accept_null_defaults


class ToolAwareFake(GenericFakeChatModel):
    model_name: str = "deepseek-v4-flash"

    def bind_tools(self, tools, **kwargs):  # noqa: ANN001, ANN003
        return self


class RecordingFake(ToolAwareFake):
    """Keeps every request, to see what the model was given."""

    seen: List[List[Any]] = []

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):  # noqa: ANN001
        RecordingFake.seen.append(list(messages))
        return super()._generate(messages, stop=stop, run_manager=run_manager, **kwargs)


CALLS = {"geocode": 0, "boom": 0}


@tool
def geocode(places: list) -> str:
    """Geocode places."""
    CALLS["geocode"] += 1
    return json.dumps({"ok": True, "results": [{"place": places[0], "lat": 41.8, "lon": -87.7}]})


@tool
def boom(what: str) -> str:
    """Always fails."""
    CALLS["boom"] += 1
    raise RuntimeError(f"no {what}")


def _boundary(area: str, level: str = "county") -> str:
    """A boundary, with an optional level."""
    return f"{area}/{level}"


boundary = StructuredTool.from_function(func=accept_null_defaults(_boundary), name="boundary",
                                        description="A boundary.")

TOOLS = [geocode, boom, boundary]


@pytest.fixture(autouse=True)
def _reset():
    CALLS.update(geocode=0, boom=0)
    RecordingFake.seen = []
    code_loop.THREADS.clear()
    code_loop.SPILLS.clear()
    yield
    code_loop.THREADS.clear()
    code_loop.SPILLS.clear()


def _call(name: str, args: Dict[str, Any], i: int) -> Dict[str, Any]:
    return {"name": name, "args": args, "id": f"call_{i}", "type": "tool_call"}


def _session(replies, *, thread="t1", cls=ToolAwareFake, tools=TOOLS, prompt="test") -> OwnPeerSession:
    return OwnPeerSession(cls(messages=iter(replies)), tools, prompt, thread)


def _in_turn(fn, *, brief=None):
    log = turn_log.new_log()
    with turn_log.bind(log, "code", brief) as b:
        return fn(), log, b.run


# ------------------------------------------------------------------ the flat shape, and parity

def test_a_tool_call_its_result_and_the_answer_have_the_flat_shape():
    replies = [AIMessage(content="", tool_calls=[_call("geocode", {"places": ["Urbana"]}, 1)]),
               AIMessage(content="Urbana is at 41.8, -87.7.")]
    run, _, _ = _in_turn(lambda: _session(replies).run("where is Urbana"))
    assert run.answer == "Urbana is at 41.8, -87.7."
    assert run.artifacts["tool_calls"] == [{"name": "geocode", "args": {"places": ["Urbana"]},
                                            "id": "call_1"}]
    [res] = run.artifacts["tool_results"]
    assert (res["name"], res["tool_call_id"]) == ("geocode", "call_1")
    assert json.loads(res["content"])["ok"] is True
    assert isinstance(run.resp, dict) and len(run.resp["messages"]) == 4
    assert CALLS["geocode"] == 1


def test_the_graph_and_the_loop_return_the_same_record_for_the_same_script():
    replies = [AIMessage(content="plan", tool_calls=[_call("geocode", {"places": ["Urbana"]}, 1),
                                                     _call("boundary", {"area": "Champaign"}, 2)]),
               AIMessage(content="", tool_calls=[_call("geocode", {"places": ["Urbana"]}, 3)]),
               AIMessage(content="done")]

    def graph_run():
        agent = create_agent(model=ToolAwareFake(messages=iter(replies)), tools=TOOLS,
                             system_prompt="test", middleware=ef._default_middleware(),
                             checkpointer=InMemorySaver())
        session = ef.open_peer_session(agent, {"configurable": {"thread_id": "g"}})
        return session.run("q"), session

    def loop_run():
        session = _session(replies, thread="l")
        return session.run("q"), session

    (g_run, g_sess), _, _ = _in_turn(graph_run)
    CALLS.update(geocode=0)
    (l_run, l_sess), _, _ = _in_turn(loop_run)
    assert l_run.answer == g_run.answer == "done"
    assert l_run.artifacts["tool_calls"] == g_run.artifacts["tool_calls"]
    strip = lambda rows: [(r["name"], r["tool_call_id"], r["content"]) for r in rows]  # noqa: E731
    assert strip(l_run.artifacts["tool_results"]) == strip(g_run.artifacts["tool_results"])
    assert l_sess.turn_artifacts == g_sess.turn_artifacts
    # The third call repeats the first: answered from the turn log under both loops.
    assert "Same call, same arguments as call_1" in l_run.artifacts["tool_results"][2]["content"]
    assert CALLS["geocode"] == 1


# ------------------------------------------------------------------ the loop's own rules

def test_the_step_limit_ends_the_run_with_a_message_and_keeps_its_results(monkeypatch):
    monkeypatch.setenv(code_loop.MAX_STEPS_ENV, "3")
    replies = [AIMessage(content="", tool_calls=[_call("geocode", {"places": [f"P{i}"]}, i)])
               for i in range(1, 10)]
    run, log, _ = _in_turn(lambda: _session(replies).run("q"))
    assert run.answer == code_loop.step_limit_text(3)
    assert [c["args"]["places"] for c in run.artifacts["tool_calls"]] == [["P1"], ["P2"], ["P3"]]
    assert len(run.artifacts["tool_results"]) == 3 and CALLS["geocode"] == 3
    assert len(log.results()) == 3, "every result the run made is in the turn's record"


def test_the_progress_rule_ends_a_run_that_repeats_itself():
    replies = [AIMessage(content="", tool_calls=[_call("geocode", {"places": ["Urbana"]}, i)])
               for i in range(1, 10)]
    run, _, _ = _in_turn(lambda: _session(replies).run("q"))
    assert run.answer == ef.progress_stop_text()
    # Step 1 ran; steps 2 and 3 were answered from the log and added nothing; no step 4.
    assert CALLS["geocode"] == 1
    results = run.artifacts["tool_results"]
    assert len(results) == 3
    assert all("Same call, same arguments as call_1" in r["content"] for r in results[1:])
    repeat = [m for m in run.resp["messages"] if isinstance(m, ToolMessage)][1]
    assert repeat.additional_kwargs.get("repeat_of") == "call_1"


def test_an_unknown_tool_and_a_tool_exception_read_as_under_the_graph():
    replies = [AIMessage(content="", tool_calls=[_call("nope", {}, 1), _call("boom", {"what": "x"}, 2)]),
               AIMessage(content="gave up")]
    run, log, _ = _in_turn(lambda: _session(replies).run("q"))
    unknown, failed = run.artifacts["tool_results"]
    assert unknown["content"] == "Error: nope is not a valid tool, try one of [geocode, boom, boundary]."
    assert failed["content"] == "Error: RuntimeError('no x')\n Please fix your mistakes."
    messages = [m for m in run.resp["messages"] if isinstance(m, ToolMessage)]
    assert [m.status for m in messages] == ["error", "error"]
    assert [r.get("ok") for r in log.results()] == [False], "the exception is in the turn's record"


def test_an_unparseable_tool_call_is_answered_with_its_error():
    bad = {"name": "geocode", "args": "{not json", "id": "call_1", "error": "Expecting value"}
    replies = [AIMessage(content="", invalid_tool_calls=[bad]), AIMessage(content="fixed")]
    run, _, _ = _in_turn(lambda: _session(replies).run("q"))
    assert run.answer == "fixed"
    [msg] = [m for m in run.resp["messages"] if isinstance(m, ToolMessage)]
    assert msg.tool_call_id == "call_1" and msg.status == "error"
    assert msg.content == "Error: Expecting value\n Please fix your mistakes."


def test_null_for_an_optional_argument_means_the_default():
    replies = [AIMessage(content="", tool_calls=[_call("boundary", {"area": "Champaign", "level": None}, 1)]),
               AIMessage(content="ok")]
    run, _, _ = _in_turn(lambda: _session(replies).run("q"))
    assert run.artifacts["tool_results"][0]["content"] == "Champaign/county"


def test_stop_between_steps_raises_turn_cancelled_and_keeps_what_ran():
    replies = [AIMessage(content="", tool_calls=[_call("geocode", {"places": ["A"]}, 1)]),
               AIMessage(content="", tool_calls=[_call("geocode", {"places": ["B"]}, 2)]),
               AIMessage(content="never")]
    handle = turn_control.begin(owner=None)
    outcome: Dict[str, Any] = {}

    count = {"calls": 0}

    class StoppingFake(ToolAwareFake):
        def _generate(self, messages, stop=None, run_manager=None, **kwargs):  # noqa: ANN001
            out = super()._generate(messages, stop=stop, run_manager=run_manager, **kwargs)
            count["calls"] += 1
            if count["calls"] == 2:
                turn_control.request_cancel(handle.id, None)   # Stop pressed during step 2
            return out

    def run() -> None:
        with turn_control.bound(handle):
            try:
                _in_turn(lambda: _session(replies, cls=StoppingFake).run("q"))
            except BaseException as exc:  # noqa: BLE001
                outcome["exc"] = exc

    worker = threading.Thread(target=run)
    worker.start()
    worker.join(5)
    turn_control.end(handle)
    assert isinstance(outcome.get("exc"), turn_control.TurnCancelled)
    assert CALLS["geocode"] == 1, "the first call ran; the second's tool call never started"
    history = code_loop.THREADS.get("t1")
    assert [type(m).__name__ for m in history] == ["HumanMessage", "AIMessage", "ToolMessage",
                                                   "AIMessage"]


def test_the_brief_is_in_the_system_message_on_every_call():
    replies = [AIMessage(content="", tool_calls=[_call("geocode", {"places": ["A"]}, 1)]),
               AIMessage(content="done")]
    _in_turn(lambda: _session(replies, cls=RecordingFake, prompt="PROMPT").run("q"),
             brief="Task (the user's request, verbatim): where is A")
    assert len(RecordingFake.seen) == 2
    for request in RecordingFake.seen:
        system = request[0]
        assert isinstance(system, SystemMessage)
        assert system.content.startswith("PROMPT" + ef._BRIEF_HEADER)
        assert "where is A" in system.content
        assert sum(isinstance(m, SystemMessage) for m in request) == 1


def test_the_history_persists_across_runs_on_the_thread_and_is_bounded():
    first = [AIMessage(content="", tool_calls=[_call("geocode", {"places": ["A"]}, 1)]),
             AIMessage(content="first")]
    _in_turn(lambda: _session(first, thread="k").run("one"))
    second = [AIMessage(content="second")]
    run, _, _ = _in_turn(lambda: _session(second, thread="k", cls=RecordingFake).run("two"))
    # The second run was shown the first run's messages, and reports only its own.
    assert [type(m).__name__ for m in RecordingFake.seen[0]] == [
        "SystemMessage", "HumanMessage", "AIMessage", "ToolMessage", "AIMessage", "HumanMessage"]
    assert run.artifacts["tool_calls"] == [] and run.answer == "second"
    assert len(run.resp["messages"]) == 6, "resp is the whole thread, as the graph's was"

    store = ThreadStore(max_threads=2)
    for key in ("a", "b", "c"):
        store.put(key, [HumanMessage(content=key)])
    assert store.get("a") == [] and store.get("c")[0].content == "c"


def test_a_run_with_no_thread_key_keeps_nothing():
    replies = [AIMessage(content="x")]
    run, _, _ = _in_turn(lambda: _session(replies, thread=None).run("q"))
    assert run.answer == "x"
    assert code_loop.THREADS.get("t1") == []


def test_the_history_sent_is_trimmed_to_the_budget_but_the_stored_history_is_not(monkeypatch):
    monkeypatch.setattr(ef, "_derive_budget", lambda request: 60)
    long = [AIMessage(content="", tool_calls=[_call("geocode", {"places": [f"P{i}" * 40]}, i)])
            for i in range(1, 5)] + [AIMessage(content="done")]
    run, _, _ = _in_turn(lambda: _session(long, cls=RecordingFake).run("q"))
    assert run.answer == "done"
    sent = RecordingFake.seen[-1]
    assert len(sent) < 10, "the last request was trimmed"
    assert isinstance(sent[-1], (HumanMessage, ToolMessage))
    assert len(code_loop.THREADS.get("t1")) == 10, "the thread keeps every message"


def test_trace_events_and_cost_are_recorded_through_the_same_callbacks():
    replies = [AIMessage(content="", tool_calls=[_call("geocode", {"places": ["A"]}, 1)]),
               AIMessage(content="done")]
    events: List[Dict[str, Any]] = []
    with st.trace_context(lambda e: events.append(e), agent_dev=True):
        handler = st._USAGE_HANDLER.get()
        _in_turn(lambda: _session(replies).run("q"))
    kinds = [e["event"] for e in events]
    assert kinds.count("llm_start") == 2
    assert "tool_call" in kinds and "tool_result" in kinds
    assert kinds.count("llm_usage") == 2
    assert len(handler.calls) == 2, "the configure-hook cost handler saw both model calls"


def test_the_toolset_catalog_and_per_call_instrumentation_are_logged(monkeypatch, caplog):
    """The harness reads `turn_instrumentation_toolset` with peer == "code" to check the code
    peer's toolset; the own loop logs it under the same thread key the graph would."""
    import logging

    monkeypatch.delenv(ef.INSTRUMENTATION_ENV, raising=False)
    ef._TOOLSET_LOGGED.clear()
    replies = [AIMessage(content="", tool_calls=[_call("geocode", {"places": ["A"]}, 1)]),
               AIMessage(content="done")]
    with caplog.at_level(logging.INFO, logger="agent_runtime.executor_factory"):
        _in_turn(lambda: _session(replies, thread="sess-9::code").run("q"))
    catalog = [json.loads(r.message.split(" ", 1)[1]) for r in caplog.records
               if r.message.startswith("turn_instrumentation_toolset ")]
    assert len(catalog) == 1 and catalog[0]["peer"] == "code"
    assert set(catalog[0]["per_tool"]) == {"geocode", "boom", "boundary"}
    calls = [json.loads(r.message.split(" ", 1)[1]) for r in caplog.records
             if r.message.startswith("turn_instrumentation ")]
    assert [c["peer"] for c in calls] == ["code", "code"]
    assert calls[0]["session"] == "sess-9" and calls[0]["tools_called"] == ["geocode"]
    assert calls[1]["tools_called"] == [] and calls[1]["messages"] == 3  # human, ai, tool


# ------------------------------------------------------------------ the switch

def test_the_flag_defaults_to_langchain(monkeypatch):
    monkeypatch.delenv(code_loop.LOOP_ENV, raising=False)
    assert code_loop.loop_choice() == "langchain" and not code_loop.selected()
    monkeypatch.setenv(code_loop.LOOP_ENV, "own")
    assert code_loop.selected()
    monkeypatch.setenv(code_loop.LOOP_ENV, "graph")
    assert not code_loop.selected()
    monkeypatch.setenv(code_loop.MAX_STEPS_ENV, "x")
    assert code_loop.max_steps() == code_loop.DEFAULT_MAX_STEPS


class _GraphBuilt(Exception):
    pass


def _run_code_peer(monkeypatch, llm):
    import langchain.agents

    import agent_runtime.supervisor.graph as graph

    def stop(**kwargs):
        raise _GraphBuilt()

    monkeypatch.setattr(langchain.agents, "create_agent", stop)
    monkeypatch.setenv("AGENT_SKILLS_ENABLED", "0")
    fn = graph.default_code_fn(llm=llm, code_exec=False, input_file_ids=None)
    log = turn_log.new_log()
    with turn_log.bind(log, "code", "Task: q"):
        return fn("q", [], {"thread_id": "sess-1"})


def test_default_code_fn_builds_the_graph_by_default_and_the_loop_when_selected(monkeypatch):
    monkeypatch.delenv(code_loop.LOOP_ENV, raising=False)
    with pytest.raises(_GraphBuilt):
        _run_code_peer(monkeypatch, ToolAwareFake(messages=iter([AIMessage(content="hi")])))

    monkeypatch.setenv(code_loop.LOOP_ENV, "own")
    result = _run_code_peer(monkeypatch, RecordingFake(messages=iter([AIMessage(content="hi")])))
    assert result["answer"] == "hi"
    assert result["tool_calls"] == [] and result["tool_results"] == []
    system = RecordingFake.seen[0][0]
    assert "Task: q" in system.content, "the brief reached the system message"
    history = code_loop.THREADS.get(ef.child_thread_id("sess-1", "code"))
    assert [type(m).__name__ for m in history] == ["HumanMessage", "AIMessage"]


def test_open_session_prepares_the_tools_the_graph_would_bind(monkeypatch):
    seen: Dict[str, Any] = {}

    def prepare(tools, **kwargs):
        seen["tools"] = list(tools)
        seen["kwargs"] = kwargs
        return [geocode]

    session = code_loop.open_session(llm=ToolAwareFake(messages=iter([])), tools=TOOLS,
                                     system_prompt_override="P", thread_key="k",
                                     skill_roots=["/nowhere"], prepare=prepare)
    assert seen["tools"] == TOOLS and seen["kwargs"] == {"skill_roots": ["/nowhere"]}
    assert [t.name for t in session.tools] == ["geocode"]
    assert session.system_prompt == "P"


# ------------------------------------------------------------------ check 3: a runaway code peer
#
# Four of the seven step-limit overruns in the harness archive (683 turns, 2026-11-17) were the
# code peer (T06 once, T08L three times). This drives a code peer that never stops calling tools
# through the REAL path the code node takes: default_code_fn, whichever loop it builds, and the
# supervisor's _run_peer, with only the tool list replaced. Every call returns something new, so
# the progress rule does not end the run first: only the step limit can.

def _runaway(monkeypatch, loop: str):
    import agent_runtime.supervisor.graph as graph

    counter = {"n": 0}

    @tool
    def measure(i: int) -> str:
        """Measure something new."""
        counter["n"] += 1
        return json.dumps({"ok": True, "value": i * 7, "n": counter["n"]})

    replies = [AIMessage(content="", tool_calls=[_call("measure", {"i": i}, i)])
               for i in range(1, 200)]
    monkeypatch.setenv(code_loop.LOOP_ENV, loop)
    monkeypatch.setenv("AGENT_RECURSION_LIMIT", "25")       # the graph's floor
    monkeypatch.setenv(code_loop.MAX_STEPS_ENV, "12")       # the same model calls, roughly
    monkeypatch.setenv("AGENT_SKILLS_ENABLED", "0")
    monkeypatch.setattr(ef, "prepare_peer_tools", lambda tools, **kw: [measure])
    fn = graph.default_code_fn(llm=ToolAwareFake(messages=iter(replies)), code_exec=False,
                               input_file_ids=None)
    state = {"thread_id": f"runaway-{loop}", "query": "q"}
    log = turn_log.new_log()
    with turn_log.bind(log, "code", "Task: q"):
        result, failure = graph._run_peer("code", lambda: fn("q", [], state), state)
    return result, failure, counter["n"], log


def test_a_runaway_code_peer_is_a_failure_under_the_graph(monkeypatch):
    result, failure, calls, log = _runaway(monkeypatch, "langchain")
    assert result is None
    assert "recursion limit" in failure["error"].lower()
    assert calls >= 10
    # What survives is the turn log's record, not the peer's result (stage 42).
    assert len(log.results("code")) == calls


def test_a_runaway_code_peer_is_an_answer_under_the_own_loop(monkeypatch):
    result, failure, calls, log = _runaway(monkeypatch, "own")
    assert failure is None
    assert result["answer"] == code_loop.step_limit_text(12)
    assert calls == 12
    assert len(result["tool_calls"]) == 12 and len(result["tool_results"]) == 12
    assert len(log.results("code")) == 12


# ------------------------------------------------------------------ the wire: identical requests

def test_both_loops_send_byte_identical_requests_for_the_same_conversation():
    """The comparison and record-and-replay both assume the model is sent the same bytes under
    either loop. Found by this test's first version: create_agent names every stored reply
    "code_agent" and that name is sent; the loop sent none."""
    import threading as _threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from agent_runtime.model_client_langchain import OwnChatModel

    script = [
        {"content": "Looking it up.", "tool_calls": [{"id": "call_1", "type": "function", "function": {
            "name": "geocode", "arguments": '{"places": ["Urbana"]}'}}]},
        {"content": None, "tool_calls": [{"id": "call_2", "type": "function", "function": {
            "name": "geocode", "arguments": '{"places": ["Champaign"]}'}}]},
        {"content": "Done."},
    ]
    bodies: Dict[str, List[Any]] = {"graph": [], "own": []}
    state = {"arm": "graph", "i": 0}

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):  # noqa: ANN002
            pass

        def do_POST(self):  # noqa: N802
            bodies[state["arm"]].append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            msg = {**script[state["i"] % len(script)], "role": "assistant"}
            state["i"] += 1
            out = json.dumps({"id": "x", "object": "chat.completion", "model": "deepseek-v4-flash",
                              "choices": [{"index": 0, "message": msg, "finish_reason": "stop"}],
                              "usage": {"prompt_tokens": 10, "completion_tokens": 2,
                                        "total_tokens": 12}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    _threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}/v1"

    def model():
        return OwnChatModel(model="deepseek-v4-flash", api_key="k", base_url=base,
                            temperature=0.0, max_retries=0)

    try:
        state.update(arm="graph", i=0)
        agent = create_agent(model=model(), tools=[geocode], system_prompt="PROMPT",
                             middleware=ef._default_middleware(), checkpointer=InMemorySaver(),
                             name="code_agent")
        _in_turn(lambda: ef.open_peer_session(
            agent, {"configurable": {"thread_id": "g::code"}}).run("where is Urbana"))
        state.update(arm="own", i=0)
        _in_turn(lambda: OwnPeerSession(model(), [geocode], "PROMPT", "o::code").run("where is Urbana"))
    finally:
        server.shutdown()
    assert len(bodies["graph"]) == len(bodies["own"]) == 3
    for g, o in zip(bodies["graph"], bodies["own"]):
        assert json.dumps(g, sort_keys=True) == json.dumps(o, sort_keys=True)


# ------------------------------------------------------------------ the checks, where the model ends
# Stage 98. The supervisor's deterministic checks (supervisor.graph) run when a reply carries no
# tool call; a failure appends the supervisor's own observation and the SAME run continues, once
# per check, instead of the whole peer being re-run from outside.

from agent_runtime.supervisor import graph as sg  # noqa: E402

EXEC_RUNS = {"n": 0}
LAYER_DESCRIPTOR = {"url": "/agent/files/file_a1/download", "label": "Schools",
                    "render": "points", "count": 3}


def _execute_code(code: str) -> str:
    """Run Python in the sandbox."""
    EXEC_RUNS["n"] += 1
    return json.dumps({"ok": True, "exit_code": 0, "stdout": "42\n"})


def _add_map_layer(file_id: str) -> str:
    """Put a geodata file on the map."""
    return json.dumps({"ok": True, "map_layer": LAYER_DESCRIPTOR})


def _embed_region(model: str = "gse") -> str:
    """Embed a region."""
    return json.dumps({"ok": True, "model": model, "file_id": "file_e1"})


execute_code = StructuredTool.from_function(func=_execute_code, name="execute_code",
                                            description="Run Python.")
add_map_layer = StructuredTool.from_function(func=_add_map_layer, name="add_map_layer",
                                             description="Add a layer.")
embed_region = StructuredTool.from_function(func=accept_null_defaults(_embed_region),
                                            name="embed_region", description="Embed.")
CHECK_TOOLS = [execute_code, add_map_layer, embed_region, geocode]

UNRUN = "Here is the code:\n```python\nprint(6 * 7)\n```\nIt prints 42."


@pytest.fixture
def events(monkeypatch):
    seen: List[Any] = []
    monkeypatch.setattr(st, "emit_trace_event",
                        lambda name, data=None, **kw: seen.append((name, data or {})))
    EXEC_RUNS["n"] = 0
    return seen


def _humans(run) -> List[str]:
    return [m.content for m in run.resp["messages"] if isinstance(m, HumanMessage)]


def test_an_unrun_code_answer_continues_the_run_once_then_finishes(events):
    replies = [AIMessage(content=UNRUN),
               AIMessage(content="", tool_calls=[_call("execute_code", {"code": "print(6*7)"}, 1)]),
               AIMessage(content="It ran and printed 42.")]
    session = _session(replies, tools=CHECK_TOOLS)
    run, _, _ = _in_turn(lambda: session.run("compute 6*7"))
    assert run.answer == "It ran and printed 42."
    assert EXEC_RUNS["n"] == 1 and session.steps == 3
    # The supervisor's own observation, as the next message of the same run.
    assert _humans(run) == ["compute 6*7", sg._CODE_NOT_RUN_OBSERVATION]
    assert [n for n, _ in events] == ["code_not_executed"]
    assert events[0][1]["in_loop"] is True
    assert session.checks_handled == {code_loop.CHECK_CODE_NOT_RUN}


def test_the_code_check_continues_a_run_only_once(events):
    """A model that ships unrun code again after the observation is not challenged a second
    time in the loop: the run ends, and what it is is left to the answer and the audit."""
    replies = [AIMessage(content=UNRUN), AIMessage(content=UNRUN), AIMessage(content="never")]
    session = _session(replies, tools=CHECK_TOOLS)
    run, _, _ = _in_turn(lambda: session.run("compute 6*7"))
    assert run.answer == UNRUN and session.steps == 2
    assert [n for n, _ in events] == ["code_not_executed"]


def test_a_false_map_claim_continues_the_run_once_then_finishes(events):
    replies = [AIMessage(content="The schools are now on the map as a points layer."),
               AIMessage(content="", tool_calls=[_call("add_map_layer", {"file_id": "file_a1"}, 1)]),
               AIMessage(content="The 3 schools are on the map.")]
    session = _session(replies, tools=CHECK_TOOLS)
    run, _, _ = _in_turn(lambda: session.run("find the schools"))
    assert run.answer == "The 3 schools are on the map."
    assert session.steps == 3
    assert _humans(run) == ["find the schools", sg._MAP_NOT_DELIVERED_OBSERVATION]
    # The retry's add_map_layer then delivers its layer, which the map plugin sends (stage 138).
    assert [n for n, _ in events] == ["map_layer_not_delivered", "map_layer"]
    assert session.checks_handled == {code_loop.CHECK_MAP_CLAIM}


def test_a_map_claim_is_left_alone_when_a_layer_was_delivered_or_is_already_on_screen(events):
    delivered = [AIMessage(content="", tool_calls=[_call("add_map_layer", {"file_id": "file_a1"}, 1)]),
                 AIMessage(content="The schools are on the map.")]
    run, _, _ = _in_turn(lambda: _session(delivered, tools=CHECK_TOOLS).run("q"))
    assert run.answer == "The schools are on the map."
    earlier = OwnPeerSession(ToolAwareFake(messages=iter([AIMessage(content="It is on the map.")])),
                             CHECK_TOOLS, "test", "t2", map_on_screen=True)
    run, _, _ = _in_turn(lambda: earlier.run("make it red"))
    assert run.answer == "It is on the map."
    # No check fired in either run. The one event is the first run's layer being delivered.
    assert [n for n, _ in events] == ["map_layer"]


def test_a_map_claim_is_left_alone_for_a_chat_only_client_or_without_a_layer_tool(events, monkeypatch):
    claim = "The schools are on the map."
    run, _, _ = _in_turn(lambda: _session([AIMessage(content=claim)], tools=[execute_code]).run("q"))
    assert run.answer == claim
    from agent_runtime import client_profile

    monkeypatch.setattr(client_profile, "chat_only", lambda: True)
    run, _, _ = _in_turn(lambda: _session([AIMessage(content=claim)], tools=CHECK_TOOLS,
                                          thread="t3").run("q"))
    assert run.answer == claim
    assert events == []


def test_a_named_model_that_did_not_run_continues_the_run_once(events, monkeypatch):
    monkeypatch.setattr(sg, "_EMBED_MODELS_CACHE", frozenset({"gse", "clay", "prithvi"}))
    replies = [AIMessage(content="", tool_calls=[_call("embed_region", {}, 1)]),
               AIMessage(content="Here is the embedding."),
               AIMessage(content="", tool_calls=[_call("embed_region", {"model": "clay"}, 2)]),
               AIMessage(content="Here is the clay embedding.")]
    session = OwnPeerSession(ToolAwareFake(messages=iter(replies)), CHECK_TOOLS, "test", "t4",
                             task="the clay embedding of Urbana")
    run, _, _ = _in_turn(lambda: session.run("the clay embedding of Urbana\n\nEvidence: ..."))
    assert run.answer == "Here is the clay embedding."
    assert _humans(run)[1] == sg._MODEL_MISMATCH_OBSERVATION.format(wanted="clay", used="gse")
    assert [n for n, _ in events] == ["embedding_model_mismatch"]


def test_a_check_needs_a_step_left_and_can_be_turned_off(events, monkeypatch):
    monkeypatch.setenv(code_loop.MAX_STEPS_ENV, "1")
    session = _session([AIMessage(content=UNRUN)], tools=CHECK_TOOLS)
    run, _, _ = _in_turn(lambda: session.run("q"))
    assert run.answer == UNRUN and session.checks_handled == set()
    monkeypatch.delenv(code_loop.MAX_STEPS_ENV)
    monkeypatch.setenv(code_loop.CHECKS_ENV, "0")
    session = _session([AIMessage(content=UNRUN)], tools=CHECK_TOOLS, thread="t5")
    run, _, _ = _in_turn(lambda: session.run("q"))
    assert run.answer == UNRUN and events == []


def test_the_outside_code_check_does_not_challenge_what_the_loop_handled(events):
    """The supervisor's check still guards a run the loop could not fix (here the model ships
    unrun code twice), but it does not re-run the peer for the same failure a second time."""
    replies = [AIMessage(content=UNRUN), AIMessage(content=UNRUN)]
    session = _session(replies, tools=CHECK_TOOLS)
    run, _, _ = _in_turn(lambda: session.run("compute 6*7"))
    result = {"answer": run.answer, "tool_calls": run.artifacts["tool_calls"],
              "tool_results": run.artifacts["tool_results"]}
    reran = sg._apply_execution_honesty(session, result, prose_key="answer", exec_available=True,
                                        caps=[], node="code")
    assert reran is False and session.steps == 2
    assert result["executed"] is False, "the result still says the code did not run"


def test_the_outside_code_check_still_fires_when_the_loop_did_not(events, monkeypatch):
    """No step left in the loop: the outside check re-runs the peer exactly as before."""
    monkeypatch.setenv(code_loop.MAX_STEPS_ENV, "1")
    replies = [AIMessage(content=UNRUN),
               AIMessage(content="", tool_calls=[_call("execute_code", {"code": "x"}, 1)])]
    session = _session(replies, tools=CHECK_TOOLS)
    run, _, _ = _in_turn(lambda: session.run("compute 6*7"))
    result = {"answer": run.answer, "tool_calls": run.artifacts["tool_calls"],
              "tool_results": run.artifacts["tool_results"]}
    assert sg._apply_execution_honesty(session, result, prose_key="answer", exec_available=True,
                                       caps=[], node="code") is True
    assert EXEC_RUNS["n"] == 1


def _regionalize(method: str) -> str:
    """Regionalize polygons."""
    return json.dumps({"ok": False, "error": "'DataFrame' object has no attribute 'to_list'"})


regionalize = StructuredTool.from_function(func=_regionalize, name="regionalize",
                                           description="Regionalize.")


def test_a_tool_at_a_dead_end_continues_the_run_once_and_the_outside_rule_stands_down(events):
    replies = [AIMessage(content="", tool_calls=[_call("regionalize", {"method": "maxp"}, 1)]),
               AIMessage(content="", tool_calls=[_call("regionalize", {"method": "skater"}, 2)]),
               AIMessage(content="regionalize is broken. Shall I implement it by hand?"),
               AIMessage(content="", tool_calls=[_call("execute_code", {"code": "regions()"}, 3)]),
               AIMessage(content="Done by hand in execute_code: 4 regions.")]
    session = _session(replies, tools=[*CHECK_TOOLS, regionalize])
    run, _, _ = _in_turn(lambda: session.run("regionalize the tracts"))
    assert run.answer == "Done by hand in execute_code: 4 regions."
    assert _humans(run)[1] == sg._tool_stuck_observation(
        sg._repeatedly_failed_tools(run.artifacts))
    assert [n for n, _ in events] == ["tool_dead_end"]
    assert session.checks_handled == {code_loop.CHECK_DEAD_END}


def test_a_dead_end_without_execute_code_offers_no_route_through_code(events):
    """Stage 268: the admin engine has no execute_code or add_map_layer. The seeded S1 run was
    told to compute with geopandas and deliver with add_map_layer after run_package_tests failed."""
    replies = [AIMessage(content="", tool_calls=[_call("regionalize", {"method": "maxp"}, 1)]),
               AIMessage(content="", tool_calls=[_call("regionalize", {"method": "skater"}, 2)]),
               AIMessage(content="regionalize is broken."),
               AIMessage(content="It failed both times: the tool is broken.")]
    session = _session(replies, tools=[geocode, regionalize])
    run, _, _ = _in_turn(lambda: session.run("regionalize the tracts"))
    told = _humans(run)[1]
    assert [n for n, _ in events] == ["tool_dead_end"] and "regionalize" in told
    assert "execute_code" not in told and "add_map_layer" not in told and "geopandas" not in told


# ------------------------------------------------------------------ ported from DeepSeek Harness

def test_an_empty_completion_is_re_asked_and_never_becomes_the_answer():
    """dsh maps a stop with no content to a retryable EMPTY_RESPONSE; the loop used to read it as
    the model ending, and the run returned answer ''."""
    replies = [AIMessage(content="", response_metadata={"finish_reason": "stop"}),
               AIMessage(content="the answer")]
    session = _session(replies)
    run, _, _ = _in_turn(lambda: session.run("q"))
    assert run.answer == "the answer"
    assert session.empty_retries == 1
    assert [type(m).__name__ for m in code_loop.THREADS.get("t1")] == ["HumanMessage", "AIMessage"]


def test_a_length_finish_is_not_re_asked():
    replies = [AIMessage(content="", response_metadata={"finish_reason": "length"}),
               AIMessage(content="unused")]
    session = _session(replies)
    _in_turn(lambda: session.run("q"))
    assert session.empty_retries == 0
    assert code_loop.THREADS.get("t1")[-1].content == ""     # ended as before, not re-sent


def test_unanswered_tool_calls_get_a_result_instead_of_erasing_the_calls_that_ran():
    from langchain_core.messages import ToolMessage

    ai = AIMessage(content="", tool_calls=[_call("geocode", {"places": ["A"]}, 1),
                                           _call("geocode", {"places": ["B"]}, 2)])
    history = [HumanMessage(content="q"), ai,
               ToolMessage(content="A done", tool_call_id="call_1", name="geocode"),
               HumanMessage(content="next")]
    # Before: repair dropped the assistant message and, with it, call_1's real result.
    from agent_runtime.runtime_utils import repair_tool_call_sequence
    assert len(repair_tool_call_sequence(list(history))[0]) == 2
    filled = code_loop.fill_unanswered_tool_calls(history)
    assert [type(m).__name__ for m in filled] == ["HumanMessage", "AIMessage", "ToolMessage",
                                                  "ToolMessage", "HumanMessage"]
    assert filled[3].tool_call_id == "call_2" and filled[3].status == "error"
    assert filled[3].content == code_loop.OUTCOME_UNKNOWN_TEXT        # no record: the safe reading
    issued_not_started = code_loop.fill_unanswered_tool_calls(
        history, issued={"call_1", "call_2"}, started={"call_1"})
    assert issued_not_started[3].content == code_loop.NOT_STARTED_TEXT
    assert repair_tool_call_sequence(filled)[0] == filled                # now a valid sequence


def test_after_stop_the_next_run_still_sees_the_call_that_ran():
    replies = [AIMessage(content="", tool_calls=[_call("geocode", {"places": ["A"]}, 1),
                                                 _call("geocode", {"places": ["B"]}, 2)])]
    handle = turn_control.begin(owner=None)

    class StopAfterFirstCall(ToolAwareFake):
        pass

    real = code_loop.OwnPeerSession._run_call

    def run_call(self, call, config):
        if call["id"] == "call_2":
            turn_control.request_cancel(handle.id, None)
        return real(self, call, config)

    import pytest as _pt
    with _pt.MonkeyPatch.context() as mp:
        mp.setattr(code_loop.OwnPeerSession, "_run_call", run_call)
        with turn_control.bound(handle):
            with _pt.raises(turn_control.TurnCancelled):
                _in_turn(lambda: _session(replies, cls=StopAfterFirstCall).run("q"))
    turn_control.end(handle)
    # A new turn on the same thread: the request carries call_1's real result and an "outcome
    # unknown" result for call_2 (this session has no record of it), not an erased exchange.
    nxt = OwnPeerSession(RecordingFake(messages=iter([AIMessage(content="ok")])), TOOLS, "test", "t1")
    _in_turn(lambda: nxt.run("again"))
    sent = RecordingFake.seen[0]
    tool_msgs = [m for m in sent if type(m).__name__ == "ToolMessage"]
    assert [m.tool_call_id for m in tool_msgs] == ["call_1", "call_2"]
    assert tool_msgs[1].content == code_loop.OUTCOME_UNKNOWN_TEXT


def test_a_long_tool_result_is_sent_head_and_tail_with_a_pointer_and_stored_whole(monkeypatch):
    from langchain_core.messages import ToolMessage

    from agent_runtime import file_store

    saved = {}
    monkeypatch.setattr(file_store, "create_output_file",
                        lambda name, content, overwrite=False: saved.update(name=name, content=content)
                        or {"file_id": "file_0123456789ab", "filename": name})
    monkeypatch.setenv(code_loop.INLINE_CHARS_ENV, "1000")
    body = "HEAD" + "x" * 5000 + "Traceback: ValueError: the line that matters"
    session = _session([])
    sent = session._inline(ToolMessage(content=body, tool_call_id="call_9", name="execute_code"))
    assert sent.content.startswith("HEAD") and sent.content.endswith("the line that matters")
    assert "file_0123456789ab" in sent.content and len(sent.content) < 1600
    assert saved["content"] == body
    # Saved once per call, and a short result is untouched.
    session._inline(ToolMessage(content=body, tool_call_id="call_9", name="execute_code"))
    short = ToolMessage(content="short", tool_call_id="call_8", name="geocode")
    assert session._inline(short) is short


def test_a_long_tool_result_is_sent_whole_when_it_cannot_be_saved(monkeypatch):
    from langchain_core.messages import ToolMessage

    from agent_runtime import file_store

    def fail(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(file_store, "create_output_file", fail)
    monkeypatch.setenv(code_loop.INLINE_CHARS_ENV, "100")
    msg = ToolMessage(content="y" * 500, tool_call_id="c", name="t")
    assert _session([])._inline(msg) is msg


def test_the_stored_history_keeps_the_whole_result(monkeypatch):
    from agent_runtime import file_store

    monkeypatch.setattr(file_store, "create_output_file",
                        lambda name, content, overwrite=False: {"file_id": "file_0123456789ab",
                                                                "filename": name})
    monkeypatch.setenv(code_loop.INLINE_CHARS_ENV, "50")
    replies = [AIMessage(content="", tool_calls=[_call("geocode", {"places": ["A" * 200]}, 1)]),
               AIMessage(content="done")]
    _in_turn(lambda: OwnPeerSession(RecordingFake(messages=iter(replies)), TOOLS, "test", "t1").run("q"))
    stored = [m for m in code_loop.THREADS.get("t1") if type(m).__name__ == "ToolMessage"][0]
    assert "A" * 200 in stored.content                                   # the record is whole
    sent = [m for m in RecordingFake.seen[1] if type(m).__name__ == "ToolMessage"][0]
    assert "A" * 200 not in sent.content and "file_0123456789ab" in sent.content


# ------------------------------------------------------------------ stage 103: a stable prefix

@tool
def big(n: int) -> str:
    """Returns a large result."""
    return json.dumps({"ok": True, "n": n, "rows": "r" * 3000})


def _key(m) -> str:
    return f"{type(m).__name__}:{getattr(m, 'content', '')}"


def _turns(mode: str, monkeypatch, budget: int, turns: int = 6):
    """Run *turns* turns on one thread, each one tool call and an answer; return every request."""
    monkeypatch.setenv(code_loop.CONTEXT_ENV, mode)
    monkeypatch.setenv(ef.CONTEXT_BUDGET_ENV, str(budget))
    code_loop.COMPACTIONS.clear()
    RecordingFake.seen = []
    for i in range(turns):
        replies = [AIMessage(content="", tool_calls=[_call("big", {"n": i}, 100 + i)]),
                   AIMessage(content=f"answer {i}")]
        session = OwnPeerSession(RecordingFake(messages=iter(replies)), [big], "SYSTEM", "tc")
        _in_turn(lambda: session.run(f"question {i}"), brief=f"plan for turn {i}")
    return list(RecordingFake.seen)


def _prefix_hits(requests) -> int:
    """Requests whose messages begin with ALL of the previous request's: what a prompt cache keeps."""
    hits = 0
    for prev, cur in zip(requests, requests[1:]):
        p, c = [_key(m) for m in prev], [_key(m) for m in cur]
        hits += c[:len(p)] == p
    return hits


def test_stable_mode_keeps_the_system_message_fixed_and_stores_the_brief_once(monkeypatch):
    requests = _turns("stable", monkeypatch, budget=10_000_000, turns=3)
    assert {r[0].content for r in requests} == {"SYSTEM"}           # no brief in the system message
    stored = code_loop.THREADS.get("tc")
    reminders = [m for m in stored if code_loop._is_marked(m, code_loop.REMINDER_KEY)]
    assert [r.content.endswith(f"plan for turn {i}") for i, r in enumerate(reminders)] == [True] * 3
    # Each reminder sits just before its question.
    for r in reminders:
        assert stored[stored.index(r) + 1].content.startswith("question")
    # With no budget pressure every request extends the previous one.
    assert _prefix_hits(requests) == len(requests) - 1


def test_trim_mode_is_unchanged_the_brief_rides_in_the_system_message(monkeypatch):
    requests = _turns("trim", monkeypatch, budget=10_000_000, turns=2)
    assert requests[0][0].content.endswith("plan for turn 0")
    assert not any(code_loop._is_marked(m, code_loop.REMINDER_KEY) for m in code_loop.THREADS.get("tc"))


def test_under_budget_pressure_compaction_keeps_the_prefix_the_sliding_trim_moves(monkeypatch):
    trim = _turns("trim", monkeypatch, budget=4_000, turns=8)
    code_loop.THREADS.clear()
    stable = _turns("stable", monkeypatch, budget=4_000, turns=8)
    assert len(trim) == len(stable) == 16
    # The sliding trim cuts at a new point once the thread is over budget; compaction changes the
    # prefix only at the step where it compacts.
    assert _prefix_hits(stable) > _prefix_hits(trim)
    state = code_loop.COMPACTIONS.get("tc")
    assert state.events >= 1 and state.elided and code_loop.DIGEST_HEADER in state.digest
    assert "question 0" in state.digest and "big(" in state.digest
    # The record is whole: every tool result stored at full length.
    stored = [m for m in code_loop.THREADS.get("tc") if type(m).__name__ == "ToolMessage"]
    assert len(stored) == 8 and all(len(m.content) > 3000 for m in stored)
    # The current run is never folded: the last request still asks the last question.
    assert any(getattr(m, "content", "") == "question 7" for m in stable[-1])



def test_a_long_result_keeps_one_pointer_across_turns_of_a_thread(monkeypatch):
    """A new session per turn re-saved each long result under a new file_id, so the request text
    changed every turn and broke the prompt cache (stage 103, measured)."""
    from langchain_core.messages import ToolMessage

    from agent_runtime import file_store

    n = {"saves": 0}

    def save(name, content, overwrite=False):
        n["saves"] += 1
        return {"file_id": f"file_{n['saves']:012d}", "filename": name}

    monkeypatch.setattr(file_store, "create_output_file", save)
    monkeypatch.setenv(code_loop.INLINE_CHARS_ENV, "100")
    msg = ToolMessage(content="z" * 500, tool_call_id="call_1", name="t")
    first = OwnPeerSession(ToolAwareFake(messages=iter([])), TOOLS, "p", "thread-x")._inline(msg)
    second = OwnPeerSession(ToolAwareFake(messages=iter([])), TOOLS, "p", "thread-x")._inline(msg)
    assert first.content == second.content and n["saves"] == 1


# --- stage 197: a tool that runs code is an execution record ------------------------------------

def _notebook_run(path: str) -> str:
    """Run a notebook's code cells in the sandbox."""
    EXEC_RUNS["n"] += 1
    return json.dumps({"ok": True, "path": path, "ran": [{"index": 0, "outputs": ["42"]}],
                       "error": None})


notebook_run = StructuredTool.from_function(func=_notebook_run, name="notebook_run",
                                            description="Run a notebook.")


def test_a_notebook_run_turn_that_shows_its_cells_is_not_told_it_ran_nothing(events):
    # On the prototype server (63b2fdb, 2026-12-04) "run the whole notebook and report each
    # cell's output" ran notebook_run, listed the cells' code, and was told the code was never
    # run; it ran the code again through execute_code and said notebook_run had run "in the
    # prior turn".
    replies = [AIMessage(content="", tool_calls=[_call("notebook_run", {"path": "analysis.ipynb"}, 1)]),
               AIMessage(content="Cell 0:\n```python\nprint(6 * 7)\n```\nOutput: 42"),
               AIMessage(content="never")]
    session = _session(replies, tools=[*CHECK_TOOLS, notebook_run])
    run, _, _ = _in_turn(lambda: session.run("run the notebook and report each cell"))
    assert run.answer.startswith("Cell 0:") and session.steps == 2
    assert "code_not_executed" not in [n for n, _ in events]
    assert EXEC_RUNS["n"] == 1, "nothing ran the code a second time"


def test_the_tools_that_run_code_say_so_in_their_manifest():
    from agent_runtime import plugins

    flagged = plugins.tools_flagged("executes_code")
    assert {"notebook_run", "notebook_test_on_platform"} <= flagged
    assert sg._has_execution_record({"tool_calls": [{"name": "notebook_run"}]})
    assert sg._execution_outcome({"tool_results": [
        {"name": "notebook_run", "content": json.dumps({"ok": True})}]})[0] is True


def test_a_session_s_own_step_limit_is_its_limit_even_above_the_process_default(monkeypatch):
    """Admin mode's engine asks for 60 steps; the process default of 30 capped it, and stage 201's
    replay ran out mid-edit at 30 with its end-of-run check never asked (stage 218)."""
    monkeypatch.setenv(code_loop.MAX_STEPS_ENV, "3")
    replies = [AIMessage(content="", tool_calls=[_call("geocode", {"places": [f"P{i}"]}, i)])
               for i in range(1, 10)]
    session = OwnPeerSession(ToolAwareFake(messages=iter(replies)), TOOLS, "test", "t1", step_limit=5)
    run, _, _ = _in_turn(lambda: session.run("q"))
    assert run.answer == code_loop.step_limit_text(5) and CALLS["geocode"] == 5
