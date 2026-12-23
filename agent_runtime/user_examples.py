"""Examples users author for the map UI's Spatial Analysis tab (architecture stage 73).

The built-in examples are a generated catalogue served as static files
(``map-ui-prototype/src/demoCatalog.json``). These are the other kind: a signed-in user writes
one (title, description, category, tags, data files, ordered steps), it is stored here under
their account, and it follows them to another browser. It is private until they share it.

Three ways to see one, and only these:

- **owner**: the user who created it. Only the owner edits or deletes it, or makes a share link.
- **link**: the owner made a share link. Another signed-in user who opens the link gets the
  example in their "Shared with me" list. That entry remembers the token it was opened with, so
  revoking the link (which drops the token) takes the example away from everyone it reached.
- **listed**: a moderator approved it (``agent_runtime/catalogue.py``), and every caller sees that
  version beside the built-in examples. An edit is a new version, which waits until it is approved too.

Anything else answers as if the id did not exist (``NotFound``, a 404), as files and
conversations do: a 403 would confirm the id and make the routes an enumeration oracle.

Where it lives: ``<AGENT_FILE_STORAGE_ROOT>/examples/``, on the same volume as the file store,
so it survives a rebuild and works in every mode, local included::

    defs/<example_id>.json                 the definition, as its latest version is
    files/<example_id>/<name>              that version's data files
    versions/<example_id>/<version>/       an earlier version that is listed or waits: about.json, files/
    shared/<user digest>.json              one user's "Shared with me" list

The data files are NOT file-store records. Running an example uploads them into the runner's
own conversation through the ordinary upload route, so the file store's owner and conversation
scoping is untouched: a shared example never lets anyone read a file-store record they could
not read before.
"""
from __future__ import annotations

import os
import re
import secrets
import shutil
from pathlib import Path
from typing import Any, BinaryIO, Dict, Iterable, List, Optional, Tuple

from werkzeug.utils import secure_filename

from agent_runtime import access, catalogue
from agent_runtime.catalogue import (Invalid, LimitReached, NotFound, NotOpen, OneWriter, SignInRequired,
                                     StoreError, digest as _digest, now as _now, read_json as _read_json,
                                     write_json as _write_json)
from agent_runtime.file_store import limit_bytes, storage_root

ExampleError = StoreError

# --- limits -------------------------------------------------------------------------------
# Every limit is an env var so a deployment can move it without a release. The defaults are
# sized from the built-in catalogue: its largest case is 5 files and 4 steps, and its largest
# data set is a few MB.

MAX_TITLE = 120
MAX_DESCRIPTION = 2000
MAX_CATEGORY = 60
MAX_TAGS = 12
# The store items an example names as the plugins it needs (stage 225).
MAX_PLUGINS = 8
_PLUGIN_ID_RE = re.compile(r"^sk_[0-9a-f]{12}$")
MAX_TAG = 40
MAX_LABEL = 120
MAX_PROMPT = 4000
CHUNK = 1024 * 1024


def _int_env(name: str, default: int) -> int:
    try:
        value = int(str(os.getenv(name) or "").strip() or default)
    except ValueError:
        return default
    return value if value > 0 else default


def max_examples_per_user() -> int:
    return _int_env("AGENT_EXAMPLES_MAX_PER_USER", 50)


def max_steps() -> int:
    return _int_env("AGENT_EXAMPLES_MAX_STEPS", 20)


def max_files() -> int:
    return _int_env("AGENT_EXAMPLES_MAX_FILES", 20)


def max_bytes() -> int:
    """The total size of one example's data files."""
    return _int_env("AGENT_EXAMPLES_MAX_MB", 100) * 1024 * 1024


def limits() -> Dict[str, int]:
    return {"maxExamples": max_examples_per_user(), "maxSteps": max_steps(),
            "maxFiles": max_files(), "maxBytes": max_bytes()}


# --- paths and locking -----------------------------------------------------------------------

