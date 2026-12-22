"""Admin mode's engine: the agent's own loop on a clone, with tools held to the repository (stage 173).

The tools on a small repository laid out like this one (test_admin_run's layout): reading anywhere,
writing only one package and its tests, the architecture entry appended, the package's tests run on
a copy. Then a whole dry run, end to end, with a scripted model in place of a real one: the loop
calls the tools, the host commits, the real gate grades, and nothing is opened.
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from agent_runtime import admin_engine as ae
from agent_runtime import admin_gate
from agent_runtime import admin_run as ar

from rag_pipeline.tests.test_admin_run import BASE, PKG, PKG_TESTS, PLUGIN, engine_writing, git, source, write  # noqa: F401


# The engine's entry has no stage number (stage 177); test_admin_run's ENTRY, written straight to
# the file, keeps its own.
ENTRY = "\n## A doubler plugin\n\nA doubler plugin, because numbers needed doubling.\n"


class ScriptedModel(GenericFakeChatModel):
    """Says what its script holds, and then its last words again: a check at the end of a run asks once more."""
    model_name: str = "scripted"
    said: object = None

    def bind_tools(self, tools, **kwargs):  # noqa: ANN001, ANN003
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):  # noqa: ANN001, ANN003
        self.said = next(self.messages, None if getattr(self.said, "tool_calls", None) else self.said)
        assert self.said is not None, "the script ended with a tool call"
        return ChatResult(generations=[ChatGeneration(message=self.said)])


@pytest.fixture
def repo(source, tmp_path):  # noqa: F811 - the fixture imported above
    work = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", "--no-local", str(source), str(work)], check=True)
    return ae.RepoTools(work, runner=admin_gate.local_runner, work_root=tmp_path / "scratch")


def test_it_reads_lists_and_searches_anywhere_but_git(repo):
    listed = repo.list_repo_files("rag_pipeline/tests")
    assert "rag_pipeline/tests/test_core.py" in listed["files"]
    assert repo.list_repo_files(".", "*.md")["files"] == ["docs/agent-architecture-changes.md"]
    read = repo.read_repo_file("rag_pipeline/tests/test_core.py")
    assert read["ok"] and "    2      assert 6 * 7 == 42" in read["text"] and read["total_lines"] == 2
    assert repo.read_repo_file("/work/rag_pipeline/tests/test_core.py")["ok"], "the clone as /work"
    assert repo.search_repo(r"6 \* 7")["matches"] == ["rag_pipeline/tests/test_core.py:2: assert 6 * 7 == 42"]
    missing = repo.read_repo_file("tests/test_core.py")
    assert not missing["ok"] and missing["did_you_mean"] == ["rag_pipeline/tests/test_core.py"]
    for bad in ("../outside.py", "/etc/passwd", ".git/config"):
        with pytest.raises(ValueError):
            repo.read_repo_file(bad)


def test_it_writes_one_package_and_its_tests_and_nothing_else(repo):
    assert repo.write_package_file(f"{PKG}/doubler/__init__.py", "X = 1\n")["package"] == "doubler"
    assert repo.write_package_file(f"{PKG_TESTS}/doubler/test_x.py", "def test_x():\n    pass\n")["ok"]
    with pytest.raises(ValueError, match="outside what this change may touch"):
        repo.write_package_file("agent_runtime/identity.py", "OPEN = True\n")
    with pytest.raises(ValueError, match="outside what this change may touch"):
        repo.write_package_file("docs/agent-architecture-changes.md", "rewritten\n")
    with pytest.raises(ValueError, match="a second package"):
        repo.write_package_file(f"{PKG}/tripler/__init__.py", "")
    with pytest.raises(ValueError, match="not a package id"):
        repo.write_package_file(f"{PKG}/Bad-Id/__init__.py", "")
    with pytest.raises(ValueError, match="outside what this change may touch"):
        repo.write_package_file(f"{PKG}/__init__.py", "")       # the packages' own __init__
    assert not (repo.work / "agent_runtime/identity.py").exists()


def test_an_edit_replaces_one_exact_snippet(repo):
    path = f"{PKG}/doubler/__init__.py"
    repo.write_package_file(path, "a = 1\nb = 1\n")
    assert not repo.edit_package_file(path, "= 1", "= 2")["ok"], "twice is refused"
    assert repo.edit_package_file(path, "b = 1", "b = 2")["ok"]
    assert (repo.work / path).read_text() == "a = 1\nb = 2\n"


def test_the_architecture_entry_is_appended(repo):
    doc = repo.work / "docs/agent-architecture-changes.md"
    before = doc.read_text()
    assert not repo.add_architecture_entry("too short")["ok"]
    numbered = repo.add_architecture_entry("## Stage 178 — A word_count plugin\n\n" + "x" * 60)
    assert not numbered["ok"] and "leave the stage number out" in numbered["error"]
    assert doc.read_text() == before, "a refused entry writes nothing"
    assert repo.add_architecture_entry(ENTRY)["ok"]
    after = doc.read_text()
    assert after.startswith(before) and after.rstrip().endswith("numbers needed doubling.")


def test_the_package_tests_run_on_a_copy(repo):
    assert not repo.run_package_tests()["ok"], "nothing written yet"
    write(repo.work, PLUGIN)
    repo.package = "doubler"
    result = repo.run_package_tests()
    assert result["ok"] and result["passed"] == 1, result
    write(repo.work, {f"{PKG}/doubler/__init__.py": "def double(x):\n    return x * 3\n"})
    failed = repo.run_package_tests("doubler")
    assert not failed["ok"] and failed["failed"] == 1 and "assert 63 == 42" in failed["output"]
    # Tests that ran and failed are a finding, not a fault of the call (stage 187.1); a call that
    # could not run any is not.
    assert failed["finding"] and "finding" not in repo.run_package_tests("nopkg")
    assert not list((repo.work).rglob("__pycache__")), "the run leaves nothing in the clone"


def test_the_tools_answer_a_refusal_as_a_result(repo):
    tools = {t.name: t for t in repo.tools()}
    assert set(tools) == {"list_repo_files", "read_repo_file", "search_repo", "write_package_file",
                          "edit_package_file", "add_architecture_entry", "run_package_tests",
                          "check_change"}
    out = json.loads(tools["write_package_file"].invoke({"path": "api/server.py", "content": "x"}))
    assert out["ok"] is False and "outside what this change may touch" in out["error"]
    out = json.loads(tools["read_repo_file"].invoke({"path": "rag_pipeline/tests/test_core.py",
                                                     "start_line": None, "max_lines": None}))
    assert out["ok"] and out["from"] == 1, "a null is the default (accept_null_defaults)"


def _call(name, args, i):
    return {"name": name, "args": args, "id": f"call_{i}", "type": "tool_call"}


def _script():
    steps = [("read_repo_file", {"path": "rag_pipeline/tests/test_core.py"})]
    steps += [("write_file", {"path": p, "content": t}) for p, t in PLUGIN.items()]
    steps += [("add_architecture_entry", {"text": ENTRY}), ("run_tests", {})]
    replies = [AIMessage(content="", tool_calls=[_call(n, a, i)]) for i, (n, a) in enumerate(steps)]
    replies.append(AIMessage(content="Added the doubler plugin and its test; 1 passed."))
    return ScriptedModel(messages=iter(replies))


def test_a_dry_run_with_the_agents_loop_is_graded_and_opens_nothing(source, monkeypatch):  # noqa: F811
    def engine(work, prompt):
        return ae.agent_engine(work, prompt, llm=_script(), runner=admin_gate.local_runner)

    job = ar.start("Add a doubler plugin", "admin-1", engine=engine, dry_run=True,
                   opener=lambda j, w: pytest.fail("a dry run opened"), background=False)
    assert job["state"] == "graded" and job["verdict"] == "pass", job.get("error")
    assert job["dry_run"] is True and not job["pr_url"]
    assert "Draft: a person reviews and merges." in job["pr_preview"]
    assert "- write_file" in job["transcript"] and "1 passed" in job["transcript"]
    assert ar.list_jobs("admin-1")[0]["dry_run"] is True


def test_an_engine_that_answers_in_words_waits_for_the_admin(source):  # noqa: F811
    """Until stage 348 this was a failed run. Nothing failed: the engine said something, and the admin
    goes on from there."""
    def engine(work, prompt):
        return ae.agent_engine(work, prompt, llm=ScriptedModel(messages=iter([AIMessage(content="Nothing to do.")])))

    job = ar.start("Anything", "admin-1", engine=engine, dry_run=True, background=False)
    assert job["state"] == "needs_input" and "the engine wrote nothing" in job["error"]
    assert job["transcript"].endswith("Nothing to do.") and not job["verdict"]


def test_a_real_run_without_a_token_is_refused_before_it_starts(source, monkeypatch):  # noqa: F811
    monkeypatch.delenv(ar.TOKEN_ENV, raising=False)
    with pytest.raises(ar.AdminRunError, match="start a dry run"):
        ar.start("Add a doubler plugin", "admin-1", background=False)


def test_the_default_engine_is_the_agents_loop():
    assert ar.default_engine() is ae.agent_engine


def test_searches_that_find_nothing_are_not_read_as_repeats(source):  # noqa: F811
    """Stage 173.1, from the prototype server's first dry run (2026-12-03): three different
    searches that found nothing returned the same bytes, the progress rule read them as repeats,
    and the run ended before any write. Each result now names its own query."""
    steps = [("search_repo", {"pattern": p, "directory": "docs"})
             for p in ("Adding to this document", "How to add an entry", "Entry format")]
    steps += [("write_file", {"path": p, "content": t}) for p, t in PLUGIN.items()]
    steps += [("add_architecture_entry", {"text": ENTRY}), ("run_tests", {})]
    replies = [AIMessage(content="", tool_calls=[_call(n, a, i)]) for i, (n, a) in enumerate(steps)]
    replies.append(AIMessage(content="Added the doubler plugin; 1 passed."))

    def engine(work, prompt):
        return ae.agent_engine(work, prompt, llm=ScriptedModel(messages=iter(replies)),
                               runner=admin_gate.local_runner)

    job = ar.start("Add a doubler plugin", "admin-1", engine=engine, dry_run=True, background=False)
    assert job["state"] == "graded", job.get("error")
    assert "[Stopped" not in job["transcript"]


def test_an_empty_search_names_its_query(repo):
    a, b = repo.search_repo("nothing here"), repo.search_repo("nor here", "docs", "*.md")
    assert a["matches"] == b["matches"] == [] and a != b
    assert b["pattern"] == "nor here" and b["directory"] == "docs" and b["glob"] == "*.md"


def test_each_change_to_a_file_answers_with_what_the_file_is_now(repo):
    """Stage 180: on the prototype server four successful edits of one file returned the same
    bytes ({ok, path, package}), and the progress rule read the last two as repeats and ended the
    run mid-refactor, before its tests and its entry (job 10714e1521f4, round 2). The same holds for
    a rewrite with as many lines, and for two entries of one length."""
    path = f"{PKG}/doubler/__init__.py"
    first = repo.write_package_file(path, "a = 1\nb = 1\n")
    second = repo.write_package_file(path, "a = 2\nb = 1\n")
    assert first["ok"] and second["ok"] and first != second
    e1, e2 = repo.edit_package_file(path, "a = 2", "a = 3"), repo.edit_package_file(path, "b = 1", "b = 3")
    assert e1["ok"] and e2["ok"] and e1 != e2
    assert e1["line"] == 1 and e2["line"] == 2 and e2["lines"] == 2
    n1 = repo.add_architecture_entry("## One\n\n" + "x" * 50)
    n2 = repo.add_architecture_entry("## Two\n\n" + "y" * 50)
    assert n1["ok"] and n2["ok"] and n1 != n2


def test_an_entry_written_again_replaces_the_one_this_change_added(repo):
    """Stage 346: a run that was cut and went on wrote its entry a second time, under the same title."""
    doc = repo.work / admin_gate.ARCH_DOC
    base = doc.read_text()
    repo.add_architecture_entry("## One\n\n" + "x" * 50)
    repo.add_architecture_entry("## Two\n\n" + "y" * 50 + "\n\n### Within it\n\nmore")
    repo.add_architecture_entry("## One\n\n" + "z" * 50)
    now = doc.read_text()
    assert now.startswith(base) and "x" * 50 not in now and "### Within it" in now
    assert [ln for ln in now[len(base):].splitlines() if ln.startswith("## ")] == ["## Two", "## One"]
    old = base.strip().splitlines()[0]
    assert repo.add_architecture_entry(old + "\n\n" + "w" * 50)["ok"]
    assert doc.read_text().startswith(base), "the base's own entries are never replaced"


def test_a_file_given_as_the_directory_is_searched_and_a_missing_one_is_named(repo):
    """Stage 179: on the prototype server the engine passed a FILE as ``directory``
    ("agent_runtime/plugins/builtin.py", pattern "order=") five times in one run. Each came back
    empty, because the prefix became "builtin.py/", and the run spent its 30 calls before writing
    its tests (job 10714e1521f4). A file is now searched; a path that is neither is an error."""
    one = repo.search_repo(r"6 \* 7", "rag_pipeline/tests/test_core.py")
    assert one["ok"] and one["matches"] == ["rag_pipeline/tests/test_core.py:2: assert 6 * 7 == 42"]
    gone = repo.search_repo("x", "rag_pipeline/nowhere")
    assert not gone["ok"] and "rag_pipeline/nowhere" in gone["error"]


def test_a_dry_run_keeps_the_change_it_graded(source):  # noqa: F811
    """Stage 173.2: the prototype server's passing dry run left no copy of the change. The clone is
    deleted, nothing is pushed, and the transcript cuts arguments short."""
    def engine(work, prompt):
        return ae.agent_engine(work, prompt, llm=_script(), runner=admin_gate.local_runner)

    job = ar.start("Add a doubler plugin", "admin-1", engine=engine, dry_run=True, background=False)
    assert job["state"] == "graded", job.get("error")
    for path, text in PLUGIN.items():
        assert path in job["diff"]
    assert "+    return x * 2" in job["diff"] and "+A doubler plugin, because numbers needed doubling." in job["diff"]
    assert "```diff\n" in job["pr_preview"] and "+    return x * 2" in job["pr_preview"]
    assert ar.get(job["id"], "admin-1")["diff"] == job["diff"]
    assert "diff" not in ar.list_jobs("admin-1")[0], "the list stays small"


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


# --- stage 177: the base's registry-wide tests run in the engine's own test call ----------------

# A rule that holds across plugins, as test_ask_user's "bound last" does: no package's tools may
# go after position 240. The package's own tests cannot see it.
REGISTRY_RULE = {
    "rag_pipeline/tests/test_registry_rule.py":
        "import importlib, pkgutil\n"
        "import agent_runtime.plugins.packages as packages\n\n\n"
        "def registry():\n"
        "    return {m.name: importlib.import_module(f'{packages.__name__}.{m.name}')\n"
        "            for m in pkgutil.iter_modules(packages.__path__)}\n\n\n"
        "def test_every_package_binds_before_ask_user():\n"
        "    for name, module in registry().items():\n"
        "        assert getattr(module, 'ORDER', 0) < 240, name\n",
}
LATE = "ORDER = 300\n\n\ndef double(x):\n    return x * 2\n"


def test_a_rule_across_plugins_fails_the_engines_own_test_run(repo):
    write(repo.work, REGISTRY_RULE)
    write(repo.work, PLUGIN)
    write(repo.work, {f"{PKG}/doubler/__init__.py": LATE})
    assert repo.registry_tests() == ["rag_pipeline/tests/test_registry_rule.py"]
    result = repo.run_package_tests("doubler")
    assert result["passed"] == 1, "the package's own test passes"
    assert not result["ok"], result
    reg = result["registry_tests"]
    assert not reg["ok"] and reg["failing"] == [
        "rag_pipeline/tests/test_registry_rule.py::test_every_package_binds_before_ask_user"]
    assert "registry" in result["summary"] or "every plugin" in result["summary"]
    write(repo.work, {f"{PKG}/doubler/__init__.py": LATE.replace("300", "230")})
    fixed = repo.run_package_tests("doubler")
    assert fixed["ok"] and fixed["registry_tests"]["ok"] and fixed["registry_tests"]["passed"] == 1, fixed


def test_the_registry_tests_wait_for_the_package_and_are_not_run_twice_on_one_package(repo, monkeypatch):
    write(repo.work, REGISTRY_RULE)
    write(repo.work, PLUGIN)
    write(repo.work, {f"{PKG}/doubler/__init__.py": "def double(x):\n    return x * 3\n"})
    calls = []
    real = admin_gate.local_runner

    def counting(tree, argv, timeout):  # noqa: ANN001
        calls.append([a for a in argv if a.endswith(".py") or "plugin_packages" in a])
        return real(tree, argv, timeout)

    repo.runner = counting
    failing = repo.run_package_tests("doubler")
    assert not failing["ok"] and "registry_tests" not in failing, "the package's own failure first"
    write(repo.work, PLUGIN)
    assert repo.run_package_tests("doubler")["ok"]
    again = repo.run_package_tests("doubler")
    assert again["ok"] and again["registry_tests"].get("repeat")
    assert sum(1 for c in calls if "rag_pipeline/tests/test_registry_rule.py" in c) == 1, calls


def test_a_plugin_made_in_the_core_scope_meets_every_other_plugin_too(core_repo):
    """Stage 355: a plugin is now mostly made there, and what stage 177 found holds there as well."""
    write(core_repo.work, REGISTRY_RULE)
    git(core_repo.work, "add", "-A")
    git(core_repo.work, "-c", "user.name=t", "-c", "user.email=t@example.org", "commit", "-q", "-m", "a rule")
    core_repo.write_file("agent_runtime/retries.py", "RETRIES = 0\n")
    core_repo.write_file(*list(CORE_FILES.items())[1])
    assert "registry_tests" not in core_repo.run_tests(), "a change that touches no plugin does not wait for them"
    for path, text in {**PLUGIN, f"{PKG}/doubler/__init__.py": LATE}.items():
        core_repo.write_file(path, text)
    late = core_repo.run_tests()
    assert late["passed"] == 2 and not late["ok"] and late["finding"], late
    assert late["registry_tests"]["failing"] == [
        "rag_pipeline/tests/test_registry_rule.py::test_every_package_binds_before_ask_user"]
    assert "tests_not_run" in core_repo.check_change(), "they have not passed on this change"
    core_repo.write_file(f"{PKG}/doubler/__init__.py", LATE.replace("300", "230"))
    assert core_repo.run_tests()["ok"] and "tests_not_run" not in core_repo.check_change()


def test_this_repository_s_registry_tests_include_ask_user_s_and_the_prompt_respects_it():
    root = Path(__file__).resolve().parents[2]
    tools = ae.RepoTools(root)
    assert "rag_pipeline/tests/test_ask_user.py" in tools.registry_tests()
    from agent_runtime import plugins
    ask = next(p for p in plugins.registry().plugins() if p.id == "ask_user")
    import re
    shown = [int(n) for n in re.findall(r"order=(\d+)", ae.SYSTEM_PROMPT)]
    assert shown and all(n < ask.order_for("analyze") for n in shown), \
        "the prompt's example must not teach an order that binds after ask_user"


def test_the_engine_s_model_streams_so_a_long_reply_is_not_silence(monkeypatch):
    """Stage 188. The 240 s limit is on silence between chunks; a non-streamed call that writes
    8,548 tokens sends nothing until it is done (stage 184.1 timed out twice that way)."""
    from agent_runtime import executor_factory
    from agent_runtime.model_client_langchain import OwnChatModel

    built = OwnChatModel(model="deepseek-v4-flash", api_key="placeholder")
    monkeypatch.setattr(executor_factory, "build_llm", lambda **_: built)
    llm = ae.engine_llm()
    assert llm.streaming is True
    assert built.streaming is False            # a copy: the process's own model is not changed


def test_a_model_with_no_streaming_switch_is_used_as_it_is(monkeypatch):
    from agent_runtime import executor_factory

    plain = object()
    monkeypatch.setattr(executor_factory, "build_llm", lambda **_: plain)
    assert ae.engine_llm() is plain


def test_check_change_reads_the_working_tree_with_the_gate_s_rules(repo):
    """Stage 188: the gate's static rules, before the run ends."""
    write(repo.work, PLUGIN)
    repo.package = "doubler"
    found = repo.check_change()
    assert not found["ok"] and any("adds no entry" in r for r in found["reasons"]), found
    assert f"A {PKG}/doubler/__init__.py" in found["changed"]
    assert found["finding"], "a failing check is what it found, not a fault of the call"
    repo.add_architecture_entry(ENTRY)
    assert repo.check_change()["ok"]
    write(repo.work, {f"{PKG}/doubler/__init__.py": "import pytest\n\ndef double(x):\n    return x * 2\n"})
    reached = repo.check_change()
    assert not reached["ok"] and "reaches outside itself" in reached["reasons"][0]


