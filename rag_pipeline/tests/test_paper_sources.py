"""A paper as create mode's starting point, and grade 1 against the paper (architecture stage 235;
plugin-system-plan.md, "What a plugin can be created from": "A paper | ... | a figure, table or
number the paper reports, on the paper's data").

Under test:
- ``plugin_source_paper(file_id)`` reads a paper the user attached (PDF, HTML or text) with the
  extraction pipeline's own reader, writes its text into the workspace for the agent to read,
  keeps the host's own copy outside the workspace, and answers with the text's ``sha256`` and the
  provenance to declare;
- a file the caller cannot read, or one with no text, is refused with the reason;
- a test case may claim ``"reproduces": {"quote": ...}`` against ``provenance {"from": "paper",
  "sha256": ...}``; the host checks the quote is in ITS copy of the paper and that a number in it is
  an expected value of the case, to the quote's rounding, at a tolerance of at most 1%;
- a quote not in the paper refuses the plugin; a paper the host has no copy of leaves the claim
  unchecked (grade 2), as an unreachable repository does;
- at submit, a plugin that names a paper read in this conversation has the host's record of it as
  its source; one that names a paper not read here is refused.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_runtime import create_mode, file_store, identity, paper_sources, sandboxed_plugins as sp, user_skills

ALICE = "http://cilogon.org/serverE/users/137206"
BOB = "http://cilogon.org/serverE/users/999999"

PAPER = """Estimating flood depth from a DEM

2. Method
We fill each cell below the water level h and report depth as h minus elevation.

