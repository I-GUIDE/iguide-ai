"""A multi-turn conversation through the HTTP API, for what single-turn harness tasks never reach.

Stage 103 changes how a long thread is fitted to the context budget (the sliding trim against
compaction in one-time steps, and where the turn's brief rides). Its two claims are about later
turns: the prompt cache keeps more of each request, and an earlier turn's results are still
available when a follow-up asks about them. This drives one conversation: the Chicago crime
Spatial Analysis example's three steps, then three questions only earlier turns can answer.

Per turn it records the answer, seconds, every model call's prompt and cached tokens (the
``llm_usage`` events), and the tools called. Recall is scored against the conversation's OWN
earlier answers (the figure the step-1 or step-2 answer stated), not a fixed expected value, so it
measures memory rather than analysis.

    PYTHONPATH=$PWD python dsh_proof/multiturn.py --base-url http://127.0.0.1:5059 --out run.json
"""
from __future__ import annotations

import argparse
import json
import re
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

REPO = Path(__file__).resolve().parent.parent
DEMO = REPO / "map-ui-prototype" / "public" / "demos" / "chicago-crime"

RECALL = [
    ("rate", "Without recomputing anything: what citywide violent crime rate per 1,000 residents "
             "did you report earlier, and which community area had the highest rate?"),
    ("moran", "Without recomputing anything: what global Moran's I value did the clustering "
              "test give earlier?"),
    ("regions", "Without recomputing anything: how many regions did the SKATER step produce, and "
                "which region had the highest mean rate?"),
]


def steps() -> List[str]:
    catalog = json.loads((REPO / "map-ui-prototype" / "src" / "demoCatalog.json").read_text())
    case = next(c for c in catalog if c["id"] == "chicago-crime")
    return [s["prompt"] for s in case["steps"]]


def numbers(text: str) -> List[str]:
    return re.findall(r"(?<![\w.])\d+(?:\.\d+)?", (text or "").replace(",", ""))


def first_after(text: str, pattern: str) -> Optional[str]:
    m = re.search(pattern + r"[^0-9]{0,80}?(\d+(?:\.\d+)?)", (text or "").replace(",", ""), re.I | re.S)
    return m.group(1) if m else None


def recall_score(kind: str, answer: str, earlier: Dict[str, str]) -> Optional[bool]:
    """Does the follow-up restate the figure an earlier turn stated? None when the earlier turn
    stated none (nothing to recall)."""
    if kind == "rate":
        want = earlier.get("rate")
    elif kind == "moran":
        want = earlier.get("moran")
    else:
        want = earlier.get("regions")
    if not want:
        return None
    try:
        w = float(want)
    except ValueError:
        return None
    return any(abs(float(n) - w) <= max(0.01, abs(w) * 0.005) for n in numbers(answer))


def main() -> None:
    from gis_harness.client import run_turn, upload

    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--base-url", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--provider", default="lumen")
    ap.add_argument("--model", default="deepseek-v4-flash")
    a = ap.parse_args()

    thread = f"mt-{uuid.uuid4().hex[:10]}"
    files = {p.name: p for p in sorted(DEMO.iterdir()) if p.is_file()}
    file_ids = upload(a.base_url, thread, files)
    turns: List[Dict[str, Any]] = []
    earlier: Dict[str, str] = {}
    plan = [("step", q) for q in steps()] + list(RECALL)
    for kind, query in plan:
        t0 = time.time()
        turn = run_turn(a.base_url, query, provider=a.provider, model=a.model,
                        file_ids=file_ids if not turns else None, thread_id=thread, timeout_s=1800)
        answer = turn.get("answer") or ""
        usage = turn.get("usage") or []
        row = {"kind": kind, "query": query[:120], "seconds": round(time.time() - t0, 1),
               "calls": len(usage),
               "prompt_tokens": sum(int(u.get("input_tokens") or 0) for u in usage),
               "cached_tokens": sum(int(u.get("cached_input_tokens") or 0) for u in usage),
               "first_call_prompt": int((usage[0] if usage else {}).get("input_tokens") or 0),
               "first_call_cached": int((usage[0] if usage else {}).get("cached_input_tokens") or 0),
               "tools": [c.get("name") for c in turn.get("tool_calls") or []],
               "error": turn.get("error"), "answer": answer}
        if kind == "step" and len(turns) == 0:
            earlier["rate"] = first_after(answer, r"citywide")
        if kind == "step" and len(turns) == 1:
            earlier["moran"] = first_after(answer, r"Moran'?s I")
        if kind == "step" and len(turns) == 2:
            earlier["regions"] = first_after(answer, r"(?:highest|top)[^.]{0,60}?(?:mean|average)?[^.]{0,20}?rate")
        if kind != "step":
            row["recall"] = recall_score(kind, answer, earlier)
        turns.append(row)
        print(f"{kind:8s} {row['seconds']:6.1f}s calls={row['calls']:2d} prompt={row['prompt_tokens']:7d} "
              f"cached={row['cached_tokens']:7d} recall={row.get('recall')}", flush=True)
    Path(a.out).write_text(json.dumps({"thread": thread, "earlier": earlier, "turns": turns}, indent=2))


if __name__ == "__main__":
    main()
