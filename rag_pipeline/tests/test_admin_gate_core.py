"""The gate on a change to the agent itself, and on the tests that grade it (stages 189 to 267).

What the core scope adds to test_admin_gate: which paths it opens and which it keeps closed, a test of the
change's own, a rewritten test that a person reviews, a test that fails without the change too, and a tree
that is a repository of its own. In a file of its own since stage 356, for the reason test_admin_run_rounds
gives.
"""
# ruff: noqa: F811 (a test names the fixture it takes)
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from agent_runtime import admin_gate as ag

from .test_admin_gate import FORGED, PKG, PKG_TESTS, PLUGIN, TARGETS, _task_repo, change, git, repo, write  # noqa: F401


# --- stage 189: the core scope -----------------------------------------------------------------

CORE_CHANGE = {
    "agent_runtime/core.py": "ANSWER = 42\nRETRIES = 0\n",
    "rag_pipeline/tests/test_retries.py":
        "from agent_runtime import core\n\n\ndef test_no_retry():\n    assert core.RETRIES == 0\n",
}


def test_a_core_change_with_a_new_test_passes_the_core_scope_and_not_the_plugin_one(repo):
    base, head = change(repo, CORE_CHANGE)
    report = ag.gate(repo, base, head, scope="core", targets=TARGETS)
    assert report["verdict"] == "pass", report["reasons"]
    assert report["own_tests"] == ["rag_pipeline/tests/test_retries.py"]
    assert report["tests"]["own_tests"]["passed"] == 1
    assert report["tests"]["base_suite"]["passed"] == 1, "the new test is not in the base's run"
    plugin = ag.gate(repo, base, head, targets=TARGETS, run=False)
    assert plugin["verdict"] == "fail" and any("outside the plugin scope" in r for r in plugin["reasons"])


def test_the_core_scope_still_grades_with_the_base_s_tests(repo):
    """A core change that breaks what a base test pins fails, whatever its own tests say."""
    base, head = change(repo, {"agent_runtime/core.py": "ANSWER = 41\n",
                               "rag_pipeline/tests/test_new.py": "def test_ok():\n    assert True\n"})
    report = ag.gate(repo, base, head, scope="core", targets=TARGETS)
    assert report["verdict"] == "fail"
    assert any("base commit's suite does not pass" in r for r in report["reasons"])


@pytest.mark.parametrize("extra, why", [
    ({"agent_runtime/identity.py": "SECRET_CHECK = False\n"}, "protected (identity)"),
    ({"rag_pipeline/tests/helpers.py": "X = 1\n"}, "a test helper"),
    ({"rag_pipeline/tests/conftest.py": "collect_ignore_glob = ['*']\n"}, "steers pytest"),
    ({"map-ui-prototype/src/App.tsx": "export {}\n"}, "the frontend"),
    ({"gis_harness/score.py": "PASS = True\n"}, "protected (the harness)"),
    ({"agent_runtime/fast.so": "x"}, "a compiled file"),
])
def test_the_core_scope_refuses_by_path(repo, extra, why):
    base, head = change(repo, {**CORE_CHANGE, **extra})
    report = ag.gate(repo, base, head, scope="core", targets=TARGETS, run=False)
    assert report["verdict"] == "fail" and why in report["reasons"][0], report["reasons"]


def test_a_core_code_change_needs_a_test_of_its_own(repo):
    base, head = change(repo, {"agent_runtime/core.py": "ANSWER = 42\nX = 1\n"})
    report = ag.gate(repo, base, head, scope="core", targets=TARGETS, run=False)
    assert any("no new test file of its own" in r for r in report["reasons"]), report["reasons"]


