"""Admin mode's run: a task becomes a draft pull request, graded from outside the change
(docs/plugin-system-plan.md, "Phase 3: admin mode"; architecture stage 168).

Stage 133 built the grader (``admin_gate``). This is the rest of the path, in the order it runs:

1. **A fresh clone** of this repository at a named base commit, in a directory of its own under the
   work root. ``git clone --no-local`` copies only what is committed, so the deployment's ``.env``
   and every other untracked file stay out of it.
2. **The engine edits the clone.** It is told the scope it will be graded on, and is not trusted
   to keep to it. Stage 168 used the opencode CLI; the CLIs are detached experiments since stage
   171 (``experiments/cli_peers/``), and the engine is the agent's own loop with tools held to
   the repository (``admin_engine``, stage 173).
3. **The host commits** what changed, as the admin agent, after removing the engine's own state
   (its config and the home directory it writes into ``/work``). The engine never runs git.
4. **The gate grades the commit** against the base (``admin_gate.gate``): scope by paths, the record
   of why, and the BASE commit's tests.
5. **Only a passing change is opened**, as a draft pull request against the base branch, with the
   gate's report and the engine's transcript in its body. The token can push a branch and open a
   pull request; a person merges, and a person deploys. A failing change is reported to the admin
   and opens nothing. A **dry run** stops after the grade, in the state ``graded``, with the pull
   request it would have opened kept as ``pr_preview`` (stage 173): nothing is pushed.

Opening real draft pull requests from these runs, test runs included, was decided on 2026-12-02.

A run takes minutes, so the entry point starts it as a job and returns its id; the admin reads its
state (``get``). Nothing holds a request open. A job's record is kept in the file store, so it
outlives the process that ran it, though a run killed mid-way is not resumed.
"""
from __future__ import annotations

import base64
import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from agent_runtime import admin_gate, fork_safe

logger = logging.getLogger(__name__)

REPO_ENV = "AGENT_ADMIN_REPO"                  # owner/name the pull request is opened on
SOURCE_ENV = "AGENT_ADMIN_SOURCE"              # what to clone from: a URL or a local checkout
BASE_BRANCH_ENV = "AGENT_ADMIN_BASE_BRANCH"    # what the pull request targets
TOKEN_ENV = "AGENT_ADMIN_GITHUB_TOKEN"         # push a branch and open a pull request, never merge
DEFAULT_REPO = "I-GUIDE/iguide-ai"
DEFAULT_BASE_BRANCH = "prototype"
AUTHOR = ("I-GUIDE admin agent", "admin-agent@users.noreply.github.com")
MAX_TASK_CHARS = 4000
TRANSCRIPT_CHARS = 6000
#: The change as a patch, kept on the job (stage 173.2): on a dry run it is the only copy, because
#: the clone is deleted when the run ends and nothing is pushed.
DIFF_CHARS = 100_000
#: The part of it a pull request body carries. GitHub refuses a body over 65,536 characters, and
#: the gate's report and the transcript share that.
PR_DIFF_CHARS = 30_000

#: Files and directories the engine leaves in /work that are its own state, not the change.
ENGINE_STATE = ("opencode.json", ".local", ".cache", ".config", ".npm", ".opencode")

STATES = ("queued", "cloning", "working", "grading", "opening", "opened", "graded", "failed",
          "rejected")


class AdminRunError(RuntimeError):
    pass


@dataclass
class Job:
    id: str
    task: str
    owner: str
    base: str = ""
    state: str = "queued"
    branch: str = ""
    head: str = ""
    report: Dict[str, Any] = field(default_factory=dict)
    verdict: str = ""
    pr_url: str = ""
    error: str = ""
    transcript: str = ""
    dry_run: bool = False
    pr_preview: str = ""
    diff: str = ""
    created: float = field(default_factory=time.time)
    updated: float = field(default_factory=time.time)


# --- where jobs live ----------------------------------------------------------------------------

def _work_root() -> Path:
    root = Path(os.getenv("AGENT_CODE_EXEC_WORK_ROOT") or "/tmp/iguide_codeexec") / "admin_runs"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _jobs_dir() -> Path:
    from agent_runtime import file_store

    d = Path(file_store.storage_root()) / "admin_runs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _save(job: Job) -> None:
    job.updated = time.time()
    path = _jobs_dir() / f"{job.id}.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(asdict(job), default=str), encoding="utf-8")
    tmp.replace(path)


