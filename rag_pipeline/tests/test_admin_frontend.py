"""The admin gate grades the frontend (architecture stage 214).

Asked for on 2026-12-04 ("Go ahead with fixes 2 and 3"). Until this stage every path under
map-ui-prototype/ was refused, because the grading image had no Node toolchain. That refused the
frontend half of every product change on this branch.

Under test:
- what a frontend change may touch (no dependencies, no type-check settings, no change to a base
  check's command);
- that a code change brings a check of its own;
- that the base's checks run on the change, in the base's version;
- that a rewritten check file is reviewed, with its base version's failure excused;
- that an image built from another lock says nothing about a change;
- that the gate and the engine both use this, and only when a grader is configured;
- that the page of a change is built in the same place, for a try (stage 349);
- and, where this checkout has its node_modules, one real grade with tsc and a real check, and one
  real build of a small page.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from agent_runtime import admin_frontend as af
from agent_runtime import admin_gate as ag

from .test_admin_gate import TARGETS, change, git, repo, write  # noqa: F401

REPO_ROOT = Path(__file__).resolve().parents[2]
CHECK = ("esbuild src/{f}.check.ts --bundle --platform=node --format=esm "
         "--outfile=node_modules/.cache/{n}.mjs && node node_modules/.cache/{n}.mjs")


def pkg(checks=None, deps=None, other=None):
    scripts = {"dev": "vite", "build": "tsc -b && vite build"}
    scripts.update(checks if checks is not None else {"check:tabs": CHECK.format(f="shell/tabs", n="tabs")})
    out = {"name": "ui", "private": True, "scripts": scripts, "dependencies": deps or {"react": "^18.3.1"}}
    out.update(other or {})
    return json.dumps(out, indent=2) + "\n"


# --- what a frontend change may touch ----------------------------------------------------------

@pytest.mark.parametrize("rel, why", [
    ("package-lock.json", "dependency"),
    (".npmrc", "dependency"),
    ("tsconfig.json", "type check"),
    ("tsconfig.node.json", "type check"),
    ("node_modules/react/index.js", "installed packages"),
])
def test_dependencies_and_type_check_settings_are_refused(rel, why):
    assert why in af.path_reason(rel, "M")


@pytest.mark.parametrize("rel", ["src/App.tsx", "src/styles.css", "src/shell/tabs.ts",
                                 "src/shell/tabs.check.ts", "scripts/check-shell-imports.mjs",
                                 "vite.config.ts", "index.html", "package.json"])
def test_code_styles_and_checks_are_inside(rel):
    assert af.path_reason(rel, "M") is None


def test_package_json_may_only_add_check_scripts():
    base = pkg()
    assert af.package_reasons(base, pkg({"check:tabs": CHECK.format(f="shell/tabs", n="tabs"),
                                         "check:new": CHECK.format(f="new", n="new")})) == []
    assert "dependenc" in af.package_reasons(base, pkg(deps={"react": "^18.3.1", "lodash": "^4"}))[0]
    assert "check:tabs" in af.package_reasons(base, pkg({"check:tabs": "true"}))[0]
    assert "check:tabs" in af.package_reasons(base, pkg({}))[0]
    assert "build" in af.package_reasons(base, pkg(other={"scripts": {"build": "true"}}))[0]
    assert "package.json" in af.package_reasons(base, "{not json")[0]


def test_a_frontend_code_change_brings_a_check_of_its_own():
    base = pkg()
    code = [{"path": "src/App.tsx", "status": "M"}]
    assert "check of its own" in af.own_check_reason(code, base, base)
    assert af.own_check_reason([{"path": "src/styles.css", "status": "M"}], base, base) is None, "CSS needs none"
    new = pkg({"check:tabs": CHECK.format(f="shell/tabs", n="tabs"), "check:app": CHECK.format(f="app", n="app")})
    assert af.own_check_reason([*code, {"path": "src/app.check.ts", "status": "A"}], base, new) is None
    rewritten = [*code, {"path": "src/shell/tabs.check.ts", "status": "M"}]
    assert af.own_check_reason(rewritten, base, base) is None, "a rewritten check counts"
    unwired = [*code, {"path": "src/lonely.check.ts", "status": "A"}]
    assert "check of its own" in af.own_check_reason(unwired, base, base), "a check file no script runs"


def test_which_files_a_check_runs():
    assert af.files_of(CHECK.format(f="plugins/map/palette", n="p")) == ["src/plugins/map/palette.check.ts"]
    assert af.files_of("node scripts/check-hook-deps.mjs") == ["scripts/check-hook-deps.mjs"]


# --- the grade, with a recording runner ---------------------------------------------------------

class Recorder:
    """A runner that records each command and the tree it ran in, failing the ones asked."""

    isolation = "recorded"

    def __init__(self, fail=(), lock=hashlib.sha256(b"{}\n").hexdigest()):
        self.fail, self.lock, self.calls = set(fail), lock, []

    def lock_digest(self):
        return self.lock

    def run(self, tree, command, timeout):
        self.calls.append((tree, command, {p.relative_to(tree).as_posix(): p.read_text(encoding="utf-8")
                                           for p in tree.rglob("*") if p.is_file()}))
        assert (tree / "node_modules").is_dir(), "the mount point for the writable cache"
        return (1, "boom") if any(f in command for f in self.fail) else (0, "ok")


def front(tmp_path, name, files):
    root = tmp_path / name
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    return root


BASE_FILES = {"package.json": pkg(), "package-lock.json": "{}\n", "tsconfig.json": '{"strict": true}\n',
              "src/shell/tabs.ts": "export const a = 1;\n", "src/shell/tabs.check.ts": "// base check\n"}


def test_the_base_checks_run_in_the_base_version_and_new_checks_in_the_change(tmp_path):
    base = front(tmp_path, "base", BASE_FILES)
    new_pkg = pkg({"check:tabs": "true # weakened", "check:app": CHECK.format(f="app", n="app")})
    head = front(tmp_path, "head", {**BASE_FILES, "package.json": new_pkg, "tsconfig.json": '{"strict": false}\n',
                                    "src/shell/tabs.ts": "export const a = 2;\n",
                                    "src/shell/tabs.check.ts": "// weakened\n", "src/app.check.ts": "// own\n"})
    changed = [{"path": "src/shell/tabs.ts", "status": "M"}, {"path": "src/shell/tabs.check.ts", "status": "M"},
               {"path": "src/app.check.ts", "status": "A"}, {"path": "package.json", "status": "M"}]
    rec = Recorder()
    out = af.grade(base, head, changed, runner=rec, work_root=tmp_path / "w")
    assert out["ok"], out
    tsc, tabs = rec.calls[0], rec.calls[1]
    assert tsc[1] == af.TSC and tsc[2]["tsconfig.json"] == '{"strict": true}\n', "the base's settings"
    assert tsc[2]["src/shell/tabs.ts"] == "export const a = 2;\n", "on the change's code"
    assert "weakened" not in tabs[1] and tabs[2]["src/shell/tabs.check.ts"] == "// base check\n"
    own = [c for c in rec.calls[2:]]
    assert {c[1] for c in own} == {"true # weakened", CHECK.format(f="app", n="app")}, \
        "the new check, and the rewritten check's own version"
    assert all(c[2]["src/shell/tabs.check.ts"] == "// weakened\n" for c in own)
    assert [c["name"] for c in out["own_checks"]] == ["check:app", "check:tabs"]


def test_a_failing_base_check_fails_the_grade_unless_its_file_was_rewritten(tmp_path):
    base = front(tmp_path, "base", BASE_FILES)
    head = front(tmp_path, "head", {**BASE_FILES, "src/shell/tabs.ts": "export const a = 2;\n"})
    out = af.grade(base, head, [{"path": "src/shell/tabs.ts", "status": "M"}],
                   runner=Recorder(fail=["tabs.mjs"]), work_root=tmp_path / "w1")
    assert not out["ok"] and out["failing"] == ["check:tabs"]
    head2 = front(tmp_path, "head2", {**BASE_FILES, "src/shell/tabs.check.ts": "// new rule\n"})
    rec = Recorder(fail=["node_modules/.cache/tabs.mjs"])
    out = af.grade(base, head2, [{"path": "src/shell/tabs.check.ts", "status": "M"}], runner=rec,
                   work_root=tmp_path / "w2")
    assert out["excused"] == ["check:tabs"]
    assert not out["ok"], "the change's own version of the rewritten check fails too, with the same command"


def test_the_type_check_failing_fails_the_grade(tmp_path):
    base = front(tmp_path, "base", BASE_FILES)
    out = af.grade(base, base, [{"path": "src/shell/tabs.ts", "status": "M"}],
                   runner=Recorder(fail=["tsc"]), work_root=tmp_path / "w")
    assert not out["ok"] and not out["tsc"]["ok"] and "boom" in out["tsc"]["tail"]


@pytest.mark.parametrize("lock", ["0" * 64, None])
def test_an_image_built_from_another_lock_finds_out_nothing(tmp_path, repo, monkeypatch, lock):  # noqa: F811
    """Not for the engine that asks, and in a grade before the suite starts, which would run for minutes. It is no
    verdict on the change (stage 388)."""
    base, rec = front(tmp_path, "base", BASE_FILES), Recorder(lock=lock)
    with pytest.raises(af.admin_containers.NoContainer, match="not built from this base's package-lock.json; build it again"):
        af.grade(base, base, [{"path": "src/styles.css", "status": "M"}], runner=rec, work_root=tmp_path / "w")
    monkeypatch.setenv(af.IMAGE_ENV, "img")
    with_frontend(repo)
    main, head = change(repo, {"map-ui-prototype/src/styles.css": "a {}\n"})
    monkeypatch.setattr(ag, "run_tests", lambda *a, **k: pytest.fail("the suite ran"))
    with pytest.raises(af.admin_containers.NoContainer, match="build it again"):
        ag.gate(repo, main, head, scope="core", targets=TARGETS, frontend_runner=rec)
    assert rec.calls == []


# --- configuration ---------------------------------------------------------------------------

def test_no_grader_means_the_frontend_stays_refused(monkeypatch):
    monkeypatch.delenv(af.IMAGE_ENV, raising=False)
    assert af.runner() is None
    assert "no Node toolchain" in ag.core_path_reason("map-ui-prototype/src/App.tsx", "M")


def test_local_is_for_local_mode_only(monkeypatch):
    monkeypatch.setenv(af.IMAGE_ENV, "local")
    monkeypatch.setenv("AGENT_MODE", "token")
    assert af.runner() is None
    monkeypatch.setenv("AGENT_MODE", "local")
    assert isinstance(af.runner(), af.LocalRunner)


def test_with_a_grader_the_gate_reads_frontend_paths_by_their_own_rules(monkeypatch):
    monkeypatch.setenv(af.IMAGE_ENV, "iguide-frontend-grade")
    assert ag.core_path_reason("map-ui-prototype/src/App.tsx", "M") is None
    assert "dependency" in ag.core_path_reason("map-ui-prototype/package-lock.json", "M")
    assert isinstance(af.runner(), af.ContainerRunner)


# --- the page, for a try (stage 349) ---------------------------------------------------------

def test_a_page_is_built_where_the_checks_run_and_writes_to_one_folder(tmp_path, monkeypatch):
    out = tmp_path / "out"
    out.mkdir()
    given = []

    def run(kind, timeout, **asked):
        given.append((kind, timeout, asked))
        (out / "way-out").symlink_to("/etc")
        return 0, "x" * 9000, "said last"

    monkeypatch.setattr(af.admin_containers, "run", run)
    code, said = af.ContainerRunner("img").run(Path("/w/app"), "node x", 60, out)
    assert given == [("page", 90, {"tree": Path("/w/app"), "command": "node x", "out": out})]
    assert code == 0 and said.endswith("said last") and len(said) == af.TAIL
    assert not (out / "way-out").is_symlink(), "the folder is read here, as this process"
    monkeypatch.setattr(af.admin_containers, "run", lambda *a, **k: (0, "f" * 64 + "  /opt/frontend/package-lock.json\n", ""))
    assert af.ContainerRunner("img").lock_digest() == "f" * 64

    app = front(tmp_path, "app", {**BASE_FILES, "node_modules/x/y.js": "1"})
    asked = []

    class Builder:
        def run(self, tree, command, timeout, out=None):
            asked.append((sorted(p.name for p in tree.iterdir()), command, out))
            (out / "page.json").write_text("{}")
            return 0, ""

    monkeypatch.setattr(af, "runner", lambda: Builder())
    work = tmp_path / "work"
    work.mkdir()
    assert af.build_page(app, work) == work / "page" == asked[0][2]
    assert "package.json" in asked[0][0] and asked[0][1].startswith("exec node --input-type=module -e ")
    assert "inlineDynamicImports" in asked[0][1]


@pytest.mark.parametrize("answer, says", [
    ((1, "src/App.tsx (3:1): Unexpected end of file\n"), "Unexpected end of file"), ((0, ""), "ended without a page")])
def test_a_build_that_fails_says_what_it_said(tmp_path, monkeypatch, answer, says):
    app = front(tmp_path, "app", BASE_FILES)
    (tmp_path / "w").mkdir()
    monkeypatch.setattr(af, "runner", lambda: type("R", (), {"run": lambda self, *a, **k: answer})())
    with pytest.raises(RuntimeError, match=says):
        af.build_page(app, tmp_path / "w")
    monkeypatch.setattr(af, "runner", lambda: None)
    with pytest.raises(RuntimeError, match=af.IMAGE_ENV):
        af.build_page(app, tmp_path / "w")


def test_which_files_the_page_is_made_from():
    assert [p for p in ("map-ui-prototype/src/App.tsx", "map-ui-prototype/public/a.png", "map-ui-prototype/index.html",
                        "map-ui-prototype/vite.config.ts", "map-ui-prototype/src/a.check.ts", "map-ui-prototype/README.md",
                        "map-ui-prototype/package.json", "map-ui-prototype/scripts/check-shell.mjs", "agent_runtime/x.py",
                        "map-ui-prototype") if af.builds(p)] == [
        "map-ui-prototype/src/App.tsx", "map-ui-prototype/public/a.png", "map-ui-prototype/index.html",
        "map-ui-prototype/vite.config.ts"]


# --- the gate and the engine -----------------------------------------------------------------

FRONT = {"map-ui-prototype/" + k: v for k, v in BASE_FILES.items()}


def with_frontend(repo):
    """The fixture repository's main branch, with a frontend committed on it."""
    write(repo, FRONT)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "frontend")


