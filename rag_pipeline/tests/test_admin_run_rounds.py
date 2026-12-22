"""An admin run after its first round, with the agent's loop as the engine (stages 174 to 176).

The timeline a run records and the route that reads it, a follow-up that goes on with the same change, a
stop, and opening a graded dry run exactly as it was graded. In a file of its own since stage 356: the
parts a grade deals the suite into can be no shorter than the longest file.
"""
from __future__ import annotations

import pytest
from langchain_core.messages import AIMessage

from agent_runtime import admin_engine as ae
from agent_runtime import admin_gate
from agent_runtime import admin_run as ar

from rag_pipeline.tests.test_admin_engine import ScriptedModel, _call, _script
from rag_pipeline.tests.test_admin_run import PKG, PKG_TESTS, PLUGIN, engine_writing, git, source  # noqa: F401


# --- the live timeline (stage 174) --------------------------------------------------------------

def test_a_run_records_its_timeline_as_it_goes(source):  # noqa: F811
    """What the admin's pane reads while the run goes: each state, what the model said with the
    calls it made, each result beside the call it answers, the grade."""
    def engine(work, prompt):
        return ae.agent_engine(work, prompt, llm=_script(), runner=admin_gate.local_runner)

    job = ar.start("Add a doubler plugin", "admin-1", engine=engine, dry_run=True, background=False)
    assert job["state"] == "graded", job.get("error")
    events = ar.events(job["id"], "admin-1")
    assert [e["n"] for e in events] == list(range(1, len(events) + 1))
    assert ar.get(job["id"])["events"] == len(events)
    states = [e["state"] for e in events if e["kind"] == "state"]
    assert states == ["queued", "cloning", "working", "grading", "graded"]
    says = [e for e in events if e["kind"] == "say"]
    assert says[0]["calls"][0]["name"] == "read_repo_file"
    assert says[0]["calls"][0]["args"] == {"path": "rag_pipeline/tests/test_core.py"}
    assert says[-1]["text"] == "Added the doubler plugin and its test; 1 passed." and not says[-1]["calls"]
    results = [e for e in events if e["kind"] == "result"]
    assert [r["id"] for r in results] == [c["id"] for s in says for c in s["calls"]]
    assert results[0]["ok"] and results[0]["result"]["total_lines"] == 2, "the result is data, not a string"
    assert results[-1]["name"] == "run_tests" and results[-1]["result"]["passed"] == 1
    kinds = [e["kind"] for e in events]
    assert kinds.index("engine") < kinds.index("committed") < kinds.index("graded")
    assert next(e for e in events if e["kind"] == "graded")["verdict"] == "pass"
    tail = ar.events(job["id"], "admin-1", after=len(events) - 2)
    assert [e["n"] for e in tail] == [len(events) - 1, len(events)]
    assert ar.events(job["id"], "admin-2") is None, "another admin's run"


def test_a_refused_call_and_a_failed_run_are_on_the_timeline(source):  # noqa: F811
    replies = [AIMessage(content="I will open the door.", tool_calls=[
                   _call("write_file", {"path": "agent_runtime/identity.py", "content": "x"}, 0)]),
               AIMessage(content="Nothing I may change.")]

    def engine(work, prompt):
        return ae.agent_engine(work, prompt, llm=ScriptedModel(messages=iter(replies)))

    job = ar.start("Anything", "admin-1", engine=engine, dry_run=True, background=False)
    events = ar.events(job["id"], "admin-1")
    refused = next(e for e in events if e["kind"] == "result")
    assert refused["ok"] is False and "outside what this change may touch" in refused["result"]["error"]
    assert next(e for e in events if e["kind"] == "say")["text"] == "I will open the door."
    last = events[-1]
    assert last["kind"] == "state" and last["state"] == "needs_input" and "wrote nothing" in last["error"]


def test_a_long_argument_is_cut_on_the_timeline(source):  # noqa: F811
    job = ar.Job(id="abcabcabcabc", task="t", owner="admin-1")
    ar._save(job)
    ar.record_event(job, "say", text="x" * (ar.EVENT_TEXT_CHARS + 50), calls=[{"args": {"content": "y" * 9000}}])
    (event,) = ar.events(job.id, "admin-1")
    assert event["text"].endswith("[... 50 more characters]")
    assert len(event["calls"][0]["args"]["content"]) < 9000


