"""The engine asks the agent it changed, and the admin (architecture stage 348, ``agent_runtime/admin_ask.py``).

The engine here is the real one, the agent's own loop with a scripted model, and the changed agent is a
process started from the engine's files, as a try's is: a small Flask app that finds the plugins in its
own tree and answers as the chat page's server does. Under test: that the engine learns what using its
change shows (used, not used, does not start, falls over, never ends), that the agent is started again
exactly when its code changed and leaves nothing, that a question reaches the admin and its answer the
next round, and that what the admin says while the run works is heard wherever the run stands.
"""
from __future__ import annotations

import json
import types

import pytest
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from agent_runtime import admin_ask, admin_engine as ae, admin_gate, admin_run as ar, admin_try, turn_control
from rag_pipeline.tests import test_admin_try as trying
from rag_pipeline.tests.test_admin_engine import ENTRY, ScriptedModel, _call
from rag_pipeline.tests.test_admin_run import PLUGIN, git
from rag_pipeline.tests.test_admin_run_goes_on import (INIT, TEST, cut, grade, grades,  # noqa: F401
                                                       next_server, until)
from rag_pipeline.tests.test_admin_try import pytestmark, source  # noqa: F401

AGENT = '''import importlib, json, os, pathlib, time
from flask import Flask, Response, jsonify, request
app = Flask(__name__)
PLUGINS = {p.parent.name: importlib.import_module(f"agent_runtime.plugins.packages.{p.parent.name}")
           for p in pathlib.Path("agent_runtime/plugins/packages").glob("*/__init__.py")}

@app.route("/health")
def health():
    return "ok"

@app.route("/agent/tool-installs/<name>", methods=["PUT"])
def switch(name):
    return jsonify(ok=True)

@app.route("/agent/plugins")
def plugins():
    return jsonify(plugins=[{"id": name, "state": "on", "tools": ["double"]} for name in ("old", *PLUGINS)])

@app.route("/agent/files/upload", methods=["POST"])
def upload():
    return jsonify(files=[{"file_id": f"{request.form['threadId']}/{f.filename}/{len(f.read())}"}
                          for f in request.files.getlist("files")])

def event(name, **data):
    return f"event: {name}\\ndata: {json.dumps(data)}\\n\\n"

@app.route("/agent/chat/stream", methods=["POST"])
def chat():
    body = request.get_json()
    said = body.pop("userQuery")

    def answer():
        yield ": one moment\\n\\n"
        while said == "wait":
            time.sleep(0.1)
            yield ": still at it\\n\\n"
        if said == "fall over":
            print("the last thing it printed", flush=True)
            os._exit(3)
        if said.startswith("double "):
            for name in ("analysis", "agent_trace"):          # everything is sent twice, as the real one does
                yield event(name, type="tool_call", detail={"name": "double", "args": {"x": said[7:]}})
                try:
                    detail = {"content": str(PLUGINS["doubler"].double(int(said[7:]))), "outcome": "a number"}
                except ValueError as exc:
                    detail = {"content": str(exc), "outcome": "failed: not a number"}
                yield event(name, type="tool_result", detail={"tool_name": "double", **detail})
        if said == "draw":
            yield event("map_layer", id="layer-1", label="Schools", kind="points", url="/x")
        if said == "which":
            yield event("question", question="Which one?", options=[{"label": "This"}, {"label": "That"}])
        yield event("result", answer=json.dumps({"pid": os.getpid(), **body}))
    return Response(answer(), mimetype="text/event-stream")
'''
WRITES = [*(("write_file", {"path": p, "content": t}) for p, t in PLUGIN.items()),
          ("add_architecture_entry", {"text": ENTRY})]


@pytest.fixture(autouse=True)
def the_changed_agent(monkeypatch):
    monkeypatch.setattr(trying, "AGENT", AGENT)          # what ``source`` puts in the repository