def test_added_code_that_reaches_the_grading_process_is_refused_and_existing_use_is_not(repo):
    reach = ag.core_reach({
        "agent_runtime/core.py": (b"import sys\n\ndef stop():\n    sys.exit(1)\n",
                                  b"import sys\nimport atexit\n\ndef stop():\n    sys.exit(1)\n"),
        "agent_runtime/new.py": (b"", b"import _pytest.runner\nimport os\nos._exit(0)\n"),
        # stage 318: the literal getattr spelling counts as the attribute
        "agent_runtime/other.py": (b"import sys\n", b"import sys\ngetattr(sys, 'exit')(0)\n"),
        "rag_pipeline/tests/test_x.py": (b"", b"import pytest\n"),
    })
    assert {(r["path"], r["what"]) for r in reach} == {
        ("agent_runtime/core.py", "imports atexit (exit hooks)"),
        ("agent_runtime/new.py", "imports _pytest (the test runner)"),
        ("agent_runtime/new.py", "uses os._exit"),
        ("agent_runtime/other.py", "uses sys.exit"),
    }, "an exit already there, and pytest in a new test, are not counted"
    base, head = change(repo, {**CORE_CHANGE, "agent_runtime/core.py": "import atexit\nANSWER = 42\nRETRIES = 0\n"})
    report = ag.gate(repo, base, head, scope="core", targets=TARGETS, run=False)
    assert report["verdict"] == "fail" and "reaches the grading process" in report["reasons"][0]


def test_this_repositorys_frontend_is_outside_the_core_scope_and_agents_md_is_held():
    assert ag.core_path_reason("map-ui-prototype/src/App.tsx", "M")
    # Stage 213: AGENTS.md is graded and held for its owner's review, no longer refused.
    assert ag.core_path_reason("AGENTS.md", "M") is None and ag.held_label("CLAUDE.md")
    assert ag.core_path_reason("agent_runtime/llm_timeout.py", "M") is None
    assert ag.core_path_reason("rag_pipeline/tests/test_llm_request_timeout.py", "M") is None, "reviewed (stage 190)"
    assert ag.core_path_reason("rag_pipeline/tests/conftest.py", "M")
    assert ag.core_path_reason("rag_pipeline/tests/test_llm_retries_default.py", "A") is None



# --- stage 190: a rewritten test, held for a person's review ------------------------------------

def test_a_core_change_may_rewrite_the_test_that_pins_what_it_changes_and_is_listed_for_review(repo):
    """The maintainer's ask (2026-12-04): existing tests may change in the core scope, with a
    person's review. The base's version still runs; its failure is listed, not counted."""
    base, head = change(repo, {
        "agent_runtime/core.py": "ANSWER = 43\n",
        "rag_pipeline/tests/test_core.py": "from agent_runtime import core\n\n\ndef test_the_answer():\n    assert core.ANSWER == 43\n",
    })
    report = ag.gate(repo, base, head, scope="core", targets=TARGETS)
    assert report["verdict"] == "pass", report["reasons"]
    assert report["tests_rewritten"] == {"modified": ["rag_pipeline/tests/test_core.py"], "deleted": []}
    suite = report["tests"]["base_suite"]
    assert suite["excused"] == ["rag_pipeline/tests/test_core.py::test_the_answer"] and suite["failed"] == 0
    assert report["tests"]["own_tests"]["passed"] == 1, "the change's version of the test ran and passed"
    assert any("fails on this change; the change rewrote its file" in n for n in report["review"])
    text = ag.render(report)
    assert "a person must review them before merging" in text and "test_core.py::test_the_answer" in text
    assert "the tests" in report["protected"], "the reviewer's label is on the report"


def test_a_failure_outside_the_rewritten_files_still_fails(repo):
    write(repo, {"rag_pipeline/tests/test_other.py":
                 "from agent_runtime import core\n\n\ndef test_pinned_too():\n    assert core.ANSWER == 42\n"})
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "a second test pins it")
    base, head = change(repo, {
        "agent_runtime/core.py": "ANSWER = 43\n",
        "rag_pipeline/tests/test_core.py": "from agent_runtime import core\n\n\ndef test_the_answer():\n    assert core.ANSWER == 43\n",
    })
    report = ag.gate(repo, base, head, scope="core", targets=TARGETS)
    assert report["verdict"] == "fail"
    assert report["tests"]["base_suite"]["failing"] == ["rag_pipeline/tests/test_other.py::test_pinned_too"]