def test_an_observer_that_fails_costs_the_run_nothing():
    from agent_runtime import code_loop, turn_log

    replies = [AIMessage(content="", tool_calls=[_call("echo", {"text": "hi"}, 0)]), AIMessage(content="done")]
    from langchain_core.tools import StructuredTool

    def echo(text: str) -> str:
        """Echo."""
        return text

    session = code_loop.open_session(llm=ScriptedModel(messages=iter(replies)),
                                     tools=[StructuredTool.from_function(echo)],
                                     prepare=lambda found, **_: list(found), system_prompt_override="s",
                                     thread_key=None, task="t", agent_name="x", step_limit=5)
    seen = []

    def observer(message):
        seen.append(type(message).__name__)
        raise RuntimeError("the pane is gone")

    session.observer = observer
    with turn_log.bind(turn_log.new_log(), "admin", None):
        run = session.run("t")
    assert run.answer == "done"
    assert seen == ["AIMessage", "ToolMessage", "AIMessage"]


def test_the_timeline_route_reads_after_a_number_and_says_when_it_is_done(source, monkeypatch):  # noqa: F811
    import api.server as server

    monkeypatch.setenv("AGENT_MODE", "local")
    client = server.app.test_client()

    def engine(work, prompt):
        return ae.agent_engine(work, prompt, llm=_script(), runner=admin_gate.local_runner)

    job = ar.start("Add a doubler plugin", "local-admin", engine=engine, dry_run=True, background=False)
    body = client.get(f"/agent/admin/changes/{job['id']}/events").get_json()
    assert body["done"] is True and body["state"] == "graded" and body["events"][0]["n"] == 1
    later = client.get(f"/agent/admin/changes/{job['id']}/events?after=3").get_json()["events"]
    assert later[0]["n"] == 4
    assert client.get(f"/agent/admin/changes/{job['id']}/events?after=x").status_code == 400
    other = ar.start("t", "admin-2", engine=engine, dry_run=True, background=False)
    assert client.get(f"/agent/admin/changes/{other['id']}/events").status_code == 404


# --- follow-ups and Stop (stage 175) ------------------------------------------------------------

HALVE = {f"{PKG}/doubler/__init__.py": "def double(x):\n    return x * 2\n\n\ndef halve(x):\n    return x / 2\n",
         f"{PKG_TESTS}/doubler/test_halve.py":
             "from agent_runtime.plugins.packages.doubler import halve\n\n\ndef test_halve():\n    assert halve(84) == 42\n"}
HALVE_ENTRY = "\n## The doubler also halves\n\nThe doubler also halves, because the admin asked.\n"


def _round_two(extra=()):
    steps = [("read_repo_file", {"path": f"{PKG}/doubler/__init__.py"}), *extra]
    steps += [("write_file", {"path": p, "content": t}) for p, t in HALVE.items()]
    steps += [("add_architecture_entry", {"text": HALVE_ENTRY}), ("run_tests", {})]
    replies = [AIMessage(content="", tool_calls=[_call(n, a, i)]) for i, (n, a) in enumerate(steps)]
    replies.append(AIMessage(content="Added halve beside double; 2 passed."))
    return ScriptedModel(messages=iter(replies))


