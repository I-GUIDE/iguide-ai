"""Skills users bring, make and share (plugin-system-plan.md, "Skills").

A skill is a directory in the Agent Skills format: a ``SKILL.md`` with YAML front matter, and any
files beside it (``scripts/``, ``references/``, ``assets/``). It is text the model reads and files
its code may run in the sandbox. Nothing in it runs in the agent's process. This module stores
them per user, versions them by content, and decides who may see and use each one.

**Listed is not installed.** Seeing a skill and having it in one's agent are two decisions:

- **Who sees it**: its owner alone (the default), signed-in users who open the owner's link, or
  everyone, in the market, at the version a moderator approved (``agent_runtime/catalogue.py``).
- **Installed** is each user's own, for themselves. A skill is in a user's turns only if they
  installed it, pinned to the version they installed. A new version reaches them only when they
  install it again. The owner's own skill is installed for them when they create it, and follows
  their edits.

**A version is described by its own fields.** A record says what its latest version is: its name, its
tool, what its hooks guard. Someone else can have an earlier version installed, or be shown the one that is
listed, so everything about those is read through ``_at``, which gives the record as that version is.

Revoking a link, making a skill private, deleting it, or a moderator's takedown removes it from
every installer's next turn: ``installed_roots`` checks visibility at the turn, not at install.

Anything a caller may not see answers as if it did not exist (``NotFound``, a 404), as examples,
files and conversations do.

Where it lives: ``<AGENT_FILE_STORAGE_ROOT>/skills/``, beside the examples::

    defs/<skill_id>.json                          the record, with its latest version's fields
    versions/<skill_id>/<version>/<name>/...      each version's files, a skill directory
    versions/<skill_id>/<version>/about.json      an earlier version's own fields
    installs/<user digest>.json                   one user's installs
    shared/<user digest>.json                     one user's "shared with me" list

A version is the first 16 hex digits of a SHA-256 over every file's path and content, so the same
files give the same version, and an install names exactly the bytes its user approved.
"""
from __future__ import annotations

import hashlib
import io
import json
import logging
import os
import re
import secrets
import shutil
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any, BinaryIO, Dict, Iterator, List, Mapping, Optional, Tuple

from agent_runtime import access, catalogue
from agent_runtime.catalogue import (Busy, Conflict, Invalid, LimitReached, NotFound, NotOpen, OneWriter, SignInRequired,
                                     StoreError as SkillStoreError, digest as _digest, now as _now,
                                     read_json as _read_json, write_json as _write_json)
from agent_runtime.file_store import storage_root

logger = logging.getLogger(__name__)

# --- limits -------------------------------------------------------------------------------

# The Agent Skills format's own rules (agentskills.io/specification, read 2026-11-30).
NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
MAX_NAME = 64
MAX_DESCRIPTION = 1024
MAX_COMPATIBILITY = 500
RECOMMENDED_BODY_LINES = 500

MAX_SKILL_MD_BYTES = 256 * 1024
MAX_PATH = 200
CHUNK = 1024 * 1024

_ID_RE = re.compile(r"^sk_[0-9a-f]{12}$")
_VERSION_RE = re.compile(r"^[0-9a-f]{16}$")


def _int_env(name: str, default: int) -> int:
    try:
        value = int(str(os.getenv(name) or "").strip() or default)
    except ValueError:
        return default
    return value if value > 0 else default


def max_skills_per_user() -> int:
    return _int_env("AGENT_SKILLS_MAX_PER_USER", 50)


def max_files() -> int:
    return _int_env("AGENT_SKILLS_MAX_FILES", 200)


def max_bytes() -> int:
    return _int_env("AGENT_SKILLS_MAX_MB", 10) * 1024 * 1024


def limits() -> Dict[str, int]:
    return {"skillsPerUser": max_skills_per_user(), "files": max_files(), "bytes": max_bytes(),
            "descriptionChars": MAX_DESCRIPTION}


# --- storage ------------------------------------------------------------------------------

def _root() -> Path:
    path = storage_root() / "skills"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _dir(name: str) -> Path:
    path = _root() / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def _def_path(skill_id: str) -> Path:
    if not _ID_RE.match(str(skill_id or "")):
        raise NotFound("unknown skill")
    return _dir("defs") / f"{skill_id}.json"


def _version_dir(skill_id: str, version: str) -> Path:
    if not _ID_RE.match(str(skill_id or "")) or not _VERSION_RE.match(str(version or "")):
        raise NotFound("unknown skill version")
    return _root() / "versions" / skill_id / version


_locked = OneWriter(lambda: _root() / ".lock")


def _read_def(skill_id: str) -> Dict[str, Any]:
    record = _read_json(_def_path(skill_id), None)
    if not isinstance(record, dict):
        raise NotFound("unknown skill")
    return record


def _write_def(record: Mapping[str, Any]) -> None:
    _write_json(_def_path(record["id"]), record)


def _all_defs() -> List[Dict[str, Any]]:
    out = []
    for path in sorted(_dir("defs").glob("sk_*.json")):
        record = _read_json(path, None)
        if isinstance(record, dict):
            out.append(record)
    return out


# --- one version of an item ------------------------------------------------------------------

_ABOUT = "about.json"

#: What belongs to a version and not to the item: all that ``_apply`` sets, how its tests went, and where
#: its files came from.
_VERSION_FIELDS = frozenset({
    "kind", "tool", "entry", "hooks", "provenance", "view", "layer_rules", "panel", "agents", "skills", "network",
    "agent", "format", "name", "description", "version", "files", "bytes", "issues", "license", "compatibility",
    "updated_at", "verification", "source"})


def _version_files(skill_id: str, version: Any) -> Path:
    """The directory with a version's files, named as that version is. It is the only one in the version's
    folder, so it is found without asking the record, whose name can be another by now."""
    base = _version_dir(skill_id, version)
    found = next((c for c in base.iterdir() if c.is_dir()), None) if base.is_dir() else None
    if found is None:
        raise NotFound("unknown skill version")
    return found


def _read_files(skill_id: str, version: Any) -> Dict[str, bytes]:
    base = _version_files(skill_id, version)
    return {p.relative_to(base).as_posix(): p.read_bytes() for p in sorted(base.rglob("*")) if p.is_file()}


def _at(record: Dict[str, Any], version: Any) -> Dict[str, Any]:
    """The record as its *version* is: the item's own fields (whose it is, what a moderator decided) with
    that version's name, tool, hooks and the rest."""
    version = str(version or "")
    if version != record.get("version"):
        record = _read_def(record["id"])     # *record* may be an earlier version itself
    if version == record.get("version"):
        return record
    about = _read_json(_version_dir(record["id"], version) / _ABOUT, None)
    if about is None:
        # Replaced before stage 367, when nothing wrote this down: its files say it, but for how its tests went.
        files, about = _read_files(record["id"], version), {}
        _apply(about, check(files), files, version)
        about["updated_at"] = None
    return {**{k: v for k, v in record.items() if k not in _VERSION_FIELDS}, **about}


def _keep_fields(record: Mapping[str, Any]) -> None:
    """Write down what the record says of its version, which an edit is about to replace."""
    _write_json(_version_dir(record["id"], record["version"]) / _ABOUT,
                {k: v for k, v in record.items() if k in _VERSION_FIELDS})


def _contents(record: Mapping[str, Any], version: Any) -> Dict[str, Path]:
    base = _version_files(record["id"], version)
    return {p.relative_to(base).as_posix(): p for p in base.rglob("*") if p.is_file()}


# --- reading a submission -------------------------------------------------------------------

def _clean_path(raw: str) -> Optional[str]:
    """A safe relative POSIX path, or None for a path that is not stored (hidden, traversal,
    absolute, a directory entry)."""
    text = str(raw or "").replace("\\", "/").strip()
    if not text or text.endswith("/"):
        return None
    path = PurePosixPath(text)
    if path.is_absolute() or any(part in ("", ".", "..") for part in path.parts):
        return None
    if any(part.startswith(".") for part in path.parts) or len(text) > MAX_PATH:
        return None
    if path.parts[0] == "__MACOSX":
        return None
    return path.as_posix()


