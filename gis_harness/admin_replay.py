"""Replay past stages as admin-mode runs, to measure how many admin mode could have done
(architecture stage 215).

Each stage in ``STAGES`` is a commit on this branch that a person (or a coding agent) made. The
replay gives admin mode the stage's own "why", the request and the observation that started it,
exactly as its architecture entry records them, on the stage's parent commit. Admin mode never
sees the "what changed" half or the commit. It then grades the result two ways:

- **the gate**, as a real run would (a dry run, scope ``core``): its verdict and reasons;
- **the stage's own tests, hidden from the engine**: the test files the stage added or changed
  (``test_*.py`` under the test directories, and for a frontend stage its ``*.check.ts`` files
  with their ``check:*`` scripts), put over the admin run's change and run. A hidden test can fail
  only because it names things differently from the admin run's own choice, so a failure here is
  for a person to read, not a verdict. The report keeps each diff for that.

A stage counts as handed off when the gate passes and the hidden tests pass. Run it where admin
mode runs (the agent's container on a scratch server, with its model, its grading image and
``AGENT_ADMIN_SOURCE``):

    python -m gis_harness.admin_replay --out runs/admin_replay [--stage 197 --stage 201]

It writes ``<out>/<stage>.json`` per stage and ``<out>/summary.md``. Each stage takes a whole
admin run, minutes to tens of minutes on Lumen's deepseek-v4-flash.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Sequence

ARCH_DOC = "docs/agent-architecture-changes.md"
TEST_DIRS = ("rag_pipeline/tests/", "tests/")
FRONTEND = "map-ui-prototype"


@dataclass(frozen=True)
class Stage:
    id: str          # the stage number, as its entry's anchor has it ("209.1")
    sha: str         # the commit that made it; the run starts on its parent
    kind: str        # backend, frontend or both: for the report


#: Stages the last 78 commits hold that pass the core scope by paths after stages 213 and 214,
#: chosen to span the kinds of change (2026-12-04). Small to large, backend and frontend.
STAGES: Sequence[Stage] = (
    Stage("209.1", "cc51f7f", "frontend"),
    Stage("197", "7dbf8a5", "backend"),
    Stage("201", "ed25115", "backend"),
    Stage("203", "725e917", "backend"),
    Stage("199", "213589c", "backend"),
    Stage("170.1", "f61fbec", "backend"),
    Stage("162", "5627664", "backend"),
    Stage("211", "58d6d75", "backend"),
    Stage("178", "eb3d653", "frontend"),
)

_CHANGE_HEAD = re.compile(r"^\*\*(What changed|Change|Changes|The change|Now)\b", re.M)


def scratch_dir() -> Path:
    """Where the driver makes its temporary trees: under the code-execution work root, the path
    the agent and the host share. The grading containers mount a tree by its host path, so a tree
    in the container's own /tmp mounted as an empty directory (the scratch server, stage 215,
    which had to set TMPDIR by hand)."""
    import os

    root = Path(os.getenv("AGENT_CODE_EXEC_WORK_ROOT") or "/tmp/iguide_codeexec") / "harness_tmp"
    root.mkdir(parents=True, exist_ok=True)
    return root


def git(repo: Path, *args: str, text: bool = True) -> Any:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=text, check=True).stdout


def entry(doc: str, stage_id: str) -> str:
    """The architecture entry of ``stage_id``, heading included."""
    anchor = "{#stage-" + stage_id.replace(".", "-") + "}"
    at = doc.find(anchor)
    if at < 0:
        raise KeyError(f"no entry with {anchor}")
    start = doc.rfind("\n## ", 0, at) + 1
    end = doc.find("\n## ", at)
    return doc[start:end if end > 0 else len(doc)].strip()


def task_of(doc: str, stage_id: str) -> str:
    """What admin mode is asked: the entry's title and its "why", up to where it says what changed."""
    text = entry(doc, stage_id)
    head, _, body = text.partition("\n")
    title = re.sub(r"\s*\{#[^}]+\}\s*$", "", head.lstrip("# ").strip())
    title = re.sub(r"^Stages? [\d.]+( and [\d.]+)?\s*[—-]\s*", "", title)
    cut = _CHANGE_HEAD.search(body)
    why = (body[:cut.start()] if cut else body).strip()
    return (f"{title}\n\n{why}\n\nMake the change this asks for, with tests that fail without it, "
            "and record it in the architecture doc.")


