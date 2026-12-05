"""The store's checks as a command (architecture stage 228; plugin-system-plan.md, "The plugin
gallery": "The validator ships as a command. An author runs the manifest check and the tests in
their repository's CI and sees the same result the server will give").

Under test:
- the command reads a package directory as the store reads an upload: hidden paths (`.git`) are
  not part of it, and the store's size limits apply;
- its verdict is the server's: the same issues as `user_skills.check`, and for a plugin that runs
  code the same tests and grade as a submit (`user_skills._verify`), failures included;
- `--no-tests` says the tests were not run rather than calling the package good;
- the exit status is 0 when every path passes, 1 when one fails, 2 for an unreadable path;
- the guide's shipped templates pass it.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from agent_runtime import plugin_check, sandboxed_plugins, user_skills

TEMPLATES = Path(__file__).resolve().parents[2] / "skills" / "writing-tool-plugins" / "templates"

PANEL_ONLY = {"name": "flood-key", "description": "A legend for flood layers on the map.", "license": "MIT",
              "panel": {"title": "Flood key", "slot": "map",
                        "elements": [{"type": "legend", "layers": {"label": "flood"}}]}}


@pytest.fixture(autouse=True)
def store(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))


def write(root: Path, files: dict) -> Path:
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode())
    return root


def passing_tests(monkeypatch, grade=2, ok=True):
    calls = []

    def fake(files, **_):
        calls.append(sorted(files))
        rows = [{"name": "three points", "ok": ok, **({} if ok else {"failed": {"count": [3, 4]}})}]
        return {"ok": ok, "grade": grade if ok else None, "results": rows}

    monkeypatch.setattr(sandboxed_plugins, "run_tests", fake)
    return calls


def test_a_panel_only_plugin_passes_with_nothing_to_run(tmp_path, capsys):
    pkg = write(tmp_path / "flood-key", {"plugin.json": json.dumps(PANEL_ONLY)})
    assert plugin_check.main([str(pkg)]) == 0
    out = capsys.readouterr().out
    assert out.startswith("ok  ") and "plugin flood-key" in out and "grade 2" in out
    assert "nothing runs" in out


def test_a_bad_manifest_fails_with_the_server_s_own_message(tmp_path, capsys):
    bad = {**PANEL_ONLY, "panel": {**PANEL_ONLY["panel"], "slot": "footer"}}
    pkg = write(tmp_path / "bad", {"plugin.json": json.dumps(bad)})
    server = user_skills.check(plugin_check.read_package(pkg))
    assert not server["ok"]
    assert plugin_check.main([str(pkg), "--json"]) == 1
    printed = json.loads(capsys.readouterr().out)
    assert printed["issues"] == server["issues"] and printed["ok"] is False


def test_hidden_files_are_not_part_of_the_package(tmp_path):
    pkg = write(tmp_path / "p", {"plugin.json": json.dumps(PANEL_ONLY), ".git/config": "[core]",
                                 ".env": "SECRET=x", "notes/.draft.md": "x"})
    assert set(plugin_check.read_package(pkg)) == {"plugin.json"}


def test_a_package_over_the_store_s_limit_is_unreadable(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(user_skills, "max_bytes", lambda: 100)
    pkg = write(tmp_path / "big", {"plugin.json": json.dumps(PANEL_ONLY), "data.bin": b"x" * 200})
    assert plugin_check.main([str(pkg)]) == 2
    assert "larger than" in capsys.readouterr().out


def test_a_missing_path_is_unreadable(tmp_path, capsys):
    assert plugin_check.main([str(tmp_path / "nowhere")]) == 2
    assert "not a directory or a .zip" in capsys.readouterr().out


def test_the_tool_template_runs_its_tests_and_reports_the_grade(tmp_path, monkeypatch, capsys):
    calls = passing_tests(monkeypatch)
    pkg = shutil.copytree(TEMPLATES / "tool", tmp_path / "tool")
    assert plugin_check.main([str(pkg)]) == 0
    out = capsys.readouterr().out
    assert "test passed: three points" in out and "grade 2: its tests check values" in out
    assert calls and "tool.py" in calls[0] and "tests.json" in calls[0]


def test_a_failing_test_fails_with_the_issues_a_submit_would_show(tmp_path, monkeypatch, capsys):
    passing_tests(monkeypatch, ok=False)
    pkg = shutil.copytree(TEMPLATES / "tool", tmp_path / "tool")
    files = plugin_check.read_package(pkg)
    with pytest.raises(user_skills.Invalid) as err:
        user_skills._verify(user_skills.check(files), files)
    assert plugin_check.main([str(pkg), "--json"]) == 1
    printed = json.loads(capsys.readouterr().out)
    messages = [i["message"] for i in printed["issues"]]
    assert str(err.value) in messages
    assert [i["message"] for i in err.value.issues][0] in messages


def test_no_tests_says_they_were_not_run(tmp_path, monkeypatch, capsys):
    calls = passing_tests(monkeypatch)
    pkg = shutil.copytree(TEMPLATES / "tool", tmp_path / "tool")
    assert plugin_check.main([str(pkg), "--no-tests"]) == 0
    assert calls == []
    assert "tests not run (--no-tests)" in capsys.readouterr().out


def test_every_template_passes_the_static_checks(capsys):
    paths = [str(p) for p in sorted(TEMPLATES.iterdir()) if p.is_dir()]
    assert len(paths) >= 4
    assert plugin_check.main(paths + ["--no-tests"]) == 0, capsys.readouterr().out


def test_one_failing_path_fails_the_run(tmp_path, capsys):
    good = write(tmp_path / "good", {"plugin.json": json.dumps(PANEL_ONLY)})
    bad = write(tmp_path / "bad", {"plugin.json": "{not json"})
    assert plugin_check.main([str(good), str(bad)]) == 1
    out = capsys.readouterr().out
    assert out.count("ok  ") == 1 and "FAILED  " in out


def test_a_zip_is_read_as_an_upload_is(tmp_path):
    import zipfile

    archive = tmp_path / "flood-key.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("flood-key/plugin.json", json.dumps(PANEL_ONLY))
    assert set(plugin_check.read_package(archive)) == {"plugin.json"}
    assert plugin_check.check_package(plugin_check.read_package(archive))["ok"] is True


def test_a_skill_directory_is_checked_too(tmp_path, capsys):
    skill = write(tmp_path / "flood-depth", {"SKILL.md": "---\nname: flood-depth\ndescription: >\n  Estimates "
                                             "flood depth over a county from a DEM. Use when the user asks for "
                                             "flood depth.\nlicense: MIT\n---\n# Flood depth\n\n1. Fetch a DEM.\n"})
    assert plugin_check.main([str(skill)]) == 0
    assert "(skill flood-depth)" in capsys.readouterr().out