def test_a_change_the_gate_would_refuse_is_handed_back_once_before_the_run_ends(source):  # noqa: F811
    """The 4a run of stage 184.1 ended without its architecture entry; the gate refused it a run
    later. Now the engine is told before it ends, and fixes it in the same run."""
    steps = [("write_file", {"path": p, "content": t}) for p, t in PLUGIN.items()]
    replies = [AIMessage(content="", tool_calls=[_call(n, a, i)]) for i, (n, a) in enumerate(steps)]
    replies.append(AIMessage(content="Added the doubler plugin."))
    replies.append(AIMessage(content="", tool_calls=[_call("add_architecture_entry", {"text": ENTRY}, 9)]))
    replies.append(AIMessage(content="Added the entry too."))

    def engine(work, prompt):
        return ae.agent_engine(work, prompt, llm=ScriptedModel(messages=iter(replies)),
                               runner=admin_gate.local_runner)

    job = ar.start("Add a doubler plugin", "admin-1", engine=engine, dry_run=True, background=False)
    events = ar.events(job["id"], "admin-1")
    refused, untried = [e["text"] for e in events if e["kind"] == "check"]
    assert "adds no entry" in refused and "nothing has used the change" in untried, "each is said once"
    assert job["state"] == "graded" and job["verdict"] == "pass", job.get("error")