def hidden_files(repo: Path, sha: str) -> Dict[str, List[str]]:
    """The tests the stage brought: Python test files and frontend check files it added or changed."""
    rows = [line.split("\t") for line in git(repo, "diff", "--name-status", "--no-renames", f"{sha}^", sha).splitlines()]
    py, checks = [], []
    for status, path in ((r[0][:1], r[-1]) for r in rows if r):
        if status == "D":
            continue
        name = path.rsplit("/", 1)[-1]
        if path.startswith(TEST_DIRS) and name.startswith("test_") and name.endswith(".py"):
            py.append(path)
        elif path.startswith(FRONTEND + "/src/") and name.endswith(".check.ts"):
            checks.append(path)
    return {"python": sorted(py), "frontend": sorted(checks)}


def new_check_scripts(repo: Path, sha: str) -> Dict[str, str]:
    """The ``check:*`` scripts that check what the stage brought: the ones it added or changed in
    package.json, and the ones that run a check file it added or rewrote."""
    from agent_runtime import admin_frontend

    touched = [p[len(FRONTEND) + 1:] for p in hidden_files(repo, sha)["frontend"]]
    def scripts(rev: str) -> Dict[str, str]:
        try:
            pkg = json.loads(git(repo, "show", f"{rev}:{FRONTEND}/package.json"))
        except (subprocess.CalledProcessError, ValueError):
            return {}
        return {k: v for k, v in (pkg.get("scripts") or {}).items() if k.startswith("check:")}
    before, after = scripts(f"{sha}^"), scripts(sha)
    return {k: v for k, v in after.items()
            if before.get(k) != v or any(admin_frontend._runs(f, [v]) for f in touched)}


def run_hidden(repo: Path, sha: str, patch: Optional[Path], work: Path) -> Dict[str, Any]:
    """The stage's own tests on the admin run's change: parent commit + the run's patch + the
    stage's test files."""
    from agent_runtime import admin_frontend, admin_gate

    files = hidden_files(repo, sha)
    out: Dict[str, Any] = {"files": files}
    if not files["python"] and not files["frontend"]:
        out["summary"] = "the stage brought no test files"
        return out
    tree = work / "tree"
    git(repo, "worktree", "add", "--detach", str(tree), f"{sha}^")
    try:
        if patch is not None and patch.is_file():
            subprocess.run(["git", "-C", str(tree), "apply", "--binary", "--whitespace=nowarn", str(patch)],
                           check=True, capture_output=True)
        for rel in [*files["python"], *files["frontend"]]:
            target = tree / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(git(repo, "show", f"{sha}:{rel}", text=False))
        if files["python"]:
            runner, where = admin_gate.default_runner()
            copy = work / "py"
            shutil.copytree(tree, copy, ignore=shutil.ignore_patterns(".git", "node_modules"))
            code, text = runner(copy, [*admin_gate.PYTEST, *files["python"], *admin_gate.PYTEST_FLAGS], 1800)
            out["python"] = {**admin_gate.parse_pytest(text, code), "where": where, "tail": text[-2000:]}
        scripts = new_check_scripts(repo, sha)
        front_runner = admin_frontend.runner()
        if scripts and front_runner is not None:
            app = work / "front" / "app"
            shutil.copytree(tree / FRONTEND, app, ignore=shutil.ignore_patterns("node_modules", "dist"))
            (app / "node_modules").mkdir(exist_ok=True)
            out["frontend"] = []
            for name, cmd in sorted(scripts.items()):
                code, text = front_runner.run(app, cmd, admin_frontend.CHECK_TIMEOUT_S)
                out["frontend"].append({"name": name, "ok": code == 0, "tail": text[-1500:]})
        elif scripts:
            out["frontend"] = "no frontend grader is configured"
    finally:
        subprocess.run(["git", "-C", str(repo), "worktree", "remove", "--force", str(tree)], capture_output=True)
    py_ok = out.get("python", {}).get("ok", True)
    fe = out.get("frontend")
    fe_ok = all(r["ok"] for r in fe) if isinstance(fe, list) else fe is None
    out["ok"] = bool(py_ok and fe_ok)
    out["summary"] = "; ".join(filter(None, [
        f"python: {out['python']['summary']}" if "python" in out else "",
        (f"frontend: {sum(r['ok'] for r in fe)} of {len(fe)} checks pass" if isinstance(fe, list)
         else f"frontend: {fe}" if fe else "")]))
    return out


