"""Built-in plugins that live in a directory of their own (architecture stage 131).

``builtin.py`` holds the manifests of the toolsets this repository grew up with, in one file beside
the code they wire. A NEW built-in plugin goes here instead, as a package::

    agent_runtime/plugins/packages/<id>/
        __init__.py         PLUGIN = Plugin(id="<id>", ...)   # the manifest
        ...                 its tools and anything else it needs
    rag_pipeline/tests/plugin_packages/<id>/
        test_*.py           its tests, collected by the ordinary test command

so that adding a capability is adding a directory, and a change that only adds or changes one
plugin can be recognised from its paths alone. That is the first scope admin mode is allowed
(docs/plugin-system-plan.md, "Phase 3: admin mode"): the host's gate checks the paths, it does not
take the change's word for what it is.

Rules, each enforced by ``discover`` at boot, where a bad manifest already stops the server:

- the package defines ``PLUGIN``, a ``Plugin``;
- ``PLUGIN.id`` is the directory's name, so a package cannot register under another's id;
- a package that fails to import stops the boot with its name, instead of reading as a feature
  that went missing;
- a directory whose name starts with ``_`` or ``.`` is not a plugin.

These are still BUILT-IN plugins: reviewed code that runs in the agent's process. A user's own tool
never goes here; it runs in the sandbox (``agent_runtime/sandboxed_plugins.py``).
"""
from __future__ import annotations

import importlib
import importlib.util
import sys
from pathlib import Path
from typing import List, Optional

from agent_runtime.plugins.manifest import Plugin, PluginError

ROOT = Path(__file__).resolve().parent
PACKAGE = __name__
#: Where a package's tests live, relative to the repository root.
TESTS_DIR = "rag_pipeline/tests/plugin_packages"


def package_dirs(root: Optional[Path] = None) -> List[Path]:
    base = Path(root) if root is not None else ROOT
    return sorted(p for p in base.iterdir()
                  if p.is_dir() and not p.name.startswith(("_", ".")) and (p / "__init__.py").is_file())


def _load(path: Path, root: Optional[Path]):
    if root is None:
        return importlib.import_module(f"{PACKAGE}.{path.name}")
    # A root outside this package (tests): load by location, as a package, so its own relative
    # imports work.
    name = f"_iguide_plugin_packages_{abs(hash(str(path.parent)))}.{path.name}"
    spec = importlib.util.spec_from_file_location(name, path / "__init__.py",
                                                  submodule_search_locations=[str(path)])
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(name, None)
        raise
    return module


def discover(root: Optional[Path] = None) -> List[Plugin]:
    """The plugin of every package directory, in name order. Raises ``PluginError`` naming the
    package for any rule above that it breaks."""
    found: List[Plugin] = []
    for path in package_dirs(root):
        try:
            module = _load(path, root)
        except PluginError:
            raise
        except Exception as exc:  # noqa: BLE001 - a package that cannot load must stop the boot
            raise PluginError(f"plugin package {path.name!r} failed to import: "
                              f"{type(exc).__name__}: {exc}") from exc
        plugin = getattr(module, "PLUGIN", None)
        if not isinstance(plugin, Plugin):
            raise PluginError(f"plugin package {path.name!r} defines no PLUGIN (a Plugin manifest)")
        if plugin.id != path.name:
            raise PluginError(f"plugin package {path.name!r} declares the id {plugin.id!r}; a "
                              "package's plugin id is its directory's name")
        found.append(plugin)
    return found


__all__ = ["PACKAGE", "ROOT", "TESTS_DIR", "discover", "package_dirs"]