_ID_RE = re.compile(r"^ex_[0-9a-f]{16}$")
_VERSION_RE = re.compile(r"^[1-9][0-9]{0,8}$")


def _root() -> Path:
    path = storage_root() / "examples"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _defs_dir() -> Path:
    path = _root() / "defs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _files_dir(example_id: str) -> Path:
    return _root() / "files" / example_id


def _shared_path(user_id: str) -> Path:
    path = _root() / "shared"
    path.mkdir(parents=True, exist_ok=True)
    return path / f"{_digest(user_id)}.json"


def _def_path(example_id: str) -> Path:
    if not _ID_RE.match(str(example_id or "")):
        raise NotFound("unknown example")
    return _defs_dir() / f"{example_id}.json"


_locked = OneWriter(lambda: _root() / ".lock")


def _numbered(example: Dict[str, Any]) -> Dict[str, Any]:
    """A definition from before versions (stage 367) as its first: what an admin published was approved by that."""
    if "version" not in example:
        example.update(version="1", format=1, kind="workflow", public=bool(example.get("published")))
        example.setdefault("plugins", [])
        if example["public"]:
            example.update(listed_version="1", approved=["1"])
    return example


def _read_def(example_id: str) -> Dict[str, Any]:
    example = _read_json(_def_path(example_id), None)
    if not isinstance(example, dict):
        raise NotFound("unknown example")
    return _numbered(example)


def _write_def(example: Dict[str, Any]) -> None:
    # `published` is what a release from before stage 367 reads, and it shows everyone the latest version. So
    # it is only told of a listing while that is the version a moderator approved.
    latest = catalogue.listed_version(example) == example["version"]
    _write_json(_def_path(example["id"]), {**example, "published": latest})


def _all_defs() -> List[Dict[str, Any]]:
    out = (_read_json(path, None) for path in _defs_dir().glob("ex_*.json"))
    return [_numbered(e) for e in out if isinstance(e, dict) and _ID_RE.match(str(e.get("id")))]


# --- one version of an example -------------------------------------------------------------

_VERSION_FIELDS = ("title", "description", "category", "tags", "steps", "plugins", "format", "files", "version",
                   "updated_at")


def _version_dir(example_id: str, version: Any) -> Path:
    if not _ID_RE.match(str(example_id or "")) or not _VERSION_RE.match(str(version or "")):
        raise NotFound("unknown version")
    return _root() / "versions" / example_id / str(version)


def _at(example: Dict[str, Any], version: Any) -> Dict[str, Any]:
    """The example as its *version* is. An ``earlier`` one has its fields and its files elsewhere."""
    version = str(version or "")
    if version != example.get("version"):
        example = _read_def(example["id"])     # *example* may be an earlier version itself
    if version == example.get("version"):
        return example
    about = _read_json(_version_dir(example["id"], version) / "about.json", None)
    if about is None:
        raise NotFound("unknown version")
    return {**example, **about, "earlier": True}


def _folder(example: Dict[str, Any]) -> Path:
    if example.get("earlier"):
        return _version_dir(example["id"], example["version"]) / "files"
    return _files_dir(example["id"])


def _contents(example: Dict[str, Any], version: Any) -> Dict[str, Any]:
    """What a moderator compares: the text of a version, and its data files."""
    shown = _at(example, version)
    steps = [f"{n}. {s['label']}\n{s['prompt']}\n" for n, s in enumerate(shown.get("steps") or [], 1)]
    told = [f"Title: {shown.get('title')}", f"Category: {shown.get('category')}",
            f"Tags: {', '.join(shown.get('tags') or [])}", f"Tools: {', '.join(shown.get('plugins') or [])}", "",
            shown.get("description") or "", "", *steps]
    return {"the workflow": "\n".join(told).encode("utf-8"),
            **{f["name"]: _folder(shown) / f["name"] for f in shown.get("files") or []}}


