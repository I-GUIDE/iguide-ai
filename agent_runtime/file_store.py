from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import sys
import threading
import time
from contextvars import ContextVar
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from uuid import uuid4

from werkzeug.datastructures import FileStorage
from werkzeug.utils import secure_filename

DEFAULT_STORAGE_DIR = "agent_chat_files"


def _repo_root() -> Path:
    return Path(__file__).resolve().parent.parent


def _resolve_configured_root(value: str) -> Path:
    configured = Path(value).expanduser()
    if configured.is_absolute():
        return configured.resolve()
    return (_repo_root() / configured).resolve()


def storage_root() -> Path:
    configured = os.getenv("AGENT_FILE_STORAGE_ROOT")
    if configured:
        root = _resolve_configured_root(configured)
        root.mkdir(parents=True, exist_ok=True)
        return root

    candidates = [(_repo_root() / DEFAULT_STORAGE_DIR).resolve()]

    last_error: Optional[Exception] = None
    for root in candidates:
        try:
            root.mkdir(parents=True, exist_ok=True)
            return root
        except OSError as exc:
            last_error = exc

    if last_error is not None:
        raise last_error

    raise RuntimeError("Unable to determine agent file storage root.")


def _uploads_dir() -> Path:
    path = storage_root() / "uploads"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _outputs_dir() -> Path:
    path = storage_root() / "outputs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _metadata_dir() -> Path:
    path = storage_root() / "metadata"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _metadata_path(file_id: str) -> Path:
    return _metadata_dir() / f"{file_id}.json"


def _build_download_url(file_id: str) -> str:
    return f"/agent/files/{file_id}/download"


def _public_base_url() -> str:
    """Optional absolute origin for download URLs (e.g. ``http://149.165.147.219:3500``).

    Unset (default): ``download_url`` stays HOST-RELATIVE and clients resolve it against the
    origin they call — robust across port mappings and proxies. Set ``AGENT_PUBLIC_BASE_URL``
    when clients can't do that resolution and need ready-to-use absolute URLs.
    """
    # Local mode ignores it. The main checkout's .env sets it to the PRODUCTION agent, so a laptop
    # inheriting it hands out links to agent.i-guide.io for files that exist only on the laptop —
    # each one a 404 ("unknown file_id") that reads like a lost file rather than a wrong host.
    try:
        from agent_runtime import deployment_mode
        if deployment_mode.is_local():
            return ""
    except ValueError:
        pass  # an invalid AGENT_MODE is reported where it is read; it does not decide URLs
    base = (os.getenv("AGENT_PUBLIC_BASE_URL") or "").strip().rstrip("/")
    return base if base.lower().startswith(("http://", "https://")) else ""


def _with_public_url(record: Dict[str, Any]) -> Dict[str, Any]:
    """Absolutize the record's download_url for EMISSION only. Persisted metadata always keeps
    the host-relative path, so records stay valid if the public base URL changes later."""
    base = _public_base_url()
    url = record.get("download_url")
    if base and isinstance(url, str) and url.startswith("/"):
        record = dict(record)
        record["download_url"] = f"{base}{url}"
    return record


# ---------------------------------------------------------------------------
# Retention / TTL sweep
# ---------------------------------------------------------------------------
# The store has no other GC: uploads + generated outputs accumulate forever. An OPT-IN TTL
# sweep deletes data files (and their metadata) older than AGENT_FILE_RETENTION_DAYS. It is
# DISABLED by default (unset / <= 0) so existing deployments keep their current behavior until
# an operator opts in — deleting user files is irreversible. Age is measured from each file's
# last-modified time. The sweep runs opportunistically (throttled) when files are created, so
# no background scheduler is needed; it can also be invoked directly (cron / CLI).

logger = logging.getLogger(__name__)

_SECONDS_PER_DAY = 86400.0
_DEFAULT_SWEEP_INTERVAL_SECONDS = 3600.0
_LAST_SWEEP = {"t": 0.0}
_SWEEP_LOCK = threading.Lock()


def _retention_seconds() -> Optional[float]:
    """TTL in seconds from AGENT_FILE_RETENTION_DAYS, or None when retention is disabled
    (unset, non-numeric, or <= 0). None => keep files forever (the default)."""
    raw = os.getenv("AGENT_FILE_RETENTION_DAYS")
    if raw is None:
        return None
    try:
        days = float(raw)
    except (TypeError, ValueError):
        return None
    return days * _SECONDS_PER_DAY if days > 0 else None


def _sweep_interval_seconds() -> float:
    try:
        return max(60.0, float(os.getenv("AGENT_FILE_SWEEP_INTERVAL_SECONDS",
                                         str(_DEFAULT_SWEEP_INTERVAL_SECONDS))))
    except (TypeError, ValueError):
        return _DEFAULT_SWEEP_INTERVAL_SECONDS


