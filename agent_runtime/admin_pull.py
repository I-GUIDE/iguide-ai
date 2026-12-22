"""A change's pull request: opened, given the change's next version, and what became of it on GitHub (stage 357).

A proposed change was final for admin mode until then. Whatever came back from the review was done outside the
agent: a reviewer's comment, a conflict with the branch it goes into, a commit somebody pushed.

- ``propose`` opens the draft pull request. For a change that has one it puts the graded version on it, as one
  commit on top of what the branch has, so a push never replaces what somebody else pushed.
- ``join`` runs before the engine goes on with a proposed change. It takes in what others pushed to the branch,
  and the branch the change goes into where the two conflict.
- ``look`` is what GitHub says of the pull request now, for the admin to read. What reviewers wrote is other
  people's text: the engine sees none of it unless the admin puts it in a message.

Nothing here merges, approves or closes a pull request. The token is the admin's own or the deployment's
(``admin_run._opening_token``). It reaches git in the environment and is in no argv, log or record.
"""
from __future__ import annotations

import base64
import logging
import re
import threading
import time
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from agent_runtime import admin_gate
from agent_runtime import admin_run as ar

logger = logging.getLogger(__name__)

API = "https://api.github.com"
#: How long an answer of GitHub's is shown before it is asked again, how long it may take, and how long after a
#: push it may still be of the commit before.
FRESH_S = 30.0
WAIT_S = 15
SETTLES_S = 60.0
COMMENT_CHARS = 3000
#: Of comments, of reviews and of checks GitHub gives at most so many at a time, oldest first. No more is read
#: than ten times that.
PAGE_ROWS = 100
PAGES = 10


def remote() -> str:
    return f"https://github.com/{ar.repo_name()}.git"


def _auth_env(token: str) -> Dict[str, str]:
    """The token for git, in the environment, never in an argv another process can read."""
    if not token:
        return {"GIT_TERMINAL_PROMPT": "0"}
    basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    return {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "http.https://github.com/.extraheader",
            "GIT_CONFIG_VALUE_0": f"AUTHORIZATION: basic {basic}", "GIT_TERMINAL_PROMPT": "0"}


def _ask(method: str, path: str, token: str, **kwargs: Any) -> Any:
    """One request to GitHub about the repository, and its answer. No answer is an ``OSError``, as requests' errors are."""
    import requests

    headers = {"Accept": "application/vnd.github+json", **({"Authorization": f"Bearer {token}"} if token else {})}
    return getattr(requests, method)(f"{API}/repos/{ar.repo_name()}/{path}", timeout=WAIT_S, headers=headers, **kwargs)


# --- putting a change there ---------------------------------------------------------------------

def propose(job: "ar.Job", work: Path) -> str:
    """Push the change and open a draft pull request for it, or put it on the one it has; its address. Asked
    again after an opening that was cut, it answers with what is already there."""
    token = ar._opening_token(job.owner)
    commit = _next_commit(job, work) if job.pr_url else job.head
    ar._git(work, "push", "--quiet", remote(), f"{commit}:refs/heads/{job.branch}", env=_auth_env(token))
    has = {"head": commit, "tree": job.tree, "at": time.time(), "messages": len(job.messages)}
    if job.pr_url:
        job.pull = has
        try:                                          # the change is there, which is what counts
            said = _ask("patch", f"pulls/{number(job)}", token, json={"body": ar.pr_body(job)}).status_code
        except OSError:
            said = 0
        if not 200 <= said < 300:
            ar._note(job, "github", "The pull request has this version, but GitHub did not take its new description"
                     + (f": HTTP {said}." if said else "."))
        return job.pr_url
    first = job.task.strip().splitlines()[0][:70] if job.task.strip() else "change"
    try:
        said = _ask("post", "pulls", token, json={
            "title": f"Admin mode: {first}", "head": job.branch, "base": job.into or ar.base_branch(),
            "body": ar.pr_body(job), "draft": True})
        found = said.json() if said.status_code < 300 else None
        if said.status_code == 422:
            there = _ask("get", "pulls", token, params={
                "head": f"{ar.repo_name().split('/')[0]}:{job.branch}", "state": "all"})
            found = (there.json() or [None])[0] if there.status_code == 200 else None
    except OSError as exc:
        raise ar.AdminRunError("GitHub did not answer. Open it again in a moment") from exc
    if not found:
        raise ar.AdminRunError(f"GitHub refused the pull request: HTTP {said.status_code} {said.text[:300]}")
    job.pull = has
    return str(found.get("html_url") or "")


def number(job: Any) -> int:
    """The pull request's number, from its address."""
    return int(re.search(r"/pull/(\d+)", job.pr_url)[1])