def engine_record(job_id: Optional[str], owner: str) -> Dict[str, Any]:
    """How the engine's run ended, from the job's timeline: its steps, whether its step limit ended
    it, and each check handed back to it before it ended. Stage 201's row said only what the gate
    refused; the timeline showed the engine had run out of steps mid-edit, so the end-of-run check
    that names the gate's rules never ran (stage 218). Empty when there is no timeline."""
    import os

    from agent_runtime import admin_engine, admin_run

    events = admin_run.events(job_id, owner) if job_id else None
    if not events:
        return {}
    engines = [e for e in events if e.get("kind") == "engine"]
    engine = engines[-1] if engines else {}
    # Stage 346: a run goes on by itself after a failed check, so its pass may have taken several rounds.
    went_on = [str(e.get("because")) for e in events if e.get("kind") == "note" and e.get("because") != "waiting"]
    checks = [str(e.get("text") or "")[:400] for e in events if e.get("kind") == "check"]
    try:
        limit = admin_engine.max_steps()
    except Exception:  # noqa: BLE001 - a record, never a failure
        limit = int(os.getenv(admin_engine.STEPS_ENV) or 0) or None
    steps = engine.get("steps")
    used = Counter(c.get("name") for e in events if e.get("kind") == "say" for c in e.get("calls") or [])
    return {"steps": steps, "step_limit": limit, "used": dict(used.most_common()),
            "at_step_limit": engine.get("ended") == "step_limit" or (steps is not None and steps == limit),
            "checks": checks,
            "gate_rules_check": any(c.startswith("Before the run ends, the host read the change") for c in checks),
            **({"went_on": went_on, "steps_in_all": sum(e.get("steps") or 0 for e in engines)} if went_on else {}),
            **({"error": engine["error"]} if engine.get("error") else {})}


INSTRUMENTATION = "turn_instrumentation "


class _EngineRecords:
    """Keeps the per-call ``turn_instrumentation`` lines and every warning, nothing else."""

    def filter(self, record: Any) -> bool:
        import logging

        return record.levelno >= logging.WARNING or str(record.getMessage()).startswith(INSTRUMENTATION)


