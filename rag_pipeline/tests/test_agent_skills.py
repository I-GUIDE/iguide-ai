from __future__ import annotations

import json

import pytest

from agent_runtime import skills as skills_module
from agent_runtime.skills import (
    SkillError,
    SkillRegistry,
    default_skill_roots,
    make_skill_tools,
    parse_frontmatter,
)
from agent_runtime.tool_policy import select_allowed_tools


def _write_skill(root, name: str, description: str = "Test workflow skill.") -> None:
    skill_dir = root / name
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        f"""---
name: {name}
description: {description}
allowed-tools: keyword_search, semantic_search
tags: [test, docs]
---

# {name}

Use this skill for test workflows.
""",
        encoding="utf-8",
    )
    (skill_dir / "references").mkdir()
    (skill_dir / "references" / "guide.md").write_text("Reference details.", encoding="utf-8")


def test_parse_frontmatter_requires_name_and_description(tmp_path):
    skill_file = tmp_path / "SKILL.md"
    text = """---
name: sample-skill
description: Useful for sample tasks.
---

# Sample
"""
    frontmatter, body = parse_frontmatter(text, skill_file=skill_file)

    assert frontmatter["name"] == "sample-skill"
    assert frontmatter["description"] == "Useful for sample tasks."
    assert body == "# Sample"


def test_parse_frontmatter_supports_block_lists(tmp_path):
    skill_file = tmp_path / "SKILL.md"
    text = """---
name: list-skill
description: Useful for list frontmatter.
allowed-tools:
  - keyword_search
  - spatial_search
tags:
  - reports
  - geospatial
---

# List Skill
"""
    frontmatter, _body = parse_frontmatter(text, skill_file=skill_file)

    assert frontmatter["allowed-tools"] == ["keyword_search", "spatial_search"]
    assert frontmatter["tags"] == ["reports", "geospatial"]


def test_skill_registry_discovers_loads_and_lists_resources(tmp_path):
    _write_skill(tmp_path, "geo-workflow", "Use for geospatial workflows.")

    registry = SkillRegistry.discover([tmp_path])

    assert [skill.name for skill in registry.list()] == ["geo-workflow"]
    loaded = registry.load_skill("geo-workflow")
    assert loaded["status"] == "ok"
    assert loaded["skill"]["description"] == "Use for geospatial workflows."
    assert "Use this skill for test workflows." in loaded["instructions"]
    assert loaded["resources"] == [
        {
            "path": "references/guide.md",
            "size_bytes": len("Reference details."),
            "loadable": True,
        }
    ]

    resource = registry.load_resource("geo-workflow", "references/guide.md")
    assert resource["content"] == "Reference details."


def test_skill_registry_rejects_path_escape(tmp_path):
    _write_skill(tmp_path, "safe-skill")
    registry = SkillRegistry.discover([tmp_path])

    with pytest.raises(SkillError):
        registry.load_resource("safe-skill", "../secret.txt")


def test_skill_registry_reports_invalid_skill_files(tmp_path):
    skill_dir = tmp_path / "bad-skill"
    skill_dir.mkdir()
    (skill_dir / "SKILL.md").write_text(
        """---
name: Bad_Skill
description: Invalid because the name is not normalized.
---

# Bad
""",
        encoding="utf-8",
    )

    registry = SkillRegistry.discover([tmp_path])

    assert registry.catalog() == []
    assert registry.errors
    assert "invalid skill name" in registry.errors[0]["error"]


def test_make_skill_tools_returns_loader_tools(tmp_path):
    _write_skill(tmp_path, "analysis-skill")

    tools = make_skill_tools(skill_roots=[tmp_path])
    tool_names = [tool.name for tool in tools]

    assert tool_names == ["list_available_skills", "load_skill"]
    load_tool = next(tool for tool in tools if tool.name == "load_skill")
    payload = json.loads(load_tool.invoke({"skill_name": "analysis-skill"}))
    assert payload["status"] == "ok"
    assert payload["skill"]["name"] == "analysis-skill"
    assert payload["already_loaded"] is False
    assert "Do not call load_skill" in payload["next_action"]