def files_from_zip(stream: BinaryIO) -> Dict[str, bytes]:
    """The files of an uploaded zip, keyed by their path inside the skill.

    A zip that holds one top-level folder (``flood-depth/SKILL.md``, the usual way a directory is
    zipped) has that folder removed. Sizes are checked from the directory before anything is
    read, and again while reading, so a zip that declares small files and inflates large ones is
    stopped at the limit."""
    data = stream.read(max_bytes() + 1)
    if len(data) > max_bytes():
        raise LimitReached(f"the zip is larger than {max_bytes() // (1024 * 1024)} MB")
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise Invalid("the upload is not a zip file") from None
    entries = [i for i in archive.infolist() if not i.is_dir()]
    if len(entries) > max_files() * 2:
        raise LimitReached(f"the zip holds more than {max_files()} files")
    if sum(i.file_size for i in entries) > max_bytes():
        raise LimitReached(f"the skill is larger than {max_bytes() // (1024 * 1024)} MB unpacked")
    names = [_clean_path(i.filename) for i in entries]
    tops = {n.split("/", 1)[0] for n in names if n}
    strip = len(tops) == 1 and all(n is None or "/" in n for n in names)
    out: Dict[str, bytes] = {}
    total = 0
    for info, name in zip(entries, names):
        if name is None:
            continue
        if strip:
            name = name.split("/", 1)[1]
        with archive.open(info) as handle:
            content = handle.read(max_bytes() - total + 1)
        total += len(content)
        if total > max_bytes():
            raise LimitReached(f"the skill is larger than {max_bytes() // (1024 * 1024)} MB unpacked")
        out[name] = content
    return out


def files_from_skill_md(text: str) -> Dict[str, bytes]:
    """A skill that is only its ``SKILL.md``, pasted as text."""
    return {"SKILL.md": str(text or "").encode("utf-8")}


AGENT_FILE = "AGENT.md"
MAX_AGENT_INSTRUCTIONS = 8000
MAX_AGENT_TOOLS = 40
_TOOL_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,63}$")


def files_from_agent_md(text: str) -> Dict[str, bytes]:
    """A subagent definition, pasted as text (stage 130)."""
    return {AGENT_FILE: str(text or "").encode("utf-8")}


def _agent_md_name(files: Mapping[str, bytes]) -> Optional[str]:
    matches = [p for p in files if p.lower() == AGENT_FILE.lower()]
    return matches[0] if len(matches) == 1 else None


def _skill_md_name(files: Mapping[str, bytes]) -> Optional[str]:
    matches = [p for p in files if p.lower() == "skill.md"]
    return matches[0] if len(matches) == 1 else None


def content_version(files: Mapping[str, bytes]) -> str:
    digest = hashlib.sha256()
    for path in sorted(files):
        digest.update(path.encode("utf-8") + b"\0")
        digest.update(hashlib.sha256(files[path]).hexdigest().encode("ascii") + b"\n")
    return digest.hexdigest()[:16]


# --- the checks -----------------------------------------------------------------------------

def _builtin_skill_names() -> set:
    """Names of the skills shipped with the deployment. A stored skill may not take one."""
    try:
        from agent_runtime.skills import SkillRegistry

        return {s.name for s in SkillRegistry.discover().list()}
    except Exception:  # noqa: BLE001
        return set()


def _known_tool_names() -> set:
    """Every tool this deployment can bind, from the plugin list (``plugins.catalog``, cached for
    a minute). Empty when it cannot be read, which turns the warning off rather than making it
    wrong."""
    names: set = set()
    try:
        from agent_runtime.plugins import catalog

        names = {name for row in catalog.describe()["plugins"] for name in row.get("tools") or []}
    except Exception:  # noqa: BLE001
        return set()
    # The retrieval tools (keyword_search, semantic_search, …) belong to the search peer, and
    # reach the plugin list only when unified retrieval is the default. A skill naming them is
    # naming tools the agent has, so they are counted whatever the default is.
    try:
        from langchain_core.tools import BaseTool  # noqa: F401
        from agent_runtime.langchain_granular_tools import make_langchain_granular_tools

        names.update(str(getattr(t, "name", "")) for t in
                     make_langchain_granular_tools(include_file_tools=False))
    except Exception:  # noqa: BLE001
        pass
    return {n for n in names if n}


def check(files: Mapping[str, bytes]) -> Dict[str, Any]:
    """The host's checks on an item's files. A directory with a ``plugin.json`` is a sandboxed
    tool plugin (``sandboxed_plugins.check``, stage 121); any other is a skill. Returns ``{ok,
    issues, name, description, kind, ...}``; ``ok`` is False when any issue is an error."""
    from agent_runtime import sandboxed_plugins

    if sandboxed_plugins.is_package(files):
        result = sandboxed_plugins.check(files)
        if len(files) > max_files() or sum(len(v) for v in files.values()) > max_bytes():
            result["issues"].append({"level": "error", "message": "the plugin is over this store's "
                                     f"limits ({max_files()} files, {max_bytes() // (1024 * 1024)} MB)"})
            result["ok"] = False
        if result.get("name") in _builtin_skill_names():
            result["issues"].append({"level": "error", "message": f"{result['name']!r} is the name of "
                                     "a skill this deployment ships; choose another name"})
            result["ok"] = False
        return result
    if _agent_md_name(files) is not None and _skill_md_name(files) is None:
        return _check_agent(files)
    return _check_skill(files)


def _builtin_agent_names() -> set:
    try:
        from agent_runtime import subagents

        return set(subagents.DEFINITIONS)
    except Exception:  # noqa: BLE001
        return set()


def _check_agent(files: Mapping[str, bytes]) -> Dict[str, Any]:
    """The checks on a subagent definition (stage 130): one ``AGENT.md`` whose front matter names it
    and whose body is the instructions the child loop works by. The shape is Claude Code's subagent
    file (name, description, optional ``tools``), so a definition written for it can be pasted;
    ``model`` is accepted and ignored, since a child runs on the turn's own model.

    A definition only NARROWS a subagent: its tools are intersected with the parent turn's, and a
    name this agent does not have is ignored (a warning here says which)."""
    from agent_runtime.skills import SkillError, _parse_tool_list, parse_frontmatter

    issues: List[Dict[str, str]] = []

    def error(message: str) -> None:
        issues.append({"level": "error", "message": message})

    def warn(message: str) -> None:
        issues.append({"level": "warning", "message": message})

    result: Dict[str, Any] = {"ok": False, "issues": issues, "name": "", "description": "",
                              "kind": "agent"}
    extra = sorted(p for p in files if p.lower() != AGENT_FILE.lower())
    if extra:
        error(f"a subagent definition is one {AGENT_FILE}; remove {', '.join(extra[:5])}")
    raw = files[_agent_md_name(files)]
    if len(raw) > MAX_SKILL_MD_BYTES:
        error(f"{AGENT_FILE} is larger than {MAX_SKILL_MD_BYTES // 1024} KB")
        return result
    try:
        front, body = parse_frontmatter(raw.decode("utf-8"), skill_file=Path(AGENT_FILE))
    except UnicodeDecodeError:
        error(f"{AGENT_FILE} is not UTF-8 text")
        return result
    except SkillError as exc:
        error(str(exc).replace(f" in {AGENT_FILE}", ""))
        return result
    name = str(front.get("name") or "").strip()
    description = str(front.get("description") or "").strip()
    result.update(name=name, description=description)
    problem = catalogue.format_problem(front.get("format"))
    if problem:
        error(problem)      # its other fields may mean something else to the release that wrote it
        return result
    result["format"] = front.get("format")
    if not name or len(name) > MAX_NAME or not NAME_RE.match(name):
        error(f"the name {name!r} is not valid: up to {MAX_NAME} lowercase letters, digits and "
              "single hyphens")
    elif name in _builtin_agent_names():
        error(f"{name!r} is the name of a subagent this deployment ships; choose another name")
    if not description:
        error("the front matter has no description; the main agent reads it to decide when to "
              "use this subagent")
    elif len(description) > MAX_DESCRIPTION:
        error(f"the description has {len(description)} characters; the limit is {MAX_DESCRIPTION}")
    instructions = body.strip()
    if not instructions:
        error("there are no instructions under the front matter")
    elif len(instructions) > MAX_AGENT_INSTRUCTIONS:
        error(f"the instructions have {len(instructions)} characters; the limit is "
              f"{MAX_AGENT_INSTRUCTIONS}")
    tools: Optional[List[str]] = None
    if front.get("tools") is not None:
        tools = list(_parse_tool_list(front.get("tools")))
        bad = [t for t in tools if not _TOOL_NAME_RE.match(t)]
        if bad or len(tools) > MAX_AGENT_TOOLS:
            error(f"tools must be at most {MAX_AGENT_TOOLS} tool names" + (f"; not names: {', '.join(bad[:5])}" if bad else ""))
        known = _known_tool_names()
        missing = [t for t in tools if known and t not in known and t not in bad]
        if missing:
            warn("tools names tools this agent does not have, which are ignored: "
                 + ", ".join(missing[:12]) + ("…" if len(missing) > 12 else ""))
        if tools and known and not [t for t in tools if t in known]:
            warn("none of its tools exist here, so this subagent could only reason, not look "
                 "anything up")
    else:
        warn("no tools are listed, so it may use every tool the turn has (never asking the user, "
             "the map, or another subagent)")
    max_steps = front.get("max_steps", front.get("max-steps"))
    if max_steps is not None and (isinstance(max_steps, bool) or not isinstance(max_steps, int)
                                  or not 1 <= max_steps <= 50):
        error("max_steps must be a whole number from 1 to 50")
        max_steps = None
    if front.get("model"):
        warn("model is ignored: a subagent runs on the turn's own model")
    result["agent"] = {"tools": tools, "max_steps": max_steps, "instructions": instructions}
    result["license"] = str(front.get("license") or "").strip()
    result["ok"] = not any(i["level"] == "error" for i in issues)
    return result


