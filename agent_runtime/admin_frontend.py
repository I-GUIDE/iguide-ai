"""The admin gate's grade of the frontend (architecture stage 214).

Until this stage every path under ``map-ui-prototype/`` was refused, because the grading image had
no Node toolchain. This module grades a frontend change the way ``admin_gate`` grades Python:

- **The base's checks, in the base's version.** The base commit's type-check settings
  (``tsconfig*.json``), its ``package.json`` and every check file (``src/**/*.check.ts``,
  ``scripts/check-*.mjs``) are put back over the change before anything runs. Then ``tsc`` and each
  of the base's ``check:*`` scripts run on the change's code. A change cannot loosen the type check
  or weaken a check to pass.
- **Checks of its own.** A change to frontend code (``.ts``/``.tsx`` under ``src/``) brings a
  check: a check file wired to a new ``check:*`` script, or a rewritten check file. These run in
  the change's own version.
- **A rewritten check is reviewed.** Its base version still runs, and a failure there is listed
  as excused rather than counted, as a rewritten Python test is (stage 190). The change's
  version has to pass.
- **No new packages.** The grading image holds the packages of one ``package-lock.json``, so a
  change to dependencies, the lock or install settings is refused for a person to make. If the
  base's lock is not the one the image was built from, nothing runs and the grade says to
  rebuild.

``AGENT_ADMIN_FRONTEND_IMAGE`` names the image (``deploy/admin-frontend.Dockerfile``). Each command
runs in a fresh container with no network, no capabilities and a read-only tree, so code under
test cannot change what a later check reads. ``local`` uses this checkout's ``node_modules``
and this machine's node, in local mode only. Unset, the frontend stays refused, as before.

- **The page.** It is built, and where a browser is configured it is opened: it is given a fixed answer
  to draw, and every section of it is opened (``admin_browser``, stage 350). What breaks of the base's
  page too is not the change's.

What a changed page does with the changed agent is not graded. The engine opens it on that agent, and
an admin uses it before it is merged (``build_page`` builds it for both, in the same place).
"""
from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
import shlex
import shutil
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from agent_runtime import admin_gate

FRONTEND = "map-ui-prototype"
IMAGE_ENV = "AGENT_ADMIN_FRONTEND_IMAGE"
APP = "/opt/frontend/app"
MODULES = "/opt/frontend/node_modules"
LOCK = "package-lock.json"
TSC = "tsc --noEmit -p ."
CHECK_TIMEOUT_S = 300
BUILD_TIMEOUT_S = 300
TAIL = 3000

#: Paths a frontend change may not touch, and why.
REFUSED: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("a dependency or install setting: the grading image holds the base's packages, so a person "
     "changes them and rebuilds it", ("package-lock.json", ".npmrc", "yarn.lock", "pnpm-lock.yaml")),
    ("the type check's settings, which grade every frontend change", ("tsconfig*.json",)),
    ("installed packages", ("node_modules/*",)),
)
CHECK_FILES: Tuple[str, ...] = ("src/*.check.ts", "scripts/check-*.mjs")
_CHECK_REF = re.compile(r"(?:src/[\w./-]+?\.check\.ts|scripts/check-[\w.-]+\.mjs)")


def is_check_file(rel: str) -> bool:
    return any(fnmatch.fnmatch(rel, p) for p in CHECK_FILES)


def is_code(rel: str) -> bool:
    return rel.startswith("src/") and rel.endswith((".ts", ".tsx")) and not is_check_file(rel)


def path_reason(rel: str, status: str) -> Optional[str]:
    """Why ``rel`` (relative to the frontend) may not change, or None."""
    name = rel.rsplit("/", 1)[-1]
    for why, patterns in REFUSED:
        if any(fnmatch.fnmatch(rel, p) or fnmatch.fnmatch(name, p) and "/" not in p for p in patterns):
            return f"{FRONTEND}/{rel}: {why}"
    return None


def _scripts(pkg: Dict[str, Any]) -> Dict[str, str]:
    scripts = pkg.get("scripts")
    return {str(k): str(v) for k, v in scripts.items()} if isinstance(scripts, dict) else {}


def checks_of(pkg: Dict[str, Any]) -> Dict[str, str]:
    return {k: v for k, v in _scripts(pkg).items() if k.startswith("check:")}


