"""Skills written in the Agent Skills format load as their authors meant them.

The format (agentskills.io/specification, read 2026-11-30) is a ``SKILL.md`` with YAML front
matter: ``name`` and ``description`` required; ``license``, ``compatibility``, ``metadata`` (a map of
strings) and ``allowed-tools`` (space-separated) optional; and ``scripts/``, ``references/`` and
``assets/`` beside it. Five skills in those shapes were run through ``agent_runtime/skills.py`` on
2026-11-30, and three of them came out wrong: a folded description rejected the skill, a
``metadata`` map was flattened into top-level keys, and a space-separated ``allowed-tools`` became
one item. A binary file was listed as loadable and then failed to decode. These tests are those
five skills, and the repository's own skills, which must keep loading.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent_runtime.skills import (
    MAX_DESCRIPTION_CHARS,
    SkillError,
    SkillMetadata,
    SkillRegistry,
    parse_frontmatter,
    skill_catalog_for_prompt,
)

REPO = Path(__file__).resolve().parents[2]


def _skill(root: Path, name: str, front: str, body: str = "Body.") -> Path:
    path = root / name
    path.mkdir(parents=True)
    (path / "SKILL.md").write_text(f"---\n{front.strip()}\n---\n{body}\n", encoding="utf-8")
    return path


def _one(root: Path, name: str) -> SkillMetadata:
    registry = SkillRegistry.discover([root])
    assert registry.errors == [], registry.errors
    return registry.get(name)


def test_a_folded_description_loads_as_one_line_of_text(tmp_path):
    _skill(tmp_path, "folded", """
name: folded
description: >
  Analyses flood exposure for a county. Use when the user asks
  about flood risk: depth, extent, or affected buildings.
license: Apache-2.0
""")
    skill = _one(tmp_path, "folded")
    assert skill.description == ("Analyses flood exposure for a county. Use when the user asks "
                                 "about flood risk: depth, extent, or affected buildings.")
    assert skill.license == "Apache-2.0"


def test_a_literal_block_description_keeps_its_lines(tmp_path):
    _skill(tmp_path, "literal", """
name: literal
description: |
  First line.
  Second line.
""")
    assert _one(tmp_path, "literal").description == "First line.\nSecond line."


def test_metadata_stays_a_map_and_does_not_leak_into_the_top_level(tmp_path):
    _skill(tmp_path, "nested", """
name: nested
description: Reads census tables. Use for ACS questions.
metadata:
  author: example-org
  version: "1.0"
compatibility: Requires Python 3.11 and network access
""")
    skill = _one(tmp_path, "nested")
    assert skill.metadata == {"author": "example-org", "version": "1.0"}
    assert "author" not in skill.frontmatter and "version" not in skill.frontmatter
    assert skill.compatibility == "Requires Python 3.11 and network access"
    entry = skill.catalog_entry()
    assert entry["metadata"] == {"author": "example-org", "version": "1.0"}
    assert entry["compatibility"] == "Requires Python 3.11 and network access"


def test_metadata_values_are_strings_whatever_yaml_typed_them_as(tmp_path):
    _skill(tmp_path, "typed", """
name: typed
description: A skill.
metadata:
  version: 1.0
  reviewed: true
