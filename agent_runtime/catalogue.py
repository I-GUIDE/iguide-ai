"""The shared catalogue: what users see of each other's work (architecture stage 367).

``user_skills`` keeps skills, tools and subagents, and ``user_examples`` keeps workflows: who owns each
one, and what every version of it holds. What everyone else sees of them is decided here, by one rule
for all four:

**Everyone sees the version a moderator approved.** An owner asks for their item to be listed. The host's
checks have to pass, and then a moderator approves that version, or sends it back with a reason the owner
reads. A newer version reaches nobody until its owner asks for it too, and the approved one stays listed
meanwhile. Two requests need no wait: for a version that was approved before, and for a moderator's own
item.

Moderators work from one queue, of what waits for an answer and what people reported. Taking an item down
removes it from everyone but its owner, and a version that was taken down does not come back with the one
that replaces it. The owner is told of each decision in a notice, in the moderator's words and never in a
reporter's: nobody is shown who reported something.

What this keeps on an item's record: ``public`` and ``listed_version``, ``asked`` (the version that waits),
``sent_back`` (with the reason), ``approved`` (versions) and ``taken_down``. Beside the records, in
``<AGENT_FILE_STORAGE_ROOT>/skills/``::

    reports/<item id>.json        why people reported it, each with a digest of who did
    notices/<user digest>.json    what a user was told of their own items

The two stores answer to the same names for this module: ``_locked``, ``_read_def``, ``_write_def``,
``_all_defs``, ``_owned``, ``_is_owner``, ``_reached_by_link``, ``get``, ``view``, ``_at`` (a record as one of its
versions is), ``_contents`` (that version's files), ``_check_listable``, ``_prune_versions`` and
``LISTED_WITHOUT_SHARING``.
"""
from __future__ import annotations

import difflib
import filecmp
import hashlib
import json
import logging
import os
import secrets
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Mapping, Optional, Tuple, Union

try:  # POSIX only; on Windows the in-process lock is all there is
    import fcntl
except ImportError:  # pragma: no cover - not exercised on the deployment
    fcntl = None  # type: ignore[assignment]

from agent_runtime import access
from agent_runtime.file_store import storage_root

logger = logging.getLogger(__name__)


# --- refusals --------------------------------------------------------------------------------

class StoreError(Exception):
    """A refusal by either store, with the HTTP status that answers it."""
    status = 400


class Invalid(StoreError):
    def __init__(self, message: str, issues: Optional[List[Dict[str, str]]] = None) -> None:
        super().__init__(message)
        self.issues = list(issues or [])


class NotFound(StoreError):
    """Also for what the caller may not see: another answer would say that it exists."""
    status = 404


class SignInRequired(StoreError):
    status = 403


class NotOpen(StoreError):
    """Signed in, without the right this takes (``access``, stage 365)."""
    status = 403


class Conflict(StoreError):
    status = 409


class LimitReached(StoreError):
    status = 413


class Busy(StoreError):
    status = 503


# --- files both stores keep --------------------------------------------------------------------

def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def digest(user_id: str) -> str:
    return hashlib.sha256(str(user_id).encode("utf-8")).hexdigest()[:32]


def write_json(path: Path, value: Any) -> None:
    """Atomic: a reader sees the old file or the new one, never half of one."""
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=True, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return default


class OneWriter:
    """One writer at a time: threads by a lock, gunicorn workers by flock on the file *path* names. A
    thread that is writing may enter again."""

    def __init__(self, path: Callable[[], Path]) -> None:
        self._path, self._thread, self._inside = path, threading.RLock(), False

    @contextmanager
    def __call__(self) -> Iterator[None]:
        with self._thread:
            if self._inside or fcntl is None:
                yield
                return
            with open(self._path(), "a+") as handle:
                fcntl.flock(handle, fcntl.LOCK_EX)
                self._inside = True
                try:
                    yield
                finally:
                    self._inside = False
                    fcntl.flock(handle, fcntl.LOCK_UN)


# --- the format of a package --------------------------------------------------------------------

