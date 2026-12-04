""""What can you do?" lists the user's own set (stage 202, the maintainer's item 4).

Measured by the prototype server session at 5558cae, every switchable plugin off: "What can you
do?" took 8.7 s and 0 tool calls, listed the whole catalogue, and added one line saying that many
tools were off. The listing came from every ``make_*tools`` factory in the code, so it knew
nothing of what a turn binds. It now comes from what ``resolve_tools`` binds for this caller, and
what they switched off or have not installed is named apart."""
from __future__ import annotations

import json

import pytest

from agent_runtime import identity, plugin_prefs as pp, plugins
from agent_runtime import capabilities as cap

ALICE = identity.User(id="http://cilogon.org/serverE/users/137206", role=4)


@pytest.fixture(autouse=True)
def alice(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))
    monkeypatch.setenv("AGENT_MODE", "token")
    getattr(cap, "_SURFACE", {}).clear()
    token = identity.set_user(ALICE)
    yield
    identity.reset_user(token)
    getattr(cap, "_SURFACE", {}).clear()


def _map():
    return json.loads(cap.make_capability_tools(include_mcp_tools=False)[0].invoke({}))


def test_with_everything_off_the_list_is_empty_and_says_what_is_off():
    assert _map()["total_tools"] > 40
    for pid in pp.switchable():
        pp.set_on(ALICE, pid, False)
    out = _map()
    assert out["total_tools"] == 0 and out["areas"] == []
    off = out["switched_off_for_you"]["plugins"]
    assert {"terrain", "geocode", "skills"} <= set(off)
    inv = cap.collect_capability_inventory(include_mcp_tools=False)
    assert inv["tools"] == [] and inv["skills"] == []
    assert "Switched off by you" in cap._mechanical_summary(inv)


def test_a_switched_off_plugin_s_lister_is_not_handed_to_the_capability_agent(monkeypatch):
    import agent_runtime.executor_factory as ef

    seen = {}
    monkeypatch.setattr(ef, "build_default_llm", lambda: object())
    monkeypatch.setattr(ef, "build_agent_executor",
                        lambda **kw: seen.update(tools=[t.name for t in kw["preloaded_tools"]]) or object())
    monkeypatch.setattr(ef, "invoke_agent_with_payload_fallback", lambda *a, **k: {"messages": []})
    cap.describe_capabilities(query="which embedding models can you use?", include_mcp_tools=False)
    assert "list_embedding_models" in seen["tools"]
    pp.set_on(ALICE, "rs_embed", False)
    cap.describe_capabilities(query="which embedding models can you use?", include_mcp_tools=False)
    assert "list_embedding_models" not in seen["tools"]


def test_a_market_tool_not_installed_is_named_apart(monkeypatch):
    from agent_runtime.plugins.packages import look_at_image

    monkeypatch.setattr(look_at_image, "lumen_offered", lambda: True)
    monkeypatch.setattr(pp, "not_installed_for_turn", lambda: frozenset({"look_at_image"}))
    out = _map()
    assert "look_at_image" in out["not_installed_for_you"]["plugins"]
    assert "look_at_image" not in {n for a in out["areas"] for n in a["tool_names"]}


def test_a_plugin_the_deployment_leaves_out_is_not_listed(monkeypatch):
    monkeypatch.setenv("AGENT_PLUGINS_DISABLED", "terrain")
    plugins.reset_registry()
    try:
        names = {n for a in _map()["areas"] for n in a["tool_names"]}
    finally:
        monkeypatch.delenv("AGENT_PLUGINS_DISABLED")
        plugins.reset_registry()
    assert "dem_for_region" not in names and "admin_boundary" in names


def test_the_tools_turns_bind_are_listed_and_the_ones_they_never_bind_are_not():
    """The factory scan missed fifteen tools turns bind (the notebook, create mode, workspace
    files) and listed two no turn binds (the audit and rerank helpers)."""
    names = {n for a in _map()["areas"] for n in a["tool_names"]}
    assert {"read_workspace_file", "plugin_draft_start"} <= names
    assert not names & {"audit_answer_grounding", "rerank_evidence"}
