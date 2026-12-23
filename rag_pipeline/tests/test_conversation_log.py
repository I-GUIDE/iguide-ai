"""A conversation's durable log, and the stores that write through it (stage 135).

The claim under test is the plan's: a conversation continued after the agent process restarts
sends the model the same history it would have sent without the restart. The restart here is
every process-local store emptied, with only the log's files left.
"""
from __future__ import annotations

import json
import os
import time
from typing import Any, Dict, List

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.messages.utils import convert_to_openai_messages
from langchain_core.tools import tool

from agent_runtime import code_loop, conversation_log as clog, executor_factory as ef, session_memory, turn_log
from agent_runtime.code_loop import OwnPeerSession


@pytest.fixture(autouse=True)
def _store(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path))
    monkeypatch.setenv(clog.ENV, "1")
    _restart()
    yield
    _restart()


def _restart() -> None:
    """What a restart leaves: the files. Every process-local store and derived view is gone."""
    code_loop.THREADS.clear()
    code_loop.COMPACTIONS.clear()
    code_loop.SPILLS.clear()
    session_memory.reset_all()
    clog.forget_cache()


def _events(conversation: str) -> List[Dict[str, Any]]:
    path = clog.path_for(conversation)
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


# --- the log itself -----------------------------------------------------------------------------

def test_it_is_off_unless_switched_on(monkeypatch, tmp_path):
    monkeypatch.delenv(clog.ENV)
    assert clog.append("c", "turn", {"userQuery": "q", "answer": "a"}) is False
    code_loop.THREADS.put("c::single", [HumanMessage(content="q", id="h1")])
    session_memory.append_session_turn("c", "q", "a")
    assert not (tmp_path / clog.DIRECTORY).exists()
    assert clog.view("c") is None
    # ... and the stores are what they were: memory, lost at a restart.
    assert len(code_loop.THREADS.get("c::single")) == 1
    _restart()
    assert code_loop.THREADS.get("c::single") == [] and session_memory.get_session_history("c") == []


@pytest.mark.parametrize("key,expected", [
    ("abc::single", ("abc", "single")), ("abc", ("abc", "")), ("", ("", "")), (None, ("", "")),
    ("abc@u-0123456789abcdef::sub-reader-1", ("abc@u-0123456789abcdef", "sub-reader-1")),
    ("a::b::code", ("a::b", "code")),       # a client's own "::" stays in the conversation's id
])
def test_a_thread_key_names_a_conversation_and_a_stream(key, expected):
    assert clog.split(key) == expected


def test_a_log_is_one_file_per_conversation_named_by_a_digest(tmp_path):
    clog.append("thread-1@u-aaaa", "turn", {"userQuery": "q", "answer": "a"})
    clog.append("thread-1@u-bbbb", "turn", {"userQuery": "q", "answer": "a"})
    names = sorted(p.name for p in (tmp_path / clog.DIRECTORY).iterdir())
    # The same client id under two owners is two logs, and neither name holds the id.
    assert len(names) == 2 and all("thread-1" not in n and n.endswith(".jsonl") for n in names)
    assert oct((tmp_path / clog.DIRECTORY / names[0]).stat().st_mode & 0o777) == "0o600"


def test_the_views_are_derived_from_the_events_in_order():
    clog.append("c", "turn", {"userQuery": "q1", "answer": "a1"})
    clog.append("c", "files", {"ids": ["file_1", "file_2"]})
    clog.append("c", "files", {"ids": ["file_2", "file_3"]})
    clog.append("c", "actions", {"rows": [{"tool": "t", "args": {"x": 1}}]})
    clog.append("c", "spill", {"call_id": "call_1", "file_id": "file_9", "filename": "r.txt"}, stream="single")
    clog.append("c", "compaction", {"replaced": {"m1": "short"}, "elided": ["m2"], "digest": "D", "events": 2},
                stream="single")
    clog.append("c", "something-from-a-later-version", {"x": 1})
    v = clog.view("c")
    assert v.turns == [{"userQuery": "q1", "answer": "a1"}]
    assert v.files == ["file_1", "file_2", "file_3"]
    assert v.actions == [{"tool": "t", "args": {"x": 1}}]
    assert v.streams["single"].spills == {"call_1": {"file_id": "file_9", "filename": "r.txt"}}
    assert v.streams["single"].compaction == {"replaced": {"m1": "short"}, "elided": ["m2"],
                                              "digest": "D", "events": 2}
    assert v.events == 7
    clog.append("c", "cleared")
    v = clog.view("c")
    assert (v.turns, v.files, v.actions) == ([], [], [])
    assert v.streams["single"].compaction["events"] == 2        # a loop thread is not session memory


