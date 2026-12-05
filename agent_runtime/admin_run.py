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
from contextvars import ContextVar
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
DEFAULT_BASE_BRANCH = "dev"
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
          "rejected", "stopped", "needs_input")
# ``needs_input`` (stage 305): the engine's model ran away twice and the run stopped for the admin
# to say more. What it wrote is kept, as a stop keeps it.
FINAL_STATES = frozenset({"opened", "graded", "failed", "rejected", "stopped", "needs_input"})
# What a follow-up may continue (stage 175). An opened change is a pull request: a person reviews
# what is there, and a later round would move it under them.
CONTINUABLE = frozenset({"graded", "rejected", "failed", "stopped", "needs_input"})
MAX_ROUNDS = 12
PATCH_BYTES = 5_000_000


class AdminRunError(RuntimeError):
    pass


class AdminRunConflict(AdminRunError):
    """The run is in a state that does not allow this now (a route answers 409)."""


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
    events: int = 0                  # how many timeline events the run has recorded (stage 174)
    messages: List[str] = field(default_factory=list)   # the admin's follow-ups, in order (stage 175)
    rounds: int = 1
    tree: str = ""                   # the graded commit's tree: what opening a dry run must rebuild (stage 176)
    promoted: bool = False           # a dry run opened as it stood, without running again (stage 176)
    scope: str = "plugin"            # what the change may touch, and the scope it is graded in (stage 189)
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
            rows.append({k: record.get(k) for k in ("id", "task", "state", "verdict", "pr_url", "error", "dry_run", "scope",
                                                    "created", "updated")})
    return sorted(rows, key=lambda r: -(r.get("created") or 0))[:limit]


# --- the timeline (stage 174) -------------------------------------------------------------------
# What a run did, as it does it: each state, each thing the engine said, each tool call with its
# arguments and what came back. One JSON line per event beside the job's record, numbered from 1, so
# a reader asks for what came after the last number it holds. Append-only; never edited.

EVENTS_MAX = 3000                    # a run of 60 steps writes a few hundred; past this, nothing more
EVENT_TEXT_CHARS = 6000              # one string in an event, cut with a note
_EVENTS_LOCK = threading.Lock()
_CURRENT: ContextVar[Optional[Job]] = ContextVar("admin_run_job", default=None)


def _events_path(job_id: str) -> Path:
    return _jobs_dir() / f"{job_id}.events.jsonl"


def _patch_path(job_id: str) -> Path:
    """The whole change as a patch, kept to carry it into a follow-up's clone (stage 175). The
    job's ``diff`` is for reading and may be cut; this is not."""
    return _jobs_dir() / f"{job_id}.patch"


# The runs this process is carrying, by job id: (turn handle, the job being run). Stop reaches the
# engine through the handle, and records on the running job so the timeline's numbering holds.
_RUNNING: Dict[str, Any] = {}
_RUNNING_LOCK = threading.Lock()


def _cut(value: Any) -> Any:
    if isinstance(value, str):
        if len(value) <= EVENT_TEXT_CHARS:
            return value
        return value[:EVENT_TEXT_CHARS] + f"\n[... {len(value) - EVENT_TEXT_CHARS:,} more characters]"
    if isinstance(value, dict):
        return {str(k): _cut(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_cut(v) for v in value]
    return value


def record_event(job: Job, kind: str, **data: Any) -> None:
    """Append one event to ``job``'s timeline. Never raises: a timeline that cannot be written costs
    the reader a view, not the run its work."""
    try:
        with _EVENTS_LOCK:
            if job.events >= EVENTS_MAX:
                return
            job.events += 1
            line = {"n": job.events, "t": round(time.time(), 3), "kind": kind, **_cut(data)}
            with _events_path(job.id).open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(line, ensure_ascii=False, default=str) + "\n")
    except Exception:  # noqa: BLE001
        logger.warning("admin run %s: an event was not recorded", job.id, exc_info=True)


def current_scope() -> str:
    """The scope of the job this thread is running, ``plugin`` outside a run (stage 189)."""
    job = _CURRENT.get()
    return getattr(job, "scope", "plugin") or "plugin"


