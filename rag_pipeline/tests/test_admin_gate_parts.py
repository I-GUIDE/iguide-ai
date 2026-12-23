"""The checks of a grade run at the same time (architecture stage 356).

A grade ran the base commit's whole suite in one process, then the change's own tests, then the answer
checks, and the page only when all of that had passed. On the prototype server the first of these alone
took eight to nine minutes, and an engine that had broken both a test and the page heard of the page a
round later.

Under test: every check is at work at once and the suite is dealt into parts, each in a tree of its own;
the parts together run what one run did, and a part that did not finish fails the grade and names the
tests that are missing; a stop reaches all of it; what broke in the page is said beside what broke in the
tests; and how many parts there are, and what is in each.
"""
from __future__ import annotations

import json
import threading
import time

import pytest

from agent_runtime import admin_frontend, admin_gate as ag, turn_control
from rag_pipeline.tests.test_admin_frontend import CHECK, Recorder, pkg, with_frontend
from rag_pipeline.tests.test_admin_gate import HARNESS, TARGETS, change, git, repo, write  # noqa: F401
from rag_pipeline.tests.test_admin_gate_core import CORE_CHANGE

MORE = {f"rag_pipeline/tests/test_n{n}.py": "".join(f"def test_{i}():\n    pass\n\n\n" for i in range(n))
        for n in range(1, 6)}
FILES = sorted([*MORE, "rag_pipeline/tests/test_core.py"])
PAGE = {"map-ui-prototype/src/shell/tabs.ts": "export const a = 2;\n",
        "map-ui-prototype/src/app.check.ts": "// own\n",
        "map-ui-prototype/package.json": pkg({"check:tabs": CHECK.format(f="shell/tabs", n="tabs"),
                                              "check:app": CHECK.format(f="app", n="app")})}


@pytest.fixture
def big(repo, monkeypatch):  # noqa: F811
    """The gate's small repository with sixteen tests in six files, a page and the harness check."""
    monkeypatch.setenv(ag.PARTS_ENV, "3")
    monkeypatch.setenv(admin_frontend.IMAGE_ENV, "img")
    with_frontend(repo)
    write(repo, {**MORE, **HARNESS})
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "more of it")
    return repo


class Watch:
    """``local_runner``, noting which test files each run was given, and in which tree."""

    def __init__(self, instead=lambda files, n: None):
        self.runs, self.instead, self._lock = [], instead, threading.Lock()

    def __call__(self, tree, argv, timeout):
        files = [a for a in argv if a.endswith(".py")]
        if "--collect-only" not in argv:
            with self._lock:
                n = sum(1 for _, seen in self.runs if seen == files)
                self.runs.append((tree, files))
            said = self.instead(files, n)
            if said is not None:
                return said
        return ag.local_runner(tree, argv, timeout)

    def parts(self):
        return [files for _, files in self.runs if files and "rag_pipeline/tests/test_retries.py" not in files]


def test_every_check_is_at_work_at_once_and_the_suite_in_parts(big):
    """Three parts of the suite, the change's own tests, the answer checks and the page: each waits until
    all six have begun, which one after another they never would."""
    all_begun = threading.Barrier(6)

    def wait(files, n):
        if not n:                                      # the change's own tests run on the base as well, after
            all_begun.wait(20)

    class Page(Recorder):
        def run(self, tree, command, timeout):
            if not self.calls:
                all_begun.wait(20)
            return super().run(tree, command, timeout)

    base, head = change(big, {**CORE_CHANGE, **PAGE})
    watch = Watch(wait)
    report = ag.gate(big, base, head, scope="core", targets=TARGETS, runner=watch, frontend_runner=Page())
    assert report["verdict"] == "pass", report["reasons"]
    suite = report["tests"]["base_suite"]
    assert (suite["parts"], suite["passed"]) == (3, 16) and report["seconds"] > 0
    assert sorted(f for files in watch.parts() for f in files) == FILES, "each file in one part"
    assert len({tree for tree, _ in watch.runs}) == len(watch.runs), "each run has a tree of its own"
    assert "in 3 parts at the same time" in ag.render(report)


def test_a_failure_in_one_part_is_named_and_the_rest_still_counts(big):
    base, head = change(big, {"agent_runtime/core.py": "ANSWER = 41\n",
                              "rag_pipeline/tests/test_new.py": "def test_new():\n    pass\n"})
    suite = ag.run_tests(big, base, head, None, targets=TARGETS, own=["rag_pipeline/tests/test_new.py"])["base_suite"]
    assert not suite["ok"] and (suite["passed"], suite["failed"], suite["missing"]) == (15, 1, [])
    assert suite["failing"] == ["rag_pipeline/tests/test_core.py::test_the_answer"]
    assert "assert 41 == 42" in suite["failures"][0]["output"]