def _keep_version(example: Dict[str, Any]) -> None:
    """Keep the version an edit replaces, while everyone sees it or it waits for a moderator. Its files are
    linked, not copied: an edit puts new ones in their place and never writes into one."""
    if example["version"] not in (catalogue.listed_version(example), catalogue.waiting(example)):
        return
    kept = _version_dir(example["id"], example["version"])
    shutil.rmtree(kept, ignore_errors=True)
    (kept / "files").mkdir(parents=True)
    for f in example.get("files") or []:
        try:
            os.link(_files_dir(example["id"]) / f["name"], kept / "files" / f["name"])
        except OSError:      # a file system without links
            shutil.copy2(_files_dir(example["id"]) / f["name"], kept / "files" / f["name"])
    _write_json(kept / "about.json", {k: example[k] for k in _VERSION_FIELDS if k in example})


def _prune_versions(example: Dict[str, Any]) -> None:
    keep = (catalogue.listed_version(example), catalogue.waiting(example))
    base = _root() / "versions" / example["id"]
    for child in base.iterdir() if base.is_dir() else []:
        if child.name not in keep:
            shutil.rmtree(child, ignore_errors=True)


# --- validation ---------------------------------------------------------------------------

def _text(value: Any, field: str, limit: int, *, required: bool = False) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise Invalid(f"{field} must be text")
    value = value.strip()
    if required and not value:
        raise Invalid(f"{field} is required")
    if len(value) > limit:
        raise Invalid(f"{field} is longer than {limit} characters")
    return value


def validate_definition(data: Any) -> Dict[str, Any]:
    """The fields a user may set, cleaned. Raises ``Invalid`` naming the first bad field."""
    if not isinstance(data, dict):
        raise Invalid("the example must be a JSON object")
    problem = catalogue.format_problem(data.get("format"))
    if problem:
        raise Invalid(problem)
    title = _text(data.get("title"), "title", MAX_TITLE, required=True)
    description = _text(data.get("description", data.get("blurb")), "description", MAX_DESCRIPTION)
    # Free text, not a fixed list: the categories live in the client (DEMO_CATEGORIES), and a
    # second copy here is a copy that drifts. The panel files an unknown one under its own name.
    category = _text(data.get("category"), "category", MAX_CATEGORY, required=True)

    raw_tags = data.get("tags") or []
    if isinstance(raw_tags, str):
        raw_tags = raw_tags.split(",")
    if not isinstance(raw_tags, list):
        raise Invalid("tags must be a list")
    tags: List[str] = []
    for tag in raw_tags:
        tag = _text(tag, "a tag", MAX_TAG)
        if tag and tag not in tags:
            tags.append(tag)
    if len(tags) > MAX_TAGS:
        raise Invalid(f"at most {MAX_TAGS} tags")

    raw_steps = data.get("steps")
    if not isinstance(raw_steps, list) or not raw_steps:
        raise Invalid("an example needs at least one step")
    if len(raw_steps) > max_steps():
        raise Invalid(f"at most {max_steps()} steps")
    steps = []
    for n, step in enumerate(raw_steps, 1):
        if not isinstance(step, dict):
            raise Invalid(f"step {n} must have a label and a question")
        prompt = _text(step.get("prompt"), f"step {n}'s question", MAX_PROMPT, required=True)
        # A step with no label is labelled by its question, cut short, so the list stays readable.
        label = _text(step.get("label"), f"step {n}'s label", MAX_LABEL) or prompt[:60]
        steps.append({"label": label, "prompt": prompt})
    raw_plugins = data.get("plugins") or []
    if not isinstance(raw_plugins, list):
        raise Invalid("plugins must be a list of plugin ids")
    plugins: List[str] = []
    for pid in raw_plugins:
        if not isinstance(pid, str) or not _PLUGIN_ID_RE.match(pid):
            raise Invalid(f"plugins: {pid!r} is not a plugin id")
        if pid not in plugins:
            plugins.append(pid)
    if len(plugins) > MAX_PLUGINS:
        raise Invalid(f"at most {MAX_PLUGINS} plugins")
    return {"title": title, "description": description, "category": category,
            "tags": tags, "steps": steps, "plugins": plugins, "format": int(data.get("format") or 1)}


