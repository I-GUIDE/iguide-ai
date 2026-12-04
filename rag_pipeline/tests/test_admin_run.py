"""Admin mode's run (architecture stage 168): a task becomes a draft pull request, graded from outside.

Each case clones a small repository laid out like this one (the same layout as test_admin_gate), runs
a fake engine on the clone, and lets the real gate grade the host's commit. Under test: the clone
carries no untracked file; the engine's own state is not committed; a change in scope is opened
and one outside it is not; an engine that fails or changes nothing opens nothing; a job is its
owner's; the token reaches git through the environment and never an argv; the pull request is a
draft against the base branch with the gate's report in its body.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from agent_runtime import admin_run as ar

PKG = "agent_runtime/plugins/packages"
PKG_TESTS = "rag_pipeline/tests/plugin_packages"
BASE = {
    "agent_runtime/__init__.py": "",
    "agent_runtime/plugins/__init__.py": "",
    f"{PKG}/__init__.py": "",
    "rag_pipeline/__init__.py": "",
    "rag_pipeline/tests/__init__.py": "",
    f"{PKG_TESTS}/__init__.py": "",
    "rag_pipeline/tests/test_core.py": "def test_the_answer():\n    assert 6 * 7 == 42\n",
    "docs/agent-architecture-changes.md": "# Changes\n\n## Stage 1\n\nThe first entry.\n",
}
PLUGIN = {
    f"{PKG}/doubler/__init__.py": "def double(x):\n    return x * 2\n",
    f"{PKG_TESTS}/doubler/__init__.py": "",
    f"{PKG_TESTS}/doubler/test_doubler.py":
        "from agent_runtime.plugins.packages.doubler import double\n\n\ndef test_double():\n    assert double(21) == 42\n",
}
ENTRY = "\n## Stage 2\n\nA doubler plugin, because numbers needed doubling.\n"


def git(repo, *args):
    done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def write(root: Path, files):
    for path, text in files.items():
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)


@pytest.fixture
def source(tmp_path, monkeypatch):
    root = tmp_path / "source"
    root.mkdir()
    git(root, "init", "-q", "-b", "dev")
    git(root, "config", "user.email", "t@example.org")
    git(root, "config", "user.name", "T")
    write(root, BASE)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "base")
    (root / ".env").write_text("OPENAI_KEY=sk-not-for-the-clone\n")      # untracked
    monkeypatch.setenv(ar.SOURCE_ENV, str(root))
    monkeypatch.setenv(ar.REPO_ENV, "example/repo")
    monkeypatch.delenv(ar.BASE_BRANCH_ENV, raising=False)
    monkeypatch.setenv("AGENT_CODE_EXEC_WORK_ROOT", str(tmp_path / "work"))
    monkeypatch.setenv("AGENT_MODE", "local")       # grading in-process is for local mode only
    monkeypatch.delenv("AGENT_ADMIN_TEST_IMAGE", raising=False)
    jobs = tmp_path / "jobs"
    jobs.mkdir()
    monkeypatch.setattr(ar, "_jobs_dir", lambda: jobs)
    return root


def engine_writing(files, *, doc=ENTRY, seen=None):
    def engine(work: Path, prompt: str):
        if seen is not None:
            seen.update(prompt=prompt, env_file=(work / ".env").exists())
        write(work, files)
        if doc:
            with open(work / "docs/agent-architecture-changes.md", "a") as fh:
                fh.write(doc)
        (work / "opencode.json").write_text("{}")                          # the engine's own state
        (work / ".local" / "share").mkdir(parents=True)
        (work / ".local" / "share" / "log").write_text("x")
        return {"ok": True, "transcript": "Added a doubler plugin and its test."}
    return engine


def test_a_change_in_scope_is_committed_graded_and_opened(source):
    seen, opened = {}, []

    def opener(job, work):
        opened.append((job.branch, git(work, "show", "--name-only", "--format=", "HEAD").splitlines()))
        return "https://github.com/example/repo/pull/7"

    job = ar.start("Add a doubler plugin", "admin-1", engine=engine_writing(PLUGIN, seen=seen),
                   opener=opener, background=False)
    assert job["state"] == "opened" and job["verdict"] == "pass"
    assert job["pr_url"].endswith("/pull/7") and job["branch"].startswith("admin/add-a-doubler-plugin-")
    assert not seen["env_file"], "the clone carries no untracked file"
    assert "ONE plugin package" in seen["prompt"] and "Add a doubler plugin" in seen["prompt"]
    branch, files = opened[0]
    assert branch == job["branch"]
    assert sorted(files) == sorted([*PLUGIN, "docs/agent-architecture-changes.md"]), \
        "the engine's own state is not committed"
    record = ar.get(job["id"], "admin-1")
    assert record["state"] == "opened" and record["head"] and record["transcript"]
    assert ar.get(job["id"], "admin-2") is None, "a job is its owner's"
    assert ar.list_jobs("admin-1")[0]["id"] == job["id"] and ar.list_jobs("admin-2") == []
    assert ar.list_jobs("admin-1")[0]["scope"] == "plugin", \
        "the page tags a run by its scope from the list (stage 190.2)"


def test_a_change_outside_its_scope_is_rejected_and_opens_nothing(source):
    opened = []
    job = ar.start("Change identity", "admin-1",
                   engine=engine_writing({**PLUGIN, "agent_runtime/identity.py": "OPEN = True\n"}),
                   opener=lambda j, w: opened.append(1) or "x", background=False)
    assert job["state"] == "rejected" and job["verdict"] == "fail" and not opened
    assert "outside the plugin scope" in job["error"] and "agent_runtime/identity.py" in job["error"]
    listed, = ar.list_jobs("admin-1")
    assert listed["state"] == "rejected" and listed["error"] == job["error"], \
        "the admin's page shows why from the list (stage 169)"


@pytest.mark.parametrize("engine,reason", [
    (lambda w, p: {"ok": True, "transcript": "nothing to do"}, "the engine changed nothing"),
    (lambda w, p: {"ok": False, "error": "exit 1", "transcript": ""}, "the engine did not finish: exit 1"),
])
def test_an_engine_that_fails_or_changes_nothing_opens_nothing(source, engine, reason):
    job = ar.start("Anything", "admin-1", engine=engine, opener=lambda j, w: pytest.fail("opened"),
                   background=False)
    assert job["state"] == "failed" and reason in job["error"]


def test_a_task_and_a_base_are_checked_before_anything_runs(source, monkeypatch):
    with pytest.raises(ar.AdminRunError, match="a task is required"):
        ar.start("  ", "admin-1", background=False)
    with pytest.raises(ar.AdminRunError, match="at most"):
        ar.start("x" * (ar.MAX_TASK_CHARS + 1), "admin-1", background=False)
    with pytest.raises(ar.AdminRunError, match="base must be"):
        ar.start("t", "admin-1", base="main; rm -rf /", background=False)
    monkeypatch.setenv(ar.REPO_ENV, "not a repo")
    with pytest.raises(ar.AdminRunError, match="is not owner/name"):
        ar.start("t", "admin-1", background=False)


def test_the_opener_pushes_with_the_token_in_the_environment_and_opens_a_draft(source, monkeypatch, tmp_path):
    token = "ghp_secret_token_value"
    monkeypatch.setenv(ar.TOKEN_ENV, token)
    calls, posted = [], {}

    def fake_git(repo, *args, env=None, check=True):
        calls.append((args, env or {}))
        return ""

    class Resp:
        status_code = 201
        text = ""

        def json(self):
            return {"html_url": "https://github.com/example/repo/pull/9"}

    def fake_post(url, json=None, headers=None, timeout=None):
        posted.update(url=url, body=json, headers=headers)
        return Resp()

    import requests
    monkeypatch.setattr(ar, "_git", fake_git)
    monkeypatch.setattr(requests, "post", fake_post)
    job = ar.Job(id="abcdef123456", task="Add a doubler plugin\nwith tests", owner="admin-1",
                 branch="admin/add-a-doubler-abcdef", report={"verdict": "pass", "reasons": [],
                                                             "protected": {"the tests": ["x"]}})
    monkeypatch.setattr(ar.admin_gate, "render", lambda report: "GATE REPORT")
    url = ar.github_opener(job, tmp_path)
    assert url.endswith("/pull/9")
    (args, env), = calls
    assert args[0] == "push" and all(token not in a for a in args), "the token is never in an argv"
    assert any(token not in v and "AUTHORIZATION: basic" in v for v in env.values())
    assert posted["url"] == "https://api.github.com/repos/example/repo/pulls"
    body = posted["body"]
    assert body["draft"] is True and body["base"] == "dev" and body["head"] == job.branch
    assert body["title"] == "Admin mode: Add a doubler plugin"
    assert "GATE REPORT" in body["body"] and "Needs review from:** the tests" in body["body"]
    # The body is the run's own record. It names admin mode and the job; it carries no
    # "Generated by Claude Code" line, which was copied in by the session that wrote this module
    # and was false: the engine is the agent's loop on the deployment's model (stage 178.1).
    assert body["body"].startswith("Proposed by admin mode (job `")
    assert "Claude Code" not in body["body"] and "claude.ai/code" not in body["body"]


def test_without_a_token_nothing_is_pushed(source, monkeypatch, tmp_path):
    monkeypatch.delenv(ar.TOKEN_ENV, raising=False)
    monkeypatch.setattr(ar, "_git", lambda *a, **k: pytest.fail("pushed"))
    with pytest.raises(ar.AdminRunError, match="AGENT_ADMIN_GITHUB_TOKEN is not set"):
        ar.github_opener(ar.Job(id="abcdef123456", task="t", owner="o", branch="b"), tmp_path)


# --- the entry point ----------------------------------------------------------------------------

def _client(monkeypatch, mode):
    import api.server as server

    monkeypatch.setenv("AGENT_MODE", mode)
    return server, server.app.test_client()


def test_local_mode_starts_a_job_and_reads_it_back(source, monkeypatch):
    server, client = _client(monkeypatch, "local")
    started = []
    monkeypatch.setattr(ar, "start", lambda task, owner, base="", dry_run=False, scope="plugin":
                        started.append((task, owner, base, dry_run) + ((scope,) if scope != "plugin" else ()))
                        or {"id": "abcdef123456", "state": "queued", "task": task})
    resp = client.post("/agent/admin/changes", json={"task": "Add a doubler plugin"})
    assert resp.status_code == 202 and resp.get_json()["id"] == "abcdef123456"
    assert started == [("Add a doubler plugin", "local-admin", "", False)]
    client.post("/agent/admin/changes", json={"task": "t", "dryRun": True})
    client.post("/agent/admin/changes", json={"task": "t", "dryRun": "yes"})
    assert [s[3] for s in started[1:]] == [True, False], "only a JSON true asks for a dry run"
    client.post("/agent/admin/changes", json={"task": "t", "scope": "core"})
    assert started[-1][4:] == ("core",), "the scope reaches the run (stage 189)"
    assert client.get("/agent/admin/changes/ffffffffffff").status_code == 404


def test_demo_mode_and_a_non_admin_are_refused(source, monkeypatch):
    server, client = _client(monkeypatch, "demo")
    monkeypatch.setattr(ar, "start", lambda *a, **k: pytest.fail("started"))
    assert client.post("/agent/admin/changes", json={"task": "t"}).status_code == 403
    server, client = _client(monkeypatch, "token")
    from flask import jsonify

    def refuse():
        return None, (jsonify({"error": "Forbidden", "reason": "admin_required"}), 403)

    monkeypatch.setattr(server, "_require_admin", refuse)
    resp = client.post("/agent/admin/changes", json={"task": "t"})
    assert resp.status_code == 403 and resp.get_json()["reason"] == "admin_required"


def test_without_git_a_run_is_refused_before_it_starts(source, monkeypatch):
    """The agent's image had no git (prototype server, 2026-12-02)."""
    monkeypatch.setattr(ar.shutil, "which", lambda name: None)
    with pytest.raises(ar.AdminRunError, match="git is not installed"):
        ar.start("Add a doubler plugin", "admin-1", background=False)



