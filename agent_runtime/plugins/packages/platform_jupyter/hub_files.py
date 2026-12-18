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
import re
from pathlib import PurePosixPath
from urllib.parse import quote
from typing import Any, Dict, List, Optional

from .hub import TRANSFER_MB, Hub, HubError, size_text

LIST_TOOL = "hub_files"
FETCH_TOOL = "hub_fetch"
SAVE_TOOL = "hub_save"
SENDABLE_TOOL = "hub_sendable"
MANAGE_TOOL = "hub_manage"
#: hub_manage's actions. Those that overwrite or remove (delete, restore) ask the user first
#: (the plugin's before_tool), and so does hub_save with replace.
#: Working on a project in place (stage 193.8, hub_project).
PROJECT_TOOLS = ("hub_read", "hub_write", "hub_edit", "hub_shell", "hub_kernels")
ACTIONS = ("mkdir", "rename", "duplicate", "delete", "new_notebook", "checkpoint", "checkpoints", "restore")
_FILE_ID_RE = re.compile(r"file_[0-9a-f]{12}")
LOCAL_ROOT = "hub"              # in the working directory: hub/<path on the hub>
LIST_LIMIT = 300
FETCH_MB = TRANSFER_MB           # 50 MB until stage 335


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
        raise HubFilesError(f"{src!r} is {size / 2 ** 20:.0f} MB, over the {size_text(FETCH_MB)} a copy may be; "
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
        hub.download(src, dest)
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


def _lab(hub: Hub, path: str) -> str:
    return f"{hub.url}/hub/user-redirect/lab/tree/{quote(path)}"


def _exists(hub: Hub, path: str) -> bool:
    try:
        hub.stat(path)
        return True
    except HubError as exc:
        if "there is no" in str(exc):
            return False
        raise


def _parents(hub: Hub, path: str) -> None:
    """Make the folders above ``path`` that are missing."""
    parts = path.split("/")[:-1]
    for i in range(1, len(parts) + 1):
        folder = "/".join(parts[:i])
        if not _exists(hub, folder):
            hub.make_dir(folder)


def _source(session: str, source: str):
    """``(path on disk, name)`` of a working-directory file or a conversation file (by file_id,
    with the owner check every file_id read gets)."""
    from agent_runtime.code_execution import resolve_workspace_file

    raw = str(source or "").strip()
    if not raw:
        raise HubFilesError("name the file to send: a path in the working directory, or a file_id")
    if _FILE_ID_RE.fullmatch(raw):
        from agent_runtime import langchain_exec_tools as lex
        from agent_runtime.file_store import get_file_record, resolve_file_id

        ok, _refused = lex._readable_ids([raw])
        record = get_file_record(raw) if ok else None
        if record is None:
            raise HubFilesError(f"no file {raw} in this conversation")
        return resolve_file_id(raw), str(record.get("filename") or raw)
    target = resolve_workspace_file(session, raw)
    if not target.is_file():
        raise HubFilesError(f"no file {raw!r} in the working directory")
    return target, target.name


def save(hub: Hub, session: str, source: Optional[str], to: Optional[str], replace: bool = False) -> Dict[str, Any]:
    """Send a working-directory or conversation file to the hub. A copy taken from the hub
    (``hub/<path>``) goes back to ``<path>`` unless ``to`` says otherwise; anything else goes to
    the home folder under its own name. An existing file there is replaced only with ``replace``,
    which the user is asked about first."""
    from agent_runtime.plugins.packages.notebook import NotebookError, load

    src, name = _source(session, str(source or ""))
    raw = str(source or "").strip().strip("/")
    default = raw[len(LOCAL_ROOT) + 1:] if raw.startswith(LOCAL_ROOT + "/") else name
    dest = clean_path(to) or clean_path(default)
    if not dest:
        raise HubFilesError("name where on the hub it goes, like 'work/analysis.ipynb'")
    size = src.stat().st_size
    if size > FETCH_MB * 2 ** 20:
        raise HubFilesError(f"{name} is {size / 2 ** 20:.0f} MB, over the {size_text(FETCH_MB)} a transfer may be")
    hub.ensure_server()
    there = _exists(hub, dest)
    if there and not replace:
        raise HubFilesError(f"{dest!r} is already on the hub; hub_save with replace=true overwrites it "
                            "(the user is asked first), or name another place with `to`")
    _parents(hub, dest)
    if dest.lower().endswith(".ipynb"):
        try:
            nb = load(src)
        except NotebookError as exc:
            raise HubFilesError(str(exc)) from None
        hub.put_notebook(dest, nb)
    else:
        hub.put_path(dest, src)
    return {"ok": True, "hub_path": dest, "size": size, "replaced": there, "lab": _lab(hub, dest),
            "note": f"{'Replaced' if there else 'Saved'} {dest} on the hub."}


def manage(hub: Hub, action: str, path: Optional[str], to: Optional[str] = None) -> Dict[str, Any]:
    action = str(action or "").strip().lower()
    if action not in ACTIONS:
        raise HubFilesError(f"action is one of {', '.join(ACTIONS)}")
    target = clean_path(path)
    if not target and action != "new_notebook":
        raise HubFilesError("name a path in the hub home; the home folder itself cannot be "
                            f"{'deleted' if action == 'delete' else 'used here'}")
    hub.ensure_server()
    out: Dict[str, Any] = {"ok": True, "action": action, "path": target}
    if action == "mkdir":
        if _exists(hub, target):
            raise HubFilesError(f"{target!r} is already on the hub")
        _parents(hub, target)
        hub.make_dir(target)
    elif action == "rename":
        dest = clean_path(to)
        if not dest:
            raise HubFilesError("rename needs `to`, the new path (another folder moves it)")
        if _exists(hub, dest):
            raise HubFilesError(f"{dest!r} is already on the hub; nothing is overwritten by a rename")
        _parents(hub, dest)
        out["to"] = hub.rename(target, dest).get("path", dest)
    elif action == "duplicate":
        folder = target.rsplit("/", 1)[0] if "/" in target else ""
        out["to"] = hub.copy(target, folder).get("path")
    elif action == "delete":
        try:
            hub.remove(target)
        except HubError as exc:
            if "not empty" in str(exc):
                # jupyter_server deletes permanently unless its delete_to_trash is on, and then
                # refuses a folder with anything in it (measured on the local hub, 193.6).
                raise HubFilesError(f"{target!r} is a folder with files in it, and this hub does not "
                                    "delete those; delete what is inside first") from None
            raise
        out["note"] = ("Deleted. Whether it can be recovered is the hub's setting: with its trash "
                       "on it is in the trash, otherwise it is gone.")
    elif action == "new_notebook":
        out["to"] = hub.new_untitled(target, "notebook").get("path")
    elif action == "checkpoint":
        cp = hub.create_checkpoint(target)
        out["checkpoint"] = {"id": cp.get("id"), "saved": str(cp.get("last_modified") or "")[:19]}
    elif action == "checkpoints":
        out["checkpoints"] = [{"id": c.get("id"), "saved": str(c.get("last_modified") or "")[:19]}
                              for c in hub.checkpoints(target)]
    elif action == "restore":
        cps = hub.checkpoints(target)
        if not cps:
            raise HubFilesError(f"{target!r} has no restore point; hub_manage action='checkpoint' makes one")
        latest = max(cps, key=lambda c: str(c.get("last_modified") or ""))
        hub.restore_checkpoint(target, str(latest.get("id")))
        out["restored_to"] = str(latest.get("last_modified") or "")[:19]
    if out.get("to"):
        out["lab"] = _lab(hub, out["to"])
    return out


def sendable(session: str, limit: int = 300) -> Dict[str, Any]:
    """The working directory's files that hub_save can send, newest first: what code runs wrote,
    copies from the hub, attachments staged there. The page's own list of conversation files holds
    only what answers reported, which missed a run's CSV (measured, stage 193.6)."""
    from agent_runtime.code_execution import RESERVED_DIRS, session_workspace_dir

    ws = session_workspace_dir(session)
    if ws is None:
        return {"ok": True, "files": []}
    root = ws.resolve()
    found = []
    for p in root.rglob("*"):
        rel = p.relative_to(root)
        if not p.is_file() or any(part.startswith(".") for part in rel.parts) \
                or rel.parts[0].lower() in RESERVED_DIRS:
            continue
        st = p.stat()
        found.append((st.st_mtime, rel.as_posix(), st.st_size))
    found.sort(reverse=True)
    return {"ok": True, "files": [{"path": r, "size": n} for _, r, n in found[:limit]],
            **({"more": len(found) - limit} if len(found) > limit else {})}


def _run(op: str, hub: Hub, session: str, **args: Any) -> str:
    from . import hub_project

    try:
        if op == "hub_conda_kernel":
            from . import hub_conda

            got = hub_conda.make(hub, args.get("name"), args.get("packages"), args.get("language"),
                                 args.get("python"))
        elif op == "hub_run_code":
            from . import hub_run

            got = hub_run.run_code(hub, session, args.get("code"), args.get("timeout_seconds"))
        elif op in PROJECT_TOOLS:
            got = hub_project.run(op, hub, session, **args)
        elif op == LIST_TOOL:
            got = list_folder(hub, args.get("path"))
        elif op == FETCH_TOOL:
            got = fetch(hub, session, args.get("path"), bool(args.get("replace")))
        elif op == SENDABLE_TOOL:
            got = sendable(session, max(1, min(1000, int(args.get("limit") or 300))))
        elif op == SAVE_TOOL:
            got = save(hub, session, args.get("source"), args.get("to"), bool(args.get("replace")))
        else:
            got = manage(hub, args.get("action"), args.get("path"), args.get("to"))
    except (HubFilesError, HubError, ValueError, OSError) as exc:
        got = {"ok": False, "error": str(exc)}
    return json.dumps(got, ensure_ascii=False, default=str)


def tools(session: str, hub_factory: Any = None) -> List[Any]:
    from langchain_core.tools import StructuredTool

    from agent_runtime.tool_args import accept_null_defaults

    from . import settings

    def _hub() -> Hub:
        got = settings()            # may raise HubError: the hub refused this caller's sign-in
        if got is None:
            raise HubFilesError("the hub is reached as you, and this request carries no platform "
                                "sign-in; sign in to the platform and try again")
        url, user, token = got
        return hub_factory(url, user, token) if hub_factory else Hub(url, user, token)

    def run(op: str, session: str, **args: Any) -> str:     # the hub is made inside, so its errors are answers
        try:
            hub = _hub() if op != SENDABLE_TOOL else None
        except (HubFilesError, HubError) as exc:
            return json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False)
        return _run(op, hub, session, **args)

    def hub_files(path: str = "") -> str:
        return run(LIST_TOOL, session, path=path)

    def hub_fetch(path: str, replace: bool = False) -> str:
        return run(FETCH_TOOL, session, path=path, replace=replace)

    def hub_sendable(limit: int = 300) -> str:
        return run(SENDABLE_TOOL, session, limit=limit)

    def hub_save(source: str, to: str = "", replace: bool = False) -> str:
        return run(SAVE_TOOL, session, source=source, to=to, replace=replace)

    def hub_manage(action: str, path: str = "", to: str = "") -> str:
        return run(MANAGE_TOOL, session, action=action, path=path, to=to)

    from agent_runtime import live_kernels

    from . import hub_project
    from .hub_kernel import NAME as HUB_KERNEL

    project = hub_project.tool_defs(lambda op, **args: run(op, session, **args))
    if live_kernels.chosen_backend() != HUB_KERNEL:
        # Which kernel a notebook starts matters only where notebooks run on the hub.
        project = [t for t in project if t.name != hub_project.KERNELS_TOOL]
    from . import hub_conda, hub_run

    # Software beyond pip, in the user's home, as a kernel (stage 193.10).
    project.append(hub_conda.tool_def(lambda op, **args: run(op, session, **args)))
    if hub_run.on():
        # The user chose the hub for this conversation's code (stage 193.9).
        project.append(hub_run.tool(lambda op, **args: run(op, session, **args)))
    return project + [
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
        StructuredTool.from_function(
            func=accept_null_defaults(hub_sendable), name=SENDABLE_TOOL,
            description=("The working directory's files that hub_save can send to the user's "
                         "JupyterHub, newest first, with their sizes (at most `limit`). Reads nothing on the hub.")),
        StructuredTool.from_function(
            func=accept_null_defaults(hub_save), name=SAVE_TOOL,
            description=("Send a file to the user's JupyterHub home: `source` is a path in the "
                         "working directory or a conversation file_id. A copy taken with hub_fetch "
                         "(hub/<path>) goes back to <path>; anything else to the home folder under "
                         "its name, unless `to` names the place (missing folders are made). An "
                         "existing file is overwritten only with `replace`, which asks the user.")),
        StructuredTool.from_function(
            func=accept_null_defaults(hub_manage), name=MANAGE_TOOL,
            description=("Manage files in the user's JupyterHub home. `action`: mkdir (make folder "
                         "`path`), rename (`path` to `to`; another folder moves it; never "
                         "overwrites), duplicate (a copy beside it), delete (to the hub's trash; asks "
                         "the user), new_notebook (an untitled notebook in folder `path`), "
                         "checkpoint (save a restore point of `path`), checkpoints (list them), "
                         "restore (revert `path` to its latest restore point; asks the user).")),
    ]