def _next_commit(job: "ar.Job", work: Path) -> str:
    """The graded tree as the next commit of the pull request's branch."""
    head = _met(work)[0]
    if not head:
        raise ar.AdminRunError("GitHub could not be asked what is on the pull request now; try again in a moment")
    if _tree(work, head) == job.tree:                 # an update that was cut after its push
        return head
    if head != job.pull.get("head"):
        raise ar.AdminRunConflict("somebody pushed to the pull request's branch after this was checked. Ask for "
                                  "it to be brought up to date: it takes that in and is checked again")
    asked = [said for m in job.messages[int(job.pull.get("messages") or 0):] if (said := ar.own_words(m))] or [job.task]
    return _commit(job, work, job.tree, [head, job.base], f"Admin mode: {asked[-1].splitlines()[0][:60]}",
                   "Asked since the version before:\n" + "\n".join(f"- {m}" for m in asked), f"Job {job.id}")


def _commit(job: "ar.Job", work: Path, tree: str, parents: Sequence[str], *words: str) -> str:
    """``tree`` as a commit on ``parents``, leaving out one that another of them has in its history."""
    there = [p for p in dict.fromkeys(parents) if p and _known(work, p)]
    on = [p for p in there if not any(p != q and _has(work, q, p) for q in there)]
    who, co_author = ar.signature(job)
    return ar._git(work, *who, "commit-tree", tree, *(x for p in on for x in ("-p", p)),
                   *(x for w in (*words, co_author) if w for x in ("-m", w))).strip()


def _known(work: Path, commit: str) -> bool:
    return bool(ar._git(work, "rev-parse", "--verify", "--quiet", f"{commit}^{{commit}}", check=False).strip())


def _has(work: Path, commit: str, other: str) -> bool:
    """Whether ``other`` is in the history of ``commit``."""
    return ar._git(work, "rev-list", "--max-count=1", other, f"^{commit}").strip() == ""


def _tree(work: Path, commit: str) -> str:
    return ar._git(work, "rev-parse", f"{commit}^{{tree}}").strip()


_REFS = ("refs/pull-request/its-branch", "refs/pull-request/into")


def fetch(job: "ar.Job", work: Path) -> None:
    """Bring the pull request's branch and the branch it goes into to a clone, as GitHub has them now: what a
    run clones can be a copy that is behind. Without an answer the clone stays as it is."""
    try:
        ar._git(work, "fetch", "--quiet", "--no-tags", remote(), *(
            f"+refs/heads/{branch}:{ref}" for branch, ref in zip((job.branch, job.into or ar.base_branch()), _REFS)),
            env=_auth_env(_reading_token(job.owner)))
    except ar.AdminRunError as exc:
        logger.warning("admin run %s: its pull request could not be fetched: %s", job.id, exc)


def _met(work: Path) -> Tuple[str, str]:
    """What ``fetch`` brought, "" for each when it brought nothing."""
    return tuple(ar._git(work, "rev-parse", "--verify", "--quiet", ref, check=False).strip() for ref in _REFS)


# --- going on with it ---------------------------------------------------------------------------

def join(job: "ar.Job", work: Path) -> List[str]:
    """Take into the change what its pull request met since: what others pushed to its branch, and the branch it
    goes into where the two conflict. ``work`` is a clone with the change so far, uncommitted, and is left so.
    The engine is told, and the files the change now has are the answer: none when nothing was taken in."""
    head, tip = _met(work)
    if not head:                                      # an update looks again, and refuses what this did not see
        ar._note(job, "github", "GitHub could not be asked what is on the pull request now. It goes on without that.")
        return []
    into, (who, _) = job.into or ar.base_branch(), ar.signature(job)
    ar._git(work, "add", "-A")
    ar._git(work, "reset", "--quiet", "--hard", _commit(
        job, work, ar._git(work, "write-tree").strip(), [str(job.pull.get("head") or ""), job.base], "The change so far"))
    taken, clash = False, []
    for ref in (head, tip):
        if _has(work, "HEAD", ref):
            continue
        met = _merge(work, who, ref)
        if ref == tip and not met and not taken:      # GitHub merges it as it is, so nothing has to be done
            ar._git(work, "merge", "--abort")
            continue
        if met:
            # An entry in the record of changes goes at its end, so two changes always meet there. Both stay.
            ar._git(work, "merge", "--abort")
            (work / ".git" / "info").mkdir(exist_ok=True)
            (work / ".git" / "info" / "attributes").write_text(f"{admin_gate.ARCH_DOC} merge=union\n", encoding="utf-8")
            met = _merge(work, who, ref)
        ar._git(work, "add", "-A")
        ar._git(work, *who, "commit", "--quiet", "--no-verify", "-m", "What the change met")
        taken, clash = True, [*clash, *(p for p in met if p not in clash)]
    if not taken:
        ar._git(work, "reset", "--quiet", job.base)
        return []
    others = head != job.pull.get("head")
    job.base, job.head = tip, ar._git(work, "rev-parse", "HEAD").strip()
    job.pull = {**job.pull, "head": head, "tree": _tree(work, head)}
    ar._keep_change(job, work)
    if not job.diff:
        raise ar.AdminRunError(f"all of this change is in {into} already")
    said = ["Others pushed to the pull request's branch since you last worked on this. The clone has what they "
            "wrote: keep it."] if others else []
    if clash:
        said.append(f"`{into}` has moved on, or others changed the same lines, and the two versions meet in: "
                    + ", ".join(clash) + ". There, the lines from `<<<<<<<` to `=======` are the change's own, and "
                    "those from there to `>>>>>>>` are the other version's. Make both work together, and leave "
                    "none of these marks.")
    elif not others:
        said.append(f"The change was brought up to date with `{into}`.")
    job.ask = "\n\n".join([*said, *([job.ask] if job.ask else [])])
    ar._save(job)
    ar._note(job, "joined", ("It took in what others pushed to the pull request. " if others else "")
             + f"It is up to date with {into} now"
             + (f", and has to settle {len(clash)} file{'' if len(clash) == 1 else 's'} that both changed." if clash else "."))
    ar._git(work, "reset", "--quiet", job.base)
    return [p for p in ar._git(work, "diff", "--name-only", "-z", job.base, job.head).split("\0") if p]


