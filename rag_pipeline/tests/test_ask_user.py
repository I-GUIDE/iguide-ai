"""Asking the user (stage 108): a question the model chooses to ask, and an approval a plugin
demands. Either one ends the turn; the reply is an ordinary next turn.
"""
import json

import pytest
from langchain_core.messages import AIMessage, ToolMessage

from agent_runtime import ask_user, plugins, session_memory, turn_log
from agent_runtime.executor_factory import run_tool_with_memo
from agent_runtime.plugins.host import ASK, DENY, Decision

THREAD = "ask-user-thread"


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setenv("AGENT_ASK_USER", "1")
    session_memory.clear_session(THREAD)
    plugins.reset_registry()
    yield
    session_memory.clear_session(THREAD)
    plugins.reset_registry()


def _tool():
    return ask_user.make_ask_user_tools(THREAD)[0]


def _ask(question="Which Springfield?", options=("Illinois", "Missouri")):
    return json.loads(_tool().invoke({"question": question, "options": list(options)}))


def _turn():
    log = turn_log.TurnLog()
    log.thread_id = THREAD
    return log


# --- the tool and the host's limits -----------------------------------------------------------

def test_off_unless_the_deployment_switches_it_on(monkeypatch):
    registry = plugins.registry()
    assert "ask_user" in registry.plan(plugins.TurnContext(peer="analyze"))
    monkeypatch.delenv("AGENT_ASK_USER")
    assert "ask_user" not in registry.plan(plugins.TurnContext(peer="analyze"))


def test_it_is_bound_last_so_switching_it_on_moves_no_other_tool(monkeypatch):
    registry = plugins.registry()
    for peer in ("analyze", "code"):
        on = registry.plan(plugins.TurnContext(peer=peer, code_exec=False))
        monkeypatch.delenv("AGENT_ASK_USER")
        off = registry.plan(plugins.TurnContext(peer=peer, code_exec=False))
        monkeypatch.setenv("AGENT_ASK_USER", "1")
        assert on == [*off, "ask_user"]


def test_asking_sets_the_question_the_turn_ends_on():
    log = _turn()
    with turn_log.bind(log, "analyze"):
        out = _ask()
        assert out["ok"] and out["asked"]
        assert ask_user.pending() == {"kind": "ask_user", "question": "Which Springfield?",
                                      "options": [{"label": "Illinois"}, {"label": "Missouri"}]}


def test_one_question_per_turn():
    with turn_log.bind(_turn(), "analyze"):
        assert _ask()["ok"]
        second = _ask("Which year?", ())
        assert not second["ok"] and "already waiting" in second["error"]


def test_outside_a_turn_there_is_no_user_to_ask():
    assert not _ask()["ok"]


@pytest.mark.parametrize("kwargs,needle", [
    (dict(question="  "), "empty"),
    (dict(question="x" * 401), "longer than"),
    (dict(question="Which?", options=["a", "b", "c", "d", "e"]), "at most 4"),
])
def test_a_malformed_question_is_refused_and_the_turn_goes_on(kwargs, needle):
    with turn_log.bind(_turn(), "analyze"):
        out = json.loads(_tool().invoke(kwargs))
        assert not out["ok"] and needle in out["error"]
        assert ask_user.pending() is None


def test_the_same_question_is_never_asked_twice_in_a_conversation():
    ask_user.record_question(THREAD, {"question": "Which Springfield?", "options": []}, "map it")
    with turn_log.bind(_turn(), "analyze"):
        out = _ask("which  springfield?")
        assert not out["ok"] and "already asked" in out["error"]
        assert ask_user.pending() is None


def test_a_conversation_has_a_question_budget(monkeypatch):
    monkeypatch.setenv("AGENT_ASK_USER_MAX", "2")
    for i in range(2):
        ask_user.record_question(THREAD, {"question": f"q{i}?", "options": []}, "task")
    with turn_log.bind(_turn(), "analyze"):
        out = _ask("One more?")
        assert not out["ok"] and "State the assumption" in out["error"]