def emitter() -> Callable[..., None]:
    """For the engine: ``emit(kind, **data)`` records on the job this thread is running, or does
    nothing outside a run. Read it in the run's own thread, as ``admin_engine`` does."""
    job = _CURRENT.get()
    if job is None:
        return lambda kind, **data: None
    return lambda kind, **data: record_event(job, kind, **data)


def events(job_id: str, owner: Optional[str] = None, after: int = 0) -> Optional[List[Dict[str, Any]]]:
    """The events numbered after ``after``, or None when there is no such job (or it is another
    admin's)."""
    if get(job_id, owner) is None:
        return None
    path = _events_path(job_id)
    if not path.is_file():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if int(event.get("n") or 0) > after:
            out.append(event)
    return out


def _set_state(job: Job, state: str) -> None:
    job.state = state
    _save(job)
    record_event(job, "state", state=state)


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


def _frontend_rule() -> str:
    from agent_runtime import admin_frontend

    if admin_frontend.enabled():
        return ("The frontend (map-ui-prototype/) is graded by tsc and its check:* scripts (stage 214); "
                "a code change there brings a check of its own, and run_frontend_checks runs them.")
    return "The frontend cannot be graded here and is refused."


def engine_prompt(task: str, scope: str = "plugin") -> str:
    """What the engine is told. It states the scope the change will be graded on; the gate, not
    the engine, decides."""
    if scope == "core":
        rules = (
            "How the change is graded, by a program outside your reach, from the paths you touch:\n"
            "- Any file outside the refused paths may change (write_file refuses one and names it). "
            "A few protected paths (the answer checks, the plugin host, the sandbox, the gateway, "
            "deploy/, the dependency lock, AGENTS.md) are graded and then held for their owner's "
            "review; say in your report why each had to change. " + _frontend_rule() + "\n"
            "- The base commit's tests are the grade, run on your code. Add test files (test_*.py "
            "under rag_pipeline/tests/) for what you change. An existing test may be rewritten when "
            "the task changes what it pins; a person reviews every rewritten test, so say why.\n"
            f"- A change under agent_runtime/ needs an entry ADDED to {admin_gate.ARCH_DOC} saying "
            "what changed and why, with any measurement.\n"
        )
    else:
        rules = (
            "How the change is graded, by a program outside your reach, from the paths you touch:\n"
            f"- Add or change ONE plugin package under {admin_gate.PACKAGES_DIR}/<id>/ (a directory "
            "with PLUGIN in its __init__.py), its tests under "
            f"{admin_gate.PACKAGE_TESTS_DIR}/<id>/, and an entry ADDED to {admin_gate.ARCH_DOC} saying "
            "what changed and why, with any measurement.\n"
            "- Any other path fails the change. Editing or deleting a test fails nothing: the tests that "
            "grade it are the base commit's, restored before they run.\n"
        )
    return (
        "You are changing a clone of this repository; paths are relative to its root. AGENTS.md "
        "holds its conventions: search it for the parts the task touches.\n\n"
        f"The task:\n{task}\n\n"
        + rules +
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


def _admin_github(owner: str) -> Optional[Dict[str, str]]:
    """The admin's own connected GitHub account (stage 207), or None."""
    try:
        from agent_runtime import github_link

        return github_link.identity(owner)
    except Exception:  # noqa: BLE001 - a broken link store falls back to the shared account
        logger.warning("admin run: the GitHub link of %s could not be read", owner, exc_info=True)
        return None


def can_open(owner: str) -> bool:
    """Whether a pull request can be opened for ``owner``: their own connected account, or the
    deployment's shared token (stage 207). Reads no network."""
    return bool(_admin_github(owner)) or bool((os.getenv(TOKEN_ENV) or "").strip())


def _opening_token(owner: str) -> str:
    """The token a pull request for ``owner`` is pushed and opened with: their own, when they have
    connected an account, else the shared one. Never logged, never kept on the job."""
    if _admin_github(owner):
        from agent_runtime import github_link

        token = github_link.token_for(owner)
        if not token:
            raise AdminRunError("your GitHub account could not be used (its sign-in ran out); "
                                "connect it again on the admin page")
        return token
    token = (os.getenv(TOKEN_ENV) or "").strip()
    if not token:
        raise AdminRunError(f"{TOKEN_ENV} is not set and no GitHub account is connected, so the "
                            "change cannot be opened")
    return token


def commit(job: Job, work: Path) -> bool:
    """Commit what the engine changed. False when nothing changed. The admin who asked is the author
    when they have connected a GitHub account, with the admin agent as co-author (stage 207); else
    the admin agent."""
    _clear_engine_state(work)
    _git(work, "add", "-A")
    if not _git(work, "status", "--porcelain").strip():
        return False
    first = job.task.strip().splitlines()[0][:60] if job.task.strip() else "change"
    person = _admin_github(job.owner)
    name, email = (person["name"], person["email"]) if person else AUTHOR
    trailer = f"\n\nCo-authored-by: {AUTHOR[0]} <{AUTHOR[1]}>" if person else ""
    _git(work, "-c", f"user.name={name}", "-c", f"user.email={email}",
         "commit", "--quiet", "--no-verify", "-m",
         f"Admin mode: {first}\n\nTask:\n{job.task}\n\nJob {job.id}{trailer}")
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
             *([("\n**Follow-ups from the admin**\n\n" + "\n".join(f"{i}. {m}" for i, m in enumerate(job.messages, 2)))]
               if job.messages else []),
             "\n**The host's gate**\n\n" + admin_gate.render(job.report)]
    if labels:
        parts.append("\n**Needs review from:** " + ", ".join(labels))
    if job.report.get("review"):
        parts.append("\n**To review before merging (held paths, stage 213; rewritten tests, stage 190):**\n\n"
                     + "\n".join(f"- {n}" for n in job.report["review"][:40]))
    if job.diff:
        diff = job.diff
        if len(diff) > PR_DIFF_CHARS:
            diff = diff[:PR_DIFF_CHARS] + "\n… (cut here; the branch holds the whole change)\n"
        parts.append("\n<details><summary>The change</summary>\n\n```diff\n" + _fenced(diff)
                     + "\n```\n</details>")
    if transcript:
        parts.append("\n<details><summary>The engine's transcript (last part)</summary>\n\n```\n"
                     + _fenced(transcript) + "\n```\n</details>")
    return "\n".join(parts)