def test_a_line_cut_short_by_a_kill_and_a_line_that_is_not_json_are_skipped():
    clog.append("c", "turn", {"userQuery": "q1", "answer": "a1"})
    with clog.path_for("c").open("ab") as fh:
        fh.write(b"not json at all\n")
        fh.write(b'{"v": 1, "kind": "turn", "userQuery": "q2", "answer": "a2"}\n')
        fh.write(b'{"v": 1, "kind": "turn", "userQuery": "q3", "ans')      # the process died here
    assert [t["userQuery"] for t in clog.view("c").turns] == ["q1", "q2"]
    # The next process appends after the torn line. It stays unreadable; what follows is read.
    with clog.path_for("c").open("ab") as fh:
        fh.write(b"\n")
    clog.append("c", "turn", {"userQuery": "q4", "answer": "a4"})
    assert [t["userQuery"] for t in clog.view("c").turns] == ["q1", "q2", "q4"]


def test_a_read_applies_only_what_was_written_since_the_last(monkeypatch):
    applied = []
    real = clog._apply
    monkeypatch.setattr(clog, "_apply", lambda view, event: (applied.append(event["kind"]), real(view, event))[1])
    clog.append("c", "turn", {"userQuery": "q1", "answer": "a1"})
    clog.view("c"); clog.view("c")
    clog.append("c", "turn", {"userQuery": "q2", "answer": "a2"})
    assert len(clog.view("c").turns) == 2
    assert applied == ["turn", "turn"]            # each event once, however often it is read


def test_a_log_that_cannot_be_written_or_read_never_costs_the_turn(monkeypatch):
    def broken():
        raise OSError("disk is gone")

    monkeypatch.setattr(clog, "_root", broken)
    assert clog.append("c", "turn", {"userQuery": "q", "answer": "a"}) is False
    assert clog.view("c") is None
    # The stores go on from memory, as they did before there was a log.
    code_loop.THREADS.put("c::single", [HumanMessage(content="q", id="h1")])
    session_memory.append_session_turn("c", "q", "a")
    assert len(code_loop.THREADS.get("c::single")) == 1
    assert session_memory.get_session_history("c") == [{"userQuery": "q", "answer": "a"}]


def test_old_logs_are_swept_and_a_deleted_conversation_takes_its_log(monkeypatch):
    clog.append("old", "turn", {"userQuery": "q", "answer": "a"})
    clog.append("new", "turn", {"userQuery": "q", "answer": "a"})
    old = time.time() - 31 * 86400
    os.utime(clog.path_for("old"), (old, old))
    assert clog.sweep() == 1
    assert not clog.path_for("old").exists() and clog.path_for("new").exists()
    monkeypatch.setenv(clog.TTL_ENV, "0")         # 0 keeps them for ever
    os.utime(clog.path_for("new"), (old, old))
    assert clog.sweep() == 0
    assert clog.delete("new") is True and clog.view("new") is None
    assert clog.delete("new") is False


# --- a loop thread's history --------------------------------------------------------------------

def _history() -> List[Any]:
    return [
        HumanMessage(content="reminder", id="h0", additional_kwargs={code_loop.REMINDER_KEY: True}),
        HumanMessage(content="where is Urbana", id="h1"),
        AIMessage(content="", id="a1", name="code_agent",
                  tool_calls=[{"name": "geocode", "args": {"places": ["Urbana"]}, "id": "call_1",
                               "type": "tool_call"}],
                  additional_kwargs={"reasoning_content": "look it up"},
                  usage_metadata={"input_tokens": 3, "output_tokens": 4, "total_tokens": 7}),
        ToolMessage(content='{"ok": true, "lat": 40.1}', tool_call_id="call_1", name="geocode", id="t1"),
        AIMessage(content="Urbana is at 40.1.", id="a2", name="code_agent"),
    ]


