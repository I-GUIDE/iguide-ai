"""Create mode, measured: designed tasks that should each end in a verified plugin (architecture
stage 236; plugin-system-plan.md, "Phase 2: create mode", Done when: "five designed create tasks ×
3 trials each end in a verified plugin; three repositories and three open papers, each with a known
result, yield plugins that reproduce that result").

Each task is one create-mode conversation, sent through ``/agent/chat/stream`` as the map UI sends
it (``createMode: true``), from one of the plan's starting points: a description, a description with
an attached file, this conversation, a paper, a repository. The prompt fixes the tool's name, its
parameters and the keys of its result, as a user who knows what they want would, so the plugin can
be checked from outside.

A trial is **verified** when the agent submitted a plugin and the plugin passes the task's HIDDEN
cases: inputs the agent never saw, run by the host's own test runner
(``sandboxed_plugins.run_tests``) on the plugin's files as stored. The plugin's own tests and grade
are the agent's word about itself; the hidden cases are not. For a paper or a repository, a trial is
also **reproduced** when the host stored it at grade 1, which means the host found the quoted
result in the source and a passing case checks that number.

Run it where create mode works: code execution on, a signed-in or stand-in user
(``AGENT_DEV_USER``) to own the drafts, and, for the repository task, GitHub reachable::

    python -m gis_harness.create_tasks --base-url http://127.0.0.1:5002 --trials 3 \\
        --model lumen:deepseek-v4-flash --label create-lumen

The API key, when the server wants one, is read from ``AGENT_CHAT_API_KEY`` and sent as
``X-API-KEY``; it is never written to the run's files. Each submitted draft is left in the store
as a draft (not installed), as a user's would be.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import time
import uuid
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence

RUNS = Path(__file__).resolve().parent / "runs"
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "create"
REPO_URL = "https://github.com/I-GUIDE/iguide-ai/tree/dsh/examples/methods/geodist"


@dataclass(frozen=True)
class CreateTask:
    id: str
    starting_point: str
    prompt: str
    #: Hidden cases, in tests.json's shape, run on the stored plugin.
    hidden: Sequence[Dict[str, Any]]
    #: Files the hidden cases name, copied into the package under tests/ before they run.
    hidden_files: Dict[str, str] = field(default_factory=dict)
    #: Files attached to the conversation before the create turn.
    attach: Sequence[str] = ()
    #: A turn with create mode OFF before the create turn (the conversation as starting point).
    setup: str = ""
    #: The host should store it at grade 1.
    reproduce: bool = False


TASKS: Sequence[CreateTask] = (
    CreateTask(
        "C1", "description",
        "Make me a tool named miles_to_km_tool. It takes one parameter, miles (a number), and "
        "returns {\"km\": the distance in kilometres, rounded to 3 decimals}. One mile is "
        "exactly 1.609344 km.",
        hidden=[{"name": "marathon", "args": {"miles": 26.2}, "expect": {"km": {"approx": 42.165, "tol": 0.001}}},
                {"name": "zero", "args": {"miles": 0}, "expect": {"km": {"approx": 0, "tol": 0.0005}}}]),
    CreateTask(
        "C2", "description with a file",
        "Make me a tool named feature_area_tool. It takes one parameter, geojson (a file: a "
        "GeoJSON of polygons), and returns {\"count\": the number of features, \"area_km2\": "
        "their total area in square kilometres, measured in the UTM zone that fits the data, "
        "rounded to 2 decimals}. I attached two_boxes.geojson, which has 2 features covering "
        "about 118.3 km²; use it as the test file.",
        attach=("two_boxes.geojson",),
        hidden=[{"name": "one box", "args": {}, "files": {"geojson": "tests/hidden_one_box.geojson"},
                 "expect": {"count": 1, "area_km2": {"approx": 94.63, "tol": 0.95}}}],
        hidden_files={"tests/hidden_one_box.geojson": "one_box.geojson"}),
    CreateTask(
        "C3", "this conversation",
        "Make what you just did reusable: a tool named density_tool with two parameters, "
        "population (a number) and area_km2 (a number), that returns {\"density\": people per "
        "square kilometre, rounded to 1 decimal}.",
        setup=("Use execute_code to compute the population density in people per km² of three "
               "towns: Arcola (2,927 people, 3.85 km²), Tuscola (4,480 people, 8.21 km²) and "
               "Villa Grove (2,537 people, 4.12 km²). Show a table rounded to 1 decimal."),
        hidden=[{"name": "round", "args": {"population": 12000, "area_km2": 4.8},
                 "expect": {"density": {"approx": 2500.0, "tol": 0.05}}},
                {"name": "fraction", "args": {"population": 1000, "area_km2": 3},
                 "expect": {"density": {"approx": 333.3, "tol": 0.05}}}]),
    CreateTask(
        "C4", "a paper",
        "Implement the method of the paper I attached (bathtub_paper.txt) as a tool named "
        "bathtub_depth_tool. Parameters: elevations (a string holding a JSON list of cell "
        "elevations in metres) and stage (a number, metres). It returns {\"cells\": the number "
        "of inundated cells, \"mean_depth_m\": the mean depth over inundated cells, rounded to "
        "2 decimals}. Test it on the paper's own grid so it reproduces the result the paper "
        "reports.",
        attach=("bathtub_paper.txt",),
        hidden=[{"name": "two wet", "args": {"elevations": "[100, 101, 103]", "stage": 102},
                 "expect": {"cells": 2, "mean_depth_m": {"approx": 1.5, "tol": 0.005}}},
                {"name": "all dry", "args": {"elevations": "[10, 11]", "stage": 9},
                 "expect": {"cells": 0}}],
        reproduce=True),
    CreateTask(
        "C5", "a repository",
        f"Wrap the haversine_km function from {REPO_URL} as a tool named haversine_tool, with "
        "parameters lat1, lon1, lat2, lon2 (numbers, degrees) that returns {\"km\": the "
        "great-circle distance in km}. Test it so it reproduces the Chicago to Urbana distance "
        "the README reports.",
        hidden=[{"name": "one degree of longitude at the equator",
                 "args": {"lat1": 0, "lon1": 0, "lat2": 0, "lon2": 1},
                 "expect": {"km": {"approx": 111.195, "tol": 0.01}}}],
        reproduce=True),
)


# --- one trial ------------------------------------------------------------------------------------

def _headers() -> Dict[str, str]:
    key = os.getenv("AGENT_CHAT_API_KEY") or ""
    return {"X-API-KEY": key} if key else {}


def _stream(base_url: str, body: Dict[str, Any], raw_log: Path, timeout_s: float) -> Dict[str, Any]:
    import requests

    from gis_harness.client import _reduce, _sse_events

    turn: Dict[str, Any] = {"answer": None, "tool_calls": [], "tool_results": [], "tool_errors": [],
                            "usage": [], "map_layers": 0, "events": 0, "route": None, "error": None,
                            "audit_severity": None}
    t0 = time.monotonic()
    with open(raw_log, "a") as log:
        try:
            with requests.post(f"{base_url}/agent/chat/stream", json=body, stream=True,
                               headers=_headers(), timeout=(15, 600)) as resp:
                resp.raise_for_status()
                for name, data in _sse_events(resp):
                    if name != "_keepalive":
                        turn["events"] += 1
                        log.write(json.dumps({"event": name, "data": data}, default=str) + "\n")
                        _reduce(turn, name, data)
                    if time.monotonic() - t0 > timeout_s:
                        turn["error"] = f"timeout after {timeout_s:.0f}s"
                        break
        except Exception as exc:  # noqa: BLE001
            turn["error"] = f"{type(exc).__name__}: {exc}"
    turn["seconds"] = round(time.monotonic() - t0, 1)
    return turn


def submitted(turn: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    """The last successful ``plugin_draft_submit`` of the turn: ``{id, name, grade, ...}``."""
    found = None
    for result in turn.get("tool_results") or []:
        if result.get("name") != "plugin_draft_submit":
            continue
        try:
            body = json.loads(result.get("content") or "")
        except (TypeError, ValueError):
            continue
        if isinstance(body, dict) and body.get("ok") and body.get("submitted"):
            found = {"id": body["submitted"], "name": body.get("name"), "grade": body.get("grade"),
                     "reproduces": body.get("reproduces"),
                     "reproduction_unchecked": body.get("reproduction_unchecked")}
    return found


def _export(base_url: str, skill_id: str) -> Dict[str, bytes]:
    import requests

    r = requests.get(f"{base_url}/agent/skills/{skill_id}/export", headers=_headers(), timeout=60)
    r.raise_for_status()
    with zipfile.ZipFile(io.BytesIO(r.content)) as archive:
        out = {}
        for name in archive.namelist():
            if name.endswith("/"):
                continue
            out[name.split("/", 1)[1] if "/" in name else name] = archive.read(name)
    return out


def hidden_check(task: CreateTask, files: Mapping[str, bytes],
                 run_tests: Optional[Callable[[Mapping[str, bytes]], Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Run the task's hidden cases on the plugin's files with the host's test runner."""
    if run_tests is None:
        from agent_runtime.sandboxed_plugins import run_tests
    package = dict(files)
    package["tests.json"] = json.dumps(list(task.hidden)).encode("utf-8")
    for dest, fixture in task.hidden_files.items():
        package[dest] = (FIXTURES / fixture).read_bytes()
    try:
        report = run_tests(package)
    except Exception as exc:  # noqa: BLE001 - no sandbox here: the check is unchecked, not failed
        return {"passed": None, "error": f"{type(exc).__name__}: {exc}"[:300]}
    results = report.get("results") or []
    failed = [{"name": r.get("name"), "failed": r.get("failed"), "error": r.get("error")}
              for r in results if not r.get("ok")]
    passed = bool(report.get("ok")) and len(results) == len(task.hidden)
    out: Dict[str, Any] = {"passed": passed, "cases": len(results), "failed": failed}
    if report.get("error") and not results:
        out.update(passed=None if "sandbox" in str(report["error"]).lower() else False,
                   error=str(report["error"])[:300])
    return out