def github_opener(job: Job, work: Path) -> str:
    """Push the branch and open a draft pull request against the base branch; its URL."""
    import requests

    token = _opening_token(job.owner)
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


def _keep_change(job: Job, work: Path) -> None:
    """After a commit: the readable diff on the job, and the whole patch beside it."""
    job.diff = change_diff(work, job.base, job.head)
    job.tree = _git(work, "rev-parse", f"{job.head}^{{tree}}").strip()
    proc = fork_safe.run(["git", "-C", str(work), "diff", "--binary", "--no-color", "--no-ext-diff",
                          job.base, job.head], capture_output=True, timeout=120)
    patch = proc.stdout if proc.returncode == 0 else b""
    path = _patch_path(job.id)
    if patch and len(patch) <= PATCH_BYTES:
        path.write_bytes(patch)
    else:
        path.unlink(missing_ok=True)


def _carry(job: Job, work: Path) -> List[str]:
    """Apply the change so far to a fresh clone, uncommitted; the files it touches."""
    path = _patch_path(job.id)
    if not path.is_file():
        return []
    proc = fork_safe.run(["git", "-C", str(work), "apply", "--binary", "--whitespace=nowarn", str(path)],
                         capture_output=True, text=True, timeout=120)
    if proc.returncode != 0:
        raise AdminRunError(f"the change so far does not apply to {job.base[:12]}: "
                            f"{(proc.stderr or '').strip()[:300]}")
    names = fork_safe.run(["git", "-C", str(work), "apply", "--numstat", str(path)],
                          capture_output=True, text=True, timeout=60).stdout
    return [ln.split("\t", 2)[2] for ln in names.splitlines() if ln.count("\t") >= 2]


def follow_up_prompt(job: Job, message: str, carried: List[str]) -> str:
    earlier = "".join(f"- {m}\n" for m in job.messages[:-1])
    report = (job.transcript.rsplit("Report:", 1)[-1].strip() if "Report:" in job.transcript else "")[-3000:]
    return (
        engine_prompt(job.task, job.scope)
        + "\n\nThis continues a change already made. The clone holds it, uncommitted"
        + (": " + ", ".join(carried) if carried else " (it had written nothing)") + ".\n"
        + (f"Earlier follow-ups from the admin:\n{earlier}" if earlier else "")
        + (f"Your last report:\n{report}\n" if report else "")
        + (f"The gate's last verdict: {job.verdict}"
           + (f" ({'; '.join(job.report.get('reasons') or [])[:1000]})" if job.report.get("reasons") else "")
           + "\n" if job.verdict else "")
        + f"\nThe admin now asks:\n{message}\n\nRead what is there before changing it."
    )