def test_the_gate_grades_a_frontend_change(repo, monkeypatch):
    monkeypatch.setenv(af.IMAGE_ENV, "img")
    with_frontend(repo)
    new_pkg = pkg({"check:tabs": CHECK.format(f="shell/tabs", n="tabs"), "check:app": CHECK.format(f="app", n="app")})
    base, head = change(repo, {"map-ui-prototype/src/shell/tabs.ts": "export const a = 2;\n",
                            "map-ui-prototype/src/app.check.ts": "// own\n",
                            "map-ui-prototype/package.json": new_pkg})
    rec = Recorder()
    report = ag.gate(repo, base, head, scope="core", targets=TARGETS, harness=False, frontend_runner=rec)
    assert report["verdict"] == "pass", report["reasons"]
    assert report["frontend"]["ok"] and len(rec.calls) == 3
    assert "Frontend" in ag.render(report)


def test_the_gate_refuses_a_frontend_change_without_its_own_check(repo, monkeypatch):
    monkeypatch.setenv(af.IMAGE_ENV, "img")
    with_frontend(repo)
    base, head = change(repo, {"map-ui-prototype/src/shell/tabs.ts": "export const a = 2;\n"})
    report = ag.gate(repo, base, head, scope="core", targets=TARGETS, run=False)
    assert report["verdict"] == "fail" and "check of its own" in " ".join(report["reasons"])