def files_of(command: str) -> List[str]:
    """The check files a ``check:*`` command names."""
    return sorted(set(_CHECK_REF.findall(command)))


def _load(text: Any) -> Optional[Dict[str, Any]]:
    try:
        out = json.loads(text.decode("utf-8") if isinstance(text, bytes) else text)
    except (ValueError, UnicodeDecodeError):
        return None
    return out if isinstance(out, dict) else None


def package_reasons(base_text: Any, head_text: Any) -> List[str]:
    """Why the change's ``package.json`` is refused: anything but added ``check:*`` scripts."""
    base, head = _load(base_text), _load(head_text)
    if head is None:
        return [f"{FRONTEND}/package.json: not a JSON object"]
    if base is None:
        return []
    reasons: List[str] = []
    other = sorted(k for k in set(base) | set(head) if k != "scripts" and base.get(k) != head.get(k))
    if other:
        reasons.append(f"{FRONTEND}/package.json: changes {', '.join(other)}; dependencies and settings are "
                       "a person's to change, because the grading image holds the base's packages")
    bs, hs = _scripts(base), _scripts(head)
    for name in sorted(set(bs) | set(hs)):
        if name in bs and bs[name] != hs.get(name):
            what = "removes" if name not in hs else "changes"
            if name.startswith("check:"):
                reasons.append(f"{FRONTEND}/package.json: {what} the base's {name}; add a new check instead")
            else:
                reasons.append(f"{FRONTEND}/package.json: {what} the script {name}; only new check:* "
                               "scripts may be added")
        elif name not in bs and not name.startswith("check:"):
            reasons.append(f"{FRONTEND}/package.json: adds the script {name}; only new check:* scripts may be added")
    return reasons


def _runs(rel: str, commands: Sequence[str]) -> bool:
    """A check file a command runs: named in it, or beside a file it names (imported by it)."""
    for cmd in commands:
        for f in files_of(cmd):
            if f == rel or f.rsplit("/", 1)[0] == rel.rsplit("/", 1)[0]:
                return True
    return False


def own_check_reason(changed: Sequence[Dict[str, str]], base_text: Any, head_text: Any) -> Optional[str]:
    """Why a change to frontend code lacks a check of its own, or None. ``changed`` is relative to
    the frontend."""
    if not any(is_code(r["path"]) and r["status"] != "D" for r in changed):
        return None
    base, head = _load(base_text) or {}, _load(head_text) or {}
    base_checks, head_checks = checks_of(base), checks_of(head)
    new_cmds = [v for k, v in head_checks.items() if k not in base_checks]
    for r in changed:
        if not is_check_file(r["path"]) or r["status"] == "D":
            continue
        if r["status"] == "M" and _runs(r["path"], head_checks.values()):
            return None
        if r["status"] == "A" and new_cmds and _runs(r["path"], new_cmds):
            return None
    return (f"a change to {FRONTEND}/src code brings a check of its own: a src/**/*.check.ts run by a new "
            "check:* script in package.json, or a rewritten check file that a check:* script runs")


def reasons(changed: Sequence[Dict[str, str]], read_base, read_head) -> List[str]:
    """The frontend rules that need the files: ``package.json`` and the change's own check.
    ``changed`` is the whole change's rows; ``read_*`` read a repository path's bytes (b"" when
    absent)."""
    front = [{"path": r["path"][len(FRONTEND) + 1:], "status": r["status"]}
             for r in changed if r["path"].startswith(FRONTEND + "/")]
    if not front:
        return []
    out: List[str] = []
    base_pkg, head_pkg = read_base(f"{FRONTEND}/package.json"), read_head(f"{FRONTEND}/package.json")
    if any(r["path"] == "package.json" for r in front):
        out.extend(package_reasons(base_pkg, head_pkg))
    why = own_check_reason(front, base_pkg, head_pkg)
    if why:
        out.append(why)
    return out


# --- runners ----------------------------------------------------------------------------------