def sweep_expired_files(max_age_days: Optional[float] = None, *, now: Optional[float] = None) -> Dict[str, int]:
    """Delete stored files (uploads + outputs) and their metadata older than the TTL.

    Age is each file's mtime. Deleting an expired data file also removes its ``metadata/<id>.json``
    sidecar; an expired metadata json whose data file is already gone is removed too (a present,
    non-expired data file is never orphaned). TTL comes from *max_age_days* else
    AGENT_FILE_RETENTION_DAYS; <= 0 / unset disables the sweep (no-op). Never raises — a sweep
    must not break an upload or a request. Returns counts: {scanned, deleted, freed_bytes, errors}.
    """
    ttl = (max_age_days * _SECONDS_PER_DAY) if (max_age_days and max_age_days > 0) else _retention_seconds()
    result = {"scanned": 0, "deleted": 0, "freed_bytes": 0, "errors": 0}
    if not ttl:
        return result
    cutoff = (time.time() if now is None else now) - ttl
    try:
        root = storage_root()
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning("File sweep skipped: storage root unavailable (%s)", exc)
        return result

    def _expired(p: Path) -> bool:
        try:
            return p.stat().st_mtime < cutoff
        except OSError:
            return False

    # 1) expired DATA files (+ their metadata sidecar)
    for sub in ("uploads", "outputs"):
        d = root / sub
        if not d.is_dir():
            continue
        for p in d.iterdir():
            if not p.is_file():
                continue
            result["scanned"] += 1
            if not _expired(p):
                continue
            try:
                size = p.stat().st_size
                p.unlink()
                result["deleted"] += 1
                result["freed_bytes"] += size
            except OSError:
                result["errors"] += 1
                continue
            file_id = p.name.split("__", 1)[0]
            meta = root / "metadata" / f"{file_id}.json"
            try:
                if meta.is_file():
                    result["freed_bytes"] += meta.stat().st_size
                    meta.unlink()
                    result["deleted"] += 1
            except OSError:
                pass

    # 2) expired ORPHAN metadata (its data file is already gone) — never orphan a present file
    meta_dir = root / "metadata"
    if meta_dir.is_dir():
        for mp in meta_dir.glob("*.json"):
            if not _expired(mp):
                continue
            file_id = mp.stem
            data_present = any(
                next((root / sub).glob(f"{file_id}__*"), None) is not None
                for sub in ("uploads", "outputs")
            )
            if data_present:
                continue
            try:
                mp.unlink()
                result["deleted"] += 1
            except OSError:
                result["errors"] += 1

    if result["deleted"]:
        logger.info("File sweep removed %d item(s), freed %d bytes from %s",
                    result["deleted"], result["freed_bytes"], root)
    return result


def maybe_sweep_expired_files() -> None:
    """Opportunistic, throttled sweep — at most once per AGENT_FILE_SWEEP_INTERVAL_SECONDS per
    process. Called from the file-creation paths so retention is enforced without a scheduler.
    No-op when retention is disabled. Never raises."""
    if _retention_seconds() is None:
        return
    nowt = time.time()
    with _SWEEP_LOCK:
        if nowt - _LAST_SWEEP["t"] < _sweep_interval_seconds():
            return
        _LAST_SWEEP["t"] = nowt
    try:
        sweep_expired_files()
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning("Opportunistic file sweep failed: %s", exc)


# An id names its record's file, metadata/<id>.json. Every id the store has minted is "file_" and
# twelve hex digits (save_uploaded_file, create_output_file*, the MCP server's plots), and test
# fixtures use shorter ones such as "file_demo". So a single token of these characters is looked
# up as an id, and nothing else is: a path or a filename is never read as one.
_FILE_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
#: An id as this store mints one, inside a longer text. Bounded on both sides, so that a longer name which
#: merely contains one is not read as one.
MINTED_ID = re.compile(r"(?<![A-Za-z0-9_])file_[0-9a-f]{12}(?![A-Za-z0-9_])")


def get_file_record(file_id: str) -> Optional[Dict[str, Any]]:
    """The record for ``file_id``, or None when there is none THIS caller may read.

    Every lookup by id comes through here: require_file_record, resolve_file_id and
    resolve_file_ref, and through them the file, code, geo, QGIS, terrain and rs-embed tools and
    the download endpoint. So the owner check is made here, once. Before, only the download
    endpoint made it, and every tool read another user's file by its id.

    The check is find_files' (``may_read``, the unowned legacy pool allowed), and the conversation
    is not part of it. A name can mean several files, and the conversation tells them apart. An
    id means one file, and its download link already works in every one of its owner's
    conversations. Another user's record is None, exactly like an id that was never minted.
    """
    text = str(file_id or "").strip()
    if not _FILE_ID.fullmatch(text):
        return None
    meta_path = _metadata_path(text)
    if not meta_path.exists():
        return None
    record = json.loads(meta_path.read_text(encoding="utf-8"))
    if not isinstance(record, dict) or not may_read(record, allow_unowned=True):
        return None
    return _with_public_url(record)


def require_file_record(file_id: str) -> Dict[str, Any]:
    record = get_file_record(file_id)
    if not record:
        raise ValueError(f"unknown file_id: {file_id}")
    return record


