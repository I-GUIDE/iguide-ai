"""A tool plugin fetched from a GitHub repository, and one exported from create mode and fetched
back (architecture stage 248; plans' gallery items "pinned to its commit" and "verifies unchanged").

Offline: GitHub is the fake from ``test_skill_github`` behind ``skill_sources._http_get``, and the
plugin's tests run in this interpreter through ``test_sandboxed_plugins.LocalExecutor``, as the
sandbox would run them.
"""
from __future__ import annotations

import io
import json
import zipfile

import pytest

from agent_runtime import identity, sandboxed_plugins as sp, skill_sources, user_skills
from rag_pipeline.tests.moderation import listed
from rag_pipeline.tests.test_sandboxed_plugins import LocalExecutor, package
from rag_pipeline.tests.test_skill_github import (ALICE, BOB, SHA1, SHA2, FakeGitHub,  # noqa: F401
                                                  env)

PREFIX = "plugins/word-count/"


def _tree(files):
    return {PREFIX + path: content for path, content in files.items()}


@pytest.fixture
def local(monkeypatch, tmp_path):
    ex = LocalExecutor(tmp_path)
    monkeypatch.setattr(sp, "_executor", lambda: ex)
    return ex


@pytest.fixture
def github(monkeypatch):
    fake = FakeGitHub()
    fake.trees = {SHA1: {**_tree(package()), "README.md": "tools"}}
    monkeypatch.setattr(skill_sources, "_http_get", fake)
    return fake


def _user(uid):
    return identity.User(id=uid, role=4)


def _installed_tool_py(user):
    [(record, files)] = user_skills.installed_plugins(user)
    return record, files["tool.py"]


def test_a_tool_plugin_from_a_repository_is_pinned_and_a_later_commit_waits_for_its_owner(github, local):
    alice, bob = _user(ALICE), _user(BOB)
    record = user_skills.create_from_github(alice, "acme/skills", path="plugins/word-count")
    assert record["kind"] == "plugin" and record["verification"]["grade"] == 2
    assert record["source"]["commit"] == SHA1 and record["source"]["repo"] == "acme/skills"
    assert local.calls, "the repository's plugin was tested here before it was kept"
    listed(alice, record["id"])
    user_skills.install(bob, record["id"])

    changed = package(**{"tool.py": package()["tool.py"] + b" # v2\n"})
    github.trees[SHA2] = {**_tree(changed), "README.md": "tools"}
    github.head = SHA2
    check = user_skills.github_check(alice, record["id"])
    assert check["changed"] is True and check["latest"] == SHA2
    assert user_skills.get(alice, record["id"])["version"] == record["version"], "a check changes nothing"
    assert _installed_tool_py(alice)[1] == package()["tool.py"]

    updated = user_skills.github_update(alice, record["id"])
    assert updated["source"]["commit"] == SHA2 and updated["version"] != record["version"]
    assert _installed_tool_py(alice)[1] == changed["tool.py"]
    assert _installed_tool_py(bob)[1] == package()["tool.py"], "Bob keeps the version he installed"


def test_a_failing_plugin_in_a_repository_is_refused_with_the_case_that_failed(github, local):
    broken = package(**{"tests.json": json.dumps([{"name": "three words", "args": {"text": "a b c"},
                                                   "expect": {"count": 4}}]).encode()})
    github.trees[SHA1] = _tree(broken)
    with pytest.raises(user_skills.Invalid) as raised:
        user_skills.create_from_github(_user(ALICE), "acme/skills", path="plugins/word-count")
    assert "three words" in json.dumps(raised.value.issues)


def test_a_create_mode_plugin_exported_and_fetched_back_verifies_unchanged(github, local):
    """Create mode's submit stores a draft; installing it is the approval. Its export pushed to a
    repository and fetched back is the same content version and the same grade."""
    alice, bob = _user(ALICE), _user(BOB)
    draft = user_skills.create(alice, package(), install=False, draft=True)
    user_skills.install(alice, draft["id"])
    name, data = user_skills.export_zip(alice, draft["id"])
    archive = zipfile.ZipFile(io.BytesIO(data))
    assert name == "word-count.zip" and {n.split("/")[0] for n in archive.namelist()} == {"word-count"}
    exported = {n.split("/", 1)[1]: archive.read(n) for n in archive.namelist()}

    github.trees[SHA1] = {"tools/word-count/" + p: c for p, c in exported.items()}
    fetched = user_skills.create_from_github(bob, "acme/skills", path="tools/word-count")
    assert fetched["version"] == draft["version"], "the round trip keeps the content version"
    assert fetched["verification"]["grade"] == draft["verification"]["grade"] == 2
    assert fetched["source"]["commit"] == SHA1