# --- stage 189: the core scope -----------------------------------------------------------------

CORE_FILES = {
    "agent_runtime/retries.py": "RETRIES = 0\n",
    "rag_pipeline/tests/test_retries.py":
        "from agent_runtime import retries\n\n\ndef test_no_retry():\n    assert retries.RETRIES == 0\n",
}
CORE_ENTRY = "\n## No retries\n\nOne model request attempt instead of two, because a stall cost two timeouts.\n"


@pytest.fixture
def core_repo(source, tmp_path):  # noqa: F811
    work = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", "--no-local", str(source), str(work)], check=True)
    return ae.RepoTools(work, runner=admin_gate.local_runner, work_root=tmp_path / "scratch", scope="core")


def test_the_core_scope_writes_the_agents_code_and_new_tests_only(core_repo):
    for path, text in CORE_FILES.items():
        assert core_repo.write_file(path, text)["ok"]
    for bad, why in (("rag_pipeline/tests/helpers.py", "a test helper"),
                     ("agent_runtime/identity.py", "protected (identity)"),
                     ("map-ui-prototype/src/App.tsx", "the frontend"),
                     ("gis_harness/score.py", "protected (the harness)"),   # AGENTS.md is held since stage 213
                     ("rag_pipeline/tests/conftest.py", "steers pytest"),
                     ("docs/agent-architecture-changes.md", "add_architecture_entry")):
        with pytest.raises(ValueError, match=re.escape(why)):
            core_repo.write_file(bad, "x\n")
    assert core_repo.edit_file("agent_runtime/retries.py", "RETRIES = 0", "RETRIES = 0  # one attempt")["ok"]
    assert "review" not in core_repo.write_file("rag_pipeline/tests/test_new_one.py", "def test_a():\n    pass\n")
    rewritten = core_repo.edit_file("rag_pipeline/tests/test_core.py", "6 * 7 == 42", "7 * 6 == 42")
    assert rewritten["ok"] and "person's review" in rewritten["review"], "stage 190"
    assert core_repo.check_change()["tests_rewritten"]["modified"] == ["rag_pipeline/tests/test_core.py"]
    assert {t.name for t in core_repo.tools()} == {
        "list_repo_files", "read_repo_file", "search_repo", "write_file", "edit_file",
        "add_architecture_entry", "run_tests", "check_change"}


