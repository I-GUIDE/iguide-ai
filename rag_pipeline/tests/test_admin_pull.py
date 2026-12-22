"""A change goes on after its pull request is open (architecture stage 357).

GitHub is a repository on this disk and a few answers in GitHub's form; everything git does is real. Under test:
an update is one commit on top of what the branch has, with exactly the graded tree, and never a forced push;
what others pushed, and what the branch it goes into now conflicts with, is taken in before the engine goes on; a
question that changes nothing leaves the change proposed; a merged one takes no more; what reviewers wrote is shown
without anything that reading it would load.
"""
from __future__ import annotations

import subprocess

import pytest

from agent_runtime import admin_gate
from agent_runtime import admin_pull as ap
from agent_runtime import admin_run as ar
from rag_pipeline.tests.test_admin_run import ENTRY, PKG, PLUGIN, engine_writing, git, source, write  # noqa: F401

DOC = "docs/agent-architecture-changes.md"
INIT = f"{PKG}/doubler/__init__.py"
CORE = "agent_runtime/__init__.py"


class Answer:
    def __init__(self, status, body):
        self.status_code, self.body, self.text = status, body, str(body)
        self.content = body if isinstance(body, bytes) else self.text.encode()

    def json(self):
        return self.body


class GitHub:
    """What GitHub keeps: a repository, one pull request, and what is said about it."""

    def __init__(self, root, source):  # noqa: F811
        self.root, self.asked = root, []
        self.pull = None
        self.lists = {"reviews": [], "comments": [], "talk": [], "check-runs": []}
        self.logs = {}
        self.refuses = set()
        subprocess.run(["git", "clone", "-q", "--bare", str(source), str(root)], check=True)
        git(root, "config", "receive.denyNonFastForwards", "true")

    def branch(self):
        return self.pull["head"]["ref"]

    def tip(self, branch=""):
        return git(self.root, "rev-parse", f"refs/heads/{branch or self.branch()}")

    def push(self, branch, files, *, start="", delete=()):
        """Somebody commits ``files`` to ``branch``; the new tip."""
        there = self.root.parent / f"somebody-{len(list(self.root.parent.glob('somebody-*')))}"
        subprocess.run(["git", "clone", "-q", "-b", branch, str(self.root), str(there)], check=True)
        if start:
            git(there, "-c", "user.name=S", "-c", "user.email=s@example.org", "merge", "-q", "--no-edit", start)
        write(there, files)
        for path in delete:
            (there / path).unlink()
        git(there, "add", "-A")
        git(there, "-c", "user.name=S", "-c", "user.email=s@example.org", "commit", "-q", "--allow-empty", "-m", "theirs")
        git(there, "push", "-q", "origin", f"HEAD:{branch}")
        return git(there, "rev-parse", "HEAD")

    def answer(self, method, url, body=None, params=None):
        path = url.partition("/repos/example/repo/")[2]
        self.asked.append((method, path, body))
        if any(path.endswith(end) for end in self.refuses):
            return Answer(403, {"message": "Resource not accessible by integration"})
        if (method, path) == ("post", "pulls"):
            self.pull = {"html_url": "https://github.com/example/repo/pull/9", "state": "open", "draft": body["draft"],
                         "merged": False, "mergeable": True, "base": {"ref": body["base"]},
                         "head": {"ref": body["head"]}, "body": body["body"], "user": {"login": "the-admin"}}
            return Answer(201, self.pull)
        if method == "patch":
            self.pull.update(body)
            return Answer(200, self.pull)
        if path == "pulls/9":
            return Answer(200, {**self.pull, "head": {"ref": self.branch(), "sha": self.tip()}})
        kind, last = path.split("/")[0], path.rpartition("/")[2]
        size, page = (params or {}).get("per_page", 30), (params or {}).get("page", 1)
        some = slice((page - 1) * size, page * size)
        if last == "check-runs":
            return Answer(200, {"check_runs": self.lists[last][some]})
        if kind == "check-runs":
            return Answer(200, next(r for r in self.lists[kind] if str(r["id"]) == last))
        if kind == "actions":                         # what GitHub's own runner keeps
            log = self.logs.get(int(path.split("/")[2]))
            return Answer(200, log) if log else Answer(404, {"message": "Not Found"})
        return Answer(200, self.lists["talk" if kind == "issues" else last][some])