def test_asking_is_never_answered_from_the_turns_log():
    plugins.registry()          # loading the registry marks its not-idempotent tools
    assert not turn_log.is_idempotent("ask_user")


def test_an_explicit_null_for_options_means_none():
    with turn_log.bind(_turn(), "analyze"):
        assert json.loads(_tool().invoke({"question": "Which year?", "options": None}))["ok"]


def test_the_rendered_question_lists_its_options_for_a_client_with_no_buttons():
    text = ask_user.render({"question": "Which Springfield?",
                            "options": [{"label": "Illinois"}, {"label": "Missouri"}]})
    assert text == "Which Springfield?\n\n- Illinois\n- Missouri"


# --- the reply resumes the request ------------------------------------------------------------

def _end_turn_on(question, original="Map Springfield."):
    ask_user.record_question(THREAD, question, original)
    session_memory.append_session_turn(THREAD, original, ask_user.render(question))


def test_the_reply_is_joined_to_the_request_it_answers():
    _end_turn_on({"question": "Which Springfield?", "options": [{"label": "Illinois"}]})
    joined = ask_user.resolved_query("the one in Illinois", THREAD)
    assert joined.startswith("Map Springfield.")
    assert 'You asked the user: "Which Springfield?"' in joined
    assert 'They answered: "the one in Illinois"' in joined
    # A reply that supplies nothing must not become a substituted input (stage 76's U01).
    assert "do not put a choice or an input of your own in its place" in joined


def test_a_turn_that_did_not_follow_a_question_is_left_alone():
    assert ask_user.resolved_query("hello", THREAD) is None
    _end_turn_on({"question": "Which Springfield?", "options": []})
    session_memory.append_session_turn(THREAD, "Illinois", "Here is Springfield, Illinois.")
    assert ask_user.resolved_query("now add the county", THREAD) is None


# --- an approval a plugin demands, which the model cannot skip --------------------------------

def _guarded_registry(monkeypatch, verdict, tool="costly_sweep"):
    from agent_runtime.plugins.builtin import builtin_plugins

    def guard(call, ctx):
        return Decision(verdict, "This will make 1,140 imagery requests. Run it?") \
            if call["name"] == tool else None

    registry = plugins.PluginRegistry([*builtin_plugins(), plugins.Plugin(
        id="sweep_guard", peers={"analyze", "code"}, order=1, before_tool=guard)])
    monkeypatch.setattr(plugins, "registry", lambda: registry)
    return registry


def _call(name="costly_sweep", args=None, runs=None):
    return run_tool_with_memo(name, args or {"zones": "file_1"}, "call_1",
                              lambda: (runs.append(1) if runs is not None else None) or '{"ok": true}')


def test_a_call_that_needs_approval_does_not_run_and_the_turn_ends_on_the_question(monkeypatch):
    _guarded_registry(monkeypatch, ASK)
    runs, log = [], _turn()
    with turn_log.bind(log, "analyze"):
        out = _call(runs=runs)
        assert isinstance(out, ToolMessage) and out.status == "error"
        assert "NOT RUN" in out.content and "approval" in out.content
        question = ask_user.pending()
    assert runs == []
    assert question["kind"] == "approval"
    assert question["options"] == [{"label": "Approve"}, {"label": "Decline"}]
    assert question["call"] == {"name": "costly_sweep", "args": {"zones": "file_1"}}


def test_an_unguarded_call_runs_as_before(monkeypatch):
    _guarded_registry(monkeypatch, ASK)
    runs = []
    with turn_log.bind(_turn(), "analyze"):
        _call(name="cheap_read", runs=runs)
        assert ask_user.pending() is None
    assert runs == [1]


def test_a_denied_call_does_not_run_and_asks_nobody(monkeypatch):
    _guarded_registry(monkeypatch, DENY)
    runs = []
    with turn_log.bind(_turn(), "analyze"):
        out = _call(runs=runs)
        assert out.status == "error" and "NOT RUN" in out.content
        assert ask_user.pending() is None
    assert runs == []