def test_a_deployment_without_a_test_image_is_refused(source, monkeypatch):
    """Stage 170: outside local mode a change is graded in a container with no network, so a run
    without the image to grade in does not start."""
    monkeypatch.setenv("AGENT_MODE", "token")
    with pytest.raises(ar.AdminRunError, match="AGENT_ADMIN_TEST_IMAGE is not set"):
        ar.start("Add a doubler plugin", "admin-1", background=False)


# --- dev mode: an I-GUIDE admin or the API key (stage 172) ---------------------------------------

@pytest.fixture
def dev(source, monkeypatch):
    server, client = _client(monkeypatch, "dev")
    monkeypatch.setenv("AGENT_CHAT_API_KEY", "the-key")
    from agent_runtime import identity

    def identify(token):
        if token == "a.expired.token":
            raise identity.TokenExpired("expired")
        return identity.User(id=f"user-{token.split('.')[1]}", role=int(token.split(".")[2]))

    monkeypatch.setattr(identity, "identify", identify)
    started = []
    monkeypatch.setattr(ar, "start", lambda task, owner, base="", dry_run=False, scope="plugin": started.append(owner)
                        or {"id": "abcdef123456", "state": "queued", "task": task})
    monkeypatch.setattr(ar, "list_jobs", lambda owner: [{"owner": owner}])
    return client, started