@pytest.fixture
def github(source, tmp_path, monkeypatch):  # noqa: F811
    import requests

    hub = GitHub(tmp_path / "github.git", source)
    for method in ("get", "post", "patch"):
        monkeypatch.setattr(requests, method, lambda url, json=None, params=None, headers=None, timeout=None, m=method:
                            hub.answer(m, url, json, params))
    monkeypatch.setattr(ap, "remote", lambda: str(hub.root))
    monkeypatch.setattr(ap, "FRESH_S", 0.0)
    monkeypatch.setattr(ap, "SETTLES_S", -1.0)
    monkeypatch.setenv(ar.TOKEN_ENV, "ghp_shared")
    return hub


def proposed(github, files=PLUGIN):
    """A change that passed and was opened, as an admin does it."""
    job = ar.start("Add a doubler plugin", "admin-1", engine=engine_writing(files), dry_run=True, background=False)
    assert job["state"] == "graded", job["error"]
    ar.open_graded(job["id"], "admin-1", background=False)
    job = ar.get(job["id"])
    assert job["state"] == "opened" and job["pr_url"].endswith("/pull/9"), job["error"]
    assert github.tip() == job["head"] == job["pull"]["head"] and github.pull["draft"] is True
    return job


def goes_on(job, message, engine):
    ar.follow_up(job["id"], "admin-1", message, engine=engine, background=False)
    return ar.get(job["id"])


def editing(path, old, new, *, seen=None, report="Done."):
    def engine(work, prompt):
        if seen is not None:
            seen.append((prompt, (work / path).read_text(), git(work, "status", "--porcelain", "-uall")))
        text = (work / path).read_text()
        assert old in text, text
        (work / path).write_text(text.replace(old, new))
        return {"ok": True, "transcript": f"Report:\n{report}"}
    return engine


# --- an update ----------------------------------------------------------------------------------

def test_a_follow_up_is_graded_and_then_put_on_the_same_pull_request(github):
    first = proposed(github)
    job = goes_on(first, "Name the argument", editing(INIT, "double(x):\n    return x * 2", "double(number):\n    return number * 2"))
    assert job["state"] == "graded" and job["dry_run"] and job["pr_url"], "the admin says when it goes there"
    assert github.tip() == first["head"], "nothing was pushed yet"

    ar.open_graded(job["id"], "admin-1", background=False)
    job = ar.get(job["id"])
    assert job["state"] == "opened", job["error"]
    now = github.tip()
    assert git(github.root, "rev-parse", f"{now}^") == first["head"], "one commit on top of what was there"
    assert git(github.root, "rev-parse", f"{now}^{{tree}}") == job["tree"], "exactly what was graded"
    assert git(github.root, "log", "-1", "--format=%s", now) == "Admin mode: Name the argument"
    assert [a[:2] for a in github.asked if a[0] != "get"] == [("post", "pulls"), ("patch", "pulls/9")]
    assert "2. Name the argument" in github.pull["body"], "the description has the follow-up and the new grade"

    seen = []
    again = goes_on(job, "Take care of what ada says:\n> @bo a comment? It fixes #4",
                    editing(INIT, "return number", "# twice\n    return number", seen=seen))
    assert "> @bo a comment? It fixes #4" in seen[0][0], "the engine is told all of it"
    ar.open_graded(again["id"], "admin-1", background=False)
    assert git(github.root, "rev-parse", f"{github.tip()}^") == now
    said = git(github.root, "log", "-1", "--format=%B", github.tip())
    assert "- Take care of what ada says:" in said and "Name the argument" not in said, "what this version is for"
    assert "3. Take care of what ada says:" in github.pull["body"]
    for text in (said, github.pull["body"]):
        assert "@bo" not in text and "#4" not in text, "said again there, it would call people and close things"


def test_an_opening_that_was_cut_after_its_push_is_finished_when_it_is_asked_again(github, monkeypatch):
    answer = github.answer
    monkeypatch.setattr(github, "answer", lambda method, *a, **k: (_ for _ in ()).throw(OSError("cut")))
    job = ar.start("Add a doubler plugin", "admin-1", engine=engine_writing(PLUGIN), dry_run=True, background=False)
    ar.open_graded(job["id"], "admin-1", background=False)
    cut = ar.get(job["id"])
    assert cut["state"] == "graded" and "GitHub did not answer" in cut["error"], cut["error"]
    there = github.tip(cut["branch"])
    monkeypatch.setattr(github, "answer", answer)
    ar.open_graded(job["id"], "admin-1", background=False)
    job = ar.get(job["id"])
    assert job["state"] == "opened" and github.tip() == there == job["head"], job["error"]