def test_the_gate_fails_when_a_base_check_fails(repo, monkeypatch):
    monkeypatch.setenv(af.IMAGE_ENV, "img")
    with_frontend(repo)
    new_pkg = pkg({"check:tabs": CHECK.format(f="shell/tabs", n="tabs"), "check:app": CHECK.format(f="app", n="app")})
    base, head = change(repo, {"map-ui-prototype/src/shell/tabs.ts": "export const a = 2;\n",
                            "map-ui-prototype/src/app.check.ts": "// own\n",
                            "map-ui-prototype/package.json": new_pkg})
    report = ag.gate(repo, base, head, scope="core", targets=TARGETS, harness=False,
                     frontend_runner=Recorder(fail=["tabs.mjs"]))
    assert report["verdict"] == "fail" and report["reasons"] == ["the frontend: check:tabs fails"], "and nothing of what passed"
    wrong = {"tsc": {"ok": False}, "failing": ["check:tabs"], "page": {"wrong": {"it shows nothing": ""}}}
    assert af.faults(wrong) == "tsc, check:tabs fail; it shows nothing"
    assert af.faults({"ok": False, "reason": "no frontend grader is configured"}) == "no frontend grader is configured"


def test_the_engine_can_run_the_frontend_checks_and_is_told_about_them(tmp_path, monkeypatch):
    from agent_runtime.admin_engine import RepoTools, core_system_prompt

    monkeypatch.setenv(af.IMAGE_ENV, "img")
    work = tmp_path / "clone"
    for rel, text in FRONT.items():
        (work / rel).parent.mkdir(parents=True, exist_ok=True)
        (work / rel).write_text(text, encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(work)], check=True)
    subprocess.run(["git", "-C", str(work), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(work), "-c", "user.email=a@b", "-c", "user.name=a", "commit", "-qm", "b"],
                   check=True)
    (work / "map-ui-prototype/src/shell/tabs.ts").write_text("export const a = 3;\n", encoding="utf-8")
    tools = RepoTools(work, scope="core", work_root=tmp_path / "w")
    assert "run_frontend_checks" in {t.name for t in tools.tools()}
    rec = Recorder()
    tools.frontend_runner = rec
    out = tools.run_frontend_checks()
    assert out["ok"] and rec.calls[0][2]["src/shell/tabs.ts"] == "export const a = 3;\n"
    assert tools.write_file("map-ui-prototype/src/x.ts", "export {}\n")["ok"]
    with pytest.raises(ValueError, match="dependency"):
        tools.write_file("map-ui-prototype/package-lock.json", "{}\n")
    assert "run_frontend_checks" in core_system_prompt()
    monkeypatch.delenv(af.IMAGE_ENV)
    assert "run_frontend_checks" not in {t.name for t in RepoTools(work, scope="core").tools()}
    assert "cannot be graded" in core_system_prompt()