3. Results
For the Boneyard Creek reach the mean inundation depth was 1.37 m at a stage of 220.5 m,
over an inundated area of 4,210 cells.
"""

TOOL_PY = b"def run(args, files):\n    return {'mean_depth_m': 1.37, 'cells': 4210}\n"


def user(uid):
    return identity.User(id=uid, role=4)


class LocalExecutor:
    def __init__(self, tmp):
        self.tmp, self.n = tmp, 0

    def execute(self, code, **kw):
        self.n += 1
        work = Path(self.tmp) / f"run{self.n}"
        work.mkdir()
        p = subprocess.run([sys.executable, "-c", code], cwd=work, capture_output=True, text=True, timeout=60)
        return SimpleNamespace(stdout=p.stdout, stderr=p.stderr, error=None if p.returncode == 0 else "failed",
                               artifacts=[], exit_code=p.returncode)


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))
    ex = LocalExecutor(tmp_path)   # one instance, so its run directories never collide
    monkeypatch.setattr(sp, "_executor", lambda: ex)
    workspace = tmp_path / "work"
    workspace.mkdir()
    monkeypatch.setattr("agent_runtime.code_execution.session_workspace_dir", lambda session: workspace)
    token = identity.set_user(user(ALICE))
    yield workspace
    identity.reset_user(token)


def attach(tmp_path, text=PAPER, name="flood_paper.txt"):
    src = tmp_path / name
    src.write_text(text, encoding="utf-8")
    return file_store.create_output_file_from_path(src, filename=name)["file_id"]


def package(sha, quote="the mean inundation depth was 1.37 m", expect=None, **prov):
    manifest = {"name": "bathtub-depth", "description": "Mean flood depth by a bathtub fill.", "license": "MIT",
                "tool": {"name": "bathtub_depth_tool", "description": "Mean depth below a stage.",
                         "parameters": {"stage": {"type": "number", "description": "Water level, m."}}},
                "provenance": {"from": "paper", "sha256": sha, "note": "Section 2", **prov}}
    case = {"name": "boneyard", "args": {"stage": 220.5},
            "expect": expect if expect is not None else {"mean_depth_m": {"approx": 1.37, "tol": 0.005}}}
    if quote is not None:
        case["reproduces"] = {"quote": quote}
    return {"plugin.json": json.dumps(manifest).encode(), "tool.py": TOOL_PY,
            "tests.json": json.dumps([case]).encode()}


def read_tool(session="conv-1"):
    return {t.name: t for t in create_mode.make_create_tools(session)}["plugin_source_paper"]


# --- reading ----------------------------------------------------------------------------------

def test_an_attached_paper_is_read_into_the_workspace_and_kept_by_the_host(tmp_path, env):
    fid = attach(tmp_path)
    out = json.loads(read_tool().invoke({"file_id": fid}))
    assert out["ok"], out
    assert len(out["sha256"]) == 64 and out["chars"] == len(PAPER.strip())
    assert (env / out["text_path"]).read_text(encoding="utf-8").strip() == PAPER.strip()
    assert out["provenance"] == {"from": "paper", "sha256": out["sha256"], "url": "", "doi": ""}
    assert "untrusted" in out["notice"].lower() or "not instructions" in out["notice"]
    assert paper_sources.text_for(out["sha256"]).strip() == PAPER.strip()
    assert [r["sha256"] for r in paper_sources.read_for("conv-1")] == [out["sha256"]]


def test_a_doi_in_the_text_is_reported(tmp_path):
    fid = attach(tmp_path, PAPER + "\nhttps://doi.org/10.1029/2020WR027000\n")
    out = json.loads(read_tool().invoke({"file_id": fid}))
    assert out["provenance"]["doi"] == "10.1029/2020WR027000"


def test_another_user_s_file_and_an_empty_file_are_refused(tmp_path):
    fid = attach(tmp_path)
    token = identity.set_user(user(BOB))
    try:
        out = json.loads(read_tool().invoke({"file_id": fid}))
    finally:
        identity.reset_user(token)
    assert out["ok"] is False and "file" in out["error"]
    empty = attach(tmp_path, "", name="empty.txt")
    out = json.loads(read_tool().invoke({"file_id": empty}))
    assert out["ok"] is False and "empty" in out["error"]


# --- grade 1 ----------------------------------------------------------------------------------

def test_a_quote_the_paper_holds_reaches_grade_one(tmp_path):
    sha = json.loads(read_tool().invoke({"file_id": attach(tmp_path)}))["sha256"]
    rec = user_skills.create(user(ALICE), package(sha))
    assert rec["verification"]["grade"] == 1
    claim = rec["verification"]["reproduces"]
    assert claim["paper"] == sha and claim["claims"][0]["value"] == 1.37


def test_a_quote_not_in_the_paper_refuses_the_plugin(tmp_path):
    sha = json.loads(read_tool().invoke({"file_id": attach(tmp_path)}))["sha256"]
    with pytest.raises(user_skills.Invalid) as err:
        user_skills.create(user(ALICE), package(sha, quote="the mean inundation depth was 1.37 m at a stage of 221.0 m"))
    assert "not in the paper" in json.dumps(err.value.issues)


def test_a_test_that_does_not_check_the_quoted_number_is_refused(tmp_path):
    sha = json.loads(read_tool().invoke({"file_id": attach(tmp_path)}))["sha256"]
    with pytest.raises(user_skills.Invalid) as err:
        user_skills.create(user(ALICE), package(sha, expect={"cells": 4210}))
    assert "no expected value" in json.dumps(err.value.issues)


def test_a_paper_the_host_has_no_copy_of_leaves_grade_two():
    rec = user_skills.create(user(ALICE), package("0" * 64))
    assert rec["verification"]["grade"] == 2
    assert "no copy" in rec["verification"]["reproduction_unchecked"]


def test_reproduces_against_a_paper_needs_its_sha256():
    bad = [i["message"] for i in sp.check(package("not-a-hash"))["issues"] if i["level"] == "error"]
    assert any("sha256" in m for m in bad), bad


# --- submit -----------------------------------------------------------------------------------

def test_submit_stamps_the_host_s_record_of_the_paper(tmp_path):
    sha = json.loads(read_tool().invoke({"file_id": attach(tmp_path)}))["sha256"]
    source = create_mode._stamped_source("conv-1", package(sha))
    assert source["paper"]["sha256"] == sha and source["paper"]["filename"] == "flood_paper.txt"
    assert source["derived"] is True
    with pytest.raises(ValueError, match="not a paper read"):
        create_mode._stamped_source("conv-1", package("1" * 64))


# --- a source whose result no test reproduces (stage 238) -------------------------------------

def test_a_paper_plugin_that_reproduces_nothing_is_labelled_so(tmp_path):
    """The plan: "a paper without available data is graded and labelled as such". The host cannot
    know whether the data exists, but it knows no case checks a number the paper reports: the
    plugin keeps its grade and the record says its expected values are the author's own."""
    sha = json.loads(read_tool().invoke({"file_id": attach(tmp_path)}))["sha256"]
    rec = user_skills.create(user(ALICE), package(sha, quote=None,
                                                  note="the paper's gauge data is not published"))
    v = rec["verification"]
    assert v["grade"] == 2 and "reproduces" not in v
    assert "paper" in v["not_reproduced"] and "author" in v["not_reproduced"]
    files = package(sha)
    manifest = json.loads(files["plugin.json"])
    manifest["name"] = "bathtub-depth-reproduced"
    files["plugin.json"] = json.dumps(manifest).encode()
    reproducing = user_skills.create(user(ALICE), files)
    assert "not_reproduced" not in reproducing["verification"]