def _merge(work: Path, who: List[str], ref: str) -> List[str]:
    """Merge ``ref`` and stop before the commit; the files in which the two versions meet."""
    ar._git(work, *who, "merge", "--no-commit", "--no-ff", "--quiet", ref, check=False)
    if not _known(work, "MERGE_HEAD"):
        raise ar.AdminRunError("the change could not be brought together with what is on GitHub now")
    return [p for p in ar._git(work, "diff", "--name-only", "--diff-filter=U", "-z").split("\0") if p]


# --- what GitHub says of it ---------------------------------------------------------------------

_SEEN: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_SEEN_LOCK = threading.Lock()
_ENDED_WELL = {"success": "passed", "neutral": "passed", "skipped": "skipped", "cancelled": "skipped", "stale": "skipped"}


def look(job_id: str, owner: str) -> Optional[Dict[str, Any]]:
    """The pull request of a change of ``owner``'s, as GitHub has it now or had it half a minute ago; None when
    there is no such change. Raises ``AdminRunConflict`` for a change that has none, and ``AdminRunError``
    when GitHub does not answer."""
    record = ar.get(job_id, owner)
    if record is None:
        return None
    job = ar._load(job_id, owner)
    if not job.pr_url:
        raise ar.AdminRunConflict("this change has no pull request yet")
    with _SEEN_LOCK:
        at, seen = _SEEN.get(job_id, (0.0, {}))
    if seen and time.monotonic() - at < FRESH_S and seen["of"] == job.pull.get("head"):
        return seen
    try:
        seen = _read(job)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        logger.warning("admin run %s: GitHub was not read: %s", job_id, exc)
        raise ar.AdminRunError("GitHub could not be asked about the pull request now") from exc
    with _SEEN_LOCK:
        _SEEN[job_id] = (time.monotonic(), seen)
    return seen


def _reading_token(owner: str) -> str:
    try:
        return ar._opening_token(owner)
    except ar.AdminRunError:                          # a public repository can be read without one
        return ""


def _read(job: "ar.Job") -> Dict[str, Any]:
    n, token = number(job), _reading_token(job.owner)

    def rows(path: str, key: str = "") -> Optional[List[Dict[str, Any]]]:
        out: List[Dict[str, Any]] = []
        for page in range(1, PAGES + 1):
            said = _ask("get", path, token, params={"per_page": PAGE_ROWS, "page": page})
            if said.status_code >= 300:               # an account that may open pull requests and not read this
                return None
            got = said.json()[key] if key else said.json()
            out.extend(got)
            if len(got) < PAGE_ROWS:
                break
        return out

    said = _ask("get", f"pulls/{n}", token)
    if said.status_code >= 300:
        raise ValueError(f"HTTP {said.status_code}")
    pull = said.json()
    state = "merged" if pull.get("merged") else "closed" if pull["state"] == "closed" else \
        "draft" if pull.get("draft") else "open"
    out: Dict[str, Any] = {
        "of": job.pull.get("head"), "number": n, "url": job.pr_url, "state": state, "into": pull["base"]["ref"],
        "conflicts": state in ("draft", "open") and pull.get("mergeable") is False,
        # GitHub can name the commit before for a moment after a push.
        "pushed": state in ("draft", "open") and pull["head"]["sha"] != job.pull.get("head")
        and time.time() - float(job.pull.get("at") or 0) > SETTLES_S}
    runs, reviews, lines, talk = admin_gate.at_once(
        partial(rows, f"commits/{pull['head']['sha']}/check-runs", "check_runs"),
        *(partial(rows, path) for path in (f"pulls/{n}/reviews", f"pulls/{n}/comments", f"issues/{n}/comments")))
    out["checks"] = None if runs is None else [
        {"id": r["id"], "name": str(r["name"]), "url": str(r.get("html_url") or ""),
         "state": "running" if r["status"] != "completed" else _ENDED_WELL.get(str(r.get("conclusion")), "failed")}
        for r in runs]
    # A review is worth a line for what it says or decides; one its author has not sent yet is nobody's to read.
    found = [*(r for r in reviews or [] if r.get("state") != "PENDING" and (r.get("body") or r.get("state") in _VERDICTS)),
             *(lines or []), *(talk or [])]
    author = (pull.get("user") or {}).get("login")
    out["said"] = None if reviews is lines is talk is None else sorted(
        (_said(row, job, author) for row in found), key=lambda s: s["at"])
    return out