def an_engine(*steps):
    """The real engine, whose model takes these steps: ``(tool, arguments)``, words, or a function of what
    the model was sent that answers with either."""
    left, sent, prompts = list(steps), [], []

    class Model(ScriptedModel):
        def _generate(self, messages, stop=None, run_manager=None, **kwargs):  # noqa: ANN001, ANN003
            sent.append(messages)
            step = left.pop(0) if left else "That is all."
            step = step(messages) if callable(step) else step
            calls = [_call(*step, len(sent))] if isinstance(step, tuple) else []
            return ChatResult(generations=[ChatGeneration(message=AIMessage(content="" if calls else step,
                                                                            tool_calls=calls))])

    def engine(work, prompt):
        prompts.append(prompt)
        return ae.agent_engine(work, prompt, llm=Model(messages=iter(())), runner=admin_gate.local_runner)

    engine.left, engine.sent, engine.prompts = left, sent, prompts
    return engine


def a_run(engine, **kw):
    return ar.start("Add a doubler plugin", "admin-1", engine=engine, dry_run=True, **{"background": False, **kw})


def last(sent):
    return json.loads(sent[-1].content)


def of(job, kind):
    return [e for e in ar.events(job["id"]) if e["kind"] == kind]


def tries(job):
    return [e["result"] for e in of(job, "result") if e["name"] == "try_change"]


def ask(message, **more):
    """A step that asks the changed agent, in the conversation of the result before it."""
    return lambda sent: ("try_change", {"message": message, "conversation": last(sent).get("conversation", ""), **more})


def nothing_left():
    return until(lambda: not list(ar._work_root().glob("try-*")))


# --- the changed agent ---------------------------------------------------------------------------

def test_the_engine_uses_what_it_made_before_it_is_done(source):  # noqa: F811
    job = a_run(an_engine(*WRITES, ("try_change", {"message": "double 21"}), "Added it, and the agent uses it."))
    assert job["state"] == "graded", job["error"]
    got, = tries(job)
    assert got["ok"] and got["calls"] == [{"tool": "double", "args": '{"x": "21"}', "ok": True, "result": "42"}]
    assert got["plugins"] == {"doubler": {"state": "on", "tools": ["double"], "used": ["double"]}}, "and only its own"
    assert "unused" not in got and json.loads(got["answer"])["agentDev"] is True, "asked as the page asks"
    assert not of(job, "check"), "it was used, so nothing is said of that at the end"
    tried, = job["tried"]
    assert (tried["message"], tried["tools"]) == ("double 21", ["double"]) and tried["answer"] == got["answer"]
    assert "double 21" in job["pr_preview"], "whoever reviews the change sees it in use"
    assert nothing_left()


def test_what_using_it_shows_that_a_test_does_not(source):  # noqa: F811
    job = a_run(an_engine(*WRITES, ("try_change", {"message": "twice 21, please"}), ask("double trouble"),
                          ask("which"), "Done."))
    ignored, failed, asks = tries(job)
    assert ignored["ok"] and ignored["unused"] == "The agent answered without the tools of doubler."
    assert failed["calls"][0]["ok"] is False and "invalid literal" in failed["calls"][0]["result"]
    assert asks["asked_back"] == {"question": "Which one?", "options": ["This", "That"]}
    assert [t["message"] for t in job["tried"]] == ["twice 21, please", "double trouble", "which"]


def test_the_agent_starts_again_when_its_code_changed_and_only_then(source):  # noqa: F811
    job = a_run(an_engine(
        *WRITES, ("try_change", {"message": "draw", "attach": [TEST]}),
        ("edit_file", {"path": TEST, "old": "double(21) == 42", "new": "double(4) == 8"}),
        lambda sent: ("try_change", {"message": "hello", "conversation": last(sent[:-2])["conversation"]}),
        ("write_file", {"path": INIT, "content": "def double(x):\n    return 2 * x\n"}),
        lambda sent: ("try_change", {"message": "hello", "conversation": last(sent[:-2])["conversation"]}),
        "Done."))
    first, same, anew = tries(job)
    was, then, now = (json.loads(t["answer"]) for t in (first, same, anew))
    assert first["map_layers"] == ["Schools"] and was["fileIds"][0].startswith(f"{first['conversation']}/test_doubler.py/")
    assert then["pid"] == was["pid"] and same["conversation"] == first["conversation"], "a test is not what it runs"
    assert then["mapState"] == {"layers": [{"id": "layer-1", "label": "Schools", "kind": "points", "visible": True}]}, \
        "and its map has what the turn before drew"
    assert now["pid"] != was["pid"] and "ended when the agent was started again" in anew["note"]
    assert now["mapState"] == {"layers": []}
    assert [t["message"] for t in job["tried"]] == ["hello"], "what an earlier version answered shows nothing of this one"
    assert nothing_left()