def test_a_history_comes_back_as_it_was_stored():
    stored = _history()
    code_loop.THREADS.put("c::single", stored)
    _restart()
    back = code_loop.THREADS.get("c::single")
    assert back == stored                                           # ids, names, markers, calls
    assert convert_to_openai_messages(back) == convert_to_openai_messages(stored)   # and the wire
    assert code_loop._is_marked(back[0], code_loop.REMINDER_KEY)
    assert code_loop.THREADS.get("c::code") == []                   # another stream of the same conversation


def test_a_run_appends_only_what_it_added():
    stored = _history()
    code_loop.THREADS.put("c::single", stored[:2])
    code_loop.THREADS.put("c::single", stored)
    code_loop.THREADS.put("c::single", stored)                      # nothing new: nothing written
    kinds = [(e["kind"], len(e["messages"])) for e in _events("c")]
    assert kinds == [("messages", 2), ("messages", 3)]


def test_a_history_that_does_not_extend_the_log_replaces_it():
    stored = _history()
    code_loop.THREADS.put("c::single", stored)
    other = [HumanMessage(content="a different beginning", id="x1")]
    code_loop.THREADS.put("c::single", other)
    assert [e["kind"] for e in _events("c")] == ["messages", "reset"]
    _restart()
    assert code_loop.THREADS.get("c::single") == other


def test_memory_wins_only_when_it_is_the_log_and_more(monkeypatch):
    stored = _history()
    code_loop.THREADS.put("c::single", stored[:2])
    # A run whose write failed: memory has it, the log does not.
    with monkeypatch.context() as m:
        m.setattr(clog, "save_messages", lambda key, messages: None)
        code_loop.THREADS.put("c::single", stored)
    assert len(clog.view("c").streams["single"].messages) == 2
    assert len(code_loop.THREADS.get("c::single")) == 5
    # Another worker served the next turn: the log is ahead of this process's memory.
    code_loop.THREADS.put("c::single", stored)                      # the log catches up to five
    from langchain_core.messages import messages_to_dict

    clog.append("c", "messages", {"messages": messages_to_dict([HumanMessage(content="next", id="h9")])},
                stream="single")
    assert [m.id for m in code_loop.THREADS.get("c::single")][-1] == "h9"


# --- the same request after a restart ------------------------------------------------------------

class _Fake(GenericFakeChatModel):
    model_name: str = "deepseek-v4-flash"
    seen: List[List[Any]] = []

    def bind_tools(self, tools, **kwargs):  # noqa: ANN001, ANN003
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):  # noqa: ANN001
        _Fake.seen.append(list(messages))
        return super()._generate(messages, stop=stop, run_manager=run_manager, **kwargs)


@tool
def big(n: int) -> str:
    """Returns a large result."""
    return json.dumps({"ok": True, "n": n, "rows": "r" * 3000})


def _conversation(monkeypatch, *, restart_between_turns: bool, turns: int = 8,
                  budget: int = 4_000) -> Dict[str, Any]:
    """*turns* turns on one thread, each a tool call with a long result and an answer, under the
    stable context with a budget small enough to compact. Returns every request as sent."""
    from agent_runtime import file_store

    saves: List[str] = []

    def save(name, content, overwrite=False):  # noqa: ANN001
        saves.append(name)
        return {"file_id": "file_" + name[-14:-4].rjust(12, "0")[-12:], "filename": name}

    monkeypatch.setattr(file_store, "create_output_file", save)
    monkeypatch.setenv(code_loop.CONTEXT_ENV, "stable")
    monkeypatch.setenv(ef.CONTEXT_BUDGET_ENV, str(budget))
    monkeypatch.setenv(code_loop.INLINE_CHARS_ENV, "1200")
    _Fake.seen = []
    for i in range(turns):
        replies = [AIMessage(content="", tool_calls=[{"name": "big", "args": {"n": i}, "id": f"call_{100 + i}",
                                                      "type": "tool_call"}]),
                   AIMessage(content=f"answer {i}")]
        session = OwnPeerSession(_Fake(messages=iter(replies)), [big], "SYSTEM", "conv::single")
        with turn_log.bind(turn_log.new_log(), "code", f"plan for turn {i}"):
            session.run(f"question {i}")
        if restart_between_turns:
            _restart()
    return {"requests": [convert_to_openai_messages(r) for r in _Fake.seen], "saves": saves,
            "compactions": code_loop.COMPACTIONS.get("conv::single").events}


