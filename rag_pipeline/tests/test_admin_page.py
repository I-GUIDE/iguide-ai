"""What the admin page asks of the server (architecture stage 347).

The page shows a change being checked part by part, says what a change is proposed to and how long the
checks take here, and lets an admin put away a run they are done with.
"""
from __future__ import annotations

import json
import os

import pytest
from flask import Flask

from agent_runtime import admin_run as ar
from api import admin_routes
from rag_pipeline.tests.test_admin_run import PLUGIN, engine_writing, source  # noqa: F401
from rag_pipeline.tests.test_admin_run_goes_on import INIT, a_run, grade, grades, scripted  # noqa: F401


@pytest.fixture
def page(source):  # noqa: F811
    who = {"owner": "admin-1"}
    app = Flask(__name__)
    app.register_blueprint(admin_routes.make_blueprint(lambda: (who["owner"], None)))
    return app.test_client(), who


def test_the_timeline_says_which_check_runs(source, monkeypatch):  # noqa: F811
    """The real gate. The package triples, so its own test fails, and nothing goes on by itself."""
    monkeypatch.setenv("AGENT_ADMIN_AUTO_ROUNDS", "0")
    job = a_run(engine_writing({**PLUGIN, INIT: "def double(x):\n    return x * 3\n"}))
    assert job["state"] == "rejected"
    told = [(e["name"], e["ok"]) for e in ar.events(job["id"]) if e["kind"] == "checking"]
    assert told == [("base_suite", None), ("base_suite", True), ("own_tests", None), ("own_tests", False)]


def test_the_list_says_what_a_change_is_proposed_to(page, grades, monkeypatch):  # noqa: F811
    client, _ = page
    at = "/agent/admin/changes"
    assert client.get(at).json["about"] == {"repo": "example/repo", "base": "dev", "scope": "core",
                                            "page": False, "checks_s": None, "why_not": ""}
    timed = grade()
    timed["tests"]["base_suite"]["seconds"] = 61.0
    timed["tests"].update(own_tests={"ok": True, "seconds": 2.5}, harness=[{"name": "validators_bench", "seconds": 1.0}])
    grades.append(timed)
    a_run(scripted({"write": PLUGIN}))
    assert client.get(at).json["about"]["checks_s"] == 64.5, "how long to wait, from the last time"

    monkeypatch.setenv("AGENT_MODE", "token")
    assert "AGENT_ADMIN_TEST_IMAGE" in client.get(at).json["about"]["why_not"], "said before anything is typed"
    monkeypatch.setenv(ar.REPO_ENV, "not a repository")
    answer = client.get(at)
    assert answer.status_code == 200 and answer.json["about"]["why_not"], "a wrong setting does not hide the runs"
    assert len(answer.json["jobs"]) == 1


def test_the_last_checks_that_ran_say_how_long_they_take(source):  # noqa: F811
    def record(name, age, report):
        path = ar._jobs_dir() / f"{name}.json"
        path.write_text(json.dumps({"id": name, "report": report}))
        os.utime(path, (1_700_000_000 - age, 1_700_000_000 - age))

    record("a" * 12, 30, {"tests": {"base_suite": {"seconds": 900}}})
    record("b" * 12, 20, {"tests": {"base_suite": {"seconds": 40}}, "frontend": {"seconds": 8}})
    record("c" * 12, 10, {"tests": {"skipped": "the change failed the gate before the tests"}})
    (ar._jobs_dir() / "half.json").write_text("{")
    assert ar._checks_s() == 48


def test_a_run_an_admin_is_done_with_is_put_away(page, grades):  # noqa: F811
    client, who = page
    job = a_run(scripted({"write": PLUGIN}))
    at = f"/agent/admin/changes/{job['id']}"
    left = lambda: sorted(p.name for p in ar._jobs_dir().glob(f"{job['id']}*"))      # noqa: E731
    assert len(left()) == 3, "its record, its timeline and its change"

    who["owner"] = "admin-2"
    assert client.delete(at).status_code == 404, "another admin's run is not there"
    who["owner"] = "admin-1"
    held = ar._claim(job["id"])                      # as while it is being written or checked
    busy = client.delete(at)
    held.close()
    assert busy.status_code == 409 and "still going" in busy.json["error"] and len(left()) == 3

    assert client.delete(at).json == {"deleted": job["id"]}
    assert left() == [] and client.get(at).status_code == 404 and client.get("/agent/admin/changes").json["jobs"] == []
    assert client.delete(at).status_code == 404


def test_a_proposed_change_keeps_its_run(page, grades, monkeypatch):  # noqa: F811
    client, _ = page
    job = ar.start("Add a doubler plugin", "admin-1", engine=scripted({"write": PLUGIN}), background=False,
                   opener=lambda job, work: "https://github.com/example/repo/pull/7")
    assert job["state"] == "opened"
    kept = client.delete(f"/agent/admin/changes/{job['id']}")
    assert kept.status_code == 409 and "proposed" in kept.json["error"]
    assert ar.get(job["id"], "admin-1")["pr_url"].endswith("/pull/7")
