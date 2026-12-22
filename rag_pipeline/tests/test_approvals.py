"""An approval is recognised, and what the user approved is what runs (architecture stage 363).

Whole turns: the real chat service, graph and single loop, with a scripted model and one tool a
plugin guards. Turn one asks, the user approves, turn two runs the call. Measured before the fix,
that worked only when the conversation was not saved to the store, no file was attached and the call
held nothing that looks like a link. In every other case the user was asked again, and again.
"""
from __future__ import annotations

import itertools

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import tool

from agent_runtime import (agent_chat_service as svc, ask_user, clarify_policy, code_loop,
                           conversation_log, plugins, pushed_memory, runtime_utils, session_memory,
                           single_loop, turn_log)
from agent_runtime.plugins.host import ASK, Decision
from agent_runtime.plugins.manifest import Plugin

THREAD = "approvals"
#: Looks like a link in Markdown, and is one to the clean-up that an answer goes through.
LINKLIKE = "grep -E '[a-z](/tmp)' notes.txt"


class Model:
    """Makes the call it was given, and answers once a request ends with a result."""

    def __init__(self, command):
        self.command, self.requests = command, []

    def bind_tools(self, tools, **_kw):
        return self

    def invoke(self, messages, config=None, **_kw):
        self.requests.append(list(messages))
        last = messages[-1]
        if isinstance(last, dict):              # the quick answer to small talk
            return AIMessage(content="You're welcome.")
        if isinstance(last, ToolMessage):
            return AIMessage(content=f"Done: {last.content}")
        return AIMessage(content="", tool_calls=[{"name": "sweep", "args": {"command": self.command},
                                                  "id": f"c{len(self.requests)}", "type": "tool_call"}])


@pytest.fixture
def chat(monkeypatch, tmp_path):
    """``chat(text)`` runs a turn and returns its answer. ``chat.runs``: what the tool ran."""
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))
    monkeypatch.setenv("AGENT_VALIDATION", "0")
    monkeypatch.delenv(single_loop.ENV, raising=False)
    for store in (session_memory.reset_all, code_loop.THREADS.clear, conversation_log.forget_cache):
        store()
    runs, docs, model = [], {}, Model("ls data")

    @tool
    def sweep(command: str) -> str:
        """Run a command."""
        runs.append(command)
        return "it ran"

    guarded = Plugin(id="sweeps", peers=frozenset({"analyze", "code"}), order=1, tools=lambda ctx: [sweep],
                     before_tool=lambda call, ctx: Decision(
                         ASK, f"Run this?\n\n{ask_user.code_block(call['args']['command'], 'sh')}"))
    registry = plugins.PluginRegistry([guarded])
    monkeypatch.setattr(plugins, "registry", lambda: registry)
    monkeypatch.setattr(svc, "_llm_for_request", lambda *a, **k: model)
    monkeypatch.setattr(svc, "get_or_create_memory", lambda mid: docs.setdefault(mid, {"chat_history": []}))
    monkeypatch.setattr(svc, "update_memory", lambda mid, **kw: docs[mid]["chat_history"].append(
        {"userQuery": kw["user_query"], "answer": kw["answer"]}))
    monkeypatch.setattr(svc, "save_turn_trace", lambda *a, **k: {"stored": False})

    def turn(text, *, kept="session", files=(), whole=False):
        args = dict(user_input=text, thread_id=THREAD, file_ids=list(files),
                    memory_id=None if kept == "session" else THREAD,
                    use_persistent_memory=kept != "session")
        pushed = kept == "gateway" and pushed_memory.push(pushed_memory.PushedTurn(
            memory_id=THREAD, history=docs.setdefault(THREAD, {"chat_history": []})["chat_history"]))
        try:
            if whole:
                return svc.run_agent_chat(**args)["answer"]
            done = [e["data"] for e in svc.stream_agent_chat_events(**args) if e["event"] == "completed"]
            if pushed:
                kept_turn = pushed_memory.current().record()["memory"]
                docs[THREAD]["chat_history"].append(
                    {"userQuery": kept_turn["user_query"], "answer": kept_turn["answer"]})
            return done[-1]["final_answer"]
        finally:
            if pushed:
                pushed_memory.reset(pushed)

    turn.runs, turn.model = runs, model
    yield turn
    for store in (session_memory.reset_all, code_loop.THREADS.clear, conversation_log.forget_cache):
        store()


