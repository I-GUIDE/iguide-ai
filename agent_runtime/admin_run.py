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
state (``get``). Nothing holds a request open.

**A run carries itself as far as it can** (stage 346). What it can do something about, it takes up by
itself, up to ``AGENT_ADMIN_AUTO_ROUNDS`` times after each thing the admin says: a check that failed goes
back to the engine with what it printed, an engine that ran out of steps goes on, and a provider that
did not answer is asked again. Then it waits for the admin. One process carries a run, and holds a lock
the kernel lets go of when that process ends. So a run nobody holds was cut, and the next server to
start takes it up from what was written (``take_up_cut_runs``).

**The admin can speak while it works** (stage 348). What they say reaches the engine with its next tool
result (``listener``); said during the checks, it ends them, since they grade what is about to change. The
run leaves the engine's hands, and ends, only once the engine has heard everything (``heard``). The engine
can ask one question back, which ends its round in ``needs_input`` (``admin_ask``).
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import threading
import time
import uuid
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence, Tuple

from agent_runtime import admin_containers, admin_files, admin_gate, fork_safe, turn_control
from agent_runtime.plugins.profile import ADMIN_SCOPES

try:
    import fcntl
except ImportError:                    # Windows: a run belongs to the process that started it
    fcntl = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)

REPO_ENV = "AGENT_ADMIN_REPO"                  # owner/name the pull request is opened on
SOURCE_ENV = "AGENT_ADMIN_SOURCE"              # what to clone from: a URL or a local checkout
BASE_BRANCH_ENV = "AGENT_ADMIN_BASE_BRANCH"    # what the pull request targets
TOKEN_ENV = "AGENT_ADMIN_GITHUB_TOKEN"         # push a branch and open a pull request, never merge
AUTO_ENV = "AGENT_ADMIN_AUTO_ROUNDS"           # how often a run goes on by itself before it waits
PLACES_ENV = "AGENT_ADMIN_MAX_RUNS"            # how many runs are at work at once
DEFAULT_REPO = "I-GUIDE/iguide-ai"
DEFAULT_BASE_BRANCH = "dev"
AUTHOR = ("I-GUIDE admin agent", "admin-agent@users.noreply.github.com")
#: What one request or message may hold: a written specification, or a review's comments.
MAX_TASK_CHARS = 20_000
EARLIER_CHARS = 2000                 # and what a later round is told again of one
TRANSCRIPT_CHARS = 6000
#: The change as a patch, kept on the job (stage 173.2): on a dry run it is the only copy, because
#: the clone is deleted when the run ends and nothing is pushed.
DIFF_CHARS = 100_000
#: The part of it a pull request body carries, and the whole body: GitHub refuses one over 65,536
#: characters.
PR_DIFF_CHARS = 30_000
PR_BODY_CHARS = 65_000

#: Files and directories the engine leaves in /work that are its own state, not the change.
ENGINE_STATE = ("opencode.json", ".local", ".cache", ".config", ".npm", ".opencode")

STATES = ("queued", "cloning", "working", "grading", "opening", "opened", "graded", "failed",
          "rejected", "stopped", "needs_input")
# ``needs_input`` (stage 305): the engine's model ran away twice and the run stopped for the admin
# to say more. What it wrote is kept, as a stop keeps it.
FINAL_STATES = frozenset({"opened", "graded", "failed", "rejected", "stopped", "needs_input"})
# Each of them can be continued (stage 175). What that comes to for a change that was proposed waits
# here, graded, until the admin puts it on the pull request (stage 357).
STOPPABLE = frozenset({"queued", "cloning", "working", "grading"})
MAX_ROUNDS = 40                      # a change is worked on for as long as its reviewers have something to say
PATCH_BYTES = 5_000_000
#: A run cut longer ago than this is not taken up by itself: whoever asked has moved on.
TAKE_UP_S = 24 * 3600
#: Before the model's provider is asked again, and how often a waiting run looks for a place.
PROVIDER_PAUSE_S = 60.0
PLACE_POLL_S = 1.0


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
    into: str = ""                   # the branch the change goes into, once the first clone knows it (stage 357)
    pull: Dict[str, Any] = field(default_factory=dict)    # what is there: its commit, that one's tree, since when, after how many messages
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
    scope: str = "plugin"            # what the change may touch at most, and the scope it is graded in (stage 189)
    ask: str = ""                    # what this round asks of the engine beyond the task (stage 346)
    cut: str = ""                    # why the engine's last work on it broke off, "" when it did not
    alone: int = 0                   # how often the run went on by itself since the admin last spoke
    failing: List[str] = field(default_factory=list)    # what failed when it last went on for that reason
    committed: int = 0               # when the change was committed, so that rebuilding it makes the same commit
    heard: int = 0                   # how many of ``messages`` the engine has been given (stage 348)
    question: Dict[str, Any] = field(default_factory=dict)       # what the engine asks the admin, until it is answered
    tried: List[Dict[str, Any]] = field(default_factory=list)    # what it asked the changed agent, and the answers
    shown: List[Dict[str, Any]] = field(default_factory=list)    # the last picture of each view of the page (stage 408)
    created: float = field(default_factory=time.time)
    updated: float = field(default_factory=time.time)


# --- where jobs live ----------------------------------------------------------------------------

def _work_root() -> Path:
    return admin_containers.work_folder("admin_runs")


def _folder(job_id: str) -> Path:
    """Everything a run makes on disk while it works, in one place named after it: its clone, the
    engine's test copies, the grade's trees. So what a cut run left can be found, and cleared."""
    return _work_root() / job_id


def _fresh_folder(job: Job) -> Path:
    folder = _folder(job.id)
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    return folder


def _clone_path(job: Job) -> Path:
    return _folder(job.id) / f"{job.id}-r{job.rounds}"


def work_folder() -> Path:
    """Where the run this thread carries may make its scratch folders (``admin_engine``)."""
    job = _CURRENT.get()
    return _folder(job.id) if job is not None else _work_root()