def test_what_a_later_round_is_told_again_of_a_long_message_is_its_beginning(github):
    job = goes_on(proposed(github), "Name it. " + "x" * 9000, editing(INIT, "double(x):\n    return x", "double(n):\n    return n"))
    seen = []
    goes_on(job, "And a comment", editing(INIT, "return n", "# twice\n    return n", seen=seen))
    assert "- Name it. xxx" in seen[0][0] and "xxx […]" in seen[0][0] and "x" * 2000 not in seen[0][0]


def test_a_question_that_changes_nothing_leaves_the_change_proposed(github):
    first = proposed(github)
    job = goes_on(first, "Why twice?", lambda work, prompt: {"ok": True, "transcript": "Report:\nBecause it doubles."})
    assert job["state"] == "opened" and job["verdict"] == "pass" and job["tree"] == first["tree"]
    assert github.tip() == first["head"]


def test_work_that_broke_off_leaves_the_pull_request_and_is_not_called_proposed(github):
    first = proposed(github)

    def engine(work, prompt):
        (work / INIT).write_text("def double(\n")
        raise RuntimeError("it fell over")

    job = goes_on(first, "Name the argument", engine)
    assert job["state"] == "failed" and not job["verdict"] and job["tree"] != first["tree"]
    assert github.tip() == first["head"]


def test_a_run_that_opens_by_itself_updates_by_itself(github):
    job = ar.start("Add a doubler plugin", "admin-1", engine=engine_writing(PLUGIN), background=False)
    first = github.tip()
    job = goes_on(job, "Name it", editing(INIT, "double(x):\n    return x", "double(n):\n    return n"))
    assert job["state"] == "opened" and git(github.root, "rev-parse", f"{github.tip()}^") == first


def test_an_update_whose_description_github_does_not_take_is_an_update(github, monkeypatch):
    job = goes_on(proposed(github), "Name it", editing(INIT, "double(x):\n    return x", "double(n):\n    return n"))
    answer = github.answer
    monkeypatch.setattr(github, "answer", lambda method, *a, **k: (_ for _ in ()).throw(OSError("cut"))
                        if method == "patch" else answer(method, *a, **k))
    ar.open_graded(job["id"], "admin-1", background=False)
    job = ar.get(job["id"])
    assert job["state"] == "opened" and not job["error"] and github.tip() == job["pull"]["head"]
    assert [e["because"] for e in ar.events(job["id"]) if e["kind"] == "note"] == ["github"]


def test_an_update_that_was_cut_after_its_push_is_finished_and_not_pushed_twice(github):
    before = proposed(github)
    job = goes_on(before, "Name it", editing(INIT, "double(x):\n    return x", "double(n):\n    return n"))
    ar.open_graded(job["id"], "admin-1", background=False)
    there = github.tip()
    record = ar._load(job["id"], "admin-1")         # as it was saved before the push
    record.state, record.pull, record.dry_run = "graded", before["pull"], True
    ar._save(record)
    ar.open_graded(job["id"], "admin-1", background=False)
    assert ar.get(job["id"])["state"] == "opened" and github.tip() == there


def test_a_description_is_never_longer_than_github_takes(github):
    job = ar._load(proposed(github)["id"], "admin-1")
    job.messages = ["x" * ar.MAX_TASK_CHARS] * 4
    assert 65_000 < len(ar.pr_body(job)) < 65_536


# --- what the change met meanwhile --------------------------------------------------------------

def test_what_others_pushed_is_taken_in_and_kept(github):
    first = proposed(github)
    theirs = github.push(first["branch"], {INIT: "def double(x):\n    \"\"\"Twice x.\"\"\"\n    return x * 2\n"})
    seen = []
    job = goes_on(first, "Name the argument", editing(INIT, "double(x)", "double(x, /)", seen=seen))
    prompt, text, uncommitted = seen[0]
    assert "Twice x." in text and INIT in uncommitted, "their commit is part of the change, uncommitted like the rest"
    assert "Others pushed to the pull request's branch" in prompt and "Name the argument" in prompt
    assert job["state"] == "graded" and [e["because"] for e in ar.events(job["id"]) if e["kind"] == "note"] == ["joined"]
    ar.open_graded(job["id"], "admin-1", background=False)
    assert git(github.root, "rev-parse", f"{github.tip()}^") == theirs
    assert "Twice x." in git(github.root, "show", f"{github.tip()}:{INIT}")


