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
   reported; they have to pass, and they are not the grade.

What this does NOT defend against: the branch's own code runs when the tests import it, so a
package could behave differently under test. Scope keeps that code to one reviewed directory, the
report says so, and a person merges. The run uses an environment with every credential-shaped
variable removed; the admin run (a later stage) gives it a container with no network.

``gate()`` returns a report; ``render()`` turns it into the text attached to the pull request.
"""
from __future__ import annotations

import fnmatch
import logging
import os
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

PACKAGES_DIR = "agent_runtime/plugins/packages"
PACKAGE_TESTS_DIR = "rag_pipeline/tests/plugin_packages"
ARCH_DOC = "docs/agent-architecture-changes.md"
_PACKAGE_ID = re.compile(r"^[a-z][a-z0-9_]{1,40}$")

#: Whose review a path needs, whatever the scope. First match wins.
PROTECTED: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("the admin gate", ("agent_runtime/admin_gate.py", "agent_runtime/admin_*.py", "api/admin_routes.py")),
    ("identity", ("agent_runtime/identity.py", "gateway/signin.py")),
    ("deployment mode", ("agent_runtime/deployment_mode.py", "agent_runtime/platform_endpoints.py")),
    ("thread scoping", ("agent_runtime/thread_scope.py",)),
    ("the sandbox", ("agent_runtime/code_execution.py", "agent_runtime/sandboxed_*.py", "sandbox/*",
                     "gateway/code_exec/*", "gateway/egress/*", "agent_runtime/fork_safe.py")),
    ("the answer checks", ("agent_runtime/answer_checks.py", "agent_runtime/supervisor/graph.py",
                           "agent_runtime/turn_verdict.py", "agent_runtime/claim_checker.py",
                           "gateway/checks.py")),
    ("the harness", ("gis_harness/*", "dsh_proof/*")),
    ("the tests", ("rag_pipeline/tests/*", "tests/*", "conftest.py", "*/conftest.py")),
    ("CI", (".github/*",)),
    # What a deployment runs and how it is kept up: the plugin profiles (stage 153), the watchdog.
    ("the deployment", ("deploy/*",)),
    ("the dependency lock", ("constraints.txt", "requirements.txt", "*/requirements*.txt",
                             "Dockerfile*", "*/Dockerfile*", "docker-compose*.yml")),
    ("the plugin host", ("agent_runtime/plugins/*.py",)),
    ("the gateway", ("gateway/*",)),
)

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


def protected_label(path: str) -> Optional[str]:
    if path.startswith(PACKAGES_DIR + "/") and path.count("/") > PACKAGES_DIR.count("/") + 1:
        return None                      # inside a plugin package: not the plugin host
    for label, patterns in PROTECTED:
        if any(fnmatch.fnmatch(path, pat) for pat in patterns):
            return label
    return None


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


# --- 3: the record of why -----------------------------------------------------------------------

def doc_rule(repo: Path, base: str, head: str, changed: Sequence[Dict[str, str]]) -> Dict[str, Any]:
    """``{ok, added, removed, reason}``: a change under ``agent_runtime/`` needs lines added to the
    architecture doc, and may not remove or rewrite what is there."""
    touches_runtime = any(r["path"].startswith("agent_runtime/") for r in changed)
    added = removed = 0
    if any(r["path"] == ARCH_DOC for r in changed):
        stat = _git(repo, "diff", "--numstat", base, head, "--", ARCH_DOC).split()
        if len(stat) >= 2 and stat[0].isdigit() and stat[1].isdigit():
            added, removed = int(stat[0]), int(stat[1])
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


def prepare_tree(repo: Path, base: str, head: str, package: Optional[str], dest: Path) -> Dict[str, Any]:
    """A checkout of ``head`` at ``dest`` whose grading files are the BASE commit's.

    Restores each grader directory from base (files the branch changed or deleted come back, files
    it added go, except the package's own tests), and removes any steering file the base does not
    have. Returns what was put back and taken away, for the report."""
    _git(repo, "worktree", "add", "--detach", str(dest), head)
    keep_prefix = f"{PACKAGE_TESTS_DIR}/{package}/" if package else None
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
            if keep_prefix and path.startswith(keep_prefix):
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
    return {"restored_from_base": sorted(set(restored)), "removed": sorted(set(removed))}


_SUMMARY = re.compile(r"(\d+) (passed|failed|error|errors|skipped|deselected|xfailed|xpassed)")


def parse_pytest(output: str, returncode: int) -> Dict[str, Any]:
    counts = {"passed": 0, "failed": 0, "errors": 0, "skipped": 0}
    tail = [ln for ln in output.strip().splitlines() if ln.strip()][-1:] or [""]
    for number, word in _SUMMARY.findall(tail[0]):
        key = "errors" if word.startswith("error") else word
        if key in counts:
            counts[key] = int(number)
    failing = [ln.split(" ", 1)[1].split(" - ")[0].strip() for ln in output.splitlines()
               if ln.startswith(("FAILED ", "ERROR "))][:40]
    ok = returncode == 0 and counts["failed"] == 0 and counts["errors"] == 0 and counts["passed"] > 0
    return {**counts, "ok": ok, "returncode": returncode, "failing": failing,
            "summary": tail[0].strip("= ")[:200]}


#: A way to run ``python <argv>`` in a prepared tree: ``(returncode, output)``.
Runner = Callable[[Path, List[str], int], Tuple[int, str]]

PYTEST = ["-m", "pytest"]
PYTEST_FLAGS = ["-q", "-p", "no:cacheprovider", "-rfE", "--no-header"]

#: Offline harness checks the grade runs beside the tests (stage 170), as ``(name, module file,
#: argv)``. The base commit's harness and fixtures are what run (``gis_harness`` is a grader
#: directory, restored from the base), on the branch's code, with no model and no network.
#: ``validators_bench --fixtures --check`` replays every validation check over recorded turns and
#: fails when the result differs from the committed ``expected.md``, as CI does.
HARNESS_CHECKS: Tuple[Tuple[str, str, List[str]], ...] = (
    ("validators_bench", "gis_harness/validators_bench.py",
     ["-m", "gis_harness.validators_bench", "--fixtures", "--check"]),
)

IMAGE_ENV = "AGENT_ADMIN_TEST_IMAGE"


def local_runner(tree: Path, argv: List[str], timeout: int) -> Tuple[int, str]:
    """``python <argv>`` inside ``tree`` with this interpreter and a scrubbed environment. The
    branch's code runs in this process's container, with its network: for a developer's machine
    (local mode), not a deployment."""
    from agent_runtime import fork_safe

    env = scrubbed_env({"PYTHONPATH": str(tree), "PYTHONDONTWRITEBYTECODE": "1"})
    try:
        done = fork_safe.run([sys.executable, *argv], cwd=str(tree), env=env, capture_output=True,
                             text=True, timeout=timeout)
    except Exception as exc:  # noqa: BLE001 - a timeout or a start failure is a failed run
        return 124, f"the run did not finish: {type(exc).__name__}: {exc}"
    return done.returncode, (done.stdout or "") + (done.stderr or "")[-2000:]


USER_ENV = "AGENT_ADMIN_TEST_USER"
DEFAULT_TEST_USER = "1000:1000"


def grading_user(tree: Path) -> str:
    """``uid:gid`` the grading container runs as, owning ``tree`` (stage 170).

    The tree is made by whoever runs the gate, root on a deployment (agent-api runs as root), and
    the image's own user (uid 1000) could not write it: on the prototype server a valid change
    failed 21 base tests on "Permission denied: '/work/agent_chat_files'", which pass when the
    tree is owned by the user the tests run as. So a root gate hands the tree to an unprivileged
    user (``AGENT_ADMIN_TEST_USER``, default 1000:1000) and runs the container as that user; any
    other gate runs it as itself, which already owns the tree. The container never runs as root."""
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        user = (os.getenv(USER_ENV) or DEFAULT_TEST_USER).strip()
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


def container_argv(image: str, tree: Path, argv: List[str], name: str,
                   user: Optional[str] = None) -> List[str]:
    """``docker run`` argv for one grading run: the agent's own image (its interpreter and
    packages), the tree as /work, **no network**, nothing else of the host (stage 170). The branch's
    code runs when the tests import it; here it can reach nothing."""
    return [
        "docker", "run", "--rm", "--init", "--name", name,
        "--network", "none",
        "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
        "--read-only", "--tmpfs", "/tmp:rw,size=1g,exec",
        "--pids-limit", os.getenv("AGENT_ADMIN_TEST_PIDS", "1024"),
        "--memory", os.getenv("AGENT_ADMIN_TEST_MEMORY", "6g"),
        "--cpus", os.getenv("AGENT_ADMIN_TEST_CPUS", "4"),
        "--env", "HOME=/tmp", "--env", "MPLCONFIGDIR=/tmp", "--env", "PYTHONPATH=/work",
        "--env", "PYTHONDONTWRITEBYTECODE=1",
        "-v", f"{tree}:/work:rw", "--workdir", "/work",
        *(["--user", user] if user else []),
        "--entrypoint", "python", image, *argv,
    ]


def container_runner(image: str) -> Runner:
    """A runner that grades in a fresh container of ``image`` with no network."""
    from agent_runtime import fork_safe

    def run(tree: Path, argv: List[str], timeout: int) -> Tuple[int, str]:
        name = f"admin-gate-{os.urandom(6).hex()}"
        try:
            user = grading_user(tree)
            done = fork_safe.run(container_argv(image, tree, argv, name, user), capture_output=True,
                                 text=True, timeout=timeout + 30)
        except Exception as exc:  # noqa: BLE001 - a timeout or a start failure is a failed run
            fork_safe.run(["docker", "kill", name], capture_output=True)
            return 124, f"the run did not finish: {type(exc).__name__}: {exc}"
        return done.returncode, (done.stdout or "") + (done.stderr or "")[-2000:]

    return run


def default_runner() -> Tuple[Runner, str]:
    """The runner a grade uses and how isolated it is: a container with no network when
    ``AGENT_ADMIN_TEST_IMAGE`` names the image, else this process."""
    image = (os.getenv(IMAGE_ENV) or "").strip()
    if image:
        return container_runner(image), f"a container of {image} with no network"
    return local_runner, "this process, with credentials removed and its network (not isolated)"


def run_tests(repo: Path, base: str, head: str, package: Optional[str], *,
              targets: Sequence[str] = DEFAULT_TARGETS, runner: Optional[Runner] = None,
              timeout: int = 3600, work_root: Optional[Path] = None,
              harness: bool = True) -> Dict[str, Any]:
    """The base commit's suite on the branch's code, the package's own tests beside it, and the
    base commit's offline harness checks. ``work_root`` is where the tree is made: for a container
    runner it must be a path the Docker host sees by the same name (the shared work root)."""
    isolation = "as given by the caller"
    if runner is None:
        runner, isolation = default_runner()
    if work_root is not None:
        Path(work_root).mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="admin-gate-", dir=str(work_root) if work_root else None))
    tree = work / "tree"
    out: Dict[str, Any] = {"isolation": isolation}
    try:
        out["prepared"] = prepare_tree(repo, base, head, package, tree)
        own_dir = f"{PACKAGE_TESTS_DIR}/{package}" if package else None
        base_targets = [t for t in targets if (tree / t).exists()]
        args = list(base_targets) + ([f"--ignore={own_dir}"] if own_dir else [])
        started = time.monotonic()
        code, text = runner(tree, [*PYTEST, *args, *PYTEST_FLAGS], timeout)
        out["base_suite"] = {**parse_pytest(text, code), "seconds": round(time.monotonic() - started, 1),
                             "targets": base_targets}
        if own_dir and (tree / own_dir).is_dir() and any((tree / own_dir).rglob("test_*.py")):
            started = time.monotonic()
            code, text = runner(tree, [*PYTEST, own_dir, *PYTEST_FLAGS], timeout)
            out["own_tests"] = {**parse_pytest(text, code), "seconds": round(time.monotonic() - started, 1)}
        else:
            out["own_tests"] = {"ok": False, "passed": 0, "failed": 0, "errors": 0,
                                "summary": "the change has no tests of its own"}
        out["harness"] = []
        for name, module_file, argv in (HARNESS_CHECKS if harness else ()):
            if not (tree / module_file).is_file():
                continue                  # a base without that harness: nothing to run
            started = time.monotonic()
            code, text = runner(tree, list(argv), timeout)
            lines = [ln for ln in text.strip().splitlines() if ln.strip()]
            out["harness"].append({"name": name, "ok": code == 0, "returncode": code,
                                   "summary": (lines[-1] if lines else "")[:200],
                                   "seconds": round(time.monotonic() - started, 1)})
    finally:
        try:
            _git(repo, "worktree", "remove", "--force", str(tree), check=False)
        finally:
            shutil.rmtree(work, ignore_errors=True)
    return out


# --- the gate -----------------------------------------------------------------------------------

def gate(repo: Any, base: str, head: str, *, scope: str = "plugin", run: bool = True,
         targets: Sequence[str] = DEFAULT_TARGETS, runner: Optional[Runner] = None,
         timeout: int = 3600, work_root: Optional[Path] = None, harness: bool = True) -> Dict[str, Any]:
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
    if not changed:
        reasons.append("the change is empty")
    if scope == "plugin" and found["scope"] != "plugin":
        if len(found["packages"]) > 1:
            reasons.append("the change touches more than one plugin package: " + ", ".join(found["packages"]))
        elif not found["packages"] and changed:
            reasons.append("the change touches no plugin package")
        if found["outside"]:
            reasons.append("outside the plugin scope: " + ", ".join(found["outside"][:12])
                           + ("…" if len(found["outside"]) > 12 else ""))
    report["doc"] = doc_rule(repo, base, head, changed)
    if not report["doc"]["ok"]:
        reasons.append(report["doc"]["reason"])
    if run and not reasons:
        report["tests"] = run_tests(repo, base, head, found["package"], targets=targets, runner=runner,
                                    timeout=timeout, work_root=work_root, harness=harness)
        suite, own = report["tests"]["base_suite"], report["tests"]["own_tests"]
        if not suite["ok"]:
            reasons.append("the base commit's suite does not pass on this change: " + suite["summary"])
        if not own["ok"]:
            reasons.append("the change's own tests: " + own["summary"])
        for check in report["tests"].get("harness") or []:
            if not check["ok"]:
                reasons.append(f"the base commit's harness check {check['name']} does not pass on this "
                               f"change: {check['summary']}")
    elif run:
        report["tests"] = {"skipped": "the change failed the gate before the tests"}
    report["verdict"] = "pass" if not reasons else "fail"
    return report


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
    if report.get("protected"):
        lines += ["", "**Protected paths touched (each needs its owner's review):**"]
        lines += [f"- {label}: {', '.join(paths[:8])}" for label, paths in sorted(report["protected"].items())]
    doc = report.get("doc") or {}
    lines += ["", f"**Architecture entry:** {'present' if doc.get('ok') and doc.get('added') else 'missing or invalid'}"
              f" ({doc.get('added', 0)} line(s) added, {doc.get('removed', 0)} removed)"]
    tests = report.get("tests") or {}
    if tests.get("skipped"):
        lines += ["", f"**Tests:** not run ({tests['skipped']})."]
    elif tests:
        suite, own, prep = tests["base_suite"], tests["own_tests"], tests.get("prepared") or {}
        lines += ["", "**The base commit's suite, run on this change's code:** "
                  f"{suite['summary']} ({suite.get('seconds', 0)} s)."]
        if suite.get("failing"):
            lines += [f"- {t}" for t in suite["failing"][:15]]
        if prep.get("restored_from_base") or prep.get("removed"):
            lines += ["", "Grading files this change had altered, put back to the base commit's "
                      "before the run: " + (", ".join((prep.get("restored_from_base") or []) + (prep.get("removed") or [])) or "none")]
        lines += ["", f"**The change's own tests:** {own['summary']}. They have to pass and are not the grade."]
        for check in tests.get("harness") or []:
            lines += [f"**The base commit's harness check `{check['name']}`:** "
                      f"{'passed' if check['ok'] else 'FAILED'} ({check['summary']}, {check.get('seconds', 0)} s)."]
        if tests.get("isolation"):
            lines += ["", f"**Where it ran:** {tests['isolation']}."]
    lines += ["", "The branch's own code runs when the tests import it, so a package could behave "
              "differently under test. Read the package."]
    return "\n".join(lines)


__all__ = ["ARCH_DOC", "GateError", "PACKAGES_DIR", "PACKAGE_TESTS_DIR", "PROTECTED", "changes",
           "classify", "container_argv", "container_runner", "default_runner", "doc_rule", "gate", "grading_user",
           "local_runner", "parse_pytest", "prepare_tree",
           "protected_label", "render", "run_tests", "scrubbed_env"]
