"""Who may do what in a deployment (architecture stage 365).

Four rights: ``use`` the agent, ``create`` skills, tools and subagents of one's own, ``share`` what one
made, and ``moderate`` what others share. The deployment's profile says which platform role has each of
them (its ``access`` section, ``agent_runtime/plugins/profile.py``), and an admin names the people who have
one without that role: the users invited to a beta, the creators, the moderators. Being named for any of
them includes ``use``. A right that a deployment gives to nobody is off for the people named as well.

A deployment that says nothing is as it was before there was a profile for this: contributors use the
agent, everyone signed in creates and shares, and content moderators moderate.

The people are in the file store and not in the profile, because the repository is public and a platform
id names a person.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, FrozenSet, Iterable, Iterator, List

from agent_runtime import deployment_mode, identity
from agent_runtime.file_store import storage_root
from agent_runtime.plugins.profile import EVERYONE, NOBODY, RIGHTS, WHO, PluginError, Profile

try:
    import fcntl
except ImportError:                      # pragma: no cover - Windows: one process, so the lock is enough
    fcntl = None                         # type: ignore[assignment]

logger = logging.getLogger(__name__)

#: From which role each right comes by itself where the deployment does not say.
DEFAULTS = {"use": identity.DEFAULT_MIN_ROLE, "create": EVERYONE, "share": EVERYONE, "moderate": 3}
WORDS = {"use": "Using the agent", "create": "Making your own skills and tools",
         "share": "Sharing what you made", "moderate": "Reviewing what others share"}

NOTE_CHARS = 500
MAX_ASKING = 200

_LOCK = threading.Lock()


class AccessError(ValueError):
    pass


def limit(right: str) -> int:
    """The role from which ``right`` comes by itself, on the platform's scale, where a lower number is
    more. A setting that is no number gives it to nobody."""
    raw = (os.getenv(RIGHTS[right]) or "").strip()
    try:
        return int(raw) if raw else DEFAULTS[right]
    except ValueError:
        return NOBODY


def roles() -> Dict[str, str]:
    """Who has each right by their role, in the words of the profile."""
    words = {number: word for word, number in WHO.items()}
    return {right: words.get(limit(right)) or f"role {limit(right)}" for right in RIGHTS}


def off(right: str) -> bool:
    """Whether this deployment gives ``right`` to nobody."""
    return limit(right) == NOBODY


def may(user: Any, right: str) -> bool:
    """Whether ``user`` has ``right``, by their role or because an admin named them for it."""
    uid, role, least = getattr(user, "id", None), getattr(user, "role", None), limit(right)
    if not uid or least == NOBODY:
        return False
    # The shared profile of a dev or local run stands for its developers (stage 126).
    if least >= EVERYONE or (right != "moderate" and identity.is_stand_in(user)):
        return True
    return (isinstance(role, int) and role <= least) or right in named(uid)


def check_mode(profile: Profile) -> None:
    """Stop a server whose profile says who may use it, in a mode in which nobody signs in (stage 379): it would
    answer whoever has the API key, or anybody where there is no key. A developer's own machine is theirs to use."""
    use, mode = profile.access.get("use", "everyone"), deployment_mode.current_mode()
    if use != "everyone" and mode not in (deployment_mode.TOKEN, deployment_mode.LOCAL):
        raise PluginError(f"the {profile.name} profile says who may use the agent (access.use: {use}), and in {mode} mode "
                          "nobody signs in. Set AGENT_MODE=token (docs/DEPLOYMENT.md, 12), or AGENT_MODE=local on your "
                          "own machine")


def refusal(right: str) -> str:
    """Why someone does not have ``right``, for them to read."""
    if off(right):
        return f"{WORDS[right]} is switched off here."
    return f"{WORDS[right]} is not open to your account here. An administrator can open it."


def refusals(user: Any) -> Dict[str, Dict[str, Any]]:
    """``{right: {why, ask}}`` for what someone signed in may not do, so that a page can say it, and offer to
    ``ask`` an admin where one could give it."""
    return {right: {"why": refusal(right), "ask": not off(right)} for right in RIGHTS
            if getattr(user, "id", None) and not may(user, right)}


