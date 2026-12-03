"""Admin mode's engine: the agent's own loop on a clone, with tools held to the repository (stage 173).

The tools on a small repository laid out like this one (test_admin_run's layout): reading anywhere,
writing only one package and its tests, the architecture entry appended, the package's tests run on
a copy. Then a whole dry run, end to end, with a scripted model in place of a real one: the loop
calls the tools, the host commits, the real gate grades, and nothing is opened.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

from agent_runtime import admin_engine as ae
from agent_runtime import admin_gate
from agent_runtime import admin_run as ar

from rag_pipeline.tests.test_admin_run import BASE, ENTRY, PKG, PKG_TESTS, PLUGIN, git, source, write  # noqa: F401


class ScriptedModel(GenericFakeChatModel):
    model_name: str = "scripted"

    def bind_tools(self, tools, **kwargs):  # noqa: ANN001, ANN003
        return self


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
    assert not list((repo.work).rglob("__pycache__")), "the run leaves nothing in the clone"


def test_the_tools_answer_a_refusal_as_a_result(repo):
    tools = {t.name: t for t in repo.tools()}
    assert set(tools) == {"list_repo_files", "read_repo_file", "search_repo", "write_package_file",
                          "edit_package_file", "add_architecture_entry", "run_package_tests"}
    out = json.loads(tools["write_package_file"].invoke({"path": "api/server.py", "content": "x"}))
    assert out["ok"] is False and "outside what this change may touch" in out["error"]
    out = json.loads(tools["read_repo_file"].invoke({"path": "rag_pipeline/tests/test_core.py",
                                                     "start_line": None, "max_lines": None}))
    assert out["ok"] and out["from"] == 1, "a null is the default (accept_null_defaults)"


def _call(name, args, i):
    return {"name": name, "args": args, "id": f"call_{i}", "type": "tool_call"}


def _script():
    steps = [("read_repo_file", {"path": "rag_pipeline/tests/test_core.py"})]
    steps += [("write_package_file", {"path": p, "content": t}) for p, t in PLUGIN.items()]
    steps += [("add_architecture_entry", {"text": ENTRY}), ("run_package_tests", {"package": "doubler"})]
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
    assert "- write_package_file" in job["transcript"] and "1 passed" in job["transcript"]
    assert ar.list_jobs("admin-1")[0]["dry_run"] is True


def test_an_engine_that_writes_nothing_fails_the_run(source):  # noqa: F811
    def engine(work, prompt):
        return ae.agent_engine(work, prompt, llm=ScriptedModel(messages=iter([AIMessage(content="Nothing to do.")])))

    job = ar.start("Anything", "admin-1", engine=engine, dry_run=True, background=False)
    assert job["state"] == "failed" and "the engine wrote nothing" in job["error"]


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
    steps += [("write_package_file", {"path": p, "content": t}) for p, t in PLUGIN.items()]
    steps += [("add_architecture_entry", {"text": ENTRY}), ("run_package_tests", {"package": "doubler"})]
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