def test_two_entries_in_the_record_of_changes_are_both_kept_and_nothing_is_left_to_settle(github):
    """Every change adds its entry at the same place, so this is what most changes conflict in."""
    first = proposed(github)
    entry = git(github.root, "show", f"dev:{DOC}") + "\n\n## Stage 9\n\nAnother change, merged meanwhile.\n"
    tip = github.push("dev", {DOC: entry, "agent_runtime/other.py": "OTHER = 1\n"})
    seen = []
    job = goes_on(first, "Bring it up to date", editing(DOC, "The first entry", "The first entry", seen=seen))
    prompt, text, _ = seen[0]
    assert "Another change, merged meanwhile." in text and "A doubler plugin" in text and "<<<<" not in text
    assert "brought up to date with `dev`" in prompt and job["base"] == tip and job["state"] == "graded"
    ar.open_graded(job["id"], "admin-1", background=False)
    now = github.tip()
    assert git(github.root, "log", "-1", "--format=%P", now).split() == [first["head"], tip], "GitHub can merge it again"
    assert git(github.root, "diff", "--name-only", f"dev...{now}").splitlines() == sorted([*PLUGIN, DOC]), \
        "what came from dev is not the change's"


def test_a_conflict_is_the_engines_to_settle_and_no_mark_of_it_passes(github):
    change = {**PLUGIN, CORE: "LIMIT = 1\n", "rag_pipeline/tests/test_limit.py": "def test_limit():\n    pass\n"}
    first = proposed(github, change)
    github.push("dev", {CORE: "LIMIT = 2\n"})
    seen = []
    job = goes_on(first, "Bring it up to date", editing(CORE, "<<<<<<<", "<<<<<<<", seen=seen))
    prompt, text, _ = seen[0]
    assert text.startswith("<<<<<<< HEAD\nLIMIT = 1\n=======\nLIMIT = 2\n>>>>>>>"), "the change's own version is the first"
    assert f"the two versions meet in: {CORE}." in prompt
    assert job["state"] == "rejected" and f"{CORE}: git's marks" in job["error"], "left as they were, they do not pass"

    job = goes_on(job, "Take the higher", lambda work, prompt: write(work, {CORE: "LIMIT = 2\nOURS = 1\n"})
                  or {"ok": True, "transcript": "Report:\nTook 2."})
    assert job["state"] == "graded", job["error"]
    ar.open_graded(job["id"], "admin-1", background=False)
    assert git(github.root, "show", f"{github.tip()}:{CORE}") == "LIMIT = 2\nOURS = 1"
    assert git(github.root, "merge-base", github.tip(), "dev") == github.tip("dev")


def test_a_branch_that_moved_without_a_conflict_is_left_alone(github):
    first = proposed(github)
    github.push("dev", {"agent_runtime/other.py": "OTHER = 1\n"})
    job = goes_on(first, "Why twice?", lambda work, prompt: {"ok": True, "transcript": "Report:\nBecause."})
    assert job["state"] == "opened" and job["base"] == first["base"], "GitHub merges it as it is"


def test_what_is_pushed_while_the_change_is_checked_is_not_lost(github):
    first = proposed(github)
    job = goes_on(first, "Name it", editing(INIT, "double(x)", "double(x, /)"))
    theirs = github.push(first["branch"], {"agent_runtime/plugins/packages/doubler/note.md": "A note.\n"})
    ar.open_graded(job["id"], "admin-1", background=False)
    job = ar.get(job["id"])
    assert job["state"] == "graded" and "somebody pushed to the pull request's branch" in job["error"]
    assert "AdminRunConflict" not in job["error"] and github.tip() == theirs
    job = goes_on(job, "Bring it up to date", lambda work, prompt: {"ok": True, "transcript": "Report:\nIt is."})
    assert job["state"] == "graded", job["error"]
    ar.open_graded(job["id"], "admin-1", background=False)
    assert git(github.root, "rev-parse", f"{github.tip()}^") == theirs
    assert git(github.root, "show", f"{github.tip()}:agent_runtime/plugins/packages/doubler/note.md") == "A note."