# The front matter fields the Agent Skills format defines (agentskills.io/specification), the set
# its reference validator (`skills-ref validate`) accepts.
SPEC_FIELDS = frozenset({"name", "description", "license", "allowed-tools", "metadata",
                         "compatibility"})


def _check_skill(files: Mapping[str, bytes]) -> Dict[str, Any]:
    """The checks on a skill: the Agent Skills format's rules, this store's limits, and what the
    agent can act on. Warnings are shown on the card and do not block."""
    from agent_runtime.skills import SkillError, _parse_tool_list, parse_frontmatter

    issues: List[Dict[str, str]] = []

    def error(message: str) -> None:
        issues.append({"level": "error", "message": message})

    def warn(message: str) -> None:
        issues.append({"level": "warning", "message": message})

    result: Dict[str, Any] = {"ok": False, "issues": issues, "name": "", "description": "",
                              "kind": "skill"}
    if len(files) > max_files():
        error(f"the skill has {len(files)} files; the limit is {max_files()}")
    if sum(len(v) for v in files.values()) > max_bytes():
        error(f"the skill is larger than {max_bytes() // (1024 * 1024)} MB")
    skill_md = _skill_md_name(files)
    if skill_md is None:
        error("the skill has no SKILL.md at its top level")
        return result
    raw = files[skill_md]
    if len(raw) > MAX_SKILL_MD_BYTES:
        error(f"SKILL.md is larger than {MAX_SKILL_MD_BYTES // 1024} KB")
        return result
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        error("SKILL.md is not UTF-8 text")
        return result
    try:
        front, body = parse_frontmatter(text, skill_file=Path("SKILL.md"))
    except SkillError as exc:
        error(str(exc).replace(" in SKILL.md", ""))
        return result

    name = str(front.get("name") or "").strip()
    description = str(front.get("description") or "").strip()
    result.update(name=name, description=description, frontmatter=front)
    metadata = front.get("metadata")
    wanted = metadata.get("iguide-format") if isinstance(metadata, dict) else None
    problem = catalogue.format_problem(wanted)
    if problem:
        error(problem)
        return result
    result["format"] = wanted
    if not name:
        error("the front matter has no name")
    elif len(name) > MAX_NAME or not NAME_RE.match(name):
        error(f"the name {name!r} is not valid: up to {MAX_NAME} lowercase letters, digits and "
              "single hyphens, not starting or ending with a hyphen")
    elif name in _builtin_skill_names():
        error(f"{name!r} is the name of a skill this deployment ships; choose another name")
    if not description:
        error("the front matter has no description")
    elif len(description) > MAX_DESCRIPTION:
        error(f"the description has {len(description)} characters; the format allows {MAX_DESCRIPTION}")
    compatibility = front.get("compatibility")
    if compatibility is not None and len(str(compatibility)) > MAX_COMPATIBILITY:
        error(f"compatibility has more than {MAX_COMPATIBILITY} characters")
    if metadata is not None and not (isinstance(metadata, dict)
                                     and all(not isinstance(v, (dict, list)) for v in metadata.values())):
        error("metadata must be a map of names to plain values")
    unknown = sorted(str(k) for k in front if str(k) not in SPEC_FIELDS)
    if unknown:
        warn(f"the front matter has fields the Agent Skills format does not define "
             f"({', '.join(unknown)}); other agents refuse the exported skill. Put them under "
             "metadata, as plain values (tags: a, b)")
    if len(body.splitlines()) > RECOMMENDED_BODY_LINES:
        warn(f"SKILL.md has {len(body.splitlines())} lines of instructions; the format recommends "
             f"under {RECOMMENDED_BODY_LINES}, with detail moved to files under references/")
    tools = _parse_tool_list(front.get("allowed-tools") or front.get("allowed_tools"))
    known = _known_tool_names()
    if tools and known:
        missing = [t for t in tools if t not in known]
        if missing:
            warn("allowed-tools names tools this agent does not have, which are ignored: "
                 + ", ".join(missing[:12]) + ("…" if len(missing) > 12 else ""))
    scripts = sorted(p for p in files if p.startswith("scripts/"))
    if scripts:
        result["scripts"] = scripts
    result["license"] = str(front.get("license") or "").strip()
    result["compatibility"] = str(compatibility or "").strip()
    result["ok"] = not any(i["level"] == "error" for i in issues)
    return result


# --- a script's language, for the card (stage 292) ------------------------------------------
#
# The plan's card shows "each script's language": the person installing a skill decides on what
# the card says will run in their sandbox. Read from the extension, or from a `#!` line when the
# name has none; a script that tells neither is "not recognised", never left out.

_SCRIPT_EXTENSIONS = {
    ".py": "Python", ".sh": "shell", ".bash": "shell", ".zsh": "shell", ".r": "R",
    ".js": "JavaScript", ".mjs": "JavaScript", ".ts": "TypeScript", ".rb": "Ruby", ".pl": "Perl",
    ".jl": "Julia", ".lua": "Lua", ".sql": "SQL", ".ps1": "PowerShell", ".ipynb": "Jupyter notebook",
}
_SHEBANG_LANGUAGES = (("python", "Python"), ("rscript", "R"), ("bash", "shell"), ("zsh", "shell"),
                      ("node", "JavaScript"), ("ruby", "Ruby"), ("perl", "Perl"), ("julia", "Julia"))


def script_language(path: str, head: bytes = b"") -> str:
    name = path.rsplit("/", 1)[-1]
    if "." in name:
        language = _SCRIPT_EXTENSIONS.get("." + name.rsplit(".", 1)[-1].lower())
        if language:
            return language
    first = head.split(b"\n", 1)[0].decode("utf-8", "replace").strip().lower() if head else ""
    if first.startswith("#!"):
        for needle, language in _SHEBANG_LANGUAGES:
            if needle in first:
                return language
        if first.split()[0].endswith("/sh") or first.endswith(" sh"):
            return "shell"
    return "not recognised"


def _is_script(path: str) -> bool:
    return path.startswith("scripts/") and not path.endswith("/")


def _file_entry(path: str, content: bytes) -> Dict[str, Any]:
    entry: Dict[str, Any] = {"path": path, "bytes": len(content)}
    if _is_script(path):
        entry["language"] = script_language(path, content[:200])
    return entry


def _with_language(entry: Mapping[str, Any]) -> Dict[str, Any]:
    """A record stored before stage 292 has no language; the name still gives most of them."""
    out = dict(entry)
    if _is_script(str(out.get("path") or "")) and not out.get("language"):
        out["language"] = script_language(str(out["path"]))
    return out


# --- who may see what ------------------------------------------------------------------------

def _uid(user: Any) -> Optional[str]:
    value = getattr(user, "id", None)
    return str(value) if value else None


def _require_user(user: Any, right: str = "") -> str:
    uid = _uid(user)
    if not uid:
        raise SignInRequired("sign in to keep skills")
    if right and not access.may(user, right):
        raise NotOpen(access.refusal(right))
    return uid


def _is_owner(record: Mapping[str, Any], user: Any) -> bool:
    uid = _uid(user)
    return bool(uid) and record.get("owner_id") == uid


def _shared_list(user_id: str) -> List[Dict[str, Any]]:
    value = _read_json(_dir("shared") / f"{_digest(user_id)}.json", [])
    return [e for e in value if isinstance(e, dict)] if isinstance(value, list) else []


def _reached_by_link(record: Mapping[str, Any], user: Any) -> bool:
    token = record.get("share_token")
    uid = _uid(user)
    if not token or not uid:
        return False
    return any(e.get("id") == record.get("id") and secrets.compare_digest(str(e.get("token") or ""), token)
               for e in _shared_list(uid))


def _withheld(record: Mapping[str, Any]) -> bool:
    """Its owner's alone, whoever it was shared with: a moderator took it down, or sharing is off here."""
    return bool(record.get("taken_down")) or access.off("share")


