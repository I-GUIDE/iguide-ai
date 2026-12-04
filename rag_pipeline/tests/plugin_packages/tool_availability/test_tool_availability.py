"""The tool_availability plugin (stage 191): the notes about switched-off and not-installed tools
are this plugin's prompt section, not text the host appends. Leaving the plugin out leaves the
notes out; with it, the prompt is the bytes it was."""
from __future__ import annotations

import pytest

from agent_runtime import identity, plugin_prefs, plugins
from agent_runtime.plugins.packages import tool_availability as ta

ALICE = identity.User(id="http://cilogon.org/serverE/users/137206", role=4)


@pytest.fixture()
def alice(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path))
    monkeypatch.setenv("AGENT_MODE", "token")
    # look_at_image's gate is Lumen being offered; open it, as on a dev deployment.
    from agent_runtime.plugins.packages import look_at_image

    monkeypatch.setattr(look_at_image, "lumen_offered", lambda: True)
    plugins.reset_registry()
    token = identity.set_user(ALICE)
    try:
        yield
    finally:
        identity.reset_user(token)
        plugins.reset_registry()


def _ctx():
    return plugins.TurnContext(peer="analyze", thread_id="t")


def test_the_switched_off_note_is_the_plugins_section(alice):
    plugin_prefs.set_on(ALICE, "terrain", False)
    with_it = plugins.with_sections("BASE", _ctx())
    assert "switched off these built-in tools" in with_it and "terrain (" in with_it
    without = plugins.with_sections("BASE", _ctx(), exclude=("tool_availability",))
    assert "switched off" not in without, "the host must not append the note itself"


def test_the_market_note_is_the_plugins_section(alice):
    with_it = plugins.with_sections("BASE", _ctx())
    assert "Tools > Market" in with_it
    assert "Tools > Market" not in plugins.with_sections("BASE", _ctx(),
                                                         exclude=("tool_availability",))


def test_its_text_comes_last_so_the_prompt_keeps_its_bytes(alice):
    plugin_prefs.set_on(ALICE, "terrain", False)
    prompt = plugins.with_sections("BASE", _ctx())
    assert prompt.endswith(ta.switched_off_note() + ta.not_installed_note(_ctx()))
    others = [pid for pid, _ in plugins.registry().prompt_sections(_ctx())]
    assert others[-1] == "tool_availability"


def test_nothing_to_say_adds_nothing(alice):
    assert ta.switched_off_note() == ""
    plugin_prefs.set_installed(ALICE, "look_at_image", True)
    assert ta.prompt_sections(_ctx()) in (None, [ta.not_installed_note(_ctx())])


def test_the_core_keeps_no_copy_of_the_text():
    assert not hasattr(plugin_prefs, "note_for_turn")
    assert not hasattr(plugin_prefs, "market_note")