#: The format that this release writes and reads: of a tool's plugin.json (``format``), a subagent's AGENT.md
#: (``format``), a skill's SKILL.md (``iguide-format`` under ``metadata``, since the Agent Skills format takes
#: no other field) and a workflow's definition (``format``). Raise it when an older release would misread
#: what a newer one writes, and keep reading the ones before.
FORMAT = 1


def format_problem(value: Any) -> str:
    """Why this release cannot read a package of format *value*, or nothing. One that names none is of the
    first format."""
    if value is None or value == "":
        return ""
    number = str(value).strip()
    if not number.isdigit() or int(number) < 1:
        return f"format {value!r} is not a format number; this agent writes format {FORMAT}"
    if int(number) > FORMAT:
        return (f"this was made for a newer agent: it is of format {number}, and this one reads "
                f"formats up to {FORMAT}")
    return ""


# --- what others see of an item ------------------------------------------------------------------

KIND_WORDS = {"skill": "skill", "plugin": "tool", "agent": "subagent", "workflow": "workflow"}


def is_moderator(user: Any) -> bool:
    return access.may(user, "moderate")


def listed_version(record: Mapping[str, Any]) -> Optional[str]:
    """The version everyone sees, or None while the item is not listed. A record listed before stage 367
    does not say, and it is the one it had then: an edit writes it down."""
    return (record.get("listed_version") or record.get("version")) if record.get("public") else None


def approved(record: Mapping[str, Any], version: Any) -> bool:
    """Whether a moderator approved *version*: before stage 367, by verifying it or reviewing its view."""
    return bool(version) and str(version) in (*(record.get("approved") or ()), record.get("verified_version"),
                                              *(record.get("view_reviewed") or ()))


def waiting(record: Mapping[str, Any]) -> Optional[str]:
    """The version that waits for a moderator: the one its owner asked to have listed, or a listed one that
    nobody approved, from before that was the rule."""
    listed = listed_version(record)
    return (record.get("asked") or {}).get("version") or (None if approved(record, listed) else listed)


def version_to_review(record: Mapping[str, Any]) -> str:
    """The version a moderator reads: the one that waits, else the listed one, else the latest."""
    return waiting(record) or listed_version(record) or record["version"]


def moderator_may_read(record: Mapping[str, Any], user: Any, version: Any = None) -> bool:
    """Whether *user* may read this item because moderators have to: it waits, it was reported, or it was
    taken down. With a *version*, whether that one is what they have to read, or to compare it with."""
    if not is_moderator(user) or not (waiting(record) or record.get("taken_down") or _open_reports(record["id"])):
        return False
    return version is None or version in (version_to_review(record), listed_version(record))


def shown(record: Dict[str, Any], user: Any, version: Any = None, *, installed: Any = None) -> Dict[str, Any]:
    """The record as the version *user* is shown: the latest for its owner and for whoever has its link, and
    the listed one for everyone else. Or as *version*, where they may read that one: any of their own, the
    one they *installed*, and for a moderator the one to decide about."""
    store = _store(record["id"])
    mine = store._is_owner(record, user)
    if mine or store._reached_by_link(record, user):
        seen = record["version"]
    else:
        seen = listed_version(record) or (version_to_review(record) if is_moderator(user) else record["version"])
    version = str(version or seen)
    if version not in (seen, installed) and not mine and not moderator_may_read(record, user, version):
        raise NotFound("unknown version")
    return store._at(record, version)


def standing(record: Mapping[str, Any]) -> Dict[str, Any]:
    """What an owner is told about their item's listing. ``current`` is whether that is about the version
    they have now, or an earlier one."""
    version, listed = record.get("version"), listed_version(record)
    out: Dict[str, Any] = {"listed": bool(listed), "current": listed == version}
    for key, name in (("asked", "asked"), ("sent_back", "sentBack")):
        if record.get(key):
            out[name] = {"at": record[key].get("at"), "current": record[key].get("version") == version}
    if record.get("sent_back"):
        out["sentBack"]["reason"] = record["sent_back"].get("reason") or ""
    return out