""")
    assert _one(tmp_path, "typed").metadata == {"version": "1.0", "reviewed": "True"}


@pytest.mark.parametrize("value,expected", [
    ("Bash(python:*) Read Write", ("Bash(python:*)", "Read", "Write")),
    ("keyword_search, semantic_search", ("keyword_search", "semantic_search")),
    ("Bash(git add:*) Read", ("Bash(git add:*)", "Read")),
    ("[]", ()),
])
def test_allowed_tools_split_on_spaces_and_commas_but_not_inside_a_pattern(tmp_path, value, expected):
    _skill(tmp_path, "tools", f"name: tools\ndescription: A skill.\nallowed-tools: {value}")
    assert _one(tmp_path, "tools").allowed_tools == expected


def test_a_description_with_an_unquoted_colon_still_loads(tmp_path):
    """Not valid YAML ("mapping values are not allowed here"), and earlier skills relied on it,
    so the line parser takes over."""
    _skill(tmp_path, "colon", "name: colon\ndescription: Converts shapefiles: one step at a time")
    assert _one(tmp_path, "colon").description == "Converts shapefiles: one step at a time"


def test_a_binary_file_is_listed_as_not_loadable_and_refused_with_a_reason(tmp_path):
    path = _skill(tmp_path, "assets", "name: assets\ndescription: Has a binary asset.")
    (path / "assets").mkdir()
    (path / "assets" / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\xff\x00")
    (path / "assets" / "notes.txt").write_text("plain text, ünïcode", encoding="utf-8")
    registry = SkillRegistry.discover([tmp_path])
    rows = {r["path"]: r for r in registry.list_resources(registry.get("assets"))}
    assert rows["assets/logo.png"]["loadable"] is False and rows["assets/logo.png"]["binary"] is True
    assert rows["assets/notes.txt"]["loadable"] is True and "binary" not in rows["assets/notes.txt"]
    with pytest.raises(SkillError, match="binary file"):
        registry.load_resource("assets", "assets/logo.png")
    payload = json.loads(registry.load_skill_json("assets", "assets/logo.png"))
    assert payload["status"] == "error" and "binary file" in payload["error"]
    assert registry.load_resource("assets", "assets/notes.txt")["content"] == "plain text, ünïcode"


def test_a_script_reads_as_text(tmp_path):
    path = _skill(tmp_path, "scripted", "name: scripted\ndescription: Runs a script.")
    (path / "scripts").mkdir()
    (path / "scripts" / "convert.py").write_text('print("hi")\n', encoding="utf-8")
    registry = SkillRegistry.discover([tmp_path])
    assert registry.load_resource("scripted", "scripts/convert.py")["content"] == 'print("hi")\n'


def test_the_catalog_names_the_skills_it_has_no_room_to_describe(tmp_path):
    for i in range(40):
        _skill(tmp_path, f"skill-{i:02d}", f"name: skill-{i:02d}\ndescription: {'word ' * 30}")
    catalog = skill_catalog_for_prompt(SkillRegistry.discover([tmp_path]), max_chars=3000)
    assert len(catalog) <= 3000
    lines = catalog.splitlines()
    described = [line for line in lines if line.startswith("- skill-")]
    assert described and all(line.endswith("word") for line in described), "no entry is cut"
    last = lines[-1]
    assert f"{40 - len(described)} more skill(s)" in last and "list_available_skills" in last
    assert f"skill-{len(described):02d}" in last, "the first skill left out is named"


def test_a_catalog_that_fits_lists_everything_and_no_note(tmp_path):
    for i in range(3):
        _skill(tmp_path, f"small-{i}", f"name: small-{i}\ndescription: Short.")
    catalog = skill_catalog_for_prompt(SkillRegistry.discover([tmp_path]))
    assert catalog.count("\n") == 2 and "more skill" not in catalog


def test_a_description_longer_than_the_format_allows_is_cut_in_the_catalog_only(tmp_path):
    long = "x" * (MAX_DESCRIPTION_CHARS + 200)
    _skill(tmp_path, "long", f"name: long\ndescription: {long}")
    registry = SkillRegistry.discover([tmp_path])
    assert registry.get("long").description == long
    line = skill_catalog_for_prompt(registry, max_chars=10_000)
    assert len(line) < len(long) and line.endswith("…")


def test_parse_frontmatter_returns_the_body_after_yaml(tmp_path):
    text = "---\nname: a\ndescription: >\n  b\n  c\n---\n\n# Body\n"
    front, body = parse_frontmatter(text, skill_file=tmp_path / "SKILL.md")
    assert front["description"].strip() == "b c" and body == "# Body"


def test_front_matter_that_is_not_a_mapping_is_still_an_error(tmp_path):
    text = "---\n- just\n- a list\n---\nBody\n"
    with pytest.raises(SkillError):
        parse_frontmatter(text, skill_file=tmp_path / "SKILL.md")


def test_the_repositorys_own_skills_still_load_unchanged():
    registry = SkillRegistry.discover([REPO / "skills", REPO / ".agents" / "skills"])
    assert registry.errors == []
    names = {s.name for s in registry.list()}
    assert {"example-skill", "chicago-crime-analysis",
            "ai-agent-for-chicago-crime-analysis"} <= names
    assert registry.get("example-skill").allowed_tools == ("keyword_search", "semantic_search")
    assert registry.get("ai-agent-for-chicago-crime-analysis").allowed_tools == ()


# --- a loaded skill's files reach the code sandbox (plan, Skills: staging) ---------------------

from agent_runtime.skills import make_skill_tools, stage_skill_files  # noqa: E402


@pytest.fixture
def work_root(tmp_path, monkeypatch):
    root = tmp_path / "work"
    root.mkdir()
    monkeypatch.setenv("AGENT_CODE_EXEC_WORK_ROOT", str(root))
    return root


def _scripted_skill(root: Path) -> Path:
    path = _skill(root / "skills", "flood-depth", "name: flood-depth\ndescription: Runs a script.")
    (path / "scripts").mkdir()
    (path / "scripts" / "depth.py").write_text("print(42)\n", encoding="utf-8")
    (path / "assets").mkdir()
    (path / "assets" / "table.bin").write_bytes(b"\x00\x01\x02")
    (path / ".secret").write_text("hidden", encoding="utf-8")
    return path


def test_staging_copies_the_skill_into_the_workspace_the_next_run_carries_in(tmp_path, work_root):
    from agent_runtime.code_execution import session_workspace_dir

    _scripted_skill(tmp_path)
    skill = SkillRegistry.discover([tmp_path / "skills"]).get("flood-depth")
    result = stage_skill_files(skill, "thread-1::codeexec")
    assert result["staged"] is True and result["path"] == "/work/skills/flood-depth"
    staged = session_workspace_dir("thread-1::codeexec") / "skills" / "flood-depth"
    assert (staged / "scripts" / "depth.py").read_text() == "print(42)\n"
    assert (staged / "assets" / "table.bin").read_bytes() == b"\x00\x01\x02"
    assert (staged / "SKILL.md").is_file()
    assert not (staged / ".secret").exists(), "hidden files stay out, as load_resource keeps them"
    assert result["files"] == 3


def test_a_reload_replaces_the_previous_copy(tmp_path, work_root):
    from agent_runtime.code_execution import session_workspace_dir

    path = _scripted_skill(tmp_path)
    skill = SkillRegistry.discover([tmp_path / "skills"]).get("flood-depth")
    stage_skill_files(skill, "t::codeexec")
    (path / "scripts" / "depth.py").unlink()
    (path / "scripts" / "depth2.py").write_text("print(43)\n", encoding="utf-8")
    stage_skill_files(skill, "t::codeexec")
    staged = session_workspace_dir("t::codeexec") / "skills" / "flood-depth" / "scripts"
    assert sorted(p.name for p in staged.iterdir()) == ["depth2.py"]


def test_a_symlink_out_of_the_skill_is_not_staged(tmp_path, work_root):
    path = _scripted_skill(tmp_path)
    outside = tmp_path / "outside.txt"
    outside.write_text("not the skill's", encoding="utf-8")
    (path / "assets" / "link.txt").symlink_to(outside)
    skill = SkillRegistry.discover([tmp_path / "skills"]).get("flood-depth")
    result = stage_skill_files(skill, "t::codeexec")
    assert {"path": "assets/link.txt", "reason": "points outside the skill's directory"} in result["skipped"]


def test_staging_respects_the_byte_cap(tmp_path, work_root, monkeypatch):
    path = _scripted_skill(tmp_path)
    (path / "assets" / "big.bin").write_bytes(b"\x00" * (2 * 1024 * 1024))
    monkeypatch.setenv("AGENT_SKILL_STAGE_MAX_MB", "1")
    skill = SkillRegistry.discover([tmp_path / "skills"]).get("flood-depth")
    result = stage_skill_files(skill, "t::codeexec")
    assert any(r["path"] == "assets/big.bin" for r in result["skipped"])


def test_no_session_stages_nothing(tmp_path, work_root):
    _scripted_skill(tmp_path)
    skill = SkillRegistry.discover([tmp_path / "skills"]).get("flood-depth")
    assert stage_skill_files(skill, None)["staged"] is False


def test_load_skill_tells_the_model_where_the_files_are(tmp_path, work_root):
    _scripted_skill(tmp_path)
    tools = {t.name: t for t in make_skill_tools(skill_roots=[tmp_path / "skills"],
                                                  workspace_session="t2::codeexec")}
    payload = json.loads(tools["load_skill"].invoke({"skill_name": "flood-depth"}))
    assert payload["status"] == "ok"
    where = payload["files_in_sandbox"]
    assert where["path"] == "/work/skills/flood-depth" and "skills/flood-depth/" in where["note"]

    bare = {t.name: t for t in make_skill_tools(skill_roots=[tmp_path / "skills"])}
    assert "files_in_sandbox" not in json.loads(bare["load_skill"].invoke({"skill_name": "flood-depth"}))


def test_the_skills_plugin_stages_into_the_execute_code_workspace(monkeypatch):
    """Same role string as execute_code's workspace ("codeexec"), and nothing while code
    execution is off."""
    from agent_runtime import plugins, skills as skills_module

    seen = {}

    def fake(**kwargs):
        seen.update(kwargs)
        return []

    monkeypatch.setattr(skills_module, "make_skill_tools", fake)
    plugin = plugins.registry().get("skills")
    plugin.tools(plugins.TurnContext(peer="analyze", thread_id="conv-9", code_exec=True))
    from agent_runtime.executor_factory import child_thread_id

    assert seen["workspace_session"] == child_thread_id("conv-9", "codeexec")
    plugin.tools(plugins.TurnContext(peer="analyze", thread_id="conv-9", code_exec=False))
    assert seen["workspace_session"] is None
