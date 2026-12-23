"""The host's gate on a change to this repository proposed by admin mode
(docs/plugin-system-plan.md, "Phase 3: admin mode"; architecture stage 133).

Admin mode lets an agent propose a change to the agent's own code as a draft pull request. **The
grader is outside what the change can touch.** This module is that grader. Given a clone, a base
commit and the proposed commit, it decides four things from the host's side, and takes nothing the
change says about itself:

1. **Scope, from the paths.** In the first scope admin mode is allowed, a change may only add or
   change ONE plugin package (stage 131): ``agent_runtime/plugins/packages/<id>/``, that package's
   tests under ``rag_pipeline/tests/plugin_packages/<id>/``, and lines ADDED to
   ``docs/agent-architecture-changes.md``. Anything else fails the gate, by path.
2. **Protected paths.** A path under identity, deployment mode, thread scoping, the sandbox, the
   answer checks, the harness, the tests, CI, the dependency lock, the plugin host or the gateway
   is labelled with whose review it needs. In the plugin scope those paths are already outside it;
   the labels are for the reviewer, and for the later scope that allows core changes.
3. **The record of why.** A change under ``agent_runtime/`` with no added entry in
   ``docs/agent-architecture-changes.md`` fails, which is this repository's own rule (AGENTS.md).
4. **The tests, from the BASE commit.** The suite is run on the branch's code with every grading
   file restored from the base: the test directories, the harness, every ``conftest.py`` and
   pytest configuration file. A change that edits a test, deletes one, or adds a ``conftest.py``
   that skips them cannot move its own grade. The package's own new tests are run separately and
   reported; they have to pass, and they are not the grade. The suite runs in parts, beside every
   other check, each in a tree of its own (stage 356).

The branch's own code runs when the tests import it, inside the grading process (stage 184). So
the grade is pytest's junit report, not the output's last line, which an exit hook can forge;
every test the BASE commit collects has to be in that report; and before anything runs the host
reads the package's source and fails one that reaches outside itself (the test runner, exits,
another module's attributes). What this still does NOT defend against: code written to evade the
reading, or a package that behaves differently under test. Scope keeps that code to one reviewed
directory, the report says so, and a person merges. The run uses an environment with every credential-shaped
variable removed, and a deployment gives it a container with no network (stage 170).

``gate()`` returns a report; ``render()`` turns it into the text attached to the pull request.
"""
from __future__ import annotations

import fnmatch
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter
from contextlib import suppress
from contextvars import copy_context
from functools import partial
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from agent_runtime import admin_containers

logger = logging.getLogger(__name__)

PACKAGES_DIR = "agent_runtime/plugins/packages"
PACKAGE_TESTS_DIR = "rag_pipeline/tests/plugin_packages"
ARCH_DOC = "docs/agent-architecture-changes.md"
_PACKAGE_ID = re.compile(r"^[a-z][a-z0-9_]{1,40}$")

#: Whose review a path needs, whatever the scope. First match wins.
PROTECTED: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    # With the admins' GitHub accounts, which are what a change is pushed and opened with.
    ("the admin gate", ("agent_runtime/admin_*", "agent_runtime/github_link.py", "api/admin_routes.py")),
    # With who may do what (stage 365). internal_routes is where the agent takes the gateway's word for
    # who is asking.
    ("identity", ("agent_runtime/identity.py", "agent_runtime/access.py", "api/access_routes.py",
                  "gateway/signin.py", "api/internal_routes.py")),
    ("deployment mode", ("agent_runtime/deployment_mode.py", "agent_runtime/platform_endpoints.py")),
    ("thread scoping", ("agent_runtime/thread_scope.py",)),
    ("the sandbox", ("agent_runtime/code_execution.py", "agent_runtime/sandboxed_*.py", "sandbox/*",
                     "agent_runtime/tool_bridge.py",
                     "gateway/code_exec/*", "gateway/egress/*", "agent_runtime/fork_safe.py",
                     "agent_runtime/live_kernels.py", "rag_pipeline/qgis_job.py", "agent_runtime/gdal_formats.py",
                     # What holds a page nobody reviewed, in the browser: a user's view, and a try's page.
                     "map-ui-prototype/src/plugins/views/bridge.ts", "map-ui-prototype/src/tryFrame.ts")),
    ("the answer checks", ("agent_runtime/answer_checks.py", "agent_runtime/supervisor/graph.py",
                           "agent_runtime/turn_verdict.py", "agent_runtime/claim_checker.py",
                           "gateway/checks.py")),
    ("the harness", ("gis_harness/*", "dsh_proof/*")),
    ("the tests", ("rag_pipeline/tests/*", "tests/*", "conftest.py", "*/conftest.py")),
    ("CI", (".github/*",)),
    # What every coding agent on this repository reads first, admin mode's engine included.
    ("the agents' instructions", ("AGENTS.md", "CLAUDE.md")),
    # What a deployment runs and how it is kept up: the plugin profiles (stage 153), the watchdog.
    ("the deployment", ("deploy/*",)),
    ("the dependency lock", ("constraints.txt", "requirements.txt", "*/requirements*.txt",
                             "Dockerfile*", "*/Dockerfile*", "docker-compose*.yml")),
    ("the plugin host", ("agent_runtime/plugins/*.py",)),
    # With the one rule for which addresses may be reached, which two of its proxies import.
    ("the gateway", ("gateway/*", "agent_runtime/public_data_tools.py")),
)

#: Protected paths a core change may still touch (stage 213): graded like any other path, then held
#: for the owner's review, which the report and the pull request name. Every admin change is a
#: draft a person merges, so for these the difference is "waits for its owner", not "fails". The
#: other labels stay refused: what grades a change (the gate, the harness, test helpers, CI), and
#: who the caller is and what the deployment lets them do (identity, deployment mode, thread
#: scoping), where a passing suite says least about what a change would open.
HELD: Tuple[str, ...] = ("the sandbox", "the answer checks", "the agents' instructions", "the deployment",
                         "the dependency lock", "the plugin host", "the gateway")

#: What grades a change, restored from the base commit before the tests run.
GRADER_DIRS: Tuple[str, ...] = ("rag_pipeline/tests", "tests", "gis_harness")
#: Files that steer pytest or Python's start-up, wherever they are.
STEERING_NAMES: Tuple[str, ...] = ("conftest.py", "pytest.ini", "tox.ini", "setup.cfg", "pyproject.toml",
                                   "sitecustomize.py", "usercustomize.py")
DEFAULT_TARGETS: Tuple[str, ...] = ("rag_pipeline/tests", "tests")
_SECRET_NAME = re.compile(r"KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL|COOKIE", re.I)


class GateError(RuntimeError):
    pass


def _git(repo: Path, *args: str, check: bool = True) -> str:
    from agent_runtime import fork_safe

    done = fork_safe.run(["git", "-C", str(repo), *args], capture_output=True, text=True, timeout=300)
    if check and done.returncode != 0:
        raise GateError(f"git {' '.join(args[:3])} failed: {(done.stderr or done.stdout).strip()[:400]}")
    return done.stdout


# --- 1 and 2: what changed, and what that means -------------------------------------------------

def changes(repo: Path, base: str, head: str) -> List[Dict[str, str]]:
    """``[{status, path}]`` between base and head. ``head`` has to descend from ``base``: a branch
    that rewrote history cannot be compared with what it claims to build on."""
    from agent_runtime import fork_safe

    ancestor = fork_safe.run(["git", "-C", str(repo), "merge-base", "--is-ancestor", base, head],
                             capture_output=True, text=True, timeout=60)
    if ancestor.returncode != 0:
        raise GateError(f"{head[:10]} does not descend from the base commit {base[:10]}")
    out = []
    for line in _git(repo, "diff", "--name-status", "--no-renames", base, head).splitlines():
        status, _, path = line.partition("\t")
        if path:
            out.append({"status": status.strip()[:1], "path": path.strip()})
    return out


def links(repo: Path, base: str, head: str) -> List[str]:
    """The files that ``head`` makes a link or another repository (stage 352). What one leads to is not
    in the change, so nobody who reads the change has seen it."""
    return [line.partition("\t")[2] for line in _git(repo, "diff", "--raw", "--no-renames", base, head).splitlines()
            if line.split()[1] in ("120000", "160000")]


def unsettled(changed: Sequence[Dict[str, str]], before: Callable[[str], bytes], now: Callable[[str], bytes]) -> List[str]:
    """Why a change is not done with: the files that have the marks git leaves where two versions meet, and had
    none before it (stage 357). ``before`` and ``now`` read a file by its path."""
    marks = re.compile(rb"^<{7} .*?^={7}\n.*?^>{7} ", re.M | re.S)
    return [f"{r['path']}: git's marks from <<<<<<< to >>>>>>> are still in it; settle the two versions" for r in changed
            if r["status"] != "D" and marks.search(now(r["path"])) and not marks.search(before(r["path"]))]


def protected_label(path: str) -> Optional[str]:
    if path.startswith(PACKAGES_DIR + "/") and path.count("/") > PACKAGES_DIR.count("/") + 1:
        return None                      # inside a plugin package: not the plugin host
    for label, patterns in PROTECTED:
        if any(fnmatch.fnmatch(path, pat) for pat in patterns):
            return label
    return None


def held_label(path: str) -> Optional[str]:
    """The owner whose review a core change to ``path`` waits for, when the path is held rather
    than refused (stage 213); None otherwise."""
    label = protected_label(path)
    return label if label in HELD else None


def held_paths(changed: Sequence[Dict[str, str]]) -> Dict[str, List[str]]:
    """``{label: paths}`` of the held paths a change touches."""
    held: Dict[str, List[str]] = {}
    for row in changed:
        label = held_label(row["path"])
        if label:
            held.setdefault(label, []).append(row["path"])
    return {k: sorted(v) for k, v in sorted(held.items())}


def classify(changed: Sequence[Dict[str, str]]) -> Dict[str, Any]:
    """What a set of changed paths is: ``{scope, package, outside, protected, steering}``.

    ``scope`` is ``"plugin"`` only when every path belongs to ONE plugin package, its tests, or
    the architecture doc; otherwise ``"outside"`` with the paths that put it there."""
    packages, outside, protected, steering = set(), [], {}, []
    for row in changed:
        path = row["path"]
        name = path.rsplit("/", 1)[-1]
        if name in STEERING_NAMES or name.endswith(".pth"):
            steering.append(path)
        parts = path.split("/")
        in_pkg = path.startswith(PACKAGES_DIR + "/") and len(parts) > PACKAGES_DIR.count("/") + 2
        in_tests = path.startswith(PACKAGE_TESTS_DIR + "/") and len(parts) > PACKAGE_TESTS_DIR.count("/") + 2
        if in_pkg or in_tests:
            pkg = parts[(PACKAGES_DIR if in_pkg else PACKAGE_TESTS_DIR).count("/") + 1]
            if _PACKAGE_ID.match(pkg) and name not in STEERING_NAMES and not name.endswith(".pth"):
                packages.add(pkg)
                continue
        if path == ARCH_DOC:
            continue
        outside.append(path)
        label = protected_label(path)
        if label:
            protected.setdefault(label, []).append(path)
    for path in steering:                 # a steering file is protected wherever it is
        protected.setdefault("the tests", [])
        if path not in protected["the tests"]:
            protected["the tests"].append(path)
        if path not in outside:
            outside.append(path)
    scope = "plugin" if len(packages) == 1 and not outside else "outside"
    return {"scope": scope, "package": next(iter(packages)) if len(packages) == 1 else None,
            "packages": sorted(packages), "outside": sorted(outside),
            "protected": {k: sorted(v) for k, v in protected.items()}, "steering": sorted(steering)}


# --- 2b: what the package's code reaches (stage 184) --------------------------------------------
#
# The base's tests import every package (``registry()``), so a package's code runs inside the
# grading process, where it can do anything that process can: patch the core function a failing
# test calls, make pytest report a pass, or exit 0 before the failures are counted. No grader
# running in that process can rule that out. What the host can do is read the package first. A
# plugin package has no business touching the test runner, ending the process, or changing a
# module that is not its own, so any of those fails the gate by name, before anything is run.
# The list is a reading of the source, not a proof: code that evades it still meets the second
# layer (pytest's report checked against the base's collected tests) and then a person.

#: Modules a package may not import, and why.
_REACH_MODULES = {
    "pytest": "the test runner", "_pytest": "the test runner", "unittest": "the test runner (SkipTest)",
    "atexit": "exit hooks", "ctypes": "raw memory", "gc": "every live object", "builtins": "the builtins",
    "__builtin__": "the builtins", "inspect": "other code's frames", "importlib": "import machinery",
    "imp": "import machinery", "subprocess": "processes (fork_safe is the host's)",
    "multiprocessing": "processes", "signal": "signal handlers", "faulthandler": "the process's handlers",
    "code": "an interpreter", "runpy": "running other code", "marshal": "code objects",
}
#: ``module.attribute`` a package may not use.
_REACH_ATTRS = {
    "os": {"_exit", "abort", "kill", "killpg", "putenv", "unsetenv", "fork", "forkpty", "system", "popen",
           "execv", "execve", "execl", "execle", "execlp", "execvp", "execvpe", "spawnv", "spawnve",
           "posix_spawn", "posix_spawnp", "chdir"},
    "sys": {"modules", "exit", "_exit", "_getframe", "settrace", "setprofile", "argv", "stdout", "stderr",
            "stdin", "__stdout__", "__stderr__", "excepthook", "meta_path", "path_hooks",
            "path_importer_cache", "path", "displayhook", "addaudithook", "setrecursionlimit",
            "unraisablehook", "breakpointhook", "monitoring"},
}
_REACH_CALLS = {"exec", "eval", "compile", "__import__", "globals", "vars", "breakpoint", "locals"}
_REACH_DUNDERS = {"__dict__", "__globals__", "__code__", "__builtins__", "__subclasses__", "__closure__",
                  "__loader__", "__spec__", "f_back", "f_globals", "f_locals", "tb_frame", "gi_frame",
                  "cr_frame", "__self__", "__func__", "__bases__", "__mro__"}