def test_a_follow_up_continues_the_same_change_and_grades_it_again(source):  # noqa: F811
    prompts, reads = [], []

    def first(work, prompt):
        return ae.agent_engine(work, prompt, llm=_script(), runner=admin_gate.local_runner)

    def second(work, prompt):
        prompts.append(prompt)
        reads.append((work / f"{PKG}/doubler/__init__.py").read_text())
        return ae.agent_engine(work, prompt, llm=_round_two(), runner=admin_gate.local_runner)

    job = ar.start("Add a doubler plugin", "admin-1", engine=first, dry_run=True, background=False)
    assert job["state"] == "graded", job.get("error")
    again = ar.follow_up(job["id"], "admin-1", "Also add halve, with a test.", engine=second, background=False)
    assert again["state"] == "graded" and again["verdict"] == "pass", again.get("error")
    assert again["id"] == job["id"] and again["rounds"] == 2 and again["messages"] == ["Also add halve, with a test."]
    assert reads == ["def double(x):\n    return x * 2\n"], "the clone held the change so far"
    assert "The admin now asks:\nAlso add halve, with a test." in prompts[0]
    assert "Added the doubler plugin and its test; 1 passed." in prompts[0], "its last report"
    assert f"{PKG}/doubler/__init__.py" in prompts[0] and "The gate's last verdict: pass" in prompts[0]
    for line in ("+    return x * 2", "+    return x / 2", "+A doubler plugin, because", "+The doubler also halves"):
        assert line in again["diff"], line
    assert "--- Round 2: Also add halve" in again["transcript"] and "1 passed" in again["transcript"]
    events = ar.events(job["id"], "admin-1")
    assert [e["n"] for e in events] == list(range(1, len(events) + 1))
    kinds = [e["kind"] for e in events]
    user = kinds.index("user")
    assert events[user]["text"] == "Also add halve, with a test." and events[user]["round"] == 2
    assert kinds.index("carried", user) < kinds.index("say", user)
    assert sorted(next(e for e in events if e["kind"] == "carried")["files"]) == sorted([*PLUGIN, "docs/agent-architecture-changes.md"])
    assert [e["state"] for e in events if e["kind"] == "state"][-1] == "graded"


def test_where_a_change_is_one_plugin_a_follow_up_keeps_to_it(source):  # noqa: F811
    def second(work, prompt):
        replies = [AIMessage(content="", tool_calls=[_call("write_package_file", {"path": path, "content": "X = 3\n"}, i)])
                   for i, path in enumerate((f"{PKG}/tripler/__init__.py", f"{PKG}/doubler/three.py"))]
        return ae.agent_engine(work, prompt, llm=ScriptedModel(messages=iter([*replies, AIMessage(content="Done.")])),
                               runner=admin_gate.local_runner)

    job = ar.start("Add a doubler plugin", "admin-1", engine=engine_writing(PLUGIN), dry_run=True, background=False,
                   scope="plugin")
    ar.follow_up(job["id"], "admin-1", "Add three", engine=second, background=False)
    refused = [e for e in ar.events(job["id"], "admin-1") if e["kind"] == "result" and not e["ok"]]
    assert len(refused) == 1 and "a second package" in refused[0]["result"]["error"]


def test_what_a_follow_up_refuses(source):  # noqa: F811
    def engine(work, prompt):
        return ae.agent_engine(work, prompt, llm=_script(), runner=admin_gate.local_runner)

    job = ar.start("Add a doubler plugin", "admin-1", engine=engine, dry_run=True, background=False)
    assert ar.follow_up(job["id"], "admin-2", "more") is None, "another admin's run"
    with pytest.raises(ar.AdminRunError, match="a message is required"):
        ar.follow_up(job["id"], "admin-1", "  ")
    record = ar._load(job["id"], "admin-1")
    record.state, record.pr_url = "opened", "https://example.org/pull/1"
    ar._save(record)
    with pytest.raises(ar.AdminRunConflict, match="pull request is open"):
        ar.follow_up(job["id"], "admin-1", "more")
    record.state, record.rounds = "graded", ar.MAX_ROUNDS
    ar._save(record)
    with pytest.raises(ar.AdminRunError, match="at most"):
        ar.follow_up(job["id"], "admin-1", "more")
    assert ar.stop(job["id"], "admin-1") == "not_running" and ar.stop(job["id"], "admin-2") is None


class Gated(ScriptedModel):
    """Answers its first call at once and waits for ``gate`` before the second."""
    gate: object = None
    calls: int = 0

    def _generate(self, *args, **kwargs):  # noqa: ANN002, ANN003
        self.calls += 1
        if self.calls == 2:
            assert self.gate.wait(30)
        return super()._generate(*args, **kwargs)


