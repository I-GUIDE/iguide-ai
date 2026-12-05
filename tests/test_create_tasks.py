"""The create-mode driver of stage 236 (gis_harness/create_tasks.py). The model runs on the
prototype server; offline, these check that the driver reads a submit, runs the hidden cases
through the host's test runner on the stored files, and scores a trial as verified only when the
hidden cases pass."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from gis_harness import create_tasks as ct

TASK = {t.id: t for t in ct.TASKS}


def submit_result(**body):
    """As the stream carries it: a ToolMessage repr, cut at the trace's 1,200 characters."""
    text = "content='" + json.dumps(body) + "' name='plugin_draft_submit' tool_call_id='call_1'"
    return {"name": "plugin_draft_submit", "content": " ".join(text.split())[:1200] + "..."}


def test_the_last_successful_submit_s_id_is_read_from_a_cut_repr():
    long_next = "x" * 2000   # the submit result's own text runs past the trace's limit
    turn = {"tool_results": [submit_result(ok=True, submitted="sk_0a8f372403c3", name="x", grade=2, next=long_next),
                             submit_result(ok=False, error="duplicate"),
                             submit_result(ok=True, submitted="sk_6d6f72ad054f", name="x", grade=1,
                                           reproduces=[{"value": 0.95}], next=long_next)]}
    assert ct.submitted(turn) == {"id": "sk_6d6f72ad054f"}
    assert ct.submitted({"tool_results": [submit_result(ok=False, error="no", submitted="sk_000000000000")]}) is None


@pytest.fixture
def local(monkeypatch, tmp_path):
    """The host's test runner, with the sandbox replaced by this interpreter in a temp dir."""
    from agent_runtime import sandboxed_plugins as sp

    class Ex:
        n = 0

        def execute(self, code, **kw):
            Ex.n += 1
            work = tmp_path / f"r{Ex.n}"
            work.mkdir()
            for spec in kw.get("input_files") or []:
                (work / spec["dest"]).write_bytes(Path(spec["source"]).read_bytes())
            p = subprocess.run([sys.executable, "-c", code], cwd=work, capture_output=True, text=True, timeout=120)
            return SimpleNamespace(stdout=p.stdout, stderr=p.stderr, error=None if p.returncode == 0 else "failed",
                                   artifacts=[], exit_code=p.returncode)

    monkeypatch.setattr(sp, "_executor", lambda: Ex())
    return sp.run_tests


def plugin(name, params, code):
    manifest = {"name": name.replace("_tool", "").replace("_", "-"), "description": "d", "license": "MIT",
                "tool": {"name": name, "description": "d",
                         "parameters": {p: {"type": t, "description": p} for p, t in params.items()}}}
    return {"plugin.json": json.dumps(manifest).encode(), "tool.py": code.encode(),
            "tests.json": b"[]"}


BATHTUB_RIGHT = """
import json
def run(args, files):
    els = json.loads(args["elevations"]); s = float(args["stage"])
    wet = [s - e for e in els if e < s]
    return {"cells": len(wet), "mean_depth_m": round(sum(wet) / len(wet), 2) if wet else 0}
"""

BATHTUB_WRONG = """
import json
def run(args, files):
    els = json.loads(args["elevations"]); s = float(args["stage"])
    wet = [s - e for e in els if e < s]
    return {"cells": len(wet), "mean_depth_m": round(sum(wet) / len(els), 2)}   # over every cell
"""


def test_hidden_cases_pass_a_right_plugin_and_fail_a_wrong_one(local):
    params = {"elevations": "string", "stage": "number"}
    right = ct.hidden_check(TASK["C4"], plugin("bathtub_depth_tool", params, BATHTUB_RIGHT), local)
    wrong = ct.hidden_check(TASK["C4"], plugin("bathtub_depth_tool", params, BATHTUB_WRONG), local)
    assert right == {"passed": True, "cases": 2, "failed": []}
    assert wrong["passed"] is False and wrong["failed"][0]["name"] == "two wet"


