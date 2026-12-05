"""A user's tool plugin can bundle subagent definitions and skills (architecture stage 234;
plugin-system-plan.md, "Subagent definitions": "A plugin may bundle definitions in a new manifest
field, `agents`, beside `tools`. A 'flood analysis' plugin could ship its tools, a skill, and a
'hydrology reviewer' subagent").

Under test:
- ``plugin.json`` may name ``agents`` (each ``agents/<name>/AGENT.md``) and ``skills`` (each
  ``skills/<name>/SKILL.md``), checked by the store's own rules for a definition and a skill;
- a name that differs from its file's, a missing file, an undeclared directory under ``agents/``
  or ``skills/``, a shipped name and a duplicate are refused, naming the file;
- a package may be definitions alone, with no code and no tests;
- once installed, the bundled definitions join their owner's turns as installed ones do
  (``subagents.definitions_for``), and the skills join the turn's skill roots; nobody else's;
- switched off, uninstalled or unseeable, they leave with the plugin;
- the card lists what the plugin bundles.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_runtime import identity, sandboxed_plugins as sp, subagents, user_skills
from agent_runtime.skills import SkillRegistry

ALICE = "http://cilogon.org/serverE/users/137206"
BOB = "http://cilogon.org/serverE/users/999999"

TOOL_PY = b"def run(args, files):\n    return {'depth_m': 1.5}\n"

REVIEWER = b"""---
name: hydrology-reviewer
description: Reviews a flood analysis for unit and datum mistakes.
tools: flood_depth_tool, web_search
---
Check that depths are in metres and the datum is stated. Report each problem with its line.
"""

SKILL = b"""---
name: flood-basics
description: How to read a flood depth grid and what a bathtub fill leaves out.
---
A bathtub fill ignores connectivity and flow; say so when you report one.
"""


def package(agents=("hydrology-reviewer",), skills=("flood-basics",), tool=True, **over):
    manifest = {"name": "flood-analysis", "description": "Flood depth, a reviewer and a guide.",
                "license": "MIT"}
    files = {}
    if tool:
        manifest["tool"] = {"name": "flood_depth_tool", "description": "Depth at a point.",
                            "parameters": {"x": {"type": "number", "description": "Longitude."}}}
        files.update({"tool.py": TOOL_PY,
                      "tests.json": json.dumps([{"args": {"x": 1}, "expect": {"depth_m": 1.5}}]).encode()})
    if agents is not None:
        manifest["agents"] = list(agents)
        files.update({f"agents/{a}/AGENT.md": REVIEWER for a in agents})
    if skills is not None:
        manifest["skills"] = list(skills)
        files.update({f"skills/{s}/SKILL.md": SKILL for s in skills})
    manifest.update(over.pop("manifest", {}))
    files["plugin.json"] = json.dumps(manifest).encode()
    files.update(over)
    return {k: v for k, v in files.items() if v is not None}


class LocalExecutor:
    def __init__(self, tmp):
        self.tmp, self.n = tmp, 0

    def execute(self, code, **kw):
        self.n += 1
        work = Path(self.tmp) / f"run{self.n}"
        work.mkdir()
        p = subprocess.run([sys.executable, "-c", code], cwd=work, capture_output=True, text=True, timeout=60)
        return SimpleNamespace(stdout=p.stdout, stderr=p.stderr, error=None if p.returncode == 0 else "failed",
                               artifacts=[], exit_code=p.returncode)


@pytest.fixture(autouse=True)
def store(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))
    monkeypatch.setattr(sp, "_executor", lambda: LocalExecutor(tmp_path))


def user(uid):
    return identity.User(id=uid, role=4)


def errors(files):
    return [i["message"] for i in sp.check(files)["issues"] if i["level"] == "error"]


# --- checks -----------------------------------------------------------------------------------

def test_a_bundle_passes_and_says_what_it_carries():
    c = sp.check(package())
    assert c["ok"], c["issues"]
    assert c["agents"] == [{"name": "hydrology-reviewer",
                            "description": "Reviews a flood analysis for unit and datum mistakes.",
                            "tools": ["flood_depth_tool", "web_search"]}]
    assert c["skills"] == [{"name": "flood-basics",
                            "description": "How to read a flood depth grid and what a bathtub fill leaves out."}]


def test_definitions_alone_are_a_package():
    c = sp.check(package(tool=False))
    assert c["ok"], c["issues"]
    assert c["runs_code"] is False and c["tool"] is None


@pytest.mark.parametrize("files,needle", [
    (package(agents=("reviewer",)), "agents/reviewer/AGENT.md: its name is 'hydrology-reviewer'"),
    (package(manifest={"agents": ["hydrology-reviewer", "other"]}), "agents/other/AGENT.md is not in the plugin"),
    (package(**{"agents/stray/AGENT.md": REVIEWER}), "agents/stray is not declared"),
    (package(**{"skills/stray/SKILL.md": SKILL}), "skills/stray is not declared"),
    (package(manifest={"agents": ["hydrology-reviewer", "hydrology-reviewer"]}), "named twice"),
    (package(manifest={"agents": "hydrology-reviewer"}), "agents must be a list"),
    (package(**{"agents/hydrology-reviewer/AGENT.md": b"---\nname: hydrology-reviewer\n---\n"}),
     "agents/hydrology-reviewer/AGENT.md: the front matter has no description"),
    (package(**{"skills/flood-basics/SKILL.md": b"no front matter"}), "skills/flood-basics/SKILL.md:"),
])
def test_the_checks_name_the_file(files, needle):
    assert any(needle in m for m in errors(files)), errors(files)


def test_a_shipped_subagent_name_is_refused():
    shipped = sorted(subagents.DEFINITIONS)[0]
    body = REVIEWER.replace(b"hydrology-reviewer", shipped.encode())
    files = package(agents=(shipped,), **{f"agents/{shipped}/AGENT.md": body})
    assert any("ships" in m for m in errors(files)), errors(files)


# --- the turn ---------------------------------------------------------------------------------

def test_installed_bundles_join_their_owner_s_turns_only():
    rec = user_skills.create(user(ALICE), package())
    mine = subagents.definitions_for(user(ALICE))
    assert mine["hydrology-reviewer"]["user"] is True
    assert mine["hydrology-reviewer"]["tools"] == ["flood_depth_tool", "web_search"]
    assert "Report each problem" in mine["hydrology-reviewer"]["instructions"]
    assert "hydrology-reviewer" not in subagents.definitions_for(user(BOB))
    skills = SkillRegistry.discover(user_skills.installed_roots(user(ALICE)))
    assert "flood-basics" in skills._skills
    assert user_skills.installed_roots(user(BOB)) == []
    user_skills.set_on(user(ALICE), rec["id"], False)
    assert "hydrology-reviewer" not in subagents.definitions_for(user(ALICE))
    assert "flood-basics" not in SkillRegistry.discover(user_skills.installed_roots(user(ALICE)))._skills


def test_a_plugin_with_no_bundle_adds_no_skill_root():
    user_skills.create(user(ALICE), package(agents=None, skills=None))
    assert SkillRegistry.discover(user_skills.installed_roots(user(ALICE)))._skills == {}


def test_the_card_lists_the_bundle():
    rec = user_skills.create(user(ALICE), package())
    card = user_skills.view(rec, user(ALICE))
    assert [a["name"] for a in card["agents"]] == ["hydrology-reviewer"]
    assert [s["name"] for s in card["skills"]] == ["flood-basics"]


def test_definitions_alone_are_kept_and_installed_without_a_test_run():
    rec = user_skills.create(user(ALICE), package(tool=False))
    assert rec["kind"] == "plugin" and rec["tool"] == ""
    assert "hydrology-reviewer" in subagents.definitions_for(user(ALICE))
