"""Rewinding a conversation to edit an earlier message (architecture stage 183).

Under test: a request with ``rewind_to=k`` runs as turn ``k`` of a conversation that keeps only
its first ``k`` turns, and every store the agent keeps per conversation is cut back together:
the history the turn reads, the files and ledger rows of the dropped turns, and the single
loop's message history (which starts uncompacted). It works from this process's marks with the
conversation log off, and from the log's marks after a restart with it on. Refused, with a
reason, while another turn of the conversation runs, on the peers, when a gateway holds the
history and does not say it will cut it, and when the marks do not line up with ``k``. A persistent
history is cut first; when that fails, nothing local is cut. ``test_gateway_rewind.py`` has the
gateway's half.
"""
from __future__ import annotations

import pytest
from langchain_core.messages import AIMessage, HumanMessage

import agent_runtime.agent_chat_service as acs
from agent_runtime import code_loop, conversation_log, rewind, session_memory as sm, single_loop
from agent_runtime.pushed_memory import PushedTurn
from gateway.request_contract import _normalize_agent_chat_request


@pytest.fixture(autouse=True)
def clean(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))
    monkeypatch.delenv(conversation_log.ENV, raising=False)
    monkeypatch.delenv(single_loop.ENV, raising=False)
    sm.reset_all()
    code_loop.THREADS.clear()
    code_loop.COMPACTIONS.clear()
    conversation_log.forget_cache()
    yield
    sm.reset_all()
    code_loop.THREADS.clear()
    code_loop.COMPACTIONS.clear()
    conversation_log.forget_cache()


class Agent:
    """Stands in for the graph: records what each turn was given, and acts like the single loop
    (its thread grows by a question and an answer, a file is attached, a ledger row is kept)."""

    def __init__(self, monkeypatch):
        self.seen = []
        monkeypatch.setattr(acs, "stream_agent_query_events", self.stream)

    def stream(self, query, *, chat_history=None, thread_id=None, input_file_ids=None, **kw):
        self.seen.append({"query": query, "history": list(chat_history or []),
                          "files": list(input_file_ids or [])})
        key = f"{thread_id}::single"
        n = len(self.seen)
        msgs = code_loop.THREADS.get(key)
        msgs += [HumanMessage(content=query, id=f"h{n}"), AIMessage(content=f"answer {n}", id=f"a{n}")]
        code_loop.THREADS.put(key, msgs)
        sm.append_session_actions(thread_id, [{"tool": "t", "turn": n}])
        yield {"event": "completed", "data": {"final_answer": f"answer {n}", "thread_id": thread_id,
                                               "available_skills": [], "route_trace": {}}}

    def turn(self, text, *, files=(), rewind_to=None, thread="conv"):
        return list(acs.stream_agent_chat_events(user_input=text, thread_id=thread,
                                                 file_ids=list(files), use_persistent_memory=False,
                                                 rewind_to=rewind_to))


def _questions(history):
    return [m["content"] for m in history if m["role"] == "user"]


def test_an_edited_second_message_runs_as_if_the_later_turns_never_happened(monkeypatch):
    agent = Agent(monkeypatch)
    agent.turn("one", files=["file_aaaaaaaaaaaa"])
    agent.turn("two", files=["file_bbbbbbbbbbbb"])
    agent.turn("three")
    agent.turn("two, edited", files=["file_cccccccccccc"], rewind_to=1)

    edited = agent.seen[-1]
    assert _questions(edited["history"]) == ["one"], "turns two and three are gone"
    assert edited["files"] == ["file_aaaaaaaaaaaa", "file_cccccccccccc"], "two's upload went"
    assert [m.id for m in code_loop.THREADS.get("conv::single")] == ["h1", "a1", "h4", "a4"]
    assert [r["turn"] for r in sm.get_session_actions("conv")] == [1, 4]
    assert [m["before"] for m in sm.get_marks("conv")] == [0, 1], "the edited turn is turn 2 now"
    # And the conversation goes on from there.
    agent.turn("four")
    assert _questions(agent.seen[-1]["history"]) == ["one", "two, edited"]


def test_rewinding_to_the_start_keeps_nothing(monkeypatch):
    agent = Agent(monkeypatch)
    agent.turn("one", files=["file_aaaaaaaaaaaa"])
    agent.turn("again", rewind_to=0)
    assert agent.seen[-1]["history"] == [] and agent.seen[-1]["files"] == []