def _jobs_dir() -> Path:
    from agent_runtime import file_store

    d = Path(file_store.storage_root()) / "admin_runs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _save(job: Job) -> None:
    with _RUNNING_LOCK:                # the admin's message is written from another thread than the run's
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
        except (OSError, ValueError):      # deleted a moment ago, or not a record
            continue
        if record.get("owner") == owner:
            rows.append({**{k: record.get(k) for k in ("id", "state", "verdict", "pr_url", "error", "dry_run",
                                                       "created", "updated")}, "task": record["task"][:500]})
    return sorted(rows, key=lambda r: -(r.get("created") or 0))[:limit]


# --- the timeline (stage 174) -------------------------------------------------------------------
# What a run did, as it does it: each state, each thing the engine said, each tool call with its
# arguments and what came back. One JSON line per event beside the job's record, numbered from 1, so
# a reader asks for what came after the last number it holds. Append-only; never edited.

EVENTS_MAX = 10_000                  # a round of the engine writes a few hundred; past this, nothing more
EVENT_TEXT_CHARS = 6000              # one string in an event, cut with a note
_EVENTS_LOCK = threading.Lock()
_CURRENT: ContextVar[Optional[Job]] = ContextVar("admin_run_job", default=None)


def _events_path(job_id: str) -> Path:
    return _jobs_dir() / f"{job_id}.events.jsonl"


def pictures(job_id: str) -> List[Path]:
    """What the page looked like while the change was made, in the order it was opened (stage 350)."""
    return sorted(_jobs_dir().glob(f"{job_id}.*.png"), key=lambda path: int(path.suffixes[0][1:]))


def picture(job_id: str, owner: str, name: str) -> Optional[Path]:
    """The kept picture ``name`` of a run of ``owner``'s, or None."""
    if get(job_id, owner) is None:
        return None
    return next((path for path in pictures(job_id) if path.name == f"{job_id}.{name}"), None)


def keep_picture(job: Job, data: bytes) -> str:
    """Keep a picture with the run, and say what it is called."""
    kept = pictures(job.id)
    name = f"{int(kept[-1].suffixes[0][1:]) + 1 if kept else 1}.png"
    (_jobs_dir() / f"{job.id}.{name}").write_bytes(data)
    return name


def _patch_path(job_id: str) -> Path:
    """The whole change as a patch, kept to carry it into a follow-up's clone (stage 175). The
    job's ``diff`` is for reading and may be cut; this is not."""
    return _jobs_dir() / f"{job_id}.patch"


# The runs this process is carrying, by job id: (turn handle, the job being run). Stop reaches the
# engine through the handle, and records on the running job so the timeline's numbering holds. What the
# admin says goes onto the same job, and the lock is held wherever a run stops listening, so that it is
# either heard there or refused.
_RUNNING: Dict[str, Any] = {}
_RUNNING_LOCK = threading.RLock()
#: Why a run's checks were ended when the admin said more: it is not a Stop.
SAID_MORE = "the admin said more"


def _lock(path: Path) -> Any:
    """``path``, locked until it is closed, or None while another holds it. The kernel lets go of it
    when the process ends, however it ends."""
    held = path.open("a")
    if fcntl is not None:
        try:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            held.close()
            return None
    return held


def _free(job_id: str) -> Any:
    """The right to carry this run, until it is closed, or None while somebody has it. The run's own
    timeline is the lock: whoever carries a run is the one who writes it."""
    with _RUNNING_LOCK:
        return None if job_id in _RUNNING else _lock(_events_path(job_id))


def _claim(job_id: str, before: Callable[[], Any] = lambda: None) -> Any:
    """The right to carry this run, or what ``before`` answers first. A run that has just ended lets go
    a moment after it says so, and one that has just begun is not known here yet."""
    for _ in range(10):
        got = before() or _free(job_id)
        if got is not None:
            return got
        time.sleep(0.1)
    raise AdminRunConflict("the run is still going: stop it or wait for it to end")


@contextmanager
def _turn(job: Job) -> Iterator[None]:
    """One turn of a run, which Stop ends wherever it is. A round is a turn of its own, because the
    model proxy gives each turn half an hour."""
    handle = turn_control.begin(job.owner)
    with _RUNNING_LOCK:
        before = (_RUNNING.get(job.id) or (None,))[0]
        _RUNNING[job.id] = (handle, job)
    try:
        if before is not None and before.cancelled and before.reason != SAID_MORE:     # asked between two rounds
            raise turn_control.TurnCancelled("stopped by the admin")
        with turn_control.bound(handle):
            yield
    finally:
        turn_control.end(handle)


def _setting(name: str, default: int, least: int) -> int:
    try:
        return max(least, int(os.getenv(name) or default))
    except ValueError:
        return default


def auto_rounds() -> int:
    """How often a run goes on by itself after each thing the admin says (0: never)."""
    return _setting(AUTO_ENV, 3, 0)


def _place(job: Job) -> Any:
    """One of the places for a run at work, waited for while others hold them all. A grade keeps many of
    a server's processors busy for minutes, so runs take turns."""
    said = False
    while True:
        for n in range(_setting(PLACES_ENV, 2, 1)):
            held = _lock(_work_root() / f"place-{n}.lock")
            if held is not None:
                return held
        if not said:
            said = True
            _note(job, "waiting", "Waiting for its turn: other runs are under way.")
        _pause(PLACE_POLL_S)


def _pause(seconds: float) -> None:
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        turn_control.raise_if_cancelled()
        time.sleep(min(turn_control.POLL_S, seconds))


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


def _note(job: Job, because: str, text: str) -> None:
    """A line in the timeline that the run says about itself."""
    record_event(job, "note", because=because, text=text)


def widest_scope() -> str:
    """What a change made here may touch at most: the deployment's rule, in its profile (stage 355)."""
    from agent_runtime import plugins

    return plugins.registry().profile.admin_scope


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


def current_job() -> Optional[Job]:
    """The job this thread is running, None outside a run."""
    return _CURRENT.get()


def listener() -> Callable[[], str]:
    """For the engine: each call answers with what the admin has said since the last one. Read it in the
    run's own thread, as ``emitter``."""
    job = _CURRENT.get()
    return (lambda: "") if job is None else (lambda: _hear(job))