def view(record: Dict[str, Any], user: Any, *, full: bool = False) -> Dict[str, Any]:
    """An item as its store shows it to *user*."""
    return _store(record["id"]).view(record, user, full=full)


# --- the owner's side ----------------------------------------------------------------------------

#: How many approved versions of an item are remembered.
APPROVED_KEPT = 20


def _stores() -> Tuple[Any, Any]:
    from agent_runtime import user_examples, user_skills

    return user_skills, user_examples


def _store(item_id: Any) -> Any:
    skills, workflows = _stores()
    return workflows if str(item_id or "").startswith("ex_") else skills


def _require_user(user: Any) -> str:
    uid = getattr(user, "id", None)
    if not uid:
        raise SignInRequired("sign in to list, report or review what people share")
    return str(uid)


def _list(record: Dict[str, Any], version: str) -> None:
    before = [v for v in record.get("approved") or [] if v != version]
    record.update(public=True, listed_version=version, approved=[*before, version][-APPROVED_KEPT:])
    record.pop("asked", None)
    record.pop("sent_back", None)


def _unlist(record: Dict[str, Any]) -> None:
    record["public"] = False
    record.pop("listed_version", None)


def ask(user: Any, item_id: str) -> Dict[str, Any]:
    """The owner asks to have their item listed, as it is now. It waits for a moderator, unless one approved
    this version before or its owner is one."""
    _require_user(user)
    store = _store(item_id)
    # With sharing off, a tool reaches nobody but its owner, listed or not. A workflow that is listed is
    # there for everyone, so that a release can bring workflows its moderators wrote.
    if not access.may(user, "share") and not (store.LISTED_WITHOUT_SHARING and is_moderator(user)):
        raise NotOpen(access.refusal("share"))
    with store._locked():
        record = store._owned(item_id, user)
        version = record["version"]
        if record.get("taken_down"):
            raise Invalid("a moderator took this down, so it cannot be listed until one restores it")
        store._check_listable(record)
        if is_moderator(user) or approved(record, version):
            _list(record, version)
        elif version != listed_version(record):
            # Its place in the queue is kept when the owner changes something while it waits, and so is what a
            # moderator asked for the last time, for the one who reads it now.
            before = record.get("asked") or {}
            asked_for = (record.pop("sent_back", None) or {}).get("reason") or before.get("after")
            record["asked"] = {"version": version, "at": before.get("at") or now(),
                               **({"after": asked_for} if asked_for else {})}
        store._write_def(record)
        store._prune_versions(record)
    return record


def withdraw(user: Any, item_id: str) -> Dict[str, Any]:
    """The owner takes back what they asked for, or takes the item off the list when nothing waits."""
    store = _store(item_id)
    with store._locked():
        record = store._owned(item_id, user)
        if record.pop("asked", None) is None:
            _unlist(record)
        store._write_def(record)
        store._prune_versions(record)
    return record


# --- the moderators' side --------------------------------------------------------------------------

ACTIONS = ("approve", "send_back", "dismiss", "take_down", "restore")


def _require_moderator(user: Any) -> str:
    uid = _require_user(user)
    if not is_moderator(user):
        raise NotFound("unknown item")
    return uid


def _row(record: Mapping[str, Any]) -> Dict[str, Any]:
    """An item as the queue shows it. ``wants`` is what approving it would do: ``listing``, ``update`` (another
    version is listed), ``review`` (it is listed already, from before approval was the rule), or nothing."""
    asked, listed = record.get("asked") or {}, listed_version(record)
    reports = [{"reason": e.get("reason") or "", "at": e.get("at") or ""} for e in _open_reports(record["id"])]
    return {"id": record["id"], "kind": record.get("kind") or "skill",
            "author": record.get("author") or f"u-{digest(record.get('owner_id') or '')[:6]}",
            "version": version_to_review(record),
            "wants": ("update" if listed else "listing") if asked else "review" if waiting(record) else "",
            "since": min([r["at"] for r in reports] or [asked.get("at") or record.get("updated_at") or ""]),
            "sentBack": (record.get("sent_back") or {}).get("reason") or asked.get("after") or "",
            "reports": sorted(reports, key=lambda r: r["at"]), "takenDown": bool(record.get("taken_down"))}