def test_a_hidden_file_reaches_the_plugin(local):
    code = """
import geopandas as gpd
def run(args, files):
    g = gpd.read_file(files["geojson"])
    return {"count": len(g), "area_km2": round(g.to_crs(g.estimate_utm_crs()).area.sum() / 1e6, 2)}
"""
    out = ct.hidden_check(TASK["C2"], plugin("feature_area_tool", {"geojson": "file"}, code), local)
    assert out["passed"] is True, out


def test_a_trial_is_verified_only_when_the_hidden_cases_pass():
    turns = [{"tool_calls": [{"name": "plugin_draft_test"}, {"name": "plugin_draft_submit"}],
              "usage": [{}, {}, {}], "seconds": 40.0}]
    sub = {"id": "sk_a", "grade": 2}
    ok = ct.score(TASK["C4"], turns, sub, {"passed": True})
    bad = ct.score(TASK["C4"], turns, sub, {"passed": False, "failed": [{"name": "two wet"}]})
    unchecked = ct.score(TASK["C4"], turns, sub, {"passed": None, "error": "no sandbox"})
    none = ct.score(TASK["C1"], turns, None, None)
    assert ok["verified"] and not bad["verified"] and not unchecked["verified"] and not none["verified"]
    assert ok["reproduced"] is False and "reproduced" not in none
    assert ok["model_calls"] == 3 and ok["draft_tests"] == 1


def test_the_summary_counts_each_task():
    rows = [ct.score(TASK["C4"], [{"usage": [{}], "seconds": 10}], {"id": "a", "grade": 1}, {"passed": True}),
            ct.score(TASK["C4"], [{"usage": [{}], "seconds": 20}], {"id": "b", "grade": 2}, {"passed": False}),
            ct.score(TASK["C1"], [{"usage": [{}], "seconds": 5}], None, None)]
    s = ct.summarise(rows)
    assert s["verified"] == 1 and s["submitted"] == 2 and s["trials"] == 3
    assert s["tasks"]["C4"]["reproduced"] == 1 and s["tasks"]["C1"]["submitted"] == 0
    assert "Verified 1 of 3 trials" in ct.report(s)


def test_one_task_per_starting_point_and_three_repositories_with_their_fixtures():
    assert [t.starting_point for t in ct.TASKS] == ["description", "description with a file",
                                                    "this conversation", "a paper", "a repository",
                                                    "a repository", "a repository", "a paper",
                                                    "a paper", "a paper", "a paper",
                                                    "this conversation, as a skill",
                                                    "this conversation, as a skill",
                                                    "this conversation, as a skill",
                                                    "a description, as layer rules"]
    repos = {t.prompt.split("https://github.com/")[1].split()[0].split("/tree/")[0] for t in ct.TASKS
             if t.starting_point == "a repository"}
    assert repos == {"I-GUIDE/iguide-ai", "geopy/geopy", "chrisveness/geodesy"}
    for t in ct.TASKS:
        for name in [*t.attach, *t.hidden_files.values()]:
            assert (ct.FIXTURES / name).is_file(), name
    paper = (ct.FIXTURES / "bathtub_paper.txt").read_text()
    assert "mean inundation depth over the\ninundated cells is 0.95 m" in paper


def test_the_paper_s_reported_number_is_what_its_method_gives():
    els, stage = [218.9, 219.4, 220.1, 221.0, 219.8], 220.5
    wet = [stage - e for e in els if e < stage]
    assert len(wet) == 4 and round(sum(wet) / len(wet), 2) == 0.95


# --- the follow-up, with the plugin and without it ----------------------------------------------

def test_a_right_answer_states_the_number_within_its_tolerance():
    assert ct.answer_correct("The mean depth is **1.20 m** over 3 cells.", (1.2, 0.005))
    assert ct.answer_correct("About 3,935.7 km.", (3935.7, 0.1))
    assert not ct.answer_correct("About 3,936 km.", (3935.7, 0.1))
    assert not ct.answer_correct("Cell 2 of 5 is 1.4 m deep.", (1.2, 0.005))
    assert not ct.answer_correct("", (1.2, 0.005))


