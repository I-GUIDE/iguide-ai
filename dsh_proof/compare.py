"""Run the same requests through the current agent and the dsh-based one, on the same model.

Current stack: ``api/server.py`` in local mode, called over ``/agent/chat/stream`` exactly as the
map UI calls it (it must already be running; see dsh_proof/README.md). dsh stack: the gateway in
this package, with the tool server in-process. Both use NCSA Lumen ``deepseek-v4-flash``, and both
run the same real tools against the same public services (Census TIGERweb, USGS 3DEP).

Writes ``<out>/results.json`` and one ``<stack>-<n>.answer.md`` per run. Counts the model requests
and tokens each stack reports, the tool calls it made, and the layers that reached the map.

    PYTHONPATH=$PWD AGENT_MODE=local python dsh_proof/compare.py --out <dir>
"""
from __future__ import annotations

import argparse
import json
import time
import urllib.request
from pathlib import Path
from typing import Any, Dict, List

# One conversation per stack, in order: the fourth request is a follow-up that needs the second
# one's numbers, which tests what each stack remembers between turns.
REQUESTS = [
    "Show me Champaign County, Illinois on the map.",
    "What is the mean elevation of each census tract in Champaign County, Illinois? "
    "Show it on the map as a choropleth.",
    "Show a hillshade of the terrain around Urbana, Illinois on the map.",
    "Of the census tracts you just measured, which one has the highest mean elevation, "
    "and how many metres higher is it than the lowest one?",
]


def run_current(base: str, query: str, thread_id: str, provider: str, model: str) -> Dict[str, Any]:
    body = json.dumps({"userQuery": query, "threadId": thread_id, "provider": provider,
                       "model": model, "agentDev": True, "usePersistentMemory": False}).encode()
    req = urllib.request.Request(base.rstrip("/") + "/agent/chat/stream", data=body,
                                 headers={"Content-Type": "application/json"}, method="POST")
    started = time.time()
    events: List[tuple] = []
    with urllib.request.urlopen(req, timeout=1800) as resp:
        name = None
        for raw in resp:
            line = raw.decode("utf-8", "replace").rstrip("\n")
            if line.startswith("event:"):
                name = line[6:].strip()
            elif line.startswith("data:") and name:
                try:
                    events.append((name, json.loads(line[5:])))
                except ValueError:
                    pass
    seconds = round(time.time() - started, 1)
    traces = [d for e, d in events if e == "agent_trace"]
    usage = [d.get("detail") or {} for d in traces if d.get("type") == "llm_usage"]
    tool_calls = [str(d.get("message") or "").split("(", 1)[0] for d in traces if d.get("type") == "tool_call"]
    result = next((d for e, d in reversed(events) if e == "result"), {})
    route = result.get("routeTrace") or {}
    return {
        "answer": result.get("answer") or "",
        "seconds": seconds,
        "llm_requests": len(usage),
        "input_tokens": sum(int(u.get("input_tokens") or 0) for u in usage),
        "output_tokens": sum(int(u.get("output_tokens") or 0) for u in usage),
        "tool_calls": tool_calls,
        "map_layers": sum(1 for e, _ in events if e == "map_layer"),
        "route": route.get("route"),
        "supervisor_actions": route.get("supervisor_actions"),
        "audit_severity": route.get("audit_severity"),
        "map_retry": any(d.get("type") == "map_layer_not_delivered" or "map_layer_not_delivered" in str(d.get("label"))
                         for d in traces),
    }


def run_dsh(gw, query: str, thread_id: str) -> Dict[str, Any]:
    r = gw.turn(query, thread_id)
    return {
        "answer": r.answer, "seconds": r.seconds, "llm_requests": r.llm_requests,
        "input_tokens": r.input_tokens, "output_tokens": r.output_tokens,
        "tool_calls": [c["name"] for c in r.tool_calls], "map_layers": len(r.map_layers),
        "verify_steers": r.verify_steers, "finish_reason": r.finish_reason,
        "tool_seconds": round(sum(c["seconds"] for c in r.tool_calls), 1),
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--out", required=True)
    ap.add_argument("--current", default="http://127.0.0.1:5055")
    ap.add_argument("--provider", default="lumen")
    ap.add_argument("--model", default="deepseek-v4-flash")
    ap.add_argument("--stacks", default="current,dsh")
    ap.add_argument("--tag", default=time.strftime("%H%M%S"))
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    stacks = a.stacks.split(",")
    results: Dict[str, List[Dict[str, Any]]] = {}

    if "current" in stacks:
        results["current"] = []
        for i, q in enumerate(REQUESTS, 1):
            print(f"[current] {i}/{len(REQUESTS)} {q[:60]}", flush=True)
            r = run_current(a.current, q, f"sess-cmp-cur-{a.tag}", a.provider, a.model)
            results["current"].append({"request": q, **r})
            (out / f"current-{i}.answer.md").write_text(r["answer"])
            print(f"   {r['seconds']}s, {r['llm_requests']} requests, tools={r['tool_calls']}", flush=True)

    if "dsh" in stacks:
        from dsh_proof import gateway, tool_server

        srv = tool_server.serve(18501, "cmp-gateway", "cmp-runtime")
        gw = gateway.DshGateway(tool_server="http://127.0.0.1:18501", gateway_token="cmp-gateway",
                                runtime_token="cmp-runtime", dsh_home=str(out / "dsh-home"),
                                work_root=str(out / "dsh-work"), provider=a.provider, model=a.model)
        results["dsh"] = []
        try:
            for i, q in enumerate(REQUESTS, 1):
                print(f"[dsh] {i}/{len(REQUESTS)} {q[:60]}", flush=True)
                r = run_dsh(gw, q, f"sess-cmp-dsh-{a.tag}")
                results["dsh"].append({"request": q, **r})
                (out / f"dsh-{i}.answer.md").write_text(r["answer"])
                print(f"   {r['seconds']}s, {r['llm_requests']} requests, tools={r['tool_calls']}", flush=True)
        finally:
            gw.close()
            srv.shutdown()

    path = out / "results.json"
    previous = json.loads(path.read_text()) if path.exists() else {}
    previous.update(results)
    path.write_text(json.dumps(previous, indent=2))
    print(f"wrote {path}")


if __name__ == "__main__":
    main()
