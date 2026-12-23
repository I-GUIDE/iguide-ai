""""What can you do?" lists the user's own set (stage 202, the maintainer's item 4).

Measured by the prototype server session at 5558cae, every switchable plugin off: "What can you
do?" took 8.7 s and 0 tool calls, listed the whole catalogue, and added one line saying that many
tools were off. The listing came from every ``make_*tools`` factory in the code, so it knew
nothing of what a turn binds. It now comes from what ``resolve_tools`` binds for this caller, and
what they switched off or have not installed is named apart."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from agent_runtime import client_profile, identity, plugin_prefs as pp, plugins
from agent_runtime import capabilities as cap
from agent_runtime.plugins import catalog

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


def _names():
    return {n for a in _map()["areas"] for n in a["tool_names"]}


@pytest.fixture()
def chat_only():
    token = client_profile.set_chat_only(True)
    yield
    client_profile.reset_chat_only(token)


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


def _bound(**handles):
    """What the model gets on the turns of this caller, with no file and with one."""
    from agent_runtime.executor_factory import prepare_peer_tools

    names = set()
    for files in ([], ["file_000000000000"]):
        turn = plugins.TurnContext(peer="analyze", thread_id="t", input_file_ids=files, unified=True, handles=handles)
        names |= {t.name for t in prepare_peer_tools(plugins.registry().resolve_tools(turn))}
    return names


def test_the_list_is_what_the_callers_turns_bind():
    """The single loop has no supervisor to ask for another peer, and the list said it had. What the page
    adds to a turn is listed as well: the map's layers, and the Create toggle's tools."""
    listed = _names()
    assert "request_capability" not in listed
    extra = listed - _bound(single_loop=True)
    assert "map_action" in extra and all(n == "map_action" or n.startswith("plugin_") for n in extra)
    assert _bound(single_loop=True) <= listed


def test_a_client_without_a_map_is_not_told_of_what_its_turns_do_not_have(chat_only):
    """Its turns get no map tool, no web or graph search and no Create toggle. "What can you do?" listed
    all of them (stage 369)."""
    listed = _names()
    assert listed == _bound(single_loop=True)
    assert "admin_boundary" in listed
    assert not listed & {"add_map_layer", "map_action", "web_search", "agent_kb_search", "plugin_draft_start"}


def test_one_clients_list_is_not_given_to_another():
    with_a_map = _names()
    token = client_profile.set_chat_only(True)
    try:
        assert _names() < with_a_map
    finally:
        client_profile.reset_chat_only(token)
    assert _names() == with_a_map


def test_the_list_is_built_once_for_an_answer_and_few_are_kept(monkeypatch):
    """One is about 3 MB of tools, and one was kept for good for everyone who had ever asked."""
    built = []
    real = catalog.turns
    monkeypatch.setattr(catalog, "turns", lambda registry: built.append(1) or real(registry))
    _map(), _map()
    assert len(built) == 1 and len(cap._SURFACE) == 1

    now = [0.0]
    monkeypatch.setattr(cap, "time", SimpleNamespace(monotonic=lambda: now[0]))
    cap._SURFACE.clear()
    for n in range(cap.MAX_SURFACES):
        cap._keep_surface(n, {})
    cap._keep_surface(0, {})
    cap._keep_surface("one more", {})
    assert list(cap._SURFACE) == [*range(2, cap.MAX_SURFACES), 0, "one more"], "the oldest went; 0 was built again"
    now[0] = cap.SURFACE_TTL_S / 2
    cap._keep_surface("late", {})
    now[0] = cap.SURFACE_TTL_S
    cap._keep_surface("last", {})
    assert list(cap._SURFACE) == ["late", "last"], "one past its time goes"


def test_a_tool_of_the_users_own_is_not_run_to_answer(monkeypatch):
    """Its name may begin with "list_" too. Its code belongs in a turn, in that conversation's folder."""
    import agent_runtime.executor_factory as ef

    kept = {name: {"tool": SimpleNamespace(name=name), "plugin": plugin, "description": ""}
            for name, plugin in (("list_embedding_models", "rs_embed"), ("list_my_wells", "user_plugins"))}
    seen = {}
    monkeypatch.setattr(cap, "_user_surface", lambda: kept)
    monkeypatch.setattr(ef, "build_default_llm", lambda: object())
    monkeypatch.setattr(ef, "build_agent_executor",
                        lambda **kw: seen.update(tools=[t.name for t in kw["preloaded_tools"]]) or object())
    monkeypatch.setattr(ef, "invoke_agent_with_payload_fallback", lambda *a, **k: {"messages": []})
    cap.describe_capabilities(query="what can you do?", include_mcp_tools=False)
    assert seen["tools"] == ["list_my_capabilities", "list_embedding_models"]


def test_the_agent_that_answers_is_held_by_the_guards(monkeypatch, tmp_path):
    """The real agent, in the graph a request runs in, with a model that calls a lister and then
    answers. A rule of the deployment refuses that call, as it does in a turn."""
    from langchain_core.messages import AIMessage
    from langchain_core.tools import tool

    from agent_runtime import rules
    from agent_runtime.orchestrator_graph import build_orchestrator_graph
    from rag_pipeline.tests.test_repeat_tool_calls import ToolAwareFake

    ran = []

    @tool
    def list_layers() -> str:
        """List the layers."""
        ran.append(1)
        return "[]"

    monkeypatch.setattr(cap, "_user_surface", lambda: {
        "list_layers": {"tool": list_layers, "plugin": "layers", "description": "List the layers."}})

    def ask():
        ran.clear()
        model = ToolAwareFake(messages=iter([
            AIMessage(content="", tool_calls=[{"name": "list_layers", "args": {}, "id": "call_1", "type": "tool_call"}]),
            AIMessage(content="I can list layers.")]))
        out = build_orchestrator_graph(llm=model, include_mcp_tools=False).invoke(
            {"query": "What can you do?", "chat_history": []})
        assert out["final_answer"] == "I can list layers."
        return len(ran)

    assert ask() == 1
    rule = tmp_path / "rules.json"
    rule.write_text(json.dumps([{"id": "no-layers", "kind": "tool", "tool": "list_layers", "then": "deny",
                                 "reason": "Not here."}]))
    monkeypatch.setenv(rules.FILE_ENV, str(rule))
    assert ask() == 0