def test_load_skill_is_single_use_per_tool_instance(tmp_path):
    _write_skill(tmp_path, "analysis-skill")

    load_tool = next(tool for tool in make_skill_tools(skill_roots=[tmp_path]) if tool.name == "load_skill")

    first = json.loads(load_tool.invoke({"skill_name": "analysis-skill"}))
    second = json.loads(load_tool.invoke({"skill_name": "analysis-skill"}))

    assert first["status"] == "ok"
    assert "instructions" in first
    assert second == {
        "status": "already_loaded",
        "skill_name": "analysis-skill",
        "allowed_tools": ["keyword_search", "semantic_search"],
        "next_action": (
            "Do not call load_skill for this skill again in this request. "
            "Use the loaded instructions and call the relevant allowed tool, "
            "or produce the final answer if the required tool output is already available."
        ),
    }


def test_load_skill_treats_skill_directory_resource_as_repeat_load(tmp_path):
    _write_skill(tmp_path, "analysis-skill")
    skill_dir = tmp_path / "analysis-skill"

    load_tool = next(tool for tool in make_skill_tools(skill_roots=[tmp_path]) if tool.name == "load_skill")
    first = json.loads(load_tool.invoke({"skill_name": "analysis-skill"}))
    repeated = json.loads(
        load_tool.invoke(
            {
                "skill_name": "analysis-skill",
                "resource_path": str(skill_dir),
            }
        )
    )

    assert first["status"] == "ok"
    assert repeated["status"] == "already_loaded"
    assert repeated["skill_name"] == "analysis-skill"


def test_make_skill_tools_empty_when_no_skills(tmp_path):
    assert make_skill_tools(skill_roots=[tmp_path]) == []


def test_skill_tools_survive_intent_filtering():
    allowed = select_allowed_tools(
        "analysis_task",
        ["keyword_search", "load_skill", "list_available_skills"],
    )

    assert "load_skill" in allowed
    assert "list_available_skills" in allowed


# ------------------------------------------------------------------ the default roots
#
# Every production caller — graph_runtime, tool_policy, the supervisor, capabilities — passes
# ``skill_roots=None`` unless a request supplies ``skillPaths``, so what the agent sees is
# exactly ``DEFAULT_SKILL_ROOTS`` plus whatever ``AGENT_SKILL_PATHS`` adds. The tests above
# all pass explicit roots and never exercise that path. These do, against two roots laid out
# the way the defaults resolve inside the agent-api image, where REPO_ROOT is /app.


def _image_shaped_roots(tmp_path, monkeypatch):
    app = tmp_path / "app"
    roots = (app / "skills", app / ".agents" / "skills")
    monkeypatch.setattr(skills_module, "DEFAULT_SKILL_ROOTS", roots)
    for name in ("AGENT_SKILL_PATHS", "AGENT_SKILLS_PATHS", "AGENT_SKILLS_ENABLED"):
        monkeypatch.delenv(name, raising=False)
    return roots


def test_discovery_with_no_explicit_roots_reads_every_default_root(tmp_path, monkeypatch):
    curated, generated = _image_shaped_roots(tmp_path, monkeypatch)
    _write_skill(curated, "curated-skill")
    _write_skill(generated, "generated-skill")

    registry = SkillRegistry.discover()

    assert registry.errors == []
    found = {skill.name: skill.source_root.resolve() for skill in registry.list()}
    assert found == {"curated-skill": curated.resolve(), "generated-skill": generated.resolve()}


def test_a_missing_default_root_is_skipped_without_an_error(tmp_path, monkeypatch):
    """The behaviour that let the packaging defect hide: a root that is not there is not an
    error, so a registry that degrades to one root (or none) reports nothing. Pinned here so
    the Dockerfile test in test_deployment_contract.py is understood as the only guard."""
    curated, generated = _image_shaped_roots(tmp_path, monkeypatch)
    _write_skill(curated, "curated-skill")
    assert not generated.exists()

    registry = SkillRegistry.discover()

    assert [skill.name for skill in registry.list()] == ["curated-skill"]
    assert registry.errors == []


