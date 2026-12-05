"""A repository as create mode's starting point, and grade 1 (architecture stage 128).

Offline: GitHub is a fake fetch, and the sandbox a local interpreter, as in test_create_mode.py.
Under test: the snapshot keeps text files inside the workspace and lists functions with the
extractor's verdict; the host remembers what was read outside the workspace; a `reproduces` claim is
verified against the source at the declared commit (the quote is there, and its number is what the
test expects), refused when false and left unchecked when the source cannot be reached; the store
grades 1; at submit the host stamps the repository and its licence, refuses a draft that does not
say which repository it derives from, and an unlicensed source cannot be shared whatever the
plugin's own manifest says.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_runtime import (create_mode, identity, plugin_sources as ps, sandboxed_plugins as sp,
                           skill_sources, user_skills)

ALICE = identity.User(id="http://cilogon.org/serverE/users/137206", role=4)
COMMIT = "a" * 40
README = "# geodist\n\nChicago to Urbana is **202.42 km** by the\nhaversine formula.\n"
MODULE = '''import math
R = 6371.0
TABLE = open("cities.csv").read()

def haversine_km(lat1, lon1, lat2, lon2):
    """Great-circle distance in km."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 2 * R * math.asin(math.sqrt(a))

def lookup(name):
    return TABLE.count(name)
'''
REPO_FILES = {"README.md": README.encode(), "geodist/core.py": MODULE.encode(),
              "logo.png": b"\x89PNG\x00\x00binary", "../escape.py": b"x = 1\n"}
TOOL_PY = '''import math
def run(args, files):
    p1, p2 = math.radians(args["lat1"]), math.radians(args["lat2"])
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(args["lon2"] - args["lon1"]) / 2) ** 2
    return {"distance_km": 2 * 6371.0 * math.asin(math.sqrt(a))}