def test_the_core_scope_runs_the_change_s_tests_and_the_base_s_tests_that_name_its_modules(core_repo):
    write(core_repo.work, {"rag_pipeline/tests/test_core.py":
                           "def test_the_answer():\n    assert 6 * 7 == 42\n"})   # unchanged
    for path, text in CORE_FILES.items():
        core_repo.write_file(path, text)
    result = core_repo.run_tests()
    assert result["ok"] and result["ran"] == ["rag_pipeline/tests/test_retries.py"], result
    named = core_repo.run_tests("rag_pipeline/tests/test_core.py")
    # Stage 194: a named run also runs the tests that name a module the change touched.
    assert named["ok"] and named["ran"] == ["rag_pipeline/tests/test_core.py",
                                            "rag_pipeline/tests/test_retries.py"]
    assert not core_repo.run_tests("agent_runtime/retries.py")["ok"], "only test paths"
    core_repo.write_file("agent_runtime/retries.py", "RETRIES = 1\n")
    failed = core_repo.run_tests()
    assert not failed["ok"] and failed["finding"]


def test_check_change_in_the_core_scope(core_repo):
    core_repo.write_file("agent_runtime/retries.py", "RETRIES = 0\n")
    found = core_repo.check_change()
    assert not found["ok"] and any("no new test file" in r for r in found["reasons"])
    assert any("adds no entry" in r for r in found["reasons"])
    core_repo.write_file(*list(CORE_FILES.items())[1])
    core_repo.add_architecture_entry(CORE_ENTRY)
    found = core_repo.check_change()
    assert found["ok"] and found["own_tests"] == ["rag_pipeline/tests/test_retries.py"], found
    core_repo.write_file("agent_runtime/retries.py", "import atexit\nRETRIES = 0\n")
    assert "reaches the grading process" in core_repo.check_change()["reasons"][0]