def test_extra_roots_from_the_environment_are_added_not_substituted(tmp_path, monkeypatch):
    """A deployment that points AGENT_SKILL_PATHS at a writable volume for generated skills
    must keep the curated roots baked into the image."""
    curated, generated = _image_shaped_roots(tmp_path, monkeypatch)
    volume = tmp_path / "agent_chat_files" / "skills"
    _write_skill(curated, "curated-skill")
    _write_skill(generated, "generated-skill")
    _write_skill(volume, "volume-skill")
    monkeypatch.setenv("AGENT_SKILL_PATHS", str(volume))

    assert default_skill_roots() == [curated, generated, volume]
    names = [skill.name for skill in SkillRegistry.discover().list()]
    assert names == ["curated-skill", "generated-skill", "volume-skill"]


# --- the Agent Skills format's reference validator (stage 247) ---------------------------------
# `skills-ref validate` (agentskills, Apache-2.0) accepts exactly these front matter fields, wants
# the name to match its directory, and parses with strictyaml, which refuses flow style (`[]`,
# `{a: b}`). Mirrored here so the suite needs no new dependency; stage 247 records the real run.
from pathlib import Path as _Path

from agent_runtime import user_skills as _user_skills

_REPO = _Path(__file__).resolve().parents[2]
_SHIPPED = sorted([*(_REPO / "skills").glob("*/SKILL.md"),
                   *(_REPO / ".agents" / "skills").glob("*/SKILL.md"),
                   *(_REPO / "examples" / "plugins").glob("*/SKILL.md")])


def _spec_problems(text: str, directory: str) -> list:
    front, _body = parse_frontmatter(text, skill_file=_Path("SKILL.md"))
    head = text.split("---", 2)[1]
    problems = [f"field {k!r} is not in the format" for k in front
                if k not in _user_skills.SPEC_FIELDS]
    if front.get("name") != directory:
        problems.append(f"name {front.get('name')!r} is not the directory {directory!r}")
    if len(str(front.get("description") or "")) > 1024:
        problems.append("description over 1024 characters")
    meta = front.get("metadata")
    if meta is not None and not (isinstance(meta, dict)
                                 and all(isinstance(v, (str, int, float)) for v in meta.values())):
        problems.append("metadata is not a map of plain values")
    if any(line.rstrip().endswith(("[]", "{}")) or ": [" in line or ": {" in line
           for line in head.splitlines()):
        problems.append("flow style in the front matter (strictyaml refuses it)")
    return problems


def test_every_skill_this_repository_ships_keeps_to_the_format_s_fields():
    """Each of the three shipped skills had a top-level `tags` list, which the reference
    validator refuses, and the generated one also had `allowed-tools: []`."""
    assert len(_SHIPPED) >= 5
    for path in _SHIPPED:
        assert _spec_problems(path.read_text(encoding="utf-8"), path.parent.name) == [], path


def test_tags_kept_in_metadata_read_as_tags_and_the_catalog_line_is_unchanged():
    registry = SkillRegistry.discover([_REPO / "skills"])
    chicago = registry.get("chicago-crime-analysis")
    assert chicago.tags == ("chicago", "crime", "geospatial", "analysis")
    line = next(l for l in skills_module.skill_catalog_for_prompt(registry).splitlines()
                if l.startswith("- chicago-crime-analysis:"))
    assert line.endswith("; allowed tools: agent_kb_search, get_kb_block, execute_code; "
                         "tags: chicago, crime, geospatial, analysis")


def test_a_skill_with_top_level_tags_still_reads(tmp_path):
    _write_skill(tmp_path, "old-style")
    assert SkillRegistry.discover([tmp_path]).get("old-style").tags == ("test", "docs")


def test_the_skill_emitter_writes_what_the_validator_accepts():
    from extractors.emitters import skill_emitter

    skill = {"name": "flood-steps", "description": "Steps.", "tags": ["AI Agent", "a,b"],
             "ordered_steps": [], "methods": []}
    md = skill_emitter._render(skill)
    assert _spec_problems(md, "flood-steps") == [], md
    front, _ = parse_frontmatter(md, skill_file=_Path("SKILL.md"))
    assert front["allowed-tools"] == "agent_kb_search get_kb_block execute_code"
    assert front["metadata"] == {"tags": "AI Agent, a b"}
    bare = skill_emitter._render({**skill, "tags": []})
    assert "metadata" not in bare and _spec_problems(bare, "flood-steps") == []