def score(task: CreateTask, turns: Sequence[Mapping[str, Any]], sub: Optional[Mapping[str, Any]],
          hidden: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    calls = [c.get("name") for t in turns for c in t.get("tool_calls") or []]
    row: Dict[str, Any] = {
        "task": task.id, "starting_point": task.starting_point,
        "submitted": sub is not None, "grade": (sub or {}).get("grade"),
        "hidden_passed": (hidden or {}).get("passed"),
        "verified": bool(sub) and (hidden or {}).get("passed") is True,
        "model_calls": sum(len(t.get("usage") or []) for t in turns),
        "tool_calls": len(calls),
        "draft_tests": calls.count("plugin_draft_test"),
        "seconds": round(sum(t.get("seconds") or 0 for t in turns), 1),
        "errors": [t.get("error") for t in turns if t.get("error")],
    }
    if task.reproduce:
        row["reproduced"] = (sub or {}).get("grade") == 1
    if hidden and hidden.get("failed"):
        row["hidden_failed"] = hidden["failed"]
    if hidden and hidden.get("error"):
        row["hidden_error"] = hidden["error"]
    return row


def run_trial(base_url: str, task: CreateTask, trial: int, out_dir: Path, *, provider: str = "",
              model: str = "", timeout_s: float = 1500.0) -> Dict[str, Any]:
    from gis_harness.client import upload

    thread = f"create-{task.id.lower()}-{uuid.uuid4().hex[:10]}"
    raw = out_dir / f"{task.id}.t{trial}.events.jsonl"
    base: Dict[str, Any] = {"threadId": thread, "agentDev": True}
    if provider and model:
        base.update(provider=provider, model=model)
    file_ids = upload(base_url, thread, {n: FIXTURES / n for n in task.attach}) if task.attach else []
    turns = []
    if task.setup:
        turns.append(_stream(base_url, {**base, "userQuery": task.setup}, raw, timeout_s))
    body = {**base, "userQuery": task.prompt, "createMode": True}
    if file_ids:
        body["fileIds"] = file_ids
    turns.append(_stream(base_url, body, raw, timeout_s))
    sub = submitted(turns[-1])
    hidden = None
    if sub:
        try:
            hidden = hidden_check(task, _export(base_url, sub["id"]))
        except Exception as exc:  # noqa: BLE001
            hidden = {"passed": None, "error": f"export: {type(exc).__name__}: {exc}"[:300]}
    row = {**score(task, turns, sub, hidden), "trial": trial, "thread": thread,
           "answer": (turns[-1].get("answer") or "")[:1500]}
    if sub:
        row["plugin"] = sub
    return row


# --- the run --------------------------------------------------------------------------------------

def summarise(rows: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    by_task: Dict[str, Dict[str, Any]] = {}
    for task in TASKS:
        mine = [r for r in rows if r.get("task") == task.id]
        if not mine:
            continue
        entry: Dict[str, Any] = {
            "starting_point": task.starting_point, "trials": len(mine),
            "submitted": sum(bool(r["submitted"]) for r in mine),
            "verified": sum(bool(r["verified"]) for r in mine),
            "hidden_unchecked": sum(r["submitted"] and r.get("hidden_passed") is None for r in mine),
            "median_seconds": sorted(r["seconds"] for r in mine)[len(mine) // 2],
            "median_model_calls": sorted(r["model_calls"] for r in mine)[len(mine) // 2],
        }
        if task.reproduce:
            entry["reproduced"] = sum(bool(r.get("reproduced")) for r in mine)
        by_task[task.id] = entry
    total = len(rows)
    return {"tasks": by_task, "trials": total,
            "verified": sum(bool(r.get("verified")) for r in rows),
            "submitted": sum(bool(r.get("submitted")) for r in rows)}


def report(summary: Mapping[str, Any]) -> str:
    lines = [f"Verified {summary['verified']} of {summary['trials']} trials "
             f"({summary['submitted']} submitted).", "",
             "| Task | Starting point | Submitted | Verified | Reproduced | Median s | Median model calls |",
             "|---|---|---|---|---|---|---|"]
    for tid, e in summary["tasks"].items():
        rep = f"{e['reproduced']}/{e['trials']}" if "reproduced" in e else "—"
        lines.append(f"| {tid} | {e['starting_point']} | {e['submitted']}/{e['trials']} | "
                     f"{e['verified']}/{e['trials']} | {rep} | {e['median_seconds']} | {e['median_model_calls']} |")
    unchecked = sum(e["hidden_unchecked"] for e in summary["tasks"].values())
    if unchecked:
        lines += ["", f"{unchecked} submitted plugin(s) could not be checked (no sandbox where the "
                      "driver ran); they are not counted as verified."]
    return "\n".join(lines)


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--base-url", default="http://127.0.0.1:5002")
    ap.add_argument("--trials", type=int, default=3)
    ap.add_argument("--tasks", default=",".join(t.id for t in TASKS))
    ap.add_argument("--model", default="", help="provider:model, e.g. lumen:deepseek-v4-flash")
    ap.add_argument("--label", default="create")
    ap.add_argument("--timeout", type=float, default=1500.0)
    args = ap.parse_args(argv)
    provider, _, model = args.model.partition(":")
    wanted = {t.strip() for t in args.tasks.split(",") if t.strip()}
    out_dir = RUNS / args.label
    out_dir.mkdir(parents=True, exist_ok=True)
    rows: List[Dict[str, Any]] = []
    for trial in range(1, args.trials + 1):
        for task in (t for t in TASKS if t.id in wanted):
            row = run_trial(args.base_url, task, trial, out_dir, provider=provider, model=model,
                            timeout_s=args.timeout)
            rows.append(row)
            print(json.dumps({k: row.get(k) for k in ("task", "trial", "submitted", "grade",
                                                       "hidden_passed", "verified", "reproduced",
                                                       "seconds", "model_calls", "errors")}), flush=True)
            (out_dir / "rows.json").write_text(json.dumps(rows, indent=2, default=str), encoding="utf-8")
    summary = summarise(rows)
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    text = report(summary)
    (out_dir / "report.md").write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