def resolve_file_id(file_id: str) -> Path:
    record = require_file_record(file_id)
    path = _record_path(record)
    if not path.exists():
        raise ValueError(
            f"file for file_id does not exist: {file_id}; "
            f"expected under storage root: {storage_root()}"
        )
    return path


# Which conversation is writing. A ContextVar because the store is called from deep inside tool
# code that has no idea what a session is — the same shape the streaming trace state uses, set
# once per request at the edge. JWT will replace WHERE this value comes from, not what it does.
_SESSION: ContextVar[Optional[str]] = ContextVar("agent_file_store_session", default=None)
# Sentinel: `session=None` means "search every conversation", which is different from
# "the caller did not say", and a default of None could not tell them apart.
_UNSET = object()


def set_session(session_id: Optional[str]) -> Any:
    """Bind the conversation for this request. Returns a token for ContextVar.reset."""
    return _SESSION.set(str(session_id).strip() or None if session_id else None)


def reset_session(token: Any) -> None:
    try:
        _SESSION.reset(token)
    except Exception:  # noqa: BLE001 - a stale token must not break a response
        pass


def current_session() -> Optional[str]:
    return _SESSION.get()


# ---------------------------------------------------------------------------
# WHOSE file this is (token mode), as distinct from WHICH CONVERSATION wrote it
# ---------------------------------------------------------------------------
# Two independent axes, and conflating them loses one of them: a user has many conversations,
# and in dev/demo there is no user at all. `session` keeps answering "which conversation", and
# `owner_id` answers "whose". Outside token mode `owner_id` is None on every new record and
# nothing changes — scoping stays exactly the per-conversation behaviour it is today.
#
# The value comes from the identity ContextVar rather than a second one of our own, so there is
# one place a caller is established and one place it can be wrong.


def current_owner() -> Optional[str]:
    """The signed-in user's id, or None when this deployment does not identify anyone."""
    try:
        from agent_runtime import identity
    except Exception:  # noqa: BLE001 - identity is optional; the store predates it
        return None
    return identity.current_user_id()


def record_owner(record: Dict[str, Any]) -> Optional[str]:
    value = (record or {}).get("owner_id")
    return str(value).strip() or None if value else None


def may_read(record: Dict[str, Any], *, allow_unowned: bool = True) -> bool:
    """Whether the CURRENT caller may read this record.

    With no caller — dev, demo, or a service request — this is always True and the store behaves
    exactly as it did before ownership existed.

    ``allow_unowned`` decides the one genuinely awkward case: 1,325 records predate ownership
    and cannot be attributed to anyone. Treating them as readable keeps every existing reuse
    working; treating them as denied is the safe reading for a browser download. The two callers
    want different answers, so neither is hardcoded here.
    """
    caller = current_owner()
    if not caller:
        return True
    owner = record_owner(record)
    if owner is None:
        return allow_unowned
    return owner == caller


def may_replace(record: Dict[str, Any]) -> bool:
    """Whether the CURRENT caller may write over this record's file in place: an output THIS
    conversation wrote for THIS caller.

    ``overwrite=True`` (Stage 22) and a write by path follow this one rule. A replacement changes
    what every earlier link to the file serves, and those links are in the conversation that made
    it. An upload is the user's original and is never replaced. The unowned legacy pool is read by
    every conversation, so none may replace it, and with no conversation bound nothing qualifies.
    The owner must match exactly, so a borrowed conversation id does not reach another user's
    file. In dev and demo nobody is identified and the owner is None on both sides.
    """
    session = current_session()
    return (bool(session) and (record or {}).get("kind") == "output"
            and record.get("session") == session and record_owner(record) == current_owner())


# ---------------------------------------------------------------------------
# A PATH into the store, as distinct from an id or a name
# ---------------------------------------------------------------------------
# Every record reports its file's path to the model, which hands it back. So a path is honoured as
# the record that it names, with that record's checks.

_MANAGED_DIRS = ("uploads", "outputs", "metadata")


def managed_dir(path: Path) -> Optional[str]:
    """Which of the store's own directories ``path`` lies under, or None.

    Matched by device and inode, not by name: Path.resolve() does not canonicalise case, so on a
    case-insensitive filesystem (macOS, a Windows bind mount) 'OUTPUTS/x' is in outputs/ without
    starting with that string. The directories are made first, as every other use of them makes
    them: one that did not exist yet matched nothing, and a write by path then created it.
    """
    dirs: Dict[Tuple[int, int], str] = {}
    for name, make in zip(_MANAGED_DIRS, (_uploads_dir, _outputs_dir, _metadata_dir)):
        try:
            st = make().stat()
        except OSError:
            continue
        dirs[(st.st_dev, st.st_ino)] = name
    for ancestor in path.parents:
        try:
            st = ancestor.stat()
        except OSError:
            continue
        if (st.st_dev, st.st_ino) in dirs:
            return dirs[(st.st_dev, st.st_ino)]
    return None


