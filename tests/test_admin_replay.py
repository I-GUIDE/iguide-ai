"""The admin-mode replay driver (architecture stage 215): what it asks, what it hides, and how it
counts. The runs themselves happen on a scratch server; these check the driver on this branch's
own history."""
from __future__ import annotations

from pathlib import Path

import pytest

from gis_harness import admin_replay as ar

REPO = Path(__file__).resolve().parents[1]


def _has(sha: str) -> bool:
    import subprocess

    return subprocess.run(["git", "-C", str(REPO), "cat-file", "-e", f"{sha}^{{commit}}"],
                          capture_output=True).returncode == 0


needs_history = pytest.mark.skipif(not all(_has(s.sha) for s in ar.STAGES), reason="needs dsh's history")


@needs_history
def test_the_task_is_the_why_and_never_what_changed():
    for stage in ar.STAGES:
        doc = ar.git(REPO, "show", f"{stage.sha}:{ar.ARCH_DOC}")
        task = ar.task_of(doc, stage.id)
        full = ar.entry(doc, stage.id)
        assert len(task) > 200, stage.id
        assert "**What changed" not in task and "**Change." not in task, stage.id
        assert not task.startswith("Stage"), "the title without its number"
        assert len(task) < len(full) + 200, "only part of the entry"
    doc = ar.git(REPO, "show", f"cc51f7f:{ar.ARCH_DOC}")
    task = ar.task_of(doc, "209.1")
    assert task.startswith("A tab highlights as one shape") and "subarea of the tab" in task
    assert "drop the radius" not in task


@needs_history
def test_the_hidden_tests_are_the_stage_s_own():
    assert ar.hidden_files(REPO, "7dbf8a5")["python"], "stage 197 brought a test file"
    assert ar.hidden_files(REPO, "cc51f7f") == {"python": [], "frontend": []}, "209.1 changed CSS only"
    fe = ar.hidden_files(REPO, "eb3d653")
    assert fe["frontend"] and all(p.endswith(".check.ts") for p in fe["frontend"])
    assert set(ar.new_check_scripts(REPO, "eb3d653")) == {"check:fold"}, "stage 178 rewrote foldTrace.check.ts"
    assert ar.new_check_scripts(REPO, "7dbf8a5") == {}


@needs_history
def test_a_replay_starts_a_core_dry_run_on_the_parent_and_counts_a_handoff(tmp_path, monkeypatch):
    seen = {}

    def start(task, owner, *, base, dry_run, scope, background):
        seen.update(task=task, base=base, dry_run=dry_run, scope=scope, background=background)
        return {"id": "j1", "state": "graded", "verdict": "pass", "diff": "d",
                "report": {"verdict": "pass", "reasons": [], "changed": [{"status": "M", "path": "x.py"}]}}

    monkeypatch.setattr(ar, "run_hidden", lambda repo, sha, patch, work: {"ok": True, "summary": "python: 3 passed"})
    stage = next(s for s in ar.STAGES if s.id == "197")
    row = ar.replay(REPO, stage, "o", tmp_path, start=start)
    parent = ar.git(REPO, "rev-parse", f"{stage.sha}^").strip()
    assert seen == {"task": row["task"], "base": parent, "dry_run": True, "scope": "core", "background": False}
    assert row["handed_off"] and (tmp_path / "197.json").is_file()
    text = ar.summary([row, {**row, "stage": "x", "verdict": "fail", "handed_off": False,
                             "reasons": ["outside the core scope"]}])
    assert "**1 of 2 handed off**" in text and "outside the core scope" in text


def test_the_gate_failing_is_not_a_handoff_even_when_hidden_tests_pass():
    row = {"stage": "1", "kind": "backend", "verdict": "fail", "state": "graded", "reasons": ["r"],
           "hidden": {"ok": True, "summary": "ok"}, "handed_off": False, "seconds": 60}
    assert "**0 of 1 handed off**" in ar.summary([row])


def test_a_stage_with_no_test_of_its_own_is_gate_only():
    row = {"stage": "209.1", "kind": "frontend", "verdict": "pass", "state": "graded", "reasons": [],
           "hidden": {"summary": "the stage brought no test files"}, "handed_off": "gate only", "seconds": 60}
    text = ar.summary([row])
    assert "**0 of 1 handed off**" in text and "1 passed the gate with no test" in text and "gate only" in text