def test_stop_ends_the_engine_and_keeps_what_it_wrote(source):  # noqa: F811
    import threading
    import time

    gate = threading.Event()
    path, text = next(iter(PLUGIN.items()))
    replies = [AIMessage(content="", tool_calls=[_call("write_file", {"path": path, "content": text}, 0)]),
               AIMessage(content="", tool_calls=[_call("read_repo_file", {"path": path}, 1)]),
               AIMessage(content="never reached")]
    model = Gated(messages=iter(replies), gate=gate)

    def engine(work, prompt):
        return ae.agent_engine(work, prompt, llm=model, runner=admin_gate.local_runner)

    job = ar.start("Add a doubler plugin", "admin-1", engine=engine, dry_run=True)
    deadline = time.time() + 30
    while not any(e["kind"] == "result" for e in ar.events(job["id"], "admin-1")):
        assert time.time() < deadline, "the first call never ran"
        time.sleep(0.05)
    assert ar.stop(job["id"], "admin-2") is None
    assert ar.stop(job["id"], "admin-1") == "stopping"
    gate.set()
    while (ar.get(job["id"]) or {}).get("state") != "stopped":
        assert time.time() < deadline, ar.get(job["id"])
        time.sleep(0.05)
    record = ar.get(job["id"], "admin-1")
    assert record["error"] == "stopped by the admin" and not record["verdict"], "a stopped change is not graded"
    assert "+    return x * 2" in record["diff"], "what it wrote before the stop is kept"
    events = ar.events(job["id"], "admin-1")
    kinds = [e["kind"] for e in events]
    assert "stop" in kinds and [e["n"] for e in events] == list(range(1, len(events) + 1))
    assert not [e for e in events if e["kind"] == "result" and e.get("name") == "read_repo_file"], \
        "the call issued after the stop did not run"
    assert ar.stop(job["id"], "admin-1") == "not_running"

    # ...and a follow-up goes on from it.
    def second(work, prompt):
        assert (work / path).read_text() == text
        return ae.agent_engine(work, prompt, llm=_round_two(), runner=admin_gate.local_runner)

    again = ar.follow_up(job["id"], "admin-1", "Finish it, and add halve.", engine=second, background=False)
    assert again["state"] == "graded", again.get("error")


def test_the_message_and_stop_routes(source, monkeypatch):  # noqa: F811
    import api.server as server

    monkeypatch.setenv("AGENT_MODE", "local")
    client = server.app.test_client()

    def engine(work, prompt):
        return ae.agent_engine(work, prompt, llm=_script(), runner=admin_gate.local_runner)

    job = ar.start("Add a doubler plugin", "local-admin", engine=engine, dry_run=True, background=False)
    seen = []
    monkeypatch.setattr(ar, "follow_up", lambda job_id, owner, text: seen.append((job_id, owner, text))
                        or {"id": job_id, "state": "queued", "diff": "big"})
    resp = client.post(f"/agent/admin/changes/{job['id']}/messages", json={"text": "Add halve"})
    assert resp.status_code == 202 and "diff" not in resp.get_json()
    assert seen == [(job["id"], "local-admin", "Add halve")]

    def conflict(*a, **k):
        raise ar.AdminRunConflict("the run is still going")
    monkeypatch.setattr(ar, "follow_up", conflict)
    assert client.post(f"/agent/admin/changes/{job['id']}/messages", json={"text": "x"}).status_code == 409
    monkeypatch.setattr(ar, "follow_up", lambda *a, **k: None)
    assert client.post("/agent/admin/changes/ffffffffffff/messages", json={"text": "x"}).status_code == 404
    assert client.post(f"/agent/admin/changes/{job['id']}/stop").status_code == 409, "it has ended"
    assert client.post("/agent/admin/changes/ffffffffffff/stop").status_code == 404


# --- opening a graded dry run as it stands (stage 176) -----------------------------------------

def _graded(owner="admin-1"):
    def engine(work, prompt):
        return ae.agent_engine(work, prompt, llm=_script(), runner=admin_gate.local_runner)

    job = ar.start("Add a doubler plugin", owner, engine=engine, dry_run=True, background=False)
    assert job["state"] == "graded", job.get("error")
    return job