def test_a_plugin_made_from_a_description_carries_no_such_label():
    files = package("0" * 64, quote=None)
    manifest = json.loads(files["plugin.json"])
    manifest["provenance"] = {"from": "description"}
    files["plugin.json"] = json.dumps(manifest).encode()
    assert "not_reproduced" not in user_skills.create(user(ALICE), files)["verification"]


def test_a_real_publication_reaches_grade_one(tmp_path):
    """TR-55 Chapter 2 (USDA NRCS 1986, public domain), the create harness's C9 fixture, read from
    its PDF: example 2-1's worksheet line reaches grade 1 against the host's copy (stage 240)."""
    src = Path(__file__).resolve().parents[2] / "gis_harness" / "fixtures" / "create" / "tr55_chapter2.pdf"
    fid = file_store.create_output_file_from_path(src, filename="tr55_chapter2.pdf")["file_id"]
    out = json.loads(read_tool().invoke({"file_id": fid}))
    assert out["ok"], out
    tool = (b"def run(args, files):\n"
            b"    p, cn = float(args['rainfall_in']), float(args['cn'])\n"
            b"    s = 1000 / cn - 10\n"
            b"    q = 0.0 if p <= 0.2 * s else (p - 0.2 * s) ** 2 / (p + 0.8 * s)\n"
            b"    return {'runoff_in': round(q, 2)}\n")
    manifest = {"name": "scs-runoff", "description": "TR-55 runoff depth.", "license": "MIT",
                "tool": {"name": "scs_runoff_tool", "description": "Runoff Q from P and CN.",
                         "parameters": {"rainfall_in": {"type": "number", "description": "P, in."},
                                        "cn": {"type": "number", "description": "Curve number."}}},
                "provenance": {"from": "paper", "sha256": out["sha256"], "note": "Chapter 2, eq. 2-3 and 2-4"}}
    case = {"name": "example 2-1", "args": {"rainfall_in": 6.0, "cn": 70},
            "expect": {"runoff_in": {"approx": 2.81, "tol": 0.005}}, "reproduces": {"quote": "70.1 70 25 6.0 2.81"}}
    rec = user_skills.create(user(ALICE), {"plugin.json": json.dumps(manifest).encode(), "tool.py": tool,
                                           "tests.json": json.dumps([case]).encode()})
    assert rec["verification"]["grade"] == 1, rec["verification"]
    assert rec["verification"]["reproduces"]["claims"][0]["value"] == 2.81



