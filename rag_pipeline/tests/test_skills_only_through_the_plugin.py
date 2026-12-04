"""The skill tools reach a turn only through the skills plugin (stage 198, the maintainer's item 1).

Measured by the prototype server session at 5558cae, deepseek-v4-flash, every switchable plugin
off for one process: 58 tools bound with everything on, 2 with everything off, and those two were
``list_available_skills`` and ``load_skill``. ``prepare_peer_tools``,
which every loop's tool list passes through, appended ``make_skill_tools`` to any preloaded list,
a fix from before the skills were a plugin. With the plugin on, the registry already binds them and
the append was a no-op. With it off, the append put them back, from the deployment's roots only:
without the user's installed skills, and without the workspace the plugin stages a skill into."""
from __future__ import annotations

import pytest
from langchain_core.tools import tool

from agent_runtime import code_loop, identity, plugin_prefs as pp, plugins
from agent_runtime.executor_factory import prepare_peer_tools

ALICE = identity.User(id="http://cilogon.org/serverE/users/137206", role=4)
SKILL_TOOLS = {"list_available_skills", "load_skill"}


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))


class _Fake:
    def bind_tools(self, tools, **kw):
        return self


@tool
def preloaded(x: str) -> str:
    """A preloaded tool."""
    return x


def _bound(user):
    token = identity.set_user(user)
    try:
        ctx = plugins.TurnContext(peer="analyze", thread_id="t", code_exec=True)
        tools = plugins.registry().resolve_tools(ctx)
        session = code_loop.open_session(llm=_Fake(), tools=tools, system_prompt_override="x",
                                         thread_key=None)
        return {str(t.name) for t in session.tools}
    finally:
        identity.reset_user(token)


def test_a_user_who_switched_skills_off_is_not_given_them():
    assert SKILL_TOOLS <= _bound(ALICE), "on by default, from the plugin"
    pp.set_on(ALICE, "skills", False)
    assert not SKILL_TOOLS & _bound(ALICE)
    assert SKILL_TOOLS <= _bound(None), "nobody else's turn changes"


def test_preparing_a_tool_list_adds_no_tool():
    assert [t.name for t in prepare_peer_tools([preloaded])] == ["preloaded"]