def test_a_graded_dry_run_opens_exactly_what_was_graded(source):  # noqa: F811
    job = _graded()
    seen = []

    def opener(j, work):
        seen.append((j.branch, git(work, "rev-parse", "HEAD^{tree}"), git(work, "status", "--porcelain"),
                     (work / f"{PKG}/doubler/__init__.py").read_text(), j.dry_run, pr_body_text(j)))
        return "https://github.com/I-GUIDE/iguide-ai/pull/999"

    def pr_body_text(j):
        return ar.pr_body(j)

    opened = ar.open_graded(job["id"], "admin-1", opener=opener, background=False)
    assert opened["state"] == "opened" and opened["pr_url"].endswith("/pull/999"), opened.get("error")
    assert opened["promoted"] is True and opened["dry_run"] is False
    ((branch, tree, status, text, dry, body),) = seen
    assert branch == job["branch"] and tree == job["tree"] and status == "", "the graded tree, committed"
    assert text == PLUGIN[f"{PKG}/doubler/__init__.py"] and dry is False
    assert "Draft: a person reviews and merges." in body
    kinds = [e["kind"] for e in ar.events(job["id"], "admin-1")]
    assert kinds[-4:] == ["state", "promote", "committed", "state"]
    assert ar.events(job["id"], "admin-1")[-1]["pr_url"].endswith("/pull/999")
    with pytest.raises(ar.AdminRunConflict, match="only a dry run that passed"):
        ar.open_graded(job["id"], "admin-1", opener=opener, background=False)


def test_a_change_that_does_not_rebuild_to_the_graded_tree_is_not_opened(source):  # noqa: F811
    job = _graded()
    patch = ar._patch_path(job["id"])
    patch.write_text(patch.read_text().replace("+    return x * 2", "+    return x * 3"))
    opened = ar.open_graded(job["id"], "admin-1", opener=lambda j, w: pytest.fail("opened"), background=False)
    assert opened["state"] == "graded" and opened["dry_run"] is True and not opened["pr_url"]
    assert "not the one the gate graded" in opened["error"]


def test_a_failed_opening_leaves_the_graded_run_to_try_again(source):  # noqa: F811
    job = _graded()

    def refused(j, w):
        raise ar.AdminRunError("GitHub refused the pull request: HTTP 422")

    after = ar.open_graded(job["id"], "admin-1", opener=refused, background=False)
    assert after["state"] == "graded" and after["dry_run"] is True and "HTTP 422" in after["error"]
    again = ar.open_graded(job["id"], "admin-1", opener=lambda j, w: "https://example.org/pull/1", background=False)
    assert again["state"] == "opened"


def test_what_opening_refuses(source, monkeypatch):  # noqa: F811
    job = _graded()
    assert ar.open_graded(job["id"], "admin-2") is None
    monkeypatch.delenv(ar.TOKEN_ENV, raising=False)
    with pytest.raises(ar.AdminRunError, match="is not set on the server"):
        ar.open_graded(job["id"], "admin-1", background=False)
    record = ar._load(job["id"], "admin-1")
    record.tree = ""
    ar._save(record)
    with pytest.raises(ar.AdminRunError, match="kept no copy"):
        ar.open_graded(job["id"], "admin-1", opener=lambda j, w: "x", background=False)
    record.tree, record.state = job["tree"], "rejected"
    ar._save(record)
    with pytest.raises(ar.AdminRunConflict):
        ar.open_graded(job["id"], "admin-1", opener=lambda j, w: "x", background=False)


def test_the_pull_request_lists_the_follow_ups(source):  # noqa: F811
    job = ar._load(_graded()["id"], "admin-1")
    job.messages = ["Add halve", "Rename it"]
    body = ar.pr_body(job)
    assert "**Follow-ups from the admin**\n\n2. Add halve\n3. Rename it" in body


def test_the_open_route(source, monkeypatch):  # noqa: F811
    import api.server as server

    monkeypatch.setenv("AGENT_MODE", "local")
    client = server.app.test_client()
    seen = []
    monkeypatch.setattr(ar, "open_graded", lambda job_id, owner: seen.append((job_id, owner))
                        or {"id": job_id, "state": "opening", "diff": "big"})
    resp = client.post("/agent/admin/changes/abcabcabcabc/open")
    assert resp.status_code == 202 and "diff" not in resp.get_json() and seen == [("abcabcabcabc", "local-admin")]

    def conflict(*a, **k):
        raise ar.AdminRunConflict("only a dry run that passed")
    monkeypatch.setattr(ar, "open_graded", conflict)
    assert client.post("/agent/admin/changes/abcabcabcabc/open").status_code == 409
    monkeypatch.setattr(ar, "open_graded", lambda *a, **k: None)
    assert client.post("/agent/admin/changes/abcabcabcabc/open").status_code == 404