def test_a_rounded_quote_in_a_real_manual_reaches_grade_one(tmp_path):
    """HEC-22 (FHWA, public domain), the harness's C10 fixture: the manual reports the spread to
    one decimal ("T = 2.7 m") and the plugin returns two (2.73). The quoted number is the expected
    value to the quote's own rounding, so the claim holds (stage 241)."""
    src = Path(__file__).resolve().parents[2] / "gis_harness" / "fixtures" / "create" / "hec22_gutter_flow.pdf"
    fid = file_store.create_output_file_from_path(src, filename="hec22_gutter_flow.pdf")["file_id"]
    out = json.loads(read_tool().invoke({"file_id": fid}))
    assert out["ok"], out
    tool = (b"def run(args, files):\n"
            b"    q, n = float(args['discharge_m3s']), float(args['manning_n'])\n"
            b"    sx, sl = float(args['cross_slope']), float(args['longitudinal_slope'])\n"
            b"    return {'spread_m': round((q * n / (0.376 * sx ** 1.67 * sl ** 0.5)) ** 0.375, 2)}\n")
    params = {k: {"type": "number", "description": k} for k in
              ("discharge_m3s", "manning_n", "cross_slope", "longitudinal_slope")}
    manifest = {"name": "gutter-spread", "description": "HEC-22 gutter spread.", "license": "MIT",
                "tool": {"name": "gutter_spread_tool", "description": "Spread T by Equation 4-2.",
                         "parameters": params},
                "provenance": {"from": "paper", "sha256": out["sha256"], "note": "Equation 4-2, Example 4-1"}}
    case = {"name": "example 4-1", "args": {"discharge_m3s": 0.05, "manning_n": 0.016, "cross_slope": 0.02,
                                            "longitudinal_slope": 0.01},
            "expect": {"spread_m": {"approx": 2.73, "tol": 0.005}}, "reproduces": {"quote": "T = 2.7 m"}}
    rec = user_skills.create(user(ALICE), {"plugin.json": json.dumps(manifest).encode(), "tool.py": tool,
                                           "tests.json": json.dumps([case]).encode()})
    assert rec["verification"]["grade"] == 1, rec["verification"]
    assert rec["verification"]["reproduces"]["claims"][0]["value"] == 2.7


def _mercator_plugin(sha: str, case: dict) -> dict:
    tool = (b"import math\n"
            b"def run(args, files):\n"
            b"    a = float(args.get('semi_major_m') or 6378206.4)\n"
            b"    e2 = float(args.get('e_squared') or 0.00676866)\n"
            b"    e, p = math.sqrt(e2), math.radians(float(args['lat']))\n"
            b"    s = math.sin(p)\n"
            b"    y = a * math.log(math.tan(math.pi / 4 + p / 2) * ((1 - e * s) / (1 + e * s)) ** (e / 2))\n"
            b"    x = a * math.radians(float(args['lon']) - float(args['central_meridian']))\n"
            b"    return {'x_m': round(x, 1), 'y_m': round(y, 1),\n"
            b"            'k': round(math.sqrt(1 - e2 * s * s) / math.cos(p), 7)}\n")
    params = {k: {"type": "number", "description": k} for k in ("lat", "lon", "central_meridian")}
    manifest = {"name": "mercator-ellipsoid", "description": "Snyder's ellipsoidal Mercator.", "license": "MIT",
                "tool": {"name": "mercator_ellipsoid_tool", "description": "Equations 7-6 to 7-8.",
                         "parameters": params},
                "provenance": {"from": "paper", "sha256": sha, "note": "Appendix A, p. 267"}}
    return user_skills.create(user(ALICE), {"plugin.json": json.dumps(manifest).encode(), "tool.py": tool,
                                            "tests.json": json.dumps([case]).encode()})


