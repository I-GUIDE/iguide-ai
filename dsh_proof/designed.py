"""The conversation designed for the dsh comparison, run on any agent server, with full traces.

Four turns in one conversation, the same as ``compare.py``: a county on the map, mean elevation
per census tract as a choropleth, a hillshade raster, and a follow-up that needs the second turn's
numbers. Unlike the GIS harness tasks there is no exact expected value for most of it (the DEM's
resolution is the agent's choice), so each turn is checked for what it must DELIVER, read from the
event stream, not from the answer's wording:

* turn 1: a map layer reached the map;
* turn 2: ``zonal_stats_for_raster`` ran and a choropleth layer reached the map;
* turn 3: ``terrain_derivative`` ran with ``kind`` hillshade and a raster layer reached the map;
* turn 4: the answer names two Champaign County tract GEOIDs (17019…) and a difference in metres.

Every turn's raw SSE events go to ``<out>/<arm>/t<trial>/turn<N>.events.jsonl``; the summary to
``<out>/<arm>/summary.json``.

    PYTHONPATH=$PWD python dsh_proof/designed.py --base-url http://127.0.0.1:5311 --arm python --out runs/designed --trials 3
"""
from __future__ import annotations

import argparse
import json
import re
import uuid
from pathlib import Path
from typing import Any, Dict, List

TURNS = [
    "Show me Champaign County, Illinois on the map.",
    "What is the mean elevation of each census tract in Champaign County, Illinois? "
    "Show it on the map as a choropleth.",
    "Show a hillshade of the terrain around Urbana, Illinois on the map.",
    "Of the census tracts you just measured, which one has the highest mean elevation, "
    "and how many metres higher is it than the lowest one?",
]


def events(path: Path) -> List[Dict[str, Any]]:
    return [json.loads(l) for l in path.read_text().splitlines() if l.strip()] if path.exists() else []


def tool_calls(evs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for e in evs:
        d = e.get("data") or {}
        det = d.get("detail") if isinstance(d.get("detail"), dict) else {}
        if e["event"] in ("analysis", "code", "search") and d.get("type") == "tool_call":
            out.append({"name": det.get("name"), "args": det.get("args")})
    return out


def layers(evs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [e.get("data") or {} for e in evs if e["event"] == "map_layer"]


def check(turn: int, answer: str, evs: List[Dict[str, Any]]) -> Dict[str, bool]:
    calls, lay = tool_calls(evs), layers(evs)
    names = [c["name"] for c in calls]
    renders = {str(l.get("render") or l.get("kind") or "") for l in lay}
    raster = any(str(l.get("kind") or "").startswith("raster") or l.get("bounds") is not None
                 or "raster" in str(l.get("source") or "") or "image" in str(l.get("render") or "")
                 for l in lay)
    if turn == 1:
        return {"layer on the map": bool(lay)}
    if turn == 2:
        return {"zonal statistics ran": "zonal_stats_for_raster" in names,
                "choropleth on the map": "choropleth" in renders}
    if turn == 3:
        hill = any(c["name"] == "terrain_derivative" and "hill" in json.dumps(c.get("args") or {}).lower()
                   for c in calls)
        return {"hillshade computed": hill, "raster on the map": raster or "add_raster_layer" in names}
    geoids = set(re.findall(r"\b17019\d{6}\b", answer or ""))
    metres = re.search(r"\d+(?:\.\d+)?\s*(?:m\b|metres|meters)", answer or "", re.I)
    return {"two tracts named": len(geoids) >= 2, "difference in metres stated": bool(metres)}


def main() -> None:
    from gis_harness.client import run_turn

    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--base-url", required=True)
    ap.add_argument("--arm", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--trials", type=int, default=3)
    ap.add_argument("--provider", default="lumen")
    ap.add_argument("--model", default="deepseek-v4-flash")
    a = ap.parse_args()
    root = Path(a.out) / a.arm
    summary: List[List[Dict[str, Any]]] = []
    for trial in range(a.trials):
        thread = f"designed-{a.arm}-{trial}-{uuid.uuid4().hex[:8]}"
        tdir = root / f"t{trial}"
        tdir.mkdir(parents=True, exist_ok=True)
        rows = []
        for i, query in enumerate(TURNS, 1):
            raw = tdir / f"turn{i}.events.jsonl"
            turn = run_turn(a.base_url, query, provider=a.provider, model=a.model,
                            thread_id=thread, timeout_s=1500, raw_log=raw)
            evs = events(raw)
            usage = turn.get("usage") or []
            result = check(i, turn.get("answer") or "", evs)
            rows.append({"turn": i, "query": query, "seconds": turn.get("seconds"),
                         "calls": len(usage),
                         "prompt": sum(int(u.get("input_tokens") or 0) for u in usage),
                         "cached": sum(int(u.get("cached_input_tokens") or 0) for u in usage),
                         "output": sum(int(u.get("output_tokens") or 0) for u in usage),
                         "tools": [c["name"] for c in tool_calls(evs)], "layers": len(layers(evs)),
                         "checks": result, "ok": all(result.values()),
                         "route": turn.get("route"), "audit": turn.get("audit_severity"),
                         "error": turn.get("error"), "answer": turn.get("answer") or ""})
            # The map UI's replay reads the question from <turn>.json beside the events, as the
            # harness writes it; without it the screenshot says "the query was not recorded".
            (tdir / f"turn{i}.json").write_text(json.dumps(
                {"query": query, "answer": rows[-1]["answer"], "checks": result}, indent=1))
            print(f"{a.arm} t{trial} turn{i} {'OK ' if rows[-1]['ok'] else 'BAD'} "
                  f"{rows[-1]['seconds']}s calls={rows[-1]['calls']} tools={rows[-1]['tools']} "
                  f"checks={result}", flush=True)
        summary.append(rows)
        (root / "summary.json").write_text(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