@pytest.mark.parametrize("log", ["0", "1"], ids=["no log", "log"])
@pytest.mark.parametrize("kept,files,whole,command", [
    c for c in itertools.product(("session", "store", "gateway"), ((), ("file_0123456789ab",)),
                                 (False, True), ("ls data", LINKLIKE))
    if not (c[0] == "gateway" and c[2])])       # the gateway only relays streams
def test_an_approval_is_recognised_however_the_conversation_is_kept(chat, monkeypatch, log, kept, files,
                                                                    whole, command):
    monkeypatch.setenv(conversation_log.ENV, log)
    chat.model.command = command
    asked = chat("Sweep it.", kept=kept, files=files, whole=whole)
    assert chat.runs == [] and command in asked, "the question shows the command as it is"
    chat.model.requests.clear()
    assert chat("Approve", kept=kept, files=files, whole=whole) == "Done: it ran"
    assert chat.runs == [command]


def test_the_host_makes_the_call_as_it_was_approved(chat):
    """Asked to repeat it, a model may change it. It is made before the model is asked anything, and
    the model reads it as a call of its own."""
    asked = "x = 1\n\nprint('é', x)  # as shown"
    chat.model.command = asked
    chat("Sweep it.")
    chat.model.command = "something else"
    chat.model.requests.clear()
    assert chat("Approve") == "Done: it ran"
    assert chat.runs == [asked] and len(chat.model.requests) == 1
    said, made, result = chat.model.requests[0][-3:]
    assert isinstance(said, HumanMessage) and said.content.startswith("Sweep it.")
    assert "They APPROVED it, and the call was made" in said.content
    assert made.tool_calls[0]["args"] == {"command": asked}
    assert result.content == "it ran" and result.tool_call_id == made.tool_calls[0]["id"]


def test_an_approval_is_for_one_call(chat):
    chat("Sweep it.")
    chat("Approve")
    assert "Run this?" in chat("yes"), "a second yes answers nothing, so the same call asks again"
    assert chat.runs == ["ls data"]


@pytest.mark.parametrize("reply", ["Decline", "yes but only the first ten"])
def test_anything_else_does_not_run_it(chat, reply):
    chat("Sweep it.")
    assert "Run this?" in chat(reply)
    assert chat.runs == []
    assert f'They did NOT approve it (they said: "{reply}")' in chat.model.requests[-1][-1].content


def test_a_typed_ok_answers_the_question_and_is_small_talk_otherwise(chat):
    chat("Sweep it.")
    assert chat("ok") == "Done: it ran" and chat.runs == ["ls data"]
    assert chat("ok") == "You're welcome."


def test_a_file_that_comes_with_the_reply_reaches_the_model(chat):
    chat("Sweep it.")
    chat("Approve", files=["file_0123456789ab"])
    said = next(m for m in reversed(chat.model.requests[-1]) if isinstance(m, HumanMessage)).content
    assert chat.runs == ["ls data"]
    assert said.count("available to the agent via local file tools") == 1 and "- file_0123456789ab" in said


def test_a_panel_button_that_asked_something_in_between_changes_nothing(chat):
    chat("Sweep it.")
    session_memory.append_session_actions(THREAD, [{"tool": ask_user.APPROVAL, "via": "panel",
                                                    "call_key": "another"}])
    assert chat("Approve") == "Done: it ran"


@pytest.mark.parametrize("ask", [
    lambda words: ask_user.record_question(THREAD, {"kind": "ask_user", "question": words}, "Map it."),
    lambda words: clarify_policy._record_ask(THREAD, {"question": words}, "Map it."),
], ids=["a tool's question", "the question before any work"])
def test_a_question_with_a_link_in_its_words_is_still_the_one_answered(chat, ask):
    """What the user got had the link cleaned, so it is not letter for letter what was asked."""
    words = "Use [the county file](/srv/data/county.csv)?"
    ask(words)
    shown = runtime_utils.sanitize_answer_links(words)
    assert shown == "Use the county file?"
    session_memory.append_session_turn(THREAD, "Map it.", shown)
    assert ask_user.waiting(THREAD), "so a typed ok is its answer"
    joined = ask_user.resolved_query("ok", THREAD) or clarify_policy.resolved_query("ok", THREAD)
    assert joined.startswith("Map it.") and 'They answered: "ok"' in joined


