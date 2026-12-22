"""Shareable subagent definitions (architecture stage 130).

Under test: an AGENT.md is checked (name, description, instructions, tools, max_steps; tools this
agent lacks are a warning; a built-in's name is refused); the store keeps it as kind ``agent`` and
shares and installs it like a skill; the turn's user gets their installed definitions beside the
built-in one, and nobody else does; a definition only narrows (its tools within the parent's, never
the forbidden ones, its step cap never above the deployment's) and the host's report rule follows
its instructions; a child runs on a user's definition; create mode can write one.
"""
from __future__ import annotations

import json

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

from agent_runtime import create_mode, identity, plugins, subagents, turn_log, user_skills
from rag_pipeline.tests.moderation import listed

ALICE = identity.User(id="http://cilogon.org/serverE/users/137206", role=4)
BOB = identity.User(id="http://cilogon.org/serverE/users/999999", role=4)

AGENT_MD = """---
name: hydrology-reviewer
description: Reviews a flood or drainage analysis for method errors. Use after a terrain result.
tools: agent_kb_search, get_kb_block, ask_user, spawn_subagent, Bash
max_steps: 5
---

You review hydrology analyses. Check the DEM's resolution, the flow routing, and units.
Report each problem with the evidence for it.
"""


class ToolAwareFake(GenericFakeChatModel):
    model_name: str = "deepseek-v4-flash"

    def bind_tools(self, tools, **kwargs):  # noqa: ANN001, ANN003
        return self


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))
    monkeypatch.setenv("AGENT_CODE_EXEC_WORK_ROOT", str(tmp_path / "work"))
    (tmp_path / "work").mkdir()
    monkeypatch.setenv(subagents.ENV, "1")


def files(text=AGENT_MD):
    return user_skills.files_from_agent_md(text)


def errors(text):
    return [i["message"] for i in user_skills.check(files(text))["issues"] if i["level"] == "error"]


def test_the_checks():
    found = user_skills.check(files())
    assert found["ok"] and found["kind"] == "agent" and found["name"] == "hydrology-reviewer"
    assert found["agent"]["max_steps"] == 5 and "ask_user" in found["agent"]["tools"]
    warnings = [i["message"] for i in found["issues"] if i["level"] == "warning"]
    assert any("does not have" in w and "Bash" in w for w in warnings)
    assert any("no description" in m for m in errors(AGENT_MD.replace("description: Reviews", "x: Reviews")))
    assert any("no instructions" in m for m in errors(AGENT_MD.split("---\n\n")[0] + "---\n"))
    assert any("max_steps" in m for m in errors(AGENT_MD.replace("max_steps: 5", "max_steps: 500")))
    assert any("ships" in m for m in errors(AGENT_MD.replace("hydrology-reviewer", "reader")))
    assert any("one AGENT.md" in m for m in
               [i["message"] for i in user_skills.check({**files(), "extra.py": b"x"})["issues"]])
    no_tools = user_skills.check(files(AGENT_MD.replace("tools: agent_kb_search, get_kb_block, ask_user, spawn_subagent, Bash\n", "")))
    assert no_tools["ok"] and no_tools["agent"]["tools"] is None


def test_the_store_keeps_shares_and_installs_it():
    rec = user_skills.create(ALICE, files())
    assert rec["kind"] == "agent" and rec["agent"] == {
        "tools": ["agent_kb_search", "get_kb_block", "ask_user", "spawn_subagent", "Bash"], "max_steps": 5}
    full = user_skills.view(rec, ALICE, full=True)
    assert full["skillMd"].startswith("---\nname: hydrology-reviewer") and full["agent"]["max_steps"] == 5
    assert [d["name"] for d in user_skills.installed_agents(ALICE)] == ["hydrology-reviewer"]
    assert user_skills.installed_agents(BOB) == []
    listed(ALICE, rec["id"])
    user_skills.install(BOB, rec["id"])
    theirs = user_skills.installed_agents(BOB)
    assert theirs[0]["instructions"].startswith("You review hydrology analyses")
    assert user_skills.installed_roots(ALICE) is not None      # an agent directory holds no SKILL.md


def as_user(user):
    return identity.set_user(user)


def ctx():
    return plugins.TurnContext(peer="analyze", thread_id="conv-1", unified=True)