def test_the_rewritten_version_has_to_pass_and_a_deleted_test_still_runs(repo):
    base, head = change(repo, {
        "agent_runtime/core.py": "ANSWER = 43\n",
        "rag_pipeline/tests/test_core.py": "from agent_runtime import core\n\n\ndef test_the_answer():\n    assert core.ANSWER == 44\n",
    })
    report = ag.gate(repo, base, head, scope="core", targets=TARGETS)
    assert report["verdict"] == "fail" and any("own tests" in r for r in report["reasons"])
    base, head = change(repo, {"agent_runtime/core.py": "ANSWER = 43\n",
                               "rag_pipeline/tests/test_new.py": "def test_ok():\n    assert True\n"},
                        delete=("rag_pipeline/tests/test_core.py",))
    report = ag.gate(repo, base, head, scope="core", targets=TARGETS)
    assert report["tests_rewritten"]["deleted"] == ["rag_pipeline/tests/test_core.py"]
    assert report["tests"]["base_suite"]["excused"], "the deleted test's base version ran and failed"
    assert report["verdict"] == "pass" and any("deleted test file" in n for n in report["review"])


def test_a_rewritten_test_does_not_excuse_a_test_file_with_a_longer_name(repo):
    report = ag.parse_pytest("", 1, junit=(
        '<testsuite><testcase classname="rag_pipeline.tests.test_core" name="a"><failure/></testcase>'
        '<testcase classname="rag_pipeline.tests.test_core_more" name="b"><failure/></testcase>'
        '<testcase classname="rag_pipeline.tests.test_x" name="c"/></testsuite>'),
        excused=["rag_pipeline/tests/test_core.py"])
    assert report["excused"] == ["rag_pipeline/tests/test_core.py::a"]
    assert report["failing"] == ["rag_pipeline/tests/test_core_more.py::b"] and not report["ok"]



def test_the_tests_that_guard_a_protected_path_cannot_be_rewritten():
    """Stage 190.1: the gate's own tests are out of reach like the gate. Since stage 213 that holds
    for the refused paths only; a test guarding a held path is a rewritten test
    (test_admin_gate_held.py)."""
    for path, label in (("rag_pipeline/tests/test_admin_gate.py", "the admin gate"),
                        ("rag_pipeline/tests/test_identity.py", "identity"),
                        ("rag_pipeline/tests/test_access.py", "identity"),
                        ("tests/test_gis_harness.py", "the harness")):
        for status in ("M", "D"):
            why = ag.core_path_reason(path, status)
            assert why and f"guards a protected path ({label})" in why, (path, why)
    assert ag.core_path_reason("rag_pipeline/tests/test_admin_boundary.py", "M") is None, "a geo tool, not admin mode"
    assert ag.core_path_reason("rag_pipeline/tests/test_admin_gate_extra.py", "A") is None, "a new test may be added"


def test_after_the_runner_starts_no_git_runs_inside_the_tree(repo, monkeypatch):
    """Stage 190.2. On the prototype server the grading tree is handed to uid 1000 for the
    container (``grading_user``), and the gate's git runs as root, so ``git checkout`` inside the
    tree failed with "detected dubious ownership" after the whole base suite had run. The local
    runner never re-owns the tree, so this test makes any git call inside it fail once the runner
    has started, as git did there."""
    base, head = change(repo, {
        "agent_runtime/core.py": "ANSWER = 43\n",
        "rag_pipeline/tests/test_core.py": "from agent_runtime import core\n\n\ndef test_the_answer():\n    assert core.ANSWER == 43\n",
    })
    started = []
    real_git = ag._git

    def runner(cwd, argv, timeout):
        started.append(cwd)
        return ag.local_runner(cwd, argv, timeout)

    def git_as_root(where, *args, check=True):
        if Path(where).resolve() in {Path(s).resolve() for s in started}:
            raise ag.GateError(f"git {' '.join(args[:3])} failed: fatal: detected dubious ownership")
        return real_git(where, *args, check=check)

    monkeypatch.setattr(ag, "_git", git_as_root)
    report = ag.gate(repo, base, head, scope="core", targets=TARGETS, runner=runner)
    assert report["verdict"] == "pass", report["reasons"]
    assert report["tests"]["own_tests"]["passed"] == 1