def _post(client, headers):
    return client.post("/agent/admin/changes", json={"task": "t"}, headers=headers)


def test_dev_mode_admits_an_iguide_admin_by_their_token(dev):
    client, started = dev
    assert _post(client, {"Authorization": "Bearer a.alice.1"}).status_code == 202
    assert started == ["user-alice"], "an admin's runs are their own"
    resp = client.get("/agent/admin/changes", headers={"Authorization": "Bearer a.alice.2"})
    assert resp.status_code == 200 and resp.get_json()["jobs"] == [{"owner": "user-alice"}]


def test_dev_mode_admits_the_api_key(dev):
    client, started = dev
    assert _post(client, {"X-API-KEY": "the-key"}).status_code == 202
    assert started == ["api-key-admin"]


def test_dev_mode_refuses_a_non_admin_a_wrong_key_and_nobody(dev):
    client, started = dev
    resp = _post(client, {"Authorization": "Bearer a.bob.8"})
    assert resp.status_code == 403 and resp.get_json()["reason"] == "admin_required"
    assert _post(client, {"X-API-KEY": "not-the-key"}).status_code == 403
    assert _post(client, {}).status_code == 403
    assert client.get("/agent/admin/changes").status_code == 403, "the page's probe says no"
    assert started == []


def test_dev_mode_a_non_admin_with_the_key_is_admitted_as_the_key(dev):
    client, started = dev
    assert _post(client, {"Authorization": "Bearer a.bob.8", "X-API-KEY": "the-key"}).status_code == 202
    assert started == ["api-key-admin"]