def _check_listable(example: Dict[str, Any]) -> None:
    """The host's checks before everyone can have it: it may have been kept under other limits."""
    validate_definition(example)


def _check_plugins(user: Any, plugins: Iterable[str]) -> None:
    """An author names only skills, tools or subagents they can see. Anyone else's private item
    would be a name the example cannot show, and an id that guesses at one would learn whether
    it exists."""
    from agent_runtime import user_skills

    for pid in plugins:
        try:
            user_skills.get(user, pid)
        except user_skills.NotFound:
            raise Invalid(f"plugins: {pid} is not a skill or tool you can see") from None


def _plugins_view(example: Dict[str, Any], user: Any) -> List[Dict[str, Any]]:
    """Each named plugin as the viewer sees it. One the viewer cannot see (private, taken down,
    deleted) is only its id and ``available: false``: its name stays its owner's."""
    from agent_runtime import user_skills

    out = []
    for pid in example.get("plugins") or []:
        try:
            v = user_skills.view(user_skills.get(user, pid), user)
        except user_skills.SkillStoreError:
            out.append({"id": pid, "available": False})
            continue
        out.append({"id": pid, "available": True, "name": v.get("name"), "kind": v.get("kind"),
                    "author": v.get("author") or "", "installed": bool(v.get("installed")),
                    "on": bool(v.get("on"))})
    return out


def _safe_name(name: str) -> str:
    safe = secure_filename(name or "")
    if not safe:
        raise Invalid(f"{name!r} is not a usable file name")
    return safe


# --- who may see what ---------------------------------------------------------------------

def _uid(user: Any) -> Optional[str]:
    value = getattr(user, "id", None)
    return str(value) if value else None


def _is_owner(example: Dict[str, Any], user: Any) -> bool:
    uid = _uid(user)
    return bool(uid) and example.get("owner_id") == uid


def _shared_list(user_id: str) -> List[Dict[str, Any]]:
    value = _read_json(_shared_path(user_id), [])
    return [e for e in value if isinstance(e, dict)] if isinstance(value, list) else []


def _reached_by_link(example: Dict[str, Any], user: Any) -> bool:
    token = example.get("share_token")
    uid = _uid(user)
    if not token or not uid or access.off("share"):
        return False
    return any(e.get("id") == example.get("id") and secrets.compare_digest(str(e.get("token") or ""), token)
               for e in _shared_list(uid))


#: One that is listed is for everyone, so a release can bring workflows its moderators wrote and share no others.
LISTED_WITHOUT_SHARING = True


def _can_view(example: Dict[str, Any], user: Any) -> bool:
    if _is_owner(example, user) or example.get("taken_down"):
        return _is_owner(example, user)
    return (bool(example.get("public")) or _reached_by_link(example, user)
            or (bool(example.get("asked")) and catalogue.is_moderator(user)))


def _owned(example_id: str, user: Any) -> Dict[str, Any]:
    """The example, if the caller owns it. Anyone else gets NotFound, even one who can see it:
    "you may look but not edit" is a 403 they cannot act on, and the UI never offers it."""
    example = _read_def(example_id)
    if not _is_owner(example, user):
        raise NotFound("unknown example")
    return example


def visibility(example: Dict[str, Any]) -> str:
    if example.get("public"):
        return "published"
    return "link" if example.get("share_token") else "private"