@contextmanager
def engine_log(path: Path) -> Iterator[None]:
    """Write the engine's per-call records and its warnings to ``path`` while a run is driven.

    The drivers run the engine in their own process and configured no logging, so every
    ``turn_instrumentation`` line, the one record of how large each model request was, was dropped
    at source; three upstream deaths of A1 left nothing to size them by (stage 270). The level of
    ``agent_runtime`` is put back afterwards, and the handler removed."""
    import logging

    path.parent.mkdir(parents=True, exist_ok=True)
    handler = logging.FileHandler(path, mode="w", encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    handler.addFilter(_EngineRecords())
    root = logging.getLogger("agent_runtime")
    level = root.level
    root.addHandler(handler)
    if root.getEffectiveLevel() > logging.INFO:
        root.setLevel(logging.INFO)
    restore = _keep_failed_requests(failed_request_path(path))
    try:
        yield
    finally:
        restore()
        root.removeHandler(handler)
        root.setLevel(level)
        handler.close()


def failed_request_path(log_path: Path) -> Path:
    """Where ``engine_log`` keeps the last model request that raised: beside the log."""
    name = log_path.name[:-len(".engine.log")] if log_path.name.endswith(".engine.log") else log_path.stem
    return log_path.with_name(f"{name}.failed_request.json")


def _keep_failed_requests(path: Path):
    """Save a model request that raises, so it can be replayed (stage 278).

    A1 hung on one request of 53 messages, 600 s three times, and the engine keeps no request, so
    nothing could be sent again to see what the provider streams. This wraps the session's one
    request method for the run and writes the request, in the provider's own shape (messages and
    tool schemas), when it raises. Harness only: the session's code is unchanged, and the wrapper is
    taken off afterwards. A failure to write is ignored, as the log's is."""
    from agent_runtime import code_loop

    original = code_loop.OwnPeerSession._ask

    def _ask(self, system, messages, config, step):
        try:
            return original(self, system, messages, config, step)
        except Exception as exc:
            try:
                write_request(path, self, [system, *messages], exc)
            except Exception:  # noqa: BLE001 - the record never costs the run
                pass
            raise

    code_loop.OwnPeerSession._ask = _ask

    def restore() -> None:
        code_loop.OwnPeerSession._ask = original

    return restore


def write_request(path: Path, session: Any, messages: Sequence[Any], exc: BaseException) -> None:
    from langchain_core.messages import convert_to_openai_messages
    from langchain_core.utils.function_calling import convert_to_openai_tool

    llm = getattr(session, "llm", None) or getattr(session, "_llm", None)
    model = getattr(llm, "model_name", None) or getattr(llm, "model", None)
    # The sampling the session sent (stage 285). Without it a replay ran at the provider's default
    # and did not hang, while the engine's temperature 0 hung every time.
    temperature = getattr(llm, "temperature", None)
    record = {"model": model, "error": f"{type(exc).__name__}: {str(exc)[:300]}",
              **({"temperature": temperature} if isinstance(temperature, (int, float)) else {}),
              "messages": convert_to_openai_messages(list(messages)),
              "tools": [convert_to_openai_tool(t) for t in getattr(session, "tools", None) or []]}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")


def call_summary(path: Path) -> Dict[str, Any]:
    """The model calls ``engine_log`` kept: how many, the largest request as estimated (messages,
    tool schemas and system prompt, the three the provider counts), and each call's error."""
    n, largest, errors = 0, 0, []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return {}
    for line in lines:
        at = line.find(INSTRUMENTATION)
        if at < 0:
            continue
        try:
            rec = json.loads(line[at + len(INSTRUMENTATION):])
        except ValueError:
            continue
        n += 1
        largest = max(largest, sum(int(rec.get(k) or 0)
                                   for k in ("est_message_tokens", "schema_tokens", "system_tokens")))
        if rec.get("error"):
            errors.append(f"{rec['error']}: {rec.get('error_detail') or ''}"[:200])
    return {"n": n, "max_request_tokens": largest, "errors": errors}


def replay(repo: Path, stage: Stage, owner: str, out_dir: Path, *, start: Any = None) -> Dict[str, Any]:
    """One stage, start to finish. ``start`` is ``admin_run.start`` (replaced in tests)."""
    from agent_runtime import admin_run

    start = start or admin_run.start
    sha = git(repo, "rev-parse", stage.sha).strip()
    parent = git(repo, "rev-parse", f"{sha}^").strip()
    doc = git(repo, "show", f"{sha}:{ARCH_DOC}")
    task = task_of(doc, stage.id)
    began = time.monotonic()
    log = out_dir / f"{stage.id}.engine.log"
    with engine_log(log):
        job = start(task, owner, base=parent, dry_run=True, scope="core", background=False)
    seconds = round(time.monotonic() - began, 1)
    report = job.get("report") or {}
    row: Dict[str, Any] = {
        "stage": stage.id, "sha": sha[:10], "kind": stage.kind, "job": job.get("id"),
        "state": job.get("state"), "verdict": job.get("verdict") or report.get("verdict") or "",
        "reasons": report.get("reasons") or ([job["error"]] if job.get("error") else []),
        "seconds": seconds, "task": task, "diff": job.get("diff", ""),
        "changed": [f"{r['status']} {r['path']}" for r in report.get("changed") or []],
    }
    row["engine"] = engine_record(job.get("id"), owner)
    row["calls"] = call_summary(log)
    patch = admin_run._patch_path(job["id"]) if job.get("id") else None
    with tempfile.TemporaryDirectory(prefix="admin-replay-", dir=scratch_dir()) as tmp:
        row["hidden"] = run_hidden(repo, sha, patch if row["changed"] else None, Path(tmp))
    # A stage with no test of its own (a CSS fix) is judged by the gate and a person's reading.
    row["handed_off"] = (row["verdict"] == "pass" and bool(row["hidden"].get("ok"))) if "ok" in row["hidden"] \
        else ("gate only" if row["verdict"] == "pass" else False)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{stage.id}.json").write_text(json.dumps(row, indent=2, default=str), encoding="utf-8")
    return row


def control(repo: Path, stage: Stage) -> Dict[str, Any]:
    """Whether the stage's hidden tests can tell: they should fail on the parent commit and pass
    with the stage's own change applied. A stage whose tests pass on the parent too says nothing
    about an admin run's change."""
    sha = git(repo, "rev-parse", stage.sha).strip()
    with tempfile.TemporaryDirectory(prefix="admin-replay-control-", dir=scratch_dir()) as tmp:
        tmp_path = Path(tmp)
        patch = tmp_path / "stage.patch"
        patch.write_bytes(git(repo, "diff", "--binary", f"{sha}^", sha, text=False))
        (tmp_path / "a").mkdir()
        (tmp_path / "b").mkdir()
        without = run_hidden(repo, sha, None, tmp_path / "a")
        with_change = run_hidden(repo, sha, patch, tmp_path / "b")
    return {"stage": stage.id, "without": without.get("summary"), "without_ok": without.get("ok"),
            "with": with_change.get("summary"), "with_ok": with_change.get("ok"),
            "discriminates": with_change.get("ok") is True and without.get("ok") is False}


def engine_cell(rec: Dict[str, Any]) -> str:
    """The engine's end in a few words: steps, the step limit, the checks handed back."""
    if not rec:
        return ""
    parts = [f"{rec.get('steps')} steps" + (" (its limit)" if rec.get("at_step_limit") else "")]
    if rec.get("checks"):
        parts.append(f"{len(rec['checks'])} check(s) handed back")
    used = rec.get("used") or {}
    parts += [f"{said} {used[name]} time(s)" for name, said in
              (("try_change", "tried it"), ("open_page", "opened the page"), ("ask_admin", "asked the admin")) if used.get(name)]
    if rec.get("went_on"):
        parts.append(f"went on by itself {len(rec['went_on'])} time(s): {', '.join(rec['went_on'])}")
    return ", ".join(parts)


def summary(rows: Sequence[Dict[str, Any]]) -> str:
    lines = ["# Admin-mode replay of past stages", "",
             "| Stage | Kind | Gate | Hidden tests | Handed off | Minutes | Engine | Why it failed |",
             "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        why = "; ".join(r["reasons"])[:160].replace("|", "/") if r["verdict"] != "pass" else ""
        lines.append(f"| {r['stage']} | {r['kind']} | {r['verdict'] or r['state']} | "
                     f"{r['hidden'].get('summary', '')[:80].replace('|', '/')} | "
                     f"{'yes' if r['handed_off'] is True else r['handed_off'] or 'no'} | {r['seconds'] / 60:.1f} | "
                     f"{engine_cell(r.get('engine') or {})} | {why} |")
    done = sum(r["handed_off"] is True for r in rows)
    gate_only = sum(r["handed_off"] == "gate only" for r in rows)
    passed = sum(r["verdict"] == "pass" for r in rows)
    lines += ["", f"**{done} of {len(rows)} handed off** (gate passed and the stage's own tests passed); "
              f"{passed} of {len(rows)} passed the gate"
              + (f"; {gate_only} passed the gate with no test of the stage's to check (read the diff)" if gate_only else "")
              + "."]
    for kind in sorted({r["kind"] for r in rows}):
        sub = [r for r in rows if r["kind"] == kind]
        lines.append(f"- {kind}: {sum(r['handed_off'] is True for r in sub)} of {len(sub)}")
    return "\n".join(lines) + "\n"


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--stage", action="append", default=[], help="a stage id from STAGES (repeatable)")
    ap.add_argument("--repo", type=Path, default=Path.cwd())
    ap.add_argument("--owner", default="admin-replay")
    ap.add_argument("--control", action="store_true",
                    help="no admin runs: check each stage's hidden tests fail on its parent and pass on it")
    args = ap.parse_args(argv)
    chosen = [s for s in STAGES if not args.stage or s.id in args.stage]
    if args.stage and len(chosen) != len(set(args.stage)):
        print(f"unknown stage among {args.stage}; known: {[s.id for s in STAGES]}", file=sys.stderr)
        return 2
    if args.control:
        args.out.mkdir(parents=True, exist_ok=True)
        results = [control(args.repo, s) for s in chosen]
        for r in results:
            print(json.dumps(r), flush=True)
        (args.out / "control.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
        return 0
    rows = []
    for stage in chosen:
        print(f"stage {stage.id} ({stage.sha}) ...", flush=True)
        row = replay(args.repo, stage, args.owner, args.out)
        print(f"  {row['state']} {row['verdict']} hidden={row['hidden'].get('summary')} "
              f"handed_off={row['handed_off']} {row['seconds']} s", flush=True)
        rows.append(row)
        (args.out / "summary.md").write_text(summary(rows), encoding="utf-8")
    print(summary(rows))
    return 0


if __name__ == "__main__":
    sys.exit(main())