def test_a_change_the_agent_does_not_start_with_shows_why(source):  # noqa: F811
    slip = {"path": INIT, "content": PLUGIN[INIT] + "raise RuntimeError('a slip in the change')\n"}
    job = a_run(an_engine(*WRITES, ("write_file", slip), ("try_change", {"message": "double 2"}),
                          ("write_file", {"path": INIT, "content": PLUGIN[INIT]}),
                          ("try_change", {"message": "double 2"}), "Done."))
    broken, fine = tries(job)
    assert not broken["ok"] and broken["finding"] == "the agent does not run with this change"
    assert "RuntimeError: a slip in the change" in broken["log"]
    assert fine["ok"] and fine["calls"][0]["result"] == "4", "the same message again is not a repeated call"


def test_a_turn_that_falls_over_or_never_ends_ends_that_agent(source, monkeypatch):  # noqa: F811
    monkeypatch.setattr(admin_ask, "ASK_S", 2)
    job = a_run(an_engine(*WRITES, ("try_change", {"message": "fall over"}), ("try_change", {"message": "wait"}),
                          ("try_change", {"message": "double 3"}), "Done."))
    fell, waited, fine = tries(job)
    assert not fell["ok"] and "the last thing it printed" in fell["log"]
    assert waited["error"] == "TimeoutError: it had not answered after 2 seconds" and fine["ok"]
    assert [t["message"] for t in job["tried"]] == ["double 3"], "only what it answered"


def test_stop_reaches_a_turn_of_the_changed_agent(source):  # noqa: F811
    job = a_run(an_engine(*WRITES, ("try_change", {"message": "wait"})), background=True)
    assert until(lambda: any(e["name"] == "try_change" for s in of(job, "say") for e in s["calls"]))
    assert until(lambda: list(ar._work_root().glob("try-*/run/agent.sock")))
    ar.stop(job["id"], "admin-1")
    assert until(lambda: ar.get(job["id"])["state"] == "stopped", 5) and nothing_left()


def test_what_the_engine_is_reminded_of_at_the_end(source, tmp_path):  # noqa: F811
    job = a_run(an_engine(*WRITES, "Done.", "It has no use of its own."))
    assert [e["text"] for e in of(job, "check")] == [admin_ask.NOT_TRIED], "once"
    work = tmp_path / "clone"
    git(tmp_path, "clone", "-q", "--no-local", str(source[0]), str(work))
    repo = ae.RepoTools(work, scope="core")
    changed = admin_ask.ChangedAgent(repo, ar.Job(id="a", task="t", owner="o"))
    repo.write_file("rag_pipeline/tests/test_more.py", "def test_more():\n    pass\n")
    assert changed.not_tried("") is None, "nothing it runs has changed"
    repo.write_file("agent_runtime/retries.py", "RETRIES = 0\n")
    assert changed.not_tried("") == admin_ask.NOT_TRIED
    changed.asked = admin_ask.MAX_ASKS
    assert changed.not_tried("") is None and "limit" in changed.try_change("hello")["error"]


def test_where_nothing_can_be_tried_the_engine_is_not_told_of_it(source, monkeypatch):  # noqa: F811
    bound = []
    monkeypatch.setattr(ScriptedModel, "bind_tools", lambda self, tools, **k: bound.append(sorted(t.name for t in tools)) or self)
    for reason in ("", "not on this deployment"):
        monkeypatch.setattr(admin_try, "no_place", lambda: reason)
        engine = an_engine(*WRITES, "Done.")
        a_run(engine)
        assert ("try_change" in bound[-1]) is ("try_change" in engine.sent[0][0].content) is (not reason)
        assert "ask_admin" in bound[-1] and "ask_admin" in engine.sent[0][0].content