@pytest.mark.parametrize("code, runs, ok", [(137, 2, True), (124, 1, False)])
def test_a_part_the_machine_ended_runs_once_more_and_one_that_took_too_long_does_not(big, code, runs, ok):
    """137 is what is left of a process that was killed, as one is when the machine has no memory left."""
    base, head = change(big, CORE_CHANGE)
    watch = Watch(lambda files, n: (code, "") if "rag_pipeline/tests/test_core.py" in files and not n else None)
    suite = ag.run_tests(big, base, head, None, targets=TARGETS, runner=watch, own=["rag_pipeline/tests/test_retries.py"])["base_suite"]
    cut, = {tuple(files) for files in watch.parts() if "rag_pipeline/tests/test_core.py" in files}
    assert watch.parts().count(list(cut)) == runs
    assert suite["ok"] is ok
    if not ok:
        assert suite["returncode"] == 124 and "left no report: it ended before pytest finished" in suite["verdict_reason"]
        assert suite["missing_count"] == 16 - suite["passed"] > 0
        assert "rag_pipeline/tests/test_core.py::test_the_answer" in suite["missing"]
        assert "left no report" in suite["summary"], "the page shows the summary"


def test_a_part_whose_report_cannot_be_read_fails_the_suite():
    whole = '<testsuite><testcase classname="rag_pipeline.tests.test_a" name="test_one"/></testsuite>'
    got = ag.read_runs([(0, "1 passed", whole), (0, "9 passed", "<testsuite>")])
    assert not got["ok"] and got["verdict_reason"] == "part 2 of 2's report does not parse (ParseError)"
    assert got["passed"] == 1 and got["output_said"] == "1 passed | 9 passed"
    assert ag.read_runs([(0, "", whole), (0, "", whole)])["ok"]
    got = ag.read_runs([(0, "", whole), (3, "", whole)])
    assert not got["ok"] and got["verdict_reason"] == "pytest exited 3"


def test_what_broke_in_the_page_is_said_beside_what_broke_in_the_tests(big):
    """So that whoever fixes the change has all of it in one round."""
    base, head = change(big, {**PAGE, "agent_runtime/core.py": "ANSWER = 41\n",
                              "rag_pipeline/tests/test_new.py": "def test_new():\n    pass\n"})
    report = ag.gate(big, base, head, scope="core", targets=TARGETS, harness=False,
                     frontend_runner=Recorder(fail=["tabs.mjs"]))
    assert len(report["reasons"]) == 2 and report["reasons"][1] == "the frontend: check:tabs fails"
    assert ag.failing(report) == ["check:tabs", "rag_pipeline/tests/test_core.py::test_the_answer"]
    said = ag.findings(report)
    assert "assert 41 == 42" in said and said.endswith("check:tabs printed, at its end:\nboom")


def test_each_check_that_failed_has_its_share_of_what_is_read():
    """The tests alone could fill it, and the page's fault comes last."""
    loud = [{"test": f"t::test_{n}", "output": "x" * ag.FAILURE_CHARS + "the end"} for n in range(ag.FAILURES_KEPT)]
    said = ag.findings({"reasons": ["the suite does not pass"], "tests": {"base_suite": {"failures": loud}},
                        "frontend": {"tsc": {"ok": False, "tail": "TS2322: no"}}})
    assert said.count("xthe end") == ag.FAILURES_KEPT and said.endswith("tsc printed, at its end:\nTS2322: no")
    assert 9_000 < len(said) <= 12_000


def test_a_stop_ends_every_check_that_is_at_work(big):
    base, head = change(big, {**CORE_CHANGE, **PAGE})
    turn = turn_control.begin("admin-1")
    ended = []

    def sleeps(files, n):
        turn.event.set()
        try:
            ag.run_watched(["sleep", "30"], 60)
        finally:
            ended.append(files)

    began = time.monotonic()
    with turn_control.bound(turn), pytest.raises(turn_control.TurnCancelled):
        ag.gate(big, base, head, scope="core", targets=TARGETS, runner=Watch(sleeps), frontend_runner=Recorder())
    turn_control.end(turn)
    assert len(ended) == 5 and time.monotonic() - began < 20
    assert len(git(big, "worktree", "list").splitlines()) == 1