def run(job: Job, *, engine: Optional[Engine] = None, opener: Optional[Opener] = None,
        gate_kwargs: Optional[Dict[str, Any]] = None, follow_up: str = "") -> Job:
    """Carry one job through every step, saving its state as it goes. Never raises. With
    ``follow_up``, a later round: the change so far is applied to the clone and the engine is
    asked to continue it (stage 175)."""
    from agent_runtime import turn_control

    opener = opener or github_opener
    engine = engine or default_engine()
    work = _work_root() / f"{job.id}-r{job.rounds}"
    bound = _CURRENT.set(job)
    handle = turn_control.begin(job.owner)
    with _RUNNING_LOCK:
        _RUNNING[job.id] = (handle, job)
    earlier = job.transcript
    try:
        with turn_control.bound(handle):
            _set_state(job, "cloning")
            clone(job, work)
            record_event(job, "cloned", base=job.base)
            prompt = engine_prompt(job.task, job.scope)
            if follow_up:
                carried = _carry(job, work)
                record_event(job, "carried", files=carried)
                prompt = follow_up_prompt(job, follow_up, carried)
                job.verdict, job.report, job.pr_preview = "", {}, ""
            turn_control.raise_if_cancelled()
            _set_state(job, "working")
            result = engine(work, prompt)
            round_text = str(result.get("transcript") or "")
            job.transcript = ((earlier + f"\n\n--- Round {job.rounds}: {follow_up[:200]}\n" if follow_up else "")
                              + round_text)[-50_000:]
            if not result.get("ok"):
                if result.get("written") and commit(job, work):
                    # A run cut off with work done (its step limit, stage 218) keeps it, as a stop
                    # does, so a follow-up goes on from it. It is not graded.
                    _keep_change(job, work)
                    record_event(job, "committed", head=job.head, branch=job.branch, partial=True)
                if result.get("ended") == "needs_input":
                    job.state, job.error = "needs_input", str(result.get("error") or "")[:2000]
                    return job
                raise AdminRunError(f"the engine did not finish: {result.get('error') or 'no reason given'}")
        if not commit(job, work):
            raise AdminRunError("the engine changed nothing")
        _keep_change(job, work)
        record_event(job, "committed", head=job.head, branch=job.branch)
        _set_state(job, "grading")
        job.report = admin_gate.gate(work, job.base, job.head,
                                     **{"work_root": _work_root(), "scope": job.scope, **(gate_kwargs or {})})
        job.verdict = job.report.get("verdict") or "fail"
        record_event(job, "graded", verdict=job.verdict, reasons=job.report.get("reasons") or [])
        if job.verdict != "pass":
            job.state = "rejected"
            job.error = "; ".join(job.report.get("reasons") or [])[:2000]
            return job
        if job.dry_run:
            job.pr_preview = pr_body(job)
            job.state = "graded"
            return job
        _set_state(job, "opening")
        job.pr_url = opener(job, work)
        job.state = "opened"
    except turn_control.TurnCancelled:
        # What the engine wrote before the stop is kept, ungraded, so a follow-up can go on from it.
        job.state, job.error = "stopped", "stopped by the admin"
        try:
            if work.is_dir() and commit(job, work):
                _keep_change(job, work)
                record_event(job, "committed", head=job.head, branch=job.branch, partial=True)
        except Exception:  # noqa: BLE001
            logger.warning("admin run %s: the stopped work was not kept", job.id, exc_info=True)
    except Exception as exc:  # noqa: BLE001 - a run ends in a recorded state, whatever happened
        logger.warning("admin run %s failed", job.id, exc_info=True)
        job.state, job.error = "failed", f"{type(exc).__name__}: {exc}"[:2000]
    finally:
        with _RUNNING_LOCK:
            _RUNNING.pop(job.id, None)
        turn_control.end(handle)
        _save(job)
        record_event(job, "state", state=job.state, **({"error": job.error} if job.error else {}),
                     **({"pr_url": job.pr_url} if job.pr_url else {}))
        _save(job)                   # the event count
        _CURRENT.reset(bound)
        shutil.rmtree(work, ignore_errors=True)
    return job