def _core_script():
    steps = [("write_file", {"path": p, "content": t}) for p, t in CORE_FILES.items()]
    steps += [("add_architecture_entry", {"text": CORE_ENTRY}), ("run_tests", {})]
    replies = [AIMessage(content="", tool_calls=[_call(n, a, i)]) for i, (n, a) in enumerate(steps)]
    replies.append(AIMessage(content="Set retries to 0, with a test; 1 passed."))
    return ScriptedModel(messages=iter(replies))


def test_a_core_dry_run_is_graded_in_the_core_scope(source):  # noqa: F811
    def engine(work, prompt):
        assert "a person reviews every rewritten test" in prompt
        return ae.agent_engine(work, prompt, llm=_core_script(), runner=admin_gate.local_runner)

    job = ar.start("Use one model request attempt", "admin-1", engine=engine, dry_run=True,
                   background=False, scope="core")
    assert job["state"] == "graded" and job["verdict"] == "pass", job.get("error")
    assert job["scope"] == "core" and job["report"]["allowed_scope"] == "core"
    assert job["report"]["tests"]["own_tests"]["passed"] == 1
    events = ar.events(job["id"], "admin-1")
    assert events[0]["scope"] == "core"


def _names_tools(seen):
    def engine(work, prompt):
        seen.append({t.name for t in ae.RepoTools(work, scope=ar.current_scope()).tools()})
        return {"ok": False, "error": "stop"}
    return engine


def test_a_change_may_touch_what_the_deployment_allows(source, monkeypatch):  # noqa: F811
    """Stage 355. An admin was asked beforehand whether a change is a plugin or the agent itself, and a
    request that needed the other one could write nothing."""
    with pytest.raises(ar.AdminRunError, match="scope must be one of"):
        ar.start("x", "admin-1", engine=lambda w, p: {}, dry_run=True, background=False, scope="everything")
    seen = []
    wide = ar.start("x", "admin-1", engine=_names_tools(seen), dry_run=True, background=False)
    ar.start("x", "admin-1", engine=_names_tools(seen), dry_run=True, background=False, scope="plugin")
    assert "write_file" in seen[0] and "write_package_file" in seen[1] and "write_file" not in seen[1]

    monkeypatch.setattr(ar, "widest_scope", lambda: "plugin")
    assert ar.about()["scope"] == "plugin"
    with pytest.raises(ar.AdminRunError, match="one plugin only"):
        ar.start("x", "admin-1", engine=lambda w, p: {}, dry_run=True, background=False, scope="core")
    ar.start("x", "admin-1", engine=_names_tools(seen), dry_run=True, background=False)
    again = ar.follow_up(wide["id"], "admin-1", "Go on", engine=_names_tools(seen), background=False)
    assert all("write_file" not in names for names in seen[2:]) and len(seen) == 4
    assert again["scope"] == "plugin", "a run from before the rule keeps to it from now on"