def test_dev_mode_an_expired_token_says_so_unless_the_key_is_there(dev):
    client, started = dev
    resp = _post(client, {"Authorization": "Bearer a.expired.token"})
    assert resp.status_code == 401 and resp.get_json()["reason"] == "token_expired"
    assert _post(client, {"Authorization": "Bearer a.expired.token", "X-API-KEY": "the-key"}).status_code == 202


def test_dev_mode_without_a_configured_key_the_key_admits_nobody(dev, monkeypatch):
    """Dev mode with no key leaves chat open; it must not leave admin mode open with it."""
    client, started = dev
    monkeypatch.delenv("AGENT_CHAT_API_KEY")
    assert _post(client, {"X-API-KEY": ""}).status_code == 403
    assert _post(client, {}).status_code == 403
    assert _post(client, {"Authorization": "Bearer a.alice.1"}).status_code == 202
    assert started == ["user-alice"]


def test_a_branch_named_as_typed_is_found_in_the_clone(source):
    """Stage 173.1: a fresh clone has every branch but the default only as origin/<name>, and the
    prototype server's first dry run failed on base "dsh" with "no commit"."""
    git(source, "checkout", "-q", "-b", "feature")
    write(source, {"rag_pipeline/tests/test_feature.py": "def test_feature():\n    pass\n"})
    git(source, "add", "-A")
    git(source, "commit", "-q", "-m", "feature")
    head = git(source, "rev-parse", "HEAD")
    git(source, "checkout", "-q", "dev")
    seen = {}

    def engine(work, prompt):
        seen["has_feature"] = (work / "rag_pipeline/tests/test_feature.py").exists()
        return {"ok": True, "transcript": "nothing"}

    job = ar.start("t", "admin-1", base="feature", engine=engine, dry_run=True, background=False)
    assert job["base"] == head and seen["has_feature"]
    job = ar.start("t", "admin-1", base="no-such-branch", engine=engine, dry_run=True, background=False)
    assert job["state"] == "failed" and "no commit or branch 'no-such-branch'" in job["error"]


def test_a_long_diff_is_cut_in_the_pull_request_and_kept_on_the_job(monkeypatch):
    monkeypatch.setattr(ar.admin_gate, "render", lambda report: "GATE")
    diff = "+x\n" * 20_000
    body = ar.pr_body(ar.Job(id="abcdef123456", task="t", owner="o", diff=diff,
                             transcript="```\nfence\n```"))
    assert "(cut here; the branch holds the whole change)" in body
    assert len(body) < 65_536, "GitHub refuses a longer body"
    assert body.count("```") == 4, "a fence inside the transcript cannot close the block"