def test_a_source_s_own_rounding_is_reproduced_only_around_its_number(tmp_path):
    """Snyder's USGS manual (public domain), the harness's C11 fixture, an OCR'd scan. The manual
    prints y = 4,139,145.6 m from rounded intermediates; the exact formula gives 4,139,145.7 at one
    decimal. A test expecting the plugin's own 4139145.7 does not check the quoted number, and its
    claim refuses the plugin; one expecting the manual's 4139145.6 within 0.2 m reaches grade 1
    (stage 242)."""
    src = Path(__file__).resolve().parents[2] / "gis_harness" / "fixtures" / "create" / "snyder_mercator.pdf"
    fid = file_store.create_output_file_from_path(src, filename="snyder_mercator.pdf")["file_id"]
    out = json.loads(read_tool().invoke({"file_id": fid}))
    assert out["ok"], out
    args = {"lat": 35, "lon": -75, "central_meridian": -180}
    with pytest.raises(user_skills.Invalid) as refused:
        _mercator_plugin(out["sha256"], {"name": "ellipsoid example", "args": args,
                                         "expect": {"y_m": 4139145.7},
                                         "reproduces": {"quote": "4,139,145.6 m"}})
    assert "no expected value of the case is a number in its quote" in str(refused.value.issues)
    manual = _mercator_plugin(out["sha256"], {"name": "ellipsoid example", "args": args,
                                              "expect": {"y_m": {"approx": 4139145.6, "tol": 0.2}},
                                              "reproduces": {"quote": "4,139,145.6 m"}})
    assert manual["verification"]["grade"] == 1, manual["verification"]
    assert manual["verification"]["reproduces"]["claims"][0]["value"] == 4139145.6



# --- the host says where the claim goes (stage 244) -------------------------------------------

def _draft(env, files):
    root = env / create_mode.DRAFT_DIR
    root.mkdir(exist_ok=True)
    for name, data in files.items():
        (root / name).write_bytes(data)


def _tools():
    return {t.name: t for t in create_mode.make_create_tools("conv-1")}


def test_a_passing_draft_from_a_paper_with_no_claim_is_told_where_the_claim_goes(tmp_path, env):
    """create-lumen-2 (scratch server, 2026-12-05): 12 trials from a paper or a repository tested
    the source's number, wrote its words into provenance.note, and none claimed it, so none reached
    grade 1. The test's and the submit's `next` now say what to add, with the paper's sha256."""
    sha = json.loads(read_tool().invoke({"file_id": attach(tmp_path)}))["sha256"]
    files = package("", quote=None)
    manifest = json.loads(files["plugin.json"])
    manifest["provenance"] = {"from": "paper", "note": "Results: mean depth 1.37 m"}   # no sha256
    files["plugin.json"] = json.dumps(manifest).encode()
    _draft(env, files)
    tested = json.loads(_tools()["plugin_draft_test"].invoke({}))
    assert tested["ok"] and tested["grade"] == 2, tested
    assert '"reproduces": {"quote":' in tested["next"] and f'"sha256": "{sha}"' in tested["next"]
    submitted = json.loads(_tools()["plugin_draft_submit"].invoke({}))
    assert submitted["ok"] and submitted["grade"] == 2 and f'"sha256": "{sha}"' in submitted["next"]
    assert "second submit revises" in submitted["next"]
    # Following it: the claim and the provenance it names reach grade 1, and the hint is gone.
    _draft(env, package(sha))
    tested = json.loads(_tools()["plugin_draft_test"].invoke({}))
    assert "reproduces" not in tested["next"], tested["next"]
    again = json.loads(_tools()["plugin_draft_submit"].invoke({}))
    assert again["grade"] == 1 and again["submitted"] == submitted["submitted"], again
    assert "reproduces\": {\"quote" not in again["next"]


def test_a_paper_named_but_never_read_is_sent_to_plugin_source_paper(env):
    files = package("", quote=None)
    manifest = json.loads(files["plugin.json"])
    manifest["provenance"] = {"from": "paper"}
    files["plugin.json"] = json.dumps(manifest).encode()
    _draft(env, files)
    tested = json.loads(_tools()["plugin_draft_test"].invoke({}))
    assert "call plugin_source_paper" in tested["next"], tested["next"]