def _hear(job: Job, now: str = "The admin also says") -> str:
    """What the admin has said that the engine has not been told, "" when nothing. It stays a part of
    what the round is asked (after ``now``), so that a round that breaks off is told again."""
    with _RUNNING_LOCK:
        said = "\n\n".join(job.messages[job.heard:])
        if not said:
            return ""
        job.heard = len(job.messages)
        job.ask = f"{job.ask}\n\n{now}:\n{said}".strip()
        _save(job)
        record_event(job, "heard", messages=job.heard)
    return said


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


def _leave(job: Job, state: str) -> None:
    """On to a state in which nobody listens, once the engine has heard everything the admin said."""
    with _RUNNING_LOCK:
        if job.heard < len(job.messages):
            raise _Short("", "")                 # ``_settle`` takes it up
        _set_state(job, state)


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
    if job.pr_url:                   # what it was brought up to date with may be on GitHub alone (stage 357)
        from agent_runtime import admin_pull

        admin_pull.fetch(job, dest)
    base = job.base or f"origin/{base_branch()}"
    if not job.into:                 # a change made on a branch goes back into it (stage 357)
        named = base.removeprefix("origin/")
        there = _git(dest, "rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{named}", check=False).strip()
        job.into = named if there and named != "HEAD" else base_branch()
    # A fresh clone has only the default branch locally; every other branch is origin/<name>. The
    # admin types a branch's name, so "dsh" is tried as given and then as origin/dsh (stage 173.1:
    # on the prototype server "dsh" failed as "no commit").
    for candidate in (base, f"origin/{base}"):
        found = _git(dest, "rev-parse", "--verify", "--quiet", f"{candidate}^{{commit}}", check=False).strip()
        if found:
            job.base = found
            break
    else:
        raise AdminRunError("GitHub could not be asked for what this change is made on; try again in a moment"
                            if job.pr_url else f"no commit or branch {base!r} in {src}")
    job.branch = f"admin/{_slug(job.task)}-{job.id[:6]}"
    _git(dest, "checkout", "--quiet", "-b", job.branch, job.base)


def _frontend_rule() -> str:
    from agent_runtime import admin_frontend

    if admin_frontend.enabled():
        return ("The frontend (map-ui-prototype/) is graded by tsc and its check:* scripts (stage 214), and the "
                "page is built and opened; a code change there brings a check of its own, and "
                "run_frontend_checks runs all of it.")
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
            raise AdminRunError("your GitHub account could not be used: its sign-in ran out, or GitHub did not "
                                "answer. Try again, or connect it again on the admin page")
        return token
    token = (os.getenv(TOKEN_ENV) or "").strip()
    if not token:
        raise AdminRunError(f"{TOKEN_ENV} is not set and no GitHub account is connected, so the "
                            "change cannot be opened")
    return token


def signature(job: Job) -> Tuple[List[str], str]:
    """Who a commit is by, for git's argv, and the line that names the co-author. The admin who asked is
    the author when they have connected a GitHub account, with the admin agent as co-author (stage 207);
    else the admin agent."""
    person = _admin_github(job.owner)
    name, email = (person["name"], person["email"]) if person else AUTHOR
    return (["-c", f"user.name={name}", "-c", f"user.email={email}"],
            f"Co-authored-by: {AUTHOR[0]} <{AUTHOR[1]}>" if person else "")