def test_the_deployment_s_rule_is_read_from_its_profile(monkeypatch, tmp_path):
    from agent_runtime import plugins

    path = tmp_path / "release.json"
    path.write_text(json.dumps({"admin": {"scope": "plugin"}}))
    try:
        plugins.reset_registry()
        assert ar.widest_scope() == "core"
        monkeypatch.setenv("AGENT_PROFILE", str(path))
        plugins.reset_registry()
        assert ar.widest_scope() == "plugin"
    finally:
        monkeypatch.undo()
        plugins.reset_registry()


# --- stage 191: the core as small as the task allows -------------------------------------------

def test_check_change_reports_the_core_footprint_apart_from_packages_and_tests(core_repo):
    core_repo.write_file("agent_runtime/retries.py", "RETRIES = 0\nMORE = 1\n")
    core_repo.write_file("agent_runtime/plugins/packages/notes/__init__.py", "X = 1\nY = 2\nZ = 3\n")
    core_repo.write_file(*list(CORE_FILES.items())[1])
    foot = core_repo.check_change()["core_footprint"]
    assert foot == {"lines": 2, "files": {"agent_runtime/retries.py": {"added": 2, "removed": 0}},
                    "packages": ["notes"]}, foot
    core_repo.edit_file("agent_runtime/retries.py", "MORE = 1\n", "")
    assert core_repo.check_change()["core_footprint"]["lines"] == 1


def test_the_core_prompt_asks_for_a_plugin_first_and_no_substitute_file():
    assert "plugin package" in ae.CORE_SYSTEM_PROMPT and "core_footprint" in ae.CORE_SYSTEM_PROMPT
    assert "Do not change\nanother file in its place" in ae.CORE_SYSTEM_PROMPT
    assert ae.PACKAGE in ae.CORE_SYSTEM_PROMPT and ae.PACKAGE in ae.SYSTEM_PROMPT, "how one is made is said in both"


# --- stage 190.2: an edit copied from read_repo_file ----------------------------------------------

PROMPTS = ('CAPABILITY_AGENT_PROMPT = (\n'
           '    "You answer questions about the agent\'s tools — what it can do.\\n"\n'
           '    "Quote total_tools when asked how many.\\n"\n'
           ')\n')


def test_an_edit_copied_with_read_repo_file_s_line_numbers_still_lands(core_repo):
    core_repo.write_file("agent_runtime/prompts_x.py", PROMPTS)
    shown = core_repo.read_repo_file("agent_runtime/prompts_x.py")["text"].split("\n")
    old = shown[2]                                   # "    3      \"Quote total_tools ..."
    assert old.lstrip().startswith("3  ")
    got = core_repo.edit_file("agent_runtime/prompts_x.py", old,
                              old.replace("total_tools", "available_to_you"))
    assert got["ok"] and "line numbers" in got["note"], got
    text = (core_repo.work / "agent_runtime/prompts_x.py").read_text()
    assert '    "Quote available_to_you when asked how many.\\n"\n' in text and "    3  " not in text


def test_a_snippet_that_is_not_in_the_file_gets_the_file_s_own_nearest_text(core_repo):
    core_repo.write_file("agent_runtime/prompts_x.py", PROMPTS)
    wrong = '      "You answer questions about the agent\'s tools - what it can do.\\n"'   # 6 spaces, a hyphen
    got = core_repo.edit_file("agent_runtime/prompts_x.py", wrong, "x")
    assert not got["ok"] and got["nearest"]["line"] == 2
    assert got["nearest"]["text"] == '    "You answer questions about the agent\'s tools — what it can do.\\n"'
    assert got["nearest"]["non_ascii"] == ["— U+2014"]
    assert core_repo.edit_file("agent_runtime/prompts_x.py", got["nearest"]["text"], "    \"x\"")["ok"]


# --- stage 243: the plugin scope's edit, the same as the core scope's ----------------------------
# On the scratch server, S3 (revise a prompt, plugin scope) sent edit_package_file the same snippet
# three times, was told "appears 0 times" each time with nothing to copy from, and ended on the
# progress rule having written nothing. Stage 190.2 had taught edit_file both answers; the
# package's edit was a copy of the old code and learnt neither.

NOTES_INIT = "agent_runtime/plugins/packages/notes/__init__.py"


def test_a_package_edit_copied_with_read_repo_file_s_line_numbers_still_lands(repo):
    repo.write_package_file(NOTES_INIT, PROMPTS)
    shown = repo.read_repo_file(NOTES_INIT)["text"].split("\n")
    old = shown[2]
    assert old.lstrip().startswith("3  ")
    got = repo.edit_package_file(NOTES_INIT, old, old.replace("total_tools", "available_to_you"))
    assert got["ok"] and "line numbers" in got["note"] and got["package"] == "notes", got
    text = (repo.work / NOTES_INIT).read_text()
    assert '    "Quote available_to_you when asked how many.\\n"\n' in text and "    3  " not in text


def test_a_package_snippet_that_is_not_in_the_file_gets_the_file_s_own_nearest_text(repo):
    repo.write_package_file(NOTES_INIT, PROMPTS)
    wrong = '      "You answer questions about the agent\'s tools - what it can do.\\n"'
    got = repo.edit_package_file(NOTES_INIT, wrong, "x")
    assert not got["ok"] and got["nearest"]["line"] == 2, got
    assert got["nearest"]["non_ascii"] == ["— U+2014"]
    assert repo.edit_package_file(NOTES_INIT, got["nearest"]["text"], '    "x"')["ok"]


# --- stage 194: a named run cannot skip the tests of a module the change touched ----------------