'''
ARGS = {"lat1": 41.8781, "lon1": -87.6298, "lat2": 40.1106, "lon2": -88.2073}


def package(*, reproduces=None, expect=None, provenance="default", license_="MIT"):
    prov = ({"from": "repository", "repo": "octo/geodist", "commit": COMMIT, "path": "geodist/core.py"}
            if provenance == "default" else provenance)
    manifest = {"name": "geodist", "description": "Great-circle distance.", "license": license_,
                "tool": {"name": "geodist_km", "description": "Distance between two points in km.",
                         "parameters": {k: {"type": "number", "description": k} for k in ARGS}}}
    if prov is not None:
        manifest["provenance"] = prov
    case = {"name": "chicago to urbana", "args": ARGS,
            "expect": expect or {"distance_km": {"approx": 202.42, "tol": 0.01}}}
    if reproduces is not None:
        case["reproduces"] = reproduces
    return {"plugin.json": json.dumps(manifest).encode(), "tool.py": TOOL_PY.encode(),
            "tests.json": json.dumps([case]).encode()}


QUOTE = {"path": "README.md", "quote": "Chicago to Urbana is **202.42 km** by the haversine formula."}


class LocalExecutor:
    def __init__(self, tmp):
        self.tmp, self.n = tmp, 0

    def execute(self, code, **kw):
        self.n += 1
        work = Path(self.tmp) / f"run{self.n}"
        work.mkdir()
        p = subprocess.run([sys.executable, "-c", code], cwd=work, capture_output=True, text=True, timeout=60)
        return SimpleNamespace(stdout=p.stdout, stderr=p.stderr, error=None, artifacts=[])


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))
    monkeypatch.setenv("AGENT_CODE_EXEC_WORK_ROOT", str(tmp_path / "work"))
    (tmp_path / "work").mkdir()
    ex = LocalExecutor(tmp_path)
    monkeypatch.setattr(sp, "_executor", lambda: ex)
    tree = {"README.md": README}
    monkeypatch.setattr(ps, "file_at", lambda repo, commit, path: tree[path]
                        if (repo, commit) == ("octo/geodist", COMMIT) and path in tree
                        else (_ for _ in ()).throw(skill_sources.NotFound(f"{path} is not in {repo}")))
    monkeypatch.setattr(ps, "repo_texts", lambda repo, commit: dict(tree))
    return tree


def fake_fetch(license_="MIT"):
    return lambda repo: (COMMIT, license_, sorted(REPO_FILES), dict(REPO_FILES))


def test_the_snapshot_and_the_units(tmp_path):
    from agent_runtime.code_execution import session_workspace_dir

    got = ps.fetch_for_draft("conv::codeexec", "octo/geodist", fetch=fake_fetch())
    assert got["repo"] == "octo/geodist" and got["commit"] == COMMIT and got["license"] == "MIT"
    assert [f["path"] for f in got["files"]] == ["plugin_source/geodist/README.md", "plugin_source/geodist/geodist/core.py"]
    assert got["files_skipped"] == 2, "the binary and the path that leaves the snapshot"
    root = session_workspace_dir("conv::codeexec") / "plugin_source" / "geodist"
    assert (root / "geodist" / "core.py").read_text() == MODULE and not (root.parent.parent / "escape.py").exists()
    units = {u["name"]: u for u in got["units"]}
    assert units["haversine_km"]["callable_on_its_own"] is True
    assert units["haversine_km"]["signature"].startswith("def haversine_km(lat1")
    assert units["lookup"]["callable_on_its_own"] is False and units["lookup"]["blocked_by"] == ["TABLE"]
    assert ps.fetched_for("conv::codeexec") == [
        {"repo": "octo/geodist", "commit": COMMIT, "license": "MIT", "path": "", "url": got["url"]}]
    assert ps.fetched_for("another::codeexec") == []


def test_source_in_another_language_reaches_the_snapshot():
    """A method published in JavaScript, R, C, Julia or Fortran is ported, not imported: the agent
    has to read it (stage 237). Before, only Python and prose reached the workspace, so a
    JavaScript repository arrived as its README alone."""
    files = {"README.md": README.encode(), "latlon-vincenty.js": b"export function destination() {}\n",
             "src/geod.ts": b"export const a = 6378137;\n", "R/dist.R": b"dist <- function(x) x\n",
             "c/geod.c": b"double f(void) { return 1; }\n", "c/geod.h": b"double f(void);\n",
             "jl/Geod.jl": b"f(x) = x\n", "fortran/geod.f90": b"program p\nend program p\n",
             "bin/tool.exe": b"MZ\x00\x00binary", "dist/bundle.min.js.map": b"{}"}
    got = ps.fetch_for_draft("conv::codeexec", "octo/geodesy",
                             fetch=lambda repo: (COMMIT, "MIT", sorted(files), dict(files)))
    kept = sorted(f["path"].split("/", 2)[2] for f in got["files"])
    assert kept == ["R/dist.R", "README.md", "c/geod.c", "c/geod.h", "fortran/geod.f90", "jl/Geod.jl",
                    "latlon-vincenty.js", "src/geod.ts"], kept
    assert got["units"] == [], "units are read from Python only"


def test_a_true_claim_is_verified_and_a_false_one_refused():
    checked = sp.check(package(reproduces=QUOTE))
    assert checked["ok"], checked["issues"]
    found = ps.verify_reproduction(package(reproduces=QUOTE), checked)
    assert found["status"] == "verified" and found["claims"][0]["path"] == "README.md"
    assert ps.verify_reproduction(package(), sp.check(package()))["status"] == "none"
    absent = dict(QUOTE, quote="Chicago to Urbana is 150 km")
    assert "not in README.md" in ps.verify_reproduction(package(reproduces=absent), checked)["reason"]
    other = package(reproduces=QUOTE, expect={"distance_km": {"approx": 250.0, "tol": 60}})
    assert "no expected value" in ps.verify_reproduction(other, checked)["reason"], "a tolerance does not bridge the gap"
    loose = package(reproduces=QUOTE, expect={"distance_km": {"approx": 202.42, "tol": 30}})
    assert "too loose" in ps.verify_reproduction(loose, checked)["reason"]
    missing = dict(QUOTE, path="docs/results.md")
    assert ps.verify_reproduction(package(reproduces=missing), checked)["status"] == "refused"


def test_rounding_and_notebooks_and_an_unreachable_source():
    # The source printed 202.42; the tool returns 202.4236, and the test expects that to 0.001.
    exact = package(reproduces=QUOTE, expect={"distance_km": {"approx": 202.4236, "tol": 0.001}})
    assert ps.verify_reproduction(exact, sp.check(exact))["status"] == "verified"
    nb = json.dumps({"cells": [{"cell_type": "code", "source": ["print(d)"],
                               "outputs": [{"output_type": "stream", "text": ["distance: 202.42 km\n"]}]}]})
    claim = {"path": "demo.ipynb", "quote": "distance: 202.42 km"}
    found = ps.verify_reproduction(package(reproduces=claim), sp.check(package(reproduces=claim)),
                                   fetch_file=lambda *a: nb)
    assert found["status"] == "verified"

    def down(*a):
        raise skill_sources.Unavailable("GitHub answered HTTP 503")

    assert ps.verify_reproduction(package(reproduces=QUOTE), sp.check(package(reproduces=QUOTE)),
                                  fetch_file=down)["status"] == "unchecked"


def test_the_claims_shape_is_checked():
    errors = lambda files: [i["message"] for i in sp.check(files)["issues"] if i["level"] == "error"]  # noqa: E731
    assert errors(package(reproduces=QUOTE)) == []
    assert any("reproduces must be" in m for m in errors(package(reproduces={"path": "README.md"})))
    assert any("needs provenance" in m for m in errors(package(reproduces=QUOTE, provenance=None)))
    short = {"from": "repository", "repo": "octo/geodist", "commit": "abc123"}
    assert any("40-character commit" in m for m in errors(package(reproduces=QUOTE, provenance=short)))


def test_the_store_grades_one_and_refuses_a_false_claim():
    rec = user_skills.create(ALICE, package(reproduces=QUOTE))
    v = rec["verification"]
    assert v["grade"] == 1 and v["reproduces"]["claims"][0]["case"] == "chicago to urbana"
    assert user_skills.view(rec, ALICE, full=True)["verification"]["reproduces"]["commit"] == COMMIT
    with pytest.raises(user_skills.Invalid) as refused:
        user_skills.create(ALICE, package(reproduces=dict(QUOTE, quote="it is 150 km")) | {
            "plugin.json": package()["plugin.json"].replace(b'"geodist"', b'"geodist-two"', 1)})
    assert "not in README.md" in refused.value.issues[0]["message"]


def tools(session="conv::codeexec"):
    return {t.name: t for t in create_mode.make_create_tools(session, "thread")}


def write(t, files):
    for path, content in files.items():
        assert json.loads(t["plugin_draft_write"].invoke({"path": path, "content": content.decode()}))["ok"]


def test_at_submit_the_host_stamps_the_repository_and_its_licence(monkeypatch):
    monkeypatch.setattr(skill_sources, "fetch_repository", fake_fetch(license_=""))
    t = tools()
    got = json.loads(t["plugin_source_repository"].invoke({"url": "octo/geodist"}))
    assert got["ok"] and "NO licence" in got["license_note"] and "untrusted" in got["notice"]
    token = identity.set_user(ALICE)
    try:
        write(t, package(provenance=None))
        refused = json.loads(t["plugin_draft_submit"].invoke({}))
        assert refused["ok"] is False and "read octo/geodist" in refused["error"]
        wrong = {"from": "repository", "repo": "octo/geodist", "commit": "b" * 40}
        write(t, package(provenance=wrong))
        assert "not the commit that was read" in json.loads(t["plugin_draft_submit"].invoke({}))["error"]
        write(t, package(reproduces=QUOTE))          # the manifest says MIT; the repository has none
        done = json.loads(t["plugin_draft_submit"].invoke({}))
    finally:
        identity.reset_user(token)
    assert done["ok"] and done["grade"] == 1 and "no licence" in done["sharing"]
    rec = user_skills.get(ALICE, done["submitted"])
    assert rec["source"] == {"kind": "create_mode", "derived": True, "repo": "octo/geodist",
                             "commit": COMMIT, "license": "", "url": got["url"]}
    user_skills.install(ALICE, rec["id"])
    with pytest.raises(user_skills.Invalid, match="no licence"):
        user_skills.set_public(ALICE, rec["id"], True)
    with pytest.raises(user_skills.Invalid, match="no licence"):
        user_skills.share(ALICE, rec["id"])


def test_a_licensed_source_can_be_listed(monkeypatch):
    monkeypatch.setattr(skill_sources, "fetch_repository", fake_fetch(license_="MIT"))
    t = tools("conv2::codeexec")
    json.loads(t["plugin_source_repository"].invoke({"url": "octo/geodist"}))
    token = identity.set_user(ALICE)
    try:
        write(t, package(reproduces=QUOTE))
        done = json.loads(t["plugin_draft_submit"].invoke({}))
    finally:
        identity.reset_user(token)
    assert done["ok"] and "sharing" not in done
    user_skills.install(ALICE, done["submitted"])
    assert user_skills.set_public(ALICE, done["submitted"], True)["public"] is True


def test_a_quote_s_rounding_holds_at_its_boundary_at_any_magnitude():
    """The grade-1 rule's own boundary (stage 246): "4,139,145.6" covers 4139145.65 to the
    quote's rounding exactly, as "2.7" covers 2.75."""
    from agent_runtime import plugin_sources

    for quote, value in (("4,139,145.6 m", 4139145.65), ("4,139,145.6 m", 4139145.55), ("T = 2.7 m", 2.75),
                         ("T = 2.7 m", 2.65)):
        got = plugin_sources._claimed_number("c", quote, {"expect": {"v": {"approx": value, "tol": 0.001}}})
        assert "value" in got, (quote, got)
    got = plugin_sources._claimed_number("c", "4,139,145.6 m", {"expect": {"v": 4139145.66}})
    assert "reason" in got


def test_a_claim_path_is_read_beside_the_wrapped_file_or_as_the_end_of_a_path(env):
    """Stage 252: C5 pointed create mode at examples/geodist and quoted that directory's README as
    "README.md". Three trials quoted the right sentence and were refused, because the path was
    read from the root, where another README lives."""
    env["README.md"] = "# a monorepo\n"
    env["examples/geodist/README.md"] = README
    prov = {"from": "repository", "repo": "octo/geodist", "commit": COMMIT, "path": "examples/geodist/core.py"}
    files = package(reproduces=QUOTE, provenance=prov)
    found = ps.verify_reproduction(files, sp.check(files))
    assert found["status"] == "verified", found
    assert found["claims"][0]["path"] == "examples/geodist/README.md", "the resolved path is recorded"

    # No provenance path: a unique file ending in the given path is the one meant.
    deep = {"from": "repository", "repo": "octo/geodist", "commit": COMMIT}
    claim = {"path": "geodist/README.md", "quote": QUOTE["quote"]}
    files = package(reproduces=claim, provenance=deep)
    assert ps.verify_reproduction(files, sp.check(files))["claims"][0]["path"] == "examples/geodist/README.md"

    # The quote is elsewhere entirely: the refusal names the file that holds it.
    env["docs/results.md"] = README
    claim = {"path": "NOTES.md", "quote": QUOTE["quote"]}
    files = package(reproduces=claim, provenance=deep)
    refused = ps.verify_reproduction(files, sp.check(files))
    assert refused["status"] == "refused"
    assert "docs/results.md" in refused["reason"] and "examples/geodist/README.md" in refused["reason"]


def test_a_tolerance_may_be_as_wide_as_the_quote_s_own_rounding():
    """Stage 252: C10's source printed "2.7"; the tool gives 2.73, which no tolerance under 1% of
    the value (0.027) can match to the quote, so a faithful tool could not reach grade 1."""
    got = ps._claimed_number("c", "T = 2.7 m", {"expect": {"v": {"approx": 2.73, "tol": 0.05}}})
    assert "value" in got, got
    got = ps._claimed_number("c", "T = 2.7 m", {"expect": {"v": {"approx": 2.73, "tol": 0.06}}})
    assert "too loose" in got["reason"] and "0.05" in got["reason"]
    # A precisely printed number keeps the 1% cap.
    got = ps._claimed_number("c", "202.42 km", {"expect": {"v": {"approx": 202.42, "tol": 3}}})
    assert "too loose" in got["reason"]


def test_a_missed_quote_is_answered_with_the_source_s_nearest_lines(env):
    """Stage 252: C9 and C11 quoted a paper from memory (a retyped glyph, two sentences joined
    with an ellipsis) and were refused with nothing to copy."""
    claim = dict(QUOTE, quote="Chicago to Urbana is 202.42 km … by haversine")
    files = package(reproduces=claim)
    refused = ps.verify_reproduction(files, sp.check(files))
    assert refused["status"] == "refused" and "one passage" in refused["reason"]
    assert any("202.42" in line for line in refused["nearest"])

    text = "Results\nThe mean distance was 202.42 km (σ = 3.1).\nOther text here.\n"
    near = ps.nearest_lines(text, "the mean distance was 202.42 km (sigma = 3.1)")
    assert near[0] == "The mean distance was 202.42 km (σ = 3.1)."


def _fetch_like_members(files):
    """As skill_sources.fetch_repository does: every path, and the files UNDER repo.path only."""
    def fetch(repo):
        head = repo.path.rstrip("/") + "/" if repo.path else ""
        return COMMIT, "MIT", sorted(files), {p[len(head):]: b for p, b in files.items() if p.startswith(head)}
    return fetch


def test_a_path_that_names_a_file_snapshots_its_directory():
    """C7 t3 on the server (stage 260): the model named the file it meant to wrap,
    latlon-ellipsoidal-vincenty.js. The path was read as a directory, nothing is under a file, and
    the snapshot held 0 files; the next step then pointed it at latlon-ellipsoidal-vincenty.js/README.md."""
    files = {"README.md": README.encode(), "latlon-ellipsoidal-vincenty.js": b"export function inverse() {}\n",
             "src/geod.ts": b"export const a = 6378137;\n", "src/notes.md": b"# notes\n"}
    got = ps.fetch_for_draft("conv::codeexec", "octo/geodesy", path="latlon-ellipsoidal-vincenty.js",
                             fetch=_fetch_like_members(files))
    paths = [f["path"] for f in got["files"]]
    assert "plugin_source/geodesy/latlon-ellipsoidal-vincenty.js" in paths and "plugin_source/geodesy/README.md" in paths
    assert got["named_file"] == "latlon-ellipsoidal-vincenty.js" and got["path"] == ""
    nested = ps.fetch_for_draft("conv::codeexec", "octo/geodesy", path="src/geod.ts",
                                fetch=_fetch_like_members(files))
    assert sorted(f["path"] for f in nested["files"]) == ["plugin_source/geodesy/geod.ts", "plugin_source/geodesy/notes.md"]
    assert nested["named_file"] == "src/geod.ts" and nested["path"] == "src"


def test_the_next_step_names_the_readme_of_the_directory_not_of_the_file(monkeypatch):
    from agent_runtime import create_mode

    files = {"README.md": README.encode(), "src/geod.ts": b"export const a = 1;\n", "src/README.md": b"# src\n"}
    monkeypatch.setattr(skill_sources, "fetch_repository", _fetch_like_members(files))
    tools = {t.name: t for t in create_mode.make_create_tools("conv::codeexec", "conv")}
    out = json.loads(tools["plugin_source_repository"].invoke({"url": "octo/geodesy", "path": "src/geod.ts"}))
    assert out["ok"] and out["named_file"] == "src/geod.ts"
    assert "src/README.md from the root" in out["next"] and "geod.ts/README.md" not in out["next"]
    assert "src/geod.ts" in out["next"], "the file the model named is the one to wrap"