def commit(job: Job, work: Path, *, again: bool = False) -> bool:
    """Commit what the engine changed. False when nothing changed. ``again`` gives it the time it had, so
    a rebuilt change is the same commit: one already pushed is then there, not a second one beside it."""
    _clear_engine_state(work)
    _git(work, "add", "-A")
    if not _git(work, "status", "--porcelain").strip():
        return False
    first = job.task.strip().splitlines()[0][:60] if job.task.strip() else "change"
    who, co_author = signature(job)
    if not again or not job.committed:
        job.committed = int(time.time())
    when = f"{job.committed} +0000"
    _git(work, *who, "commit", "--quiet", "--no-verify", "-m",
         f"Admin mode: {first}\n\nTask:\n{job.task}\n\nJob {job.id}" + (co_author and f"\n\n{co_author}"),
         env={"GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when})
    job.head = _git(work, "rev-parse", "HEAD").strip()
    return True


Opener = Callable[[Job, Path], str]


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


def own_words(message: str) -> str:
    """An admin's message without what it quotes: a comment or a log, which is on GitHub as it is. Copied
    into the pull request it would name people there again (stage 357)."""
    return re.sub(r"(?m)^>.*\n?", "", message).strip()


def pr_body(job: Job) -> str:
    transcript = job.transcript[-TRANSCRIPT_CHARS:]
    labels = sorted((job.report.get("protected") or {}).keys())
    parts = [f"Proposed by admin mode (job `{job.id}`). Draft: a person reviews and merges.",
             f"\n**Task**\n\n{job.task}",
             *([("\n**Follow-ups from the admin**\n\n" + "\n".join(f"{i}. {own_words(m)}" for i, m in enumerate(job.messages, 2)))]
               if job.messages else []),
             "\n**The host's gate**\n\n" + admin_gate.render(job.report)]
    if job.tried:
        parts.append("\n**What the engine asked the changed agent, and what it answered**\n\n```\n" + _fenced(
            "\n\n".join(f"{t['message']}\n  tools: {', '.join(t.get('tools') or []) or 'none'}\n  {t['answer'][:600]}"
                        for t in job.tried)) + "\n```")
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
    body = "\n".join(parts)
    return body if len(body) <= PR_BODY_CHARS else body[:PR_BODY_CHARS] + "\n… (cut here: GitHub takes no more)"


def github_opener(job: Job, work: Path) -> str:
    """Open a draft pull request for the change, or put this version on the one it has; its address."""
    from agent_runtime import admin_pull

    return admin_pull.propose(job, work)


def _keep_change(job: Job, work: Path) -> None:
    """After a commit: the readable diff on the job, and the whole patch beside it. A verdict is about
    one tree, so it goes when the tree does."""
    job.diff = change_diff(work, job.base, job.head)
    tree = _git(work, "rev-parse", f"{job.head}^{{tree}}").strip()
    if tree != job.tree:
        job.verdict, job.report, job.pr_preview, job.tried = "", {}, "", []
    job.tree = tree
    proc = fork_safe.run(["git", "-C", str(work), "diff", "--binary", "--no-color", "--no-ext-diff",
                          job.base, job.head], capture_output=True, timeout=120)
    patch = proc.stdout if proc.returncode == 0 else b""
    path = _patch_path(job.id)
    if patch and len(patch) <= PATCH_BYTES:
        whole = path.with_suffix(".patch.tmp")
        whole.write_bytes(patch)
        whole.replace(path)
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


def _keep_unfinished(job: Job, work: Path) -> bool:
    """Keep what the engine had written when its work broke off, ungraded, so that the next round goes
    on from it. Whether there was anything new."""
    before = job.tree
    try:
        if not (work / ".git").is_dir():
            return False
        (work / ".git" / "index.lock").unlink(missing_ok=True)       # git's own, when it was cut too
        commit(job, work)
        job.head = _git(work, "rev-parse", "HEAD").strip()
        if job.head == job.base:
            return False
        _keep_change(job, work)
    except Exception:  # noqa: BLE001 - the run still ends in a recorded state
        logger.warning("admin run %s: the unfinished work was not kept", job.id, exc_info=True)
        return False
    if job.tree == before:
        return False
    record_event(job, "committed", head=job.head, branch=job.branch, partial=True)
    return True


def rebuild(job: Job, work: Path) -> List[str]:
    """The kept change on a fresh clone of its base, committed as it was; the files it touches.
    Refused unless it is the kept change exactly."""
    clone(job, work)
    files = _carry(job, work)
    if not files or not commit(job, work, again=True):
        raise AdminRunError("the change was not kept, so it cannot be built again; run it again")
    tree = _git(work, "rev-parse", "HEAD^{tree}").strip()
    if tree != job.tree:
        raise AdminRunError(f"the rebuilt change is not the one the gate graded (tree {tree[:12]}, "
                            f"graded {job.tree[:12]}); run it again")
    return files


def _prompt(job: Job, carried: Optional[List[str]]) -> str:
    """What the engine is told this time: the task, and when it goes on with a change (``carried``: the
    files it touches), what is there, what was said, and what is asked now."""
    prompt = engine_prompt(job.task, job.scope)
    if carried is None:
        return prompt + (f"\n\n{job.ask}" if job.ask else "")
    said, attached = [m for m in job.messages if f"\n{m}\n" not in f"\n{job.ask}\n"], admin_files.names(job.id)
    report = (job.transcript.rsplit("Report:", 1)[-1].strip() if "Report:" in job.transcript else "")[-3000:]
    return (
        prompt
        + "\n\nThis continues a change already made. The clone holds it, uncommitted"
        + (": " + ", ".join(carried) if carried else " (it had written nothing)") + ".\n"
        + ("Earlier follow-ups from the admin:\n" + "".join(
            f"- {m[:EARLIER_CHARS]}{' […]' if len(m) > EARLIER_CHARS else ''}\n" for m in said) if said else "")
        + (f"Attached so far: {', '.join(attached)}\n" if attached else "")
        + (f"Your last report:\n{report}\n" if report else "")
        + (f"\n{job.cut}\n" if job.cut else "")
        + (f"\n{job.ask}\n" if job.ask else "")
        + "\nRead what is there before changing it."
    )


class _Short(Exception):
    """A round that ended short of a change the admin can take. It ends the run in ``state`` with
    ``error``, unless the run can go on by itself: then ``again`` says so in the timeline, and the
    engine is told ``ask`` (something new to do) or ``cut`` (why its work broke off), or with ``grade``
    the change is checked again as it is. Without a ``state`` it ended for what the admin said."""

    def __init__(self, state: str, error: str, *, because: str = "", again: str = "", ask: str = "",
                 cut: str = "", failing: Sequence[str] = (), pause: float = 0.0, grade: bool = False) -> None:
        super().__init__(error)
        self.grade = grade
        self.state, self.error, self.because, self.again = state, error, because, again
        self.ask, self.cut, self.failing, self.pause = ask, cut, list(failing), pause


def _reasons(report: Dict[str, Any]) -> str:
    return "; ".join(report.get("reasons") or [])[:2000]


def _refused(report: Dict[str, Any]) -> _Short:
    """The gate said no. When the engine can do something about it, it is told what failed."""
    error = _reasons(report)
    if not admin_gate.engine_can_act(report):
        return _Short("rejected", error)
    failing = admin_gate.failing(report)
    return _Short(
        "rejected", error, because="checks", failing=failing,
        again=f"{len(failing)} check{'' if len(failing) == 1 else 's'} failed.",
        ask="The host graded this change and it did not pass:\n" + admin_gate.findings(report)
            + "\n\nFind the cause in the change and fix it. Never weaken a test to get past it. If a test "
              "fails for a reason that is not the change's, leave the change as it is and say so in your report.")


def _goes_on(job: Job, short: _Short) -> bool:
    """Whether the run takes this up by itself. Not past its number of times, and not when the same
    checks fail again after a try."""
    limit = auto_rounds()
    if not short.again or job.alone >= limit:
        return False
    if short.failing:
        if short.failing == job.failing:
            short.error = (short.error + " (the same checks failed again after another try)")[:2000]
            return False
        job.failing = short.failing
    job.alone += 1
    if short.ask:
        job.ask = short.ask
    job.cut = short.cut
    job.state = "grading" if short.grade else "queued"    # a run cut from here starts this round, not the last one
    _save(job)
    _note(job, short.because, f"{short.again} It goes on by itself ({job.alone} of {limit}).")
    if short.pause:
        _pause(short.pause)
    return True


def _found(job: Job) -> str:
    """Where the last round left the change, for whoever goes on with it."""
    if job.question:
        seen = [f"{n}. {p['shows'] or p['picture']} ({p['picture']})" for n, p in enumerate(job.question.get("pictures") or [], 1)]
        return "\n".join([f"You asked the admin:\n{job.question.get('question')}", *(["They were shown:", *seen] if seen else [])])
    if job.verdict:
        return f"The gate's last verdict: {job.verdict}" \
               + ("" if job.verdict == "pass" else "\n" + admin_gate.findings(job.report))
    return f"The last round ended: {job.error}" if job.error else ""


def _settle(job: Job, state: str, error: str) -> bool:
    """The run ends in ``state``, unless the admin said something the engine has not been told: then it
    goes back to the engine with that. Whether it ended."""
    with _RUNNING_LOCK:
        stopped = job.state == "grading" and not job.verdict
        job.state, job.error = state, error
        if state and job.heard == len(job.messages):
            return True
        job.ask = _found(job)
        job.rounds += 1
        job.error, job.cut, job.alone, job.failing = "", "", 0, []
        job.state = "queued"
        _save(job)
    _note(job, "said", "The checks were stopped: the change goes back to work with what you said." if stopped
          else "It goes on with what you said.")
    return False


#: How the engine's work can break off with something to go on from: what the timeline says of it, and
#: what the engine is told when it goes on.
BROKE_OFF = {
    "step_limit": ("It ran out of steps before it finished.",
                   "You used all your steps before you finished."),
    "no_report": ("It stopped without saying that it was done.",
                  "Your work on this ended without a report."),
    "provider": ("The model's provider failed. It is asked again in a minute.",
                 "The model's provider failed while you were working on this."),
}


def _engine_round(job: Job, work: Path, engine: Engine) -> None:
    """The engine's part of a round: a fresh clone, the change so far, what is asked now, the commit."""
    clone(job, work)
    record_event(job, "cloned", base=job.base)
    carried: Optional[List[str]] = None            # until something was done, there is nothing to go on with
    if job.cut or job.transcript or _patch_path(job.id).is_file():
        carried = _carry(job, work)
        record_event(job, "carried", files=carried)
        if job.pr_url:
            from agent_runtime import admin_pull

            carried = admin_pull.join(job, work) or carried
    _hear(job, "The admin says" if job.question else "The admin also says" if carried is None else "The admin now asks")
    job.question = {}
    prompt = _prompt(job, carried)
    turn_control.raise_if_cancelled()
    _set_state(job, "working")
    result = engine(work, prompt)
    heading = (f"\n\n--- Going on by itself ({job.alone})\n" if job.alone else
               f"\n\n--- Round {job.rounds}: {own_words((job.messages or [''])[-1])[:200]}\n" if job.rounds > 1 else "")
    job.transcript = (job.transcript + heading + str(result.get("transcript") or ""))[-50_000:]
    ended, error = result.get("ended"), str(result.get("error") or "no reason given")
    # An engine that answers and leaves the change as it was did what it was asked, or said why not.
    if not result.get("ok") and not (carried and ended == "no_change"):
        job.question = dict(result.get("question") or {})
        if ended in ("needs_input", "no_change"):          # it asks, or it answered in words
            raise _Short("needs_input", error[:2000])
        error = f"the engine did not finish: {error}"[:2000]
        if ended not in BROKE_OFF:
            raise AdminRunError(error)
        again, cut = BROKE_OFF[ended]
        raise _Short("failed", error, because=ended, again=again, cut=cut,
                     pause=PROVIDER_PAUSE_S if ended == "provider" else 0.0)
    if not commit(job, work):
        raise AdminRunError("the engine changed nothing")
    _keep_change(job, work)
    job.tried = list(result.get("tried", job.tried))
    job.cut = ""
    record_event(job, "committed", head=job.head, branch=job.branch)


def _round(job: Job, engine: Engine, opener: "Opener", gate_kwargs: Dict[str, Any], grade_only: bool) -> str:
    """One round, from a fresh clone to where it leaves the run: the state it answers with.
    ``grade_only`` takes the change as it was kept and asks the engine nothing."""
    folder = _fresh_folder(job)
    work = _clone_path(job)
    job.scope = min(job.scope, widest_scope(), key=ADMIN_SCOPES.index)       # the rule as it is now
    try:
        _set_state(job, "cloning")
        if grade_only:
            rebuild(job, work)
            job.verdict, job.report, job.pr_preview = "", {}, ""
        else:
            _engine_round(job, work, engine)
        if job.verdict == "fail":      # the engine left the change as it was, and said why
            raise _Short("rejected", _reasons(job.report))
        if not job.verdict:
            _leave(job, "grading")
            try:
                job.report = admin_gate.gate(work, job.base, job.head, **{
                    "work_root": folder, "scope": job.scope, "times": _work_root() / "test-times.json",
                    "on_check": lambda name, ok=None: record_event(job, "checking", name=name, ok=ok), **gate_kwargs})
            except admin_containers.NoContainer as exc:           # nothing was found out about the change
                raise _Short("failed", f"the change could not be checked: {exc}", because="unchecked", grade=True,
                             again="The checks could not run.", pause=PROVIDER_PAUSE_S) from exc
            job.verdict = job.report.get("verdict") or "fail"
            theirs = admin_files.shared(job.id, work, [row["path"] for row in job.report.get("changed") or []])
            if theirs:
                job.report["review"] = [*(job.report.get("review") or []), *theirs]
            record_event(job, "graded", verdict=job.verdict, reasons=job.report.get("reasons") or [])
            if job.verdict != "pass":
                raise _refused(job.report)
        job.pr_preview = pr_body(job)
        if job.dry_run:
            return "graded"
        _leave(job, "opening")
        job.pr_url = opener(job, work)
        return "opened"
    finally:
        if job.state == "working":     # it broke off, whether by a stop, a failure or its own limits
            _keep_unfinished(job, work)
        shutil.rmtree(folder, ignore_errors=True)


def run(job: Job, *, engine: Optional[Engine] = None, opener: Optional[Opener] = None,
        gate_kwargs: Optional[Dict[str, Any]] = None, grade_only: bool = False, held: Any = None) -> Job:
    """Carry one job as far as it goes, saving its state as it goes. Never raises. What a round is
    asked beyond the task is on the job (``ask``, ``cut``), so a run that is cut can be taken up."""
    opener = opener or github_opener
    engine = engine or default_engine()
    held = held or _claim(job.id)
    place = None
    bound = _CURRENT.set(job)
    try:
        with _turn(job):
            place = _place(job)
        while True:
            state, error = "", ""
            try:
                with _turn(job):
                    try:
                        state = _round(job, engine, opener, gate_kwargs or {}, grade_only)
                    except _Short as short:
                        if _goes_on(job, short):
                            grade_only = short.grade
                            continue
                        state, error = short.state, short.error
            except turn_control.TurnCancelled as ended:
                if str(ended) != SAID_MORE:
                    raise
            grade_only = False
            if _settle(job, state, error):
                break
    except turn_control.TurnCancelled:
        job.state, job.error = "stopped", "stopped by the admin"
    except Exception as exc:  # noqa: BLE001 - a run ends in a recorded state, whatever happened
        logger.warning("admin run %s failed", job.id, exc_info=True)
        job.state, job.error = "failed", f"{type(exc).__name__}: {exc}"[:2000]
    finally:
        if place is not None:
            place.close()
        _CURRENT.reset(bound)
        _end(job, held)
    return job


def _end(job: Job, held: Any) -> None:
    """A carried run ends: where it stands, its last event, and the right to carry it."""
    if job.state in ("failed", "stopped", "graded") and job.verdict:
        # Nothing came of what broke off, and the change is still the one that was graded, or proposed.
        job.state = "opened" if job.pr_url and job.pull.get("tree") == job.tree else \
            "graded" if job.verdict == "pass" else "rejected"
    if job.state == "graded":          # nothing is opened, and it can be
        job.dry_run, job.promoted = True, False
    with _RUNNING_LOCK:
        _RUNNING.pop(job.id, None)
    record_event(job, "state", state=job.state, **({"error": job.error} if job.error else {}),
                 **({"pr_url": job.pr_url} if job.pr_url else {}))
    _save(job)
    held.close()


# --- a run whose server went away (stage 346) ---------------------------------------------------

def _catch_up(job: Job) -> None:
    """The count of events as the timeline has it. The record was last saved before some of them, and
    the last line may have been cut in the middle."""
    path = _events_path(job.id)
    with path.open("rb+") as fh:
        if fh.seek(0, os.SEEK_END):
            fh.seek(-1, os.SEEK_END)
            if fh.read(1) != b"\n":
                fh.write(b"\n")
    job.events = max([job.events, *(int(e.get("n") or 0) for e in events(job.id) or [])])


def _take_up(job: Job, held: Any, background: bool) -> bool:
    """Go on with a run that was cut, from what it had written; whether it goes on."""
    was = job.state
    _catch_up(job)
    admin_containers.end(_folder(job.id))
    if was == "working":
        _keep_unfinished(job, _clone_path(job))
    limit = auto_rounds()
    if job.alone >= limit or time.time() - job.updated > TAKE_UP_S:
        job.state = "failed"
        job.error = "the server went away while this run was under way, and it did not go on by itself"
        _end(job, held)
        return False
    job.alone += 1
    if was == "working":
        job.cut = "The server restarted while you were working on this."
    _note(job, "restart", f"The server restarted while this run was {DOING.get(was, was)}. "
                          f"It goes on by itself ({job.alone} of {limit}).")
    if was == "opening":
        _in_thread(background, _open_graded, job, github_opener, held)
    else:
        _in_thread(background, run, job, grade_only=was == "grading", held=held)
    return True


#: What a run in a state was doing, for the sentence that says where it was cut.
DOING = {"queued": "waiting to start", "cloning": "getting the code", "working": "being worked on",
         "grading": "being checked", "opening": "being opened as a pull request"}


def take_up_cut_runs(background: bool = True) -> List[str]:
    """The runs that were under way when their server went away, taken up where they were; their ids.

    Called once, as a server starts (``deploy/gunicorn.conf.py``, ``api/server.py``), never when the
    server is imported: the tests and the gateway import it too. A run another process holds is that
    process's. Never raises: a server starts whatever became of a run."""
    taken: List[str] = []
    try:
        cut = [] if cannot_carry() else sorted(p.stem for p in _jobs_dir().glob("*.json"))
    except Exception:  # noqa: BLE001
        logger.warning("admin mode: the runs could not be read", exc_info=True)
        return taken
    for job_id in cut:
        try:
            job = _load(job_id, None)
            if job is None or job.state in FINAL_STATES:
                continue
            held = _lock(_events_path(job_id))
            if held is None:
                continue
            job = _load(job_id, None)
            if job is None or job.state in FINAL_STATES:          # it ended while we looked
                held.close()
            elif _take_up(job, held, background):
                taken.append(job_id)
        except Exception:  # noqa: BLE001
            logger.warning("admin run %s was cut and could not be taken up", job_id, exc_info=True)
    if taken:
        logger.info("admin mode: went on with what the last server left: %s", ", ".join(taken))
    return taken


def _in_thread(background: bool, target: Callable[..., Any], job: Job, *args: Any, **kwargs: Any) -> None:
    if background:
        threading.Thread(target=target, args=(job, *args), kwargs=kwargs, name=f"admin-run-{job.id}",
                         daemon=True).start()
    else:
        target(job, *args, **kwargs)


def _load(job_id: str, owner: Optional[str]) -> Optional[Job]:
    record = get(job_id, owner)
    if record is None:
        return None
    known = {f for f in Job.__dataclass_fields__}
    job = Job(**{k: v for k, v in record.items() if k in known})
    if "heard" not in record:          # written before stage 348: the engine was given each message at once
        job.heard = len(job.messages)
    if job.pr_url and not job.pull:    # and before stage 357: what was opened is what was graded
        job.pull = {"head": job.head, "tree": job.tree, "at": job.updated}
    return job


def stop(job_id: str, owner: str) -> Optional[str]:
    """End a run that is under way; what it wrote is kept. ``stopping``, or ``not_running`` when there
    is nothing to stop (it has ended, or it is opening its pull request); None when there is no such
    job of ``owner``'s."""
    record = get(job_id, owner)
    if record is None:
        return None
    with _RUNNING_LOCK:
        handle, job = _RUNNING.get(job_id) or (None, None)
        if handle is not None and job.state in STOPPABLE:
            handle.reason = "stopped by the admin"
            handle.event.set()
            record_event(job, "stop", text="Stop requested")
            return "stopping"
    if handle is None and record["state"] not in FINAL_STATES:
        held = _lock(_events_path(job_id))
        if held is not None:                       # cut, and nothing took it up: this ends it
            job = _load(job_id, owner)
            _catch_up(job)
            job.state, job.error = "stopped", "the server went away while this run was under way"
            _end(job, held)
            return "stopping"
    return "not_running"


def _tell(job_id: str, message: str, files: Sequence[Any]) -> Optional[Job]:
    """Say something to a run that is under way here. None when it takes nothing now: it has ended, it is
    ending, or another process carries it."""
    with _RUNNING_LOCK:
        handle, job = _RUNNING.get(job_id) or (None, None)
        if handle is None or job.state not in STOPPABLE or (handle.cancelled and handle.reason != SAID_MORE):
            return None
        _room_for_more(job)
        message = admin_files.keep(job_id, message, files)
        job.messages.append(message)
        job.alone, job.failing = 0, []
        if job.state == "grading":               # of a change that is about to be another one
            handle.reason = SAID_MORE
            handle.event.set()
        record_event(job, "user", text=message, round=job.rounds, index=len(job.messages))
        _save(job)
    return job


def _room_for_more(job: Job) -> None:
    if job.rounds >= MAX_ROUNDS:
        raise AdminRunError(f"a run takes at most {MAX_ROUNDS} rounds; start a new one")


def follow_up(job_id: str, owner: str, message: str, *, files: Sequence[Any] = (), engine: Optional[Engine] = None,
              opener: Optional[Opener] = None, background: bool = True) -> Optional[Dict[str, Any]]:
    """The admin's next message, with the ``files`` that go along (``admin_files``). A run under way hears it
    as it works (stage 348). A finished one is continued with it (stage 175): the same job, its change so far
    applied to a fresh clone, the engine told what it did and what is asked now, and the result graded
    again. None when there is no such job of ``owner``'s."""
    message = str(message or "").strip()
    if not message:
        raise AdminRunError("a message is required")
    if len(message) > MAX_TASK_CHARS:
        raise AdminRunError(f"a message is at most {MAX_TASK_CHARS} characters")
    if get(job_id, owner) is None:
        return None
    admin_files.check(files, job_id)
    held = _claim(job_id, lambda: _tell(job_id, message, files))
    if isinstance(held, Job):
        return asdict(held)
    try:
        job = _load(job_id, owner)
        if job.state not in FINAL_STATES:
            raise AdminRunConflict(f"a run that is {job.state} cannot be continued")
        if job.pr_url:
            from agent_runtime import admin_pull

            seen = admin_pull.last_seen(job)
            if seen.get("state") in ("merged", "closed"):
                raise AdminRunConflict(f"its pull request was {seen['state']} on GitHub; start a new change for anything more")
            job.into = seen.get("into") or job.into
        _room_for_more(job)
        if job.promoted:                         # the admin opened it, so the admin says when it is updated too
            job.dry_run, job.promoted = True, False
        if not job.dry_run and opener is None and not can_open(job.owner):
            raise AdminRunError(f"{TOKEN_ENV} is not set and no GitHub account is connected, so this "
                                "change cannot be opened")
        job.ask = _found(job)                    # and with it, what the engine has not heard (``_hear``)
        message = admin_files.keep(job_id, message, files)
        job.messages.append(message)
        job.rounds += 1
        job.error, job.cut, job.alone, job.failing = "", "", 0, []
        job.state = "queued"
        record_event(job, "user", text=message, round=job.rounds)
        record_event(job, "state", state="queued")
        _save(job)
        _in_thread(background, run, job, engine=engine, opener=opener, held=held)
    except BaseException:
        held.close()
        raise
    return asdict(job)


def _open_graded(job: Job, opener: Opener, held: Any) -> Job:
    """Open a graded change as it stands (stage 176): the kept patch on a fresh clone of the same
    base, committed, and opened only if its tree is the one the gate graded. Nothing runs again:
    the grade was of this tree against this base. Never raises."""
    bound = _CURRENT.set(job)
    try:
        _fresh_folder(job)
        work = _folder(job.id) / f"{job.id}-open"
        rebuild(job, work)
        record_event(job, "committed", head=job.head, branch=job.branch, tree=job.tree)
        job.dry_run, job.promoted = False, True
        job.pr_url = opener(job, work)
        job.state = "opened"
    except Exception as exc:  # noqa: BLE001 - nothing was opened, and it can be tried again
        logger.warning("admin run %s: opening failed", job.id, exc_info=True)
        said = str(exc) if isinstance(exc, AdminRunError) else f"{type(exc).__name__}: {exc}"
        job.state, job.error = "failed", f"opening failed: {said}"[:2000]
    finally:
        shutil.rmtree(_folder(job.id), ignore_errors=True)
        _CURRENT.reset(bound)
        _end(job, held)
    return job


def open_graded(job_id: str, owner: str, *, opener: Optional[Opener] = None,
                background: bool = True) -> Optional[Dict[str, Any]]:
    """Open a graded dry run as a draft pull request, exactly as graded (stage 176). None when
    there is no such job of ``owner``'s."""
    if get(job_id, owner) is None:
        return None
    held = _claim(job_id)
    try:
        job = _load(job_id, owner)
        if job.state != "graded" or not job.dry_run:
            raise AdminRunConflict("only a dry run that passed the gate can be opened as it stands")
        if not job.tree or not _patch_path(job.id).is_file():
            raise AdminRunError("this run kept no copy of its change (it ran before stage 176); "
                                "run it again without a dry run")
        if opener is None and not can_open(owner):
            raise AdminRunError(f"{TOKEN_ENV} is not set on the server and no GitHub account is "
                                "connected, so nothing can be opened")
        job.error, job.alone = "", 0
        _set_state(job, "opening")
        record_event(job, "promote", text="Opening the graded change as it stands")
        _save(job)
        _in_thread(background, _open_graded, job, opener or github_opener, held)
    except BaseException:
        held.close()
        raise
    return asdict(job)


def default_engine() -> Engine:
    """The agent's own loop on the clone (stage 173)."""
    from agent_runtime.admin_engine import agent_engine

    return agent_engine


def cannot_carry() -> str:
    """Why this server cannot carry a run, "" when it can."""
    from agent_runtime import deployment_mode

    if (os.getenv(admin_gate.IMAGE_ENV) or "").strip():
        why = admin_containers.why_not("grade")
        if why:
            return why
    elif not deployment_mode.is_local():
        # A deployment grades in a container with no network; only a developer's machine may grade
        # in the agent's own process (stage 170).
        return (f"{admin_gate.IMAGE_ENV} is not set: a deployment grades a change in a "
                "container of the agent's image with no network")
    if not shutil.which("git"):
        return ("git is not installed where the agent runs, so a run cannot clone "
                "or commit (the agent's image installs it since stage 168)")
    return ""


def _checks_s() -> Optional[float]:
    """How long the checks took the last time they ran here, on whoever's change: so that an admin
    knows whether to wait a minute or half an hour. None before the first."""
    stamped = []
    for path in _jobs_dir().glob("*.json"):
        with suppress(OSError):
            stamped.append((path.stat().st_mtime, path))
    for _, path in sorted(stamped, reverse=True):
        try:
            report = json.loads(path.read_text(encoding="utf-8")).get("report") or {}
        except (OSError, ValueError):
            continue
        if report.get("seconds"):
            return report["seconds"]
    return None


def about() -> Dict[str, Any]:
    """What a change is proposed to here, what it may touch at most (the page needs a grader of its own),
    whether a model here can see a picture, how long the checks take, why no change can be made, "" when one can,
    and whether a pull request opens for an admin who has connected no account."""
    from agent_runtime import admin_frontend
    from agent_runtime.plugins.packages import look_at_image

    try:
        repo, why = repo_name(), cannot_carry()
    except AdminRunError as exc:                 # misconfigured: said here, not at the first run
        repo, why = "", str(exc)
    return {"repo": repo, "base": base_branch(), "scope": widest_scope(), "page": admin_frontend.enabled(),
            "sees": not look_at_image.why_not(),
            "checks_s": _checks_s(), "why_not": why, "shared_token": bool((os.getenv(TOKEN_ENV) or "").strip())}


def forget(job_id: str, owner: str) -> Optional[bool]:
    """Delete an ended run with its timeline and its change. None when there is no such run of
    ``owner``'s. A run that opened a pull request stays: it is the record of what was proposed."""
    if get(job_id, owner) is None:
        return None
    held = _claim(job_id)
    try:
        if _load(job_id, owner).pr_url:
            raise AdminRunConflict("this change was proposed; its run is the record of what was checked")
        for path in (_jobs_dir() / f"{job_id}.json", _patch_path(job_id), _events_path(job_id), *pictures(job_id)):
            path.unlink(missing_ok=True)
        shutil.rmtree(admin_files.folder(job_id), ignore_errors=True)
    finally:
        held.close()
    return True


def start(task: str, owner: str, *, base: str = "", files: Sequence[Any] = (), engine: Optional[Engine] = None,
          opener: Optional[Opener] = None, background: bool = True,
          dry_run: bool = False, scope: str = "") -> Dict[str, Any]:
    """Record a job for ``task``, with the ``files`` that go along (``admin_files``), and run it (in a thread
    unless ``background`` is False). A dry run grades the change and opens nothing. The change may touch what
    the deployment allows: nobody can tell from a request whether it takes a plugin, the core or the page.
    ``scope`` asks for less."""
    task = str(task or "").strip()
    if not task:
        raise AdminRunError("a task is required")
    if len(task) > MAX_TASK_CHARS:
        raise AdminRunError(f"a task is at most {MAX_TASK_CHARS} characters")
    admin_files.check(files)
    scope = str(scope or widest_scope()).strip()
    if scope not in ADMIN_SCOPES:
        raise AdminRunError(f"scope must be one of {', '.join(ADMIN_SCOPES)}")
    if ADMIN_SCOPES.index(scope) > ADMIN_SCOPES.index(widest_scope()):
        raise AdminRunError("this server takes changes to one plugin only")
    if base and not re.fullmatch(r"[0-9a-f]{7,40}|[A-Za-z0-9._/-]{1,100}", base):
        raise AdminRunError("base must be a commit or a branch name")
    repo_name()                      # a misconfigured repository refuses before anything runs
    if cannot_carry():
        raise AdminRunError(cannot_carry())
    if not dry_run and opener is None and not can_open(owner):
        # Found out before the run, not after minutes of work that could then go nowhere.
        raise AdminRunError(f"{TOKEN_ENV} is not set and no GitHub account is connected, so a change "
                            "cannot be opened; start a dry run to see the change graded")
    job = Job(id=uuid.uuid4().hex[:12], task=task, owner=str(owner), base=base, dry_run=bool(dry_run),
              scope=scope)
    held = _claim(job.id)
    task = job.task = admin_files.keep(job.id, task, files)
    record_event(job, "state", state="queued", task=task, dry_run=bool(dry_run), scope=scope)
    _save(job)
    _in_thread(background, run, job, engine=engine, opener=opener, held=held)
    return asdict(job)


__all__ = ["AdminRunConflict", "AdminRunError", "FINAL_STATES", "Job", "STATES", "clone", "commit", "current_job",
           "current_scope", "default_engine", "engine_prompt", "emitter", "events",
           "follow_up", "get", "listener", "open_graded", "rebuild", "record_event", "stop", "take_up_cut_runs", "work_folder",
           "github_opener",
           "list_jobs", "pr_body", "run", "start", "can_open"]