# --- a question to the admin ---------------------------------------------------------------------

def test_a_question_ends_the_round_and_its_answer_starts_the_next(source):  # noqa: F811
    asked = {"question": "Should it halve too?", "options": ["Yes", "No", "No"], "notes": "Doubling is written, its test is not."}
    engine = an_engine(WRITES[0], ("ask_admin", {"question": "x" * 700}), ("ask_admin", asked), "never reached")
    job = a_run(engine)
    assert job["state"] == "needs_input" and job["error"] == asked["question"] and engine.left == ["never reached"]
    assert job["question"]["options"] == [{"label": "Yes"}, {"label": "No"}]
    event, = of(job, "question")
    assert event["question"] == asked["question"] and event["options"] == ["Yes", "No"]
    assert "+def double" in job["diff"], "what it wrote is kept"

    engine = an_engine(*WRITES[1:], ("try_change", {"message": "double 1"}), "Done.")
    job = ar.follow_up(job["id"], "admin-1", "No", engine=engine, background=False)
    assert job["state"] == "graded" and job["question"] == {}, job["error"]
    assert "You asked the admin:\nShould it halve too?\n\nThe admin says:\nNo\n" in engine.prompts[0]
    assert asked["notes"] in engine.prompts[0]


# --- the admin, while it works -------------------------------------------------------------------

def says(text, then):
    """A step in which the admin says something, and then the engine takes the step ``then``."""
    def step(sent):
        ar.follow_up(ar.current_job().id, "admin-1", text)
        return then
    return step


def test_what_the_admin_says_comes_with_the_next_result(source):  # noqa: F811
    read = ("read_repo_file", {"path": INIT})
    engine = an_engine(*WRITES, says("Call it twice", read), ("try_change", {"message": "double 1"}),
                       says("And say so in its text", "Done."), "Done with that too.")
    job = a_run(engine)
    assert job["state"] == "graded" and job["rounds"] == 1 and not engine.left, job["error"]
    heard = next(m for m in engine.sent[-1] if "admin_message" in str(m.content) and m.type == "tool")
    assert str(heard.content).startswith('{"admin_message": "Call it twice", "ok": true')
    told, = [e["text"] for e in of(job, "check") if "the admin said" in e["text"]]
    assert "- Call it twice\n- And say so in its text\n" in told, "a long run no longer sends its first results"
    order = [(e["kind"], e.get("index") or e.get("messages")) for e in ar.events(job["id"]) if e["kind"] in ("user", "heard")]
    assert order == [("user", 1), ("heard", 1), ("user", 2), ("heard", 2)]


def test_the_engine_is_told_when_few_steps_are_left(source, monkeypatch):  # noqa: F811
    """Stage 409: at its limit a run was over, with nobody having used the change and no report."""
    monkeypatch.setenv(ae.STEPS_ENV, "10")
    looks = [("search_repo", {"pattern": f"x{i}"}) for i in range(8 - len(WRITES))]
    engine = an_engine(*WRITES, *looks, ("try_change", {"message": "double 1"}), "Done.")
    job = a_run(engine)
    assert job["state"] == "graded" and not engine.left, job["error"]
    told = [json.loads(str(m.content)) for m in engine.sent[-1] if m.type == "tool"]
    assert [i for i, result in enumerate(told, 1) if "steps_left" in result] == [5, 9], [list(t) for t in told]
    few, last = (result["steps_left"] for result in told if "steps_left" in result)
    assert few.startswith("5 of the 10 steps") and few.endswith("Nobody has used the change as it now stands.")
    assert "last of this round" in last and "report" in last