def _approval_round(monkeypatch, reply):
    """Turn 1 asks; the user replies; turn 2 issues the same call. Returns turn 2's runs."""
    _guarded_registry(monkeypatch, ASK)
    with turn_log.bind(_turn(), "analyze"):
        _call()
        question = ask_user.pending()
    _end_turn_on(question, "Embed the tracts of Champaign County.")
    joined = ask_user.resolved_query(reply, THREAD)
    runs = []
    with turn_log.bind(_turn(), "analyze"):
        out = _call(runs=runs)
    return joined, runs, out


def test_an_approved_call_runs_once_and_the_approval_is_used_up(monkeypatch):
    joined, runs, _ = _approval_round(monkeypatch, "Approve")
    assert "They APPROVED it" in joined and "costly_sweep" in joined and "file_1" in joined
    assert runs == [1]
    again = []
    with turn_log.bind(_turn(), "analyze"):
        out = _call(runs=again)
    assert again == [] and "NOT RUN" in out.content, "one approval ran the call twice"


def test_a_declined_call_stays_not_run(monkeypatch):
    joined, runs, out = _approval_round(monkeypatch, "Decline")
    assert "did NOT approve" in joined and "Do not make that call" in joined
    assert runs == [] and "NOT RUN" in out.content


def test_an_approval_is_for_the_exact_call_not_the_tool(monkeypatch):
    _guarded_registry(monkeypatch, ASK)
    with turn_log.bind(_turn(), "analyze"):
        _call()
        question = ask_user.pending()
    _end_turn_on(question, "Embed the tracts.")
    ask_user.resolved_query("yes", THREAD)
    runs = []
    with turn_log.bind(_turn(), "analyze"):
        out = _call(args={"zones": "file_OTHER"}, runs=runs)
    assert runs == [] and "NOT RUN" in out.content


@pytest.mark.parametrize("reply,granted", [
    ("Approve", True), ("yes", True), ("ok", True), ("go ahead.", True), ("Yes!", True),
    ("Decline", False), ("no", False), ("yes but only 10 tiles", False), ("", False),
    ("approve nothing", False),
])
def test_only_a_plain_yes_grants(reply, granted):
    assert bool(ask_user._YES_RE.match(reply)) is granted


# --- both loops stop calling the model once a question is waiting -----------------------------

def test_the_langchain_peers_end_the_run_on_the_question():
    from agent_runtime.executor_factory import _make_progress_middleware

    progress = _make_progress_middleware()
    called = []
    log = _turn()
    log.question = {"question": "Which Springfield?", "options": [{"label": "Illinois"}]}
    with turn_log.bind(log, "analyze"):
        out = progress.wrap_model_call(object(), lambda request: called.append(1))
    assert called == [], "the model was called with a question waiting"
    assert isinstance(out, AIMessage) and out.content == "Which Springfield?\n\n- Illinois"


def test_the_own_loop_ends_the_run_on_the_question():
    from agent_runtime import code_loop

    class Model:
        calls = 0

        def bind_tools(self, tools, **kw):
            return self

        def invoke(self, messages, config=None):
            Model.calls += 1
            if Model.calls == 1:
                return AIMessage(content="", tool_calls=[{
                    "name": "ask_user", "id": "call_q", "type": "tool_call",
                    "args": {"question": "Which Springfield?", "options": ["Illinois", "Missouri"]}}])
            return AIMessage(content="I should not have been called again.")

    log = _turn()
    with turn_log.bind(log, "code"):
        session = code_loop.open_session(llm=Model(), tools=ask_user.make_ask_user_tools(THREAD),
                                         system_prompt_override="You are a test.",
                                         thread_key="ask-own-loop", task="Map Springfield.")
        run = session.run("Map Springfield.")
        assert ask_user.pending()["question"] == "Which Springfield?"
    assert Model.calls == 1
    assert run.answer == "Which Springfield?\n\n- Illinois\n- Missouri"


