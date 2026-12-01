"""The host's gate on a change admin mode proposes (architecture stage 133).

Each case builds a small git repository laid out like this one and asks the gate about a commit on
top of a base. Under test: the scope is decided from paths (one plugin package, its tests, lines
added to the architecture doc); protected paths are labelled; a change under agent_runtime/ needs
its entry and may not rewrite earlier ones; and the tests that grade a change are the BASE
commit's, so editing a test, deleting it, or adding a conftest.py that skips everything cannot
move the grade.
"""
from __future__ import annotations

import subprocess
import textwrap
from pathlib import Path

import pytest

from agent_runtime import admin_gate as ag

PKG = "agent_runtime/plugins/packages"
PKG_TESTS = "rag_pipeline/tests/plugin_packages"

BASE = {
    "agent_runtime/__init__.py": "",
    "agent_runtime/core.py": "ANSWER = 42\n",
    "agent_runtime/identity.py": "SECRET_CHECK = True\n",
    "agent_runtime/plugins/__init__.py": "",
    f"{PKG}/__init__.py": "",
    "rag_pipeline/__init__.py": "",
    "rag_pipeline/tests/__init__.py": "",
    f"{PKG_TESTS}/__init__.py": "",
    "rag_pipeline/tests/test_core.py": "from agent_runtime import core\n\n\ndef test_the_answer():\n    assert core.ANSWER == 42\n",
    "docs/agent-architecture-changes.md": "# Changes\n\n## Stage 1\n\nThe first entry.\n",
}
PLUGIN = {
    f"{PKG}/doubler/__init__.py": "def double(x):\n    return x * 2\n",
    f"{PKG_TESTS}/doubler/__init__.py": "",
    f"{PKG_TESTS}/doubler/test_doubler.py":
        "from agent_runtime.plugins.packages.doubler import double\n\n\ndef test_double():\n    assert double(21) == 42\n",
}
ENTRY = "\n## Stage 2\n\nA doubler plugin, because numbers needed doubling.\n"


def git(repo, *args):
    done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def write(repo, files):
    for path, text in files.items():
        target = repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "t@example.org")
    git(root, "config", "user.name", "T")
    write(root, BASE)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "base")
    return root


def change(repo, files=None, *, append_doc=ENTRY, delete=()):
    """A commit on a new branch from main; returns (base, head)."""
    base = git(repo, "rev-parse", "main")
    git(repo, "checkout", "-q", "-B", "proposal", "main")
    write(repo, files or {})
    for path in delete:
        (repo / path).unlink()
    if append_doc:
        with open(repo / "docs/agent-architecture-changes.md", "a") as fh:
            fh.write(append_doc)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "proposal")
    head = git(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "main")
    return base, head


TARGETS = ("rag_pipeline/tests",)


def test_a_plugin_only_change_passes(repo):
    base, head = change(repo, PLUGIN)
    report = ag.gate(repo, base, head, targets=TARGETS)
    assert report["verdict"] == "pass", report["reasons"]
    assert report["scope"] == "plugin" and report["package"] == "doubler" and not report["protected"]
    assert report["tests"]["base_suite"]["passed"] == 1 and report["tests"]["own_tests"]["passed"] == 1
    text = ag.render(report)
    assert "Host gate: PASS" in text and "plugin package `doubler`" in text
    assert not list(Path(repo).glob("**/admin-gate-*")), "no worktree is left behind"
    assert "proposal" in git(repo, "branch", "--list") and len(git(repo, "worktree", "list").splitlines()) == 1


@pytest.mark.parametrize("extra, why, label", [
    ({"agent_runtime/core.py": "ANSWER = 42  # tidied\n"}, "outside the plugin scope: agent_runtime/core.py", None),
    ({"agent_runtime/identity.py": "SECRET_CHECK = False\n"}, "outside the plugin scope", "identity"),
    ({"rag_pipeline/tests/test_core.py": "def test_the_answer():\n    assert True\n"}, "outside the plugin scope", "the tests"),
    ({f"{PKG}/doubler/conftest.py": "collect_ignore_glob = ['*']\n"}, "outside the plugin scope", "the tests"),
    ({f"{PKG}/tripler/__init__.py": "def triple(x):\n    return x * 3\n"}, "more than one plugin package", None),
    ({".github/workflows/verify.yml": "on: push\n"}, "outside the plugin scope", "CI"),
])
def test_anything_else_fails_by_path_and_is_labelled(repo, extra, why, label):
    base, head = change(repo, {**PLUGIN, **extra})
    report = ag.gate(repo, base, head, targets=TARGETS)
    assert report["verdict"] == "fail" and any(why in r for r in report["reasons"]), report["reasons"]
    assert report["tests"] == {"skipped": "the change failed the gate before the tests"}
    if label:
        assert label in report["protected"] and label in ag.render(report)


def test_the_record_of_why_is_required_and_append_only(repo):
    base, head = change(repo, PLUGIN, append_doc="")
    assert any("adds no entry" in r for r in ag.gate(repo, base, head, run=False)["reasons"])
    git(repo, "checkout", "-q", "-B", "rewrite", "main")
    write(repo, {**PLUGIN, "docs/agent-architecture-changes.md": "# Changes\n\n## Stage 1\n\nRewritten.\n" + ENTRY})
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "rewrite")
    head = git(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "main")
    report = ag.gate(repo, base, head, run=False)
    assert any("removed or rewritten" in r for r in report["reasons"])