def test_the_thread_starts_uncompacted(monkeypatch):
    agent = Agent(monkeypatch)
    agent.turn("one")
    agent.turn("two")
    state = code_loop.COMPACTIONS.get("conv::single")
    state.digest, state.elided, state.events = "folded", ["h1"], 3
    agent.turn("two, edited", rewind_to=1)
    assert code_loop.COMPACTIONS.get("conv::single").digest == ""


def test_with_the_log_on_a_rewind_survives_a_restart(monkeypatch):
    monkeypatch.setenv(conversation_log.ENV, "1")
    agent = Agent(monkeypatch)
    agent.turn("one", files=["file_aaaaaaaaaaaa"])
    agent.turn("two", files=["file_bbbbbbbbbbbb"])
    # A restart: this process remembers nothing, the log has it all.
    sm.reset_all()
    code_loop.THREADS.clear()
    conversation_log.forget_cache()
    agent.turn("two, edited", rewind_to=1)
    edited = agent.seen[-1]
    assert _questions(edited["history"]) == ["one"]
    assert edited["files"] == ["file_aaaaaaaaaaaa"]
    sm.reset_all()
    code_loop.THREADS.clear()
    conversation_log.forget_cache()
    assert [m.id for m in code_loop.THREADS.get("conv::single")] == ["h1", "a1", "h3", "a3"]
    assert [r["turn"] for r in sm.get_session_actions("conv")] == [1, 3]
    assert len(conversation_log.view("conv").marks) == 2


def test_a_cap_that_dropped_old_entries_does_not_move_where_a_turn_began(monkeypatch):
    # Held after four turns: rows 2, 3, 4 (row 1 went to the cap). Turn 3 began after two rows;
    # counted from what is held, that would keep rows 2 and 3.
    monkeypatch.setenv("AGENT_SESSION_MEMORY_MAX_ACTIONS", "3")
    agent = Agent(monkeypatch)
    for text in ("one", "two", "three", "four"):
        agent.turn(text)
    agent.turn("three, edited", rewind_to=2)
    assert [r["turn"] for r in sm.get_session_actions("conv")] == [2, 5]


def test_refused_while_another_turn_of_the_conversation_runs(monkeypatch):
    agent = Agent(monkeypatch)
    agent.turn("one")
    with rewind.turn_running(acs.thread_scope.scoped("conv")):
        with pytest.raises(rewind.RewindRefused) as got:
            agent.turn("edit", rewind_to=0)
    assert got.value.reason == "turn_running"
    assert len(agent.seen) == 1, "the edited turn did not run"
    assert [t["userQuery"] for t in sm.get_session_history("conv")] == ["one"], "nothing was cut"


def test_refused_on_the_peers_and_when_the_gateway_cannot_cut_the_history(monkeypatch):
    agent = Agent(monkeypatch)
    agent.turn("one")
    token = single_loop.set_requested("peers")
    try:
        with pytest.raises(rewind.RewindRefused) as got:
            agent.turn("edit", rewind_to=0)
        assert got.value.reason == "peers_loop"
    finally:
        single_loop.reset_requested(token)
    # A gateway from before stage 340 does not say it will cut its store; a store that could not
    # be read when the turn began cannot be cut either.
    for pushed, reason in ((PushedTurn("conv"), "gateway_memory"),
                           (PushedTurn("conv", rewind_to=1), "gateway_memory"),
                           (PushedTurn("conv", load_error="store down"), "history_unavailable")):
        with pytest.raises(rewind.RewindRefused) as got:
            rewind.rewind("conv", 0, pushed=pushed)
        assert got.value.reason == reason and not pushed.rewound
    assert [t["userQuery"] for t in sm.get_session_history("conv")] == ["one"], "nothing was cut"


def test_refused_when_the_turns_cannot_be_lined_up(monkeypatch):
    agent = Agent(monkeypatch)
    # A turn from before this stage: in the history, with no mark.
    sm.append_session_turn("conv", "old", "old answer")
    agent.turn("new")
    with pytest.raises(rewind.RewindRefused) as got:
        agent.turn("edit", rewind_to=0)
    assert got.value.reason == "not_recorded"
    with pytest.raises(rewind.RewindRefused):
        agent.turn("edit", rewind_to=5)