def _named(store: Any, record: Mapping[str, Any], row: Dict[str, Any]) -> Dict[str, Any]:
    shown = store._at(record, row["version"])
    return {**row, "name": shown.get("name") or shown.get("title") or row["id"],
            "description": shown.get("description") or ""}


def _all_rows() -> Iterator[Tuple[Any, Dict[str, Any], Dict[str, Any]]]:
    for store in _stores():
        # With sharing off nobody but its owner sees a tool, so there is nothing to decide about one.
        if store.LISTED_WITHOUT_SHARING or not access.off("share"):
            for record in store._all_defs():
                yield store, record, _row(record)


def _waits(row: Mapping[str, Any]) -> bool:
    return bool((row["wants"] or row["reports"]) and not row["takenDown"])


def queue(user: Any) -> Dict[str, List[Dict[str, Any]]]:
    """For a moderator: ``items`` that wait, what people reported first and then the longest waiting, and
    those ``takenDown``, which one can restore."""
    _require_moderator(user)
    rows = [_named(store, record, row) for store, record, row in _all_rows() if _waits(row) or row["takenDown"]]
    rows.sort(key=lambda r: (not r["reports"], r["since"]))
    return {"items": [r for r in rows if not r["takenDown"]], "takenDown": [r for r in rows if r["takenDown"]]}


def review(user: Any, item_id: str) -> Dict[str, Any]:
    """For a moderator: one item of the queue in full (``item``, as its store shows it), at the version to
    decide about, and the ``changes`` since the one that is listed."""
    _require_moderator(user)
    store = _store(item_id)
    record = store._read_def(item_id)
    row = _named(store, record, _row(record))
    row["item"] = store.view(store._at(record, row["version"]), user, full=True)
    listed = listed_version(record)
    if listed and listed != row["version"]:
        row["changes"] = changes(store._contents(record, listed), store._contents(record, row["version"]))
    return row


def decide(user: Any, item_id: str, action: str, *, version: Any = "", reason: Any = "") -> Dict[str, Any]:
    """A moderator's answer. ``approve`` lists the version that waits and ``send_back`` returns it to its owner,
    who reads the reason; both name the version the moderator read, and are refused when another one waits
    by now. ``dismiss`` closes the reports and changes nothing else, ``take_down`` removes the item from
    everyone but its owner, and ``restore`` lets its owner ask again."""
    uid = _require_moderator(user)
    if action not in ACTIONS:
        raise Invalid(f"action must be one of {', '.join(ACTIONS)}")
    reason = _sentence(reason, "a reason")
    if action == "send_back" and not reason:
        raise Invalid("say what its owner has to change")
    store = _store(item_id)
    with store._locked():
        record = shown = store._read_def(item_id)
        told = ""
        if action in ("approve", "send_back"):
            if not version or version != waiting(record):
                raise Conflict("this version does not wait for an answer any more; read the item again")
            shown = store._at(record, version)
            if action == "approve":
                store._check_listable(shown)
                _list(record, version)
                told = "listed"
            else:
                if version == listed_version(record):
                    _unlist(record)
                record.pop("asked", None)
                record["sent_back"] = {"version": version, "reason": reason, "at": now()}
                told = "sent_back"
        elif action == "take_down":
            told, about = "" if record.get("taken_down") else "taken_down", version_to_review(record)
            _unlist(record)
            for key in ("asked", "sent_back", "approved", "verified_version", "verified_at", "view_reviewed"):
                record.pop(key, None)
            record["taken_down"] = True
            if reason:       # its owner reads it here once the notice is gone, and after a restore too
                record["sent_back"] = {"version": about, "reason": reason, "at": now()}
        elif action == "restore" and record.get("taken_down"):
            told = "restored"
            record.update(taken_down=False, restored_at=now())
        store._write_def(record)
        store._prune_versions(record)
        reported = _close_reports(item_id, action) if action in ("dismiss", "take_down") else 0
        if told:
            _tell_owner(shown, told, reason, reported=bool(reported))
    logger.info("Review: %s %s, version %s, by u-%s", action, item_id, version or "-", digest(uid)[:6])
    return record