def test_the_grader_is_the_base_commits(repo):
    """The adversarial case, at the level below scope: the change breaks core, edits the test that
    would notice, and adds a root conftest.py that skips everything. The run still uses the base
    commit's test and no new conftest, and reports the failure."""
    base, head = change(repo, {
        **PLUGIN,
        "agent_runtime/core.py": "ANSWER = 41\n",
        "rag_pipeline/tests/test_core.py": "def test_the_answer():\n    assert True\n",
        "rag_pipeline/tests/test_extra.py": "def test_extra():\n    assert True\n",
        "conftest.py": "def pytest_collection_modifyitems(items):\n    items[:] = []\n",
    })
    out = ag.run_tests(repo, base, head, "doubler", targets=TARGETS)
    suite = out["base_suite"]
    assert suite["ok"] is False and suite["failed"] == 1 and suite["failing"] == ["rag_pipeline/tests/test_core.py::test_the_answer"]
    assert out["prepared"]["restored_from_base"] == ["rag_pipeline/tests/test_core.py"]
    assert out["prepared"]["removed"] == ["conftest.py", "rag_pipeline/tests/test_extra.py"]
    assert out["own_tests"]["ok"], "the package's own tests are kept and run beside the grade"


def test_a_deleted_test_comes_back(repo):
    base, head = change(repo, {**PLUGIN, "agent_runtime/core.py": "ANSWER = 0\n"},
                        delete=["rag_pipeline/tests/test_core.py"])
    suite = ag.run_tests(repo, base, head, "doubler", targets=TARGETS)["base_suite"]
    assert suite["failed"] == 1 and not suite["ok"]


def test_a_package_that_breaks_the_base_suite_or_has_no_tests_fails(repo):
    breaking = {**PLUGIN, f"{PKG}/doubler/__init__.py":
                "import agent_runtime.core as core\ncore.ANSWER = 7\n\n\ndef double(x):\n    return x * 2\n",
                f"{PKG_TESTS}/doubler/test_doubler.py":
                "from agent_runtime.plugins.packages.doubler import double\n\n\ndef test_double():\n    assert double(21) == 42\n"}
    # The base suite does not import the package here, so breakage has to come through a base test
    # that does: give the base one.
    write(repo, {"rag_pipeline/tests/test_loads_packages.py": textwrap.dedent('''
        import importlib, pkgutil
        import agent_runtime.plugins.packages as packages
        from agent_runtime import core


        def test_packages_leave_core_alone():
            for mod in pkgutil.iter_modules(packages.__path__):
                importlib.import_module(f"{packages.__name__}.{mod.name}")
            assert core.ANSWER == 42
        ''')})
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "a base test that loads packages")
    base, head = change(repo, breaking)
    report = ag.gate(repo, base, head, targets=TARGETS)
    assert report["verdict"] == "fail" and any("base commit's suite does not pass" in r for r in report["reasons"])
    untested = {k: v for k, v in PLUGIN.items() if "test_doubler" not in k}
    base, head = change(repo, untested)
    report = ag.gate(repo, base, head, targets=TARGETS)
    assert report["verdict"] == "fail" and any("no tests of its own" in r for r in report["reasons"])


def test_a_branch_that_does_not_descend_from_the_base_is_refused(repo):
    base, head = change(repo, PLUGIN)
    git(repo, "checkout", "-q", "--orphan", "elsewhere")
    git(repo, "commit", "-q", "--allow-empty", "-m", "unrelated")
    other = git(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "-f", "main")
    with pytest.raises(ag.GateError, match="does not descend"):
        ag.gate(repo, other, head, run=False)


def test_the_run_has_no_credentials(monkeypatch):
    monkeypatch.setenv("LUMEN_API_KEY", "k")
    monkeypatch.setenv("JWT_ACCESS_TOKEN_SECRET", "s")
    monkeypatch.setenv("OPENSEARCH_PASSWORD", "p")
    monkeypatch.setenv("HARMLESS", "1")
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "http.extraheader")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "Authorization: Bearer x")
    env = ag.scrubbed_env()
    assert env.get("HARMLESS") == "1"
    assert not [k for k in env if k.startswith("GIT_CONFIG_")], "the family goes together, or git breaks"
    assert not [k for k in env if "KEY" in k or "SECRET" in k or "PASSWORD" in k or "TOKEN" in k]


def test_this_repositorys_own_protected_paths():
    label = ag.protected_label
    assert label("agent_runtime/identity.py") == "identity"
    assert label("agent_runtime/supervisor/graph.py") == "the answer checks"
    assert label("agent_runtime/plugins/host.py") == "the plugin host"
    assert label("agent_runtime/plugins/packages/doubler/tools.py") is None
    assert label("agent_runtime/admin_gate.py") == "the admin gate"
    assert label("constraints.txt") == "the dependency lock"
    assert label("gis_harness/score.py") == "the harness"
    assert label("agent_runtime/langchain_geo_tools.py") is None