#: Listed or not, nobody but its owner sees a tool while sharing is off (``_withheld``).
LISTED_WITHOUT_SHARING = False


def _can_view(record: Mapping[str, Any], user: Any) -> bool:
    """Whether *user* may see it, and have it in their turns. A moderator can try what waits for them."""
    if _is_owner(record, user):
        return True
    if _withheld(record):
        return False
    return (bool(record.get("public")) or _reached_by_link(record, user)
            or (bool(record.get("asked")) and catalogue.is_moderator(user)))


def _shown(record: Dict[str, Any], user: Any, version: Any = None) -> Dict[str, Any]:
    entry = _install_of(_uid(user) or "", record["id"]) or {}
    return catalogue.shown(record, user, version, installed=entry.get("version"))


def visibility(record: Mapping[str, Any]) -> str:
    if record.get("public"):
        return "public"
    return "link" if record.get("share_token") else "private"


def _owned(skill_id: str, user: Any) -> Dict[str, Any]:
    record = _read_def(skill_id)
    if not _is_owner(record, user):
        raise NotFound("unknown skill")
    return record


def _visible(skill_id: str, user: Any) -> Dict[str, Any]:
    record = _read_def(skill_id)
    if not _can_view(record, user):
        raise NotFound("unknown skill")
    return record


# --- installs -------------------------------------------------------------------------------

def _installs_path(user_id: str) -> Path:
    return _dir("installs") / f"{_digest(user_id)}.json"


def _installs(user_id: str) -> List[Dict[str, Any]]:
    value = _read_json(_installs_path(user_id), [])
    return [e for e in value if isinstance(e, dict) and _ID_RE.match(str(e.get("id") or ""))] \
        if isinstance(value, list) else []


def _save_installs(user_id: str, entries: List[Dict[str, Any]]) -> None:
    _write_json(_installs_path(user_id), entries)


def _install_of(user_id: str, skill_id: str) -> Optional[Dict[str, Any]]:
    return next((e for e in _installs(user_id) if e.get("id") == skill_id), None)


def _active(user_id: str) -> List[Dict[str, Any]]:
    """The installs that join *user_id*'s turns: every install not switched off (stage 185)."""
    return [e for e in _installs(user_id) if not e.get("off")]


def set_on(user: Any, skill_id: str, on: bool) -> Dict[str, Any]:
    """Switch one installed skill, tool or subagent on or off for the caller's own turns, keeping
    the install and its pinned version (stage 185). 409 when it is not installed: installing is
    what puts it in the list a switch belongs to."""
    uid = _require_user(user)
    with _locked():
        record = _visible(skill_id, user)
        entries = _installs(uid)
        entry = next((e for e in entries if e.get("id") == skill_id), None)
        if entry is None:
            raise Conflict(f"{record.get('name')!r} is not installed; install it first")
        if on:
            entry.pop("off", None)
        else:
            entry["off"] = True
        _save_installs(uid, entries)
    return _shown(record, user)


def set_runs_on(user: Any, skill_id: str, where: str) -> Dict[str, Any]:
    """Where an installed tool plugin's calls run for the caller (stage 193.11): ``sandbox``, or a
    runner a reviewed plugin registered (``sandboxed_plugins.register_runner``), such as their own
    JupyterHub server. Only for a plugin the caller wrote: a runner is not the sandbox, and the
    network a plugin declared does not limit it, so someone else's plugin stays in the sandbox.
    Only the user chooses it; the plugin and the agent cannot."""
    from agent_runtime import sandboxed_plugins

    uid = _require_user(user)
    where = str(where or "").strip().lower()
    if where != sandboxed_plugins.SANDBOX and where not in sandboxed_plugins.RUNNERS:
        raise Invalid(f"a plugin runs in {', '.join([sandboxed_plugins.SANDBOX, *sorted(sandboxed_plugins.RUNNERS)])}")
    with _locked():
        record = _visible(skill_id, user)
        entries = _installs(uid)
        entry = next((e for e in entries if e.get("id") == skill_id), None)
        have = _at(record, entry["version"]) if entry else record
        if have.get("kind") != "plugin" or not have.get("tool"):
            raise Invalid(f"{have.get('name')!r} has no tool to run")
        if where != sandboxed_plugins.SANDBOX and not _is_owner(record, user):
            raise Invalid(f"{have.get('name')!r} is someone else's plugin, so it runs in the sandbox, "
                          "where the network it declared is all it reaches")
        if entry is None:
            raise Conflict(f"{have.get('name')!r} is not installed; install it first")
        if where == sandboxed_plugins.SANDBOX:
            entry.pop("runs_on", None)
        else:
            entry["runs_on"] = where
        _save_installs(uid, entries)
    return _shown(record, user)


def set_plugin_hosts(user: Any, skill_id: str, hosts: Any) -> Dict[str, Any]:
    """The hosts an installed tool plugin may reach for the caller beyond their own network list,
    for that plugin only (stage 193.12). Each must be one the plugin declared, and pass the checks
    a host added to the user's network passes (a public name, not blocked by the deployment). It
    never widens the user's level or the deployment's: a grant only names hosts within them."""
    from agent_runtime import compute_env

    uid = _require_user(user)
    if not isinstance(hosts, list):
        raise Invalid("send the list of hosts to allow for this plugin")
    with _locked():
        record = _visible(skill_id, user)
        entries = _installs(uid)
        entry = next((e for e in entries if e.get("id") == skill_id), None)
        have = _at(record, entry["version"]) if entry else record
        declared = _hosts(have)
        if have.get("kind") != "plugin" or not declared:
            raise Invalid(f"{have.get('name')!r} declares no network hosts to allow")
        clean: List[str] = []
        for raw in hosts:
            try:
                host = compute_env.check_host(raw)
            except compute_env.EnvError as exc:
                raise Invalid(str(exc)) from None
            if host not in declared:
                raise Invalid(f"{host} is not a host {have.get('name')!r} declared; it declared "
                              f"{', '.join(declared)}")
            if host not in clean:
                clean.append(host)
        if entry is None:
            raise Conflict(f"{have.get('name')!r} is not installed; install it first")
        if clean:
            entry["allow_hosts"] = sorted(clean)
        else:
            entry.pop("allow_hosts", None)
        _save_installs(uid, entries)
    return _shown(record, user)


# --- the client's view ------------------------------------------------------------------------