def test_every_task_has_a_follow_up_its_tool_answers():
    for t in ct.TASKS:
        if t.kind == "layer_rules":     # applied in the page: no turn can ask with it (stage 263)
            assert t.tool in t.prompt and not t.follow_up and t.rule_probes, t.id
            continue
        named = t.skill_name if t.kind == "skill" else t.tool
        assert t.tool and named and named in t.prompt and t.follow_up and t.follow_up_answer, t.id
        for name in t.follow_up_attach:
            assert (ct.FIXTURES / name).is_file(), name


def test_the_follow_up_asks_with_the_plugin_then_without_and_always_takes_it_away(tmp_path, monkeypatch):
    calls, state = [], {"on": False}
    monkeypatch.setattr("gis_harness.client.upload", lambda *a, **k: ["file_000000000001"])

    def install(base, plugin, on, installed=""):
        state["on"] = on
        calls.append(("install", plugin["zip"]) if on else ("remove", installed))
        return "sk_restored" if on else ""

    def stream(base, body, raw, timeout):
        installed = state["on"]
        calls.append(("ask", body["userQuery"][:10], "fileIds" in body))
        if installed:
            return {"answer": "It is 1.20 m.", "tool_calls": [{"name": "bathtub_depth_tool"}], "usage": [{}, {}]}
        return {"answer": "Roughly 1.2 m.", "tool_calls": [{"name": "execute_code"}] * 2, "usage": [{}] * 5}

    rows = [{"task": "C4", "verified": True, "plugin": {"id": "sk_bath", "zip": "C4.t1.plugin.zip"}},
            {"task": "C1", "verified": False, "plugin": {"id": "sk_miles", "zip": "C1.t1.plugin.zip"}}]
    out = ct.run_follow_up("http://x", rows, tmp_path, trials=2, install=install, stream=stream)
    assert [c[0] for c in calls] == ["install", "ask", "ask", "remove", "ask", "ask"]
    assert calls[0] == ("install", "C4.t1.plugin.zip") and calls[3] == ("remove", "sk_restored")
    assert [r["arm"] for r in out] == ["with", "with", "without", "without"]
    assert out[0]["used_tool"] and out[0]["model_calls"] == 2 and not out[2]["used_tool"]
    s = ct.summarise_follow_up(out)["C4"]
    assert s["with"] == {"trials": 2, "correct": 2, "used_tool": 2, "median_model_calls": 2}
    assert s["without"]["median_model_calls"] == 5
    assert "| C4 | 2/2 | 2/2 | 2 | 2/2 | 5 |" in ct.report_follow_up(ct.summarise_follow_up(out))

    calls.clear()

    def broken(base, body, raw, timeout):
        raise RuntimeError("stream died")

    with pytest.raises(RuntimeError):
        ct.run_follow_up("http://x", rows, tmp_path, trials=1, install=install, stream=broken)
    assert calls == [("install", "C4.t1.plugin.zip"), ("remove", "sk_restored")]


def test_each_trial_reads_the_host_s_record_saves_the_draft_and_deletes_it(tmp_path, monkeypatch):
    """Stage 236.1: trials share an owner and a tool name, so a draft left in the store is the next
    trial's draft. The trial reads grade and verification from the host's record, keeps the files
    as a zip, checks them, and deletes the draft."""
    order = []
    monkeypatch.setattr(ct, "_stream", lambda *a, **k: {
        "tool_results": [submit_result(ok=True, submitted="sk_7cf0538e12d0", next="y" * 1500)],
        "tool_calls": [], "usage": [{}], "seconds": 3.0, "answer": "done"})
    monkeypatch.setattr("gis_harness.client.upload", lambda *a, **k: ["file_000000000001"])
    monkeypatch.setattr(ct, "record", lambda base, sid: order.append(("record", sid)) or {
        "id": sid, "name": "bathtub-depth", "tool": "bathtub_depth_tool", "grade": 1,
        "reproduces": {"paper": "ab", "claims": []}})
    files = {"plugin.json": b"{}", "tool.py": b"def run(a, f): return {}\n", "tests.json": b"[]"}
    monkeypatch.setattr(ct, "_export", lambda base, sid: order.append(("export", sid)) or files)
    monkeypatch.setattr(ct, "hidden_check", lambda task, f, run_tests=None: order.append(("hidden",)) or {"passed": True})
    monkeypatch.setattr(ct, "_delete", lambda base, sid: order.append(("delete", sid)))
    row = ct.run_trial("http://x", TASK["C4"], 1, tmp_path)
    assert order == [("record", "sk_7cf0538e12d0"), ("export", "sk_7cf0538e12d0"), ("hidden",),
                     ("delete", "sk_7cf0538e12d0")]
    assert row["verified"] and row["reproduced"] and row["grade"] == 1
    import zipfile
    with zipfile.ZipFile(row["plugin"]["zip"]) as z:
        assert sorted(z.namelist()) == ["plugin.json", "tests.json", "tool.py"]
    order.clear()
    ct.run_trial("http://x", TASK["C4"], 2, tmp_path, keep_drafts=True)
    assert ("delete", "sk_7cf0538e12d0") not in order


