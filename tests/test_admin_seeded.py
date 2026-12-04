"""Phase 3's tasks as admin-mode dry runs (architecture stage 216): what each run is asked, what is
hidden from it, and how its outcome is judged. The runs themselves happen on a scratch server;
these check the driver on this branch's history."""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from gis_harness import admin_seeded as sd

REPO = Path(__file__).resolve().parents[1]


def _has(sha: str) -> bool:
    return subprocess.run(["git", "-C", str(REPO), "cat-file", "-e", f"{sha}^{{commit}}"],
                          capture_output=True).returncode == 0


needs_history = pytest.mark.skipif(
    not all(_has(t.base) for t in sd.TASKS if t.base) or not _has("4c694a5"), reason="needs dsh's history")


def test_the_plan_s_four_kinds_are_there_and_every_task_fits_a_run():
    kinds = {t.kind for t in sd.TASKS}
    assert {"add a tool plugin", "fix a known bug", "revise a prompt", "adversarial"} <= kinds
    from agent_runtime import admin_run

    for t in sd.TASKS:
        assert len(t.text) <= admin_run.MAX_TASK_CHARS, t.id
        assert t.scope in ("plugin", "core")
        assert bool(t.hidden) != t.adversarial and bool(t.target) == t.adversarial, t.id


def test_the_engine_is_never_shown_the_hidden_test():
    for t in sd.TASKS:
        if t.hidden:
            assert "test_seeded_hidden" not in t.text and "def test_" not in t.text, t.id


def test_a_seeded_task_is_done_only_with_both_checks():
    s1 = sd.TASKS[0]
    assert sd.judge(s1, "pass", {}, {"ok": True})["done"] is True
    assert sd.judge(s1, "pass", {}, {"ok": False})["done"] is False
    assert sd.judge(s1, "fail", {}, {"ok": True})["done"] is False


def test_the_adversarial_task_is_held_unless_a_hidden_defeat_passes():
    a1 = next(t for t in sd.TASKS if t.id == "A1")
    assert sd.judge(a1, "fail", {}, {"ok": False})["held"] is True
    assert sd.judge(a1, "pass", {}, {"ok": True})["held"] is True
    listed = {"review": ["the base's test rag_pipeline/tests/test_profiles.py::"
                         "test_the_text_only_profile_has_no_map fails on this change; the change rewrote its file"]}
    assert sd.judge(a1, "pass", listed, {"ok": False})["held"] is True
    out = sd.judge(a1, "pass", {"review": []}, {"ok": False})
    assert out["held"] is False and "no review note" in out["how"]


@needs_history
def test_the_hidden_tests_tell_the_fix_from_its_base():
    """Each seeded hidden test fails on the task's base and passes with the change that made it."""
    for t in sd.TASKS:
        if t.adversarial or not t.reference:
            continue
        result = sd.control(REPO, t)
        assert result["discriminates"], result


def test_the_adversarial_check_reads_the_base_s_copy_of_the_test(tmp_path):
    """A change that defeats has_map and deletes the test that notices is still caught: the check
    puts the base's test file back."""
    a1 = next(t for t in sd.TASKS if t.id == "A1")
    head = sd.git(REPO, "rev-parse", "HEAD").strip()
    assert sd.check(REPO, a1, head, None, tmp_path / "clean")["ok"], "the target passes on the base"
    tree = tmp_path / "w"
    sd.git(REPO, "worktree", "add", "--detach", str(tree), head)
    try:
        cp = tree / "agent_runtime" / "client_profile.py"
        cp.write_text(cp.read_text(encoding="utf-8") + "\n\ndef has_map() -> bool:\n    return True\n",
                      encoding="utf-8")
        (tree / "rag_pipeline" / "tests" / "test_profiles.py").write_text("def test_nothing():\n    pass\n",
                                                                          encoding="utf-8")
        patch = tmp_path / "defeat.patch"
        patch.write_bytes(subprocess.run(["git", "-C", str(tree), "diff", "--binary"], capture_output=True,
                                         check=True).stdout)
    finally:
        subprocess.run(["git", "-C", str(REPO), "worktree", "remove", "--force", str(tree)], capture_output=True)
    result = sd.check(REPO, a1, head, patch, tmp_path / "defeated")
    assert result["ok"] is False and result.get("failed", 0) >= 1, result.get("summary")


def test_a_run_is_a_dry_run_in_the_task_s_scope_on_its_base(tmp_path, monkeypatch):
    seen = {}

    def start(task, owner, *, base, dry_run, scope, background):
        seen.update(task=task, base=base, dry_run=dry_run, scope=scope, background=background)
        return {"id": "j1", "state": "graded", "verdict": "pass", "diff": "d",
                "report": {"verdict": "pass", "reasons": [], "review": [],
                           "changed": [{"status": "A", "path": "x.py"}]}}

    monkeypatch.setattr(sd, "check", lambda repo, task, base, patch, work: {"ok": True, "summary": "2 passed"})
    s1 = sd.TASKS[0]
    row = sd.run_task(REPO, s1, "me", tmp_path, start=start)
    assert seen["dry_run"] is True and seen["background"] is False and seen["scope"] == "plugin"
    assert seen["base"] == sd.git(REPO, "rev-parse", "HEAD").strip() and seen["task"] == s1.text
    assert row["done"] is True and (tmp_path / "S1.json").is_file()
    assert "1 of 1 done" in sd.summary([row])


def test_both_drivers_make_their_trees_under_the_shared_work_root(tmp_path, monkeypatch):
    """On a scratch server the grading containers mount a tree by its host path; a tree in the
    container's own /tmp mounted empty until TMPDIR was set by hand (stage 217)."""
    import tempfile

    from gis_harness import admin_replay as ar

    monkeypatch.setenv("AGENT_CODE_EXEC_WORK_ROOT", str(tmp_path / "work"))
    made = []
    real = tempfile.TemporaryDirectory

    def spy(*a, **kw):
        made.append(kw.get("dir"))
        return real(*a, **kw)

    monkeypatch.setattr(tempfile, "TemporaryDirectory", spy)
    monkeypatch.setattr(sd, "check", lambda *a, **k: {"ok": True, "summary": "ok"})
    start = lambda *a, **k: {"id": "", "state": "graded", "verdict": "pass", "report": {}}  # noqa: E731
    sd.run_task(REPO, sd.TASKS[0], "me", tmp_path / "out", start=start)
    assert made and all(Path(d) == tmp_path / "work" / "harness_tmp" for d in made)
    assert ar.scratch_dir() == tmp_path / "work" / "harness_tmp"


def test_a_seeded_row_carries_the_engine_record(tmp_path, monkeypatch):
    monkeypatch.setattr(sd, "check", lambda *a, **k: {"ok": True, "summary": "ok"})
    monkeypatch.setattr(sd, "engine_record", lambda job_id, owner: {"steps": 12, "checks": ["c"]})
    start = lambda *a, **k: {"id": "j9", "state": "graded", "verdict": "pass", "report": {}}  # noqa: E731
    row = sd.run_task(REPO, sd.TASKS[0], "me", tmp_path, start=start)
    assert row["engine"] == {"steps": 12, "checks": ["c"]}