def managed_path_record(path: Any, *, write: bool = False) -> Optional[Dict[str, Any]]:
    """The record a path into the store's own directories names, checked as its id would be.

    * None: the path is not in uploads/, outputs/ or metadata/, and the caller's own rules for a
      path apply, as before.
    * A record: the path is that record's file. Its on-disk name ``<file_id>__<filename>`` names
      the record, the record names the same file back, and get_file_record lets this caller read
      it. With ``write``, may_replace must hold too.
    * ValueError for anything else in those directories, with one message whatever the reason, so
      a refusal does not say whether the file exists. metadata/ is never reachable by path,
      because a record says whose its file is and the checks read that. A file no record names
      has no owner to check, and a write may not create one: nothing could list it, link to it
      or read it back.
    """
    resolved = Path(path).expanduser().resolve()
    where = managed_dir(resolved)
    if where is None:
        return None
    record = None
    if where != "metadata" and "__" in resolved.name:
        record = get_file_record(resolved.name.split("__", 1)[0])
        try:
            if record is not None and not os.path.samefile(_record_path(record), resolved):
                record = None
        except (OSError, ValueError):
            record = None
    if record is None or (write and not may_replace(record)):
        raise ValueError(
            f"{path} is in the file store's {where}/ directory. A stored file is read by its "
            "file_id or filename, a new file is saved with write_output_file, and a path there is "
            "written only to replace an output this conversation made.")
    return record


# Files of a conversation that an edit of an earlier message dropped (stage 183.1). The store
# keys a conversation by the request's threadId, and a rewind cuts the agent's own stores, so
# without this list the dropped turns' uploads and outputs stayed in every lookup a later turn
# makes (list_conversation_files, staging by filename). The records and their bytes stay: a
# download link printed in the dropped answer still resolves for its owner.

def _hidden_path(session: str) -> Path:
    import hashlib

    return storage_root() / "hidden_files" / (hashlib.sha256(session.encode("utf-8")).hexdigest()[:40] + ".json")


def hidden_files(session: Optional[str]) -> set:
    if not session:
        return set()
    try:
        return set(json.loads(_hidden_path(session).read_text(encoding="utf-8")).get("ids") or [])
    except Exception:  # noqa: BLE001 - nothing recorded, or unreadable: nothing hidden
        return set()


def _write_hidden(session: str, ids: set) -> None:
    path = _hidden_path(session)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"ids": sorted(ids)}), encoding="utf-8")
    os.replace(tmp, path)


def hide_files(session: Optional[str], ids: Any) -> None:
    """Leave ``ids`` out of this conversation's lookups."""
    ids = {str(i) for i in ids or () if i}
    if session and ids:
        _write_hidden(session, hidden_files(session) | ids)


def unhide_files(session: Optional[str], ids: Any) -> None:
    """Bring ``ids`` back: a file the user attached again."""
    ids = {str(i) for i in ids or () if i}
    held = hidden_files(session)
    if session and ids & held:
        _write_hidden(session, held - ids)


def session_files_since(session: Optional[str], since: float) -> List[str]:
    """Ids of this conversation's own records whose file was written at or after ``since``."""
    if not session or not since:
        return []
    out = []
    for meta_path in _metadata_dir().glob("*.json"):
        try:
            record = json.loads(meta_path.read_text(encoding="utf-8"))
            if record.get("session") != session:
                continue
            if _record_path(record).stat().st_mtime >= since:
                out.append(str(record.get("file_id")))
        except Exception:  # noqa: BLE001
            continue
    return out