def test_someone_who_brought_the_branch_up_to_date_on_github_is_followed(github):
    first = proposed(github)
    tip = github.push("dev", {"agent_runtime/other.py": "OTHER = 1\n"})
    merged = github.push(first["branch"], {}, start="origin/dev")
    job = goes_on(first, "Name it", editing(INIT, "double(x)", "double(x, /)"))
    assert job["state"] == "graded" and job["base"] == tip and "other.py" not in job["diff"]
    ar.open_graded(job["id"], "admin-1", background=False)
    assert git(github.root, "log", "-1", "--format=%P", github.tip()).split() == [merged]


def test_where_github_does_not_answer_the_work_goes_on_and_the_update_looks_again(github, monkeypatch):
    first = proposed(github)
    monkeypatch.setattr(ap, "remote", lambda: "/nowhere")
    job = goes_on(first, "Name it", editing(INIT, "double(x)", "double(x, /)"))
    assert job["state"] == "graded"
    assert [e["because"] for e in ar.events(job["id"]) if e["kind"] == "note"] == ["github"]
    ar.open_graded(job["id"], "admin-1", background=False)
    assert ar.get(job["id"])["state"] == "graded", "nothing went there, and it can be tried again"


def test_what_others_pushed_is_taken_in_without_an_account_that_may_push(github, monkeypatch):
    first = proposed(github)
    github.push(first["branch"], {f"{PKG}/doubler/note.md": "A note.\n"})
    monkeypatch.delenv(ar.TOKEN_ENV)                   # anybody can read a public repository
    job = goes_on(first, "Name it", editing(INIT, "double(x)", "double(x, /)"))
    assert job["state"] == "graded" and "+A note." in job["diff"] and "double(x, /)" in job["diff"], job["error"]


def test_a_change_whose_ground_is_on_github_alone_says_when_github_cannot_be_asked(github, monkeypatch):
    job = ar._load(proposed(github)["id"], "admin-1")
    job.base = "0" * 40                                # what it was brought up to date with, unknown to the source
    ar._save(job)
    monkeypatch.setattr(ap, "remote", lambda: "/nowhere")
    assert "GitHub could not be asked for what this change is made on" in goes_on(job.__dict__, "More", engine_writing({}))["error"]


def test_a_change_made_on_a_branch_goes_back_into_it(github, source):  # noqa: F811
    git(source, "checkout", "-q", "-b", "next")
    write(source, {"agent_runtime/other.py": "OTHER = 1\n"})
    git(source, "add", "-A")
    git(source, "commit", "-q", "-m", "next")
    git(github.root, "fetch", "-q", str(source), "next:next")
    job = ar.start("Add a doubler plugin", "admin-1", base="next", engine=engine_writing(PLUGIN), background=False)
    assert job["state"] == "opened" and job["into"] == "next" and github.pull["base"]["ref"] == "next"
    by_commit = ar.start("Add a doubler plugin", "admin-1", base=git(source, "rev-parse", "next"),
                         engine=engine_writing(PLUGIN), dry_run=True, background=False)
    assert by_commit["into"] == "dev", "a commit names no branch"


# --- what GitHub says of it ---------------------------------------------------------------------

def test_the_pull_request_is_read_with_its_checks_and_what_was_said(github):
    job = proposed(github)
    github.lists.update({
        "check-runs": [{"id": 1, "name": "tests", "status": "completed", "conclusion": "failure", "html_url": "https://github.com/x"},
                       {"id": 2, "name": "lint", "status": "completed", "conclusion": "success"},
                       {"id": 3, "name": "docs", "status": "completed", "conclusion": "cancelled"},
                       {"id": 4, "name": "build", "status": "in_progress", "conclusion": None}],
        "reviews": [{"state": "CHANGES_REQUESTED", "body": "", "submitted_at": "2126-01-01T00:00:03Z", "user": {"login": "ada"}},
                    {"state": "COMMENTED", "body": "", "submitted_at": "2126-01-01T00:00:00Z", "user": {"login": "ada"}},
                    {"state": "PENDING", "body": "Not sent yet", "submitted_at": None, "user": {"login": "the-admin"}}],
        "comments": [{"path": INIT, "line": 2, "original_line": 1, "created_at": "2126-01-01T00:00:02Z",
                      "user": {"login": "bot[bot]"}, "html_url": "https://github.com/c",
                      "body": "<!-- state -->**<sub>![P2 Badge](https://img.example.org/p2)</sub>  Name it**\nif a < b and b > a"}],
        "talk": [{"body": "x" * 5000, "created_at": "2025-01-01T00:00:00Z", "user": None},
                 {"body": "Thanks", "created_at": "2126-01-01T00:00:04Z", "user": {"login": "the-admin"}}]})
    seen = ap.look(job["id"], "admin-1")
    assert (seen["number"], seen["state"], seen["into"]) == (9, "draft", "dev")
    assert not seen["conflicts"] and not seen["pushed"]
    assert [c["state"] for c in seen["checks"]] == ["failed", "passed", "skipped", "running"]
    talk, line, review, own = seen["said"]
    assert (review["who"], review["verdict"], review["text"]) == ("ada", "asks for changes", "")
    assert line["where"] == f"{INIT}:2" and line["text"] == "**P2 Badge  Name it**\nif a < b and b > a"
    assert talk["who"] == "somebody"
    assert [s["new"] for s in seen["said"]] == [False, True, True, False], "of this version, and somebody else's"
    assert talk["text"].endswith("[the rest is on GitHub]") and len(talk["text"]) < 3100