def test_at_once_gives_back_each_result_and_raises_a_stop_before_anything_else():
    assert ag.at_once(lambda: 1, lambda: 2) == [1, 2] and ag.at_once() == []

    def stopped():
        time.sleep(0.05)
        raise turn_control.TurnCancelled("stopped")

    def broken():
        raise OSError("no room")

    with pytest.raises(turn_control.TurnCancelled):
        ag.at_once(broken, stopped)
    with pytest.raises(OSError, match="no room"):
        ag.at_once(broken, lambda: 1)


@pytest.mark.parametrize("named, cpus, free_gb, parts", [
    ("", 16, 58, 8), ("", 4, 14, 3), ("", 16, 5, 2), ("", 1, 14, 1), ("", 16, None, 4), ("5", 1, 1, 5), ("0", 16, 58, 1),
    ("many", 16, 58, 8)])
def test_how_many_parts_there_are(monkeypatch, tmp_path, named, cpus, free_gb, parts):
    meminfo = tmp_path / "meminfo"
    if free_gb is not None:
        meminfo.write_text(f"MemTotal:       61706240 kB\nMemAvailable:   {free_gb << 20} kB\n")
    monkeypatch.setenv(ag.PARTS_ENV, named)
    monkeypatch.setattr(ag.os, "cpu_count", lambda: cpus)
    monkeypatch.setattr(ag, "Path", lambda path: meminfo if path == "/proc/meminfo" else tmp_path / path)
    assert ag.parts() == parts


def test_each_part_calculates_with_one_thread(tmp_path, monkeypatch):
    """In a container the image sees to it (``test_sandbox_threads.py``)."""
    monkeypatch.setenv("OMP_NUM_THREADS", "8")
    assert ag.local_runner(tmp_path, ["-c", "import os; print(os.environ['OMP_NUM_THREADS'])"], 60) == (0, "1\n")


def test_the_files_are_dealt_by_what_they_took_the_last_time():
    tests = [f"{f}.py::test_{n}" for f, held in (("a", 4), ("b", 3), ("c", 2), ("d", 1)) for n in range(held)]
    assert ag.deal(tests, 2, {}) == [["a.py", "d.py"], ["b.py", "c.py"]], "nobody timed them: by how many tests"
    assert ag.deal(tests, 2, {"d.py": 60.0, "a.py": 2.0, "b.py": 1.0}) == [["d.py"], ["a.py", "b.py", "c.py"]]
    assert ag.deal(tests, 9, {}) == [["a.py"], ["b.py"], ["c.py"], ["d.py"]], "no part is empty"
    quick = {"a.py": 1.0, "b.py": 0.0, "c.py": 0.0, "d.py": 0.0}
    assert ag.deal(tests, 3, quick) == [["a.py"], ["b.py", "d.py"], ["c.py"]], "nor where files took no time at all"
    assert ag.deal([], 3, {}) == []


def test_a_grade_keeps_what_each_file_took_for_the_next_one(big, tmp_path):
    slow = {"rag_pipeline/tests/test_n1.py": "import time\n\n\ndef test_0():\n    time.sleep(1)\n"}
    write(big, slow)
    git(big, "add", "-A")
    git(big, "commit", "-q", "-m", "a slow one")
    base, head = change(big, CORE_CHANGE)
    times, watch = tmp_path / "times.json", Watch()
    times.write_text("{half")
    for _ in range(2):
        out = ag.run_tests(big, base, head, None, targets=TARGETS, runner=watch, times=times, harness=False,
                           own=["rag_pipeline/tests/test_retries.py"])
        assert out["base_suite"]["ok"], out["base_suite"]
    slowest = "rag_pipeline/tests/test_n1.py"
    kept = json.loads(times.read_text())
    assert sorted(kept) == FILES and kept[slowest] >= 1 > max(took for f, took in kept.items() if f != slowest)
    assert [slowest] not in watch.parts()[:3] and [slowest] in watch.parts()[3:], "it has a part of its own now"


def test_a_base_whose_tests_cannot_be_collected_is_said_and_nothing_is_dealt(big):
    write(big, {"rag_pipeline/tests/test_n1.py": "import not_there\n"})
    git(big, "add", "-A")
    git(big, "commit", "-q", "-m", "broken")
    base, head = change(big, CORE_CHANGE)
    watch = Watch()
    suite = ag.run_tests(big, base, head, None, targets=TARGETS, runner=watch, harness=False,
                         own=["rag_pipeline/tests/test_retries.py"])["base_suite"]
    assert not suite["ok"] and suite["parts"] == 0 and watch.parts() == []
    assert suite["summary"].startswith("the base commit's tests could not be collected: ERROR rag_pipeline/tests/test_n1.py")