def test_the_model_is_sent_the_same_requests_with_a_restart_between_every_turn(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "a"))
    straight = _conversation(monkeypatch, restart_between_turns=False)
    _restart()
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "b"))
    restarted = _conversation(monkeypatch, restart_between_turns=True)
    assert len(straight["requests"]) == 16
    assert restarted["requests"] == straight["requests"]
    # The scenario exercised what a restart could have lost: a compaction, and long results
    # pointed at by file. Each long result was saved once, not again by each new process.
    assert straight["compactions"] >= 1 and restarted["compactions"] == straight["compactions"]
    assert restarted["saves"] == straight["saves"] and len(set(straight["saves"])) == 8
    assert any("pruned at compaction" in json.dumps(r) or code_loop.DIGEST_HEADER in json.dumps(r)
               for r in straight["requests"])
    assert any("file_" in json.dumps(r) for r in straight["requests"])


def test_without_the_log_a_restart_starts_the_thread_over(monkeypatch):
    monkeypatch.delenv(clog.ENV)
    straight = _conversation(monkeypatch, restart_between_turns=False, turns=3, budget=10_000_000)
    _restart()
    restarted = _conversation(monkeypatch, restart_between_turns=True, turns=3, budget=10_000_000)
    assert restarted["requests"][:2] == straight["requests"][:2]      # the first turn is the same
    assert restarted["requests"][2] != straight["requests"][2]
    # The third turn's first request, restarted: the system message, the brief and the question.
    assert [m["role"] for m in restarted["requests"][4]] == ["system", "user", "user"]


# --- session memory ------------------------------------------------------------------------------

def test_turns_files_and_the_ledger_survive_a_restart():
    session_memory.append_session_turn("c", "q1", "a1")
    session_memory.append_session_turn("c", "q2", "a2")
    session_memory.append_session_files("c", ["file_1", "file_2"])
    session_memory.append_session_files("c", ["file_2"])               # nothing new: no event
    session_memory.append_session_actions("c", [{"tool": "admin_boundary", "file_id": "file_3"}])
    assert [e["kind"] for e in _events("c")] == ["turn", "turn", "files", "actions"]
    _restart()
    assert session_memory.get_session_history("c") == [{"userQuery": "q1", "answer": "a1"},
                                                       {"userQuery": "q2", "answer": "a2"}]
    assert session_memory.get_session_files("c") == ["file_1", "file_2"]
    assert session_memory.get_session_actions("c") == [{"tool": "admin_boundary", "file_id": "file_3"}]
    assert session_memory.build_session_memory_doc("c") == {
        "chat_history": [{"userQuery": "q1", "answer": "a1"}, {"userQuery": "q2", "answer": "a2"}]}


def test_the_log_is_read_under_the_bounds_memory_has(monkeypatch):
    monkeypatch.setenv("AGENT_SESSION_MEMORY_MAX_TURNS", "3")
    monkeypatch.setenv("AGENT_SESSION_MEMORY_MAX_ACTIONS", "2")
    for i in range(6):
        session_memory.append_session_turn("c", f"q{i}", f"a{i}")
        session_memory.append_session_actions("c", [{"tool": f"t{i}"}])
    before = (session_memory.get_session_history("c"), session_memory.get_session_actions("c"))
    _restart()
    assert (session_memory.get_session_history("c"), session_memory.get_session_actions("c")) == before
    assert [t["userQuery"] for t in before[0]] == ["q3", "q4", "q5"] and len(before[1]) == 2