def test_what_was_said_last_is_read_however_much_was_said(github):
    job = proposed(github)
    github.lists["talk"] = [{"body": f"No. {i}", "created_at": f"2126-01-01T{i // 60:02d}:{i % 60:02d}:00Z", "user": {"login": "ada"}}
                            for i in range(230)]
    assert [s["text"] for s in ap.look(job["id"], "admin-1")["said"]] == [f"No. {i}" for i in range(230)]
    asked = [path for _, path, _ in github.asked]
    assert asked.count("issues/9/comments") == 3 and asked.count("pulls/9/comments") == 1


#: How GitHub keeps the log of a job whose tests failed: each line with its time, and more after the failure.
LOG = """\ufeff##[group]Run actions/checkout@v4
##[endgroup]
##[error]a warning of an earlier step
##[group]Run python3 -m pytest -q
\x1b[36;1mpython3 -m pytest -q\x1b[0m
shell: /usr/bin/bash -e {0}
##[endgroup]
....F..  [100%]
=================================== FAILURES ===================================
________________________________ test_double ____________________________________
>       assert double(2) == 4
E       assert 5 == 4
@@MORE@@
=============================== warnings summary ===============================
a.py: 27 warnings
-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
=========================== short test summary info ============================
FAILED test_doubler.py::test_double - assert 5 == 4
SKIPPED [1] test_other.py:63: only on macOS
1 failed, 7 passed, 1 skipped in 0.10s
##[error]Process completed with exit code 1.
Post job cleanup.
"""


def as_kept(log):
    return "".join(f"2126-01-01T00:00:0{i % 10}.0074406Z {line}\n" for i, line in enumerate(log.splitlines())).encode()


def test_what_a_failed_check_printed_is_its_failure(github):
    job = proposed(github)
    github.lists["check-runs"] = [{"id": i, "name": "tests", "status": "completed", "conclusion": "failure"} for i in (1, 2, 3)]
    github.lists["check-runs"][2]["output"] = {"title": "2 problems", "summary": "<b>a.py</b>: unused", "text": None}
    github.logs = {1: as_kept(LOG.replace("@@MORE@@", "")), 2: as_kept(LOG.replace("@@MORE@@", "a long value\n" * 900))}
    said = ap.printed(job["id"], "admin-1", 1)
    assert said.splitlines()[0] == "Run python3 -m pytest -q" and said.endswith("Process completed with exit code 1.")
    assert "assert 5 == 4" in said and "1 failed, 7 passed" in said
    for aside in ("27 warnings", "macOS", "2126-", "\x1b", "shell:", "earlier step", "Post job"):
        assert aside not in said, aside
    long = ap.printed(job["id"], "admin-1", 2)
    assert "assert 5 == 4" in long and "[…]" in long and "1 failed, 7 passed" in long and len(long) < ap.COMMENT_CHARS + 200
    assert ap.printed(job["id"], "admin-1", 3) == "2 problems\n\na.py: unused", "one that GitHub's own runner did not run"
    assert ap.printed(job["id"], "admin-1", 4) is None and ap.printed("abcdefabcdef", "admin-1", 1) is None


def test_the_end_of_a_log_that_is_no_test_run_is_shown():
    said = ap._failure("##[group]Run docker build .\n##[endgroup]\n" + "layer\n" * 5000 + "no space left\n##[error]exit code 1\n")
    assert said.startswith("Run docker build .\n") and said.endswith("no space left\nexit code 1") and len(said) < ap.COMMENT_CHARS + 100
    assert ap._failure("cut off before it began") == "cut off before it began"
    assert ap._failure("") == ""