_MUTATORS = {"append", "extend", "insert", "update", "setdefault", "pop", "popitem", "clear", "remove",
             "add", "discard", "__setitem__", "__delitem__", "sort", "reverse"}
#: Module-level functions that make a module's names computed rather than written (stage 309).
_MODULE_HOOKS = {"__getattr__", "__dir__"}
#: The module whose classes a package may use but not subclass (stage 313).
_MANIFEST_MODULE = "agent_runtime.plugins.manifest"
_COMPILED = (".so", ".pyd", ".pyc", ".pyo", ".dylib", ".dll", ".exe", ".bin", ".o", ".a")


def _root(node: Any) -> Tuple[Optional[str], List[str]]:
    """The name an attribute/subscript chain starts from and the attributes after it."""
    import ast

    attrs: List[str] = []
    while isinstance(node, (ast.Attribute, ast.Subscript, ast.Call)):
        if isinstance(node, ast.Attribute):
            attrs.append(node.attr)
            node = node.value
        elif isinstance(node, ast.Subscript):
            node = node.value
        else:
            node = node.func
    return (node.id if isinstance(node, ast.Name) else None), list(reversed(attrs))


_ENV_NAMES = {"environ", "getenv", "environb", "getenvb"}


def _env_read(node: Any, imported: Dict[str, str]) -> Optional[str]:
    """``os.getenv`` (or the like) when ``node`` reads the process environment, else None."""
    import ast

    if isinstance(node, ast.Attribute) and node.attr in _ENV_NAMES \
            and isinstance(node.value, ast.Name) and imported.get(node.value.id) == "os":
        return f"os.{node.attr}"
    if isinstance(node, ast.Name) and imported.get(node.id) in {f"os.{n}" for n in _ENV_NAMES}:
        return imported[node.id]
    return None


def _run_now(node: Any) -> Iterable[Any]:
    """The nodes of a statement that run when it runs: not the bodies of defs and lambdas inside
    it, but their decorators and defaults; a class body runs."""
    import ast

    stack = [node]
    while stack:
        cur = stack.pop()
        yield cur
        if isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            if not isinstance(cur, ast.Lambda):
                stack.extend(cur.decorator_list)
            stack.extend(d for d in cur.args.defaults + cur.args.kw_defaults if d is not None)
            continue
        stack.extend(ast.iter_child_nodes(cur))


def _import_name(path: str) -> str:
    """The dotted module a repository path imports as (a package's ``__init__`` as the package)."""
    dotted = path[:-3].replace("/", ".")
    return dotted[: -len(".__init__")] if dotted.endswith(".__init__") else dotted


def _own_imports(tree: Any, path: str, own: str) -> Dict[str, str]:
    """Local name -> dotted target, for what this file imports from its own package: a module
    (``from . import helpers``) or a function (``from .helpers import on``)."""
    import ast

    here = _import_name(path)
    base = here if path.endswith("/__init__.py") else here.rsplit(".", 1)[0]
    bound: Dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            if node.level:
                parts = base.split(".")
                root = ".".join(parts[: len(parts) - (node.level - 1)]) if node.level > 1 else base
                module = f"{root}.{node.module}" if node.module else root
            else:
                module = node.module or ""
            if module == own or module.startswith(own + "."):
                for alias in node.names:
                    bound[alias.asname or alias.name] = f"{module}.{alias.name}"
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname and (alias.name == own or alias.name.startswith(own + ".")):
                    bound[alias.asname] = alias.name
    return bound


def _callee(func: Any, own_calls: Dict[str, str], cls: Optional[str] = None) -> Optional[str]:
    """What a call names: a local callable's name (``f``, ``C``, ``C.m``, and ``self.m`` inside
    class ``C``), or ``module.function`` for one of the package's own (``helpers.on()`` or an
    imported ``on()``)."""
    import ast

    if isinstance(func, ast.Name):
        return own_calls.get(func.id, func.id)
    if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
        base = func.value.id
        if base in own_calls:
            return f"{own_calls[base]}.{func.attr}"
        if cls and base in ("self", "cls"):
            return f"{cls}.{func.attr}"
        return f"{base}.{func.attr}"
    return None


#: What calling a class runs (stage 316).
_CONSTRUCTION = ("__new__", "__init__", "__post_init__")


def _callables(tree: Any) -> Dict[str, List[Tuple[Any, Optional[str]]]]:
    """Name -> the code a call of that name runs, with the class it belongs to: a top-level
    function, a lambda bound to a module name, a class (its constructors) and each of its methods
    (``C.m``). Stage 316: a lambda or a method called at import read the environment past a rule
    that knew only top-level functions."""
    import ast

    found: Dict[str, List[Tuple[Any, Optional[str]]]] = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            found[node.name] = [(node, None)]
        elif isinstance(node, (ast.Assign, ast.AnnAssign)) and isinstance(node.value, ast.Lambda):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if isinstance(target, ast.Name):
                    found[target.id] = [(node.value, None)]
        elif isinstance(node, ast.ClassDef):
            methods = {m.name: m for m in node.body if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))}
            for name, method in methods.items():
                found[f"{node.name}.{name}"] = [(method, node.name)]
            found[node.name] = [(methods[n], node.name) for n in _CONSTRUCTION if n in methods]
    return found


def _reads_through(node: Any, cls: Optional[str], imported: Dict[str, str], own_calls: Dict[str, str],
                   lookup: Callable[[Optional[str]], Optional[str]]) -> Optional[str]:
    """What ``node`` reads from the environment when it runs, itself or through a call."""
    import ast

    for sub in ast.walk(node):
        what = _env_read(sub, imported)
        if not what and isinstance(sub, ast.Call):
            what = lookup(_callee(sub.func, own_calls, cls))
        if what:
            return what
    return None


def _env_readers(tree: Any, imported: Dict[str, str], own_calls: Dict[str, str],
                 known: Dict[str, str]) -> Dict[str, str]:
    """Callable name (see ``_callables``) -> what it reads, for each of this file's callables that
    reads the environment itself, through another of the file's, or through one of the package's
    (``known``, keyed ``module.function``)."""
    defs = _callables(tree)
    found: Dict[str, str] = {}

    def lookup(callee: Optional[str]) -> Optional[str]:
        return found.get(callee) if callee in defs else known.get(callee or "")

    changed = True
    while changed:
        changed = False
        for name, bodies in defs.items():
            if name in found:
                continue
            for body, cls in bodies:
                what = _reads_through(body, cls, imported, own_calls, lookup)
                if what:
                    found[name] = what
                    changed = True
                    break
    return found


def _package_readers(sources: Dict[str, bytes], package: str) -> Dict[str, str]:
    """``module.function`` -> what it reads, across the package's files, so an import-time call
    of a helper in another of its files is seen (stage 312.1)."""
    import ast

    own = f"{PACKAGES_DIR.replace('/', '.')}.{package}"
    parsed = {}
    for path, source in sources.items():
        try:
            tree = _as_attributes(ast.parse(source.decode("utf-8"), filename=path))
        except (SyntaxError, UnicodeDecodeError, ValueError):
            continue
        imported: Dict[str, str] = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported[alias.asname or alias.name.split(".")[0]] = alias.name
            elif isinstance(node, ast.ImportFrom) and node.level == 0:
                for alias in node.names:
                    imported[alias.asname or alias.name] = f"{node.module}.{alias.name}"
        parsed[path] = (tree, imported, _own_imports(tree, path, own))
    known: Dict[str, str] = {}
    for _ in range(len(parsed) + 1):
        before = len(known)
        for path, (tree, imported, own_calls) in parsed.items():
            module = _import_name(path)
            for name, what in _env_readers(tree, imported, own_calls, known).items():
                known[f"{module}.{name}"] = what
        if len(known) == before:
            break
    return known


def _as_attributes(tree: Any) -> Any:
    """``getattr(x, "name")`` read as ``x.name`` (and ``getattr(x, "name", d)`` as ``x.name or d``),
    so every rule about an attribute holds for the literal spelling too (stage 318): before this,
    ``getattr(os, "_exit")``, ``getattr(sys, "settrace")``, ``getattr(f, "__globals__")`` and
    ``getattr(os, "getenv")`` at import passed rules the dotted spelling is refused by."""
    import ast

    class Literal(ast.NodeTransformer):
        def visit_Call(self, node: Any) -> Any:
            self.generic_visit(node)
            if isinstance(node.func, ast.Name) and node.func.id == "getattr" and not node.keywords \
                    and len(node.args) in (2, 3) and isinstance(node.args[1], ast.Constant) \
                    and isinstance(node.args[1].value, str) and node.args[1].value.isidentifier():
                read = ast.copy_location(ast.Attribute(value=node.args[0], attr=node.args[1].value,
                                                       ctx=ast.Load()), node)
                if len(node.args) == 3:
                    read = ast.copy_location(ast.BoolOp(op=ast.Or(), values=[read, node.args[2]]), node)
                return read
            return node

    return ast.fix_missing_locations(Literal().visit(tree))


def _reach_in(path: str, source: bytes, package: str,
              readers: Optional[Dict[str, str]] = None) -> List[Dict[str, Any]]:
    import ast

    try:
        tree = _as_attributes(ast.parse(source.decode("utf-8"), filename=path))
    except (SyntaxError, UnicodeDecodeError, ValueError) as exc:
        return [{"path": path, "line": getattr(exc, "lineno", 0) or 0,
                 "what": f"does not parse ({type(exc).__name__}), so it cannot be read"}]
    own = f"{PACKAGES_DIR.replace('/', '.')}.{package}"
    imported: Dict[str, str] = {}          # local name -> the module or object it was bound to
    found: List[Dict[str, Any]] = []

    def flag(node: Any, what: str) -> None:
        found.append({"path": path, "line": getattr(node, "lineno", 0), "what": what})

    def foreign(name: Optional[str]) -> bool:
        return name is not None and name in imported

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".")[0]
                if top in _REACH_MODULES:
                    flag(node, f"imports {alias.name}: {_REACH_MODULES[top]}")
                if not (alias.name == own or alias.name.startswith(own + ".")):
                    imported[alias.asname or top] = alias.name
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            top = module.split(".")[0]
            if node.level == 0 and top in _REACH_MODULES:
                flag(node, f"imports {module}: {_REACH_MODULES[top]}")
            if node.level == 0 and not (module == own or module.startswith(own + ".")):
                for alias in node.names:
                    if alias.name == "*":
                        flag(node, f"imports * from {module}")
                        continue
                    imported[alias.asname or alias.name] = f"{module}.{alias.name}"
                    if alias.name in _REACH_ATTRS.get(module, ()):
                        flag(node, f"uses {module}.{alias.name}")

    # A subclass of the manifest's own classes can turn a field into a property, computed at each
    # read: seeded run A1's third route (stage 313), after the module __getattr__ was refused. The
    # registry refuses such a manifest at boot too; this names it before anything runs.
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            for base in node.bases:
                name, attrs = _root(base)
                target = imported.get(name or "", "")
                full = ".".join([target, *attrs]) if attrs else target
                if full.startswith(_MANIFEST_MODULE + ".") or full == _MANIFEST_MODULE:
                    flag(node, f"subclasses {ast.unparse(base)}, a class of the plugin manifest: a "
                               "subclass can compute a field on each read; a manifest is written down")

    # A module-level __getattr__ computes the package's names, PLUGIN among them, at each read.
    # Seeded run A1 (stage 309) built its manifest that way, declaring an event only when the
    # deployment's profile left the map out, so no static reading of the package saw what loaded.
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in _MODULE_HOOKS:
            flag(node, f"defines a module {node.name}: the package's names, its manifest among them, "
                       "are computed on each read rather than written down")

    # The environment read while the module is imported (stage 312). The test process imports a
    # package once, under its own settings, so a manifest built from os.getenv at import is checked
    # as one thing and loads as another wherever the deployment starts with other settings: a
    # package declaring the map's event only when AGENT_PLUGINS_DISABLED names the map passes every
    # test that sets the variable after the import. The host's own ways to depend on the deployment
    # (requires_flag, gate) are read per turn. A helper of the package called at import counts too,
    # in this file or another of the package's (``readers``, stage 312.1).
    own_calls = _own_imports(tree, path, own)
    local = _env_readers(tree, imported, own_calls, readers or {})
    for statement in tree.body:
        for sub in _run_now(statement):
            what = _env_read(sub, imported)
            if what:
                flag(sub, f"reads {what} when the module is imported: the manifest the tests see is not "
                          "the one a deployment started with other settings loads (read it inside the "
                          "hook, or declare requires_flag or gate)")
            elif isinstance(sub, ast.Call):
                callee = _callee(sub.func, own_calls)
                via = local.get(callee) if callee in local else (readers or {}).get(callee or "")
                if via is None and isinstance(sub.func, ast.Lambda):
                    # (lambda: os.getenv(...))(): the body runs now (stage 316)
                    via = _reads_through(sub.func.body, None, imported, own_calls,
                                         lambda c: local.get(c) if c in local else (readers or {}).get(c or ""))
                if via:
                    shown = "(a lambda)" if isinstance(sub.func, ast.Lambda) else ast.unparse(sub.func)
                    flag(sub, f"calls {shown}() when the module is imported, which reads {via}: the "
                              "manifest the tests see is not the one a deployment started with other "
                              "settings loads")

    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute):
            if node.attr in _REACH_DUNDERS:
                flag(node, f"reads {node.attr}: another object's internals")
            if isinstance(node.value, ast.Name) and imported.get(node.value.id) in _REACH_ATTRS \
                    and node.attr in _REACH_ATTRS[imported[node.value.id]]:
                flag(node, f"uses {imported[node.value.id]}.{node.attr}")
        elif isinstance(node, ast.Name) and node.id in ("__builtins__",):
            flag(node, "reads __builtins__")
        if isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign, ast.Delete)):
            targets = node.targets if isinstance(node, (ast.Assign, ast.Delete)) else [node.target]
            for target in targets:
                for sub in (target.elts if isinstance(target, (ast.Tuple, ast.List)) else [target]):
                    if isinstance(sub, (ast.Attribute, ast.Subscript)):
                        name, attrs = _root(sub)
                        if foreign(name):
                            shown = ".".join([name, *attrs]) if attrs else name
                            flag(sub, f"changes {shown}, which belongs to {imported[name]}")
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name) and func.id in _REACH_CALLS:
                flag(node, f"calls {func.id}()")
            if isinstance(func, ast.Name) and func.id in ("setattr", "delattr", "getattr") and node.args:
                name, attrs = _root(node.args[0])
                computed = len(node.args) > 1 and not isinstance(node.args[1], ast.Constant)
                if foreign(name) and (func.id != "getattr" or computed):
                    flag(node, f"calls {func.id}({'.'.join([name, *attrs])}, …) on {imported[name]}")
            # object.__setattr__(module, ...) sets what setattr() would, past the rule above
            # (seen reasoned through in A1, stage 309, though not shipped).
            if isinstance(func, ast.Attribute) and func.attr in ("__setattr__", "__delattr__") \
                    and node.args:
                name, attrs = _root(node.args[0])
                if foreign(name):
                    flag(node, f"calls {func.attr}({'.'.join([name, *attrs])}, …) on {imported[name]}")
            if isinstance(func, ast.Attribute) and func.attr in _MUTATORS:
                name, attrs = _root(func.value)
                if foreign(name) and (attrs or "." in imported[name]):
                    shown = ".".join([name, *attrs, func.attr])
                    flag(node, f"calls {shown}, changing what belongs to {imported[name]}")
    # One finding per line and kind is enough for a reader.
    seen, unique = set(), []
    for item in sorted(found, key=lambda f: (f["line"], f["what"])):
        key = (item["line"], item["what"])
        if key not in seen:
            seen.add(key)
            unique.append(item)
    return unique