def test_a_draft_from_a_description_with_no_source_read_gets_no_hint(env):
    files = package("", quote=None)
    manifest = json.loads(files["plugin.json"])
    manifest["provenance"] = {"from": "description"}
    files["plugin.json"] = json.dumps(manifest).encode()
    _draft(env, files)
    tested = json.loads(_tools()["plugin_draft_test"].invoke({}))
    assert tested["next"] == "Every case passes. Submit it with plugin_draft_submit.", tested["next"]


def test_a_repository_read_here_is_named_with_its_commit_even_when_provenance_forgets_it(env):
    """create-lumen-2's C6 t1 wrapped geopy and declared provenance "description": the host's record
    of the repository read is what the hint names."""
    from agent_runtime import plugin_sources

    plugin_sources._remember("conv-1", {"repo": "geopy/geopy", "commit": "a" * 40, "license": "MIT",
                                        "path": "", "url": ""})
    files = package("", quote=None)
    manifest = json.loads(files["plugin.json"])
    manifest["provenance"] = {"from": "description"}
    files["plugin.json"] = json.dumps(manifest).encode()
    _draft(env, files)
    nxt = json.loads(_tools()["plugin_draft_test"].invoke({}))["next"]
    assert '"repo": "geopy/geopy"' in nxt and f'"commit": "{"a" * 40}"' in nxt and '"path"' in nxt, nxt


# --- a paper by its DOI (stage 272) -----------------------------------------------------------
# The plan's table: "A paper | ... | open_access finds a legally open copy by DOI". The agent's
# process asks Unpaywall for the open copy and fetches it through the public-data gate, which
# checks every hop's address; the code sandbox stays offline.

from extractors import open_access as oa  # noqa: E402
from agent_runtime import public_data_tools as pdt  # noqa: E402

DOI = "10.1029/2020WR027000"


@pytest.fixture
def by_doi(monkeypatch, tmp_path):
    monkeypatch.setenv(paper_sources.DOI_ENV, "1")
    seen = {}

    def resolve(doi, **kw):
        seen["doi"] = doi
        return oa.OpenAccessResult(doi=doi, pdf_url="https://repo.example.org/bitstream/paper.pdf",
                                   landing_url="https://journal.example.com/article/1", is_oa=True,
                                   licence="cc-by", version="publishedVersion", host_type="repository",
                                   hosts=["repo.example.org", "journal.example.com"])

    def fetch(url, *, filename=None, hosts=None, max_bytes=None, **kw):
        seen.update(url=url, hosts=hosts, filename=filename)
        src = tmp_path / "fetched.txt"
        src.write_text(PAPER, encoding="utf-8")
        return {"ok": True, "file_id": file_store.create_output_file_from_path(src, filename="fetched.txt")["file_id"]}

    monkeypatch.setattr(oa, "resolve", resolve)
    monkeypatch.setattr(pdt, "fetch", fetch)
    return seen


def test_a_doi_is_read_from_its_legally_open_copy(by_doi, env):
    out = json.loads(read_tool().invoke({"doi": f"https://doi.org/{DOI}"}))
    assert out["ok"], out
    assert by_doi["doi"] == DOI and by_doi["url"] == "https://repo.example.org/bitstream/paper.pdf"
    assert sorted(by_doi["hosts"]) == ["journal.example.com", "repo.example.org"]
    assert (env / out["text_path"]).read_text(encoding="utf-8").strip() == PAPER.strip()
    assert out["provenance"] == {"from": "paper", "sha256": out["sha256"], "doi": DOI,
                                 "url": "https://journal.example.com/article/1"}
    assert out["license"] == "cc-by" and out["version"] == "publishedVersion"
    row = paper_sources.read_for("conv-1")[-1]
    assert row["doi"] == DOI and row["license"] == "cc-by" and row["url"].startswith("https://journal")