# --- the people an admin named, and those who asked ------------------------------------------------

def _path() -> Path:
    directory = storage_root() / "access"
    directory.mkdir(parents=True, exist_ok=True)
    return directory / "people.json"


def _read() -> Dict[str, Dict[str, Any]]:
    try:
        people = json.loads(_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except ValueError:
        people = None
    if not isinstance(people, dict):
        raise AccessError("The list of people here cannot be read, so nobody on it has access, and it cannot be "
                          "changed. It is access/people.json in the file store.")
    return people


@contextmanager
def _changing() -> Iterator[Dict[str, Dict[str, Any]]]:
    """The people, to change, by one writer at a time. A file that cannot be read stops the change: it
    would replace everyone in it."""
    path = _path()
    with _LOCK, open(path.with_suffix(".lock"), "a+") as lock:
        if fcntl is not None:
            fcntl.flock(lock, fcntl.LOCK_EX)          # let go when the file is closed
        people = _read()
        yield people
        new = path.with_suffix(".new")
        new.write_text(json.dumps(people, indent=2), encoding="utf-8")
        os.replace(new, path)


def _person(uid: str) -> Dict[str, Any]:
    try:
        return _read().get(uid) or {}
    except (OSError, ValueError):
        logger.warning("access: the people named here could not be read, so nobody is", exc_info=True)
        return {}


def named(uid: str) -> FrozenSet[str]:
    """What an admin named this person for."""
    return frozenset(r for r in _person(uid).get("rights") or () if r in RIGHTS)


def asked(uid: Any) -> str:
    """The right this person asked for and has no answer about yet, or nothing."""
    return str((_person(str(uid)).get("asked") or {}).get("right") or "") if uid else ""


def people() -> List[Dict[str, Any]]:
    """For an admin: who asked for something, the longest waiting first, then who is named."""
    rows = [{"id": uid, "rights": sorted(p.get("rights") or []), "note": p.get("note") or "",
             "at": p.get("at"), "asked": p.get("asked")} for uid, p in _read().items()]
    return sorted(rows, key=lambda p: (not p["asked"], (p["asked"] or {}).get("at") or 0, p["note"].lower(), p["id"]))


def _note(text: Any) -> str:
    return " ".join(str(text or "").split())[:NOTE_CHARS]


def ask(user: Any, right: Any = "use", note: Any = "") -> None:
    """Someone signed in asks for ``right``. A person has one request: a second replaces it."""
    if right not in RIGHTS or off(right):
        raise AccessError(refusal(right) if right in RIGHTS else f"rights are {', '.join(RIGHTS)}")
    with _changing() as people:
        if sum(1 for uid, p in people.items() if p.get("asked") and uid != user.id) >= MAX_ASKING:
            raise AccessError("Too many people are waiting for an answer already. Try again in a few days.")
        people.setdefault(user.id, {})["asked"] = {"right": right, "note": _note(note), "at": time.time(),
                                                   "role": user.role}


def name(uid: Any, rights: Iterable[Any], note: Any = "", by: str = "") -> None:
    """An admin names a person for ``rights``, any of which includes the use of the agent. That answers what
    they asked. No right at all takes the person off the list."""
    uid, rights = str(uid or "").strip(), [str(r) for r in rights]
    if not uid:
        raise AccessError("Say whose account it is: the id is on the card that the person sees.")
    if any(r not in RIGHTS for r in rights):
        raise AccessError(f"rights are {', '.join(RIGHTS)}")
    with _changing() as people:
        people.pop(uid, None)
        if rights:
            people[uid] = {"rights": sorted({*rights, "use"}), "note": _note(note), "at": time.time(), "by": by}


__all__ = ["AccessError", "DEFAULTS", "ask", "asked", "check_mode", "limit", "may", "name", "named", "off", "people",
           "refusal", "refusals", "roles"]