def test_the_repositories_hidden_numbers_are_the_ellipsoid_s():
    """C6 and C7's hidden values, recomputed with pyproj's geodesics (Karney), so a hidden case
    cannot be wrong where the method is right."""
    from pyproj import Geod

    g = Geod(ellps="WGS84")
    tasks = {t.id: t for t in ct.TASKS}
    for case in tasks["C6"].hidden:
        a = case["args"]
        miles = g.inv(a["lon1"], a["lat1"], a["lon2"], a["lat2"])[2] / 1609.344
        assert abs(miles - case["expect"]["miles"]["approx"]) <= case["expect"]["miles"]["tol"], case["name"]
    for case in tasks["C7"].hidden:
        a = case["args"]
        lon, lat, _ = g.fwd(a["lon"], a["lat"], a["bearing_deg"], a["distance_m"])
        assert abs(lat - case["expect"]["lat"]["approx"]) <= case["expect"]["lat"]["tol"], case["name"]
        assert abs(lon - case["expect"]["lon"]["approx"]) <= case["expect"]["lon"]["tol"], case["name"]
    lon, lat, _ = g.fwd(-105.0, 40.0, 300, 250000)
    assert ct.answer_correct(f"{lat:.4f}", tasks["C7"].follow_up_answer)
    miles = g.inv(-104.9903, 39.7392, -122.3321, 47.6062)[2] / 1609.344
    assert ct.answer_correct(f"{miles:.2f}", tasks["C6"].follow_up_answer)


def test_c8_s_numbers_follow_from_its_paper():
    """The paper's reported 0.209, the hidden file's 0.405 (one building capped at 1) and the
    follow-up's 0.255 over 40 buildings, recomputed from Table 1's coefficients."""
    import csv
    import re as _re

    paper = (ct.FIXTURES / "damage_paper.txt").read_text()
    coef = {k: (float(a), float(b)) for k, a, b in
            _re.findall(r"^\s+(R1|R2|C1)\s+.*?\s(0\.\d+)\s+(0\.\d+)\s*$", paper, _re.M)}
    assert set(coef) == {"R1", "R2", "C1"}

    def mean(rows):
        d = [0.0 if x <= 0 else min(1.0, coef[c][0] * x ** coef[c][1]) for c, x in rows]
        return sum(d) / len(d)

    table2 = [(c, float(x)) for c, x in _re.findall(r"^\s+(R1|R2|C1)\s+(\d+\.\d)\s*$", paper, _re.M)]
    assert len(table2) == 6 and round(mean(table2), 3) == 0.209
    assert "the mean damage fraction is 0.209" in paper

    def rows(name):
        with open(ct.FIXTURES / name) as fh:
            return [(r["class"], float(r["depth_m"])) for r in csv.DictReader(fh)]

    c8 = {t.id: t for t in ct.TASKS}["C8"]
    hidden = rows("damage_hidden.csv")
    assert any(coef[c][0] * x ** coef[c][1] > 1 for c, x in hidden), "the cap is exercised"
    expect = c8.hidden[0]["expect"]["mean_damage"]
    assert abs(mean(hidden) - expect["approx"]) <= expect["tol"]
    assert ct.answer_correct(f"{mean(rows('buildings_40.csv')):.3f}", c8.follow_up_answer)
    assert len(rows("buildings_40.csv")) == 40


