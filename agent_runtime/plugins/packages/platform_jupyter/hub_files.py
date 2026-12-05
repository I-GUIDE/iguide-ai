"""The hub account's files, seen from the conversation (stage 193.4).

Two read-only operations, for the agent as tools and for the page as the hub browser's buttons:

- ``hub_files(path)`` lists a folder of the account's home on the hub;
- ``hub_fetch(path)`` copies one file into the conversation: into the working directory under
  ``hub/<its path on the hub>`` (so the notebook tools, the pane and code runs can use it), and
  offered as a download. Nothing on the hub is changed.

The hub is read through the Jupyter contents API of the account's own server, with the plugin's
token (stage 193). Like the hub kernel (193.3), local and dev mode only, until the platform says
how each user's token reaches the agent.
"""
from __future__ import annotations

import json
from pathlib import PurePosixPath
from urllib.parse import quote
from typing import Any, Dict, List, Optional

from .hub import Hub, HubError

LIST_TOOL = "hub_files"
FETCH_TOOL = "hub_fetch"
LOCAL_ROOT = "hub"              # in the working directory: hub/<path on the hub>
LIST_LIMIT = 300
FETCH_MB = 50


class HubFilesError(ValueError):
    """A request about the hub's files that cannot be met, with what to do instead."""


def clean_path(path: Optional[str]) -> str:
    """A path in the account's home: relative, with no ``..``; "" is the home itself."""
    raw = str(path or "").strip().replace("\\", "/").strip("/")
    if not raw:
        return ""
    parts = PurePosixPath(raw).parts
    if any(p in ("..", ".") for p in parts):
        raise HubFilesError(f"{path!r} leaves the home folder; name a path inside it, like 'work/data.csv'")
    return "/".join(parts)


def _entry(e: Dict[str, Any]) -> Dict[str, Any]:
    out = {"name": e.get("name"), "path": e.get("path"), "type": e.get("type")}
    if e.get("type") != "directory" and e.get("size") is not None:
        out["size"] = e["size"]
    if e.get("last_modified"):
        out["modified"] = str(e["last_modified"])[:19]
    return out


def list_folder(hub: Hub, path: Optional[str]) -> Dict[str, Any]:
    folder = clean_path(path)
    hub.ensure_server()
    entries = sorted(hub.list_dir(folder), key=lambda e: (e.get("type") != "directory", str(e.get("name")).lower()))
    out: Dict[str, Any] = {"ok": True, "where": "hub", "path": folder,
                           "entries": [_entry(e) for e in entries[:LIST_LIMIT]]}
    if len(entries) > LIST_LIMIT:
        out["more"] = len(entries) - LIST_LIMIT
    if folder:
        parent = folder.rsplit("/", 1)[0] if "/" in folder else ""
        out["parent"] = parent
    # Where the user opens this folder in JupyterLab, in their own browser and hub sign-in: the
    # hub sends frame-ancestors 'none', so Lab is a new tab, not a frame in the page (stage 193.5).
    out["lab"] = f"{hub.url}/hub/user-redirect/lab/tree/{quote(folder)}"
    return out


def fetch(hub: Hub, session: str, path: Optional[str], replace: bool = False) -> Dict[str, Any]:
    """Copy one hub file into the conversation. A copy fetched before is kept unless ``replace``:
    the pane and the agent may have changed it since."""
    from agent_runtime.code_execution import resolve_workspace_file, session_workspace_dir

    src = clean_path(path)
    if not src:
        raise HubFilesError("name a file on the hub; hub_files lists a folder")
    ws = session_workspace_dir(session)
    if ws is None:
        raise HubFilesError("this conversation has no working directory to copy into")
    dest = resolve_workspace_file(session, f"{LOCAL_ROOT}/{src}")
    rel = dest.relative_to(ws.resolve()).as_posix()
    hub.ensure_server()
    info = hub.stat(src)
    kind = info.get("type")
    if kind == "directory":
        raise HubFilesError(f"{src!r} is a folder; hub_files lists it, and hub_fetch copies one file")
    size = int(info.get("size") or 0)
    if size > FETCH_MB * 2 ** 20:
        raise HubFilesError(f"{src!r} is {size / 2 ** 20:.0f} MB, over the {FETCH_MB} MB a copy may be; "
                            "read it in a cell on the hub kernel instead")
    if dest.exists() and not replace:
        out = {"ok": True, "where": "working directory", "path": rel, "hub_path": src, "type": kind,
               "already_here": True,
               "note": f"{rel} was copied from the hub before and may have been changed here since; "
                       "hub_fetch with replace=true copies the hub's version over it"}
        return _offer(out, dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if kind == "notebook":
        nb = hub.read_notebook(src)
        if not isinstance(nb.get("cells"), list):
            raise HubFilesError(f"{src!r} has no list of cells, so it is not a Jupyter notebook")
        dest.write_text(json.dumps(nb, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    else:
        dest.write_bytes(hub.read_file(src))
    out = {"ok": True, "where": "working directory", "path": rel, "hub_path": src, "type": kind,
           "size": dest.stat().st_size}
    out["note"] = (f"Copied from the hub. notebook_read(path={rel!r}) opens it, and the notebook pane shows it."
                   if kind == "notebook" else
                   f"Copied from the hub; code in the working directory reads it as {rel!r}.")
    return _offer(out, dest)


def _offer(out: Dict[str, Any], dest: Any) -> Dict[str, Any]:
    """The copy as a download: one object naming the same file in all three keys (AGENTS.md, the
    Downloads panel)."""
    from agent_runtime.file_store import create_output_file_from_path

    try:
        # Never overwrite (test_output_overwrite_scope): a copy taken again is a new download.
        record = create_output_file_from_path(dest, filename=dest.name)
        out.update({k: record[k] for k in ("file_id", "filename", "download_url") if k in record})
    except (OSError, ValueError) as exc:
        out["download_error"] = str(exc)
    return out


def run(op: str, hub: Hub, session: str, **args: Any) -> str:
    try:
        got = list_folder(hub, args.get("path")) if op == LIST_TOOL else \
            fetch(hub, session, args.get("path"), bool(args.get("replace")))
    except (HubFilesError, HubError, ValueError, OSError) as exc:
        got = {"ok": False, "error": str(exc)}
    return json.dumps(got, ensure_ascii=False, default=str)


def tools(session: str, hub_factory: Any = None) -> List[Any]:
    from langchain_core.tools import StructuredTool

    from agent_runtime.tool_args import accept_null_defaults

    from . import settings

    def _hub() -> Hub:
        url, user, token = settings()
        return hub_factory(url, user, token) if hub_factory else Hub(url, user, token)

    def hub_files(path: str = "") -> str:
        return run(LIST_TOOL, _hub(), session, path=path)

    def hub_fetch(path: str, replace: bool = False) -> str:
        return run(FETCH_TOOL, _hub(), session, path=path, replace=replace)

    return [
        StructuredTool.from_function(
            func=accept_null_defaults(hub_files), name=LIST_TOOL,
            description=("List a folder of the user's JupyterHub home (`path` relative to it; empty "
                         "for the home itself): each entry's name, path, type (directory, notebook "
                         "or file), size and modification time. Read-only.")),
        StructuredTool.from_function(
            func=accept_null_defaults(hub_fetch), name=FETCH_TOOL,
            description=("Copy one file from the user's JupyterHub home into this conversation: it "
                         "lands in the working directory as hub/<its path>, where notebook_read, "
                         "notebook_execute and code runs use it, and is offered as a download. "
                         "Nothing on the hub changes. A copy made before is kept unless "
                         "`replace` is true.")),
    ]