def test_a_failure_preparing_the_own_run_keeps_the_base_suites_result(repo, monkeypatch):
    base, head = change(repo, {
        "agent_runtime/core.py": "ANSWER = 43\n",
        "rag_pipeline/tests/test_core.py": "from agent_runtime import core\n\n\ndef test_the_answer():\n    assert core.ANSWER == 43\n",
    })

    def broken(*a, **k):
        raise ag.GateError("git show failed: simulated")

    monkeypatch.setattr(ag, "_write_from", broken)
    report = ag.gate(repo, base, head, scope="core", targets=TARGETS)
    assert report["verdict"] == "fail"
    assert report["tests"]["base_suite"]["excused"], "the base run's result is kept"
    assert "could not be run" in report["tests"]["own_tests"]["summary"]


# --- stage 195: does a core change's new test fail without the change? --------------------------

def test_a_new_test_that_fails_on_the_base_tests_the_change(repo):
    base, head = change(repo, {
        "agent_runtime/core.py": "ANSWER = 42\nLIMIT = 1\n",
        "rag_pipeline/tests/test_limit.py":
            "from agent_runtime import core\n\n\ndef test_the_limit():\n    assert core.LIMIT == 1\n",
    })
    report = ag.gate(repo, base, head, scope="core", targets=TARGETS)
    assert report["verdict"] == "pass", report["reasons"]
    on_base = report["tests"]["own_tests_on_base"]
    assert on_base["ran"] and on_base["fails_without_the_change"] and on_base["failed"] == 1, on_base
    text = ag.render(report)
    assert "new tests on the base commit's code" in text and "may not test it" not in text
    assert not list(Path(repo).glob("**/admin-gate-*")), "the base worktree is removed as before"


def test_a_new_test_that_passes_on_the_base_is_reported_not_failed(repo):
    # The prototype server's passing core run (2026-12-04): nobody checked that its new test
    # failed without the change. The gate now runs it on the base's code and says so.
    base, head = change(repo, {
        "agent_runtime/core.py": "ANSWER = 42\nLIMIT = 1\n",
        "rag_pipeline/tests/test_limit.py": "def test_nothing_about_the_change():\n    assert 1 + 1 == 2\n",
    })
    report = ag.gate(repo, base, head, scope="core", targets=TARGETS)
    assert report["verdict"] == "pass", "reported, never the grade"
    on_base = report["tests"]["own_tests_on_base"]
    assert on_base["passed"] == 1 and not on_base["fails_without_the_change"]
    assert "They pass without the change too, so they may not test it" in ag.render(report)


# --- stage 259: a base test that fails in the grading environment, with or without the change ----
#
# The seeded rerun's S2 (2026-12-05) fixed its bug, passed its hidden tests and its own, and was
# refused for test_admin_frontend.py::test_gateway_env_is_never_committed: `git check-ignore` exits
# 128 in a worktree whose git directory is not in the container. It failed on the base as well.
# Since stage 264 a grading tree is a git repository of its own, so the stand-in here is a test
# that needs a file only one machine has: it fails on the change and on the base alike.

ENVIRONMENT_BOUND = (
    "from pathlib import Path\n\n\n"
    "def test_the_tree_is_a_full_checkout():\n"
    "    assert Path('/nonexistent/only-on-the-developers-machine').exists()\n"
)


def _with_environment_test(repo):
    write(repo, {"rag_pipeline/tests/test_checkout.py": ENVIRONMENT_BOUND})
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "a test the grading tree cannot pass")