def test_a_right_c8_plugin_passes_its_hidden_case_and_a_wrong_one_does_not(local):
    right = """
import csv
K = {"R1": (0.28, 0.62), "R2": (0.21, 0.71), "C1": (0.17, 0.83)}
def run(args, files):
    with open(files["buildings"]) as fh:
        rows = list(csv.DictReader(fh))
    d = [0.0 if float(r["depth_m"]) <= 0 else min(1.0, K[r["class"]][0] * float(r["depth_m"]) ** K[r["class"]][1])
         for r in rows]
    return {"mean_damage": round(sum(d) / len(d), 3), "count": len(d)}
"""
    uncapped = right.replace("min(1.0, ", "(")
    ok = ct.hidden_check(TASK["C8"], plugin("depth_damage_tool", {"buildings": "file"}, right), local)
    bad = ct.hidden_check(TASK["C8"], plugin("depth_damage_tool", {"buildings": "file"}, uncapped), local)
    assert ok["passed"] is True, ok
    assert bad["passed"] is False


def test_c9_s_numbers_are_the_chapter_s_own():
    """TR-55 Chapter 2 as the extraction pipeline reads it: example 2-1's worksheet reports 2.81,
    Table 2-1 holds the hidden values, and the runoff equation with Ia = 0.2S gives each of them,
    with no runoff where the rain does not exceed the initial abstraction."""
    from extractors.publication_extractor import read_document

    text = " ".join(read_document(str(ct.FIXTURES / "tr55_chapter2.pdf"))[0].split())
    assert "70.1 70 25 6.0 2.81" in text, "example 2-1: CN 70, 25-year storm, P 6.0 in, Q 2.81 in"
    assert "4.0 .06 .18 .33 .53 .76 1.03 1.33 1.67 2.04" in text   # Table 2-1, P 4.0, CN 40 to 80
    assert text.split("3.0 .00 .02 .09 ")[1].split()[9] == "2.77"   # Table 2-1, P 3.0, CN 98

    def runoff(p, cn):
        s = 1000 / cn - 10
        return 0.0 if p <= 0.2 * s else (p - 0.2 * s) ** 2 / (p + 0.8 * s)

    assert round(runoff(6.0, 70), 2) == 2.81
    c9 = {t.id: t for t in ct.TASKS}["C9"]
    for case in c9.hidden:
        a, e = case["args"], case["expect"]["runoff_in"]
        assert abs(round(runoff(a["rainfall_in"], a["cn"]), 2) - e["approx"]) <= e["tol"], case["name"]
    s60 = 1000 / 60 - 10
    assert round((1.0 - 0.2 * s60) ** 2 / (1.0 + 0.8 * s60), 2) > 0.005, "the bare equation fails that case"
    assert ct.answer_correct(f"{runoff(3.5, 85):.2f}", c9.follow_up_answer)


def test_c10_s_numbers_are_the_manual_s_own():
    """HEC-22 section 4.3 as the extraction pipeline reads it: Equation 4-2 with Ku = 0.376 and
    Example 4-1's spread of 2.7 m, recomputed, and the hidden values from the same equation."""
    from extractors.publication_extractor import read_document

    text = " ".join(read_document(str(ct.FIXTURES / "hec22_gutter_flow.pdf"))[0].split())
    assert "Ku = 0.376" in text and "T = 2.7 m" in text and "Example 4-1" in text

    def spread(q, n, sx, sl):
        return (q * n / (0.376 * sx ** 1.67 * sl ** 0.5)) ** 0.375

    assert round(spread(0.05, 0.016, 0.020, 0.010), 1) == 2.7
    c10 = {t.id: t for t in ct.TASKS}["C10"]
    for case in c10.hidden:
        a, e = case["args"], case["expect"]["spread_m"]
        got = spread(a["discharge_m3s"], a["manning_n"], a["cross_slope"], a["longitudinal_slope"])
        assert abs(round(got, 2) - e["approx"]) <= e["tol"], case["name"]
    assert ct.answer_correct(f"{spread(0.12, 0.015, 0.025, 0.02):.2f}", c10.follow_up_answer)