class LocalRunner:
    """This machine's node and a checkout's ``node_modules`` (local mode only): the tree's parent
    gets a ``node_modules`` link, which node, esbuild and tsc find by walking up."""

    isolation = "this machine's node, not isolated (local mode)"

    def __init__(self, modules: Path) -> None:
        self.modules = Path(modules).resolve()

    def lock_digest(self) -> Optional[str]:
        lock = self.modules.parent / LOCK
        return hashlib.sha256(lock.read_bytes()).hexdigest() if lock.is_file() else None

    def run(self, tree: Path, command: str, timeout: int, out: Optional[Path] = None) -> Tuple[int, str]:
        """``command`` in ``tree``: how it ended and the end of what it said. It may write to ``out``,
        which it finds in ``PAGE_OUT``."""
        link = tree.parent / "node_modules"
        if not link.exists():
            link.symlink_to(self.modules, target_is_directory=True)
        env = admin_gate.scrubbed_env({"PATH": f"{self.modules / '.bin'}{os.pathsep}{os.environ.get('PATH', '')}",
                                       "PAGE_OUT": str(out or "")})
        try:
            code, out, err = admin_gate.run_watched(["sh", "-c", command], timeout, cwd=str(tree), env=env)
        except Exception as exc:  # noqa: BLE001 - a timeout or a start failure is a failed check
            return 124, f"the check did not finish: {type(exc).__name__}: {exc}"
        return code, (out + err)[-TAIL:]


class ContainerRunner:
    """A fresh container of the grading image per command: no network, no capabilities, the tree
    read-only at ``APP``, its ``node_modules`` a scratch mount for esbuild's output."""

    def __init__(self, image: str) -> None:
        self.image = image
        self.isolation = f"a container of {image} with no network"

    def argv(self, tree: Path, command: str, name: str, out: Optional[Path] = None) -> List[str]:
        user = (os.getenv("AGENT_ADMIN_TEST_USER") or "1000:1000").strip()
        # What it writes is this process's to read, so the folder goes to the user it runs as.
        written = [] if out is None else ["-v", f"{out}:/page:rw", "--env", "PAGE_OUT=/page"]
        user = user if out is None else admin_gate.grading_user(out)
        return [
            "docker", "run", "--rm", "--init", "--name", name, "--label", f"{admin_gate.TREE_LABEL}={tree}",
            "--network", "none", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--read-only", "--tmpfs", "/tmp:rw,size=512m,exec",
            "--tmpfs", f"{APP}/node_modules:rw,size=512m,exec,mode=1777",
            "--pids-limit", "512", "--memory", os.getenv("AGENT_ADMIN_TEST_MEMORY", "4g"),
            "--cpus", os.getenv("AGENT_ADMIN_TEST_CPUS", "4"),
            "--env", "HOME=/tmp", "--user", user,
            "-v", f"{tree}:{APP}:ro", *written, "--workdir", APP,
            "--entrypoint", "sh", self.image, "-c", f"PATH={MODULES}/.bin:$PATH; {command}",
        ]

    def _docker(self, argv: List[str], name: str, timeout: int) -> Tuple[int, str]:
        try:
            code, out, err = admin_gate.run_container(argv, name, timeout + 30)
        except Exception as exc:  # noqa: BLE001 - a timeout or a start failure is a failed check
            return 124, f"the check did not finish: {type(exc).__name__}: {exc}"
        return code, (out + err)[-TAIL:]

    def run(self, tree: Path, command: str, timeout: int, out: Optional[Path] = None) -> Tuple[int, str]:
        name = f"admin-front-{os.urandom(6).hex()}"
        return self._docker(self.argv(tree, command, name, out), name, timeout)

    def lock_digest(self) -> Optional[str]:
        name = f"admin-front-{os.urandom(6).hex()}"
        code, out = self._docker(["docker", "run", "--rm", "--name", name, "--network", "none",
                                  "--entrypoint", "sha256sum", self.image, f"/opt/frontend/{LOCK}"], name, 60)
        m = re.match(r"([0-9a-f]{64})\s", out.strip())
        return m.group(1) if code == 0 and m else None


def runner() -> Optional[Any]:
    """The configured frontend grader, or None (the frontend stays refused)."""
    value = (os.getenv(IMAGE_ENV) or "").strip()
    if not value:
        return None
    if value == "local":
        if (os.getenv("AGENT_MODE") or "").strip().lower() != "local":
            return None
        return LocalRunner(Path(__file__).resolve().parents[1] / FRONTEND / "node_modules")
    return ContainerRunner(value)


def enabled() -> bool:
    return runner() is not None


# --- the grade --------------------------------------------------------------------------------

