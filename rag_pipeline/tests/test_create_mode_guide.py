"""Create mode starts from a working template, reads a guide on demand, and is told what a failure
means (architecture stage 132).

Offline: the sandbox is the fake executor ``test_create_mode`` uses, which runs the host's harness
with this Python.

Under test: both shipped templates pass the host's checks and tests as they are (a template that
did not would teach the wrong contract); ``plugin_draft_start`` copies one into the draft and never
overwrites a draft unasked; the unchanged template cannot be submitted; the guide and every topic
it names can be read, in create mode and as an ordinary skill; every failing draft result carries
``next``, derived from the failure; a repeated failure says it is a repeat; and the create-mode
prompt is smaller than the one it replaces.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_runtime import create_mode, identity, plugins, sandboxed_plugins as sp, user_skills
from agent_runtime.skills import SkillRegistry

ALICE = "http://cilogon.org/serverE/users/137206"
SESSION = "conv::codeexec"


class LocalExecutor:
    def __init__(self, tmp):
        self.tmp, self.n = tmp, 0

    def execute(self, code, **kw):
        self.n += 1
        work = Path(self.tmp) / f"run{self.n}"
        work.mkdir()
        p = subprocess.run([sys.executable, "-c", code], cwd=work, capture_output=True, text=True, timeout=60)
        return SimpleNamespace(stdout=p.stdout, stderr=p.stderr, error=None, artifacts=[])


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))
    monkeypatch.setenv("AGENT_CODE_EXEC_WORK_ROOT", str(tmp_path / "work"))
    (tmp_path / "work").mkdir()
    ex = LocalExecutor(tmp_path)
    monkeypatch.setattr(sp, "_executor", lambda: ex)
    create_mode._LAST_FAILURE.clear()


def tools():
    return {t.name: t for t in create_mode.make_create_tools(SESSION)}


def call(t, **kw):
    return json.loads(t.invoke(kw))


def write(t, path, content):
    assert call(t["plugin_draft_write"], path=path, content=content)["ok"]


# --- the templates --------------------------------------------------------------------------

def test_the_subagent_template_passes_the_hosts_checks():
    """A subagent definition is data: checked, not run (stage 130)."""
    checked = user_skills.check(create_mode.template_files("subagent"))
    assert checked["ok"] and checked["kind"] == "agent"
    assert not [i for i in checked["issues"] if i["level"] == "error"]


def test_start_can_begin_a_subagent_and_its_check_carries_next():
    t = tools()
    out = call(t["plugin_draft_start"], template="subagent")
    assert out["ok"] and out["draft_files"] == ["AGENT.md"] and "max_steps" in out["guide"]
    tested = call(t["plugin_draft_test"])
    assert tested["ok"] and tested["kind"] == "subagent" and "plugin_draft_submit" in tested["next"]
    write(t, "AGENT.md", "---\nname: Bad Name\ndescription: d\n---\n\nx\n")
    broken = call(t["plugin_draft_test"])
    assert broken["ok"] is False and 'plugin_guide("subagents")' in broken["next"]
    limits = create_mode.guide_text("subagents")
    assert f"Up to {user_skills.MAX_AGENT_TOOLS} tool names" in limits
    assert f"at most {user_skills.MAX_AGENT_INSTRUCTIONS} characters" in limits


def test_the_skill_template_passes_the_hosts_checks_with_no_issue():
    """A skill saved from a conversation is a procedure: checked, not run (stage 250)."""
    checked = user_skills.check(create_mode.template_files("skill"))
    assert checked["ok"] and checked["kind"] == "skill" and not checked["issues"], checked["issues"]


def test_a_skill_draft_is_started_checked_and_stored_as_a_skill():
    t = tools()
    out = call(t["plugin_draft_start"], template="skill")
    assert out["ok"] and out["draft_files"] == ["SKILL.md"]
    assert "plugin_draft_from_conversation" in out["next"] and "Write the steps that worked" in out["guide"]
    tested = call(t["plugin_draft_test"])
    assert tested["ok"] and tested["kind"] == "skill" and "plugin_draft_submit" in tested["next"]
    write(t, "SKILL.md", "---\nname: Bad Name\ndescription: d\n---\n\nx\n")
    broken = call(t["plugin_draft_test"])
    assert broken["ok"] is False and 'plugin_guide("skills")' in broken["next"]
    write(t, "SKILL.md", create_mode.template_files("skill")["SKILL.md"].decode()
          .replace("county-tract-embeddings", "tract-embeddings-for-a-county"))
    token = identity.set_user(identity.User(id=ALICE, role=4))
    try:
        stored = call(t["plugin_draft_submit"])
        assert stored["ok"] and stored["name"] == "tract-embeddings-for-a-county", stored
        [mine] = user_skills.list_for(identity.User(id=ALICE, role=4))["mine"]
        assert mine["kind"] == "skill" and mine.get("draft"), mine
    finally:
        identity.reset_user(token)


@pytest.mark.parametrize("kind", ["guard", "tool"])
def test_a_shipped_template_passes_the_hosts_checks_and_tests(kind):
    files = create_mode.template_files(kind)
    checked = sp.check(files)
    assert checked["ok"] and not checked["issues"], checked["issues"]
    report = sp.run_tests(files)
    assert report["ok"] and report["grade"] == 2, report


def test_the_tool_template_reads_its_file_where_the_host_puts_it():
    """The fault the template exists to prevent: a tool that gates on the wrong argument."""
    src = create_mode.template_files("tool")["tool.py"].decode()
    assert 'files.get("layer")' in src and "out/" in src


def test_start_copies_a_template_and_returns_the_guide():
    t = tools()
    out = call(t["plugin_draft_start"])
    assert out["ok"] and out["template"] == "tool"
    assert set(out["draft_files"]) == set(create_mode.template_files("tool"))
    assert "def run(args, files)" in out["files"]["tool.py"] and "args[param]" in out["guide"]
    assert not out["guide"].startswith("---"), "the frontmatter is not part of the guide"
    assert call(t["plugin_draft_test"])["ok"], "what start wrote is what the host tests"


def test_start_never_overwrites_a_draft_unasked():
    t = tools()
    write(t, "tool.py", "X = 1\n")
    refused = call(t["plugin_draft_start"])
    assert refused["ok"] is False and refused["draft_files"] == ["tool.py"] and "replace=true" in refused["next"]
    assert call(t["plugin_draft_read"], path="tool.py")["content"] == "X = 1\n"
    replaced = call(t["plugin_draft_start"], template="guard", replace=True)
    assert replaced["ok"] and "tests/three_points.geojson" not in replaced["draft_files"]
    assert "before_tool" in call(t["plugin_draft_read"], path="tool.py")["content"]
    assert "templates are: tool, guard, subagent, view, skill" in call(t["plugin_draft_start"], template="nope", replace=True)["error"]


def test_the_unchanged_template_is_not_submitted():
    t = tools()
    call(t["plugin_draft_start"])
    token = identity.set_user(identity.User(id=ALICE, role=4))
    try:
        refused = call(t["plugin_draft_submit"])
        assert refused["ok"] is False and "unchanged 'tool' template" in refused["error"]
        assert user_skills.list_for(identity.User(id=ALICE, role=4))["mine"] == []
        manifest = json.loads(call(t["plugin_draft_read"], path="plugin.json")["content"])
        manifest["name"], manifest["tool"]["name"] = "layer-extent", "layer_extent_summary"
        write(t, "plugin.json", json.dumps(manifest))
        assert call(t["plugin_draft_submit"])["ok"]
    finally:
        identity.reset_user(token)


# --- the guide ------------------------------------------------------------------------------

def test_the_guide_and_every_topic_it_names_can_be_read():
    t = tools()
    main = call(t["plugin_guide"])
    assert main["ok"] and set(main["topics"]) == set(create_mode.GUIDE_TOPICS)
    for topic in create_mode.GUIDE_TOPICS:
        assert f"references/{topic}.md" in main["text"], f"the guide does not point at {topic}"
        assert len(call(t["plugin_guide"], topic=topic)["text"]) > 300
    assert call(t["plugin_guide"], topic="references/tests.md")["ok"], "the path the guide prints works too"
    unknown = call(t["plugin_guide"], topic="nope")
    assert unknown["ok"] is False and "manifest" in unknown["error"]
    on_disk = {p.stem for p in (create_mode.guide_root() / "references").glob("*.md")}
    assert on_disk == set(create_mode.GUIDE_TOPICS), "a reference file no topic names is never read"


def test_the_guide_states_the_limits_the_host_enforces():
    """The guide is prose about code. These are the numbers that would go stale silently."""
    manifest, tests = create_mode.guide_text("manifest"), create_mode.guide_text("tests")
    assert f"At most {sp.MAX_PARAMS}" in manifest and ", ".join(f"`{x}`" for x in sp.PARAM_TYPES[:-1]) in manifest
    assert f"1 to {sp.MAX_TESTS} cases" in tests
    assert all(f"`{k}`" in create_mode.guide_text("sources") for k in sp.PROVENANCE_FROM)


def test_the_guide_is_also_an_ordinary_skill():
    registry = SkillRegistry.discover([create_mode.guide_root().parent])
    skill = registry.get(create_mode.GUIDE_SKILL)
    loaded = registry.load_skill(skill.name)
    assert "Create toggle" in loaded["instructions"] and loaded["instructions"] == create_mode.guide_text()
    assert "approx" in registry.load_resource(skill.name, "references/tests.md")["content"]


# --- next -----------------------------------------------------------------------------------

def test_an_empty_draft_is_pointed_at_start():
    t = tools()
    assert "plugin_draft_start" in call(t["plugin_draft_test"])["next"]
    assert "plugin_draft_start" in call(t["plugin_draft_submit"])["next"]


def test_a_shape_error_says_nothing_ran_and_which_topic():
    t = tools()
    call(t["plugin_draft_start"])
    write(t, "plugin.json", json.dumps({"name": "Bad Name", "description": "d", "tool": {
        "name": "ok_name", "description": "d", "parameters": {}}}))
    out = call(t["plugin_draft_test"])
    assert out["stage"] == "checks" and out["next"].startswith("Nothing ran")
    assert 'plugin_guide("manifest")' in out["next"]


GATED = '''
def run(args, files):
    if not args.get("never_passed"):
        return {"note": "no file"}
    return {"feature_count": 3}
'''


def test_a_missing_key_names_what_came_back_and_a_repeat_says_so():
    """The live failure of 2026-12-01: 'expected 3, got missing', five times."""
    t = tools()
    call(t["plugin_draft_start"])
    write(t, "tool.py", GATED)
    write(t, "tests.json", json.dumps([{"name": "counts", "args": {}, "files": {"layer": "tests/three_points.geojson"},
                                        "expect": {"feature_count": 3}}]))
    first = call(t["plugin_draft_test"])
    assert first["ok"] is False and "has no feature_count" in first["next"] and "it returned note" in first["next"]
    assert "files[param]" in first["next"] and "in a row" not in first["next"]
    second = call(t["plugin_draft_test"])
    assert "same failure 2 runs in a row" in second["next"] and 'plugin_guide("debugging")' in second["next"]
    write(t, "tool.py", "def run(args, files):\n    return {'feature_count': 3}\n")
    assert call(t["plugin_draft_test"])["next"].startswith("Every case passes")
    write(t, "tool.py", GATED)
    assert "in a row" not in call(t["plugin_draft_test"])["next"], "a pass in between resets the count"


@pytest.mark.parametrize("tool_py, expect, needle", [
    ("def run(a, f):\n    raise KeyError('layer')\n", {"n": 1}, "run raised KeyError"),
    ("import nonexistent_module_xyz\ndef run(a, f):\n    return {}\n", {"n": 1}, "did not import"),
    ("def run(a, f):\n    return {'error': 'layer is required'}\n", {"n": 1}, "refused this input"),
    ("def run(a, f):\n    return {'n': 0.30000000000000004}\n", {"n": 0.3}, "approx"),
    ("def run(a, f):\n    return {'n': 7}\n", {"n": 3}, "Decide which of the two is wrong"),
])
def test_next_is_derived_from_the_failure(tool_py, expect, needle):
    t = tools()
    call(t["plugin_draft_start"])
    write(t, "tool.py", tool_py)
    write(t, "tests.json", json.dumps([{"name": "c", "args": {}, "expect": expect}]))
    out = call(t["plugin_draft_test"])
    assert out["ok"] is False and needle in out["next"], out["next"]


def test_next_comes_before_the_cases():
    """A case's result can be a whole generated document; `next` is read only if it comes first."""
    t = tools()
    call(t["plugin_draft_start"])
    write(t, "tool.py", "def run(a, f):\n    return {'doc': 'x' * 3000, 'n': 7}\n")
    write(t, "tests.json", json.dumps([{"name": "c", "args": {}, "expect": {"n": 3}}]))
    raw = t["plugin_draft_test"].invoke({})
    assert list(json.loads(raw))[:4] == ["ok", "grade", "stage", "next"]
    assert raw.index('"next"') < 120 < raw.index('"cases"')
    write(t, "plugin.json", "{}")
    assert list(json.loads(t["plugin_draft_test"].invoke({})))[:3] == ["ok", "stage", "next"]