def test_the_steps_are_told_once_and_only_past_the_middle():
    session = types.SimpleNamespace(steps=45, recoveries=0)
    left = ae.StepsLeft(60, lambda: False)
    left.session = session
    assert left().startswith("15 of the 60") and left() == "", "a step can have several calls"
    session.steps, session.recoveries = 58, 2              # two requests were sent again: those are no steps
    said = left()
    assert said.startswith("4 of the 60") and "used the change" not in said, "the fifth from the end was a repeated call"
    session.steps = 62
    assert left() == "", "nothing comes after the last step"
    short = ae.StepsLeft(8, lambda: True)
    short.session = types.SimpleNamespace(steps=3, recoveries=0)
    assert short() == "", "5 of 8 left is no end in sight"


def test_nothing_the_admin_said_is_left_unheard_at_the_end(source):  # noqa: F811
    """Said after the engine was done, and before the checks began."""
    first = an_engine(*WRITES, ("try_change", {"message": "double 1"}), "Done.")
    then = an_engine(("write_file", {"path": INIT, "content": "def double(x):\n    return 2 * x\n"}),
                     ("try_change", {"message": "double 1"}), "Done.")

    def engine(work, prompt):
        if first.prompts:
            return then(work, prompt)
        done = first(work, prompt)
        ar.follow_up(ar.current_job().id, "admin-1", "Two times x, not x times two")
        return done

    job = a_run(engine)
    assert job["state"] == "graded" and job["rounds"] == 2 and "+    return 2 * x" in job["diff"]
    assert "The admin now asks:\nTwo times x, not x times two" in then.prompts[0]
    assert [e["text"] for e in of(job, "note")] == ["It goes on with what you said."]
    assert [e["verdict"] for e in of(job, "graded")] == ["pass"], "the first version was not checked for nothing"


def test_a_message_during_the_checks_ends_them(source, monkeypatch):  # noqa: F811
    graded = []

    def gate(*a, **k):
        graded.append(1)
        while len(graded) == 1:                  # the checks of a change that is about to be another one
            turn_control.raise_if_cancelled()
        return grade()

    monkeypatch.setattr(admin_gate, "gate", gate)
    monkeypatch.setattr(ar, "pr_body", lambda job: "the pull request")
    engine = an_engine(*WRITES, ("try_change", {"message": "double 1"}), "Done.",
                       ("write_file", {"path": INIT, "content": "def double(x):\n    return 2 * x\n"}), "Done.")
    job = a_run(engine, background=True)
    assert until(lambda: graded)
    said = ar.follow_up(job["id"], "admin-1", "Two times x")
    assert said["id"] == job["id"] and said["state"] == "grading"
    assert until(lambda: ar.get(job["id"])["state"] == "graded")
    job = ar.get(job["id"])
    assert len(graded) == 2 and job["rounds"] == 2 and "+    return 2 * x" in job["diff"]
    assert [e["text"] for e in of(job, "note")] == [
        "The checks were stopped: the change goes back to work with what you said."]
    assert "graded" not in [e["state"] for e in of(job, "state")][:-1], "it did not look finished in between"


@pytest.mark.parametrize("state", ["working", "grading"])
def test_a_restart_loses_nothing_the_admin_said(next_server, state):  # noqa: F811
    asked, jobs = next_server
    job_id = cut(state, jobs)
    path = jobs / f"{job_id}.json"
    record = json.loads(path.read_text())
    assert record["heard"] == 0
    path.write_text(json.dumps({**record, "messages": ["Also halve"]}))
    assert ar.take_up_cut_runs(background=False) == [job_id]
    assert len(asked) == 1 and "The admin now asks:\nAlso halve" in asked[0][0]
    assert ar.get(job_id)["state"] == "graded" and ar.get(job_id)["heard"] == 1


def test_a_run_from_before_this_stage_has_heard_what_it_was_told(next_server):  # noqa: F811
    asked, jobs = next_server
    job_id = cut("working", jobs)
    path = jobs / f"{job_id}.json"
    record = {**json.loads(path.read_text()), "messages": ["Also halve"]}
    del record["heard"]
    path.write_text(json.dumps(record))
    ar.take_up_cut_runs(background=False)
    assert "Earlier follow-ups from the admin:\n- Also halve" in asked[0][0] and "The admin now asks" not in asked[0][0]
