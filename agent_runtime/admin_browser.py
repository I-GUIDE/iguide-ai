"""A browser for admin mode (architecture stage 350).

A change to the page was graded by ``tsc`` and the page's checks, and neither opens it: a page that
shows nothing at all passes both. The engine that wrote it could not see it either. ``look`` opens a
page that was built (``admin_frontend.build_page``) in headless Chromium, does what it is told to as a
person would, and says in words what is on the screen and what broke. The engine asks for it with the
changed agent behind the page (``admin_ask.ChangedPage``), and the grade with no agent (``opens``).

The page is code that nobody has reviewed. The browser runs as the grade does, in a container of its
own with no network and no secret, and the changed agent's socket is all it can reach. Its image is
the one that opens users' views (``AGENT_VIEW_CHECK_IMAGE``, stage 208). ``local`` uses this Python, in
local mode only.
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence

from agent_runtime import admin_frontend, admin_gate, view_check

SCREEN, PHONE = (1280, 800), (390, 800)
NOT_BUILT, NOT_OPENED = "it does not build", "it could not be opened"
#: How long a step may wait: for the agent's answer, and for anything else.
TURN_S, WAIT_S = 240, 30


def why_not() -> str:
    """Why no page can be opened here, or ``""``."""
    how = view_check.mode()
    if how is None:
        return f"{view_check.ENV} is not set"
    if how == "local":
        return "" if importlib.util.find_spec("playwright") else "Playwright is not installed here"
    return "" if shutil.which("docker") else "Docker is not available where the agent runs"


def container_argv(image: str, name: str, user: str, there: Path, built: Path, agent: Optional[Path]) -> List[str]:
    """``docker run`` for one look: ``there`` holds what to do, ``built`` the page."""
    return [
        "docker", "run", "--rm", "--init", "--name", name, "--label", f"{admin_gate.TREE_LABEL}={there}",
        "--network", "none", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
        "--read-only", "--tmpfs", "/tmp:rw,size=1g", "--pids-limit", "512", "--memory", "2g",
        "--env", "HOME=/tmp", "--user", user, "-v", f"{there}:/look:ro", "-v", f"{built}:/page:ro",
        *(["-v", f"{agent}:/agent.sock:ro"] if agent else []),
        "--entrypoint", "python", image, "/look/run.py", "/look/spec.json",
    ]


def look(built: Path, work: Path, *, agent: Optional[Path] = None, steps: Sequence[Mapping[str, Any]] = (),
         part: str = "", phone: bool = False, tour: bool = False,
         saved: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    """Open the page in ``built``, do ``steps``, and say what is there (``admin_browser_run.main``);
    ``{"error": ...}`` when the browser itself did not get that far. A step's ``attach`` is a file's
    path here. ``tour`` opens every section first. ``saved`` is what the browser remembers of the page."""
    how = view_check.mode()
    there = Path(tempfile.mkdtemp(prefix="look-", dir=str(work)))
    seen = there if how == "local" else Path("/look")
    try:
        shutil.copyfile(Path(__file__).with_name("admin_browser_run.py"), there / "run.py")
        told = []
        for n, step in enumerate(steps):
            step = dict(step)
            if step.get("attach"):
                file = Path(step["attach"])
                (there / str(n)).mkdir()
                shutil.copyfile(file, there / str(n) / file.name)
                step["attach"] = str(seen / str(n) / file.name)
            told.append(step)
        width, height = PHONE if phone else SCREEN
        (there / "spec.json").write_text(json.dumps({
            "page": str(built) if how == "local" else "/page",
            "agent": None if agent is None else str(agent) if how == "local" else "/agent.sock",
            "steps": told, "part": part, "tour": tour, "saved": dict(saved or {}), "width": width, "height": height,
            "turn_s": TURN_S, "wait_s": WAIT_S}), encoding="utf-8")
        for made in (there, *there.rglob("*")):
            os.chmod(made, 0o755 if made.is_dir() else 0o644)
        limit = 90 + sum(TURN_S if "send" in s else WAIT_S for s in told)
        if how == "local":
            argv = [sys.executable, str(there / "run.py"), str(there / "spec.json")]
            code, out, err = admin_gate.run_watched(argv, limit, env=admin_gate.scrubbed_env())
        else:
            # Nobody but its owner may write to the agent's socket.
            owner = os.stat(agent) if agent else None
            user = f"{owner.st_uid}:{owner.st_gid}" if owner else admin_gate.grading_user(there)
            name = f"admin-look-{os.urandom(6).hex()}"
            argv = container_argv(str(how), name, user, there, built, agent)
            code, out, err = admin_gate.run_container(argv, name, limit)
    except subprocess.TimeoutExpired as exc:
        return {"error": f"the browser had not finished after {exc.timeout:.0f} seconds"}
    except OSError as exc:
        return {"error": f"the browser could not be started: {exc}"}
    finally:
        shutil.rmtree(there, ignore_errors=True)
    try:
        return json.loads(out.strip().splitlines()[-1])
    except (IndexError, ValueError):
        return {"error": f"the browser ended with {code}: {err.strip()[-600:]}"}


def _wrong(app: Path, work: Path, runner: Any) -> Dict[str, str]:
    """What is wrong with the page that ``app`` (a frontend folder) makes, each with what was said of it."""
    work.mkdir(parents=True)
    os.chmod(work, 0o755)
    try:
        built = admin_frontend.build_page(app, work, runner)
    except RuntimeError as exc:
        return {NOT_BUILT: str(exc)}
    if why_not():
        return {}
    seen = look(built, work, tour=True)
    if seen.get("error"):                                # a busy machine more often than the page
        seen = look(built, work, tour=True)
    if seen.get("error"):
        return {NOT_OPENED: seen["error"]}
    # What the page prints as an error counts: a plugin of its that does not load is left out with one.
    said = [f"it breaks when it is opened: {e['error']}" + (f" (in {e['in']})" if e["in"] else "") for e in seen["errors"]] \
        + seen["printed"] + [step for step in seen["steps"] if step]
    return dict.fromkeys(said or ([] if seen["shows"].strip() else ["it shows nothing"]), "")


def opens(head: Path, base: Path, work: Path, runner: Any) -> Dict[str, Any]:
    """The grade's look at a changed page: it builds, it opens, it shows an answer, and every section of it
    opens, without an error. No agent is there: the answer is a fixed one (``admin_browser_run.TURN``). What
    is wrong with the ``base``'s page too is not the change's. ``wrong`` and ``on_base_too`` give each fault
    with what was said of it."""
    found = _wrong(head, work / "head", runner)
    known = _wrong(base, work / "base", runner) if found else {}
    new, old = ({what: said[-admin_frontend.TAIL:] for what, said in found.items() if (what in known) is both}
                for both in (False, True))
    return {"ok": not new, "opened": not why_not() and not {NOT_BUILT, NOT_OPENED} & set(found),
            "wrong": new, "on_base_too": old}


__all__ = ["container_argv", "look", "opens", "why_not"]