def test_a_grade_three_draft_is_told_what_it_lacks():
    t = tools()
    call(t["plugin_draft_start"])
    write(t, "tests.json", json.dumps([{"name": "runs", "args": {}}]))
    out = call(t["plugin_draft_test"])
    assert out["ok"] and out["grade"] == 3 and "none checks a value" in out["next"]


# --- the prompt -----------------------------------------------------------------------------

def test_the_create_mode_prompt_is_smaller_and_says_each_thing_once():
    """Measured on stage 130's tree: NOTE 3,912 characters and the seven tools' schemas 4,584."""
    made = create_mode.make_create_tools(SESSION)
    schemas = sum(len(t.description) + len(json.dumps(t.args_schema.model_json_schema())) for t in made)
    assert len(create_mode.NOTE) + schemas < 8496 * 0.75
    assert create_mode.PACKAGE_SPEC in create_mode.NOTE
    assert not any(create_mode.PACKAGE_SPEC in t.description for t in made), "the contract is said once"
    for name in ("plugin_draft_start", "plugin_guide", "edit_workspace_file", "`next`"):
        assert name in create_mode.NOTE


def test_the_new_tools_bind_with_the_others_and_start_is_never_answered_from_the_record():
    token = create_mode.set_on(True)
    try:
        reg = plugins.registry()
        names = [t.name for t in reg.resolve_tools(plugins.TurnContext(peer="analyze", thread_id="t", code_exec=True))]
        assert {"plugin_draft_start", "plugin_guide"} <= set(names)
        assert not reg.flags("plugin_draft_start").idempotent
    finally:
        create_mode.reset(token)