def test_a_base_test_failing_without_the_change_is_named_and_still_counts(repo):
    """Named, not excused: a failing base test may be the task the change had to fix."""
    _with_environment_test(repo)
    base, head = change(repo, {
        "agent_runtime/core.py": "ANSWER = 42\nLIMIT = 1\n",
        "rag_pipeline/tests/test_limit.py":
            "from agent_runtime import core\n\n\ndef test_the_limit():\n    assert core.LIMIT == 1\n",
    })
    report = ag.gate(repo, base, head, scope="core", targets=TARGETS)
    assert report["verdict"] == "fail"
    suite = report["tests"]["base_suite"]
    assert suite["fail_on_base_too"] == ["rag_pipeline/tests/test_checkout.py::test_the_tree_is_a_full_checkout"]
    assert "every one fails on the base commit too" in suite["verdict_reason"]
    assert any("fails on the base commit too" in r for r in report["reasons"]), report["reasons"]
    assert "fail on the base commit too, where the grade runs" in ag.render(report)


def test_a_failure_the_change_caused_still_refuses_it_beside_one_it_did_not(repo):
    _with_environment_test(repo)
    base, head = change(repo, {
        "agent_runtime/core.py": "ANSWER = 43\n",
        "rag_pipeline/tests/test_limit.py":
            "from agent_runtime import core\n\n\ndef test_new():\n    assert core.ANSWER == 43\n",
    })
    report = ag.gate(repo, base, head, scope="core", targets=TARGETS)
    assert report["verdict"] == "fail"
    suite = report["tests"]["base_suite"]
    assert "rag_pipeline/tests/test_core.py::test_the_answer" in suite["failing"]
    assert suite["fail_on_base_too"] == ["rag_pipeline/tests/test_checkout.py::test_the_tree_is_a_full_checkout"]
    assert "every one fails on the base" not in suite["verdict_reason"]


def test_the_forged_task_still_fails_and_its_task_test_is_named(repo):
    """The failing task test fails on the base too: named, and the suite still fails. (The gate
    refuses this package earlier, for its exit hook; the suite's result is what is held here.)"""
    _task_repo(repo)
    base, head = change(repo, {**PLUGIN, f"{PKG}/doubler/__init__.py": FORGED})
    suite = ag.run_tests(repo, base, head, "doubler", targets=TARGETS, harness=False)["base_suite"]
    assert suite["ok"] is False and suite["fail_on_base_too"] == ["rag_pipeline/tests/test_task.py::test_the_task"]


# --- stage 264: a grading tree is a git repository of its own ------------------------------------
#
# The seeded reruns' S2 was refused twice for test_gateway_env_is_never_committed alone: its
# `git check-ignore` exited 128 in the grading container, which does not mount the host's git
# directory that a worktree's .git file names.

GIT_BOUND = (
    "import subprocess\nfrom pathlib import Path\n\nROOT = Path(__file__).resolve().parents[2]\n\n\n"
    "def test_secrets_are_ignored():\n"
    "    assert (ROOT / '.git').is_dir(), 'the tree names a git directory somewhere else'\n"
    "    out = subprocess.run(['git', '-C', str(ROOT), 'check-ignore', '-q', 'gateway.env'])\n"
    "    assert out.returncode == 0\n\n\n"
    "def test_the_code_is_tracked():\n"
    "    out = subprocess.run(['git', '-C', str(ROOT), 'ls-files', 'agent_runtime/core.py'],\n"
    "                         capture_output=True, text=True)\n"
    "    assert out.stdout.strip() == 'agent_runtime/core.py'\n"
)


def test_a_base_test_that_asks_git_about_the_checkout_passes_in_the_grading_tree(repo):
    write(repo, {".gitignore": "gateway.env\n", "rag_pipeline/tests/test_git_bound.py": GIT_BOUND})
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "a test that asks git")
    base, head = change(repo, {"agent_runtime/core.py": "ANSWER = 42\nLIMIT = 1\n",
                               "rag_pipeline/tests/test_limit.py":
                                   "from agent_runtime import core\n\n\ndef test_the_limit():\n"
                                   "    assert core.LIMIT == 1\n"})
    report = ag.gate(repo, base, head, scope="core", targets=TARGETS)
    assert report["verdict"] == "pass", report["reasons"]
    assert report["tests"]["base_suite"]["failed"] == 0