# --- through the supervisor graph: the question is the turn's answer, the reply resumes it ----

def _run_turn(query, analyze_fn, events=None):
    from agent_runtime.streaming_trace import _TRACE_STATE, _TraceState
    from agent_runtime.supervisor.graph import run_supervisor

    calls = iter(["analyze", "done", "done"])
    token = None
    if events is not None:
        token = _TRACE_STATE.set(_TraceState(sink=events.append, handler=None, agent_role="agent"))
    try:
        state = run_supervisor(
            query, llm=lambda *a, **k: "unused", thread_id=THREAD,
            decide_fn=lambda state, ctx: next(calls),
            search_fn=lambda q, s: [], analyze_fn=analyze_fn,
            synthesize_fn=lambda q, ev, ar, cr, ch, pa=None: "Here is Springfield, Illinois.",
            do_rerank=False)
    finally:
        if token is not None:
            _TRACE_STATE.reset(token)
    session_memory.append_session_turn(THREAD, query, state.get("final_answer") or "")
    return state


def test_a_peer_that_asks_ends_the_turn_on_the_question_and_the_reply_resumes_it(monkeypatch):
    from agent_runtime.supervisor import graph as g

    audits = []
    monkeypatch.setattr(g, "audit_answer_grounding", lambda *a, **k: audits.append(1) or {})
    tasks, events = [], []

    def asking(query, evidence, state):
        tasks.append(query)
        ask_user.set_pending({"kind": "ask_user", "question": "Which Springfield?",
                              "options": [{"label": "Illinois"}, {"label": "Missouri"}]})
        q = ask_user.pending()
        return {"summary": ask_user.render(q), "tool_calls": [], "tool_results": [], "question": q}

    first = _run_turn("Map Springfield.", asking, events)
    assert first["final_answer"] == "Which Springfield?\n\n- Illinois\n- Missouri"
    assert first["actions"] == ["analyze"], "the supervisor decided again after a question"
    assert audits == [], "a question was audited as if it were an answer"
    sent = [e["data"] for e in events if e["event"] == "question"]
    assert len(sent) == 1
    assert sent[0]["question"] == "Which Springfield?"
    assert [o["label"] for o in sent[0]["options"]] == ["Illinois", "Missouri"]

    def answering(query, evidence, state):
        tasks.append(query)
        return {"summary": "mapped", "tool_calls": [], "tool_results": []}

    second = _run_turn("Illinois", answering)
    assert second["final_answer"].startswith("Here is Springfield, Illinois.")
    assert tasks[1].startswith("Map Springfield.") and 'They answered: "Illinois"' in tasks[1]
    assert [r["question"] for r in ask_user.asked(THREAD)] == ["Which Springfield?"]


# --- a conversation saved to the conversation store (stage 323) --------------------------------
#
# Where the conversation is saved (the prototype: dev mode, the map UI asks for memory), the chat
# service does NOT record the turn in the session store, and every test above fills that store by
# hand. Measured on the prototype: a call asked for approval, the user approved four times, and
# the reply was never joined to it, because the check read only the session store.

def _saved_turn_ending_on(question, original):
    """Turn 1 as the prototype runs it: the question is recorded, the turn is saved elsewhere,
    and the next turn is given the saved history."""
    ask_user.record_question(THREAD, question, original)
    return [{"role": "user", "content": original},
            {"role": "assistant", "content": ask_user.render(question)}]


def _asked_approval(monkeypatch):
    _guarded_registry(monkeypatch, ASK)
    with turn_log.bind(_turn(), "analyze"):
        _call()
        return ask_user.pending()


def test_an_approval_in_a_saved_conversation_runs_the_call(monkeypatch):
    history = _saved_turn_ending_on(_asked_approval(monkeypatch), "Embed the tracts.")
    assert session_memory.get_session_history(THREAD) == [], "this test must not fill the store"
    joined = ask_user.resolved_query("Approve", THREAD, history)
    assert joined and "They APPROVED it" in joined
    runs = []
    with turn_log.bind(_turn(), "analyze"):
        _call(runs=runs)
    assert runs == [1]