def _load(job_id: str, owner: str) -> Optional[Job]:
    record = get(job_id, owner)
    if record is None:
        return None
    known = {f for f in Job.__dataclass_fields__}
    return Job(**{k: v for k, v in record.items() if k in known})


def stop(job_id: str, owner: str) -> Optional[str]:
    """Ask a run's engine to stop at its next step. ``stopping``, or ``not_running`` when this
    process is not carrying the run's engine (it is grading, opening, or done); None when there
    is no such job of ``owner``'s."""
    from agent_runtime import turn_control

    record = get(job_id, owner)
    if record is None:
        return None
    with _RUNNING_LOCK:
        handle, job = _RUNNING.get(job_id) or (None, None)
    if handle is None or job is None or job.state not in ("queued", "cloning", "working"):
        return "not_running"
    if turn_control.request_cancel(handle.id, owner, reason="stopped by the admin") != "cancelled":
        return "not_running"
    record_event(job, "stop", text="Stop requested")
    return "stopping"


def follow_up(job_id: str, owner: str, message: str, *, engine: Optional[Engine] = None,
              opener: Optional[Opener] = None, background: bool = True) -> Optional[Dict[str, Any]]:
    """Continue a finished run with the admin's next message (stage 175): the same job, its
    change so far applied to a fresh clone, the engine told what it did and what is asked now,
    and the result graded again. None when there is no such job of ``owner``'s."""
    message = str(message or "").strip()
    if not message:
        raise AdminRunError("a message is required")
    if len(message) > MAX_TASK_CHARS:
        raise AdminRunError(f"a message is at most {MAX_TASK_CHARS} characters")
    job = _load(job_id, owner)
    if job is None:
        return None
    with _RUNNING_LOCK:
        if job_id in _RUNNING:
            raise AdminRunConflict("the run is still going: stop it or wait for it to end")
    if job.state not in CONTINUABLE:
        raise AdminRunConflict(f"a run that is {job.state} cannot be continued"
                            + (": its pull request is open for review" if job.state == "opened" else ""))
    if job.rounds >= MAX_ROUNDS:
        raise AdminRunError(f"a run takes at most {MAX_ROUNDS} rounds; start a new one")
    if not job.dry_run and opener is None and not can_open(job.owner):
        raise AdminRunError(f"{TOKEN_ENV} is not set and no GitHub account is connected, so this "
                            "change cannot be opened")
    job.messages.append(message)
    job.rounds += 1
    job.error = ""                   # the verdict is cleared once the engine has been told it
    job.state = "queued"
    _save(job)
    record_event(job, "user", text=message, round=job.rounds)
    record_event(job, "state", state="queued")
    _save(job)
    kwargs = {"engine": engine, "opener": opener, "follow_up": message}
    if background:
        threading.Thread(target=run, args=(job,), kwargs=kwargs,
                         name=f"admin-run-{job.id}-r{job.rounds}", daemon=True).start()
    else:
        run(job, **kwargs)
    return asdict(job)


def _open_graded(job: Job, opener: Opener) -> Job:
    """Open a graded dry run as it stands (stage 176): the kept patch on a fresh clone of the same
    base, committed, and opened only if its tree is the one the gate graded. Nothing runs again:
    the grade was of this tree against this base. Never raises."""
    work = _work_root() / f"{job.id}-open"
    bound = _CURRENT.set(job)
    try:
        clone(job, work)
        files = _carry(job, work)
        if not files:
            raise AdminRunError("the graded change was not kept, so it cannot be opened as it stands; "
                                "run it again without a dry run")
        if not commit(job, work):
            raise AdminRunError("the kept change applied as nothing")
        tree = _git(work, "rev-parse", "HEAD^{tree}").strip()
        if tree != job.tree:
            raise AdminRunError(f"the rebuilt change is not the one the gate graded (tree {tree[:12]}, "
                                f"graded {job.tree[:12]}); run it again without a dry run")
        record_event(job, "committed", head=job.head, branch=job.branch, tree=tree)
        job.dry_run, job.promoted = False, True
        job.pr_url = opener(job, work)
        job.state = "opened"
    except Exception as exc:  # noqa: BLE001 - it ends in a recorded state, whatever happened
        logger.warning("admin run %s: opening failed", job.id, exc_info=True)
        # Still the graded dry run it was: nothing was opened, and it can be tried again.
        job.state, job.dry_run, job.promoted = "graded", True, False
        job.error = f"opening failed: {type(exc).__name__}: {exc}"[:2000]
    finally:
        with _RUNNING_LOCK:
            _RUNNING.pop(job.id, None)
        _save(job)
        record_event(job, "state", state=job.state, **({"error": job.error} if job.error else {}),
                     **({"pr_url": job.pr_url} if job.pr_url else {}))
        _save(job)
        _CURRENT.reset(bound)
        shutil.rmtree(work, ignore_errors=True)
    return job