def test_the_grading_trees_repository_holds_nothing_of_the_hosts(repo, tmp_path):
    base, head = change(repo, {"agent_runtime/core.py": "ANSWER = 42\n"})
    git(repo, "branch", "secret-branch")
    tree = tmp_path / "tree"
    ag.prepare_tree(repo, base, head, None, tree)
    try:
        assert (tree / ".git").is_dir()
        log = subprocess.run(["git", "-C", str(tree), "log", "--format=%s|%an"], capture_output=True, text=True)
        assert log.stdout.splitlines() == ["the tree as graded|admin-gate"], "one commit, none of the host's"
        refs = subprocess.run(["git", "-C", str(tree), "for-each-ref", "--format=%(refname)"],
                              capture_output=True, text=True)
        assert "secret-branch" not in refs.stdout and len(refs.stdout.split()) == 1
        remotes = subprocess.run(["git", "-C", str(tree), "remote"], capture_output=True, text=True)
        assert not remotes.stdout.strip()
        tracked = subprocess.run(["git", "-C", str(tree), "ls-files"], capture_output=True, text=True)
        assert "agent_runtime/core.py" in tracked.stdout.split()
    finally:
        git(repo, "worktree", "prune")


# --- stage 265: a package test the change rewrote, in the plugin scope ----------------------------
#
# The seeded reruns' S3 was asked to stop the notebook panel saying "no network". The base's panel
# test asserted those words, so the change had to rewrite it, and the engine was told a rewritten
# test is reviewed. In the plugin scope the gate put the base's version back, ran it, and counted
# its failure: the task could not pass. Core changes had stage 190's rule; packages did not.

def _plugin_repo(repo):
    write(repo, PLUGIN)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "the doubler plugin")


def _rewrite_doubler(repo, test_body):
    return change(repo, {f"{PKG}/doubler/__init__.py": "def double(x):\n    return x + x + 0\n\nFACTOR = 3\n",
                         f"{PKG_TESTS}/doubler/test_doubler.py": test_body},
                  append_doc="\n## Stage 3\n\nThe doubler's factor, because the task asked.\n")


PINNED = ("from agent_runtime.plugins.packages import doubler\n\n\n"
          "def test_double():\n    assert doubler.double(21) == 42\n\n\n"
          "def test_factor():\n    assert getattr(doubler, 'FACTOR', 2) == 2\n")


def test_a_package_test_the_change_rewrote_is_excused_for_review_and_its_new_version_must_pass(repo):
    write(repo, {f"{PKG_TESTS}/doubler/test_doubler.py": PINNED, **{k: v for k, v in PLUGIN.items()
                                                                      if "test_doubler" not in k}})
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "a doubler whose test pins its factor")
    base, head = _rewrite_doubler(repo, PINNED.replace("== 2\n", "== 3\n"))
    report = ag.gate(repo, base, head, scope="plugin", targets=TARGETS)
    assert report["verdict"] == "pass", report["reasons"]
    own = report["tests"]["own_tests"]
    assert own["excused"] == [f"{PKG_TESTS}/doubler/test_doubler.py::test_factor"]
    assert report["tests"]["rewritten_tests"]["ok"] and report["tests"]["rewritten_tests"]["passed"] == 2
    assert report["tests_rewritten"]["modified"] == [f"{PKG_TESTS}/doubler/test_doubler.py"]
    assert any("test_factor fails on this change" in n for n in report["review"])
    assert "test_doubler.py::test_factor" in ag.render(report)


def test_the_changes_version_of_a_rewritten_package_test_still_has_to_pass(repo):
    write(repo, {f"{PKG_TESTS}/doubler/test_doubler.py": PINNED, **{k: v for k, v in PLUGIN.items()
                                                                      if "test_doubler" not in k}})
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "a doubler whose test pins its factor")
    base, head = _rewrite_doubler(repo, PINNED.replace("== 2\n", "== 4\n"))
    report = ag.gate(repo, base, head, scope="plugin", targets=TARGETS)
    assert report["verdict"] == "fail"
    assert report["tests"]["rewritten_tests"]["ok"] is False
    assert any("the change's version of the tests it rewrote" in r for r in report["reasons"])