_VERDICTS = {"APPROVED": "approves it", "CHANGES_REQUESTED": "asks for changes"}


def _said(row: Dict[str, Any], job: "ar.Job", author: Any) -> Dict[str, Any]:
    at = datetime.fromisoformat(str(row.get("submitted_at") or row["created_at"]).replace("Z", "+00:00")).timestamp()
    line = row.get("line") or row.get("original_line")
    who = (row.get("user") or {}).get("login")
    return {"url": str(row.get("html_url") or ""), "who": str(who or "somebody"), "at": at,
            "text": _words(str(row.get("body") or "")), "verdict": _VERDICTS.get(str(row.get("state")), ""),
            "where": f"{row['path']}{f':{line}' if line else ''}" if row.get("path") else "",
            # By somebody else, and of the version that is there now.
            "new": at > float(job.pull.get("at") or 0) and (not who or who != author)}


def _words(text: str) -> str:
    """A comment as words: no picture that reading it would load, and none of GitHub's own tags."""
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    text = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"</?[A-Za-z][^<>]*>", "", text).strip()
    return text if len(text) <= COMMENT_CHARS else text[:COMMENT_CHARS] + "\n[the rest is on GitHub]"


def printed(job_id: str, owner: str, check: int) -> Optional[str]:
    """What a check on the pull request printed of its failure, for the admin to hand to the engine. None when
    there is no such change or check."""
    if check not in [c["id"] for c in (look(job_id, owner) or {}).get("checks") or []]:
        return None
    token = _reading_token(owner)
    try:
        said = _ask("get", f"actions/jobs/{check}/logs", token)
        if said.status_code < 300:
            return _failure(said.content.decode("utf-8", "replace"))
        found = _ask("get", f"check-runs/{check}", token).json().get("output") or {}     # not GitHub's own runner
    except (OSError, ValueError) as exc:
        raise ar.AdminRunError("GitHub could not be asked what the check printed") from exc
    return _words("\n\n".join(str(found[k]) for k in ("title", "summary", "text") if found.get(k)))


#: What pytest prints besides its failures, which is most of what a run of the tests prints.
_ASIDE = re.compile(r"(?ms)^=+ warnings summary =+$.*?(?=^=+ short test summary)|^SKIPPED \[[^\n]*\n")


def _failure(log: str) -> str:
    """The step that failed, out of a job's log: what it ran, what it printed of its failure, and how it ended."""
    text = re.sub(r"(?m)^\d{4}-\d\d-\d\dT[\d:.]+Z ?|\x1b\[[0-9;]*m", "", log)
    step, mark, after = text.rpartition("##[error]")
    ran, begun, out = (step if mark else after).rpartition("##[group]")[2].partition("##[endgroup]\n")
    ran, out = (ran.partition("\n")[0], out) if begun else ("", ran)
    out = _ASIDE.sub("", out)
    tests = re.search(r"(?m)^=+ (?:FAILURES|ERRORS) =+$", out)
    if tests:
        out = out[tests.start():]
        if len(out) > COMMENT_CHARS:
            out = f"{out[:COMMENT_CHARS * 2 // 3]}\n[…]\n{out[-COMMENT_CHARS // 3:]}"
    return "\n".join([ran, out[-COMMENT_CHARS - 5:].strip(), after.partition("\n")[0] if mark else ""]).strip()


def last_seen(job: "ar.Job") -> Dict[str, Any]:
    """What ``look`` answers, or nothing when GitHub does not say: the work goes on without it."""
    try:
        return look(job.id, job.owner) or {}
    except ar.AdminRunError:
        return {}