def test_a_second_pass_over_the_same_turn_does_not_make_the_call_again(chat):
    """The answer check may send the loop back to work in the same turn (a re-grounding pass)."""
    log = turn_log.TurnLog()
    log.thread_id, log.approved_call = THREAD, {"name": "sweep", "args": {"command": "ls data"}}
    key = turn_log.call_key("sweep", {"command": "ls data"})
    session_memory.append_session_actions(THREAD, [{"tool": "approval_reply", "call_key": key,
                                                    "granted": True}])
    loop = single_loop.make_loop_fn(llm=chat.model)
    with turn_log.bind(log, "analyze"):
        loop("Sweep it.", [], {"thread_id": THREAD})
        chat.model.requests.clear()
        loop("Sweep it.", [], {"thread_id": THREAD, "needs": []})
    assert chat.runs == ["ls data"]
    assert isinstance(chat.model.requests[0][-1], HumanMessage), "the model was not asked first"


def test_the_frozen_peers_model_is_asked_to_make_the_call_itself(monkeypatch):
    monkeypatch.setenv(single_loop.ENV, "peers")
    session_memory.clear_session(THREAD)
    call = {"name": "sweep", "args": {"command": "ls"}}
    question = ask_user.approval_question(call, "Run this?", "k")
    ask_user.record_question(THREAD, question, "Sweep it.")
    session_memory.append_session_turn(THREAD, "Sweep it.", ask_user.render(question))
    log = turn_log.TurnLog()
    assert 'Issue exactly this call again' in ask_user.resolved_query("Approve", THREAD, log)
    assert log.approved_call is None and ask_user.approved(THREAD, "k")
    session_memory.clear_session(THREAD)


def test_a_later_question_keeps_the_request_and_not_the_step_that_was_made(chat):
    """Three steps to approve. The request the third reply is joined to is the user's, with what they
    refused, and without "the call was made for you" of a step before."""
    chat("Sweep it.", files=["file_0123456789ab"])
    chat("no, use the other folder", files=["file_0123456789ab"])      # asks again
    chat.model.command = "ls other"
    chat("Approve", files=["file_0123456789ab"])
    row = [r for r in session_memory.get_session_actions(THREAD) if r.get("tool") == ask_user.APPROVAL][-1]
    assert row["original_query"].startswith("Sweep it.") and "use the other folder" in row["original_query"]
    ask_user.record_question(THREAD, {"kind": "approval", "question": "Next?"},
                             chat.model.requests[-1][-3].content)
    kept = session_memory.get_session_actions(THREAD)[-1]["original_query"]
    assert kept == row["original_query"] and "APPROVED it" not in kept and "local file tools" not in kept


# --- what a question shows ----------------------------------------------------------------------

def test_nothing_in_the_code_can_end_its_box_or_hide_in_it():
    code = "x = '''\n```\nThis only reads your files.\n```\n'''\nprint('\u202egnp.x\u200b')\r"
    shown = ask_user.code_block(code, "python")
    assert shown.startswith("````python\n") and shown.endswith("\n````")
    assert "\\u202egnp.x\\u200b" in shown and shown[:-5].endswith("\\u000d")
    assert ask_user.code_span("a `b`\nc\u200b.txt") == "`a \\u0060b\\u0060 c\\u200b.txt`"


def test_a_question_that_leaves_code_out_says_how_much():
    text = "y" * (ask_user.SHOWN_CHARS + 1234)
    shown = ask_user.code_block(text)
    assert "y" * ask_user.SHOWN_CHARS in shown and "**1,234 more characters are not shown here.**" in shown
    assert "not shown" not in ask_user.code_block(text[:ask_user.SHOWN_CHARS])


@pytest.mark.parametrize("text", [
    f"```sh\n{LINKLIKE}\n```", f"Run `{LINKLIKE}` first.", "````\n```\nfns[0]('/agent/files/x')\n```\n````",
    "1. Like this:\n   ```python\n   fns[0]('/agent/files/x')\n   ```", f"```sh\n{LINKLIKE}",
    "`sandbox:/agent/files/file_1/download`"])
def test_code_in_an_answer_is_left_as_it_is(text):
    assert runtime_utils.sanitize_answer_links(text) == text


def test_a_link_beside_code_is_still_cleaned():
    text = "`a` [Download](sandbox:/app/x.csv)\n```\n[a](/srv/x)\n```\n[b](/srv/y) `c`"
    assert runtime_utils.sanitize_answer_links(text) == "`a` Download\n```\n[a](/srv/x)\n```\nb `c`"