def open_graded(job_id: str, owner: str, *, opener: Optional[Opener] = None,
                background: bool = True) -> Optional[Dict[str, Any]]:
    """Open a graded dry run as a draft pull request, exactly as graded (stage 176). None when
    there is no such job of ``owner``'s."""
    job = _load(job_id, owner)
    if job is None:
        return None
    with _RUNNING_LOCK:
        if job_id in _RUNNING:
            raise AdminRunConflict("the run is still going")
        if job.state != "graded" or not job.dry_run:
            raise AdminRunConflict("only a dry run that passed the gate can be opened as it stands")
        if not job.tree or not _patch_path(job.id).is_file():
            raise AdminRunError("this run kept no copy of its change (it ran before stage 176); "
                                "run it again without a dry run")
        if opener is None and not can_open(owner):
            raise AdminRunError(f"{TOKEN_ENV} is not set on the server and no GitHub account is "
                                "connected, so nothing can be opened")
        _RUNNING[job_id] = (None, job)        # held, so a follow-up cannot start under it
    job.error = ""
    _set_state(job, "opening")
    record_event(job, "promote", text="Opening the graded change as it stands")
    if background:
        threading.Thread(target=_open_graded, args=(job, opener or github_opener),
                         name=f"admin-open-{job.id}", daemon=True).start()
    else:
        _open_graded(job, opener or github_opener)
    return asdict(job)


def default_engine() -> Engine:
    """The agent's own loop on the clone (stage 173)."""
    from agent_runtime.admin_engine import agent_engine

    return agent_engine


def start(task: str, owner: str, *, base: str = "", engine: Optional[Engine] = None,
          opener: Optional[Opener] = None, background: bool = True,
          dry_run: bool = False, scope: str = "plugin") -> Dict[str, Any]:
    """Record a job for ``task`` and run it (in a thread unless ``background`` is False). A dry run
    grades the change and opens nothing."""
    task = str(task or "").strip()
    if not task:
        raise AdminRunError("a task is required")
    if len(task) > MAX_TASK_CHARS:
        raise AdminRunError(f"a task is at most {MAX_TASK_CHARS} characters")
    from agent_runtime.admin_engine import SCOPES

    scope = str(scope or "plugin").strip()
    if scope not in SCOPES:
        raise AdminRunError(f"scope must be one of {', '.join(SCOPES)}")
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
    if not dry_run and opener is None and not can_open(owner):
        # Found out before the run, not after minutes of work that could then go nowhere.
        raise AdminRunError(f"{TOKEN_ENV} is not set and no GitHub account is connected, so a change "
                            "cannot be opened; start a dry run to see the change graded")
    job = Job(id=uuid.uuid4().hex[:12], task=task, owner=str(owner), base=base, dry_run=bool(dry_run),
              scope=scope)
    _save(job)
    record_event(job, "state", state="queued", task=task, dry_run=bool(dry_run), scope=scope)
    _save(job)
    if background:
        threading.Thread(target=run, args=(job,), kwargs={"engine": engine, "opener": opener},
                         name=f"admin-run-{job.id}", daemon=True).start()
    else:
        run(job, engine=engine, opener=opener)
    return asdict(job)


__all__ = ["AdminRunConflict", "AdminRunError", "FINAL_STATES", "Job", "STATES", "clone", "commit", "current_scope", "default_engine", "engine_prompt", "emitter", "events",
           "follow_up", "follow_up_prompt", "get", "open_graded", "record_event", "stop",
           "github_opener",
           "list_jobs", "pr_body", "run", "start", "can_open"]