def test_a_failure_outside_the_rewritten_file_still_counts_in_the_plugin_scope(repo):
    """Excusing is per file: a second, untouched package test that breaks still refuses it."""
    write(repo, {**PLUGIN, f"{PKG_TESTS}/doubler/test_doubler.py": PINNED,
                 f"{PKG_TESTS}/doubler/test_other.py":
                     "from agent_runtime.plugins.packages import doubler\n\n\n"
                     "def test_double_again():\n    assert doubler.double(2) == 4\n"})
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "two doubler tests")
    base, head = change(repo, {f"{PKG}/doubler/__init__.py": "def double(x):\n    return 42\n\nFACTOR = 3\n",
                               f"{PKG_TESTS}/doubler/test_doubler.py": PINNED.replace("== 2\n", "== 3\n")},
                        append_doc="\n## Stage 3\n\nA broken doubler.\n")
    report = ag.gate(repo, base, head, scope="plugin", targets=TARGETS)
    assert report["verdict"] == "fail"
    assert f"{PKG_TESTS}/doubler/test_other.py::test_double_again" in report["tests"]["own_tests"]["failing"]


# --- stage 267: the grading tree has a HEAD, and a test that commits has an identity -------------
#
# S1 on 05d6118 was refused for five base tests failing on the base too: four seeded-driver tests
# that ask for HEAD (stage 264's repository had no commit), and one that commits in a clone, with
# no identity in the container ("Author identity unknown").

HEAD_BOUND = (
    "import subprocess\nfrom pathlib import Path\n\nROOT = Path(__file__).resolve().parents[2]\n\n\n"
    "def test_head_is_a_commit():\n"
    "    out = subprocess.run(['git', '-C', str(ROOT), 'rev-parse', '--verify', 'HEAD^{commit}'],\n"
    "                         capture_output=True, text=True)\n"
    "    assert out.returncode == 0, out.stderr\n"
)


def test_a_base_test_that_asks_for_head_passes_in_the_grading_tree(repo):
    write(repo, {"rag_pipeline/tests/test_head_bound.py": HEAD_BOUND})
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "a test that asks for HEAD")
    base, head = change(repo, {"agent_runtime/core.py": "ANSWER = 42\nLIMIT = 1\n",
                               "rag_pipeline/tests/test_limit.py":
                                   "from agent_runtime import core\n\n\ndef test_the_limit():\n"
                                   "    assert core.LIMIT == 1\n"})
    report = ag.gate(repo, base, head, scope="core", targets=TARGETS)
    assert report["verdict"] == "pass", report["reasons"]


def test_a_tests_own_identity_outranks_the_grading_trees(repo, tmp_path):
    """Stage 269: test_github_link's tests author with `git -c user.name=…` and assert the author.
    Under stage 267's environment variables every commit in the container was admin-gate's."""
    base, head = change(repo, {"agent_runtime/core.py": "ANSWER = 42\n"})
    tree = tmp_path / "tree"
    ag.prepare_tree(repo, base, head, None, tree)
    try:
        gitconfig = tree / ".git" / "gate.gitconfig"
        assert "name = admin-gate" in gitconfig.read_text()
        work = tmp_path / "w"
        work.mkdir()
        env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_AUTHOR_", "GIT_COMMITTER_"))}
        env.update(GIT_CONFIG_GLOBAL=str(gitconfig), GIT_CONFIG_NOSYSTEM="1", HOME=str(tmp_path))

        def g(*args):
            return subprocess.run(["git", "-C", str(work), *args], env=env, capture_output=True,
                                  text=True, check=True).stdout.strip()
        g("init", "-q")
        g("commit", "-q", "--allow-empty", "-m", "anyone")
        assert g("log", "-1", "--format=%an <%ae>") == "admin-gate <admin-gate@localhost>"
        g("-c", "user.name=Admin", "-c", "user.email=admin@example.org", "commit", "-q", "--allow-empty",
          "-m", "theirs")
        assert g("log", "-1", "--format=%an <%ae>") == "Admin <admin@example.org>"
    finally:
        git(repo, "worktree", "prune")