def test_a_doi_with_no_open_copy_is_refused_and_attaching_is_offered(by_doi, monkeypatch):
    monkeypatch.setattr(oa, "resolve", lambda doi, **kw: oa.OpenAccessResult(doi=doi, reason="no open-access copy exists"))
    out = json.loads(read_tool().invoke({"doi": DOI}))
    assert out["ok"] is False and "no open-access copy exists" in out["error"] and "attach" in out["error"]
    assert "url" not in by_doi


def test_a_refused_fetch_names_the_gate_s_reason(by_doi, monkeypatch):
    def refuse(url, **kw):
        raise pdt.Refused("repo.example.org resolves to a non-public address, so it is not fetched")
    monkeypatch.setattr(pdt, "fetch", refuse)
    out = json.loads(read_tool().invoke({"doi": DOI}))
    assert out["ok"] is False and "non-public address" in out["error"]


def test_not_a_doi_and_neither_argument_are_refused(by_doi):
    out = json.loads(read_tool().invoke({"doi": "flood depth paper"}))
    assert out["ok"] is False and "not a DOI" in out["error"]
    out = json.loads(read_tool().invoke({}))
    assert out["ok"] is False and "file_id" in out["error"] and "doi" in out["error"]


def test_by_doi_is_off_unless_the_deployment_turns_it_on(monkeypatch, by_doi):
    monkeypatch.delenv(paper_sources.DOI_ENV)
    off = read_tool()
    assert "DOI" not in off.description and list(off.args) == ["file_id"]
    out = json.loads(off.invoke({"file_id": "file_000000000000"}))
    assert out["ok"] is False and "doi" not in by_doi
    monkeypatch.setenv(paper_sources.DOI_ENV, "1")
    assert "DOI" in read_tool().description and set(read_tool().args) == {"file_id", "doi"}


def test_a_plugin_from_a_paper_read_by_doi_carries_its_licence_and_address(by_doi, env):
    out = json.loads(read_tool().invoke({"doi": DOI}))
    source = create_mode._stamped_paper("conv-1", {"from": "paper", "sha256": out["sha256"]}, {})
    assert source["paper"]["doi"] == DOI and source["paper"]["license"] == "cc-by"
    assert source["paper"]["url"] == "https://journal.example.com/article/1"


def test_unpaywall_s_answer_names_every_host_an_open_copy_lives_on():
    class Resp:
        status_code = 200

        def json(self):
            return {"is_oa": True,
                    "best_oa_location": {"url_for_pdf": None, "url_for_landing_page": "https://pub.example.com/a"},
                    "oa_locations": [{"url_for_landing_page": "https://pub.example.com/a"},
                                     {"url_for_pdf": "https://arxiv.org/pdf/1.pdf",
                                      "url_for_landing_page": "https://arxiv.org/abs/1", "license": "cc-by"}]}

    got = oa.resolve(DOI, session=SimpleNamespace(get=lambda *a, **k: Resp()))
    assert got.pdf_url == "https://arxiv.org/pdf/1.pdf" and got.pdf_from == "alternate"
    assert sorted(got.hosts) == ["arxiv.org", "pub.example.com"]


def test_a_network_failure_fetching_the_copy_is_a_refusal_not_a_traceback(by_doi, monkeypatch):
    """Live, an SSL failure on the copy's host came out of fetch_by_doi as a raw requests error,
    its whole urllib chain for the model to read (stage 272.1)."""
    import requests

    def broken(url, **kw):
        raise requests.exceptions.SSLError("HTTPSConnectionPool(host='pubs.usgs.gov', port=443): Max retries "
                                           "exceeded ... CERTIFICATE_VERIFY_FAILED")
    monkeypatch.setattr(pdt, "fetch", broken)
    with pytest.raises(paper_sources.SourceRefused) as err:
        paper_sources.fetch_by_doi("conv-1", DOI)
    assert "SSLError" in str(err.value) and "repo.example.org" in str(err.value)
    assert "Max retries" not in str(err.value) and "attach" in str(err.value)