def _copy(src: Path, dest: Path) -> None:
    shutil.copytree(src, dest, ignore=shutil.ignore_patterns("node_modules", "dist", "*.tsbuildinfo", ".cache"))
    (dest / "node_modules").mkdir(exist_ok=True)


def _overlay_base(base: Path, tree: Path) -> None:
    """Put the base's grading files over ``tree``: its settings, package.json and check files."""
    for f in tree.rglob("*"):
        rel = f.relative_to(tree).as_posix()
        if f.is_file() and (is_check_file(rel) or fnmatch.fnmatch(f.name, "tsconfig*.json")):
            f.unlink()
    for f in base.rglob("*"):
        rel = f.relative_to(base).as_posix()
        if rel.startswith("node_modules/") or not f.is_file():
            continue
        if is_check_file(rel) or fnmatch.fnmatch(f.name, "tsconfig*.json") or rel == "package.json":
            (tree / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, tree / rel)


def _tail(text: str) -> str:
    return text[-TAIL:]


def grade(base_dir: Path, head_dir: Path, changed: Sequence[Dict[str, str]], *, runner: Any,
          work_root: Optional[Path] = None, timeout: int = CHECK_TIMEOUT_S,
          only: Optional[Sequence[str]] = None) -> Dict[str, Any]:
    """Grade ``head_dir`` (the change's frontend) against ``base_dir`` (the base's). ``changed``
    is relative to the frontend. ``only`` limits the base's checks to those names (for tests)."""
    from agent_runtime import admin_browser

    base_dir, head_dir = Path(base_dir), Path(head_dir)
    lock = base_dir / LOCK
    want = hashlib.sha256(lock.read_bytes()).hexdigest() if lock.is_file() else None
    have = runner.lock_digest()
    if want and have and want != have:
        return {"ok": False, "where": runner.isolation,
                "reason": f"the grading image was built from another {LOCK}; rebuild it from this base "
                          "(deploy/admin-frontend.Dockerfile)"}
    base_pkg = _load((base_dir / "package.json").read_bytes()) if (base_dir / "package.json").is_file() else {}
    head_pkg = _load((head_dir / "package.json").read_bytes()) if (head_dir / "package.json").is_file() else {}
    base_checks, head_checks = checks_of(base_pkg or {}), checks_of(head_pkg or {})
    rewritten = [r["path"] for r in changed if r["status"] in ("M", "D") and is_check_file(r["path"])]
    if work_root is not None:
        Path(work_root).mkdir(parents=True, exist_ok=True)
    scratch = Path(tempfile.mkdtemp(prefix="admin-front-", dir=str(work_root) if work_root else None))
    os.chmod(scratch, 0o755)            # the container runs as an unprivileged user, read-only
    try:
        graded, own = scratch / "graded" / "app", scratch / "own" / "app"
        _copy(head_dir, graded)
        _overlay_base(base_dir, graded)
        _copy(head_dir, own)
        code, text = runner.run(graded, TSC, timeout)
        tsc = {"ok": code == 0, "tail": _tail(text)}
        base_rows, own_rows = [], []
        for name, cmd in sorted(base_checks.items()):
            if only is not None and name not in only:
                continue
            code, text = runner.run(graded, cmd, timeout)
            excused = code != 0 and any(_runs(f, [cmd]) for f in rewritten)
            base_rows.append({"name": name, "ok": code == 0, "excused": excused, "tail": _tail(text)})
        # The change's own checks: new ones, ones whose command it changed (refused by the scope
        # rule, graded here all the same), and ones that run a check file it rewrote.
        mine = sorted(k for k, v in head_checks.items()
                      if base_checks.get(k) != v or any(_runs(f, [v]) for f in rewritten if (head_dir / f).exists()))
        for name in mine:
            code, text = runner.run(own, head_checks[name], timeout)
            own_rows.append({"name": name, "ok": code == 0, "tail": _tail(text)})
        failing = [r["name"] for r in base_rows if not r["ok"] and not r["excused"]]
        failing += [f"{r['name']} (the change's version)" for r in own_rows if not r["ok"]]
        page = None
        if tsc["ok"] and not failing and (base_dir / "vite.config.ts").is_file():
            page = admin_browser.opens(head_dir, base_dir, scratch / "page", runner)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    return {"ok": tsc["ok"] and not failing and (page is None or page["ok"]), "where": runner.isolation, "tsc": tsc,
            "base_checks": base_rows, "own_checks": own_rows, "failing": failing, "page": page,
            "excused": [r["name"] for r in base_rows if r["excused"]]}