def test_c11_s_numbers_are_the_manual_s_own():
    """Snyder's USGS manual as the extraction pipeline reads its OCR layer: equations 7-6 to 7-8
    and the ellipsoid example, recomputed. Exactly, y is 4,139,145.66 m; the manual prints
    4,139,145.6 because it rounded its intermediates, so the example is matched with a tolerance
    around the manual's number (stage 242)."""
    import math

    from extractors.publication_extractor import read_document

    text = " ".join(read_document(str(ct.FIXTURES / "snyder_mercator.pdf"))[0].split())
    for quoted in ("MERCATOR PROJECTION (ELLIPSOID)", "e2 = 0.00676866", "11688673.7 m",
                   "4,139,145.6 m", "1.2194146", "(7-8)"):
        assert quoted in text, quoted

    def merc(lat, lon, lon0, a=6378206.4, e2=0.00676866):
        e, p = math.sqrt(e2), math.radians(lat)
        s = math.sin(p)
        y = a * math.log(math.tan(math.pi / 4 + p / 2) * ((1 - e * s) / (1 + e * s)) ** (e / 2))
        return {"x_m": a * math.radians(lon - lon0), "y_m": y, "k": math.sqrt(1 - e2 * s * s) / math.cos(p)}

    ex = merc(35, -75, -180)
    assert round(ex["x_m"], 1) == 11688673.7 and round(ex["k"], 7) == 1.2194146
    assert 0.05 < ex["y_m"] - 4139145.6 < 0.1        # the manual's own rounding, not ours
    c11 = {t.id: t for t in ct.TASKS}["C11"]
    for case in c11.hidden:
        a = dict(case["args"])
        extra = {"a": a.pop("semi_major_m"), "e2": a.pop("e_squared")} if "semi_major_m" in a else {}
        got = merc(a["lat"], a["lon"], a["central_meridian"], **extra)
        for key, want in case["expect"].items():
            assert abs(got[key] - want["approx"]) <= want["tol"], (case["name"], key)
    assert ct.answer_correct(f"{merc(50, 0, 0)['y_m']:.1f}", c11.follow_up_answer)


# --- skills saved from a conversation (stage 251) ---------------------------------------------

def test_a_skill_task_re_asks_its_own_setup_with_its_files_and_its_numbers_are_the_data_s():
    """The plan's measure is the conversation's own answer, reproduced: the follow-up is the setup
    word for word. S1's 118.30 km² is the two boxes measured in UTM 16N (pyproj), S2's 0.255 is
    C8's follow-up on the same paper and CSV."""
    import geopandas as gpd

    for t in (t for t in ct.TASKS if t.kind == "skill" and t.id != "S3"):
        assert t.follow_up == t.setup and list(t.follow_up_attach) == list(t.attach), t.id
        assert t.tool == "load_skill" and not t.hidden and t.skill_mentions, t.id
    s1 = TASK["S1"]
    g = gpd.read_file(ct.FIXTURES / "two_boxes.geojson")
    km2 = g.to_crs(g.estimate_utm_crs()).area.sum() / 1e6
    assert abs(km2 - s1.follow_up_answer[0]) < 0.01 and s1.follow_up_answer[1] <= 0.01 * km2
    assert TASK["S2"].follow_up_answer == TASK["C8"].follow_up_answer


def test_a_saved_skill_is_verified_only_as_a_skill_that_names_its_method():
    s1 = TASK["S1"]
    good = {"SKILL.md": b"---\nname: feature-area-utm\ndescription: d\n---\n1. Reproject to UTM.\n"}
    assert ct.skill_check(s1, good, "skill")["passed"] is True
    assert "stored as 'plugin'" in ct.skill_check(s1, good, "plugin")["failed"][0]["failed"]
    vague = {"SKILL.md": b"---\nname: feature-area-utm\ndescription: d\n---\n1. Measure it.\n"}
    assert "does not name ['utm']" in ct.skill_check(s1, vague, "skill")["failed"][0]["failed"]
    assert ct.skill_check(s1, {}, "skill")["passed"] is False


