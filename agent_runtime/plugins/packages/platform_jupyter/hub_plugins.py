"""A user's own tool plugin, run on their JupyterHub server instead of the sandbox (stage 193.11).

``sandboxed_plugins`` builds one harness per call: the plugin's files, the call's arguments, and a
line of JSON with the result. The sandbox runs it in a container. This runs the same harness on
the caller's hub server, where it has their packages, their files and kernels (a GPU, where the
platform gives one), as them:

1. a folder for the call, ``iguide-agent/<conversation>/plugin-runs/<tool>-<hex>``, gets the
   call's input files under the names the harness opens them by;
2. the plugin's requirements are installed once into ``~/.iguide-agent/plugin-deps/<hash>``
   (``pip install --target``) and put on ``PYTHONPATH``; a set already there is reused;
3. ``python plugin_run.py`` runs in that folder with ``hub_shell``'s runner (a process group, the
   time limit);
4. every file the call made or changed comes back into the working directory and the downloads,
   as the sandbox's artifacts do, so a GeoJSON still reaches the map;
5. the folder is removed, whatever happened.

The user chooses this per plugin, for their own plugins only (``user_skills.set_runs_on``): the
hub is not the sandbox, and the network the plugin declared does not limit it there.
"""
from __future__ import annotations

import hashlib
import secrets
import shlex
from pathlib import Path
from typing import Any, Dict, List, Optional

from agent_runtime import scratch

from .hub import TRANSFER_MB, Hub, HubError, size_text
from .hub_files import _parents
from .hub_kernel import FOLDER
from .hub_project import shell
from .hub_run import _walk

NAME = "hub"
SCRIPT = "plugin_run.py"
DEPS_ROOT = ".iguide-agent/plugin-deps"
BACK_MB = TRANSFER_MB           # 50 MB until stage 335


def available() -> bool:
    """Whether this request's caller can reach a hub: configured, and signed in where the hub is
    reached as each user. Asks nothing of the hub."""
    from . import configured
    from .hub_kernel import allowed

    return configured() and allowed() is None


def _hub() -> Hub:
    from . import NO_SIGN_IN, settings

    got = settings()
    if got is None:
        raise HubError(NO_SIGN_IN)
    return Hub(*got)


def deps_dir(requirements: List[str]) -> str:
    key = hashlib.sha256("\n".join(sorted(requirements)).encode()).hexdigest()[:16]
    return f"$HOME/{DEPS_ROOT}/{key}"


def command(requirements: List[str]) -> str:
    """Install the requirements once (a marker file says the set is complete), then run."""
    if not requirements:
        return f"python {SCRIPT}"
    deps = deps_dir(requirements)
    reqs = " ".join(shlex.quote(r) for r in requirements)
    return (f'D="{deps}"; if [ ! -f "$D/.complete" ]; then rm -rf "$D" && '
            f'python -m pip install --quiet --disable-pip-version-check --target "$D" {reqs} && '
            f'touch "$D/.complete" || exit 97; fi; '
            f'PYTHONPATH="$D${{PYTHONPATH:+:$PYTHONPATH}}" python {SCRIPT}')


def run(code: str, input_files: List[Dict[str, str]], requirements: List[str], session: Optional[str],
        label: str, timeout: int, hub: Optional[Hub] = None) -> Any:
    """``sandboxed_plugins``' runner contract: an ``ExecResult`` with the harness's stdout and the
    files the call made as artifacts."""
    from agent_runtime.code_execution import ExecResult, session_workspace_dir
    from agent_runtime.file_store import create_output_file_from_path

    try:
        hub = hub or _hub()
        hub.ensure_server()
    except HubError as exc:
        return ExecResult(exit_code=None, error=f"your JupyterHub could not be reached: {exc}", backend=NAME)
    ws = session_workspace_dir(session) if session else None
    base = f"{FOLDER}/{ws.name}" if ws is not None else f"{FOLDER}/no-conversation"
    root = f"{base}/plugin-runs/{label}-{secrets.token_hex(4)}"
    artifacts: List[Dict[str, Any]] = []
    try:
        _parents(hub, f"{root}/{SCRIPT}")
        hub.make_dir(root)
        sent = {SCRIPT}
        for spec in input_files or []:
            dest = str(spec.get("dest") or "").strip("/")
            if not dest or ".." in Path(dest).parts:
                continue
            _parents(hub, f"{root}/{dest}")
            hub.put_path(f"{root}/{dest}", spec["source"])
            sent.add(dest)
        hub.put_file(f"{root}/{SCRIPT}", code.encode("utf-8"))
        before, _ = _walk(hub, root)
        ran = shell(hub, command(requirements), root, timeout)
        after, unseen = _walk(hub, root)
        out_dir = (ws / "plugin_out" / label) if ws is not None else Path(scratch.folder("hubplugin-"))
        total = 0
        for rel in sorted(r for r, stamp in after.items() if before.get(r) != stamp and r not in sent):
            size = after[rel][1]
            if total + size > BACK_MB * 2 ** 20:
                unseen.append(f"{rel}: over the {size_text(BACK_MB)} one run copies back")
                continue
            dest = (out_dir / rel).resolve()
            if not str(dest).startswith(str(out_dir.resolve()) + "/"):
                continue
            try:
                total += hub.download(f"{root}/{rel}", dest)
            except HubError as exc:
                unseen.append(f"{rel}: {exc}")
                continue
            rec = create_output_file_from_path(dest, filename=dest.name)
            artifacts.append({"file_id": rec["file_id"], "filename": rec["filename"],
                              "download_url": rec.get("download_url"), "size_bytes": rec.get("size_bytes")})
        error = None
        if ran.get("exit") == 97:
            error = "the plugin's requirements could not be installed on your JupyterHub"
        elif ran.get("timed_out"):
            error = f"the plugin did not finish on your JupyterHub within {timeout} s"
        elif ran.get("exit") not in (0, None):
            error = f"the plugin exited with {ran.get('exit')} on your JupyterHub"
        elif unseen:
            error = f"the plugin ran on your JupyterHub, and what it wrote could not be copied back: {unseen[0]}"
        return ExecResult(exit_code=ran.get("exit"), stdout=ran.get("stdout", ""), stderr=ran.get("stderr", ""),
                          timed_out=bool(ran.get("timed_out")), error=error, artifacts=artifacts, backend=NAME,
                          installed=list(requirements))
    except HubError as exc:
        return ExecResult(exit_code=None, error=f"your JupyterHub refused the run: {exc}", backend=NAME,
                          artifacts=artifacts)
    finally:
        try:
            # The call's folder, then its parents while they are empty: nothing of a call stays.
            shell(hub, f"rm -rf {shlex.quote(root)}; rmdir {shlex.quote(base + '/plugin-runs')} "
                       f"{shlex.quote(base)} {shlex.quote(FOLDER)} 2>/dev/null; true", "", 60, stop=None)
        except Exception:  # noqa: BLE001 - a leftover folder is reported nowhere, but never costs the call
            pass