def test_a_named_run_also_runs_the_base_s_tests_of_a_changed_module(core_repo):
    # As on the prototype server: the run changed model_client.py, named only the test it had
    # rewritten, and submitted; four tests of test_model_client.py then failed the grade.
    write(core_repo.work, {"agent_runtime/client_limits.py": "LIMIT = 240\n",
                           "rag_pipeline/tests/test_client_limits.py":
                               "from agent_runtime import client_limits\n\n\n"
                               "def test_the_limit():\n    assert client_limits.LIMIT == 240\n"})
    subprocess.run(["git", "-C", str(core_repo.work), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(core_repo.work), "-c", "user.email=t@example.org", "-c", "user.name=T",
                    "commit", "-q", "-m", "base module"], check=True)
    for path, text in CORE_FILES.items():
        core_repo.write_file(path, text)
    core_repo.edit_file("agent_runtime/client_limits.py", "LIMIT = 240", "LIMIT = 0")
    got = core_repo.run_tests("rag_pipeline/tests/test_retries.py")
    assert not got["ok"], "the base's test of the changed module ran and failed"
    assert got["also_ran"] == ["rag_pipeline/tests/test_client_limits.py"]


def test_check_change_says_when_the_tests_have_not_passed_on_the_change_as_it_stands(core_repo):
    for path, text in CORE_FILES.items():
        core_repo.write_file(path, text)
    core_repo.add_architecture_entry(CORE_ENTRY)
    assert "tests_not_run" in core_repo.check_change()
    assert core_repo.run_tests()["ok"]
    assert "tests_not_run" not in core_repo.check_change()
    core_repo.edit_file("agent_runtime/retries.py", "RETRIES = 0", "RETRIES = 0  # one attempt")
    assert "tests_not_run" in core_repo.check_change(), "an edit after the run needs another run"


class _BlipError(Exception):
    """What Lumen raised mid-reply on the scratch server (stage 217): no status, a transient text."""


class _BlippingModel(ScriptedModel):
    blips: int = 1
    calls: int = 0

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):  # noqa: ANN001
        type(self).calls += 1
        if type(self).blips:
            type(self).blips -= 1
            raise _BlipError("Upstream error. Please try again.")
        return super()._generate(messages, stop=stop, run_manager=run_manager, **kwargs)


def test_an_upstream_blip_does_not_end_the_engine_s_run(source, monkeypatch):  # noqa: F811
    """Replay stage 197 ended after 688 s on one "Upstream error. Please try again." from Lumen.
    The engine's session is now asked about a failed request, and upstream_retry sends it again."""
    from agent_runtime import request_errors

    monkeypatch.setattr(request_errors, "RETRY_PAUSE_S", 0.0)
    _BlippingModel.blips, _BlippingModel.calls = 1, 0

    def engine(work, prompt):
        return ae.agent_engine(work, prompt, llm=_BlippingModel(messages=iter([AIMessage(content="Nothing to do.")])))

    job = ar.start("Anything", "admin-1", engine=engine, dry_run=True, background=False)
    assert "Upstream error" not in (job.get("error") or ""), job.get("error")
    assert job["state"] == "needs_input" and "the engine wrote nothing" in job["error"]
    assert _BlippingModel.calls == 2, "the same request, sent twice"


def test_the_engine_is_never_given_step_context(source, monkeypatch):  # noqa: F811
    """Only the failed-request hook reaches the engine: plugins' step context is for a user's turn."""
    from agent_runtime import code_loop

    seen = {}
    real = code_loop.open_session

    def spy(**kw):
        seen.update(kw)
        return real(**kw)

    monkeypatch.setattr(code_loop, "open_session", spy)

    def engine(work, prompt):
        return ae.agent_engine(work, prompt, llm=ScriptedModel(messages=iter([AIMessage(content="Nothing to do.")])))

    ar.start("Anything", "admin-1", engine=engine, dry_run=True, background=False)
    assert seen.get("step_context") is None
    turn = seen["request_errors"]
    assert turn.peer == "code" and turn.handles.get("admin_engine") is True


# --- stage 218: a run the step limit ends -------------------------------------------------------

def test_a_run_the_step_limit_ends_mid_change_fails_and_keeps_what_it_wrote(source, monkeypatch):  # noqa: F811
    """Stage 201's replay: the engine ran out of steps mid-edit, reported ok, and the gate refused
    the change a run later for the two things the end-of-run check names. Now the run says it ran
    out, names what the gate would refuse, and keeps the change for a follow-up."""
    monkeypatch.setenv(ae.STEPS_ENV, "5")
    monkeypatch.setenv(ar.AUTO_ENV, "0")        # that it goes on by itself is test_admin_run_goes_on.py's
    path, text = next(iter(PLUGIN.items()))
    replies = [AIMessage(content="", tool_calls=[_call("write_file", {"path": path, "content": text}, 0)])]
    scratch = path.rsplit("/", 1)[0] + "/notes.py"
    replies += [AIMessage(content="", tool_calls=[_call("write_file",
                                                        {"path": scratch, "content": f"STEP = {i}\n"}, i)])
                for i in range(1, 10)]

    def engine(work, prompt):
        return ae.agent_engine(work, prompt, llm=ScriptedModel(messages=iter(replies)),
                               runner=admin_gate.local_runner)

    job = ar.start("Add a doubler plugin", "admin-1", engine=engine, dry_run=True, background=False)
    assert job["state"] == "failed" and not job["verdict"], "a change cut off is not graded"
    assert "all 5 of its model calls" in job["error"] and "adds no entry" in job["error"], job["error"]
    assert "+    return x * 2" in job["diff"], "what it wrote is kept"
    [engine_event] = [e for e in ar.events(job["id"], "admin-1") if e["kind"] == "engine"]
    assert engine_event["ended"] == "step_limit" and engine_event["ok"] is False