def test_a_skill_trial_attaches_its_files_to_the_setup_and_checks_the_skill(tmp_path, monkeypatch):
    bodies = []

    def stream(base, body, raw, timeout):
        bodies.append(body)
        results = ([submit_result(ok=True, submitted="sk_5a1e00000001")] if body.get("createMode") else [])
        return {"tool_results": results, "tool_calls": [], "usage": [{}], "seconds": 1.0, "answer": "ok"}

    monkeypatch.setattr(ct, "_stream", stream)
    monkeypatch.setattr("gis_harness.client.upload", lambda *a, **k: ["file_000000000001"])
    monkeypatch.setattr(ct, "record", lambda base, sid: {"id": sid, "name": "feature-area-utm",
                                                         "tool": None, "grade": None, "kind": "skill"})
    monkeypatch.setattr(ct, "_export", lambda base, sid: {
        "SKILL.md": b"---\nname: feature-area-utm\ndescription: d\n---\nUse the UTM zone.\n"})
    monkeypatch.setattr(ct, "hidden_check", lambda *a, **k: pytest.fail("a skill has no hidden cases"))
    monkeypatch.setattr(ct, "_delete", lambda base, sid: None)
    row = ct.run_trial("http://x", TASK["S1"], 1, tmp_path)
    assert [b.get("createMode", False) for b in bodies] == [False, True]
    assert bodies[0]["fileIds"] == ["file_000000000001"], "the setup's work needs the file"
    assert row["verified"] and row["plugin"]["kind"] == "skill"



def test_main_context_tokens_are_told_from_a_subagent_s_by_the_usage_label():
    """Stage 256: the plan's "fewer tokens in the main context" is read from each call's agent
    label; a child's calls are labelled ``subagent_<name>``."""
    turns = [{"tool_calls": [{"name": "spawn_subagent"}, {"name": "plugin_draft_submit"}], "seconds": 5,
              "usage": [{"input_tokens": 1000, "agent": "agent"}, {"input_tokens": 300, "agent": "subagent_reader"},
                        {"input_tokens": 400, "agent": "subagent_reader"}, {"input_tokens": 1200}]}]
    row = ct.score(TASK["C4"], turns, None, None)
    assert row["main_input_tokens"] == 2200 and row["child_input_tokens"] == 700 and row["subagents"] == 1
    s = ct.summarise([row])
    assert s["tasks"]["C4"]["median_main_input_tokens"] == 2200 and "| 2200 | 1 |" in ct.report(s)


def test_a_switch_is_set_for_the_run_and_put_back(monkeypatch):
    import requests

    calls = []

    class R:
        def __init__(self, body=None):
            self.body = body or {}

        def raise_for_status(self):
            return None

        def json(self):
            return self.body

    monkeypatch.setattr(requests, "get", lambda url, **kw: calls.append(("GET", url)) or R({"disabled": []}))
    monkeypatch.setattr(requests, "put", lambda url, json, **kw: calls.append(("PUT", url, json["on"])) or R())
    monkeypatch.setattr(ct, "_main", lambda args: calls.append(("RUN",)) or 0)
    assert ct.main(["--base-url", "http://x", "--switch", "subagents=off"]) == 0
    assert calls == [("GET", "http://x/agent/tool-switches"),
                     ("PUT", "http://x/agent/tool-switches/subagents", False), ("RUN",),
                     ("GET", "http://x/agent/tool-switches"),
                     ("PUT", "http://x/agent/tool-switches/subagents", True)]


# --- layer rules (stage 263) -----------------------------------------------------------------------

def _rules_pkg(rules):
    return {"plugin.json": json.dumps({"name": "tidy-osm", "description": "d",
                                       "layer_rules": rules}).encode()}