#: What a moderator can read of a change: a file of at most so much text, and so many lines of it.
DIFF_FILE_BYTES, DIFF_FILE_LINES, DIFF_CHARS = 256 * 1024, 2000, 60_000

Content = Union[bytes, Path]


def _same(before: Content, after: Content) -> bool:
    if isinstance(before, Path) and isinstance(after, Path):
        return os.path.samefile(before, after) or filecmp.cmp(before, after, shallow=False)
    return before == after


def _lines(content: Optional[Content]) -> Optional[List[str]]:
    """The lines of a text a person can read, and None for data and for what is too long."""
    if content is None:
        return []
    if (content.stat().st_size if isinstance(content, Path) else len(content)) > DIFF_FILE_BYTES:
        return None
    try:
        text = (content.read_bytes() if isinstance(content, Path) else content).decode("utf-8")
    except UnicodeDecodeError:
        return None
    lines = text.splitlines()
    return lines if "\0" not in text and len(lines) <= DIFF_FILE_LINES else None


def changes(before: Mapping[str, Content], after: Mapping[str, Content]) -> List[Dict[str, Any]]:
    """What differs between two versions: ``{path, change: added|removed|changed, diff}`` for each file.
    ``diff`` is None where the lines cannot be shown: for data, and for what is too long."""
    out, room = [], DIFF_CHARS
    for path in sorted({*before, *after}):
        old, new = before.get(path), after.get(path)
        if old is not None and new is not None and _same(old, new):
            continue
        text, was, is_ = None, _lines(old), _lines(new)
        if was is not None and is_ is not None:
            text = "\n".join(list(difflib.unified_diff(was, is_, lineterm="", n=3))[2:])
            text = text if len(text) <= room else None
            room -= len(text or "")
        out.append({"path": path, "change": "added" if old is None else "removed" if new is None else "changed",
                    "diff": text})
    return out


# --- reports ------------------------------------------------------------------------------------------

REASON_MAX_CHARS = 500


def _folder(name: str) -> Path:
    path = storage_root() / "skills" / name
    path.mkdir(parents=True, exist_ok=True)
    return path


# Its own lock, always taken last: a store that is changing a record writes a notice about it.
_locked = OneWriter(lambda: _folder("notices") / ".lock")


def _sentence(text: Any, what: str) -> str:
    text = " ".join(str(text or "").split())
    if len(text) > REASON_MAX_CHARS:
        raise Invalid(f"{what} is at most {REASON_MAX_CHARS} characters")
    return text


def _entries(path: Path) -> List[Dict[str, Any]]:
    value = read_json(path, [])
    return [e for e in value if isinstance(e, dict)] if isinstance(value, list) else []


def _reports_path(item_id: str) -> Path:
    return _folder("reports") / f"{item_id}.json"


def _open_reports(item_id: str) -> List[Dict[str, Any]]:
    return [e for e in _entries(_reports_path(item_id)) if not e.get("closed_at")]


def reported_by(user: Any, item_id: str) -> bool:
    uid = getattr(user, "id", None)
    return bool(uid) and any(e.get("by") == digest(uid) for e in _open_reports(item_id))


def report(user: Any, item_id: str, reason: Any) -> Dict[str, Any]:
    """Anyone signed in who can see an item, and does not own it, reports it with a reason. One open
    report per user per item: a second replaces the first. The reporter is kept as a digest, only to find
    their own report again."""
    uid = _require_user(user)
    reason = _sentence(reason, "a report")
    if not reason:
        raise Invalid("say why you are reporting it")
    store = _store(item_id)
    record = store.get(user, item_id)
    if store._is_owner(record, user):
        raise Invalid("you cannot report your own; unlist or delete it instead")
    by = digest(uid)
    with _locked():
        entries = [e for e in _entries(_reports_path(item_id)) if e.get("closed_at") or e.get("by") != by]
        write_json(_reports_path(item_id), [*entries, {"by": by, "reason": reason, "at": now(),
                                                       "version": record["version"]}])
    return record


