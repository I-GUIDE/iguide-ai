"""The conversation's code runs on the user's JupyterHub instead of the sandbox (stage 193.9).

The user chooses it for a conversation with a toggle on the composer, which sends ``codeOnHub``
with each turn; the agent cannot choose it. While it is on:

- ``execute_code`` is left out of the turn (``restrict``), and ``hub_run_code`` is bound;
- ``hub_run_code`` puts the files the code names (working-directory and conversation files, as
  ``notebook_test_on_platform`` stages them) in the conversation's folder on the hub,
  ``iguide-agent/<conversation>/``, the folder a notebook's hub kernel starts in (193.3), writes
  the code there as ``agent_run.py``, and runs it with ``hub_shell``'s runner: as the user, with the
  hub's packages, files and network, stopped at the time limit;
- what the run made or changed in that folder is copied back into the working directory and
  offered as downloads, so the map tools and the Downloads panel see it as they see a sandbox
  run's outputs.

Every run asks the user first (the plugin's ``before_tool``): the code was written by a model that
may have read untrusted text, and on the hub it reaches the user's files and the network, which
the sandbox does not. The one exception is the user's own choice: in a conversation where they
turned on auto approval's bypass level, a run its code check passes goes without the card (stage
332, ``auto_approve.code_check``). The ask carries the kind ``hub_run_code`` for that.
"""
from __future__ import annotations

import contextvars
import re
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

from .hub import Hub, HubError
from .hub_files import HubFilesError, _parents
from .hub_kernel import FOLDER
from .hub_project import shell

TOOL = "hub_run_code"
FIELDS = frozenset({"codeOnHub", "code_on_hub"})
SCRIPT = "agent_run.py"
RUN_SECONDS = 300
MAX_SECONDS = 1800
BACK_MB = 50                   # what is copied back from one run, all files together
WALK_LIMIT = 2000              # entries looked at for what a run changed

_ON: contextvars.ContextVar[bool] = contextvars.ContextVar("code_on_hub", default=False)


def read_request(body: Mapping[str, Any]) -> Mapping[str, Any]:
    for name in FIELDS:
        if body.get(name) is True:
            return {"codeOnHub": True}
    return {}


def bind_request(fields: Mapping[str, Any]) -> Any:
    token = _ON.set(fields.get("codeOnHub") is True)
    return lambda: _ON.reset(token)


def on() -> bool:
    """Whether the user chose the hub for this turn's code."""
    return _ON.get()


def folder_for(workspace: Path) -> str:
    return f"{FOLDER}/{Path(workspace).name}"


def _walk(hub: Hub, root: str) -> Dict[str, Tuple[str, int]]:
    """``{path relative to root: (last_modified, size)}`` of the files under ``root``."""
    seen: Dict[str, Tuple[str, int]] = {}
    todo = [root]
    while todo and len(seen) < WALK_LIMIT:
        folder = todo.pop()
        try:
            entries = hub.list_dir(folder)
        except HubError:
            continue
        for e in entries:
            path = str(e.get("path") or "")
            if e.get("type") == "directory":
                todo.append(path)
            elif path.startswith(root + "/"):
                seen[path[len(root) + 1:]] = (str(e.get("last_modified") or ""), int(e.get("size") or 0))
    return seen