def test_a_turn_another_worker_served_is_seen_and_a_missed_write_is_not_lost(monkeypatch):
    session_memory.append_session_turn("c", "q1", "a1")
    # Another worker appended the next turn to the same log.
    clog.append("c", "turn", {"userQuery": "q2", "answer": "a2"})
    assert [t["userQuery"] for t in session_memory.get_session_history("c")] == ["q1", "q2"]
    # A write this process could not make: memory holds more than the log, so memory answers.
    with monkeypatch.context() as m:
        m.setattr(session_memory, "_log", lambda *a, **k: None)
        session_memory.append_session_turn("d", "q1", "a1")
    clog.append("d", "files", {"ids": ["file_1"]})
    assert session_memory.get_session_history("d") == [{"userQuery": "q1", "answer": "a1"}]


def test_clearing_a_session_clears_it_in_the_log_too():
    session_memory.append_session_turn("c", "q1", "a1")
    session_memory.append_session_files("c", ["file_1"])
    session_memory.clear_session("c")
    _restart()
    assert session_memory.get_session_history("c") == [] and session_memory.get_session_files("c") == []
    session_memory.append_session_turn("c", "q2", "a2")
    _restart()
    assert session_memory.get_session_history("c") == [{"userQuery": "q2", "answer": "a2"}]


# --- deleting a conversation ---------------------------------------------------------------------

def test_deleting_a_conversation_reports_the_thread_it_ran_under(monkeypatch):
    from rag_pipeline import memory_module as mm

    class Client:
        def delete_by_query(self, **kwargs):
            return {"deleted": 2}

        def index(self, **kwargs):
            return {}

    monkeypatch.setattr(mm, "_get_opensearch_client", lambda: Client())
    monkeypatch.setattr(mm, "_raw_memory", lambda memory_id: {"threadId": "thread-9", "owner_id": "u"})
    assert mm.delete_conversation("m1") == {"deleted": True, "traces": 2, "threadId": "thread-9"}
    monkeypatch.setattr(mm, "_raw_memory", lambda memory_id: None)
    assert mm.delete_conversation("m1") == {"deleted": False, "traces": 2}


# --- a question and an approval across a restart (stage 245) -----------------------------------

def test_a_turn_stopped_at_a_question_resumes_after_a_restart():
    """plugin-system-plan.md, Phase 1, "Done when": "a turn stopped at a question resumes after a
    server restart". The question is the turn's answer and a ledger row (ask_user.record_question);
    both go through the log, so after a restart the reply is still joined to the request it
    answers, and an approval granted then is still bound to exactly its call."""
    from agent_runtime import ask_user

    question = {"question": "Which Springfield?", "options": [{"label": "Illinois"}, {"label": "Missouri"}]}
    session_memory.append_session_turn("c", "Population of Springfield", ask_user.render(question))
    ask_user.record_question("c", question, "Population of Springfield")
    _restart()
    joined = ask_user.resolved_query("Illinois", "c")
    assert joined is not None and joined.startswith("Population of Springfield")
    assert 'You asked the user: "Which Springfield?" They answered: "Illinois"' in joined

    approval = ask_user.approval_question({"name": "embed_zones", "args": {"max_tiles": 5000}},
                                          "5000 tiles costs credits.", "embed_zones\x00{\"max_tiles\": 5000}")
    session_memory.append_session_turn("c", "Embed every tract", ask_user.render(approval))
    ask_user.record_question("c", approval, "Embed every tract")
    _restart()
    assert "They APPROVED it" in ask_user.resolved_query("yes", "c")
    _restart()
    assert ask_user.approved("c", "embed_zones\x00{\"max_tiles\": 5000}"), "the grant survives too"
    assert not ask_user.approved("c", "embed_zones\x00{\"max_tiles\": 9000}")


def test_few_conversations_stay_in_memory_and_none_is_lost(monkeypatch):
    """Stage 395. Everybody's long conversations took up to 1.7 GB in a process that nobody restarted."""
    monkeypatch.setattr(clog, "KEPT_IN_MEMORY", 3)
    for i in range(8):
        code_loop.THREADS.put(f"c{i}::single", _history())
    assert len(code_loop.THREADS._threads) == 3
    assert [len(code_loop.THREADS.get(f"c{i}::single")) for i in range(8)] == [len(_history())] * 8
    assert len(clog._VIEWS) == 3
    monkeypatch.delenv(clog.ENV)                 # without the log, memory is all there is
    store = code_loop.ThreadStore(max_threads=5)
    for i in range(8):
        store.put(f"m{i}::single", _history())
    assert len(store._threads) == 5