def view(example: Dict[str, Any], user: Any, *, full: bool = False) -> Dict[str, Any]:
    """What a client is sent, about the version *example* is; it is always whole. The owner's id never
    leaves the server (a platform id is a CILogon URL, which names a person), and only the owner sees
    the share token."""
    mine = _is_owner(example, user)
    eid = example["id"]
    at = f"?version={example['version']}" if example.get("earlier") else ""
    body = {
        "id": eid,
        "source": "user",
        "title": example.get("title", ""),
        "blurb": example.get("description", ""),
        "category": example.get("category", ""),
        "tags": list(example.get("tags") or []),
        "steps": list(example.get("steps") or []),
        # The plugins it needs (stage 225), resolved for this viewer. Naming one installs nothing.
        "plugins": _plugins_view(example, user),
        "files": [{"name": f["name"], "bytes": int(f.get("bytes") or 0),
                   "url": f"/agent/examples/{eid}/files/{f['name']}{at}"}
                  for f in example.get("files") or []],
        "mine": mine,
        "visibility": visibility(example),
        "published": bool(example.get("public")),
        "version": example["version"],
        "format": example.get("format") or 1,
        "createdAt": example.get("created_at"),
        "updatedAt": example.get("updated_at"),
    }
    if mine:
        body.update(shareToken=example.get("share_token"), takenDown=bool(example.get("taken_down")),
                    listing=catalogue.standing(example))
    elif _uid(user):
        body["reportedByMe"] = catalogue.reported_by(user, eid)
    if example.get("copied_from"):
        body["copiedFrom"] = example["copied_from"]
    return body


# --- files --------------------------------------------------------------------------------

def _save_stream(stream: BinaryIO, target: Path, budget: int, too_much: str) -> int:
    """Copy at most ``budget`` bytes. Over it, nothing is kept and LimitReached says ``too_much``, in
    terms a user can act on (the limit, not the byte count read)."""
    written = 0
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(target, "wb") as out:
            while True:
                chunk = stream.read(CHUNK)
                if not chunk:
                    break
                written += len(chunk)
                if written > budget:
                    raise LimitReached(too_much)
                out.write(chunk)
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    return written