def find_files(name: Optional[str] = None, *, suffix: Optional[str] = None,
               kind: Optional[str] = None, limit: int = 20,
               session: Any = _UNSET,
               include_unowned: bool = True) -> List[Dict[str, Any]]:
    """Stored file records, newest first, optionally narrowed by name / extension / kind.

    A ``file_id`` has been the store's only handle, and a ``file_id`` is exactly what a later
    turn does not have: an answer surfaces an artifact by FILENAME with a download link, and the
    id survives only in the process-local action ledger, which a restart discards. So a turn
    asked to "predict from the package you saved for Champaign" had no way to reach a file it
    could plainly see. This is the lookup that closes that gap.

    ``name`` matches as a case-insensitive substring, so a filename remembered imprecisely still
    finds its file. Ordering is by mtime, because records carry no timestamp of their own; ties
    break on file_id so the result is deterministic.

    ``include_unowned=False`` narrows the result to records this conversation actually wrote.
    The default keeps unstamped records visible, which is right for REUSE — a saved embedding
    package is worth offering whoever asks — and wrong for a question about this conversation,
    where "the files you made" must not be answered with 1,325 files from everyone else.

    There is no index — records are one json file each — so this scans the metadata directory,
    which is the same scan ``create_output_file_from_path`` already does to honour ``overwrite``.
    """
    needle = (name or "").strip().lower()
    want_suffix = (suffix or "").strip().lower()
    # THIS conversation's files by default. A record written before sessions existed has no
    # `session` and stays visible to everyone: the store holds 1,325 of them and hiding the lot
    # would break every reuse the demo depends on. Pass session=None to search across all.
    want_session = current_session() if session is _UNSET else session
    hidden = hidden_files(want_session)
    out: List[Dict[str, Any]] = []
    for meta_path in _metadata_dir().glob("*.json"):
        try:
            record = json.loads(meta_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 - a half-written record must not break the lookup
            continue
        filename = str(record.get("filename") or "")
        if kind and str(record.get("kind") or "") != kind:
            continue
        if want_suffix and not filename.lower().endswith(want_suffix):
            continue
        if needle and needle not in filename.lower():
            continue
        owner = record.get("session")
        if want_session and owner and owner != want_session:
            continue
        if hidden and record.get("file_id") in hidden:
            continue
        if want_session and not owner and not include_unowned:
            continue
        # Another user's file is never a candidate, in any conversation. Unowned records stay
        # visible: they are the legacy reuse pool, they were created by a deployment that
        # identified nobody, and hiding them would break the reuse this lookup exists for.
        if not may_read(record, allow_unowned=True):
            continue
        try:
            path = _record_path(record)
            if not path.exists():
                continue
            stamped = {**record, "_mtime": path.stat().st_mtime}
        except Exception:  # noqa: BLE001
            continue
        out.append(stamped)
    out.sort(key=lambda r: (r.get("_mtime") or 0, str(r.get("file_id"))), reverse=True)
    return [_with_public_url({k: v for k, v in r.items() if k != "_mtime"})
            for r in out[:max(1, int(limit))]]


def conversation_files() -> Dict[str, Dict[str, Any]]:
    """This conversation's own files by filename, the newest of each name: what a name alone may mean.

    A filename is not unique the way an id is. So never the unowned legacy pool, which ``find_files``
    offers for reuse, and never another conversation of the same user."""
    session, owner = current_session(), current_owner()
    named: Dict[str, Dict[str, Any]] = {}
    # Newest first, so the first record seen under a name is the one a lookup by that name finds.
    for record in find_files(session=session, include_unowned=False, limit=500) if session else ():
        if record_owner(record) == owner and record.get("filename"):
            named.setdefault(str(record["filename"]), record)
    return named


def stored_file(ref: Any) -> Optional[Dict[str, Any]]:
    """The record of the stored file that ``ref`` names for this caller, or None: by its id, by its path in the
    store, which a record reports, or by its filename.

    A file that a tool opens because a model named it is found here and nowhere else (stage 372). The agent's
    process can read far more of the disk than its caller may: the deployment's own files, and what the store
    keeps of other people's conversations.

    A filename is matched whole, and the newest is taken among those that ``find_files`` lets this conversation
    and this user see. The unowned legacy pool competes on recency like everything else. Uploads may carry no
    conversation, so ranking this conversation's own files first would put an older output above the file that
    the user has just uploaded again under the same name."""
    text = str(ref or "").strip()
    record = get_file_record(text)
    if record is not None or not text:
        return record
    if "/" in text or "\\" in text:
        try:
            return managed_path_record(storage_root() / text)  # an absolute path stays what it is
        except (OSError, ValueError):
            return None
    # No page: find_files matches a part of a name, and newer near-misses would fill one.
    return next((record for record in find_files(name=text, limit=sys.maxsize)
                 if record.get("filename") == text), None)


def require_stored_file(ref: Any) -> Tuple[Path, Dict[str, Any]]:
    """The path and record of the stored file that ``ref`` names. Where there is none, the refusal names what
    there is, and reads the same whether the file is missing or another user's."""
    record = stored_file(ref)
    if record is None:
        here = [f"{name} ({own['file_id']})" for name, own in list(conversation_files().items())[:8]]
        raise ValueError(
            f"unknown file {str(ref or '')[:200]!r}. A stored file is named by its file_id or its filename"
            + (f", and this conversation's newest are {', '.join(here)}" if here else "")
            + ". A file that is only in the working directory is opened by code.")
    return resolve_file_id(str(record["file_id"])), record


def resolve_file_ref(ref: str, *, suffix: Optional[str] = None
                     ) -> Tuple[Path, Dict[str, Any], List[Dict[str, Any]]]:
    """A path for a file named either by its ``file_id`` or by its filename.

    Returns the path, the record it resolved to, and any OTHER records that matched the same
    name. The caller is expected to say which one it used whenever that list is non-empty:
    "the Champaign package" can legitimately name several files, and silently taking the newest
    would be a guess reported as a fact.
    """
    text = str(ref or "").strip()
    if not text:
        raise ValueError("no file_id or filename given")
    try:
        return resolve_file_id(text), require_file_record(text), []
    except Exception:  # noqa: BLE001 - not an id, so try it as a name
        pass
    # A high limit on purpose: the CALLER reports how many matched, and find_files' default page
    # size of 20 made that count the page size rather than the truth — "20 saved packages match"
    # where 32 did. The caller still shows only a handful.
    matches = find_files(name=text, suffix=suffix, limit=500)
    if not matches:
        raise ValueError(f"no stored file matches {text!r}")
    first = matches[0]
    return resolve_file_id(str(first["file_id"])), first, matches[1:]


def _with_lineage(record: Dict[str, Any], target: Path) -> Dict[str, Any]:
    """The record, with the lineage of the call writing it (agent_runtime/lineage.py, stage 56):
    the producing call, the files it read and every source upstream of it, plus a digest of the
    bytes. Persisted here so a later turn, or another process, that reads this file inherits
    where it came from. Outside a tool call nothing is recorded."""
    try:
        from agent_runtime import lineage

        if lineage.current_call() is None:
            return record
        stat = target.stat()
        digest = "sha1-" + _content_digest(str(target.resolve()), stat.st_size, stat.st_mtime_ns)
        found = lineage.record_artifact(record["file_id"], filename=record.get("filename"),
                                        digest=digest)
        if found:
            record["lineage"] = found
            record["digest"] = digest
    except Exception:  # noqa: BLE001 - provenance never costs the write
        pass
    return record


# ---------------------------------------------------------------------------
# What one person may keep (stage 391)
# ---------------------------------------------------------------------------
LIMIT_ENV = "AGENT_FILES_MAX_MB_PER_USER"
#: A text of up to this size is stored for somebody without room as well. The code of a run and a long result
#: are such texts, and a conversation goes on with them.
ALWAYS_BYTES = 256 * 1024


class StoreFull(ValueError):
    """The caller's files take all the room that one account has. The message says how to make some."""


def limit_bytes() -> int:
    """How much one signed-in user's files may take together. 0: no limit."""
    try:
        return max(0, int(float(os.getenv(LIMIT_ENV) or 0) * 1024 * 1024))
    except ValueError:
        logger.warning("%s is not a number; no limit applies", LIMIT_ENV)
        return 0


# Whose each record is, and its size, by the record's file name. A record does not change once it is
# written, unless this process writes it again, so each is read once and a look at the folder's names finds
# what other processes added or removed.
_SIZES: Dict[str, Tuple[Optional[str], int]] = {}
_SIZES_LOCK = threading.Lock()


def stored_bytes(owner: str) -> int:
    """What *owner*'s files take together, uploads and results alike."""
    folder = str(_metadata_dir())
    with _SIZES_LOCK:
        there = {entry.path for entry in os.scandir(folder) if entry.name.endswith(".json")}
        for path in [p for p in _SIZES if p not in there]:
            del _SIZES[path]
        for path in there - _SIZES.keys():
            try:
                record = json.loads(Path(path).read_text(encoding="utf-8"))
                _SIZES[path] = (record_owner(record), int(record.get("size_bytes") or 0))
            except Exception:  # noqa: BLE001 - being written, or already gone: the next look reads it
                continue
        return sum(size for whose, size in _SIZES.values() if whose == owner)


def require_room(adding: int) -> None:
    """Raise ``StoreFull`` when *adding* bytes more would take the caller's files over the limit."""
    limit, owner = limit_bytes(), current_owner()
    if not limit or not owner:
        return
    used = stored_bytes(owner)
    if used + adding > limit:
        mb = 1024 * 1024
        raise StoreFull(f"Your stored files take {used / mb:,.0f} MB of the {limit / mb:,.0f} MB that one account "
                        f"may keep, and this needs {adding / mb:,.1f} MB. To make room, delete a conversation "
                        "together with its files, in the list of chats.")


def delete_conversation_files(session: Optional[str]) -> Dict[str, int]:
    """Delete the CURRENT caller's files of the conversation *session*: ``{"files", "bytes"}``. The links to
    them stop working. Nothing without a caller or a conversation, whose files nobody could tell apart."""
    owner, gone = current_owner(), {"files": 0, "bytes": 0}
    if not session or not owner:
        return gone
    for meta in list(_metadata_dir().glob("*.json")):
        try:
            record = json.loads(meta.read_text(encoding="utf-8"))
            if record.get("session") != session or record_owner(record) != owner:
                continue
            # The data first: a record without it is found again and removed, data without a record never is.
            _record_path(record).unlink(missing_ok=True)
            meta.unlink(missing_ok=True)
        except Exception:  # noqa: BLE001 - one file that cannot be removed does not keep the others
            logger.warning("could not delete the file of %s", meta.name, exc_info=True)
            continue
        gone["files"] += 1
        gone["bytes"] += int(record.get("size_bytes") or 0)
    _hidden_path(session).unlink(missing_ok=True)
    return gone


def _write_record(record: Dict[str, Any]) -> Dict[str, Any]:
    _SIZES.pop(str(_metadata_path(record["file_id"])), None)
    _metadata_path(record["file_id"]).write_text(json.dumps(record, ensure_ascii=True, indent=2), encoding="utf-8")
    return record


def _record_path(record: Dict[str, Any]) -> Path:
    root = storage_root()
    relative_path = record.get("relative_path")
    if relative_path:
        return (root / str(relative_path)).resolve()

    stored_path = record.get("path")
    if stored_path:
        candidate = Path(str(stored_path)).expanduser()
        if candidate.is_absolute() and candidate.exists():
            return candidate.resolve()
        if not candidate.is_absolute():
            relative_candidate = (root / candidate).resolve()
            if relative_candidate.exists():
                return relative_candidate

    filename = record.get("filename")
    file_id = record.get("file_id")
    kind = record.get("kind") or "upload"
    if filename and file_id:
        folder = "outputs" if kind == "output" else "uploads"
        return (root / folder / f"{file_id}__{filename}").resolve()

    if stored_path:
        candidate = Path(str(stored_path)).expanduser()
        return candidate.resolve() if candidate.is_absolute() else (root / candidate).resolve()
    raise ValueError(f"file record missing path for file_id: {record.get('file_id')}")


def upload_bytes(file_storage: FileStorage) -> int:
    """How large an upload is, before it is stored."""
    size = file_storage.stream.seek(0, os.SEEK_END)
    file_storage.stream.seek(0)
    return size


def save_uploaded_file(file_storage: FileStorage) -> Dict[str, Any]:
    maybe_sweep_expired_files()
    require_room(upload_bytes(file_storage))
    original_name = secure_filename(file_storage.filename or "upload.bin") or "upload.bin"
    file_id = f"file_{uuid4().hex[:12]}"
    relative_path = Path("uploads") / f"{file_id}__{original_name}"
    target = storage_root() / relative_path
    target.parent.mkdir(parents=True, exist_ok=True)
    file_storage.save(target)
    record = {
        "file_id": file_id,
        "filename": original_name,
        "kind": "upload",
        "session": current_session(),
        "owner_id": current_owner(),
        "path": str(relative_path),
        "relative_path": str(relative_path),
        "size_bytes": target.stat().st_size,
        "download_url": _build_download_url(file_id),
    }
    return _with_public_url(_write_record(record))


def _output_to_replace(safe_name: str, workspace_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """The record ``overwrite=True`` may reuse: an output named ``safe_name`` that THIS
    conversation wrote for THIS caller, the newest if there are several. None otherwise.

    This used to be the first output with that name in directory order, from any conversation
    and any owner, and the write then re-stamped it with the current ones. qgis_metric_buffer
    passed overwrite=True under its default name "buffer.geojson", so one user's buffer took over
    another's file_id: the first user's link served the second user's bytes, and the record left
    the conversation that made it. find_files was scoped to the conversation and the owner; this
    scan never was.

    Which records qualify is may_replace's rule, which a write by path follows too. With
    ``workspace_path``, only an earlier copy of that same file does (stage 398).
    """
    session = current_session()
    if not session:
        return None
    candidates: List[Tuple[float, str, Dict[str, Any]]] = []
    for meta_path in _metadata_dir().glob("*.json"):
        try:
            record = json.loads(meta_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 - a half-written record must not break a write
            continue
        if record.get("filename") != safe_name or not may_replace(record):
            continue
        if workspace_path and record.get("workspace_path") != workspace_path:
            continue
        try:
            mtime = _record_path(record).stat().st_mtime
        except Exception:  # noqa: BLE001 - its data is gone, so there is nothing to replace
            continue
        candidates.append((mtime, str(record.get("file_id")), record))
    # Newest first, as find_files and resolve_file_ref order them, so the file replaced is the
    # one a lookup by this name finds and the link the model gave last.
    return max(candidates, key=lambda c: c[:2])[2] if candidates else None


def create_output_file(filename: str, content: str, overwrite: bool = False) -> Dict[str, Any]:
    maybe_sweep_expired_files()
    size = len((content or "").encode("utf-8", "replace"))
    if size > ALWAYS_BYTES:
        require_room(size)
    safe_name = secure_filename(filename or "agent_output.txt") or "agent_output.txt"
    existing_record = _output_to_replace(safe_name) if overwrite else None

    if existing_record:
        file_id = str(existing_record["file_id"])
    else:
        file_id = f"file_{uuid4().hex[:12]}"

    relative_path = Path("outputs") / f"{file_id}__{safe_name}"
    target = storage_root() / relative_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content or "", encoding="utf-8")
    record = {
        "file_id": file_id,
        "filename": safe_name,
        "kind": "output",
        # Which conversation produced this. Absent on everything written before this existed,
        # and find_files treats that absence as "visible to all" so the demo's existing 1,325
        # files stay reachable rather than vanishing.
        "session": current_session(),
        "owner_id": current_owner(),
        "path": str(relative_path),
        "relative_path": str(relative_path),
        "size_bytes": target.stat().st_size,
        "download_url": _build_download_url(file_id),
    }
    return _with_public_url(_write_record(_with_lineage(record, target)))


def create_output_file_from_path(
    source_path: str | Path,
    filename: Optional[str] = None,
    overwrite: bool = False,
    content_key: Optional[str] = None,
    layer_source_key: Optional[str] = None,
    workspace_path: Optional[str] = None,
) -> Dict[str, Any]:
    maybe_sweep_expired_files()
    source = Path(source_path).expanduser().resolve()
    if not source.is_file():
        raise ValueError(f"source file does not exist: {source}")
    require_room(source.stat().st_size)

    safe_name = secure_filename(filename or source.name or "agent_output.bin") or "agent_output.bin"
    existing_record = _output_to_replace(safe_name, workspace_path) if overwrite or workspace_path else None

    if existing_record:
        file_id = str(existing_record["file_id"])
    else:
        file_id = f"file_{uuid4().hex[:12]}"

    relative_path = Path("outputs") / f"{file_id}__{safe_name}"
    target = storage_root() / relative_path
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target)
    record = {
        "file_id": file_id,
        "filename": safe_name,
        "kind": "output",
        # Which conversation produced this. Absent on everything written before this existed,
        # and find_files treats that absence as "visible to all" so the demo's existing 1,325
        # files stay reachable rather than vanishing.
        "session": current_session(),
        "owner_id": current_owner(),
        "path": str(relative_path),
        "relative_path": str(relative_path),
        "size_bytes": target.stat().st_size,
        "download_url": _build_download_url(file_id),
    }
    # What the file HOLDS, as its producer derived it from its inputs — read back by
    # file_content_key when this file becomes the input to the next step.
    if content_key:
        record["content_key"] = str(content_key)
    # For a styled copy add_map_layer writes: the source key of the map layer it stands for, so
    # drawing this copy again restyles that layer instead of adding a second one.
    if layer_source_key:
        record["layer_source_key"] = str(layer_source_key)
    # Where the conversation's working folder has the file this is a copy of (a notebook, stage 398). The next copy
    # replaces this one, and no other file of that name.
    if workspace_path:
        record["workspace_path"] = str(workspace_path)
    return _with_public_url(_write_record(_with_lineage(record, target)))


# ---------------------------------------------------------------------------
# WHAT a file holds, as distinct from WHICH write produced it
# ---------------------------------------------------------------------------
# A file_id names one write. A step that is re-run writes the same thing again under a NEW
# file_id, so anything keyed on the id treats the repeat as new. Observed 2026-10-01: a
# re-grounding pass re-ran admin_boundary for Champaign, the second write was byte-identical
# to the first, and because the map layer was keyed on the file_id the map ended up holding
# two copies of the same outline.
#
# GDAL's GeoJSON writer puts the layer name, which is the output filename, into the file as a
# top-level "name" member. The two 2 km buffers of that run differed in that member and in
# nothing else, so hashing raw bytes would have told them apart. Only that one member, in the
# position GDAL writes it, is dropped before hashing.
_GDAL_LAYER_NAME = re.compile(
    rb'^(\s*\{\s*"type"\s*:\s*"FeatureCollection"\s*,\s*)"name"\s*:\s*"(?:[^"\\]|\\.)*"\s*,\s*')
_DIGEST_HEAD_BYTES = 4096


@lru_cache(maxsize=512)
def _content_digest(path: str, size: int, mtime_ns: int) -> str:
    """sha1 of a file's bytes without GDAL's layer-name member. size and mtime_ns key the
    cache, so a file rewritten in place (qgis_metric_buffer overwrites by name) is re-read."""
    digest = hashlib.sha1()
    with open(path, "rb") as handle:
        head = handle.read(_DIGEST_HEAD_BYTES)
        digest.update(_GDAL_LAYER_NAME.sub(rb"\1", head, count=1))
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()[:16]


def file_content_key(ref: Any) -> str:
    """A stable token for what a file HOLDS, whichever run wrote it.

    Used wherever a file is an INPUT to something that needs an identity, such as the id of a
    map layer drawn from it. Its file_id cannot serve, because a repeat of the step that wrote
    the file writes the same content under a new id. Three sources, in order:

    1. the ``content_key`` the producer recorded on the file: a digest of the inputs that
       produced it. Preferred over the bytes, because the same result can be written in
       different bytes (see _GDAL_LAYER_NAME).
    2. a digest of the bytes, for a file nothing recorded (an upload, a sandbox output).
       Identical content gives the same key, whatever the file is called.
    3. the reference itself, stripped, when it resolves to no file. It is still stable and
       still distinct.
    """
    text = str(ref or "").strip()
    if not text:
        return ""
    path: Optional[Path] = None
    try:
        record = stored_file(text)
    except Exception:  # noqa: BLE001 - an unreadable record is treated as no record
        record = None
    if record:
        recorded = str(record.get("content_key") or "").strip()
        if recorded:
            return recorded
        try:
            path = _record_path(record)
        except Exception:  # noqa: BLE001
            path = None
    else:
        try:
            candidate = Path(text).expanduser()
            path = candidate if candidate.is_file() else None
        except (OSError, ValueError):  # a reference no filesystem can hold (e.g. a NUL byte)
            path = None
    if path is not None:
        try:
            stat = path.stat()
            return "sha1-" + _content_digest(str(path.resolve()), stat.st_size, stat.st_mtime_ns)
        except OSError:
            pass
    return text


__all__ = [
    "conversation_files",
    "create_output_file",
    "create_output_file_from_path",
    "file_content_key",
    "find_files",
    "resolve_file_ref",
    "get_file_record",
    "managed_dir",
    "managed_path_record",
    "maybe_sweep_expired_files",
    "require_file_record",
    "require_stored_file",
    "resolve_file_id",
    "save_uploaded_file",
    "storage_root",
    "stored_file",
    "sweep_expired_files",
]