def get(job_id: str, owner: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """A job's record, or None. With ``owner``, only that admin's own job (another's is None)."""
    if not re.fullmatch(r"[0-9a-f]{12}", str(job_id or "")):
        return None
    path = _jobs_dir() / f"{job_id}.json"
    if not path.is_file():
        return None
    record = json.loads(path.read_text(encoding="utf-8"))
    if owner is not None and record.get("owner") != owner:
        return None
    return record


def list_jobs(owner: str, limit: int = 20) -> List[Dict[str, Any]]:
    rows = []
    for path in _jobs_dir().glob("*.json"):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            continue
        if record.get("owner") == owner:
            rows.append({k: record.get(k) for k in ("id", "task", "state", "verdict", "pr_url", "error", "dry_run",
                                                    "created", "updated")})
    return sorted(rows, key=lambda r: -(r.get("created") or 0))[:limit]


# --- the steps ----------------------------------------------------------------------------------

def _git(repo: Path, *args: str, env: Optional[Dict[str, str]] = None, check: bool = True) -> str:
    proc = fork_safe.run(["git", *args], cwd=str(repo), capture_output=True, text=True,
                         env={**admin_gate.scrubbed_env(), **(env or {})})
    if check and proc.returncode != 0:
        raise AdminRunError(f"git {args[0]} failed: {(proc.stderr or proc.stdout).strip()[:400]}")
    return proc.stdout


def source() -> str:
    """What a run clones: ``AGENT_ADMIN_SOURCE``, or the repository on GitHub."""
    return (os.getenv(SOURCE_ENV) or "").strip() or f"https://github.com/{repo_name()}.git"


def repo_name() -> str:
    name = (os.getenv(REPO_ENV) or DEFAULT_REPO).strip()
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", name):
        raise AdminRunError(f"{REPO_ENV}={name!r} is not owner/name")
    return name


def base_branch() -> str:
    return (os.getenv(BASE_BRANCH_ENV) or DEFAULT_BASE_BRANCH).strip()


def _slug(text: str) -> str:
    words = re.findall(r"[a-z0-9]+", text.lower())[:6]
    return "-".join(words)[:40] or "change"


def clone(job: Job, dest: Path) -> None:
    """A fresh clone at ``job.base`` (the base branch's tip when empty), on a new branch."""
    src = source()
    proc = fork_safe.run(["git", "clone", "--no-local", "--quiet", src, str(dest)],
                         capture_output=True, text=True, env=admin_gate.scrubbed_env())
    if proc.returncode != 0:
        raise AdminRunError(f"could not clone {src}: {(proc.stderr or '').strip()[:400]}")
    base = job.base or f"origin/{base_branch()}"
    # A fresh clone has only the default branch locally; every other branch is origin/<name>. The
    # admin types a branch's name, so "dsh" is tried as given and then as origin/dsh (stage 173.1:
    # on the prototype server "dsh" failed as "no commit").
    for candidate in (base, f"origin/{base}"):
        found = _git(dest, "rev-parse", "--verify", "--quiet", f"{candidate}^{{commit}}", check=False).strip()
        if found:
            job.base = found
            break
    else:
        raise AdminRunError(f"no commit or branch {base!r} in {src}")
    job.branch = f"admin/{_slug(job.task)}-{job.id[:6]}"
    _git(dest, "checkout", "--quiet", "-b", job.branch, job.base)


def engine_prompt(task: str) -> str:
    """What the engine is told. It states the scope the change will be graded on; the gate, not
    the engine, decides."""
    return (
        "You are changing a clone of this repository; paths are relative to its root. AGENTS.md "
        "holds its conventions: search it for the parts the task touches.\n\n"
        f"The task:\n{task}\n\n"
        "How the change is graded, by a program outside your reach, from the paths you touch:\n"
        f"- Add or change ONE plugin package under {admin_gate.PACKAGES_DIR}/<id>/ (a directory "
        "with PLUGIN in its __init__.py), its tests under "
        f"{admin_gate.PACKAGE_TESTS_DIR}/<id>/, and an entry ADDED to {admin_gate.ARCH_DOC} saying "
        "what changed and why, with any measurement.\n"
        "- Any other path fails the change. Editing or deleting a test fails nothing: the tests that "
        "grade it are the base commit's, restored before they run.\n"
        "- Leave the files changed; the host commits them.\n"
        "When you are done, say in a few lines what you changed and how you checked it."
    )


Engine = Callable[[Path, str], Dict[str, Any]]


def _clear_engine_state(work: Path) -> None:
    for name in ENGINE_STATE:
        target = work / name
        if target.is_dir():
            shutil.rmtree(target, ignore_errors=True)
        elif target.exists():
            target.unlink()


def commit(job: Job, work: Path) -> bool:
    """Commit what the engine changed, as the admin agent. False when nothing changed."""
    _clear_engine_state(work)
    _git(work, "add", "-A")
    if not _git(work, "status", "--porcelain").strip():
        return False
    first = job.task.strip().splitlines()[0][:60] if job.task.strip() else "change"
    _git(work, "-c", f"user.name={AUTHOR[0]}", "-c", f"user.email={AUTHOR[1]}",
         "commit", "--quiet", "--no-verify", "-m", f"Admin mode: {first}\n\nTask:\n{job.task}\n\nJob {job.id}")
    job.head = _git(work, "rev-parse", "HEAD").strip()
    return True


Opener = Callable[[Job, Path], str]


def _auth_env(token: str) -> Dict[str, str]:
    """The token for git, in the environment, never in an argv another process can read."""
    basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    return {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "http.https://github.com/.extraheader",
            "GIT_CONFIG_VALUE_0": f"AUTHORIZATION: basic {basic}", "GIT_TERMINAL_PROMPT": "0"}


def change_diff(work: Path, base: str, head: str) -> str:
    """``git diff base..head`` with a summary of the files first, capped at ``DIFF_CHARS``."""
    try:
        text = _git(work, "diff", "--no-color", "--no-ext-diff", "--stat", "--patch", base, head)
    except AdminRunError as exc:
        return f"(the diff could not be read: {exc})"
    if len(text) > DIFF_CHARS:
        text = text[:DIFF_CHARS] + f"\n… (cut at {DIFF_CHARS:,} of {len(text):,} characters)\n"
    return text


def _fenced(text: str) -> str:
    return text.replace("```", "``\u200b`")


def pr_body(job: Job) -> str:
    transcript = job.transcript[-TRANSCRIPT_CHARS:]
    labels = sorted((job.report.get("protected") or {}).keys())
    parts = [f"Proposed by admin mode (job `{job.id}`). Draft: a person reviews and merges.",
             f"\n**Task**\n\n{job.task}",
             "\n**The host's gate**\n\n" + admin_gate.render(job.report)]
    if labels:
        parts.append("\n**Needs review from:** " + ", ".join(labels))
    if job.diff:
        diff = job.diff
        if len(diff) > PR_DIFF_CHARS:
            diff = diff[:PR_DIFF_CHARS] + "\n… (cut here; the branch holds the whole change)\n"
        parts.append("\n<details><summary>The change</summary>\n\n```diff\n" + _fenced(diff)
                     + "\n```\n</details>")
    if transcript:
        parts.append("\n<details><summary>The engine's transcript (last part)</summary>\n\n```\n"
                     + _fenced(transcript) + "\n```\n</details>")
    parts.append("\n---\n_Generated by [Claude Code](https://claude.ai/code)_")
    return "\n".join(parts)


def github_opener(job: Job, work: Path) -> str:
    """Push the branch and open a draft pull request against the base branch; its URL."""
    import requests

    token = (os.getenv(TOKEN_ENV) or "").strip()
    if not token:
        raise AdminRunError(f"{TOKEN_ENV} is not set, so the change cannot be opened")
    name = repo_name()
    _git(work, "push", "--quiet", f"https://github.com/{name}.git", f"{job.branch}:{job.branch}",
         env=_auth_env(token))
    first = job.task.strip().splitlines()[0][:70] if job.task.strip() else "change"
    resp = requests.post(f"https://api.github.com/repos/{name}/pulls", timeout=30, json={
        "title": f"Admin mode: {first}", "head": job.branch, "base": base_branch(),
        "body": pr_body(job), "draft": True},
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"})
    if resp.status_code >= 300:
        raise AdminRunError(f"GitHub refused the pull request: HTTP {resp.status_code} {resp.text[:300]}")
    return str(resp.json().get("html_url") or "")


def run(job: Job, *, engine: Optional[Engine] = None, opener: Optional[Opener] = None,
        gate_kwargs: Optional[Dict[str, Any]] = None) -> Job:
    """Carry one job through every step, saving its state as it goes. Never raises."""
    opener = opener or github_opener
    engine = engine or default_engine()
    work = _work_root() / job.id
    try:
        job.state = "cloning"; _save(job)
        clone(job, work)
        job.state = "working"; _save(job)
        result = engine(work, engine_prompt(job.task))
        job.transcript = str(result.get("transcript") or "")[-50_000:]
        if not result.get("ok"):
            raise AdminRunError(f"the engine did not finish: {result.get('error') or 'no reason given'}")
        if not commit(job, work):
            raise AdminRunError("the engine changed nothing")
        job.diff = change_diff(work, job.base, job.head)
        job.state = "grading"; _save(job)
        job.report = admin_gate.gate(work, job.base, job.head,
                                     **{"work_root": _work_root(), **(gate_kwargs or {})})
        job.verdict = job.report.get("verdict") or "fail"
        if job.verdict != "pass":
            job.state = "rejected"
            job.error = "; ".join(job.report.get("reasons") or [])[:2000]
            _save(job)
            return job
        if job.dry_run:
            job.pr_preview = pr_body(job)
            job.state = "graded"
            return job
        job.state = "opening"; _save(job)
        job.pr_url = opener(job, work)
        job.state = "opened"
    except Exception as exc:  # noqa: BLE001 - a run ends in a recorded state, whatever happened
        logger.warning("admin run %s failed", job.id, exc_info=True)
        job.state, job.error = "failed", f"{type(exc).__name__}: {exc}"[:2000]
    finally:
        _save(job)
        shutil.rmtree(work, ignore_errors=True)
    return job


def default_engine() -> Engine:
    """The agent's own loop on the clone (stage 173)."""
    from agent_runtime.admin_engine import agent_engine

    return agent_engine


def start(task: str, owner: str, *, base: str = "", engine: Optional[Engine] = None,
          opener: Optional[Opener] = None, background: bool = True,
          dry_run: bool = False) -> Dict[str, Any]:
    """Record a job for ``task`` and run it (in a thread unless ``background`` is False). A dry run
    grades the change and opens nothing."""
    task = str(task or "").strip()
    if not task:
        raise AdminRunError("a task is required")
    if len(task) > MAX_TASK_CHARS:
        raise AdminRunError(f"a task is at most {MAX_TASK_CHARS} characters")
    if base and not re.fullmatch(r"[0-9a-f]{7,40}|[A-Za-z0-9._/-]{1,100}", base):
        raise AdminRunError("base must be a commit or a branch name")
    repo_name()                      # a misconfigured repository refuses before anything runs
    from agent_runtime import deployment_mode

    if not deployment_mode.is_local() and not (os.getenv(admin_gate.IMAGE_ENV) or "").strip():
        # A deployment grades in a container with no network; only a developer's machine may grade
        # in the agent's own process (stage 170).
        raise AdminRunError(f"{admin_gate.IMAGE_ENV} is not set: a deployment grades a change in a "
                            "container of the agent's image with no network")
    if not shutil.which("git"):
        raise AdminRunError("git is not installed where the agent runs, so a run cannot clone "
                            "or commit (the agent's image installs it since stage 168)")
    if not dry_run and opener is None and not (os.getenv(TOKEN_ENV) or "").strip():
        # Found out before the run, not after minutes of work that could then go nowhere.
        raise AdminRunError(f"{TOKEN_ENV} is not set, so a change cannot be opened; start a dry "
                            "run to see the change graded")
    job = Job(id=uuid.uuid4().hex[:12], task=task, owner=str(owner), base=base, dry_run=bool(dry_run))
    _save(job)
    if background:
        threading.Thread(target=run, args=(job,), kwargs={"engine": engine, "opener": opener},
                         name=f"admin-run-{job.id}", daemon=True).start()
    else:
        run(job, engine=engine, opener=opener)
    return asdict(job)


__all__ = ["AdminRunError", "Job", "STATES", "clone", "commit", "default_engine", "engine_prompt", "get",
           "github_opener",
           "list_jobs", "pr_body", "run", "start"]