GOOD_RULES = [{"when": {"tool": "overpass_search"}, "group": "OpenStreetMap", "hide_older": True},
              {"when": {"label": "buffer"}, "color": "orange", "opacity": 0.3}]


def test_rules_that_do_what_was_asked_are_verified_and_a_css_orange_counts():
    l1 = TASK["L1"]
    assert ct.rules_check(l1, _rules_pkg(GOOD_RULES), "plugin")["passed"] is True
    css = [GOOD_RULES[0], {"when": {"label": "Buffer"}, "color": "#FFA500", "opacity": 0.3}]
    assert ct.rules_check(l1, _rules_pkg(css), "plugin")["passed"] is True


@pytest.mark.parametrize("rules, probe", [
    ([GOOD_RULES[0]], "School buffer 1 km"),                                         # one rule missing
    ([{**GOOD_RULES[0], "hide_older": False}, GOOD_RULES[1]], "Schools"),            # all stay visible
    ([GOOD_RULES[0], {**GOOD_RULES[1], "color": "red"}], "School buffer 1 km"),      # wrong colour
    ([GOOD_RULES[0], {**GOOD_RULES[1], "opacity": 30}], "layer_rules"),              # 30, not 0.3
    ([{"group": "OpenStreetMap", "hide_older": True}, GOOD_RULES[1]], "Champaign County"),  # matches all
])
def test_rules_that_do_something_else_are_not_verified_and_say_where(rules, probe):
    out = ct.rules_check(TASK["L1"], _rules_pkg(rules), "plugin")
    assert out["passed"] is False and probe in [f["name"] for f in out["failed"]]


def test_a_package_without_rules_is_not_verified():
    out = ct.rules_check(TASK["L1"], {"plugin.json": b'{"name": "tidy-osm"}'}, "plugin")
    assert out["passed"] is False and out["failed"][0]["name"] == "layer_rules"


def test_s3_re_asks_without_the_conventions_and_its_number_is_theirs():
    """S3's follow-up is its setup with the survey's conventions taken off (stage 271), asked of a
    second survey with the same conventions (stage 278): the skills saved live wrote the first
    survey's answer, 0.091, into SKILL.md. Only the skill has the conventions, and no number in it
    answers the second file. 0.194 is the paper's curve on depth in feet above the ground,
    converted, less the first-floor height; each reading that drops a convention, and the first
    survey's answer, is far outside it."""
    import csv

    s3 = TASK["S3"]
    first, second = "survey_ft.csv", "survey_ft_north.csv"
    assert s3.setup.replace(first, second).startswith(s3.follow_up)
    assert "feet" in s3.setup and "feet" not in s3.follow_up and s3.tool == "load_skill"
    assert list(s3.attach) == ["damage_paper.txt", first]
    assert list(s3.follow_up_attach) == ["damage_paper.txt", second]
    coef = {"R1": (0.28, 0.62), "R2": (0.21, 0.71), "C1": (0.17, 0.83)}
    paper = (ct.FIXTURES / "damage_paper.txt").read_text()
    assert all(f"{k}" in paper and f"{a:.2f}    {b:.2f}" in paper for k, (a, b) in coef.items())

    def mean(name, depth):
        out = []
        for r in csv.DictReader((ct.FIXTURES / name).open()):
            a, b = coef[r["class"]]
            d = depth(float(r["depth"]), float(r["ffh"]))
            out.append(0.0 if d <= 0 else min(1.0, a * d ** b))
        return sum(out) / len(out)

    right, tol = s3.follow_up_answer

    def converted(ft, ffh):
        return ft * 0.3048 - ffh

    assert abs(mean(second, converted) - right) < tol
    assert abs(mean(first, converted) - 0.091) < 0.0005          # the setup's own answer
    assert abs(0.091 - right) > 0.08
    for wrong in (lambda ft, ffh: ft, lambda ft, ffh: ft * 0.3048, lambda ft, ffh: ft - ffh):
        assert abs(mean(second, wrong) - right) > 0.06
    assert ct.skill_check(s3, {"SKILL.md": b"Convert feet to metres, then subtract ffh."}, "skill")["passed"]