def test_a_saved_history_that_moved_on_is_not_read_as_a_reply(monkeypatch):
    """The given history wins over a stale session store that still ends on the question."""
    question = _asked_approval(monkeypatch)
    _end_turn_on(question, "Embed the tracts.")          # the session store ends on it ...
    history = [{"role": "user", "content": "never mind, map Urbana"},
               {"role": "assistant", "content": "Here is Urbana."}]   # ... the conversation did not
    assert ask_user.resolved_query("yes", THREAD, history) is None
    runs = []
    with turn_log.bind(_turn(), "analyze"):
        _call(runs=runs)
    assert runs == []


def test_without_a_given_history_the_session_store_is_read_as_before(monkeypatch):
    _end_turn_on(_asked_approval(monkeypatch), "Embed the tracts.")
    assert "They APPROVED it" in ask_user.resolved_query("Approve", THREAD, None)


def test_an_attached_file_does_not_hide_a_yes(monkeypatch):
    """With a file attached, the chat service appends a note to every message, the reply too."""
    from agent_runtime import agent_chat_service as svc

    monkeypatch.setattr(svc, "get_file_record", lambda fid: {"filename": "Assignment_OSM.ipynb"})
    original = svc._augment_user_input_with_file_ids("Complete and run it", ["file_0123456789ab"])
    history = _saved_turn_ending_on(_asked_approval(monkeypatch), original)
    reply = svc._augment_user_input_with_file_ids("Approve", ["file_0123456789ab"])
    assert reply.startswith("Approve\n\n") and reply != "Approve"
    joined = ask_user.resolved_query(reply, THREAD, history)
    assert "They APPROVED it" in joined
    assert joined.count("file_0123456789ab") == 1, "the note was lost or doubled"
    runs = []
    with turn_log.bind(_turn(), "analyze"):
        _call(runs=runs)
    assert runs == [1]


def test_a_new_attachment_on_the_reply_reaches_the_joined_request(monkeypatch):
    from agent_runtime import agent_chat_service as svc

    monkeypatch.setattr(svc, "get_file_record", lambda fid: {"filename": "data.csv"})
    history = _saved_turn_ending_on(_asked_approval(monkeypatch), "Embed the tracts.")
    reply = svc._augment_user_input_with_file_ids("yes", ["file_aaaaaaaaaaaa"])
    joined = ask_user.resolved_query(reply, THREAD, history)
    assert "They APPROVED it" in joined and "file_aaaaaaaaaaaa" in joined


def test_a_declined_reply_with_a_file_note_quotes_only_the_users_words(monkeypatch):
    from agent_runtime import agent_chat_service as svc

    history = _saved_turn_ending_on(_asked_approval(monkeypatch), "Embed the tracts.")
    reply = svc._augment_user_input_with_files("not now", ["/data/a.csv"])
    joined = ask_user.resolved_query(reply, THREAD, history)
    assert 'they said: "not now"' in joined


def test_the_first_turn_of_a_saved_conversation_passes_its_history_to_the_check(monkeypatch):
    """The wire: the graph's first state hands the turn's own history to resolved_query."""
    from agent_runtime.supervisor import graph as g

    history = _saved_turn_ending_on(_asked_approval(monkeypatch), "Embed the tracts.")
    initial, _ = g._initial_state("Approve", history, THREAD, 5, None)
    assert "They APPROVED it" in initial["query"]


@pytest.mark.parametrize("entry,answer", [
    ({"role": "assistant", "content": "A"}, "A"),
    ({"role": "user", "content": "Q"}, None),
    ({"userQuery": "Q", "answer": "A"}, "A"),
    (AIMessage(content="A"), "A"),
])
def test_the_previous_answer_is_read_from_every_history_shape(entry, answer):
    assert session_memory.previous_answer(THREAD, [entry]) == answer