def _installed_manifest(record: Mapping[str, Any], install: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    """The manifest of the version *install* pinned, read from that version's own files: an edit
    does not move another user's install, so what the page is handed must not be the record's
    latest. None when it cannot be read."""
    try:
        files = {"plugin.json": (_version_files(record["id"], install.get("version")) / "plugin.json").read_bytes()}
    except (OSError, NotFound):
        return None
    from agent_runtime import sandboxed_plugins

    try:
        return sandboxed_plugins.manifest_of(files)
    except sandboxed_plugins.PluginPackageError:
        return None


def _installed_rules(record: Mapping[str, Any], install: Mapping[str, Any]) -> Optional[List[Dict[str, Any]]]:
    """The layer rules of the version *install* pinned (stage 220), checked again."""
    rules = (_installed_manifest(record, install) or {}).get("layer_rules")
    if rules is None:
        return None
    from agent_runtime import sandboxed_plugins

    problems: List[str] = []
    clean = sandboxed_plugins._check_layer_rules(rules, problems.append)
    return clean if clean and not problems else None


def _installed_panel(record: Mapping[str, Any], install: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    """The panel of the version *install* pinned (stage 222), checked again against that version's
    own tool, since a tool button may run only what that panel declares."""
    m = _installed_manifest(record, install) or {}
    if m.get("panel") is None:
        return None
    from agent_runtime import sandboxed_plugins

    tool = m.get("tool") if isinstance(m.get("tool"), dict) else None
    problems: List[str] = []
    clean = sandboxed_plugins._check_panel(m["panel"], tool, problems.append)
    return clean if clean and not problems else None


def installed_panel(user: Any, skill_id: str) -> Tuple[Dict[str, Any], Dict[str, Any], Optional[Dict[str, Any]]]:
    """``(record, install, panel)`` of a plugin *user* installed and may still see (stage 222): what
    a panel button of theirs may run. NotFound when it is not installed, or no longer visible."""
    uid = _uid(user)
    install = _install_of(uid, skill_id) if uid else None
    if not install:
        raise NotFound(skill_id)
    record = _at(_visible(skill_id, user), install.get("version"))
    if record.get("kind") != "plugin":
        raise NotFound(skill_id)
    return record, install, _installed_panel(record, install)


#: What the card says about a plugin's declared hosts (stage 254).
NETWORK_CARD = ("Its code fetches from these hosts. Installing it allows none of them: it reaches "
                "one only if your network settings already allow it, or after you approve it.")
#: The same where code has no network, so that there is nothing to allow or approve (stage 368).
OFFLINE_CARD = ("Its code fetches from these hosts. Code has no network here, so in the sandbox it reaches "
                "none of them.")


def _network_card() -> str:
    from agent_runtime import compute_env

    return OFFLINE_CARD if compute_env.ceiling() == "off" else NETWORK_CARD


def _hosts(record: Mapping[str, Any]) -> List[str]:
    return list((record.get("network") or {}).get("hosts") or [])


def view(record: Mapping[str, Any], user: Any, *, full: bool = False) -> Dict[str, Any]:
    """What a client is sent, about the version *record* is: ``get`` and ``list_for`` give each caller the
    one they may see. The owner's id never leaves the server (a platform id is a CILogon URL, which
    names a person), and only the owner sees the share token."""
    uid = _uid(user)
    mine = _is_owner(record, user)
    install = _install_of(uid, record["id"]) if uid else None
    version = record.get("version")
    # What someone installed has its own name, tool and hosts, whatever the version shown here has.
    have = record
    if install:
        try:
            have = _at(record, install.get("version"))
        except NotFound:
            pass
    out: Dict[str, Any] = {
        "id": record["id"], "kind": record.get("kind") or "skill", "name": record.get("name"),
        "description": record.get("description"), "author": record.get("author") or "",
        "version": version, "mine": mine, "visibility": visibility(record), "format": record.get("format") or 1,
        "installed": bool(install),
        # Installed and switched on for the caller's turns (stage 185); false when not installed.
        "on": bool(install) and not install.get("off") and _may_run(record, user, install),
        "installedVersion": (install or {}).get("version"),
        "updateAvailable": bool(install) and install.get("version") != version,
        "files": [_with_language(f) for f in record.get("files") or []], "bytes": record.get("bytes") or 0,
        "license": record.get("license") or "", "compatibility": record.get("compatibility") or "",
        "issues": record.get("issues") or [], "source": record.get("source") or {"kind": "upload"},
        "createdAt": record.get("created_at"), "updatedAt": record.get("updated_at"),
    }
    if have.get("name") != record.get("name"):
        out["installedAs"] = have.get("name")
    if install and not _may_run(record, user, install):
        out["stopped"] = True
    if catalogue.format_problem(record.get("format")):
        out["problem"] = catalogue.format_problem(record.get("format"))
    if mine:
        out["shareToken"] = record.get("share_token")
        out["takenDown"] = bool(record.get("taken_down"))
        out["listing"] = catalogue.standing(record)
    else:
        out["reviewed"] = catalogue.approved(record, version)
        if uid:
            out["reportedByMe"] = catalogue.reported_by(user, record["id"])
    if out["kind"] == "agent":
        out["agent"] = record.get("agent") or {}
        out["draft"] = bool(record.get("draft"))
    if out["kind"] == "plugin":
        out["tool"] = record.get("tool") or ""
        if out["tool"]:
            # Where its calls run for this caller (stage 193.11), and where they could: elsewhere
            # than the sandbox only for the caller's own plugin.
            from agent_runtime import sandboxed_plugins

            out["runsOn"] = (install or {}).get("runs_on") or sandboxed_plugins.SANDBOX
            out["runsOnChoices"] = (sandboxed_plugins.runners_available(user) if mine
                                    else [sandboxed_plugins.SANDBOX])
        out["verification"] = record.get("verification") or {}
        out["draft"] = bool(record.get("draft"))
        out["hooks"] = record.get("hooks") or {}
        out["provenance"] = record.get("provenance") or {}
        rules = _installed_rules(record, install) if install else record.get("layer_rules")
        if rules:
            out["layerRules"] = rules
        # A panel (stage 222): the installed version's for someone who installed it, since its
        # tool buttons run only what that version declares; else the record's, for the card.
        panel = _installed_panel(record, install) if install else record.get("panel")
        if panel:
            out["panel"] = panel
        if record.get("agents"):
            out["agents"] = record["agents"]
        if record.get("skills"):
            out["skills"] = record["skills"]
        if record.get("network") or have.get("network"):
            out["network"] = {"hosts": _hosts(record), "allows": _network_card()}
            if install:
                # For the plugin's settings page (stage 193.12): the hosts of the version they installed,
                # which can be others, their grants for it and what each host reaches now.
                from agent_runtime.sandboxed_plugins import run_network

                grants = list(install.get("allow_hosts") or [])
                out["network"].update(installed=_hosts(have), allowed=grants)
                try:
                    out["network"]["status"] = run_network({"network": have.get("network") or {}}, grants)[1]
                except Exception:  # noqa: BLE001 - the page can show the hosts without it
                    logger.debug("network status for %s", record.get("id"), exc_info=True)
        # A row opens the view of what is installed; in full, the item is read at the version shown.
        v = (record if full else have).get("view")
        if v:
            from agent_runtime.sandboxed_plugins import VIEW_CAPABILITIES

            # Each capability with the words for it, so the card says what installing allows.
            out["view"] = {"title": v.get("title") or "", "entry": v.get("entry") or "",
                           "capabilities": [{"id": c, "allows": VIEW_CAPABILITIES.get(c, c)}
                                            for c in v.get("capabilities") or []]}
            # Stage 297: whose browser the page may run in. Its author's always, and anyone else's
            # only at a version a moderator approved.
            if not mine:
                out["view"]["held"] = bool(install) and not catalogue.approved(record, install.get("version"))
    if full:
        try:
            out["skillMd"] = _skill_md_text(record["id"], version)
        except NotFound:
            out["skillMd"] = ""
        if out["kind"] == "plugin":
            # What will run, shown whole before anyone installs it (plan: the card shows the code).
            base = _version_files(record["id"], version)
            out["entry"] = record.get("entry") or "tool.py"
            for key, rel in (("pluginJson", "plugin.json"), ("entrySource", out["entry"]),
                             ("testsJson", "tests.json"),
                             ("viewSource", (record.get("view") or {}).get("entry") or "")):
                if not rel:
                    continue
                target = (base / rel).resolve()
                out[key] = target.read_text(encoding="utf-8", errors="replace") \
                    if base.resolve() in target.parents and target.is_file() else ""
    return out


def _skill_md_text(skill_id: str, version: str) -> str:
    found = {c.name.lower(): c for c in _version_files(skill_id, version).iterdir() if c.is_file()}
    for wanted in ("skill.md", AGENT_FILE.lower()):
        if wanted in found:
            return found[wanted].read_text(encoding="utf-8")
    raise NotFound("unknown skill version")


# --- writing --------------------------------------------------------------------------------

def _store_version(skill_id: str, name: str, files: Mapping[str, bytes]) -> str:
    version = content_version(files)
    target = _version_dir(skill_id, version) / name
    if target.is_dir():
        return version
    tmp = target.parent.with_name(f".{version}.{os.getpid()}.tmp")
    if tmp.exists():
        shutil.rmtree(tmp)
    for path, content in files.items():
        dest = (tmp / name / path).resolve()
        if (tmp / name).resolve() not in dest.parents:
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(content)
    target.parent.parent.mkdir(parents=True, exist_ok=True)
    os.replace(tmp, target.parent)
    return version


def _referenced_versions(skill_id: str) -> set:
    refs = set()
    for path in _dir("installs").glob("*.json"):
        for entry in _read_json(path, []) if path.is_file() else []:
            if isinstance(entry, dict) and entry.get("id") == skill_id:
                refs.add(entry.get("version"))
    return refs


def _prune_versions(record: Mapping[str, Any]) -> None:
    """Keep the latest version, the one that is listed, the one that waits, and all that someone installed."""
    keep = {record.get("version"), catalogue.listed_version(record), catalogue.waiting(record),
            *_referenced_versions(record["id"])}
    base = _root() / "versions" / record["id"]
    for child in base.iterdir() if base.is_dir() else []:
        if child.is_dir() and _VERSION_RE.match(child.name) and child.name not in keep:
            shutil.rmtree(child, ignore_errors=True)


def _apply(record: Dict[str, Any], checked: Mapping[str, Any], files: Mapping[str, bytes],
           version: str) -> None:
    record["kind"] = checked.get("kind") or "skill"
    record["format"] = int(checked.get("format") or 1)
    if record["kind"] == "plugin":
        record["tool"] = (checked.get("tool") or {}).get("name") or ""
        record["entry"] = checked.get("entry") or "tool.py"
        record["hooks"] = dict(checked.get("hooks") or {})
        record["provenance"] = dict(checked.get("provenance") or {})
        # A view (stage 139): its title and what it may ask the page to do. The page itself is
        # served only to someone who installed the plugin (`view_page`).
        record["view"] = dict(checked["view"]) if checked.get("view") else None
        # Layer rules (stage 220): data the map applies, read again from the installed version's
        # manifest for the page (`_installed_rules`); kept here for the card.
        record["layer_rules"] = list(checked["layer_rules"]) if checked.get("layer_rules") else None
        # A panel (stage 222): data the page draws; served from the installed version's manifest.
        record["panel"] = dict(checked["panel"]) if checked.get("panel") else None
        # Definitions it carries (stage 234), for the card; a turn reads them from the installed
        # version's files (`installed_agents`, `installed_roots`).
        record["agents"] = list(checked.get("agents") or [])
        record["skills"] = list(checked.get("skills") or [])
        # The hosts its code fetches from (stage 254), for the card: declared, never granted.
        record["network"] = dict(checked["network"]) if checked.get("network") else None
    if record["kind"] == "agent":
        spec = checked.get("agent") or {}
        record["agent"] = {"tools": spec.get("tools"), "max_steps": spec.get("max_steps")}
    record.update(
        name=checked["name"], description=checked["description"], version=version,
        files=[_file_entry(p, files[p]) for p in sorted(files)],
        bytes=sum(len(c) for c in files.values()), issues=checked["issues"],
        license=checked.get("license") or "", compatibility=checked.get("compatibility") or "",
        updated_at=_now())


def _refuse_unless_ok(checked: Mapping[str, Any]) -> None:
    if not checked["ok"]:
        errors = [i["message"] for i in checked["issues"] if i["level"] == "error"]
        kind = "plugin" if checked.get("kind") == "plugin" else "skill"
        raise Invalid(f"the {kind} did not pass the checks: " + "; ".join(errors), checked["issues"])


def _verify(checked: Mapping[str, Any], files: Mapping[str, bytes], uid: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """A plugin's tests, run by the host in the sandbox before it is kept (stage 121). A failing
    case refuses it with the results. None for a skill, which runs no code."""
    if checked.get("kind") != "plugin":
        return None
    if not checked.get("runs_code", True) and checked.get("view"):
        # A view: a page the host does not run, so there is no test to pass. Grade 3, the
        # grade of something nobody checked a value of.
        return {"grade": 3, "ran_at": _now(), "cases": [], "view_only": True}
    if not checked.get("runs_code", True):
        # Only layer rules (stage 220) or a panel (stage 222): data, every value of which the host
        # read in the checks.
        # Nothing runs, so it is graded as checked values are, and can be listed.
        return {"grade": 2, "ran_at": _now(), "cases": [], "data_only": True}
    from agent_runtime import sandboxed_plugins, turn_control

    try:
        with turn_control.in_own_place(uid):         # up to three minutes of the sandbox (stage 392)
            report = sandboxed_plugins.run_tests(files)
    except turn_control.TooManyTurns as exc:
        raise Busy(str(exc)) from None
    if not report.get("ok"):
        failed = [r for r in report.get("results") or [] if not r.get("ok")]
        issues = [{"level": "error", "message": f"test {r.get('name')}: "
                   + (r.get("error") or json.dumps(r.get("failed"), default=str))[:600]} for r in failed]
        if report.get("error"):
            issues.append({"level": "error", "message": str(report["error"])[:1200]})
        raise Invalid("the plugin's tests did not pass when the host ran them", issues)
    out = {"grade": report["grade"], "ran_at": _now(),
           "cases": [{"name": r.get("name"), "ok": bool(r.get("ok"))} for r in report["results"]]}
    # Grade 1 (stage 128): a case claims to reproduce a result its source reports, and the host
    # read the source at the declared commit and found it. A false claim refuses the plugin; a
    # source that cannot be reached leaves the claim unchecked and the grade where it was.
    from agent_runtime import plugin_sources

    found = plugin_sources.verify_reproduction(files, checked)
    if found["status"] == "refused":
        raise Invalid("a test's claim to reproduce its source's result did not hold",
                      [{"level": "error", "message": found["reason"]}])
    if found["status"] == "verified":
        out["grade"] = 1
        out["reproduces"] = {**{k: found[k] for k in ("repo", "commit", "paper") if k in found},
                             "claims": found["claims"]}
    elif found["status"] == "unchecked":
        out["reproduction_unchecked"] = found["reason"][:300]
    elif (checked.get("provenance") or {}).get("from") in ("paper", "repository"):
        # Stage 238 (plan: "a paper without available data is graded and labelled as such"). The
        # host cannot tell whether the source's data exists, but it knows no test checks a number
        # the source reports, so the card says the expected values are the author's own.
        source = checked["provenance"]["from"]
        out["not_reproduced"] = (f"No test reproduces a result the {source} reports, so the "
                                 "expected values are the author's own.")
    return out


def create(user: Any, files: Mapping[str, bytes], *, author: str = "",
           source: Optional[Mapping[str, Any]] = None, install: bool = True,
           draft: bool = False) -> Dict[str, Any]:
    """Store a new item for *user*, and install it for them unless ``install`` is False (a draft
    from create mode waits for its owner to read it and install it)."""
    uid = _require_user(user, "create")
    checked = check(files)
    _refuse_unless_ok(checked)

    def room() -> None:
        mine = [r for r in _all_defs() if r.get("owner_id") == uid]
        if len(mine) >= max_skills_per_user():
            raise LimitReached(f"an account keeps at most {max_skills_per_user()} skills")
        if any(r.get("name") == checked["name"] for r in mine):
            raise Conflict(f"you already have a skill named {checked['name']!r}; edit it, or "
                           "give this one another name")

    room()                                           # before its tests run, and again before it is kept
    verification = _verify(checked, files, uid)
    with _locked():
        room()
        skill_id = f"sk_{secrets.token_hex(6)}"
        version = _store_version(skill_id, checked["name"], files)
        # The platform gives a caller an id and a role, not a name, and the id (a CILogon URL)
        # names a person, so it is never shown. The author is a short handle derived from it.
        record: Dict[str, Any] = {"id": skill_id, "owner_id": uid,
                                  "author": str(author or "")[:80] or f"u-{_digest(uid)[:6]}",
                                  "created_at": _now(), "public": False, "share_token": None,
                                  "source": dict(source or {"kind": "upload"})}
        _apply(record, checked, files, version)
        if verification is not None:
            record["verification"] = verification
        if draft:
            record["draft"] = True
        _write_def(record)
        if install:
            entries = [e for e in _installs(uid) if e.get("id") != skill_id]
            entries.append({"id": skill_id, "version": version, "installed_at": _now(), "own": True})
            _save_installs(uid, entries)
    return record


def update(user: Any, skill_id: str, files: Mapping[str, bytes],
           *, source: Optional[Mapping[str, Any]] = None,
           keep_own_install: bool = False) -> Dict[str, Any]:
    """A new version. Installers keep the version they installed; the owner's own install moves
    to the new one, since they made it. A listed skill stays listed at the version that was approved.

    ``keep_own_install`` is for a version the owner did not write themselves (create mode's fix
    to a tool they already installed, stage 139): it is stored as the latest, and the owner's
    install stays where it was until they press Update, which is the approval."""
    uid = _require_user(user, "create")
    checked = check(files)
    _refuse_unless_ok(checked)
    _owned(skill_id, user)
    verification = _verify(checked, files, uid)
    with _locked():
        record = _owned(skill_id, user)
        if checked["name"] != record.get("name") and any(
                r.get("owner_id") == uid and r.get("name") == checked["name"] and r["id"] != skill_id
                for r in _all_defs()):
            raise Conflict(f"you already have a skill named {checked['name']!r}")
        version = _store_version(skill_id, checked["name"], files)
        _keep_fields(record)
        if record.get("public"):
            record["listed_version"] = catalogue.listed_version(record)
        # Nothing of the version it replaces, but for where its files come from unless that is new too.
        record = {k: v for k, v in record.items() if k not in _VERSION_FIELDS or k == "source"}
        _apply(record, checked, files, version)
        if verification is not None:
            record["verification"] = verification
        if source:
            record["source"] = dict(source)
        _write_def(record)
        if not keep_own_install:
            entries = _installs(uid)
            for entry in entries:
                if entry.get("id") == skill_id and entry.get("own"):
                    entry["version"] = version
            _save_installs(uid, entries)
        _prune_versions(record)
    return record


def delete(user: Any, skill_id: str) -> None:
    """Remove a skill. Every installer loses it from their next turn."""
    with _locked():
        record = _owned(skill_id, user)
        _def_path(record["id"]).unlink(missing_ok=True)
        catalogue.forget(record["id"])
        shutil.rmtree(_root() / "versions" / record["id"], ignore_errors=True)
        uid = _uid(user)
        if uid:
            _save_installs(uid, [e for e in _installs(uid) if e.get("id") != skill_id])


def get(user: Any, skill_id: str, version: Any = None) -> Dict[str, Any]:
    """An item as the caller may see it: at the version they are shown, or at *version* where they may read
    that one (``catalogue.shown``). A moderator also reads what was reported and what was taken down."""
    record = _read_def(skill_id)
    if not _can_view(record, user) and not catalogue.moderator_may_read(record, user):
        raise NotFound("unknown skill")
    return _shown(record, user, version)


def file_bytes(user: Any, skill_id: str, path: str, version: Optional[str] = None) -> bytes:
    """One file of a skill the caller can see, for reading before installing."""
    record = get(user, skill_id, version)
    clean = _clean_path(path)
    if clean is None:
        raise NotFound("unknown file")
    base = _version_files(skill_id, record["version"]).resolve()
    target = (base / clean).resolve()
    if base not in target.parents or not target.is_file():
        raise NotFound("unknown file")
    return target.read_bytes()


def export_zip(user: Any, skill_id: str, version: Optional[str] = None) -> Tuple[str, bytes]:
    """The skill as a zip of its directory, the layout other agents read."""
    record = get(user, skill_id, version)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for path, content in _read_files(skill_id, record["version"]).items():
            archive.writestr(f"{record['name']}/{path}", content)
    return f"{record['name']}.zip", buffer.getvalue()


def list_for(user: Any) -> Dict[str, List[Dict[str, Any]]]:
    """``mine``, ``installed`` (others' skills this user installed) and ``market`` (listed skills
    of others), each at the version the caller is shown. A caller with no identity sees the market only."""
    uid = _uid(user)
    records = _all_defs()
    installed_ids = {e.get("id") for e in _installs(uid)} if uid else set()
    mine = [r for r in records if uid and r.get("owner_id") == uid]
    installed = [_shown(r, user) for r in records if r["id"] in installed_ids and r.get("owner_id") != uid
                 and _can_view(r, user)]
    market = [_shown(r, user) for r in records if r.get("public") and not _withheld(r) and r.get("owner_id") != uid]
    return {"mine": mine, "installed": installed, "market": market}


def lost(user: Any) -> List[Dict[str, Any]]:
    """What *user* installed and can have no more, by the name they knew it by, so that a tool does not
    leave their turns without a word. Nothing else of it is theirs to read now."""
    uid, out = _uid(user), []
    for entry in _installs(uid) if uid else ():
        name, record = entry.get("name"), {}
        try:
            record = _read_def(entry["id"])
            if _can_view(record, user):
                continue
            name = name or _at(record, entry.get("version")).get("name")
        except NotFound:
            pass        # its owner deleted it
        if name:
            out.append({"id": entry["id"], "name": name, "takenDown": bool(record.get("taken_down"))})
    return out


def install(user: Any, skill_id: str, version: Optional[str] = None) -> Dict[str, Any]:
    """Install a skill the caller can see, pinned to the version they are shown, or to *version* where they
    may read that one."""
    uid = _require_user(user)
    with _locked():
        record = _shown(_visible(skill_id, user), user, version)
        others = [r for r, _, _ in _installed(user, off=True) if r["id"] != skill_id]
        if record.get("name") in {r.get("name") for r in others}:
            raise Conflict(f"you already have a skill named {record['name']!r} installed; "
                           "uninstall it first")
        if record.get("name") in _builtin_skill_names():
            raise Conflict(f"{record['name']!r} is the name of a skill this deployment ships")
        if record.get("kind") == "agent" and record.get("name") in _builtin_agent_names():
            raise Conflict(f"{record['name']!r} is the name of a subagent this deployment ships")
        if record.get("kind") == "plugin" and record.get("tool") in {r.get("tool") for r in others if r.get("tool")}:
            raise Conflict(f"you already have a plugin whose tool is named {record['tool']!r} "
                           "installed; uninstall it first")
        previous = _install_of(uid, skill_id) or {}
        entries = [e for e in _installs(uid) if e.get("id") != skill_id]
        entry = {"id": skill_id, "name": record.get("name"), "version": record["version"], "installed_at": _now(),
                 "own": _is_owner(record, user)}
        if previous.get("off"):
            entry["off"] = True  # an update moves the version, not the user's switch (stage 185)
        entries.append(entry)
        _save_installs(uid, entries)
        if record.get("draft") and _is_owner(record, user):
            # The owner read the draft create mode submitted and installed it: that is the approval.
            _write_def({**_read_def(skill_id), "draft": False})
            record = {**record, "draft": False}
    return record


def uninstall(user: Any, skill_id: str) -> None:
    uid = _require_user(user)
    with _locked():
        _save_installs(uid, [e for e in _installs(uid) if e.get("id") != skill_id])
        try:
            record = _read_def(skill_id)
        except NotFound:
            return
        _prune_versions(record)


VIEW_HELD = ("this plugin's view is a page its author wrote, which would run in your browser. It "
             "opens for someone else only at a version a moderator approved, and the version you "
             "installed has not been approved yet. Its tools work meanwhile")


def view_page(user: Any, skill_id: str, version: Any = None) -> Dict[str, Any]:
    """The page of a plugin's view: ``{title, capabilities, html, version, preview, review}``, read from
    its own manifest. Its author opens it at any version; anyone else who installed it, only at a
    version a moderator approved (``VIEW_HELD``, stage 297); a moderator opens the one they decide about.

    Installed, it is the version the caller installed. Not installed, the author gets their latest
    version marked ``preview`` (stage 167; decided 2026-12-02): a page create mode just wrote can
    be looked at before installing it, which is the approval, instead of after. The page runs in
    the same frame either way, with only the capabilities its manifest declares, and an author
    previews only their own work."""
    uid = _require_user(user)
    with _locked():
        record = get(user, skill_id, version)
        installed = (_install_of(uid, skill_id) or {}).get("version")
        review = False
        if _is_owner(record, user):
            version = version or installed
        elif installed and version in (None, installed) and catalogue.approved(record, installed):
            version = installed
        elif catalogue.moderator_may_read(record, user, record["version"]):
            version, review = record["version"], True
        else:
            raise NotFound(VIEW_HELD if installed else "this plugin has no view you can open")
        files = _read_files(skill_id, version or record["version"])
        record = _at(record, version or record["version"])
    from agent_runtime import sandboxed_plugins

    found = sandboxed_plugins.view_of(files)
    if found is None:
        raise NotFound("this version of the plugin has no view")
    return {"id": skill_id, "name": record.get("name"), "version": record["version"],
            "title": found["title"], "capabilities": found["capabilities"], "html": found["html"],
            "preview": not installed and not review, "review": review}


def _unlicensed_repo_copy(record: Mapping[str, Any]) -> bool:
    """A skill fetched from a repository with no licence, which says nothing about a licence of its
    own. It may be kept and used privately, but not shared: the plan takes only openly licensed
    text, and a public repository is not the same as a licence to republish it."""
    source = record.get("source") or {}
    if source.get("derived"):
        # Written from a repository's code (create mode, stage 128). The licence that matters is the
        # repository's, as the host read it, whatever the plugin's own manifest says.
        return not source.get("license")
    if source.get("kind") != "github":
        return False
    # An open licence, from the repository, the skill's own licence file, or its front matter
    # (stage 257). Before, any words counted: anthropics/skills' document skills say
    # "Proprietary. LICENSE.txt has complete terms" in their front matter, and GitHub reports a
    # licence file it cannot identify as NOASSERTION; either made a copy shareable.
    from agent_runtime.skill_sources import is_open_license

    return not (is_open_license(source.get("license")) or is_open_license(record.get("license")))


UNLICENSED = ("this came from a repository with no licence the host recognises as open (and, for "
              "a skill, neither its own licence file nor its SKILL.md names one), so it can be kept "
              "and used privately but not shared or listed")


def share(user: Any, skill_id: str, *, rotate: bool = False) -> str:
    _require_user(user, "share")
    with _locked():
        record = _owned(skill_id, user)
        if _unlicensed_repo_copy(record):
            raise Invalid(UNLICENSED)
        if rotate or not record.get("share_token"):
            record["share_token"] = secrets.token_urlsafe(18)
            _write_def(record)
        return record["share_token"]


def unshare(user: Any, skill_id: str) -> None:
    """Revoke the link: everyone it reached loses the skill, installed or not."""
    with _locked():
        record = _owned(skill_id, user)
        record["share_token"] = None
        _write_def(record)


def open_shared(user: Any, token: str) -> Dict[str, Any]:
    uid = _require_user(user)
    token = str(token or "").strip()
    with _locked():
        for record in _all_defs():
            if record.get("share_token") and secrets.compare_digest(record["share_token"], token):
                if _withheld(record) and not _is_owner(record, user):
                    break
                entries = [e for e in _shared_list(uid) if e.get("id") != record["id"]]
                entries.append({"id": record["id"], "token": token, "opened_at": _now()})
                _write_json(_dir("shared") / f"{_digest(uid)}.json", entries)
                return record
    raise NotFound("unknown or revoked link")


#: Why a plugin whose tests check no value cannot be listed. A plugin that is only a view runs no
#: code to test, so a moderator's review is its check and `view_only` is exempt.
GRADE3_NOT_LISTABLE = ("a plugin whose tests check no value (grade 3) can be kept and used, "
                       "but not listed; add an expected value to a test")


def _check_listable(record: Dict[str, Any]) -> None:
    """Refuse with ``Invalid`` a version that the host's checks do not let everyone have. They run when its
    owner asks for the listing, and again when a moderator approves it."""
    _refuse_unless_ok(check(_read_files(record["id"], record["version"])))
    if _unlicensed_repo_copy(record):
        raise Invalid(UNLICENSED)
    tests = record.get("verification") or {}
    if record.get("kind") == "plugin" and tests.get("grade") not in (1, 2) and not tests.get("view_only"):
        raise Invalid(GRADE3_NOT_LISTABLE)


# --- a GitHub repository as the source (stage 116) ------------------------------------------

def create_from_github(user: Any, url: str, *, path: str = "", ref: str = "") -> Dict[str, Any]:
    """Fetch one skill from a repository at the commit its ref names now, and store it pinned to
    that commit. The repository link is provenance, not authorship: the owner is the user who
    fetched it."""
    from agent_runtime import skill_sources

    _require_user(user, "create")
    fetched = skill_sources.fetch_skill(skill_sources.parse_repo(url, path=path, ref=ref))
    return create(user, fetched.files, source=fetched.source())


def _github_source(record: Mapping[str, Any]) -> Dict[str, Any]:
    source = dict(record.get("source") or {})
    if source.get("kind") != "github":
        raise Invalid("this skill was not fetched from a repository")
    return source


def github_check(user: Any, skill_id: str) -> Dict[str, Any]:
    """Whether the repository has a newer version of the skill. Nothing changes: a newer commit
    is offered, never applied, and a skill fetched at a fixed commit has no newer one."""
    from agent_runtime import skill_sources

    record = _owned(skill_id, user)
    source = _github_source(record)
    repo = skill_sources.parse_repo(source["repo"], path=source.get("path") or "",
                                    ref=source.get("ref") or "")
    current = str(source.get("commit") or "")
    if repo.ref and re.fullmatch(r"[0-9a-f]{40}", repo.ref):
        return {"current": current, "latest": current, "changed": False,
                "note": "fetched at a fixed commit, so there is nothing newer to offer"}
    latest = skill_sources.resolve_commit(repo)
    if latest == current:
        return {"current": current, "latest": latest, "changed": False}
    fetched = skill_sources.fetch_skill(repo)
    version = content_version(fetched.files)
    return {"current": current, "latest": fetched.commit, "version": version,
            "changed": version != record.get("version"),
            "url": fetched.repo.web_url(fetched.commit)}


def github_update(user: Any, skill_id: str) -> Dict[str, Any]:
    """Take the repository's current version as a new version of the skill. Installers keep the
    version they installed until they install again, as with any edit."""
    from agent_runtime import skill_sources

    record = _owned(skill_id, user)
    source = _github_source(record)
    repo = skill_sources.parse_repo(source["repo"], path=source.get("path") or "",
                                    ref=source.get("ref") or "")
    fetched = skill_sources.fetch_skill(repo)
    return update(user, skill_id, fetched.files, source=fetched.source())


# --- what a turn loads ----------------------------------------------------------------------

def _may_run(record: Mapping[str, Any], user: Any, entry: Mapping[str, Any]) -> bool:
    """Whether the version *user* installed may still run for them. Once an item was taken down and restored,
    only what a moderator approved since: the version that was taken down does not come back with the one
    that replaced it."""
    return (not record.get("restored_at") or catalogue.approved(record, entry.get("version"))
            or _is_owner(record, user) or _reached_by_link(record, user))


def _installed(user: Any, *, off: bool = False) -> Iterator[Tuple[Dict[str, Any], Dict[str, Any], Path]]:
    """What *user* installed and may still have, as ``(record, install, directory)`` of the version they
    installed; with *off*, also what they switched off. Visibility is checked here, at the turn."""
    uid = _uid(user)
    for entry in (_installs(uid) if off else _active(uid)) if uid else ():
        try:
            record = _visible(entry["id"], user)
            directory = _version_files(entry["id"], entry.get("version"))
            if _may_run(record, user, entry):
                record = _at(record, entry["version"])
                # Kept by a newer release than this one, which would misread it.
                if not catalogue.format_problem(record.get("format")):
                    yield record, entry, directory
        except NotFound:
            continue


def installed_roots(user: Any) -> List[Path]:
    """The skill roots for *user*'s turn: the pinned version of every skill they installed and
    may still see. A root holds one skill directory, which ``SkillRegistry.discover`` reads."""
    roots: List[Path] = []
    for record, _, directory in _installed(user):
        if record.get("kind") != "plugin":
            roots.append(directory.parent)
        elif record.get("skills") and (directory / "skills").is_dir():
            # A plugin's own directory holds no SKILL.md; the skills it carries (stage 234) are
            # one root, which holds only the declared ones (the check refuses any other).
            roots.append(directory / "skills")
    return roots


def installed_agents(user: Any) -> List[Dict[str, Any]]:
    """The subagent definitions *user* installed and may still see, each read from the version they
    installed (stage 130): ``{name, description, instructions, tools, max_steps, author}``. With those a
    tool plugin carries (stage 234)."""
    out: List[Dict[str, Any]] = []
    for record, _, directory in _installed(user):
        if record.get("kind") == "agent":
            found = [(f, {}) for f in directory.iterdir() if f.name.lower() == AGENT_FILE.lower()]
        else:
            found = [(directory / "agents" / str(row.get("name")) / AGENT_FILE, {"plugin": record.get("name") or ""})
                     for row in record.get("agents") or [] if record.get("kind") == "plugin"]
        for path, where in found:
            checked = _check_agent({AGENT_FILE: path.read_bytes()}) if path.is_file() else {"ok": False}
            if checked["ok"]:
                spec = checked["agent"]
                out.append({"name": checked["name"], "description": checked["description"],
                            "instructions": spec["instructions"], "tools": spec["tools"],
                            "max_steps": spec["max_steps"], "author": record.get("author") or "", **where})
    # Of two with one name the first is used: one the user installed for itself, before one a plugin carries.
    return sorted(out, key=lambda found: "plugin" in found)


def has_installed_plugins(user: Any) -> bool:
    """Whether *user* has a tool plugin installed: the user_plugins gate's question, without
    reading any plugin's files."""
    return any(record.get("kind") == "plugin" for record, _, _ in _installed(user))


def installed_plugins(user: Any) -> List[Tuple[Dict[str, Any], Dict[str, bytes]]]:
    """The sandboxed tool plugins *user* installed and may still see, each as the version they
    installed is, with its files (stage 121)."""
    out: List[Tuple[Dict[str, Any], Dict[str, bytes]]] = []
    for record, entry, _ in _installed(user):
        if record.get("kind") != "plugin":
            continue
        # Where the caller chose its calls to run (stage 193.11), on a copy: the record is shared.
        # Asked again here, so a plugin that is no longer the caller's goes back to the sandbox.
        if entry.get("runs_on") and _is_owner(record, user):
            record = {**record, "runs_on": entry["runs_on"]}
        if entry.get("allow_hosts"):
            record = {**record, "allow_hosts": list(entry["allow_hosts"])}
        out.append((record, _read_files(record["id"], entry["version"])))
    return out


__all__ = [
    "installed_plugins",
    "create_from_github", "github_check", "github_update",
    "AGENT_FILE", "Conflict", "Invalid", "LimitReached", "NotFound", "SignInRequired", "SkillStoreError",
    "check", "content_version", "create", "delete", "export_zip", "file_bytes", "files_from_skill_md",
    "files_from_zip", "get", "install", "installed_roots", "limits", "list_for",
    "open_shared", "set_on", "set_plugin_hosts", "set_runs_on", "share", "uninstall", "unshare", "update",
    "view", "visibility",
]