def run_code(hub: Hub, session: str, code: str, timeout_seconds: Optional[int] = None,
             input_file_ids: Optional[List[str]] = None) -> Dict[str, Any]:
    from agent_runtime.code_execution import session_workspace_dir
    from agent_runtime.file_store import create_output_file_from_path

    from . import inputs_for

    if not str(code or "").strip():
        raise HubFilesError("there is no code to run")
    ws = session_workspace_dir(session)
    if ws is None:
        raise HubFilesError("this conversation has no working directory")
    root = folder_for(ws)
    seconds = max(5, min(MAX_SECONDS, int(timeout_seconds or RUN_SECONDS)))
    hub.ensure_server()
    _parents(hub, f"{root}/{SCRIPT}")
    files, left_out = inputs_for(code, ws, ws / SCRIPT, input_file_ids)
    for rel, path in files:
        _parents(hub, f"{root}/{rel}")
        hub.put_file(f"{root}/{rel}", path.read_bytes())
    hub.put_file(f"{root}/{SCRIPT}", str(code).encode("utf-8"))
    before = _walk(hub, root)
    ran = shell(hub, f"python {SCRIPT}", root, seconds)
    after = _walk(hub, root)
    # Made or changed by the run: an input sent and left alone has the stamp it had before.
    changed = sorted(rel for rel, stamp in after.items() if rel != SCRIPT and before.get(rel) != stamp)
    outputs: List[Dict[str, Any]] = []
    skipped: List[str] = []
    total = 0
    for rel in changed:
        size = after[rel][1]
        if total + size > BACK_MB * 2 ** 20:
            skipped.append(f"{rel}: over the {BACK_MB} MB one run copies back; hub_fetch copies it")
            continue
        try:
            data = hub.read_file(f"{root}/{rel}")
        except HubError as exc:
            skipped.append(f"{rel}: {exc}")
            continue
        total += len(data)
        dest = (ws / rel).resolve()
        if not str(dest).startswith(str(ws.resolve()) + "/"):
            skipped.append(f"{rel}: outside the working directory")
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        item: Dict[str, Any] = {"path": rel, "size": len(data)}
        try:
            record = create_output_file_from_path(dest, filename=dest.name)
            item.update({k: record[k] for k in ("file_id", "filename", "download_url") if k in record})
        except (OSError, ValueError) as exc:
            item["download_error"] = str(exc)
        outputs.append(item)
    out: Dict[str, Any] = {
        "ok": ran["ok"], "where": f"the user's JupyterHub, in {root}", "exit": ran["exit"],
        "stdout": ran["stdout"], "stderr": ran["stderr"], "inputs_sent": [rel for rel, _ in files],
        "outputs": outputs,
    }
    for key in ("timed_out", "cut"):
        if ran.get(key):
            out[key] = ran[key]
    if left_out or skipped:
        out["not_copied"] = left_out + skipped
    out["note"] = ("Ran on the user's JupyterHub with its packages and network. Files the run made or "
                   "changed were copied into the working directory (outputs); use their file_id as a "
                   "sandbox run's.")
    return out


#: The card shows the whole program up to this many characters (stage 332). It used to show 12
#: lines and "… (N more lines)", which could not be opened, so the user approved code they could
#: not read: where it saved, what it sent. Bypass's check (``auto_approve.code_check.MAX_CHARS``)
#: approves nothing longer, so a program the card cuts is always one the user is asked about.
CARD_CHARS = 40_000


def question(call: Dict[str, Any]) -> Optional[str]:
    if call.get("name") != TOOL:
        return None
    code = str((call.get("args") or {}).get("code") or "").strip("\n")
    shown = code
    if len(code) > CARD_CHARS:
        cut = code[:CARD_CHARS].rsplit("\n", 1)[0]
        shown = cut + f"\n# … {len(code.splitlines()) - len(cut.splitlines())} more lines, not shown"
    # A fence longer than any run of backticks in the code, so the code cannot close it.
    longest = max((len(r) for r in re.findall(r"`+", shown)), default=0)
    fence = "`" * max(3, longest + 1)
    count = len(code.splitlines())
    return ("Run this code on your JupyterHub, as you? It can read and change your hub files and use "
            f"the hub's network. {count} line{'s' if count != 1 else ''}:\n\n{fence}python\n{shown}\n{fence}")


def tool(call_tool: Any) -> Any:
    from langchain_core.tools import StructuredTool

    from agent_runtime.tool_args import accept_null_defaults

    def hub_run_code(code: str, timeout_seconds: int = RUN_SECONDS) -> str:
        return call_tool(TOOL, code=code, timeout_seconds=timeout_seconds)

    return StructuredTool.from_function(
        func=accept_null_defaults(hub_run_code), name=TOOL,
        description=("Run Python code on the user's JupyterHub, where the user chose this conversation's "
                     "code to run: their hub's packages, files and network, as the user. Files in the "
                     "working directory or the conversation that the code names are put beside it; "
                     "files it writes come back into the working directory with a file_id and a "
                     "download, as execute_code's outputs do. Print what the user should see. "
                     f"`timeout_seconds` default {RUN_SECONDS}, at most {MAX_SECONDS}. The user approves "
                     "each run, unless they turned on bypass in this conversation and the code "
                     "passes its check."))