# --- the page itself ----------------------------------------------------------------------------

def builds(path: str) -> bool:
    """Whether the page a browser loads is made from ``path`` (a path in the repository)."""
    rel = path[len(FRONTEND) + 1:] if path.startswith(FRONTEND + "/") else ""
    return bool(rel) and not is_check_file(rel) and rel != "package.json" and not rel.startswith("scripts/") \
        and not rel.endswith(".md")


def build_page(frontend: Path, work: Path, where: Any = None) -> Path:
    """The folder under ``work`` with the page that ``frontend`` (its folder in a checkout) makes:
    ``page.json``, which is the page in one piece, and the files it has beside it. Raises ``RuntimeError``
    with what the build said. The change's build settings run as its tests do: isolated, without a secret."""
    where = where or runner()
    if where is None:
        raise RuntimeError(f"no image is set to build the page in ({IMAGE_ENV})")
    app, out = work / "page-source" / "app", work / "page"
    _copy(frontend, app)
    out.mkdir()
    script = Path(__file__).with_name("admin_page_build.mjs").read_text(encoding="utf-8")
    # `exec`, because a stop ends the process that was started: without it that is a shell, and the build goes on.
    code, text = where.run(app, f"exec node --input-type=module -e {shlex.quote(script)}", BUILD_TIMEOUT_S, out=out)
    if code != 0 or not (out / "page.json").is_file():
        raise RuntimeError(text.strip() or "the build ended without a page")
    return out


def summary(result: Dict[str, Any]) -> str:
    if result.get("reason"):
        return result["reason"]
    parts = ["tsc " + ("passes" if result["tsc"]["ok"] else "fails")]
    parts.append(f"{sum(r['ok'] for r in result['base_checks'])} of {len(result['base_checks'])} base checks pass")
    if result["own_checks"]:
        parts.append(f"{sum(r['ok'] for r in result['own_checks'])} of {len(result['own_checks'])} own checks pass")
    if result["failing"]:
        parts.append("failing: " + ", ".join(result["failing"]))
    page = result.get("page")
    if page:
        parts.append("the page: " + "; ".join(page["wrong"]) if page["wrong"] else
                     "the page builds and opens" if page["opened"] else "the page builds")
    if result["excused"]:
        parts.append("excused (rewritten): " + ", ".join(result["excused"]))
    return "; ".join(parts)


def faults(result: Dict[str, Any]) -> str:
    """What fails, and nothing of what does not: a failed grade's reason."""
    if result.get("reason"):
        return result["reason"]
    names = [*([] if result["tsc"]["ok"] else ["tsc"]), *result["failing"]]
    return "; ".join([*([", ".join(names) + (" fail" if names[1:] else " fails")] if names else []),
                      *(result.get("page") or {}).get("wrong", ())])


def export(repo: Path, commit: str, dest: Path) -> Path:
    """``commit``'s frontend, written to ``dest`` (the gate's base and head)."""
    import io
    import tarfile

    from agent_runtime import fork_safe

    done = fork_safe.run(["git", "-C", str(repo), "archive", "--format=tar", commit, FRONTEND],
                         capture_output=True, timeout=300)
    dest.mkdir(parents=True, exist_ok=True)
    if done.returncode != 0:
        if b"did not match any files" in done.stderr:      # the commit has no frontend yet
            (dest / FRONTEND).mkdir(parents=True, exist_ok=True)
            return dest / FRONTEND
        raise RuntimeError(f"git archive failed: {done.stderr[:300]!r}")
    with tarfile.open(fileobj=io.BytesIO(done.stdout)) as tar:
        for member in tar.getmembers():
            if not (member.isfile() or member.isdir()) or ".." in Path(member.name).parts:
                continue
            tar.extract(member, dest)
    return dest / FRONTEND


__all__ = ["APP", "ContainerRunner", "FRONTEND", "IMAGE_ENV", "LocalRunner", "MODULES", "TSC", "build_page",
           "builds", "checks_of", "enabled", "export", "faults", "files_of", "grade", "is_check_file", "is_code", "own_check_reason",
           "package_reasons", "path_reason", "reasons", "runner", "summary"]
