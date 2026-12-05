"""Trusted local plugins: route 3 (architecture stage 233; plugin-system-plan.md, "Four ways a plugin
can take part in the loop": "Anything, the loop included, as in dsh. The agent's process, from a
directory the operator names, in local mode only (refused elsewhere, as AGENT_CODE_EXEC_NETWORK
is). The machine's owner, for themselves").

Under test:
- ``AGENT_LOCAL_PLUGINS`` names one or more directories of plugin packages in the built-ins' own
  layout (``<id>/__init__.py`` defining ``PLUGIN``); in local mode each loads beside the built-ins,
  binds its tools and can use any attach point;
- in any other mode the variable stops the boot with the reason, so a deployment cannot run a
  machine owner's code by inheriting a variable;
- a directory that is not there, or a package that breaks a built-in package's rule, stops the
  boot naming it; a local plugin cannot take a built-in's id;
- the catalog (``GET /agent/plugins``) says which plugins are local and where they came from;
- unset, nothing changes.
"""
from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

from agent_runtime.plugins import catalog, host, local
from agent_runtime.plugins.manifest import PluginError

HELLO = textwrap.dedent('''
    from langchain_core.tools import tool

    from agent_runtime.plugins.manifest import ANALYZE, Plugin


    @tool
    def say_hello(name: str) -> str:
        """Greet someone by name."""
        return f"hello {name}"


    def _check(turn, ctx):
        return None


    PLUGIN = Plugin(id="hello_local", peers=ANALYZE, order=900, tools=lambda ctx: [say_hello],
                    about="greets people; a machine owner's own plugin",
                    turn_end_check=_check)
''')


def write(root: Path, name: str, source: str) -> Path:
    (root / name).mkdir(parents=True)
    (root / name / "__init__.py").write_text(source, encoding="utf-8")
    return root


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.delenv("AGENT_LOCAL_PLUGINS", raising=False)
    monkeypatch.delenv("AGENT_PROFILE", raising=False)
    monkeypatch.delenv("AGENT_PLUGINS_DISABLED", raising=False)
    host.reset_registry()
    yield
    host.reset_registry()


def test_in_local_mode_a_named_directory_s_plugins_load_and_bind(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_MODE", "local")
    monkeypatch.setenv("AGENT_LOCAL_PLUGINS", str(write(tmp_path / "mine", "hello_local", HELLO)))
    reg = host.registry()
    plugin = reg.get("hello_local")
    assert plugin.turn_end_check is not None
    assert [t.name for t in plugin.tools(None)] == ["say_hello"]
    assert reg.local == {"hello_local": str(tmp_path / "mine")}


def test_several_directories_are_separated_like_a_path(tmp_path, monkeypatch):
    import os

    monkeypatch.setenv("AGENT_MODE", "local")
    a = write(tmp_path / "a", "hello_local", HELLO)
    b = write(tmp_path / "b", "other_local", HELLO.replace('"hello_local"', '"other_local"'))
    monkeypatch.setenv("AGENT_LOCAL_PLUGINS", f"{a}{os.pathsep}{b}")
    assert set(host.registry().local) == {"hello_local", "other_local"}


@pytest.mark.parametrize("mode", ["dev", "token", "demo"])
def test_outside_local_mode_the_variable_stops_the_boot(tmp_path, monkeypatch, mode):
    monkeypatch.setenv("AGENT_MODE", mode)
    monkeypatch.setenv("AGENT_LOCAL_PLUGINS", str(write(tmp_path / "mine", "hello_local", HELLO)))
    with pytest.raises(PluginError) as err:
        host.registry()
    assert "local mode only" in str(err.value) and mode in str(err.value)


def test_a_missing_directory_stops_the_boot(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_MODE", "local")
    monkeypatch.setenv("AGENT_LOCAL_PLUGINS", str(tmp_path / "nowhere"))
    with pytest.raises(PluginError) as err:
        host.registry()
    assert "not a directory" in str(err.value) and "nowhere" in str(err.value)


def test_a_package_that_breaks_a_rule_stops_the_boot_with_its_name(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_MODE", "local")
    monkeypatch.setenv("AGENT_LOCAL_PLUGINS", str(write(tmp_path / "mine", "wrong_name", HELLO)))
    with pytest.raises(PluginError) as err:
        host.registry()
    assert "wrong_name" in str(err.value) and "hello_local" in str(err.value)


def test_a_local_plugin_cannot_take_a_built_in_s_id(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_MODE", "local")
    source = HELLO.replace('"hello_local"', '"map"')
    monkeypatch.setenv("AGENT_LOCAL_PLUGINS", str(write(tmp_path / "mine", "map", source)))
    with pytest.raises(PluginError) as err:
        host.registry()
    assert "map" in str(err.value)


def test_the_catalog_says_which_plugins_are_local(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_MODE", "local")
    monkeypatch.setenv("AGENT_LOCAL_PLUGINS", str(write(tmp_path / "mine", "hello_local", HELLO)))
    rows = {r["id"]: r for r in catalog.describe(fresh=True)["plugins"]}
    assert rows["hello_local"]["origin"] == {"local": str(tmp_path / "mine")}
    assert "origin" not in rows["map"]


def test_unset_nothing_changes(monkeypatch):
    monkeypatch.setenv("AGENT_MODE", "token")
    reg = host.registry()
    assert reg.local == {} and local.discover_local() == ([], {})


def test_the_boot_banner_names_the_directories(tmp_path, monkeypatch):
    from agent_runtime.deployment_mode import local_mode_report

    monkeypatch.setenv("AGENT_MODE", "local")
    monkeypatch.setenv("AGENT_LOCAL_PLUGINS", str(tmp_path))
    assert any("[trusted] AGENT_LOCAL_PLUGINS=" + str(tmp_path) in line for line in local_mode_report())
