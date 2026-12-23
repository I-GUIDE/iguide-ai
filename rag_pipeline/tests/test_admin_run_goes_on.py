"""An admin run carries itself as far as it can (architecture stage 346).

A check that fails goes back to the engine with what it printed, an engine that ran out of steps goes
on, a provider that did not answer is asked again: a few times, and never twice for the same failure.
A run whose server went away is taken up by the next one from what was written. Here a real process is
killed in each state a run can be cut in, and this one takes the run up.
"""
from __future__ import annotations

import json
import os
import runpy
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from agent_runtime import admin_containers, admin_gate
from agent_runtime import admin_engine as ae
from agent_runtime import admin_run as ar
from rag_pipeline.tests.test_admin_run import (ENTRY, PKG, PKG_TESTS, PLUGIN, engine_writing, git,  # noqa: F401
                                               source, write)

REPO_ROOT = Path(__file__).resolve().parents[2]
INIT = f"{PKG}/doubler/__init__.py"
TEST = f"{PKG_TESTS}/doubler/test_doubler.py"


@pytest.fixture(autouse=True)
def no_pauses(monkeypatch):
    monkeypatch.setattr(ar, "PROVIDER_PAUSE_S", 0.0)
    monkeypatch.setattr(ar, "PLACE_POLL_S", 0.05)


def grade(*failing, reasons=(), on_base_too=()):
    """What the gate reports, as far as a run reads it."""
    reasons = list(reasons) or ([f"the base commit's tests fail: {', '.join(failing)}"] if failing else [])
    return {"verdict": "fail" if reasons else "pass", "reasons": reasons, "tests": {"base_suite": {
        "failing": list(failing), "fail_on_base_too": list(on_base_too),
        "failures": [{"test": t, "output": f"{t} said no"} for t in failing]}}}


@pytest.fixture
def grades(source, monkeypatch):  # noqa: F811
    """A gate that answers with the reports a test lists, and then passes."""
    waiting = []
    monkeypatch.setattr(admin_gate, "gate", lambda *a, **k: waiting.pop(0) if waiting else grade())
    monkeypatch.setattr(ar, "pr_body", lambda job: "the pull request")
    return waiting


def scripted(*steps):
    """An engine that does each step in turn: files to write, a result, or an exception."""
    prompts = []
    left = list(steps)

    def engine(work, prompt):
        prompts.append(prompt)
        step = left.pop(0)
        if callable(step):
            step = step(work)
        if isinstance(step, BaseException):
            raise step
        write(work, step.pop("write", {}))
        return {"ok": True, "transcript": "Report:\nDone.", **step}

    engine.prompts, engine.left = prompts, left
    return engine


def notes(job_id):
    return [e for e in ar.events(job_id) if e["kind"] == "note"]