def test_the_engine_gets_its_own_step_limit_above_the_loop_s_default(source, monkeypatch):  # noqa: F811
    from agent_runtime import code_loop

    monkeypatch.setenv(code_loop.MAX_STEPS_ENV, "3")
    monkeypatch.setenv(ae.STEPS_ENV, "8")
    job = ar.start("Add a doubler plugin", "admin-1", dry_run=True, background=False,
                   engine=lambda work, prompt: ae.agent_engine(work, prompt, llm=_script(),
                                                               runner=admin_gate.local_runner))
    assert job["state"] == "graded" and job["verdict"] == "pass", job.get("error")


def test_check_change_names_a_package_test_the_change_rewrote(repo):
    """Stage 265: the plugin scope grades a rewritten package test as the core scope does, and the
    pre-submit check says so, as the write already did."""
    write(repo.work, PLUGIN)
    git(repo.work, "add", "-A")
    # Its own identity: a clone does not carry the source's, and the grading container has no
    # global one (stage 267).
    git(repo.work, "-c", "user.email=t@example.org", "-c", "user.name=T", "commit", "-q", "-m", "the doubler")
    repo.package = "doubler"
    test_file = f"{PKG_TESTS}/doubler/test_doubler.py"
    edited = repo.edit_file(test_file, "double(21) == 42", "double(2) == 4")
    assert edited["ok"] and "review" in edited
    repo.add_architecture_entry(ENTRY)
    found = repo.check_change()
    assert found["tests_rewritten"] == {"modified": [test_file], "deleted": []}
    assert "person reviews" in found["review"]


def test_a_large_file_is_searched_and_one_left_out_is_named(repo, monkeypatch):
    """Stage 308: ``search_repo`` skipped any file over 1 MB and said nothing, and the architecture
    doc is 2,040,138 bytes. On the prototype server A1 ended on two empty searches for "Adding to
    this document", a heading the doc holds, and stage 300's S1 looped on "The search tool isn't
    matching in this file at all", which was true."""
    doc = repo.work / "docs/agent-architecture-changes.md"
    doc.write_text(doc.read_text(encoding="utf-8") + ("filler line\n" * 200_000)
                   + "## Adding to this document {#adding-to-this-document}\n", encoding="utf-8")
    assert doc.stat().st_size > 2_000_000
    found = repo.search_repo("Adding to this document", "docs")
    assert found["count"] == 1 and found["matches"][0].startswith("docs/agent-architecture-changes.md:")
    assert "skipped" not in found

    monkeypatch.setattr(ae, "MAX_SEARCH_BYTES", 1_000_000)
    left_out = repo.search_repo("Adding to this document", "docs")
    assert left_out["count"] == 0
    assert left_out["skipped"] == [{"path": "docs/agent-architecture-changes.md",
                                    "bytes": doc.stat().st_size}]
    assert "read_repo_file and a line range" in left_out["note"]


def test_a_run_the_progress_rule_would_end_is_told_first_what_the_gate_would_refuse(source):  # noqa: F811
    """Stage 310: in seeded runs S2 (stages 300 and 308) the engine wrote its fix, then spent two
    steps that added nothing, and the progress rule ended the run before its end-of-run check could
    say the change had no test and no entry. The gate refused it a grade later. The owner's check
    is now asked before the progress rule ends a run, once."""
    init, test = f"{PKG}/doubler/__init__.py", f"{PKG_TESTS}/doubler/test_doubler.py"
    steps = [("write_file", {"path": init, "content": PLUGIN[init]})]
    steps += [("read_repo_file", {"path": init})] * 3          # the last two add nothing
    steps += [("write_file", {"path": f"{PKG_TESTS}/doubler/__init__.py", "content": ""}),
              ("write_file", {"path": test, "content": PLUGIN[test]}),
              ("add_architecture_entry", {"text": ENTRY}), ("run_tests", {})]
    replies = [AIMessage(content="", tool_calls=[_call(n, a, i)]) for i, (n, a) in enumerate(steps)]
    replies.append(AIMessage(content="Added the doubler plugin with its test and entry; 1 passed."))
    seen = []

    def engine(work, prompt):
        out = ae.agent_engine(work, prompt, llm=ScriptedModel(messages=iter(replies)),
                              runner=admin_gate.local_runner)
        seen.append(out["transcript"])
        return out

    job = ar.start("Add a doubler plugin", "admin-1", engine=engine, dry_run=True, background=False)
    assert job["state"] == "graded" and job["verdict"] == "pass", job.get("error")
    assert "[Stopped" not in seen[0]
    told = [e for e in ar.events(job["id"], "admin-1") if "Before the run ends" in json.dumps(e)]
    assert told, "the timeline shows the check that kept the run going"


def test_the_progress_rule_still_ends_a_run_the_owners_check_has_nothing_against(source, monkeypatch):  # noqa: F811
    """The check is asked once and only when it fails: a run whose change already passes the
    rules, or that already had its check, still ends on the progress rule."""
    from agent_runtime import admin_try
    from agent_runtime.executor_factory import progress_stop_text

    monkeypatch.setattr(admin_try, "no_place", lambda: "not in this test: that it was not tried is a check too")

    init = f"{PKG}/doubler/__init__.py"
    steps = [("write_file", {"path": p, "content": t}) for p, t in PLUGIN.items()]
    steps += [("add_architecture_entry", {"text": ENTRY})]
    steps += [("read_repo_file", {"path": init})] * 3
    replies = [AIMessage(content="", tool_calls=[_call(n, a, i)]) for i, (n, a) in enumerate(steps)]
    replies.append(AIMessage(content="never reached"))
    out = {}

    def engine(work, prompt):
        out.update(ae.agent_engine(work, prompt, llm=ScriptedModel(messages=iter(replies)),
                                   runner=admin_gate.local_runner))
        return out

    ar.start("Add a doubler plugin", "admin-1", engine=engine, dry_run=True, background=False)
    assert progress_stop_text() in out["transcript"]
    assert "Before the run ends" not in out["transcript"]
