"""A skill from a public repository, written for another agent, installed and used on a matching
task (architecture stage 255; plugin-system-plan.md, skills: "a skill from a public repository of
skills written for another agent installs and is used on a matching task").

The import path (`POST /agent/skills/github`) was tested only against a fake GitHub. This driver
fetches a real skill through the server's own route, pinned to the commit it read, and then asks a
task that the skill's description matches: *trials* times with the skill installed and *trials*
times without it, each in a fresh conversation. A row records whether the model loaded the skill
(`load_skill` with its name), whether the answer matched every ``--expect`` pattern, and the
model and tool calls. The skill is deleted at the end, so the store is left as the run found it.

    python -m gis_harness.public_skill --url https://github.com/<owner>/<repo> --preview
    python -m gis_harness.public_skill --url ... --path skills/<name> \\
        --task "..." --expect "regex" --expect "regex" --trials 3 --model lumen:deepseek-v4-flash
"""
from __future__ import annotations

import argparse
import json
import re
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence

from gis_harness.create_tasks import RUNS, _headers, _stream


def preview(base_url: str, url: str, path: str = "", ref: str = "") -> Dict[str, Any]:
    import requests

    r = requests.post(f"{base_url}/agent/skills/github/preview", json={"url": url, "path": path, "ref": ref},
                      headers=_headers(), timeout=300)
    r.raise_for_status()
    return r.json()


def import_skill(base_url: str, url: str, path: str = "", ref: str = "") -> Dict[str, Any]:
    """Fetch and store the skill; the server installs it for the caller. Its record as served."""
    import requests

    r = requests.post(f"{base_url}/agent/skills/github", json={"url": url, "path": path, "ref": ref},
                      headers=_headers(), timeout=300)
    if r.status_code >= 400:
        raise RuntimeError(f"import refused ({r.status_code}): {r.text[:600]}")
    return r.json()


def _set_installed(base_url: str, skill_id: str, on: bool) -> None:
    import requests

    method = requests.post if on else requests.delete
    method(f"{base_url}/agent/skills/{skill_id}/install", json={}, headers=_headers(),
           timeout=60).raise_for_status()


def _delete(base_url: str, skill_id: str) -> None:
    import requests

    requests.delete(f"{base_url}/agent/skills/{skill_id}", headers=_headers(), timeout=60)


def loaded(turn: Mapping[str, Any], name: str) -> bool:
    """Whether the turn called ``load_skill`` for this skill (by its name, in any argument)."""
    for call in turn.get("tool_calls") or []:
        if call.get("name") != "load_skill":
            continue
        args = call.get("args")
        text = json.dumps(args) if not isinstance(args, str) else args
        if name and name in (text or ""):
            return True
    return False


def row(arm: str, name: str, expect: Sequence[str], turn: Mapping[str, Any]) -> Dict[str, Any]:
    answer = str(turn.get("answer") or "")
    names = [c.get("name") for c in turn.get("tool_calls") or []]
    matched = [bool(re.search(p, answer, re.I | re.S)) for p in expect]
    return {"arm": arm, "loaded": loaded(turn, name), "correct": bool(expect) and all(matched),
            "matched": matched, "model_calls": len(turn.get("usage") or []), "tool_calls": len(names),
            "tools": names, "seconds": round(float(turn.get("seconds") or 0), 1),
            "error": turn.get("error"), "answer": answer[:6000]}


def run(base_url: str, url: str, path: str, task: str, expect: Sequence[str], out_dir: Path, *,
        trials: int = 3, ref: str = "", provider: str = "", model: str = "", timeout_s: float = 900.0,
        stream: Optional[Callable[..., Dict[str, Any]]] = None,
        importer: Callable[..., Dict[str, Any]] = import_skill,
        set_installed: Callable[[str, str, bool], None] = _set_installed,
        delete: Callable[[str, str], None] = _delete) -> Dict[str, Any]:
    stream = stream or _stream
    out_dir.mkdir(parents=True, exist_ok=True)
    rec = importer(base_url, url, path, ref)
    skill_id, name = rec["id"], str(rec.get("name") or "")
    raw = out_dir / "events.jsonl"
    rows: List[Dict[str, Any]] = []

    def ask(arm: str) -> Dict[str, Any]:
        body: Dict[str, Any] = {"threadId": f"pubskill-{arm}-{uuid.uuid4().hex[:8]}", "agentDev": True,
                                "userQuery": task}
        if provider and model:
            body.update(provider=provider, model=model)
        got = row(arm, name, expect, stream(base_url, body, raw, timeout_s))
        print(json.dumps({k: got[k] for k in ("arm", "loaded", "correct", "model_calls", "seconds", "error")}),
              flush=True)
        return got

    try:
        rows += [ask("with") for _ in range(trials)]
        set_installed(base_url, skill_id, False)
        rows += [ask("without") for _ in range(trials)]
    finally:
        delete(base_url, skill_id)
    result = {"skill": {"id": skill_id, "name": name, "source": rec.get("source") or {},
                        "license": rec.get("license") or "", "issues": rec.get("issues") or []},
              "task": task, "expect": list(expect), "rows": rows, "summary": summarise(rows)}
    (out_dir / "result.json").write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
    return result


def summarise(rows: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for arm in ("with", "without"):
        mine = [r for r in rows if r["arm"] == arm]
        calls = sorted(r["model_calls"] for r in mine)
        out[arm] = {"trials": len(mine), "loaded": sum(r["loaded"] for r in mine),
                    "correct": sum(r["correct"] for r in mine),
                    "median_model_calls": calls[len(calls) // 2] if calls else None}
    return out


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--base-url", default="http://127.0.0.1:5002")
    ap.add_argument("--url", required=True)
    ap.add_argument("--path", default="")
    ap.add_argument("--ref", default="")
    ap.add_argument("--preview", action="store_true", help="list the skills the repository holds and stop")
    ap.add_argument("--task", default="")
    ap.add_argument("--expect", action="append", default=[], help="a regex the answer must match")
    ap.add_argument("--trials", type=int, default=3)
    ap.add_argument("--model", default="", help="provider:model, e.g. lumen:deepseek-v4-flash")
    ap.add_argument("--label", default="public-skill")
    ap.add_argument("--timeout", type=float, default=900.0)
    args = ap.parse_args(argv)
    if args.preview:
        print(json.dumps(preview(args.base_url, args.url, args.path, args.ref), indent=2))
        return 0
    if not args.task or not args.expect:
        ap.error("--task and at least one --expect are needed for a run")
    provider, _, model = args.model.partition(":")
    result = run(args.base_url, args.url, args.path, args.task, args.expect, RUNS / args.label,
                 trials=args.trials, ref=args.ref, provider=provider, model=model, timeout_s=args.timeout)
    print(json.dumps(result["summary"], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