def test_a_persistent_history_is_cut_first_and_a_failure_cuts_nothing(monkeypatch):
    agent = Agent(monkeypatch)
    agent.turn("one")
    agent.turn("two")
    calls = []
    import rag_pipeline.memory_module as mm

    monkeypatch.setattr(mm, "truncate_memory", lambda mid, keep: calls.append((mid, keep)) or 1)
    rewind.rewind("conv", 1, memory_id="mem-1", persistent=True)
    assert calls == [("mem-1", 1)]
    agent.turn("one-b")      # memory: one, then one-b (mark before=1)
    def boom(mid, keep):
        raise RuntimeError("cluster down")
    monkeypatch.setattr(mm, "truncate_memory", boom)
    with pytest.raises(rewind.RewindRefused) as got:
        rewind.rewind("conv", 1, memory_id="mem-1", persistent=True)
    assert got.value.reason == "history_unavailable"
    assert len(sm.get_marks("conv")) == 2, "nothing local was cut"


def test_the_request_field():
    assert _normalize_agent_chat_request({"userQuery": "q"})["rewind_to"] is None
    assert _normalize_agent_chat_request({"userQuery": "q", "rewindTo": 2})["rewind_to"] == 2
    assert _normalize_agent_chat_request({"userQuery": "q", "rewind_to": "0"})["rewind_to"] == 0
    for bad in (-1, "two", True, 1.5):
        with pytest.raises(ValueError):
            _normalize_agent_chat_request({"userQuery": "q", "rewindTo": bad})
    from agent_runtime.plugins.manifest import HOST_REQUEST_FIELDS
    assert {"rewindTo", "rewind_to"} <= HOST_REQUEST_FIELDS


def test_truncate_memory_keeps_the_first_entries(monkeypatch):
    import rag_pipeline.memory_module as mm

    updates = []

    class Client:
        def get(self, index, id):
            return {"_source": {"chat_history": [{"userQuery": "a"}, {"userQuery": "b"},
                                                 {"userQuery": "c"}]}}

        def update(self, index, id, body, retry_on_conflict=None):
            updates.append(body["doc"]["chat_history"])

    monkeypatch.setattr(mm, "_get_opensearch_client", lambda: Client())
    assert mm.truncate_memory("m", 1) == 2
    assert updates == [[{"userQuery": "a"}]]
    assert mm.truncate_memory("m", 3) == 0 and len(updates) == 1, "nothing to cut: no write"


def test_the_dropped_turns_files_leave_the_conversations_file_list(monkeypatch):
    """Stage 183.1, from the prototype server: after an edit dropped turn 2, the agent's history
    was clean but list_conversation_files still listed turn 2's upload and the script its run
    wrote, because the file store keys a conversation by the request's threadId, which the rewind
    never touched. A file the edited message attaches again stays listed."""
    import json
    import time

    from agent_runtime import file_store
    from agent_runtime.langchain_file_tools import list_conversation_files_tool

    agent = Agent(monkeypatch)
    inner = agent.stream

    def stream(query, **kw):
        n = len(agent.seen) + 1
        file_store.create_output_file(f"turn{n}_output.py", "print(1)\n")
        yield from inner(query, **kw)

    monkeypatch.setattr(acs, "stream_agent_query_events", stream)
    token = file_store.set_session("conv")
    try:
        a = file_store.create_output_file("a.png", "x")["file_id"]
        agent.turn("one", files=[a])
        time.sleep(0.02)
        b = file_store.create_output_file("towns.csv", "x")["file_id"]
        c = file_store.create_output_file("keep_me.csv", "x")["file_id"]
        agent.turn("two", files=[b, c])
        time.sleep(0.02)
        agent.turn("two, edited", files=[c], rewind_to=1)

        listed = sorted(f["filename"] for f in json.loads(list_conversation_files_tool())["files"])
        assert listed == ["a.png", "keep_me.csv", "turn1_output.py", "turn3_output.py"], listed
        # And code that names the file by its filename does not stage the dropped one.
        assert file_store.find_files("towns.csv", include_unowned=False) == []
        # A download link printed in the dropped answer still resolves for its owner.
        assert file_store.get_file_record(b) is not None
    finally:
        file_store.reset_session(token)


def test_the_refusal_is_not_logged_as_an_error(caplog):
    """An expected refusal is the caller's request being declined, not a server fault."""
    import logging

    from api import server

    with caplog.at_level(logging.INFO):
        server._log_chat_validation(rewind.RewindRefused("no", "not_recorded"))
        server._log_chat_validation(ValueError("bad field"))
    levels = {r.getMessage(): r.levelno for r in caplog.records}
    assert any(lvl == logging.INFO and "no" in msg for msg, lvl in levels.items())
    assert any(lvl == logging.ERROR and "bad field" in msg for msg, lvl in levels.items())