def _store_files(example_id: str, kept: List[Dict[str, Any]],
                 uploads: Iterable[Tuple[str, BinaryIO]], owner: str) -> List[Dict[str, Any]]:
    """Write the new uploads beside the kept files, enforcing the count and total size. The data of all
    *owner*'s workflows together may take as much as their files may (``file_store.limit_bytes``).
    A new file with a kept file's name replaces it. On any failure the new files are removed."""
    uploads = list(uploads)
    names = [_safe_name(name) for name, _ in uploads]
    if len(set(names)) != len(names):
        raise Invalid("two uploaded files have the same name")
    kept = [f for f in kept if f["name"] not in names]
    if len(kept) + len(names) > max_files():
        raise LimitReached(f"an example may have at most {max_files()} files")
    most, too_much = max_bytes(), "an example's data may total at most {} MB"
    if limit_bytes():
        room = limit_bytes() - sum(int(f.get("bytes") or 0) for e in _all_defs() for f in e.get("files") or []
                                   if e.get("owner_id") == owner and e["id"] != example_id)
        if room < most:
            most, too_much = room, ("the data of all your workflows together may take {} MB; delete one that "
                                    "you no longer need")
    too_much = too_much.format((max_bytes() if most == max_bytes() else limit_bytes()) // (1024 * 1024))
    budget = most - sum(int(f.get("bytes") or 0) for f in kept)
    folder = _files_dir(example_id)
    staged: List[Tuple[Path, Path, str, int]] = []
    try:
        for name, (_, stream) in zip(names, uploads):
            tmp = folder / f".upload.{secrets.token_hex(6)}.{name}"
            size = _save_stream(stream, tmp, budget, too_much)
            budget -= size
            staged.append((tmp, folder / name, name, size))
    except BaseException:
        for tmp, _, _, _ in staged:
            tmp.unlink(missing_ok=True)
        raise
    for tmp, final, _, _ in staged:
        os.replace(tmp, final)
    return kept + [{"name": name, "bytes": size} for _, _, name, size in staged]


def _prune_files(example_id: str, keep: Iterable[str]) -> None:
    keep = set(keep)
    folder = _files_dir(example_id)
    if not folder.is_dir():
        return
    for path in folder.iterdir():
        if path.is_file() and path.name not in keep and not path.name.startswith(".upload."):
            path.unlink(missing_ok=True)


def file_path(example_id: str, name: str, user: Any, version: Any = None) -> Path:
    """A data file of an example the caller can see, of the version they are shown or may read."""
    example = get(user, example_id, version)
    if name not in {f["name"] for f in example.get("files") or []}:
        raise NotFound("unknown file")
    path = (_folder(example) / name).resolve()
    if path.parent != _folder(example).resolve() or not path.is_file():
        raise NotFound("unknown file")
    return path


# --- operations ---------------------------------------------------------------------------

def _require_user(user: Any, right: str = "") -> str:
    uid = _uid(user)
    if not uid:
        raise SignInRequired("sign in to create or change your own examples")
    if right and not access.may(user, right):
        raise NotOpen(access.refusal(right))
    return uid


def create(user: Any, data: Any, uploads: Iterable[Tuple[str, BinaryIO]] = ()) -> Dict[str, Any]:
    uid = _require_user(user)
    clean = validate_definition(data)
    _check_plugins(user, clean["plugins"])
    with _locked():
        count = sum(1 for e in _all_defs() if e.get("owner_id") == uid)
        if count >= max_examples_per_user():
            raise LimitReached(f"you have {count} examples, the most one account may keep; "
                               "delete one to add another")
        example_id = f"ex_{secrets.token_hex(8)}"
        try:
            files = _store_files(example_id, [], uploads, uid)
        except BaseException:
            shutil.rmtree(_files_dir(example_id), ignore_errors=True)
            raise
        now = _now()
        example = {"id": example_id, "owner_id": uid, "kind": "workflow", "version": "1", **clean,
                   "files": files, "share_token": None, "public": False,
                   "created_at": now, "updated_at": now}
        _write_def(example)
    return example


def update(user: Any, example_id: str, data: Any, keep_files: Optional[Iterable[str]] = None,
           uploads: Iterable[Tuple[str, BinaryIO]] = ()) -> Dict[str, Any]:
    """Replace the editable fields. ``keep_files`` names the existing files to keep (None keeps
    all); ``uploads`` adds or replaces files. A change is a new version: one that is listed or waits
    for a moderator stays as it was."""
    _require_user(user)
    uploads = list(uploads)
    clean = validate_definition(data)
    _check_plugins(user, clean["plugins"])
    with _locked():
        example = _owned(example_id, user)
        current = list(example.get("files") or [])
        kept = current if keep_files is None else [f for f in current if f["name"] in set(keep_files)]
        if kept == current and not uploads and all(example.get(k) == v for k, v in clean.items()):
            return example
        _keep_version(example)
        files = _store_files(example_id, kept, uploads, str(example.get("owner_id")))
        _prune_files(example_id, [f["name"] for f in files])
        example.update(clean, files=files, version=str(int(example["version"]) + 1), updated_at=_now())
        _write_def(example)
        _prune_versions(example)
    return example


def delete(user: Any, example_id: str) -> None:
    with _locked():
        _owned(example_id, user)
        _def_path(example_id).unlink(missing_ok=True)
        catalogue.forget(example_id)
        shutil.rmtree(_files_dir(example_id), ignore_errors=True)
        shutil.rmtree(_root() / "versions" / example_id, ignore_errors=True)


def get(user: Any, example_id: str, version: Any = None) -> Dict[str, Any]:
    """An example as the caller may see it: at the version they are shown, or at *version* where they may
    read that one (``catalogue.shown``)."""
    example = _read_def(example_id)
    if not _can_view(example, user) and not catalogue.moderator_may_read(example, user):
        raise NotFound("unknown example")
    return catalogue.shown(example, user, version)


def list_for(user: Any) -> Dict[str, List[Dict[str, Any]]]:
    """Three groups, each example in exactly one: mine, then published (listed), then shared with me, at the
    version the caller is shown. A shared entry whose link was revoked, or whose example was deleted, is
    left out."""
    uid = _uid(user)
    defs = {e["id"]: e for e in _all_defs()}
    mine = [e for e in defs.values() if uid and e.get("owner_id") == uid]
    published = [e for e in defs.values() if e.get("public") and e not in mine]
    shared = []
    if uid:
        for entry in _shared_list(uid):
            example = defs.get(entry.get("id"))
            if (example and example not in mine and example not in published and not example.get("taken_down")
                    and _reached_by_link(example, user)):
                shared.append(example)
    published = [catalogue.shown(e, user) for e in published]
    newest = lambda e: e.get("updated_at") or ""  # noqa: E731
    return {"mine": sorted(mine, key=newest, reverse=True),
            "published": sorted(published, key=newest, reverse=True),
            "shared": shared}


def share(user: Any, example_id: str, *, rotate: bool = False) -> str:
    """The example's share token, made on first use. ``rotate`` replaces it, which cuts off
    everyone the old link reached."""
    _require_user(user, "share")
    with _locked():
        example = _owned(example_id, user)
        if rotate or not example.get("share_token"):
            example["share_token"] = secrets.token_urlsafe(18)
            example["updated_at"] = _now()
            _write_def(example)
        return example["share_token"]


def unshare(user: Any, example_id: str) -> None:
    with _locked():
        example = _owned(example_id, user)
        if example.get("share_token"):
            example["share_token"] = None
            example["updated_at"] = _now()
            _write_def(example)


def open_shared(user: Any, token: str) -> Dict[str, Any]:
    """Open a share link: the example it names, added to the caller's "Shared with me" list
    (unless it is their own). An unknown or revoked token is NotFound."""
    uid = _require_user(user)
    token = str(token or "").strip()
    if not token or len(token) > 64 or access.off("share"):
        raise NotFound("this link does not open an example; it may have been revoked")
    with _locked():
        example = next((e for e in _all_defs() if e.get("share_token")
                        and secrets.compare_digest(str(e["share_token"]), token)), None)
        if example is None or (example.get("taken_down") and not _is_owner(example, user)):
            raise NotFound("this link does not open an example; it may have been revoked")
        if example.get("owner_id") != uid:
            entries = [e for e in _shared_list(uid) if e.get("id") != example["id"]]
            entries.insert(0, {"id": example["id"], "token": token, "added_at": _now()})
            # Bounded like everything else: a list of every link one account ever opened.
            _write_json(_shared_path(uid), entries[:200])
    return example


def forget_shared(user: Any, example_id: str) -> None:
    """Take an example off the caller's "Shared with me" list. Its owner keeps it."""
    uid = _require_user(user)
    with _locked():
        entries = _shared_list(uid)
        kept = [e for e in entries if e.get("id") != example_id]
        if len(kept) == len(entries):
            raise NotFound("unknown example")
        _write_json(_shared_path(uid), kept)


def _sees_plugin(user: Any, pid: str) -> bool:
    try:
        _check_plugins(user, [pid])
        return True
    except Invalid:
        return False


def copy(user: Any, example_id: str, version: Any = None) -> Dict[str, Any]:
    """A private copy, owned by the caller, of an example they can see (files included), or of *version* of
    it: a moderator runs the one they decide about."""
    source = get(user, example_id, version)
    folder = _folder(source)
    handles = []
    try:
        for f in source.get("files") or []:
            handles.append((f["name"], open(folder / f["name"], "rb")))
        data = {k: source.get(k) for k in ("title", "description", "category", "tags", "steps")}
        # The plugins the copier can see; the others stay the source author's.
        data["plugins"] = [p for p in source.get("plugins") or [] if _sees_plugin(user, p)]
        example = create(user, data, handles)
    except FileNotFoundError:
        raise NotFound("a file of this example is missing") from None
    finally:
        for _, handle in handles:
            handle.close()
    with _locked():
        example["copied_from"] = example_id
        _write_def(example)
    return example