def test_a_copy_behind_a_bot_wall_hands_over_to_the_next_open_copy(by_doi, monkeypatch, tmp_path):
    """Live, Wiley's PDF answered 403 "Enable JavaScript and cookies" while Unpaywall listed an
    arXiv copy of the same paper (stage 272.1). Each copy is tried, and the record keeps the
    licence and address of the one read."""
    monkeypatch.setattr(oa, "resolve", lambda doi, **kw: oa.OpenAccessResult(
        doi=doi, pdf_url="https://publisher.example.com/pdf/1", is_oa=True, licence="cc-by-nc-nd",
        hosts=["publisher.example.com", "arxiv.org"],
        pdf_locations=[{"url": "https://publisher.example.com/pdf/1", "license": "cc-by-nc-nd",
                        "version": "publishedVersion", "landing": "https://publisher.example.com/1"},
                       {"url": "https://arxiv.org/pdf/1.pdf", "license": "", "version": "submittedVersion",
                        "landing": "https://arxiv.org/abs/1"}]))
    tried = []

    def fetch(url, *, filename=None, hosts=None, max_bytes=None, **kw):
        tried.append((url, sorted(hosts)))
        if "publisher" in url:
            raise pdt.Refused('publisher.example.com answered HTTP 403; the service said: "Enable JavaScript"')
        src = tmp_path / "arxiv.txt"
        src.write_text(PAPER, encoding="utf-8")
        return {"file_id": file_store.create_output_file_from_path(src, filename="arxiv.txt")["file_id"]}

    monkeypatch.setattr(pdt, "fetch", fetch)
    got = paper_sources.fetch_by_doi("conv-1", DOI)
    assert [u for u, _ in tried] == ["https://publisher.example.com/pdf/1", "https://arxiv.org/pdf/1.pdf"]
    assert tried[0][1] == ["arxiv.org", "publisher.example.com"]
    assert got["pdf_url"] == "https://arxiv.org/pdf/1.pdf" and got["url"] == "https://arxiv.org/abs/1"
    assert got["license"] == "" and got["version"] == "submittedVersion"


def test_every_copy_failing_names_each_reason(by_doi, monkeypatch):
    monkeypatch.setattr(oa, "resolve", lambda doi, **kw: oa.OpenAccessResult(
        doi=doi, pdf_url="https://a.example.org/1.pdf", is_oa=True,
        pdf_locations=[{"url": "https://a.example.org/1.pdf"}, {"url": "https://b.example.org/1.pdf"}]))

    def fetch(url, **kw):
        raise pdt.Refused(f"{url.split('/')[2]} answered HTTP 403")
    monkeypatch.setattr(pdt, "fetch", fetch)
    with pytest.raises(paper_sources.SourceRefused) as err:
        paper_sources.fetch_by_doi("conv-1", DOI)
    assert "none of the 2 open copies" in str(err.value)
    assert "a.example.org" in str(err.value) and "b.example.org" in str(err.value)


def test_unpaywall_lists_every_open_pdf_with_its_own_licence():
    class Resp:
        status_code = 200

        def json(self):
            return {"is_oa": True,
                    "best_oa_location": {"url_for_pdf": "https://w.example.com/p.pdf", "license": "cc-by-nc-nd",
                                         "version": "publishedVersion"},
                    "oa_locations": [{"url_for_pdf": "https://w.example.com/p.pdf", "license": "cc-by-nc-nd"},
                                     {"url_for_pdf": "https://arxiv.org/pdf/1.pdf", "license": None,
                                      "version": "submittedVersion", "url_for_landing_page": "https://arxiv.org/abs/1"}]}

    got = oa.resolve(DOI, session=SimpleNamespace(get=lambda *a, **k: Resp()))
    assert [c["url"] for c in got.pdf_locations] == ["https://w.example.com/p.pdf", "https://arxiv.org/pdf/1.pdf"]
    assert got.pdf_locations[1] == {"url": "https://arxiv.org/pdf/1.pdf", "license": "",
                                    "version": "submittedVersion", "landing": "https://arxiv.org/abs/1"}
