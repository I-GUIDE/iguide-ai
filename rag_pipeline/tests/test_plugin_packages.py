"""Built-in plugins that live in a package directory (architecture stage 131).

Under test: a package's PLUGIN is discovered and binds its tool through the registry like any
manifest; the id must be the directory's name; a package with no PLUGIN, or one that fails to
import, stops with its name; underscore and dot directories are not plugins; the shipped tree
resolves exactly what builtin.py alone resolved (no package ships yet), so no peer's tools moved.
"""
from __future__ import annotations

import textwrap

import pytest

from agent_runtime import plugins
from agent_runtime.plugins import builtin, packages
from agent_runtime.plugins.host import PluginRegistry
from agent_runtime.plugins.manifest import PluginError

GOOD = '''
from langchain_core.tools import StructuredTool

from agent_runtime.plugins.manifest import ANALYZE, Plugin

from .maths import double


def _tools(ctx):
    return [StructuredTool.from_function(func=double, name="double_it", description="Double a number.")]


PLUGIN = Plugin(id="{id}", peers=ANALYZE, order=900, tools=_tools, about="doubles a number")
'''


def make(root, name, init, **files):
    pkg = root / name
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text(textwrap.dedent(init))
    for fname, text in files.items():
        (pkg / fname).write_text(textwrap.dedent(text))
    return pkg


def test_a_package_is_discovered_and_binds_like_any_manifest(tmp_path):
    make(tmp_path, "doubler", GOOD.format(id="doubler"), **{"maths.py": "def double(x: float) -> float:\n    return x * 2\n"})
    make(tmp_path, "_scratch", "raise RuntimeError('never imported')")
    (tmp_path / "notes").mkdir()                                   # no __init__.py: not a package
    found = packages.discover(tmp_path)
    assert [p.id for p in found] == ["doubler"]
    reg = PluginRegistry([*builtin.builtin_plugins(), *found])
    ctx = plugins.TurnContext(peer="analyze", thread_id="t")
    tools = {t.name: t for t in reg.resolve_tools(ctx)}
    assert tools["double_it"].invoke({"x": 21}) == 42
    assert ctx.handles["tool_owner"]["double_it"] == "doubler"


def test_the_id_is_the_directorys_name(tmp_path):
    make(tmp_path, "doubler", GOOD.format(id="geocode"), **{"maths.py": "def double(x: float) -> float:\n    return x * 2\n"})
    with pytest.raises(PluginError, match="declares the id 'geocode'"):
        packages.discover(tmp_path)


def test_a_package_without_a_manifest_or_that_cannot_import_stops_with_its_name(tmp_path):
    make(tmp_path, "empty", "X = 1\n")
    with pytest.raises(PluginError, match="'empty' defines no PLUGIN"):
        packages.discover(tmp_path)
    broken = tmp_path / "second"
    make(broken, "broken", "import a_module_that_does_not_exist\n")
    with pytest.raises(PluginError, match="'broken' failed to import: ModuleNotFoundError"):
        packages.discover(broken)


def test_two_plugins_with_one_id_are_refused(tmp_path):
    make(tmp_path, "geocode", GOOD.format(id="geocode"), **{"maths.py": "def double(x: float) -> float:\n    return x * 2\n"})
    with pytest.raises(PluginError, match="share the id 'geocode'"):
        PluginRegistry([*builtin.builtin_plugins(), *packages.discover(tmp_path)])


def test_the_shipped_tree_is_what_builtin_alone_was():
    """No package ships yet, so the process's registry is exactly builtin.py's manifests: adding
    discovery moved no peer's tools."""
    shipped = packages.discover()
    plugins.reset_registry()
    try:
        ids = [p.id for p in plugins.registry().plugins()]
    finally:
        plugins.reset_registry()
    assert sorted(ids) == sorted([p.id for p in builtin.builtin_plugins()] + [p.id for p in shipped])
    assert all((packages.ROOT / p.id / "__init__.py").is_file() for p in shipped)