# --- one real grade -----------------------------------------------------------------------------

@pytest.mark.skipif(not (REPO_ROOT / "map-ui-prototype/node_modules/.bin/tsc").exists() or not shutil.which("node"),
                    reason="needs this checkout's map-ui-prototype/node_modules and node")
def test_a_real_grade_with_this_checkouts_packages(tmp_path, monkeypatch):
    """tsc and check:tabs, run for real on this repository's frontend: once as it is, once with a
    type error, once with the tab rules broken."""
    monkeypatch.setenv("AGENT_MODE", "local")
    src = REPO_ROOT / "map-ui-prototype"
    base = tmp_path / "base"
    shutil.copytree(src, base, ignore=shutil.ignore_patterns("node_modules", "dist", "*.tsbuildinfo"))
    runner = af.LocalRunner(src / "node_modules")
    only = ["check:tabs"]
    assert af.grade(base, base, [{"path": "src/shell/tabs.ts", "status": "M"}], runner=runner,
                    work_root=tmp_path / "w0", only=only)["ok"]
    typo = tmp_path / "typo"
    shutil.copytree(base, typo)
    (typo / "src/shell/tabs.ts").write_text((typo / "src/shell/tabs.ts").read_text() + "\nconst n: number = 'x';\n")
    out = af.grade(base, typo, [{"path": "src/shell/tabs.ts", "status": "M"}], runner=runner,
                   work_root=tmp_path / "w1", only=only)
    assert not out["tsc"]["ok"] and "TS2322" in out["tsc"]["tail"]
    broken = tmp_path / "broken"
    shutil.copytree(base, broken)
    text = (broken / "src/shell/tabs.ts").read_text()
    rule = "front: background && visible ? t.front : key"
    assert rule in text
    (broken / "src/shell/tabs.ts").write_text(text.replace(rule, "front: key"))   # background ignored
    out = af.grade(base, broken, [{"path": "src/shell/tabs.ts", "status": "M"}], runner=runner,
                   work_root=tmp_path / "w2", only=only)
    assert out["tsc"]["ok"] and out["failing"] == ["check:tabs"]