def test_the_page_is_told_when_the_pull_request_needs_something(github):
    job = proposed(github)
    github.pull["mergeable"] = False
    github.push(job["branch"], {"agent_runtime/plugins/packages/doubler/note.md": "A note.\n"})
    seen = ap.look(job["id"], "admin-1")
    assert seen["conflicts"] and seen["pushed"]
    github.pull.update(state="closed", merged=True)
    seen = ap.look(job["id"], "admin-1")
    assert seen["state"] == "merged" and not seen["conflicts"] and not seen["pushed"]


def test_an_account_that_may_not_read_the_checks_still_reads_the_rest(github):
    job = proposed(github)
    github.refuses.add("check-runs")
    seen = ap.look(job["id"], "admin-1")
    assert seen["checks"] is None and seen["said"] == []


@pytest.mark.parametrize("ends,word", [({"merged": True, "state": "closed"}, "merged"), ({"state": "closed"}, "closed")])
def test_a_merged_or_closed_one_takes_no_more(github, ends, word):
    job = proposed(github)
    github.pull.update(ends)
    with pytest.raises(ar.AdminRunConflict, match=f"was {word} on GitHub; start a new change"):
        ar.follow_up(job["id"], "admin-1", "More", background=False)
    assert ar.get(job["id"])["state"] == "opened" and not ar.get(job["id"])["messages"]


def test_a_change_with_a_pull_request_is_kept_whatever_state_it_is_in(github):
    job = goes_on(proposed(github), "Name it", editing(INIT, "double(x)", "double(x, /)"))
    assert job["state"] == "graded"
    with pytest.raises(ar.AdminRunConflict, match="was proposed"):
        ar.forget(job["id"], "admin-1")


def test_a_run_opened_before_this_goes_on_from_what_it_opened(github):
    job = proposed(github)
    record = ar._load(job["id"], "admin-1")
    record.pull = {}
    ar._save(record)
    assert ar._load(job["id"], "admin-1").pull["head"] == job["head"]
    job = goes_on(job, "Name it", editing(INIT, "double(x)", "double(x, /)"))
    ar.open_graded(job["id"], "admin-1", background=False)
    assert ar.get(job["id"])["state"] == "opened"


def test_the_route_answers_the_owner_and_says_why_it_cannot(github, monkeypatch):
    import api.server as server

    monkeypatch.setenv("AGENT_MODE", "local")
    client = server.app.test_client()
    job = ar.start("Add a doubler plugin", "local-admin", engine=engine_writing(PLUGIN), dry_run=True, background=False)
    at = f"/agent/admin/changes/{job['id']}/pull"
    assert client.get(at).status_code == 409
    ar.open_graded(job["id"], "local-admin", background=False)
    assert client.get(at).get_json()["number"] == 9
    assert client.get("/agent/admin/changes/abcdefabcdef/pull").status_code == 404
    github.lists["check-runs"] = [{"id": 1, "name": "tests", "status": "completed", "conclusion": "failure"}]
    github.logs = {1: b"no space left"}
    assert client.get(f"{at}/checks/1").get_json() == {"text": "no space left"}
    assert client.get(f"{at}/checks/2").status_code == 404
    monkeypatch.setattr(github, "answer", lambda *a, **k: (_ for _ in ()).throw(OSError("no route")))
    refused = client.get(at)
    assert refused.status_code == 502 and "could not be asked" in refused.get_json()["error"]
    assert client.get(f"{at}/checks/1").status_code == 502


def test_the_gate_names_a_file_whose_two_versions_were_not_settled():
    rows = [{"path": p, "status": s} for p, s in (("a.py", "M"), ("b.md", "M"), ("gone.py", "D"), ("new.py", "A"))]
    marks = b"x\n<<<<<<< HEAD\n1\n=======\n2\n>>>>>>> dev\n"
    now = {"a.py": marks, "b.md": marks, "new.py": b"=======\nA heading\n=======\n", "gone.py": b""}
    before = {"b.md": marks}
    found = admin_gate.unsettled(rows, lambda p: before.get(p, b""), now.__getitem__)
    assert found == ["a.py: git's marks from <<<<<<< to >>>>>>> are still in it; settle the two versions"]