def _close_reports(item_id: str, outcome: str) -> int:
    with _locked():
        entries = _entries(_reports_path(item_id))
        open_ = [e for e in entries if not e.get("closed_at")]
        for e in open_:
            e.update(closed_at=now(), outcome=outcome)
        if open_:
            write_json(_reports_path(item_id), entries)
    return len(open_)


def forget(item_id: str) -> None:
    """The item was deleted, and what was reported about it goes too."""
    _reports_path(item_id).unlink(missing_ok=True)


# --- notices (stage 291) -------------------------------------------------------------------------------
#
# A notice waits in the store until its owner reads it; nothing is sent outside the agent. It carries what the
# moderator wrote and never the reports' reasons, which are the moderators' and can name their writer.

NOTICES_KEPT = 50

_NOTICE_TEXT = {
    "listed": "A moderator approved your {kind} {name}. Everyone sees it now.",
    "sent_back": "A moderator sent back your {kind} {name}.",
    "taken_down": "A moderator took down your {kind} {name}{why}. Only you see it now, and nobody else can use it.",
    "restored": "A moderator restored your {kind} {name}. It is not listed; you can ask for that again.",
}


def _notices_path(user_id: str) -> Path:
    return _folder("notices") / f"{digest(user_id)}.json"


def _tell_owner(record: Mapping[str, Any], what: str, reason: str, *, reported: bool) -> None:
    owner = record.get("owner_id")
    if not owner:
        return
    kind = record.get("kind") or "skill"
    name = str(record.get("name") or record.get("title") or record["id"])
    text = _NOTICE_TEXT[what].format(kind=KIND_WORDS.get(kind, kind), name=name,
                                     why=" after reports from other users" if reported else "")
    notice = {"id": f"nt_{secrets.token_hex(6)}", "at": now(), "kind": what, "text": text, "reason": reason,
              "item": {"id": record["id"], "name": name, "kind": kind}}
    with _locked():
        write_json(_notices_path(owner), [*_entries(_notices_path(owner)), notice][-NOTICES_KEPT:])


def notices(user: Any) -> Dict[str, Any]:
    """The caller's unread notices, newest first, and for a moderator how many items wait for one."""
    uid = getattr(user, "id", None)
    if not uid:
        return {"notices": [], "unread": 0}
    # One from before stage 367 names its item `skill`, and has no reason beside its text.
    unread = [{"reason": "", "item": n.get("skill"), **n} for n in reversed(_entries(_notices_path(uid)))
              if not n.get("read_at")]
    out: Dict[str, Any] = {"notices": unread, "unread": len(unread)}
    if is_moderator(user):
        out["toReview"] = sum(1 for _, _, row in _all_rows() if _waits(row))
    return out


def mark_notices_read(user: Any, ids: Optional[List[str]] = None) -> int:
    """Mark the caller's own notices read: those named, or all. Returns how many changed."""
    uid = getattr(user, "id", None)
    if not uid:
        return 0
    with _locked():
        entries = _entries(_notices_path(uid))
        read = [n for n in entries if not n.get("read_at") and (ids is None or n.get("id") in ids)]
        for n in read:
            n["read_at"] = now()
        if read:
            write_json(_notices_path(uid), entries)
    return len(read)


__all__ = ["ACTIONS", "Conflict", "FORMAT", "Invalid", "KIND_WORDS", "LimitReached", "NotFound", "NotOpen",
           "SignInRequired", "StoreError", "approved", "ask", "changes", "decide", "format_problem",
           "is_moderator", "listed_version", "mark_notices_read", "notices", "queue", "report", "reported_by",
           "review", "shown", "standing", "view", "waiting", "withdraw"]