SMALL_PAGE = {
    "package.json": pkg(),
    "vite.config.ts": "import { defineConfig } from 'vite';\nimport react from '@vitejs/plugin-react';\n"
                      "export default defineConfig({ plugins: [react()] });\n",
    "index.html": '<!doctype html><html><head><title>Small</title><script>first()</script></head><body><div id="root">'
                  '</div><script type="module" src="/src/main.tsx"></script></body></html>',
    "public/words.svg": "<svg/>",
    "src/main.tsx": '''import './styles.css';
import { late } from './late';
const Late = () => import('./later').then((m) => m.drawSlowly());
const work = new Worker(new URL('./adder.ts', import.meta.url), { type: 'module' });
export const at = [location.href, window.location.search, new URL('/x', location.origin)];
void Late(); late(work); fetch('https://tiles.example.net/{z}.png'); fetch('https://{s}.maps.example.net/1');
''',
    "src/late.ts": "export const late = (w: Worker) => w.postMessage(1);\n",
    "src/later.ts": "export function drawSlowly() { return 'https://api.example.org/v1'; }\n",
    "src/adder.ts": "onmessage = () => postMessage(location.href);\n",
    "src/adder.check.ts": "fetch('https://only-a-check.example.org');\n",
    "src/styles.css": "@import url('https://fonts.example.com/css'); p { color: red }\n",
}