def until(true, seconds=20.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if true():
            return True
        time.sleep(0.05)
    return False


def a_run(engine, **kw):
    return ar.start("Add a doubler plugin", "admin-1", engine=engine, dry_run=True, background=False, **kw)


# --- checks that could not run (stage 353) ------------------------------------------------------

def test_checks_that_could_not_run_are_run_again_and_the_engine_is_not_asked(grades, monkeypatch):
    """Docker was away for a moment. That was read as a suite whose tests fail, and went to the engine."""
    away = [admin_containers.NoContainer("the code execution service does not answer")] * 2
    report = admin_gate.gate

    def gate(*a, **k):
        if away:
            raise away.pop()
        return report(*a, **k)

    monkeypatch.setattr(admin_gate, "gate", gate)
    engine = scripted({"write": PLUGIN})
    job = a_run(engine)
    assert job["state"] == "graded" and len(engine.prompts) == 1, job["error"]
    assert [n["because"] for n in notes(job["id"])] == ["unchecked"] * 2
    assert notes(job["id"])[0]["text"] == "The checks could not run. It goes on by itself (1 of 3)."


def test_where_the_checks_never_run_the_run_says_why_and_keeps_the_change(grades, monkeypatch):
    def gate(*a, **k):
        raise admin_containers.NoContainer("Docker could not start it: No such image: agent:1")

    monkeypatch.setattr(admin_gate, "gate", gate)
    engine = scripted({"write": PLUGIN})
    job = a_run(engine)
    assert job["state"] == "failed" and not job["verdict"] and len(engine.prompts) == 1
    assert job["error"] == "the change could not be checked: Docker could not start it: No such image: agent:1"
    assert INIT in ar._patch_path(job["id"]).read_text(), "the admin can go on from it"


# --- a check that fails -------------------------------------------------------------------------

def test_a_failed_check_goes_back_to_the_engine_with_what_it_printed(source):  # noqa: F811
    """The real gate: the engine's first try does not double, its own test says so, and the second
    round puts it right with nobody asked."""
    wrong = {**PLUGIN, INIT: "def double(x):\n    return x * 3\n"}
    prompts = []

    def engine(work, prompt):
        prompts.append(prompt)
        if len(prompts) == 1:
            return engine_writing(wrong)(work, prompt)
        assert "x * 3" in (work / INIT).read_text(), "the change so far is in the clone"
        write(work, {INIT: PLUGIN[INIT]})
        return {"ok": True, "transcript": "Report:\nIt doubles now."}

    job = a_run(engine)
    assert job["state"] == "graded" and job["verdict"] == "pass", job.get("error")
    assert "test_doubler.py::test_double printed, at its end:" in prompts[1]
    assert "assert 63 == 42" in prompts[1], "the engine reads why, not only which"
    assert "Never weaken a test" in prompts[1]
    assert job["rounds"] == 1 and job["messages"] == [], "the admin said nothing more"
    note, = notes(job["id"])
    assert note["because"] == "checks" and "It goes on by itself (1 of 3)." in note["text"]
    states = [e["state"] for e in ar.events(job["id"]) if e["kind"] == "state"]
    assert "rejected" not in states and states[-1] == "graded", "it is not shown as ended while it goes on"
    assert "--- Going on by itself (1)" in job["transcript"]


def test_the_same_checks_failing_again_wait_for_the_admin(grades):
    grades += [grade("t::one"), grade("t::one"), grade("t::never read")]
    engine = scripted({"write": PLUGIN}, {"write": {INIT: "A = 2\n"}})
    job = a_run(engine)
    assert job["state"] == "rejected" and not engine.left
    assert job["error"].endswith("(the same checks failed again after another try)")


def test_a_run_goes_on_only_so_many_times(grades, monkeypatch):
    grades += [grade(f"t::{n}") for n in range(6)]
    engine = scripted(*({"write": {**PLUGIN, INIT: f"A = {n}\n"}} for n in range(6)))
    job = a_run(engine)
    assert job["state"] == "rejected" and len(engine.prompts) == 4, "once, and three times by itself"
    monkeypatch.setenv(ar.AUTO_ENV, "0")
    engine = scripted({"write": PLUGIN})
    assert a_run(engine)["state"] == "rejected" and len(engine.prompts) == 1


@pytest.mark.parametrize("report", [
    grade(reasons=["outside the plugin scope: api/server.py"]),
    grade("t::old", on_base_too=["t::old"]),
], ids=["a path", "a test that fails without the change too"])
def test_what_the_engine_cannot_put_right_waits_for_the_admin(grades, report):
    grades.append(report)
    job = a_run(scripted({"write": PLUGIN}))
    assert job["state"] == "rejected" and not notes(job["id"])


def test_an_engine_that_leaves_a_failing_change_as_it_is_ends_the_run(grades):
    grades += [grade("t::one")]
    engine = scripted({"write": PLUGIN}, {"ok": False, "ended": "no_change", "error": "the engine wrote nothing",
                                          "transcript": "Report:\nThe test is wrong, not the change."})
    job = a_run(engine)
    assert job["state"] == "rejected" and "t::one" in job["error"]
    assert "The test is wrong, not the change." in job["transcript"]


# --- an engine that breaks off ------------------------------------------------------------------

@pytest.mark.parametrize("ended,told", [
    ("step_limit", "You used all your steps"), ("provider", "provider failed while you were working"),
    ("no_report", "ended without a report")])
def test_an_engine_that_breaks_off_goes_on_from_what_it_wrote(grades, ended, told):
    engine = scripted({"write": {INIT: "HALF = 1\n"}, "ok": False, "ended": ended, "error": "it broke off"},
                      lambda work: {"write": PLUGIN if (work / INIT).read_text() == "HALF = 1\n" else {}})
    job = a_run(engine)
    assert job["state"] == "graded", job.get("error")
    assert told in engine.prompts[1] and INIT in engine.prompts[1]
    assert [n["because"] for n in notes(job["id"])] == [ended]
    assert "+    return x * 2" in job["diff"]


def test_an_engine_that_fails_keeps_what_it_wrote(grades):
    def half(work):
        write(work, {INIT: "HALF = 1\n"})
        return KeyError("a slip of ours")

    job = a_run(scripted(half))
    assert job["state"] == "failed" and "a slip of ours" in job["error"] and "+HALF = 1" in job["diff"]
    again = ar.follow_up(job["id"], "admin-1", "Go on", background=False, engine=scripted(
        lambda work: {"write": PLUGIN if (work / INIT).read_text() == "HALF = 1\n" else {}}))
    assert again["state"] == "graded"


@pytest.mark.parametrize("error,passes", [
    ("LLMCallTimeout", True), ("turn_deadline", True), ("daily_limit", False), (503, True), (429, True),
    (400, False), (401, False), ("no connection", True), ("a slip of ours", False)])
def test_which_failures_of_a_provider_pass(error, passes):
    from agent_runtime.llm_timeout import LLMCallTimeout
    from agent_runtime.model_proxy import ModelProxyRefusal

    class APIConnectionError(Exception):
        pass

    class Status(Exception):
        status_code = error

    exc = {"LLMCallTimeout": LLMCallTimeout("timed out"), "no connection": APIConnectionError("Connection error."),
           "turn_deadline": ModelProxyRefusal("too long", code="turn_deadline", status=403),
           "daily_limit": ModelProxyRefusal("no more today", code="daily_limit", status=429),
           "a slip of ours": KeyError("x")}.get(error) or Status("refused")
    assert ae.provider_failed(exc) is passes


def test_the_engine_says_that_its_provider_failed(source):  # noqa: F811
    from agent_runtime.llm_timeout import LLMCallTimeout
    from rag_pipeline.tests.test_admin_engine import ScriptedModel

    class Silent(ScriptedModel):
        def _generate(self, *a, **k):
            raise LLMCallTimeout("model call timed out after 240 s")

    ends = []

    def engine(work, prompt):
        ends.append(ae.agent_engine(work, prompt, llm=Silent(messages=iter([]))))
        return ends[-1]

    job = a_run(engine)
    assert ends[0]["ended"] == "provider" and len(ends) == 4
    assert job["state"] == "failed" and "model call timed out after 240 s" in job["error"]


# --- a follow-up --------------------------------------------------------------------------------

def test_a_follow_up_is_told_what_failed_and_starts_its_own_count(grades, monkeypatch):
    monkeypatch.setenv(ar.AUTO_ENV, "1")
    grades += [grade("t::one"), grade("t::two"), grade("t::two")]
    job = a_run(scripted({"write": PLUGIN}, {"write": {INIT: "A = 2\n"}}))
    assert job["state"] == "rejected" and job["alone"] == 1
    engine = scripted({"write": {INIT: "A = 3\n"}}, {"write": {INIT: "A = 4\n"}})
    job = ar.follow_up(job["id"], "admin-1", "Try the other way", engine=engine, background=False)
    assert job["state"] == "graded" and job["alone"] == 1
    assert "The gate's last verdict: fail" in engine.prompts[0] and "t::two said no" in engine.prompts[0]
    assert engine.prompts[0].index("t::two said no") < engine.prompts[0].index("The admin now asks:\nTry the other way")
    assert "Earlier follow-ups from the admin:\n- Try the other way" in engine.prompts[1]


def test_a_follow_up_that_comes_to_nothing_leaves_the_graded_change(grades):
    job = a_run(scripted({"write": PLUGIN}))
    for step, why in ((KeyError("a slip of ours"), "a slip of ours"),
                      ({"ok": False, "ended": "no_change", "error": "the engine wrote nothing"}, "")):
        after = ar.follow_up(job["id"], "admin-1", "What does it do?", engine=scripted(step), background=False)
        assert after["state"] == "graded" and after["tree"] == job["tree"] and why in after["error"]
    grades.append(grade("t::not graded again"))
    opened = ar.open_graded(job["id"], "admin-1", opener=lambda j, w: "https://example.org/pull/1", background=False)
    assert opened["state"] == "opened" and opened["head"] == after["head"], "the same change is the same commit"


def test_a_question_of_the_engine_s_stays_a_question(grades):
    job = a_run(scripted({"write": PLUGIN}))
    asked = ar.follow_up(job["id"], "admin-1", "Another", background=False,
                         engine=scripted({"ok": False, "ended": "needs_input", "error": "which one?"}))
    assert asked["state"] == "needs_input" and asked["error"] == "which one?"


def test_a_message_to_a_run_under_way_starts_no_second_one(grades):
    job = a_run(scripted({"write": PLUGIN}))
    going, over = threading.Event(), threading.Event()

    def slow(work):
        going.set()
        over.wait(20)
        return {"write": {INIT: "A = 2\n"}}

    engine = scripted(slow, {"write": {INIT: "A = 3\n"}})
    ar.follow_up(job["id"], "admin-1", "One", engine=engine)
    try:
        assert going.wait(10)
        ar.follow_up(job["id"], "admin-1", "Two", engine=scripted())
        with pytest.raises(ar.AdminRunConflict, match="still going"):
            ar.open_graded(job["id"], "admin-1", opener=lambda j, w: pytest.fail("opened"))
    finally:
        over.set()
    assert until(lambda: ar.get(job["id"])["state"] == "graded")
    after = ar.get(job["id"])
    assert after["messages"] == ["One", "Two"] and after["rounds"] == 3 and not engine.left
    assert "The admin now asks:\nTwo" in engine.prompts[1], "the engine that carried the run went on with it"


# --- Stop, and waiting for a turn ---------------------------------------------------------------

def alive(pid):
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return "Z" not in Path(f"/proc/{pid}/stat").read_text().split(")")[1].split()[0] if os.path.isdir("/proc") else True


def test_stop_ends_a_grade_and_what_it_runs(source, tmp_path):  # noqa: F811
    pid = tmp_path / "pid"
    write(source, {"rag_pipeline/tests/test_slow.py": "import os, time\n\n\ndef test_slow():\n"
                   f"    open({str(pid)!r}, 'w').write(str(os.getpid()))\n    time.sleep(60)\n"})
    git(source, "add", "-A", "rag_pipeline")
    git(source, "commit", "-q", "-m", "a slow test")
    job = ar.start("Add a doubler plugin", "admin-1", engine=engine_writing(PLUGIN), dry_run=True)
    assert until(lambda: pid.is_file() and pid.read_text()), ar.get(job["id"])["error"]
    asked = time.monotonic()
    assert ar.stop(job["id"], "admin-1") == "stopping"
    assert until(lambda: ar.get(job["id"])["state"] == "stopped")
    assert time.monotonic() - asked < 10
    assert not alive(int(pid.read_text()))
    assert "+    return x * 2" in ar.get(job["id"])["diff"], "the change is kept, ungraded"
    assert not ar._folder(job["id"]).exists()
    assert ar.stop(job["id"], "admin-1") == "not_running"


def test_runs_take_turns(grades, monkeypatch):
    monkeypatch.setenv(ar.PLACES_ENV, "1")
    others = ar._lock(ar._work_root() / "place-0.lock")
    first = ar.start("First", "admin-1", engine=scripted({"write": PLUGIN}), dry_run=True)
    second = ar.start("Second", "admin-1", engine=scripted({"write": PLUGIN}), dry_run=True)
    assert until(lambda: all(notes(j["id"]) for j in (first, second)))
    assert notes(first["id"])[0]["because"] == "waiting" and ar.get(first["id"])["state"] == "queued"
    assert ar.stop(second["id"], "admin-1") == "stopping"
    assert until(lambda: ar.get(second["id"])["state"] == "stopped")
    others.close()
    assert until(lambda: ar.get(first["id"])["state"] == "graded")
    assert len(notes(first["id"])) == 1, "it says so once"


# --- a run whose server went away ---------------------------------------------------------------

SERVER = '''
import sys, time
from pathlib import Path
from agent_runtime import admin_gate, admin_run as ar
from rag_pipeline.tests.test_admin_run import PLUGIN, write
from rag_pipeline.tests.test_admin_run_goes_on import INIT, grade

jobs, cut_in = Path(sys.argv[1]), sys.argv[2]
ar._jobs_dir = lambda: jobs
ar.pr_body = lambda job: "the pull request"

def forever(where):
    if where == cut_in:
        print("cut me here", flush=True)
        time.sleep(60)

def engine(work, prompt):
    write(work, {INIT: "HALF = 1\\n"} if cut_in == "working" else PLUGIN)
    forever("working")
    return {"ok": True, "transcript": "Report:\\nDone."}

def gate(*a, **k):
    forever("grading")
    return grade()

def opener(job, work):
    forever("opening")

admin_gate.gate = gate
if cut_in == "queued":
    ar._place = lambda job: forever("queued")
if cut_in == "cloning":
    ar.clone = lambda job, dest: forever("cloning")
ar.start("Add a doubler plugin", "admin-1", engine=engine, opener=opener, dry_run=cut_in != "opening",
         background=False)
'''


def cut(state, jobs):
    """A run in a server of its own, killed while the run is in ``state``; the run's id."""
    server = subprocess.Popen([sys.executable, "-c", SERVER, str(jobs), state], stdout=subprocess.PIPE, text=True)
    try:
        assert server.stdout.readline().strip() == "cut me here"
    finally:
        server.send_signal(signal.SIGKILL)
        server.wait()
    job_id, = {p.name.split(".")[0] for p in jobs.iterdir()}
    assert ar.get(job_id)["state"] == state
    return job_id


@pytest.fixture
def next_server(grades, monkeypatch, tmp_path):
    """This process, as the server that starts next: what its engine and GitHub do."""
    asked = []

    def engine(work, prompt):
        asked.append((prompt, (work / INIT).read_text() if (work / INIT).is_file() else ""))
        write(work, PLUGIN)
        return {"ok": True, "transcript": "Report:\nDone."}

    monkeypatch.setattr(ar, "default_engine", lambda: engine)
    monkeypatch.setattr(ar, "github_opener", lambda job, work: "https://example.org/pull/1")
    return asked, tmp_path / "jobs"


@pytest.mark.parametrize("state,engine_asked,ends", [
    ("queued", 1, "graded"), ("cloning", 1, "graded"), ("working", 1, "graded"), ("grading", 0, "graded"),
    ("opening", 0, "opened")])
def test_a_run_cut_by_a_restart_is_taken_up_where_it_was(next_server, state, engine_asked, ends):
    asked, jobs = next_server
    job_id = cut(state, jobs)
    with (jobs / f"{job_id}.events.jsonl").open("a") as fh:
        fh.write('{"n": 99, "kind": "sa')                       # the line it was writing when it was cut
    assert ar.take_up_cut_runs(background=False) == [job_id]
    job = ar.get(job_id)
    assert job["state"] == ends and job["verdict"] == "pass" and len(asked) == engine_asked, job["error"]
    if state == "working":
        assert asked[0][1] == "HALF = 1\n", "what the engine had written is in the clone"
        assert "The server restarted while you were working on this." in asked[0][0]
    if ends == "opened":
        assert job["pr_url"] == "https://example.org/pull/1"
    note, = notes(job_id)
    assert note["because"] == "restart" and "It goes on by itself (1 of 3)." in note["text"]
    numbers = [e["n"] for e in ar.events(job_id)]
    assert numbers == sorted(set(numbers)), "the timeline goes on from the last number it holds"
    assert not ar._folder(job_id).exists() and ar.take_up_cut_runs(background=False) == []


@pytest.mark.parametrize("record", [{"updated": 1.0}, {"alone": 3}], ids=["long ago", "too often"])
def test_a_run_that_is_not_taken_up_says_so_and_can_be_continued(next_server, record):
    asked, jobs = next_server
    job_id = cut("working", jobs)
    path = jobs / f"{job_id}.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), **record}))
    assert ar.take_up_cut_runs(background=False) == [] and not asked
    job = ar.get(job_id)
    assert job["state"] == "failed" and "the server went away" in job["error"] and "+HALF = 1" in job["diff"]
    assert ar.follow_up(job_id, "admin-1", "Go on", background=False)["state"] == "graded"
    assert asked[0][1] == "HALF = 1\n"


def test_a_run_another_server_carries_is_left_alone(next_server):
    asked, jobs = next_server
    job_id = cut("working", jobs)
    theirs = ar._lock(ar._events_path(job_id))
    assert ar.take_up_cut_runs(background=False) == [] and ar.get(job_id)["state"] == "working"
    assert ar.stop(job_id, "admin-1") == "not_running"
    theirs.close()
    assert ar.stop(job_id, "admin-1") == "stopping", "a cut run nothing took up can be ended"
    assert ar.get(job_id)["state"] == "stopped" and not asked


def test_the_image_s_server_takes_them_up(monkeypatch):
    """That its command names this file is in test_deployment_contract.py."""
    taken = []
    monkeypatch.setattr(ar, "take_up_cut_runs", lambda: taken.append(1))
    from rag_pipeline.search import agent_kb

    monkeypatch.setattr(agent_kb, "log_store_state", lambda: taken.append("kb"))
    runpy.run_path(str(REPO_ROOT / "deploy/gunicorn.conf.py"))["post_worker_init"](None)
    assert taken == [1, "kb"]


def test_a_server_that_cannot_grade_takes_nothing_up(next_server, monkeypatch):
    asked, jobs = next_server
    job_id = cut("working", jobs)
    monkeypatch.setenv("AGENT_MODE", "token")
    assert ar.take_up_cut_runs(background=False) == [] and ar.get(job_id)["state"] == "working"


# --- opening ------------------------------------------------------------------------------------

def test_opening_again_finds_the_pull_request_that_is_there(source, monkeypatch, tmp_path):  # noqa: F811
    """A server cut after GitHub made the pull request and before the run said so."""
    import requests

    class Answer:
        text = "A pull request already exists"

        def __init__(self, status, body):
            self.status_code, self.body = status, body

        def json(self):
            return self.body

    seen = {}
    monkeypatch.setenv(ar.TOKEN_ENV, "ghp_x")
    monkeypatch.setattr(ar, "_git", lambda *a, **k: "")
    monkeypatch.setattr(ar, "pr_body", lambda job: "body")
    monkeypatch.setattr(requests, "post", lambda url, **k: Answer(422, {}))
    monkeypatch.setattr(requests, "get", lambda url, **k: seen.update(k["params"]) or Answer(200, there))
    job = ar.Job(id="abcdef123456", task="t", owner="o", branch="admin/t-abcdef")
    there = [{"html_url": "https://github.com/example/repo/pull/9"}]
    assert ar.github_opener(job, tmp_path).endswith("/pull/9")
    assert seen["head"] == "example:admin/t-abcdef"
    there = []
    with pytest.raises(ar.AdminRunError, match="HTTP 422"):
        ar.github_opener(job, tmp_path)