def test_the_turn_offers_the_users_definitions_and_only_narrows():
    user_skills.create(ALICE, files())
    token = as_user(ALICE)
    try:
        known = subagents.definitions_for()
        assert list(known) == ["reader", "hydrology-reviewer"] and known["hydrology-reviewer"]["user"]
        tool = subagents.make_subagent_tools(ctx())[0]
        assert "hydrology-reviewer: Reviews a flood" in tool.description and "installed by the user" in tool.description
        child = {t.name for t in subagents.child_tools(ctx(), known["hydrology-reviewer"])}
        assert child == {"agent_kb_search", "get_kb_block"}, "within the parent's, never the forbidden ones"
        everything = {t.name for t in subagents.child_tools(ctx(), {"tools": None})}
        assert everything and not everything & subagents.NEVER
    finally:
        identity.reset_user(token)
    token = as_user(BOB)
    try:
        assert list(subagents.definitions_for()) == ["reader"]
    finally:
        identity.reset_user(token)


def test_a_child_runs_on_a_users_definition_within_the_step_cap(monkeypatch):
    from agent_runtime import code_loop

    user_skills.create(ALICE, files())
    seen = {}
    real = code_loop.open_session

    def spy(**kw):
        seen.update(kw)
        seen["session"] = real(**kw)
        return seen["session"]

    monkeypatch.setattr(code_loop, "open_session", spy)
    monkeypatch.setenv(subagents.STEPS_ENV, "3")          # the deployment allows 3; the definition asks 5
    parent = ctx()
    parent.handles["llm"] = ToolAwareFake(messages=iter([AIMessage(content="Report: the DEM is 30 m; fine.")]))
    token = as_user(ALICE)
    try:
        with turn_log.bind(turn_log.new_log(), "analyze", "Task: q"):
            out = subagents.run_child(parent, "hydrology-reviewer", "Review the slope run.")
    finally:
        identity.reset_user(token)
    assert out["ok"] and out["report"].startswith("Report: the DEM")
    assert seen["step_limit"] == 3
    prompt = seen["system_prompt_override"]
    assert prompt.startswith("You review hydrology analyses") and prompt.rstrip().endswith("say so in the report and stop.")
    assert {t.name for t in seen["tools"]} == {"agent_kb_search", "get_kb_block"}
    # What the session really bound, not what it was handed: the peers' preparation adds the skill
    # tools to any list, and a child given four tools ran live with six.
    assert {t.name for t in seen["session"].tools} == {"agent_kb_search", "get_kb_block"}


def test_create_mode_can_write_one():
    t = {x.name: x for x in create_mode.make_create_tools("conv::codeexec", "thread")}
    call = lambda name, **kw: json.loads(t[name].invoke(kw))  # noqa: E731
    assert call("plugin_draft_write", path="AGENT.md", content=AGENT_MD)["ok"]
    tested = call("plugin_draft_test")
    assert tested["ok"] and tested["kind"] == "subagent" and "no code" in tested["note"]
    token = as_user(ALICE)
    try:
        done = call("plugin_draft_submit")
        again = call("plugin_draft_submit")
    finally:
        identity.reset_user(token)
    assert done["ok"] and again["unchanged"]
    rec = user_skills.get(ALICE, done["submitted"])
    assert rec["kind"] == "agent" and rec["draft"] is True
    assert user_skills.installed_agents(ALICE) == [], "a draft is not in use until its owner installs it"
    assert user_skills.view(rec, ALICE)["draft"] is True


def test_a_built_in_definition_names_only_tools_that_exist(monkeypatch):
    """The built-in reader listed "read_conversation_file" and "inspect_file" for nine stages; no
    plugin binds either, so it could list a conversation's files and not read one. A user's
    definition gets a warning for such a name; a built-in one must not have any."""
    monkeypatch.setenv("AGENT_EXTRACTION", "1")
    from agent_runtime.plugins import catalog

    catalog.clear_cache()
    try:
        known = user_skills._known_tool_names()
        for name, definition in subagents.DEFINITIONS.items():
            missing = [t for t in definition["tools"] if t not in known]
            assert not missing, f"{name} names tools that do not exist: {missing}"
    finally:
        catalog.clear_cache()
    with_file = plugins.TurnContext(peer="analyze", thread_id="conv-1", unified=True, input_file_ids=["f1"])
    child = {t.name for t in subagents.child_tools(with_file, subagents.DEFINITIONS["reader"])}
    assert "read_text_file" in child