@pytest.mark.skipif(not (REPO_ROOT / "map-ui-prototype/node_modules/.bin/vite").exists() or not shutil.which("node"),
                    reason="needs this checkout's map-ui-prototype/node_modules and node")
def test_a_real_page_is_one_script_that_loads_nothing_from_beside_it(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_MODE", "local")
    packages = af.LocalRunner(REPO_ROOT / "map-ui-prototype/node_modules")
    app = front(tmp_path, "app", SMALL_PAGE)
    (tmp_path / "w").mkdir()
    out = af.build_page(app, tmp_path / "w", packages)
    page = json.loads((out / "page.json").read_text())
    assert page["html"].startswith("<!doctype html>") and "first()" in page["html"] and '"root"' in page["html"]
    assert "page.js" not in page["html"] and "page.css" not in page["html"], "the frame puts these in itself"
    script = page["script"]
    assert "drawSlowly" in script and "import(" not in script, "a part loaded later is in it, and names are kept"
    assert "/assets/" not in script and 'URL.createObjectURL(new Blob(["const __page_location=self.location;' in script
    assert "__page_location.href" in script and "__page_location.search" in script and "window.location" not in script
    assert "color:red" in page["style"].replace(" ", "")
    assert page["hosts"] == ["*.maps.example.net", "api.example.org", "fonts.example.com", "tiles.example.net"]
    assert (out / "words.svg").read_text() == "<svg/>" and not (out / "index.html").exists()

    for n, (name, text, says) in enumerate((
            ("src/late.ts", "export const early = 1;\n", '"late" is not exported by "src/late.ts"'),
            ("src/late.ts", "export const late = (;\n", "src/late.ts:1:21"),
            ("vite.config.ts", "import nothing from './none';\nexport default nothing;\n", 'Could not resolve "./none"'))):
        kept = (app / name).read_text()
        (app / name).write_text(text)
        (tmp_path / f"wrong{n}").mkdir()
        with pytest.raises(RuntimeError) as why:
            af.build_page(app, tmp_path / f"wrong{n}", packages)
        said = str(why.value)
        assert says in said and len(said) < 1200 and str(tmp_path) not in said, said
        (app / name).write_text(kept)


# --- the grading image builds from a clone (Stage G2.2) --------------------------------------------

def _tracked(pattern: str) -> list:
    root = Path(__file__).resolve().parents[2]
    out = subprocess.run(["git", "-C", str(root), "ls-files", "--", pattern],
                         capture_output=True, text=True)
    if out.returncode != 0:
        pytest.skip("not a git checkout")
    return [line for line in out.stdout.splitlines() if line]


def test_the_grading_image_copies_only_what_a_clone_has():
    """The Dockerfile once copied map-ui-prototype/package-lock.json, which .gitignore leaves out
    of every clone, so the image did not build from the repository (the server's report)."""
    root = Path(__file__).resolve().parents[2]
    text = (root / "deploy" / "admin-frontend.Dockerfile").read_text(encoding="utf-8")
    copies = [line.split()[1:-1] for line in text.splitlines() if line.startswith("COPY ")]
    assert copies
    for sources in copies:
        for src in sources:
            assert _tracked(src), f"COPY {src}: no tracked file matches it"


def test_the_page_is_built_from_the_packages_that_were_tested():
    """Stage 388: without a lock, a page built after 10 December took a map library that its build broke. ``npm ci``
    refuses a lock that does not fit package.json, so this says it before a build does."""
    page = Path(__file__).resolve().parents[2] / af.FRONTEND
    wants, packages = json.loads((page / "package.json").read_text()), json.loads((page / af.LOCK).read_text())["packages"]
    for kind in ("dependencies", "devDependencies"):
        assert packages[""][kind] == wants[kind], f"run `npm install` in {af.FRONTEND} and commit its {af.LOCK}"
    for name, package in packages.items():
        from_npm = package.get("resolved", "").startswith("https://registry.npmjs.org/") and package.get("integrity")
        assert not name or from_npm, name


def test_the_development_server_listens_on_this_machine_only():
    """Its requests to /agent/ go to the developer's agent, which asks nobody for a key."""
    config = (Path(__file__).resolve().parents[2] / af.FRONTEND / "vite.config.ts").read_text(encoding="utf-8")
    assert "server: {" in config and not re.search(r"\bhost\s*:", config)


def test_gateway_env_is_never_committed():
    root = Path(__file__).resolve().parents[2]
    out = subprocess.run(["git", "-C", str(root), "check-ignore", "-q", "gateway.env"],
                         capture_output=True, text=True)
    if out.returncode not in (0, 1):
        # 128: not a git checkout here, as in the admin gate's container, which mounts a worktree
        # without its git directory. Failing there refused every core admin run (stage 259).
        pytest.skip("not a git checkout")
    assert out.returncode == 0, "gateway.env holds the gateway's secrets and must be git-ignored"