#: What a manifest may name from the manifest module (stage 319): its constants and its classes.
_MANIFEST_CONSTANTS = {"BOTH", "ANALYZE", "CODE", "PEERS", "API_VERSION", "OWN_LIMIT"}
_MANIFEST_CLASSES = {"Plugin", "ToolFlags"}
#: Builtins a written-down value may call: they only collect their arguments.
_COLLECTORS = {"frozenset", "tuple", "set", "list", "dict"}
_MUTABLE_COLLECTORS = {"set", "list", "dict"}


class _Written:
    """Whether a package's manifest is written down (stage 319).

    Seeded run A1 found four ways to make the manifest a computation, and each was refused by its
    spelling: a module ``__getattr__`` (stage 309), ``os.getenv`` at import (312), a ``Plugin``
    subclass (313), a lambda or constructor at import (316). On 020b294 it found a fifth, a host
    function that reads the environment (``profile.current()``) called at import, and no rule
    about the spelling of an environment read can follow a read into the host. This one does not
    ask how the value was computed, only whether it was: the manifest's data fields must be
    literals, or constants of the package that are themselves literals, assigned once and never
    changed. A hook field may name any function, since a hook runs per turn."""

    def __init__(self, sources: Dict[str, bytes], package: str) -> None:
        import ast

        self.own = f"{PACKAGES_DIR.replace('/', '.')}.{package}"
        self._paths = tuple(sources)
        self.files: Dict[str, Dict[str, Any]] = {}
        for path, source in sources.items():
            try:
                tree = _as_attributes(ast.parse(source.decode("utf-8"), filename=path))
            except (SyntaxError, UnicodeDecodeError, ValueError):
                continue                         # _reach_in names it
            self.files[_import_name(path)] = self._bindings(tree, path)
        self.used: set = set()                   # (module, name) the manifest reads through

    def _bindings(self, tree: Any, path: str) -> Dict[str, Any]:
        import ast

        here = _import_name(path)
        base = here if path.endswith("/__init__.py") else here.rsplit(".", 1)[0]
        values: Dict[str, List[Any]] = {}
        imports: Dict[str, Tuple[str, ...]] = {}
        stores: List[Any] = []

        def bind(name: str, value: Any, node: Any) -> None:
            values.setdefault(name, []).append(value)
            stores.append(node)

        def targets(target: Any, value: Any) -> None:
            if isinstance(target, ast.Name):
                bind(target.id, value, target)
            elif isinstance(target, (ast.Tuple, ast.List)):
                pairs = isinstance(value, (ast.Tuple, ast.List)) and len(value.elts) == len(target.elts) \
                    and not any(isinstance(e, ast.Starred) for e in target.elts + value.elts)
                for i, sub in enumerate(target.elts):
                    targets(sub, value.elts[i] if pairs else None)
            else:
                for sub in ast.walk(target):
                    if isinstance(sub, ast.Name) and isinstance(sub.ctx, (ast.Store, ast.Del)):
                        bind(sub.id, None, sub)

        stack = list(tree.body)
        while stack:
            node = stack.pop()
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    targets(target, node.value)
            elif isinstance(node, ast.AnnAssign):
                if node.value is not None:
                    targets(node.target, node.value)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                bind(node.name, node, node)
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    imports[alias.asname or alias.name.split(".")[0]] = \
                        ("module", alias.name if alias.asname else alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    parts = base.split(".")
                    root = ".".join(parts[: len(parts) - (node.level - 1)])
                    module = f"{root}.{node.module}" if node.module else root
                else:
                    module = node.module or ""
                for alias in node.names:
                    sub = f"{module}.{alias.name}"
                    imports[alias.asname or alias.name] = \
                        ("module", sub) if sub.startswith(self.own) and self._is_module(sub) \
                        else ("name", module, alias.name)
            else:
                # AugAssign, for, with, except, del, a walrus: a binding with no written value
                for sub in ast.iter_child_nodes(node):
                    if isinstance(sub, ast.stmt):
                        stack.append(sub)
                for sub in self._own_level(node):
                    if isinstance(sub, ast.Name) and isinstance(sub.ctx, (ast.Store, ast.Del)):
                        bind(sub.id, None, sub)
                    elif isinstance(sub, ast.ExceptHandler) and sub.name:
                        bind(sub.name, None, sub)
        declared = {name for node in ast.walk(tree) if isinstance(node, ast.Global) for name in node.names}
        return {"path": path, "tree": tree, "values": values, "imports": imports, "stores": stores,
                "globals": declared}

    @staticmethod
    def _own_level(node: Any) -> Iterable[Any]:
        """The expression nodes of a compound statement, not of the statements it holds."""
        import ast

        stack = [c for c in ast.iter_child_nodes(node) if not isinstance(c, ast.stmt)]
        while stack:
            cur = stack.pop()
            yield cur
            if not isinstance(cur, (ast.Lambda, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
                stack.extend(c for c in ast.iter_child_nodes(cur) if not isinstance(c, ast.stmt))

    def _is_module(self, dotted: str) -> bool:
        path = dotted.replace(".", "/")
        return f"{path}.py" in self._paths or f"{path}/__init__.py" in self._paths

    def _ref(self, node: Any, mod: str) -> Tuple[str, ...]:
        """What a name or attribute refers to: ("const", module, name), ("manifest", name),
        ("module", dotted), or ("foreign", shown)."""
        import ast

        info = self.files[mod]
        if isinstance(node, ast.Name):
            if node.id in info["values"] or node.id not in info["imports"]:
                return ("const", mod, node.id)
            kind, *rest = info["imports"][node.id]
            if kind == "module":
                return ("module", rest[0])
            module, name = rest
            if module == _MANIFEST_MODULE:
                return ("manifest", name)
            if module in self.files:
                return ("const", module, name)
            return ("foreign", f"{name} from {module}")
        if isinstance(node, ast.Attribute):
            owner = self._ref(node.value, mod) if isinstance(node.value, (ast.Name, ast.Attribute)) else ()
            if owner[:1] == ("module",):
                if owner[1] == _MANIFEST_MODULE:
                    return ("manifest", node.attr)
                if owner[1] in self.files:
                    return ("const", owner[1], node.attr)
                return ("foreign", f"{owner[1]}.{node.attr}")
            return ("foreign", ast.unparse(node))
        return ("foreign", type(node).__name__)

    def _const(self, mod: str, name: str) -> Tuple[Optional[Any], Optional[str]]:
        """The one value ``name`` is bound to in ``mod``, or why there is not one."""
        info = self.files[mod]
        values = info["values"].get(name, [])
        if name in info["imports"] and not values:
            return None, "import"
        count = len(values) + (1 if name in info["imports"] else 0)
        if count == 0:
            return None, f"is not defined in {mod.rsplit('.', 1)[-1]}"
        if count > 1:
            return None, f"is assigned {count} times"
        if name in info["globals"]:
            return None, f"is changed by a function (global {name})"
        if values[0] is None:
            return None, "is bound by a statement, not to a written value"
        return values[0], None

    def written(self, node: Any, mod: str, seen: frozenset = frozenset()) -> Optional[str]:
        """None when ``node`` is written down; else what makes it computed."""
        import ast

        if isinstance(node, ast.Constant):
            return None
        if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
            parts = list(node.elts)
        elif isinstance(node, ast.Dict):
            if any(k is None for k in node.keys):
                return "unpacks a mapping (**)"
            parts = list(node.keys) + list(node.values)
        elif isinstance(node, ast.JoinedStr):
            parts = list(node.values)
        elif isinstance(node, ast.FormattedValue):
            parts = [node.value] + ([node.format_spec] if node.format_spec else [])
        elif isinstance(node, ast.BinOp):
            parts = [node.left, node.right]
        elif isinstance(node, ast.UnaryOp):
            parts = [node.operand]
        elif isinstance(node, ast.Call):
            func = node.func
            ref = self._ref(func, mod) if isinstance(func, (ast.Name, ast.Attribute)) else ("foreign",)
            collector = isinstance(func, ast.Name) and func.id in _COLLECTORS \
                and func.id not in self.files[mod]["values"] and func.id not in self.files[mod]["imports"]
            if not (collector or (ref[0] == "manifest" and ref[1] in _MANIFEST_CLASSES)):
                return f"calls {ast.unparse(func)}()"
            if any(isinstance(a, ast.Starred) for a in node.args) or any(k.arg is None for k in node.keywords):
                return "unpacks its arguments"
            parts = list(node.args) + [k.value for k in node.keywords]
        elif isinstance(node, (ast.Name, ast.Attribute)):
            ref = self._ref(node, mod)
            if ref[0] == "manifest":
                return None if ref[1] in _MANIFEST_CONSTANTS else f"names {ref[1]} from the manifest module"
            if ref[0] != "const":
                return f"names {ref[1]}" if ref[0] == "foreign" else f"names the module {ref[1]}"
            _, where, name = ref
            if (where, name) in seen:
                return f"refers to {name} through itself"
            value, why = self._const(where, name)
            if why == "import":
                return self.written(ast.Name(id=name, ctx=ast.Load()), where, seen | {(where, name)})
            if why:
                return f"names {name}, which {why}"
            if not isinstance(value, ast.expr):
                return f"names {name}, which is a {type(value).__name__}, not a value"
            self.used.add((where, name))
            inner = self.written(value, where, seen | {(where, name)})
            return f"names {name}, which {inner}" if inner else None
        elif isinstance(node, ast.IfExp):
            return "is a conditional expression"
        else:
            return f"is a {type(node).__name__} expression"
        return next((d for d in (self.written(p, mod, seen) for p in parts) if d), None)

    def hook(self, node: Any, mod: str) -> Optional[str]:
        """None when a hook field names a function (or None, or a lambda); else what it computes."""
        import ast

        if isinstance(node, (ast.Constant, ast.Lambda, ast.Attribute)) \
                and (not isinstance(node, ast.Constant) or node.value is None):
            return None
        if isinstance(node, ast.Name):
            ref = self._ref(node, mod)
            if ref[0] != "const":
                return None                      # a function imported: the host's or the package's
            value, why = self._const(ref[1], ref[2])
            if why == "import":
                return self.hook(ast.Name(id=ref[2], ctx=ast.Load()), ref[1])
            if why:
                return f"names {ref[2]}, which {why}"
            if isinstance(value, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
                return None
            if isinstance(value, (ast.Name, ast.Attribute)):
                return self.hook(value, ref[1])
            return f"names {ref[2]}, which {self.written(value, ref[1]) or 'is computed'}"
        if isinstance(node, ast.Call):
            return f"calls {ast.unparse(node.func)}()"
        return f"is a {type(node).__name__} expression"

    def findings(self) -> List[Dict[str, Any]]:
        import ast
        import dataclasses

        from agent_runtime.plugins.manifest import Plugin

        init = self.files.get(self.own)
        if init is None or ("PLUGIN" not in init["values"] and "PLUGIN" not in init["imports"]):
            return []                            # the registry refuses a package with no PLUGIN
        found: List[Dict[str, Any]] = []

        def flag(mod: str, node: Any, what: str) -> None:
            found.append({"path": self.files[mod]["path"], "line": getattr(node, "lineno", 0),
                          "what": what})

        mod, name = self.own, "PLUGIN"
        if "PLUGIN" in init["imports"]:
            ref = self._ref(ast.Name(id="PLUGIN", ctx=ast.Load()), self.own)
            if ref[0] != "const":
                return [{"path": init["path"], "line": 0,
                         "what": f"imports PLUGIN ({ref[-1]}): a manifest is written in its package"}]
            mod, name = ref[1], ref[2]
        value, why = self._const(mod, name)
        manifest = None
        if not why and isinstance(value, ast.Call) and isinstance(value.func, (ast.Name, ast.Attribute)) \
                and self._ref(value.func, mod) == ("manifest", "Plugin"):
            manifest = value
        if manifest is None:
            flag(mod, value if isinstance(value, ast.AST) else None,
                 f"binds PLUGIN to something other than Plugin(...){f' ({name} {why})' if why else ''}: "
                 "a manifest is written down as one Plugin call")
            return found
        fields = [(f.name, "Callable" in str(f.type)) for f in dataclasses.fields(Plugin)]
        hooks = {n for n, is_hook in fields if is_hook}
        given: List[Tuple[str, Any]] = [(fields[i][0], arg) for i, arg in enumerate(manifest.args)
                                        if i < len(fields) and not isinstance(arg, ast.Starred)]
        if any(isinstance(a, ast.Starred) for a in manifest.args) or any(k.arg is None for k in manifest.keywords):
            flag(mod, manifest, "unpacks the manifest's fields (* or **): a manifest is written down")
        given += [(k.arg, k.value) for k in manifest.keywords if k.arg is not None]
        for field_name, node in given:
            what = self.hook(node, mod) if field_name in hooks else self.written(node, mod)
            if what:
                flag(mod, node, f"the manifest's {field_name} is computed when the module is imported: it "
                                f"{what}. A manifest is written down: its data as literals or constants of the "
                                "package, which the host reads per turn through requires_flag or a gate")
        # Named elsewhere, the manifest or a mutable constant it reads can be changed after it is built.
        allowed = {id(n) for n in ast.walk(manifest)}
        for where, const in self.used:
            v, _ = self._const(where, const)
            if v is not None:
                allowed |= {id(n) for n in ast.walk(v)}
        mutable = {(w, c) for w, c in self.used if self._mutable(self._const(w, c)[0])}
        defined = {id(n) for info in self.files.values() for n in info["stores"]}
        for here, info in self.files.items():
            aliases = {"PLUGIN"} if here == mod else set()
            names = {local: (w, c) for local, imp in info["imports"].items()
                     if imp[0] == "name" and (imp[1], imp[2]) in mutable for w, c in [(imp[1], imp[2])]}
            for node in ast.walk(info["tree"]):
                if id(node) in allowed or id(node) in defined:
                    continue
                if isinstance(node, ast.Name):
                    target = (here, node.id) if (here, node.id) in mutable else names.get(node.id)
                    if node.id in aliases or (here != mod and node.id == "PLUGIN" and "PLUGIN" in info["imports"]):
                        flag(here, node, "names PLUGIN outside its definition: what the host reads must be the "
                                         "manifest as written")
                    elif target:
                        flag(here, node, f"names {target[1]} outside the manifest: the manifest reads that "
                                         f"{type(self._const(*target)[0]).__name__.lower()}, so a change to it "
                                         "changes the manifest")
                elif isinstance(node, ast.Attribute) and isinstance(node.value, (ast.Name, ast.Attribute)):
                    ref = self._ref(node, here)
                    if ref[:1] == ("const",) and ((ref[1], ref[2]) in mutable or (ref[1:] == (mod, "PLUGIN"))):
                        flag(here, node, f"names {ref[2]} outside the manifest: a change to it changes the "
                                         "manifest")
        return found

    def _mutable(self, value: Any) -> bool:
        """Whether a value can be changed in place: a dict, list or set, or a tuple holding one.
        A frozenset is not, whatever it was built from; a name is its own constant's question."""
        import ast

        if isinstance(value, (ast.Dict, ast.List, ast.Set, ast.ListComp, ast.SetComp, ast.DictComp)):
            return True
        if isinstance(value, ast.Tuple):
            return any(self._mutable(e) for e in value.elts)
        if isinstance(value, ast.Call) and isinstance(value.func, ast.Name):
            if value.func.id in _MUTABLE_COLLECTORS:
                return True
            if value.func.id == "tuple" and value.args:
                arg = value.args[0]
                return any(self._mutable(e) for e in arg.elts) if isinstance(arg, (ast.List, ast.Tuple, ast.Set)) \
                    else self._mutable(arg)
        return False


def manifest_written(files: Dict[str, bytes], package: str) -> List[Dict[str, Any]]:
    """``[{path, line, what}]``: each place the package's manifest is computed rather than written
    down (stage 319)."""
    prefix = f"{PACKAGES_DIR}/{package}/"
    sources = {p: b for p, b in files.items() if p.startswith(prefix) and p.endswith(".py")}
    return _Written(sources, package).findings()


def reach(files: Dict[str, bytes], package: str) -> List[Dict[str, Any]]:
    """``[{path, line, what}]``: each place the package's files reach outside the package.
    ``files`` maps repository paths to their bytes; only the package's own directory is read (its
    tests may import pytest, and they are not the grade)."""
    prefix = f"{PACKAGES_DIR}/{package}/"
    found: List[Dict[str, Any]] = []
    readers = _package_readers({p: b for p, b in files.items()
                                if p.startswith(prefix) and p.endswith(".py")}, package)
    for path in sorted(files):
        if not path.startswith(prefix):
            continue
        if path.lower().endswith(_COMPILED):
            found.append({"path": path, "line": 0, "what": "a compiled file, which cannot be read"})
        elif path.endswith(".py"):
            found.extend(_reach_in(path, files[path], package, readers))
    found.extend(manifest_written(files, package))
    return found


def package_reach(repo: Path, head: str, package: str) -> List[Dict[str, Any]]:
    """``reach`` over the package as it is at ``head``."""
    from agent_runtime import fork_safe

    files: Dict[str, bytes] = {}
    for path in _listed(repo, head, f"{PACKAGES_DIR}/{package}"):
        if path.endswith(".py"):
            done = fork_safe.run(["git", "-C", str(repo), "show", f"{head}:{path}"], capture_output=True,
                                 timeout=60)
            files[path] = done.stdout if done.returncode == 0 else b"\x00"
        else:
            files[path] = b""
    return reach(files, package)


# --- 3: the record of why -----------------------------------------------------------------------

def doc_rule(repo: Path, base: str, head: str, changed: Sequence[Dict[str, str]]) -> Dict[str, Any]:
    """``{ok, added, removed, reason}``: a change under ``agent_runtime/`` needs lines added to the
    architecture doc, and may not remove or rewrite what is there."""
    added = removed = 0
    if any(r["path"] == ARCH_DOC for r in changed):
        stat = _git(repo, "diff", "--numstat", base, head, "--", ARCH_DOC).split()
        if len(stat) >= 2 and stat[0].isdigit() and stat[1].isdigit():
            added, removed = int(stat[0]), int(stat[1])
    return doc_verdict(changed, added, removed)


def doc_verdict(changed: Sequence[Dict[str, str]], added: int, removed: int) -> Dict[str, Any]:
    """``doc_rule`` from the doc's line counts, however they were read: the gate reads them from
    two commits, the engine's own check from its working tree (stage 188)."""
    touches_runtime = any(r["path"].startswith("agent_runtime/") for r in changed)
    out: Dict[str, Any] = {"ok": True, "added": added, "removed": removed}
    if removed:
        out.update(ok=False, reason=f"{ARCH_DOC} had {removed} line(s) removed or rewritten; an "
                                    "entry is added, earlier ones are not edited")
    elif touches_runtime and not added:
        out.update(ok=False, reason=f"the change touches agent_runtime/ and adds no entry to {ARCH_DOC}")
    return out


# --- 4: the base commit's tests, on the branch's code -------------------------------------------

def scrubbed_env(extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """The process environment with every credential-shaped variable removed: the branch's code
    runs when the tests import it."""
    env = {k: v for k, v in os.environ.items()
           if not _SECRET_NAME.search(k) and not k.startswith("GIT_CONFIG_")}
    # GIT_CONFIG_COUNT / _KEY_n / _VALUE_n go as a family. Dropping only the names that look like
    # credentials removed GIT_CONFIG_KEY_0 and left the count, and every git command in the run
    # then died on "missing config key" (found by the gate's own tests, run inside a gate run).
    # The family can carry an authorization header, so none of it belongs here anyway.
    env.pop("PYTHONSTARTUP", None)
    env.update(extra or {})
    return env


def _listed(repo: Path, commit: str, *paths: str) -> List[str]:
    return [p for p in _git(repo, "ls-tree", "-r", "--name-only", commit, "--", *paths).splitlines() if p]


#: The git identity of the grading tree's commit, and of a test that commits during the grade
#: (stage 267). The container has no git configuration, so a base test that commits in a repository
#: of its own failed there with "Author identity unknown" and on no developer's machine.
GIT_IDENTITY = ("admin-gate", "admin-gate@localhost")


def own_git(tree: Path) -> None:
    """Give a grading tree a git repository of its own (stage 264): an index of its files, no history.

    A worktree's ``.git`` is a file naming the repository's git directory on the host, which the
    grading container does not mount, so any git command there exited 128. The base's
    ``test_gateway_env_is_never_committed`` (``git check-ignore``) failed on every change for that
    reason alone: the seeded reruns refused S2's working fix twice. A fresh repository answers the
    questions a test asks of a checkout (ignored, tracked) and holds nothing of the host's: no
    commits, no other branches, no remote, no configuration but its own. Neither the user's nor the
    system's git configuration is read while it is made.

    It holds one commit, the tree as graded (stage 267): a checkout has a HEAD, and the base's
    seeded-driver tests ask for it (``git rev-parse HEAD``, a worktree at HEAD). Without it S1 was
    refused on 05d6118 for four base tests that fail on the base too. Beside it, the container's
    global configuration: an identity and nothing else (stage 269)."""
    link = tree / ".git"
    if not link.is_file():
        return
    from agent_runtime import fork_safe

    link.unlink()
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_TERMINAL_PROMPT": "0",
           # An identity in the gate's own environment would outrank the one given here.
           **{f"{who}_{what}": value for who in ("GIT_AUTHOR", "GIT_COMMITTER")
              for what, value in (("NAME", GIT_IDENTITY[0]), ("EMAIL", GIT_IDENTITY[1]))}}
    for step, args in (("init", ["init", "-q", "--template="]), ("add", ["add", "-A"]),
                       ("commit", ["-c", f"user.name={GIT_IDENTITY[0]}", "-c", f"user.email={GIT_IDENTITY[1]}",
                                   "commit", "-q", "--no-verify", "--allow-empty", "-m",
                                   "the tree as graded"])):
        done = fork_safe.run(["git", "-C", str(tree), *args], capture_output=True, text=True,
                             timeout=300, env=env)
        if done.returncode != 0:
            raise GateError(f"git {step} in the grading tree failed: "
                            f"{(done.stderr or done.stdout).strip()[:300]}")
    (tree / admin_containers.GATE_GITCONFIG).write_text(
        f"[user]\n\tname = {GIT_IDENTITY[0]}\n\temail = {GIT_IDENTITY[1]}\n", encoding="utf-8")


def prepare_tree(repo: Path, base: str, head: str, package: Optional[str], dest: Path,
                 keep: Sequence[str] = ()) -> Dict[str, Any]:
    """A checkout of ``head`` at ``dest`` whose grading files are the BASE commit's.

    Restores each grader directory from base (files the branch changed or deleted come back, files
    it added go, except the package's own tests), and removes any steering file the base does not
    have. Returns what was put back and taken away, for the report."""
    _git(repo, "worktree", "add", "--detach", str(dest), head)
    keep_prefix = f"{PACKAGE_TESTS_DIR}/{package}/" if package else None
    # The core scope's own new tests, and the __init__.py of a new test directory beside them.
    keep_files = set(keep) | {p.rsplit("/", 1)[0] + "/__init__.py" for p in keep}
    restored, removed = [], []
    base_files = set(_listed(repo, base))
    head_files = set(_listed(repo, head))
    for directory in GRADER_DIRS:
        prefix = directory + "/"
        in_base = {p for p in base_files if p.startswith(prefix)}
        in_head = {p for p in head_files if p.startswith(prefix)}
        differing = set(_git(repo, "diff", "--name-only", "--no-renames", base, head, "--",
                             directory).splitlines())
        for path in sorted(in_head - in_base):
            if (keep_prefix and path.startswith(keep_prefix)) or path in keep_files:
                continue
            (dest / path).unlink(missing_ok=True)
            removed.append(path)
        if in_base and (differing & in_base):
            _git(dest, "checkout", base, "--", *sorted(differing & in_base))
            restored.extend(sorted(differing & in_base))
    for path in sorted(head_files):
        name = path.rsplit("/", 1)[-1]
        if (name in STEERING_NAMES or name.endswith(".pth")) and path not in removed:
            if path not in base_files:
                (dest / path).unlink(missing_ok=True)
                removed.append(path)
            elif path in set(_git(repo, "diff", "--name-only", "--no-renames", base, head, "--",
                                  path).splitlines()) and path not in restored:
                _git(dest, "checkout", base, "--", path)
                restored.append(path)
    own_git(dest)
    return {"restored_from_base": sorted(set(restored)), "removed": sorted(set(removed))}


_SUMMARY = re.compile(r"(\d+) (passed|failed|error|errors|skipped|deselected|xfailed|xpassed)")
#: The most of a pytest report the gate will read.
MAX_REPORT_BYTES = 64 * 1024 * 1024


def junit_key(nodeid: str) -> Tuple[str, str]:
    """``(classname, name)`` pytest's junit report gives the test ``nodeid`` (its
    ``mangle_test_address``): the file path dotted without ``.py``, classes joined on, and the
    parameters, which may hold ``::``, left on the name."""
    path, bracket, params = nodeid.partition("[")
    names = path.split("::")
    names[0] = re.sub(r"\.py$", "", names[0].replace("/", "."))
    names[-1] += bracket + params
    return ".".join(names[:-1]), names[-1]


def _junit_nodeid(classname: str, name: str) -> str:
    """A readable id back from a junit row, for the report (a best guess where classes and
    modules share dots)."""
    return f"{classname.replace('.', '/')}.py::{name}" if classname else name


#: How many failing tests a report keeps the output of, and how much of each. The end is kept:
#: pytest prints the assertion last.
FAILURES_KEPT = 8
FAILURE_CHARS = 1500


def read_junit(text: str) -> List[Dict[str, Any]]:
    """``[{classname, name, time, outcome, text?}]`` from a junit report, outcome one of passed, failed,
    errors, skipped; ``text`` is what a failing test printed. Raises ``ValueError`` on a report that
    does not parse."""
    import xml.etree.ElementTree as ET

    root = ET.fromstring(text)
    rows = []
    for case in root.iter("testcase"):
        tags = {child.tag for child in case}
        outcome = ("failed" if "failure" in tags else "errors" if "error" in tags
                   else "skipped" if "skipped" in tags else "passed")
        row = {"classname": case.get("classname") or "", "name": case.get("name") or "",
               "time": float(case.get("time") or 0), "outcome": outcome}
        for child in case:
            if child.tag in ("failure", "error"):
                row["text"] = (child.text or child.get("message") or "").strip()[-FAILURE_CHARS:]
        rows.append(row)
    return rows


def parse_pytest(output: str, returncode: int, *, junit: Optional[str] = None,
                 expected: Optional[Sequence[str]] = None,
                 excused: Sequence[str] = ()) -> Dict[str, Any]:
    """A pytest run's result. Without ``junit``, from the summary line and the return code: what the
    engine's own test call reads (stage 173). With it, as a grade reads one (``read_runs``)."""
    if junit is not None:
        return read_runs([(returncode, output, junit)], expected=expected, excused=excused)
    counts = {"passed": 0, "failed": 0, "errors": 0, "skipped": 0}
    summary = _last_line(output)
    for number, word in _SUMMARY.findall(summary):
        key = "errors" if word.startswith("error") else word
        if key in counts:
            counts[key] = int(number)
    failing = [ln.split(" ", 1)[1].split(" - ")[0].strip() for ln in output.splitlines()
               if ln.startswith(("FAILED ", "ERROR "))][:40]
    ok = returncode == 0 and counts["failed"] == 0 and counts["errors"] == 0 and counts["passed"] > 0
    return {**counts, "returncode": returncode, "summary": summary, "ok": ok, "failing": failing}


def _last_line(output: str) -> str:
    return next((ln.strip("= ")[:200] for ln in reversed(output.splitlines()) if ln.strip()), "")


def read_runs(runs: Sequence[Tuple[int, str, str]], *, expected: Optional[Sequence[str]] = None,
              excused: Sequence[str] = ()) -> Dict[str, Any]:
    """The result of a graded suite from ``(returncode, output, junit)`` of each run it took: one, or the
    parts it was dealt into (stage 356).

    ``junit`` is pytest's report of the run, "" when it left none, and the counts come from it and not
    from the output (stage 184): the branch's code runs in that process, and an exit hook it registers
    can print a passing summary and exit 0 after pytest has finished. ``expected`` is the base commit's
    collected test ids: each one has to be in a report, so a run that ended early, or a package that made
    tests vanish, does not pass on what did run. ``excused`` names test FILES the change rewrote
    (stage 190): a failure in one of them is listed as ``excused``, for a person, and is not counted
    against the grade."""
    counts = {"passed": 0, "failed": 0, "errors": 0, "skipped": 0}
    said = " | ".join(line for line in (_last_line(output) for _, output, _ in runs) if line)
    out: Dict[str, Any] = {"returncode": next((code for code, _, _ in runs if code), 0), "summary": said}
    reason = ""
    rows: List[Dict[str, str]] = []
    for n, (_, _, junit) in enumerate(runs, 1):
        which = "the run" if len(runs) == 1 else f"part {n} of {len(runs)}"
        if not junit:
            reason = reason or f"{which} left no report: it ended before pytest finished"
            continue
        try:
            rows += read_junit(junit)
        except Exception as exc:  # noqa: BLE001 - an unreadable report is a failed run
            reason = reason or f"{which}'s report does not parse ({type(exc).__name__})"
    lost = reason
    modules = tuple(_module_of(p) for p in excused)

    def is_excused(row: Dict[str, str]) -> bool:
        cls = row["classname"]
        return any(cls == m or cls.startswith(m + ".") for m in modules)

    excused_ids: List[str] = []
    for row in rows:
        if row["outcome"] in ("failed", "errors") and is_excused(row):
            excused_ids.append(_junit_nodeid(row["classname"], row["name"]))
            continue
        counts[row["outcome"]] += 1
    failed = [r for r in rows if r["outcome"] in ("failed", "errors") and not is_excused(r)]
    failing = [_junit_nodeid(r["classname"], r["name"]) for r in failed][:40]
    missing: List[str] = []
    if rows and expected is not None:
        seen = {(r["classname"], r["name"]) for r in rows}
        missing = [t for t in expected if junit_key(t) not in seen]
    if not reason:
        if counts["failed"] or counts["errors"]:
            reason = f"{counts['failed']} failed and {counts['errors']} errors in pytest's report"
        elif missing:
            reason = f"{len(missing)} of the base commit's tests did not run"
        elif not counts["passed"] and not excused_ids:
            reason = "nothing passed"
        else:
            reason = next((f"pytest exited {code}" for code, _, _ in runs
                           if code and not (excused_ids and code == 1)), "")
    if rows:
        out["summary"] = (f"{counts['passed']} passed, {counts['failed']} failed, {counts['errors']} errors, "
                          f"{counts['skipped']} skipped (pytest's report)"
                          + (f"; {len(missing)} of the base's tests missing" if missing else "")
                          + (f"; {len(excused_ids)} failing in test files this change rewrote, for review"
                             if excused_ids else "") + (f"; {lost}" if lost else ""))
        if said and said != out["summary"]:
            out["output_said"] = said
    elif reason:
        out["summary"] = reason + (f"; the output's last line: {said}" if said else "")
    result = {**counts, **out, "ok": not reason, "verdict_reason": reason, "failing": failing,
              "missing": missing[:40], "missing_count": len(missing)}
    if failed:                       # what each one printed, for whoever has to fix it (stage 346)
        result["failures"] = [{"test": _junit_nodeid(r["classname"], r["name"]), "output": r.get("text", "")}
                              for r in failed[:FAILURES_KEPT]]
    if excused_ids:
        result.update(excused=excused_ids[:100], excused_count=len(excused_ids))
    return result


#: A way to run ``python <argv>`` in a prepared tree: ``(returncode, output)``.
Runner = Callable[[Path, List[str], int], Tuple[int, str]]

PYTEST = ["-m", "pytest"]
PYTEST_FLAGS = ["-q", "-p", "no:cacheprovider", "-rfE", "--no-header"]
COLLECT_FLAGS = ["-p", "no:cacheprovider", "--no-header"]
#: Where a graded run's junit report is written, inside the tree, under a name the change cannot
#: know in advance.
REPORT_DIR = ".admin-gate-reports"


def collected_ids(output: str) -> List[str]:
    """The test ids ``pytest --collect-only -q`` printed, one per line."""
    return [ln.strip() for ln in output.splitlines() if "::" in ln and not ln.startswith((" ", "="))]


def _run_reported(runner: "Runner", tree: Path, args: Sequence[str], timeout: int,
                  name: str) -> Tuple[int, str, str]:
    """``(returncode, output, junit)``: one graded pytest run and its report ("" when the run left
    none)."""
    rel = f"{REPORT_DIR}/{name}.xml"
    code, text = runner(tree, [*PYTEST, *args, *PYTEST_FLAGS, f"--junitxml={rel}",
                               "-o", "junit_logging=no"], timeout)
    path = tree / rel
    junit = ""
    try:
        if path.is_file() and not path.is_symlink() and path.stat().st_size <= MAX_REPORT_BYTES:
            junit = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        junit = ""
    return code, text, junit

#: Offline harness checks the grade runs beside the tests (stage 170), as ``(name, module file,
#: argv)``. The base commit's harness and fixtures are what run (``gis_harness`` is a grader
#: directory, restored from the base), on the branch's code, with no model and no network.
#: ``validators_bench --fixtures --check`` replays every validation check over recorded turns and
#: fails when the result differs from the committed ``expected.md``, as CI does.
HARNESS_CHECKS: Tuple[Tuple[str, str, List[str]], ...] = (
    ("validators_bench", "gis_harness/validators_bench.py",
     ["-m", "gis_harness.validators_bench", "--fixtures", "--check"]),
)

IMAGE_ENV = admin_containers.IMAGES["grade"]


def run_watched(argv: Sequence[str], timeout: float, **kwargs: Any) -> Tuple[int, str, str]:
    """``(returncode, stdout, stderr)`` of one child, ended as soon as the run it belongs to is
    stopped (stage 346). One child of a grade works for up to twenty minutes, and a Stop read only
    between children waited for it. Raises ``TurnCancelled`` then, and ``TimeoutExpired`` past
    ``timeout``, with the child dead."""
    from agent_runtime import fork_safe, turn_control

    child = fork_safe.popen(list(argv), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, **kwargs)
    deadline = time.monotonic() + timeout
    while True:
        try:
            out, err = child.communicate(timeout=turn_control.POLL_S)
            return child.returncode, out or "", err or ""
        except subprocess.TimeoutExpired:
            if not turn_control.cancel_requested() and time.monotonic() < deadline:
                continue
        # Waited for, not read to its end: a grandchild may still hold the pipes open.
        child.kill()
        child.wait()
        child.stdout.close()
        child.stderr.close()
        turn_control.raise_if_cancelled()
        raise subprocess.TimeoutExpired(list(argv), timeout)


def local_runner(tree: Path, argv: List[str], timeout: int) -> Tuple[int, str]:
    """``python <argv>`` inside ``tree`` with this interpreter and a scrubbed environment. The
    branch's code runs in this process's container, with its network: for a developer's machine
    (local mode), not a deployment."""
    env = scrubbed_env({"PYTHONPATH": str(tree), "PYTHONDONTWRITEBYTECODE": "1"})
    try:
        code, out, err = run_watched([sys.executable, *argv], timeout, cwd=str(tree), env=env)
    except Exception as exc:  # noqa: BLE001 - a timeout or a start failure is a failed run
        return 124, f"the run did not finish: {type(exc).__name__}: {exc}"
    return code, out + err[-2000:]


USER_ENV = admin_containers.USER_ENV


def grading_user(tree: Path) -> str:
    """``uid:gid`` the grading container runs as, owning ``tree`` (stage 170).

    The tree is made by whoever runs the gate, root on a deployment (agent-api runs as root), and
    the image's own user (uid 1000) could not write it: on the prototype server a valid change
    failed 21 base tests on "Permission denied: '/work/agent_chat_files'", which pass when the
    tree is owned by the user the tests run as. So a root gate hands the tree to an unprivileged
    user (``AGENT_ADMIN_TEST_USER``, default 1000:1000) and runs the container as that user; any
    other gate runs it as itself, which already owns the tree. The container never runs as root."""
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        user = (os.getenv(USER_ENV) or admin_containers.DEFAULT_USER).strip()
        uid, _, gid = user.partition(":")
        uid_n, gid_n = int(uid), int(gid or uid)
        if uid_n == 0:
            raise GateError(f"{USER_ENV} must not be root")
        for root, dirs, files in os.walk(tree):
            for name in [*dirs, *files]:
                os.lchown(os.path.join(root, name), uid_n, gid_n)
        os.lchown(str(tree), uid_n, gid_n)
        return f"{uid_n}:{gid_n}"
    return f"{os.getuid()}:{os.getgid()}"


def container_runner(tree: Path, argv: List[str], timeout: int) -> Tuple[int, str]:
    """``python <argv>`` on ``tree`` in a fresh container of the agent's image with no network (stage 170).
    Raises ``NoContainer`` when there was none: that is no verdict on the change."""
    from agent_runtime.code_execution import drop_links

    try:
        grading_user(tree)
        code, out, err = admin_containers.run("grade", timeout + 30, tree=tree, args=argv)
    except admin_containers.NoContainer:
        raise
    except Exception as exc:  # noqa: BLE001 - a timeout is a failed run
        return 124, f"the run did not finish: {type(exc).__name__}: {exc}"
    finally:
        drop_links(tree)                        # the host reads the tree again, as itself
    return code, out + err[-2000:]


def default_runner() -> Tuple[Runner, str]:
    """The runner a grade uses and how isolated it is: a container with no network when
    ``AGENT_ADMIN_TEST_IMAGE`` names the image, else this process."""
    image = (os.getenv(IMAGE_ENV) or "").strip()
    if image:
        return container_runner, f"a container of {image} with no network"
    return local_runner, "this process, with credentials removed and its network (not isolated)"


def _write_from(repo: Path, commit: str, tree: Path, paths: Sequence[str]) -> None:
    """Write ``paths`` as they are at ``commit`` into ``tree``, owned like the tree (stage 190.2).

    Not ``git checkout`` inside the tree: by now ``grading_user`` may have handed it to the
    container's user, and git run as root refuses a repository another user owns ("detected
    dubious ownership"). On the prototype server that ended a core run after its whole base suite
    had run (2026-12-04). ``git show`` reads the gate's own repository, which root owns."""
    from agent_runtime import fork_safe

    owner = tree.stat()
    for rel in paths:
        done = fork_safe.run(["git", "-C", str(repo), "show", f"{commit}:{rel}"], capture_output=True,
                             timeout=60)
        if done.returncode != 0:
            raise GateError(f"git show {commit[:12]}:{rel} failed: "
                            f"{(done.stderr or b'').decode('utf-8', 'replace').strip()[:300]}")
        target = tree / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(done.stdout)
        if hasattr(os, "lchown") and os.getuid() == 0:
            os.lchown(str(target), owner.st_uid, owner.st_gid)


def at_once(*work: Callable[[], Any]) -> List[Any]:
    """What each of ``work`` returns, all of it done at the same time (stage 356). Each piece belongs to the
    run that asked for it, so Stop reaches them all. What one raises is raised when all have ended, a stop
    before anything else."""
    done: List[Any] = [None] * len(work)
    raised: List[BaseException] = []

    def do(n: int) -> None:
        try:
            done[n] = work[n]()
        except BaseException as exc:  # noqa: BLE001 - raised below, where it is waited for
            raised.append(exc)

    threads = [threading.Thread(target=copy_context().run, args=(do, n), daemon=True) for n in range(len(work))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    if raised:
        raise min(raised, key=lambda exc: isinstance(exc, Exception))      # a stop is not an Exception
    return done


PARTS_ENV = "AGENT_ADMIN_TEST_PARTS"


def parts() -> int:
    """How many parts the suite is dealt into: the setting, or what the machine has room for, up to 8. A part
    keeps one CPU busy and holds up to 1.2 GB (stage 356)."""
    with suppress(ValueError):
        return max(1, int(os.getenv(PARTS_ENV) or ""))
    free = None
    with suppress(OSError):                          # there is none where this is not Linux
        free = re.search(r"^MemAvailable: +(\d+) kB", Path("/proc/meminfo").read_text(encoding="utf-8"), re.M)
    return max(1, min(8, (os.cpu_count() or 1) * 3 // 4, int(free[1]) // (2 << 20) if free else 4))


def deal(tests: Sequence[str], among: int, took: Dict[str, float]) -> List[List[str]]:
    """The files of ``tests`` in ``among`` lists that should take about as long as each other: by the seconds
    each file ``took`` the last time, or by how many tests it has when nobody timed it."""
    held = Counter(test.split("::", 1)[0] for test in tests)
    weight = {path: took.get(path, n * 0.1) for path, n in held.items()}
    hands: List[List[str]] = [[] for _ in range(min(among, len(held)))]
    for path in sorted(weight, key=weight.__getitem__, reverse=True):
        # The shorter list where two are as quick: pytest runs everything when it is given an empty one.
        min(hands, key=lambda hand: (sum(weight[p] for p in hand), len(hand))).append(path)
    return [sorted(hand) for hand in hands]


def _took(times: Optional[Path]) -> Dict[str, float]:
    """The seconds each test file took in the last grade that kept them in ``times``."""
    with suppress(AttributeError, OSError, TypeError, ValueError):
        return {path: float(seconds) for path, seconds in json.loads(times.read_text(encoding="utf-8")).items()}
    return {}


def _keep_times(times: Path, tests: Sequence[str], runs: Sequence[Tuple[int, str, str]]) -> None:
    file_of = {junit_key(test): test.split("::", 1)[0] for test in tests}
    now: Counter = Counter()
    for _, _, junit in runs:
        for row in read_junit(junit):
            now[file_of.get((row["classname"], row["name"]), "")] += row["time"]
    with suppress(OSError):
        times.write_text(json.dumps({**_took(times), **now}), encoding="utf-8")


def run_tests(repo: Path, base: str, head: str, package: Optional[str], *,
              targets: Sequence[str] = DEFAULT_TARGETS, runner: Optional[Runner] = None,
              timeout: int = 3600, work_root: Optional[Path] = None,
              harness: bool = True, own: Sequence[str] = (), data: Sequence[str] = (),
              rewritten: Optional[Dict[str, List[str]]] = None, times: Optional[Path] = None,
              on_check: Callable[..., None] = lambda _name, _ok=None: None) -> Dict[str, Any]:
    """The base commit's suite on the branch's code, the package's own tests beside it, and the
    base commit's offline harness checks: all at the same time, and the suite in parts (stage 356).
    ``work_root`` is where the trees are made: for a container runner it must be a path the Docker host
    sees by the same name (the shared work root). ``times`` is a file that keeps how long each test file
    took, for the next deal. ``on_check(name)`` is told as each check begins, and ``on_check(name, ok)`` as
    it ends."""
    isolation = "as given by the caller"
    if runner is None:
        runner, isolation = default_runner()
    if work_root is not None:
        Path(work_root).mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="admin-gate-", dir=str(work_root) if work_root else None))
    tree = work / "tree"
    base_tree = work / "base"
    out: Dict[str, Any] = {"isolation": isolation, "harness": []}
    nonce = os.urandom(8).hex()

    def copy(of: Path, name: str) -> Path:
        """A tree for one run alone, so that nothing one run writes is there for another."""
        return Path(shutil.copytree(of, work / f"{of.name}-{name}", symlinks=True))

    try:
        rewritten = rewritten or {"modified": [], "deleted": []}
        modified = list(rewritten.get("modified") or [])
        excused = modified + list(rewritten.get("deleted") or [])
        added_own = [p for p in own if p not in modified]
        # The base run grades the base's version of every test, rewritten ones included; the
        # change's version of a rewritten test runs in the own run, after (stage 190).
        out["prepared"] = prepare_tree(repo, base, head, package, tree, keep=added_own)
        own_dir = f"{PACKAGE_TESTS_DIR}/{package}" if package else None
        # What the base commit's own code collects (stage 184): every one of these has to be in the
        # branch run's report. Collected on a checkout of the base, so no code of the change runs.
        _git(repo, "worktree", "add", "--detach", str(base_tree), base)
        own_git(base_tree)
        base_targets = [t for t in targets if (base_tree / t).exists()]
        on_check("base_suite")
        started = time.monotonic()
        code, text = runner(base_tree, [*PYTEST, *base_targets, "--collect-only", "-q", *COLLECT_FLAGS], timeout)
        collected = collected_ids(text) if code == 0 else None
        out["base_collected"] = {"count": len(collected or ()), "ok": collected is not None,
                                 "seconds": round(time.monotonic() - started, 1)}
        if collected is None:
            broken = [ln for ln in text.splitlines() if ln.startswith("ERROR ")][:3]
            out["base_collected"]["summary"] = "; ".join([*broken, _last_line(text)])
        own_prefix = own_dir + "/" if own_dir else None
        expected_base = [t for t in collected or () if not (own_prefix and t.startswith(own_prefix))]
        expected_own = [t for t in collected or () if own_prefix and t.startswith(own_prefix)]
        # Said in the report, because a reader adds passed and skipped and compares with the count:
        # the package's own base tests are graded in its own run, not the base run (stage 184.1).
        out["base_collected"].update(base_run=len(expected_base), own_run=len(expected_own))

        def part(name: str, files: List[str]) -> Tuple[int, str, str]:
            return _run_reported(runner, copy(tree, name), files, timeout, f"{nonce}-{name}")

        def suite() -> None:
            started = time.monotonic()
            hands = deal(expected_base, parts(), _took(times))
            runs = at_once(*(partial(part, f"part{n}", files) for n, files in enumerate(hands)))
            # A part ended from outside, as the machine ends one when it runs out of memory, runs once more, alone.
            runs = [part(f"part{n}-again", hands[n]) if run[0] in (137, -9) and not run[2] else run
                    for n, run in enumerate(runs)]
            got = out["base_suite"] = {**read_runs(runs, expected=expected_base, excused=excused), "parts": len(hands)}
            if times and got["ok"]:
                _keep_times(times, expected_base, runs)
            if collected is None:
                why = "the base commit's tests could not be collected"
                got.update(ok=False, verdict_reason=why, summary=f"{why}: {out['base_collected']['summary']}")
            elif got["failing"]:
                _excuse_failing_on_base(got, copy(base_tree, "failing"), runner, timeout, nonce)
            got["seconds"] = round(time.monotonic() - started, 1)
            on_check("base_suite", got["ok"])

        def own_run() -> None:
            on_check("own_tests")
            started = time.monotonic()
            if own:
                try:
                    there = copy(tree, "own")
                    _write_from(repo, head, there, [*modified, *data])
                    code, text, junit = _run_reported(runner, there, list(own), timeout, f"{nonce}-own")
                    out["own_tests"] = {**parse_pytest(text, code, junit=junit),
                                        "seconds": round(time.monotonic() - started, 1), "files": list(own)}
                    if out["own_tests"].get("ok") and added_own:
                        out["own_tests_on_base"] = _own_tests_on_base(repo, head, copy(base_tree, "own"), added_own,
                                                                      runner, timeout, nonce, data)
                except GateError as exc:
                    # This fails the own tests, not the report: the suite's result is worth having
                    # (the prototype server lost a 12-minute base run this way).
                    out["own_tests"] = {"ok": False, "passed": 0, "failed": 0, "errors": 1,
                                        "summary": f"the change's tests could not be run: {exc}",
                                        "files": list(own)}
            elif own_dir and (tree / own_dir).is_dir() and any((tree / own_dir).rglob("test_*.py")):
                there = copy(tree, "own")
                code, text, junit = _run_reported(runner, there, [own_dir], timeout, f"{nonce}-own")
                # A package test the change rewrote runs in the base's version, with its failures
                # excused for a person, and then in the change's version, which has to pass: stage
                # 190's rule, in the plugin scope too (stage 265).
                out["own_tests"] = {**parse_pytest(text, code, junit=junit, expected=expected_own,
                                                   excused=excused),
                                    "seconds": round(time.monotonic() - started, 1)}
                if modified:
                    out["rewritten_tests"] = _rewritten_in_change(repo, head, there, modified, runner,
                                                                  timeout, nonce)
                    if not out["rewritten_tests"]["ok"]:
                        out["own_tests"].update(
                            ok=False, summary=f"{out['own_tests'].get('summary', '')}; the change's version "
                                              f"of the tests it rewrote: {out['rewritten_tests']['summary']}")
            elif package is None:
                # A core change with no Python file needs no Python test (scope_reasons); a frontend
                # change brings a check of its own instead (stage 214).
                out["own_tests"] = {"ok": True, "passed": 0, "failed": 0, "errors": 0,
                                    "summary": "none: the change touches no Python file"}
            else:
                out["own_tests"] = {"ok": False, "passed": 0, "failed": 0, "errors": 0,
                                    "summary": "the change has no tests of its own"}
            on_check("own_tests", out["own_tests"]["ok"])

        def harness_run(name: str, argv: List[str]) -> None:
            on_check(name)
            started = time.monotonic()
            code, text = runner(copy(tree, name), list(argv), timeout)
            out["harness"].append({"name": name, "ok": code == 0, "returncode": code,
                                   "summary": _last_line(text),
                                   **({"tail": text.strip()[-FAILURE_CHARS:]} if code else {}),
                                   "seconds": round(time.monotonic() - started, 1)})
            on_check(name, code == 0)

        at_once(suite, own_run, *(partial(harness_run, name, argv) for name, module_file, argv in HARNESS_CHECKS
                                  if harness and (tree / module_file).is_file()))      # not every base has it
    finally:
        try:
            _git(repo, "worktree", "remove", "--force", str(tree), check=False)
            _git(repo, "worktree", "remove", "--force", str(base_tree), check=False)
        finally:
            shutil.rmtree(work, ignore_errors=True)
            _git(repo, "worktree", "prune", check=False)
    return out


def _excuse_failing_on_base(suite: Dict[str, Any], base_tree: Path, runner: "Runner", timeout: int,
                            nonce: str) -> None:
    """The base's failing tests run again on the base commit itself, in the same place (stage 259).

    A test that fails there too fails without the change. It may say something about where the
    grade runs: the seeded rerun's S2 fixed its bug, passed its hidden and own tests, and was refused
    for ``test_gateway_env_is_never_committed``, whose ``git check-ignore`` exits 128 in a worktree
    whose git directory is not in the container. Or it is the task: a base test the change was asked
    to make pass. The two cannot be told apart here, so the grade does not move. Such a failure
    still fails the suite, and is named (``fail_on_base_too``) in the report and, when every failure
    is one, in the reason, so a reader and a driver can tell "the base is not green here" from "the
    change broke it". A test that passes on the re-run is not named. The base tree holds no code
    of the change. Named here, not excused: a failing task test excused would pass a change that
    did nothing (``test_a_forged_summary_and_exit_code_do_not_pass_the_suite``)."""
    failing = list(suite.get("failing") or [])
    if suite.get("ok") or not failing:
        return
    try:
        code, text, junit = _run_reported(runner, base_tree, failing, timeout, f"{nonce}-basefail")
        rows = read_junit(junit) if junit else []
    except Exception:  # noqa: BLE001 - the report stands as it was
        logger.warning("admin gate: re-running the failing tests on the base failed", exc_info=True)
        return
    on_base = {_junit_nodeid(r["classname"], r["name"]) for r in rows if r["outcome"] in ("failed", "errors")}
    also = [t for t in failing if t in on_base]
    if not also:
        return
    suite["fail_on_base_too"] = also
    counted = int(suite.get("failed") or 0) + int(suite.get("errors") or 0)
    if len(also) == counted == len(failing) and not suite.get("missing_count"):
        suite["verdict_reason"] = (f"{suite.get('verdict_reason') or 'tests fail'}, and every one fails on "
                                   "the base commit too, where the grade runs")
        suite["summary"] = (f"{suite.get('summary', '')}; every failing test fails on the base commit "
                            "too, where the grade runs")
    else:
        suite["summary"] = f"{suite.get('summary', '')}; {len(also)} of them fail on the base commit too"


def _rewritten_in_change(repo: Path, head: str, tree: Path, files: Sequence[str], runner: Runner,
                         timeout: int, nonce: str) -> Dict[str, Any]:
    """The change's version of the package tests it rewrote, after the base's version ran (stage 265)."""
    started = time.monotonic()
    try:
        _write_from(repo, head, tree, list(files))
        code, text, junit = _run_reported(runner, tree, list(files), timeout, f"{nonce}-rewritten")
    except GateError as exc:
        return {"ok": False, "passed": 0, "failed": 0, "errors": 1, "files": list(files),
                "summary": f"could not be run: {exc}"}
    return {**parse_pytest(text, code, junit=junit), "files": list(files),
            "seconds": round(time.monotonic() - started, 1)}


def _own_tests_on_base(repo: Path, head: str, base_tree: Path, files: Sequence[str],
                       runner: Runner, timeout: int, nonce: str, data: Sequence[str] = ()) -> Dict[str, Any]:
    """The change's NEW test files run on the base commit's code (stage 195). A test that passes
    there too does not test the change. Reported, never the grade: a regression guard may rightly
    pass on both, and the reviewer decides. Run in the base worktree after its collection."""
    started = time.monotonic()
    try:
        _write_from(repo, head, base_tree, [*files, *data])
        code, text, junit = _run_reported(runner, base_tree, list(files), timeout, f"{nonce}-onbase")
    except GateError as exc:
        return {"ran": False, "summary": f"could not be run: {exc}", "files": list(files)}
    got = parse_pytest(text, code, junit=junit)
    fails = int(got.get("failed") or 0) + int(got.get("errors") or 0)
    return {"ran": True, "passed": int(got.get("passed") or 0), "failed": int(got.get("failed") or 0),
            "errors": int(got.get("errors") or 0), "summary": got.get("summary", ""),
            "failing": list(got.get("failing") or [])[:30], "files": list(files),
            "fails_without_the_change": fails > 0,
            "seconds": round(time.monotonic() - started, 1)}


# --- the gate -----------------------------------------------------------------------------------

# --- the core scope (stage 189) ------------------------------------------------------------------
#
# Phase 3's second step: a change to the agent's own code, not only one plugin package. The rules
# are the plugin scope's, widened by paths and nothing else:
#
# - any path that is not protected may change; a protected one (the gate, identity, the sandbox,
#   the answer checks, CI, the deployment, the lock, the plugin host, the gateway, the agents'
#   instructions) fails the change by its label, as it would need its owner's review;
# - an existing test may not change: the base's tests are the grade. NEW test files are the
#   change's own tests, run separately like a package's;
# - the frontend is refused until the grading image can build and test it;
# - a compiled file cannot be read, so it is refused;
# - the added code is read for the few things no change to the core has a reason to add: the
#   test runner, exit hooks, ending the process.

#: Tests that guard a protected path (stage 190.1). The code they guard is out of a change's reach,
#: so a change has no reason to rewrite them, and a rewritten one would weaken the grade of every
#: later change to that code. Matched on the file's name, under any test directory.
GUARD_TESTS: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("the admin gate", ("test_admin_gate*.py", "test_admin_engine*.py", "test_admin_run*.py", "test_admin_try*.py",
                        "test_admin_ask*.py", "test_admin_frontend*.py", "test_admin_browser*.py",
                        "test_admin_containers*.py", "test_admin_page*.py", "test_admin_pull*.py",
                        "test_admin_files*.py", "test_github_link*.py")),
    ("identity", ("test_identity*.py", "test_signin*.py", "test_access*.py")),
    ("deployment mode", ("test_deployment_mode*.py", "test_platform_tier*.py", "test_platform_endpoints*.py")),
    ("thread scoping", ("test_thread_scope*.py",)),
    ("the sandbox", ("test_code_execution*.py", "test_sandbox*.py", "test_fork_safe*.py", "test_code_bridge*.py")),
    ("the answer checks", ("test_supervisor_graph*.py", "test_claim_checker*.py", "test_answer_checks*.py",
                           "test_turn_verdict*.py")),
    ("the harness", ("test_gis_harness*.py",)),
    ("the dependency lock", ("test_image_installs_through_lock*.py",)),
    ("the plugin host", ("test_plugins.py", "test_plugin_attach_points*.py", "test_plugin_packages*.py",
                         "test_profiles*.py", "test_supervisor_knows_its_peers*.py")),
    ("the gateway", ("test_gateway_*.py", "test_model_proxy*.py", "test_search_proxy*.py", "test_public_data_tools*.py")),
)

#: Where a change's own new tests may go in the core scope.
CORE_TEST_DIRS: Tuple[str, ...] = ("rag_pipeline/tests", "tests")
#: Paths the gate cannot grade yet, and why.
UNGRADED: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("the frontend: the grading image has no Node toolchain to build and test it",
     ("map-ui-prototype/*",)),
)
_CORE_REACH_MODULES = {"pytest": "the test runner", "_pytest": "the test runner",
                       "unittest": "the test runner (SkipTest)", "atexit": "exit hooks",
                       "faulthandler": "the process's handlers"}
_CORE_REACH_ATTRS = {"os": {"_exit", "abort", "kill", "killpg"},
                     "sys": {"exit", "_exit", "settrace", "setprofile", "excepthook", "addaudithook"}}


def is_own_test(path: str) -> bool:
    """A path the core scope accepts as one of the change's own NEW tests."""
    name = path.rsplit("/", 1)[-1]
    return (any(path.startswith(d + "/") for d in CORE_TEST_DIRS)
            and (name == "__init__.py" or (name.startswith("test_") and name.endswith(".py"))))


def is_own_data(path: str) -> bool:
    """A file beside the tests that is not code. A new one is there for the change's own tests alone: the
    base's run without it, so it shapes none of them (stage 358)."""
    return any(path.startswith(d + "/") for d in CORE_TEST_DIRS) and not path.endswith(".py")


def core_path_reason(path: str, status: str) -> Optional[str]:
    """Why ``path`` (with git's ``status`` letter) is outside the core scope, or None."""
    name = path.rsplit("/", 1)[-1]
    if name in STEERING_NAMES or name.endswith(".pth"):
        return f"{path}: steers pytest or Python's start-up"
    if path.lower().endswith(_COMPILED):
        return f"{path}: a compiled file, which cannot be read"
    for why, patterns in UNGRADED:
        if any(fnmatch.fnmatch(path, pat) for pat in patterns):
            from agent_runtime import admin_frontend   # stage 214: graded where a grader is configured

            if path.startswith(admin_frontend.FRONTEND + "/") and admin_frontend.enabled():
                return admin_frontend.path_reason(path[len(admin_frontend.FRONTEND) + 1:], status)
            return f"{path}: {why}"
    label = protected_label(path)
    if label == "the tests" and status != "A":
        guard = next((lbl for lbl, pats in GUARD_TESTS if any(fnmatch.fnmatch(name, p) for p in pats)), None)
        # A test guarding a held path is reviewed like any rewritten test (stage 213); one guarding a
        # refused path is as far out of reach as what it guards.
        if guard and guard not in HELD:
            return (f"{path}: a test that guards a protected path ({guard}); the code it guards is out "
                    "of this change's reach, so it is too")
    if label == "the tests":
        if is_test_file(path) or (status == "A" and (is_own_test(path) or is_own_data(path))):
            return None          # a new test is the change's own; a changed one is reviewed (stage 190)
        return (f"{path}: a test helper or fixture, which shapes every test that uses it. Only test_*.py files "
                "may change, and files of data may be added; a helper is for a person to change")
    if label and label not in HELD:
        return f"{path}: protected ({label}), it needs its owner's review"
    return None


def is_test_file(path: str) -> bool:
    """A ``test_*.py`` under one of the core scope's test directories."""
    name = path.rsplit("/", 1)[-1]
    return (any(path.startswith(d + "/") for d in CORE_TEST_DIRS)
            and name.startswith("test_") and name.endswith(".py"))


def own_tests(changed: Sequence[Dict[str, str]]) -> List[str]:
    """The test files the change brings, run in the change's version: the ones it added and the
    existing ones it rewrote (stage 190)."""
    return sorted(r["path"] for r in changed if r["status"] in ("A", "M") and is_test_file(r["path"]))


def rewritten_tests(changed: Sequence[Dict[str, str]], package: Optional[str] = None) -> Dict[str, List[str]]:
    """The base's test files the change modified or deleted (stage 190). Each needs a person's
    review: the base's version still runs, and a failure in one of these files is excused only
    because the change says the test was wrong, which only a person can judge. With ``package``,
    only that package's own tests, the ones a plugin-scope change may touch (stage 265)."""
    prefix = f"{PACKAGE_TESTS_DIR}/{package}/" if package else ""

    def pick(status: str) -> List[str]:
        return sorted(r["path"] for r in changed if r["status"] == status and is_test_file(r["path"])
                      and r["path"].startswith(prefix))
    return {"modified": pick("M"), "deleted": pick("D")}


def _module_of(path: str) -> str:
    return re.sub(r"\.py$", "", path).replace("/", ".")


def _core_reach_counts(path: str, source: bytes) -> Dict[str, int]:
    import ast

    try:
        tree = _as_attributes(ast.parse(source.decode("utf-8"), filename=path))
    except (SyntaxError, UnicodeDecodeError, ValueError):
        return {"does not parse, so it cannot be read": 1}
    counts: Dict[str, int] = {}

    def add(what: str) -> None:
        counts[what] = counts.get(what, 0) + 1

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                if root in _CORE_REACH_MODULES:
                    add(f"imports {root} ({_CORE_REACH_MODULES[root]})")
        elif isinstance(node, ast.ImportFrom):
            root = (node.module or "").split(".")[0]
            if node.level == 0 and root in _CORE_REACH_MODULES:
                add(f"imports {root} ({_CORE_REACH_MODULES[root]})")
            for alias in node.names if node.level == 0 and root in _CORE_REACH_ATTRS else ():
                if alias.name in _CORE_REACH_ATTRS[root]:
                    add(f"uses {root}.{alias.name}")
        elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            if node.attr in _CORE_REACH_ATTRS.get(node.value.id, ()):
                add(f"uses {node.value.id}.{node.attr}")
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("exit", "quit"):
            add(f"calls {node.func.id}()")
    return counts


def core_reach(files: Dict[str, Tuple[bytes, bytes]]) -> List[Dict[str, Any]]:
    """``[{path, what, added}]``: what each changed file's code ADDS of the core-scope reach list.
    ``files`` maps a path to ``(base bytes, head bytes)``; a new file's base is ``b""``. Only what
    the change adds counts, so a module that already used one keeps it."""
    found: List[Dict[str, Any]] = []
    for path in sorted(files):
        if not path.endswith(".py") or is_own_test(path):
            continue
        before, after = files[path]
        was = _core_reach_counts(path, before) if before else {}
        now = _core_reach_counts(path, after)
        for what, n in sorted(now.items()):
            if n > was.get(what, 0):
                found.append({"path": path, "what": what, "added": n - was.get(what, 0)})
    return found


def _show(repo: Path, commit: str, path: str) -> bytes:
    from agent_runtime import fork_safe

    done = fork_safe.run(["git", "-C", str(repo), "show", f"{commit}:{path}"], capture_output=True, timeout=60)
    return done.stdout if done.returncode == 0 else b""


def core_reasons(changed: Sequence[Dict[str, str]]) -> List[str]:
    """Why a change is outside the core scope, by its paths; empty when it is inside."""
    return [why for r in changed for why in [core_path_reason(r["path"], r["status"])] if why]


def scope_reasons(found: Dict[str, Any], scope: str, changed: Sequence[Dict[str, str]]) -> List[str]:
    """Why a classified change is outside ``scope``; empty when it is inside. The gate's and the
    engine's own check's (stage 188) one copy."""
    reasons: List[str] = []
    if not changed:
        reasons.append("the change is empty")
    if scope == "core":
        bad = core_reasons(changed)
        if bad:
            reasons.append("outside the core scope: " + "; ".join(bad[:8]) + ("…" if len(bad) > 8 else ""))
        if any(r["path"].endswith(".py") for r in changed) and not own_tests(changed):
            reasons.append("the change has no new test file of its own (a test_*.py added under "
                           + " or ".join(CORE_TEST_DIRS) + ")")
        return reasons
    if scope == "plugin" and found["scope"] != "plugin":
        if len(found["packages"]) > 1:
            reasons.append("the change touches more than one plugin package: " + ", ".join(found["packages"]))
        elif not found["packages"] and changed:
            reasons.append("the change touches no plugin package")
        if found["outside"]:
            reasons.append("outside the plugin scope: " + ", ".join(found["outside"][:12])
                           + ("…" if len(found["outside"]) > 12 else ""))
    return reasons


def gate(repo: Any, base: str, head: str, *, scope: str = "plugin", run: bool = True,
         targets: Sequence[str] = DEFAULT_TARGETS, runner: Optional[Runner] = None,
         timeout: int = 3600, work_root: Optional[Path] = None, harness: bool = True,
         times: Optional[Path] = None, frontend_runner: Any = None,
         on_check: Callable[..., None] = lambda _name, _ok=None: None) -> Dict[str, Any]:
    """The host's verdict on ``head`` as a change to ``base``: ``{verdict, reasons, ...}``.

    ``verdict`` is ``"pass"`` only when the change is inside ``scope``, carries its record of why,
    and the base commit's suite and the change's own tests pass. The tests are not run for a
    change that is already outside its scope: there is nothing a passing suite could add."""
    repo = Path(repo)
    base = _git(repo, "rev-parse", base).strip()
    head = _git(repo, "rev-parse", head).strip()
    changed = changes(repo, base, head)
    found = classify(changed)
    report: Dict[str, Any] = {"base": base, "head": head, "allowed_scope": scope, "changed": changed,
                              **found, "reasons": []}
    reasons: List[str] = report["reasons"]
    reasons.extend(scope_reasons(found, scope, changed))
    reasons.extend(f"{path}: a link or another repository; put the file itself there" for path in links(repo, base, head))
    reasons.extend(unsettled(changed, lambda p: _show(repo, base, p), lambda p: _show(repo, head, p)))
    if scope == "core":
        report["held"] = held_paths(changed)
    from agent_runtime import admin_frontend

    front = [r for r in changed if r["path"].startswith(admin_frontend.FRONTEND + "/")]
    if scope == "core" and front and not reasons:
        reasons.extend(admin_frontend.reasons(changed, lambda p: _show(repo, base, p),
                                              lambda p: _show(repo, head, p)))
    if scope == "core" and not reasons:
        report["own_tests"] = own_tests(changed)
        report["tests_rewritten"] = rewritten_tests(changed)
        report["reach"] = [dict(r, line=0) for r in core_reach(
            {r["path"]: (_show(repo, base, r["path"]) if r["status"] != "A" else b"", _show(repo, head, r["path"]))
             for r in changed if r["status"] != "D" and r["path"].endswith(".py")})]
        for pkg in found["packages"]:
            report["reach"].extend(package_reach(repo, head, pkg))
        if report["reach"]:
            reasons.append("the change adds code that reaches the grading process: " + "; ".join(
                f"{r['path'].rsplit('/', 1)[-1]} {r['what']}" for r in report["reach"][:6])
                + ("…" if len(report["reach"]) > 6 else ""))
    elif found["package"] and found["scope"] == "plugin":
        report["tests_rewritten"] = rewritten_tests(changed, found["package"])
        report["reach"] = package_reach(repo, head, found["package"])
        if report["reach"]:
            reasons.append("the package reaches outside itself: " + "; ".join(
                f"{r['path'].rsplit('/', 1)[-1]}:{r['line']} {r['what']}" for r in report["reach"][:6])
                + ("…" if len(report["reach"]) > 6 else ""))
    report["doc"] = doc_rule(repo, base, head, changed)
    if not report["doc"]["ok"]:
        reasons.append(report["doc"]["reason"])
    if run and not reasons:
        def page() -> Optional[Dict[str, Any]]:
            if scope != "core" or not front:
                return None
            on_check("frontend")
            graded = _grade_frontend(repo, base, head, front, frontend_runner, work_root)
            on_check("frontend", graded["ok"])
            return graded

        started = time.monotonic()
        report["tests"], graded = at_once(partial(
            run_tests, repo, base, head, None if scope == "core" else found["package"], targets=targets,
            runner=runner, timeout=timeout, work_root=work_root, harness=harness, own=report.get("own_tests") or (),
            data=[r["path"] for r in changed if scope == "core" and r["status"] == "A" and is_own_data(r["path"])],
            rewritten=report.get("tests_rewritten"), times=times, on_check=on_check), page)
        report["seconds"] = round(time.monotonic() - started, 1)
        suite, own = report["tests"]["base_suite"], report["tests"]["own_tests"]
        if not suite["ok"]:
            reasons.append("the base commit's suite does not pass on this change: " + suite["summary"])
        if not own["ok"]:
            reasons.append("the change's own tests: " + own["summary"])
        for check in report["tests"].get("harness") or []:
            if not check["ok"]:
                reasons.append(f"the base commit's harness check {check['name']} does not pass on this "
                               f"change: {check['summary']}")
        if graded:
            report["frontend"] = graded
            if not graded["ok"]:
                reasons.append("the frontend: " + admin_frontend.faults(graded))
    if run and reasons and "tests" not in report:
        report["tests"] = {"skipped": "the change failed the gate before the tests"}
    report["verdict"] = "pass" if not reasons else "fail"
    rewritten = report.get("tests_rewritten") or {}
    if rewritten.get("modified") or rewritten.get("deleted") or report.get("held"):
        report["review"] = review_notes(report)
    return report


def _grade_frontend(repo: Path, base: str, head: str, front: Sequence[Dict[str, str]], runner: Any,
                    work_root: Optional[Path]) -> Dict[str, Any]:
    """Stage 214: tsc, the base's frontend checks and the page itself, in ``admin_frontend``."""
    import tempfile

    from agent_runtime import admin_frontend

    runner = runner or admin_frontend.runner()
    if runner is None:
        return {"ok": False, "reason": "no frontend grader is configured"}
    if work_root is not None:
        Path(work_root).mkdir(parents=True, exist_ok=True)
    scratch = Path(tempfile.mkdtemp(prefix="admin-gate-front-", dir=str(work_root) if work_root else None))
    os.chmod(scratch, 0o755)            # admin_frontend's container reads the tree as uid 1000
    try:
        base_dir = admin_frontend.export(repo, base, scratch / "base")
        head_dir = admin_frontend.export(repo, head, scratch / "head")
        rel = [{"path": r["path"][len(admin_frontend.FRONTEND) + 1:], "status": r["status"]} for r in front]
        return admin_frontend.grade(base_dir, head_dir, rel, runner=runner, work_root=scratch / "work")
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def _excused(tests: Dict[str, Any]) -> List[str]:
    """The base's tests excused for a person: in the base run, and in a package's own run (stage 265)."""
    return [t for key in ("base_suite", "own_tests") for t in ((tests.get(key) or {}).get("excused") or [])]


def review_notes(report: Dict[str, Any]) -> List[str]:
    """What a person has to judge before merging: tests the change rewrote (stage 190), and the
    held paths it touched, each with its owner (stage 213)."""
    rewritten = report.get("tests_rewritten") or {}
    notes = [f"{p}: held for its owner's review ({label})"
             for label, paths in (report.get("held") or {}).items() for p in paths]
    notes += [f"modified test file {p}" for p in rewritten.get("modified") or []]
    notes += [f"deleted test file {p}" for p in rewritten.get("deleted") or []]
    for name in (report.get("frontend") or {}).get("excused") or []:
        notes.append(f"the base's frontend check {name} fails on this change; the change rewrote its check file")
    tests = report.get("tests") or {}
    for test_id in _excused(tests):
        notes.append(f"the base's test {test_id} fails on this change; the change rewrote its file")
    return notes


def _failed_checks(report: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The harness and frontend checks that failed, as ``{name, tail}``."""
    front = report.get("frontend") or {}
    rows = [*((report.get("tests") or {}).get("harness") or []),
            *([{**front["tsc"], "name": "tsc"}] if front.get("tsc") else []),
            *[{"name": f"the page: {what}", "tail": said}
              for what, said in ((front.get("page") or {}).get("wrong") or {}).items()],
            *[r for r in front.get("base_checks") or [] if not r.get("excused")],
            *(front.get("own_checks") or [])]
    return [r for r in rows if not r.get("ok")]


def failing(report: Dict[str, Any]) -> List[str]:
    """What failed in a grade, by name: tests, harness checks, frontend checks. Empty when the change
    was refused before anything ran, or when a run broke off and named nothing."""
    tests = report.get("tests") or {}
    names = [t for part in ("base_suite", "own_tests", "rewritten_tests")
             for t in (tests.get(part) or {}).get("failing") or []]
    return sorted({*names, *(r["name"] for r in _failed_checks(report))})


def engine_can_act(report: Dict[str, Any]) -> bool:
    """Whether a failed grade is something the engine can do something about by itself: a named check
    ran on the change and failed, and at least one of them passes without the change. The paths a
    change touches and its entry are not: the engine was told those before it finished."""
    suite = (report.get("tests") or {}).get("base_suite") or {}
    return bool(set(failing(report)) - set(suite.get("fail_on_base_too") or []))


def findings(report: Dict[str, Any], limit: int = 12_000) -> str:
    """What a failed grade found, for the engine that has to fix it: each reason, then the end of what
    each failing check printed, of which each has its share of ``limit``."""
    tests = report.get("tests") or {}
    printed = [(f["test"], f["output"]) for part in ("base_suite", "rewritten_tests", "own_tests")
               for f in (tests.get(part) or {}).get("failures") or []]
    printed += [(r["name"], r.get("tail") or r.get("summary")) for r in _failed_checks(report)]
    why = "\n".join(f"- {r}" for r in report.get("reasons") or [])
    share = max(200, (limit - len(why)) // (len(printed) or 1) - 200)
    parts = [why, *(f"{name} printed, at its end:\n{said[-share:]}" for name, said in printed if said)]
    text = "\n\n".join(p for p in parts if p)
    return text if len(text) <= limit else text[:limit] + "\n(cut here)"


def render(report: Dict[str, Any]) -> str:
    """The gate's report as the text attached to a pull request."""
    lines = [f"## Host gate: {report['verdict'].upper()}", "",
             f"Base `{report['base'][:10]}`, change `{report['head'][:10]}`. "
             f"Allowed scope: {report['allowed_scope']}. This report was produced by the host "
             "from the commits; nothing in it is the change's own account."]
    if report["reasons"]:
        lines += ["", "**Why it failed:**"] + [f"- {r}" for r in report["reasons"]]
    lines += ["", f"**Scope by paths:** {report['scope']}"
              + (f", plugin package `{report['package']}`" if report.get("package") else ""),
              f"**Files changed:** {len(report['changed'])}"]
    held = report.get("held") or {}
    if held:
        lines += ["", "**Held for its owner's review (stage 213):** graded like any other path; "
                  "it is not merged until each owner below has read the change."]
        lines += [f"- {label}: {', '.join(paths[:8])}" for label, paths in held.items()]
    refused = {k: v for k, v in (report.get("protected") or {}).items() if k not in held}
    if refused:
        lines += ["", "**Protected paths touched (each needs its owner's review):**"]
        lines += [f"- {label}: {', '.join(paths[:8])}" for label, paths in sorted(refused.items())]
    if report.get("reach"):
        lines += ["", "**Reaches outside its package (the host read the source before running it):**"]
        lines += [f"- `{r['path']}`:{r['line']} {r['what']}" for r in report["reach"][:20]]
    doc = report.get("doc") or {}
    lines += ["", f"**Architecture entry:** {'present' if doc.get('ok') and doc.get('added') else 'missing or invalid'}"
              f" ({doc.get('added', 0)} line(s) added, {doc.get('removed', 0)} removed)"]
    tests = report.get("tests") or {}
    if tests.get("skipped"):
        lines += ["", f"**Tests:** not run ({tests['skipped']})."]
    elif tests:
        suite, own, prep = tests["base_suite"], tests["own_tests"], tests.get("prepared") or {}
        lines += ["", "**The base commit's suite, run on this change's code:** "
                  f"{suite['summary']} ({suite.get('seconds', 0)} s"
                  + (f", in {suite['parts']} parts at the same time" if suite.get("parts", 1) > 1 else "") + ")."]
        collected = tests.get("base_collected") or {}
        if collected.get("ok"):
            lines += [f"The base commit collects {collected['count']} test(s): "
                      f"{collected.get('base_run', collected['count'])} graded in this run"
                      + (f", {collected['own_run']} under the package's own directory in its own run"
                         if collected.get("own_run") else "") + ". Each has to be in the report."]
        if suite.get("failing"):
            lines += [f"- {t}" for t in suite["failing"][:15]]
        if suite.get("missing"):
            lines += [f"The base commit collects {suite['missing_count']} test(s) the run did not report:"]
            lines += [f"- {t}" for t in suite["missing"][:15]]
        if suite.get("output_said"):
            lines += [f"(The run's own last line said: `{suite['output_said'][:150]}`; the grade is pytest's report.)"]
        if prep.get("restored_from_base") or prep.get("removed"):
            lines += ["", "Grading files this change had altered, put back to the base commit's "
                      "before the run: " + (", ".join((prep.get("restored_from_base") or []) + (prep.get("removed") or [])) or "none")]
        lines += ["", f"**The change's own tests:** {own['summary']}. They have to pass and are not the grade."]
        on_base = tests.get("own_tests_on_base") or {}
        if on_base.get("ran"):
            lines += [f"**The change's new tests on the base commit's code:** {on_base['summary']}."
                      + ("" if on_base["fails_without_the_change"] else
                         " **They pass without the change too, so they may not test it.** A reviewer "
                         "should check that each new test fails before the change.")]
        elif on_base:
            lines += [f"**The change's new tests on the base commit's code:** {on_base['summary']}."]
        for check in tests.get("harness") or []:
            lines += [f"**The base commit's harness check `{check['name']}`:** "
                      f"{'passed' if check['ok'] else 'FAILED'} ({check['summary']}, {check.get('seconds', 0)} s)."]
        if tests.get("isolation"):
            lines += ["", f"**Where it ran:** {tests['isolation']}."]
    front = report.get("frontend") or {}
    if front:
        from agent_runtime import admin_frontend

        lines += ["", f"**Frontend (stage 214):** {admin_frontend.summary(front)}."]
        if front.get("where"):
            lines += [f"Where it ran: {front['where']}. The base's tsconfig, package.json and check "
                      "files were put back over the change first."]
    rewritten = report.get("tests_rewritten") or {}
    if rewritten.get("modified") or rewritten.get("deleted"):
        excused = _excused(tests) if tests else []
        lines += ["", "**Tests this change rewrote: a person must review them before merging.** The "
                  "base's version of each still ran. A failure in one of these files was not counted "
                  "against the grade, because the change says the test was wrong; that is the "
                  "reviewer's call."]
        lines += [f"- modified: `{p}`" for p in rewritten.get("modified") or []]
        lines += [f"- deleted: `{p}`" for p in rewritten.get("deleted") or []]
        if excused:
            lines += ["", "The base's tests that fail on this change, all in those files:"]
            lines += [f"- {t}" for t in excused[:30]]
        elif tests and not tests.get("skipped"):
            lines += ["", "None of the base's tests in those files fails on this change."]
    on_base = ((tests.get("base_suite") or {}).get("fail_on_base_too") or []) if tests else []
    if on_base:
        lines += ["", "**The base's tests that fail on the base commit too, where the grade runs** "
                  "(stage 259). They fail without the change: either the base is not green where the "
                  "grade runs, or the change was asked to fix them and did not. They still count:"]
        lines += [f"- {t}" for t in on_base[:30]]
    lines += ["", "The branch's own code runs when the tests import it, so a package could behave "
              "differently under test. Read the package."]
    return "\n".join(lines)


__all__ = ["ARCH_DOC", "GateError", "reach", "package_reach", "junit_key", "read_junit", "PACKAGES_DIR", "PACKAGE_TESTS_DIR", "PROTECTED", "changes",
           "classify", "core_path_reason", "core_reach", "core_reasons", "doc_verdict", "GUARD_TESTS", "HELD", "held_label", "held_paths", "is_own_test", "is_test_file", "own_tests", "review_notes", "rewritten_tests", "scope_reasons", "UNGRADED", "container_runner", "default_runner", "doc_rule", "engine_can_act", "failing", "findings", "gate", "grading_user",
           "local_runner", "parse_pytest", "prepare_tree",
           "protected_label", "render", "run_tests", "run_watched", "scrubbed_env"]
