"""Test a notebook on the platform's JupyterHub (architecture stage 193), and work there (from 193.3 on).

The maintainer's ask (2026-12-04): reuse the platform's JupyterHub, have the agent test a notebook
there, "with a dedicated test account". The sandbox (``notebook_run``, stage 192) is where a
notebook is worked on; it has no network and the agent's own packages. A notebook published on the
platform runs on the hub, with the hub's image, its packages and its network. A notebook that runs
in the sandbox can still fail there. This is the check that it runs where readers will run it.

One tool, ``notebook_test_on_platform``, on a notebook in the conversation's working directory:

1. the test account's server is started if it is not running, and waited for;
2. the notebook, and the working-directory and conversation files its code names, are uploaded
   to a fresh directory ``iguide-agent-tests/<run>/`` through the Jupyter contents API;
3. a new kernel is started there (the notebook's kernelspec, else ``python3``) and the code cells
   run in order over the kernel's websocket, like "Restart and run all"; the first error, or a
   cell past its time, stops the run (a timed-out cell's kernel is interrupted);
4. the outputs are written into the local notebook, which is offered as a download, and the
   result says what each cell did, as ``notebook_run``'s does;
5. the run's directory is removed from inside its kernel (the contents API sends deletions to the
   trash and cannot remove hidden files), then the session. The server is left to the hub's idle
   culler.

Every call asks the user first (``before_tool``): the cells run on the platform's infrastructure,
with its network.

Configured by the deployment, off unless ``AGENT_PLATFORM_JUPYTER_URL`` is set, the hub's base URL
(``https://jupyter.example.org``), with one of two ways to sign in there:

- ``AGENT_PLATFORM_JUPYTER_AUTH=jwt``: as each signed-in user, in their own account (``hub_auth``, stages
  193.7 and 362);
- ``AGENT_PLATFORM_JUPYTER_USER`` and ``AGENT_PLATFORM_JUPYTER_TOKEN``: one dedicated test account, which
  every conversation shares, and an API token of that account, scoped to its own server
  (``servers!user=<name>``, ``access:servers!user=<name>``, ``read:users!user=<name>``). A
  deployment secret: never in the repository, and listed in ``SECRET_NAMES`` so a no-secrets
  agent refuses to start while holding it.

A token goes only to the configured host, in a header, with redirects off, and is never in a
result or an error (``hub.Hub._scrub``). The account is the platform's, so its files persist
between runs; nothing this tool uploads outlives its run unless the cleanup itself fails, which
the result says.
"""
from __future__ import annotations

import json
import os
import re
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

from agent_runtime import turn_control
from agent_runtime.plugins.manifest import ANALYZE, OWN_LIMIT, Plugin, ToolFlags
from agent_runtime.plugins.packages.notebook import (NotebookError, cell_view, load, save,
                                                     source_of)

from . import hub as _hub
from .hub import Hub, HubError, execute, expression_value

TOOL = "notebook_test_on_platform"
REMOTE_ROOT = "iguide-agent-tests"
UPLOAD_MB = _hub.TRANSFER_MB    # all uploaded files together, the notebook excluded (50 MB until stage 335)
CELL_SECONDS = 600             # one cell, unless the call's timeout is shorter
TOTAL_SECONDS = 1800           # the whole run, server start included
START_SECONDS = 300            # the account's server becoming ready
_FILE_ID = re.compile(r"file_[0-9a-f]{12}")
#: What a caller without a hub of their own is told (``hub_kernel.allowed``).
NO_SIGN_IN = "the hub is reached as you, and this request came with no platform sign-in that the hub accepts"


def hub_url() -> str:
    url = os.environ.get("AGENT_PLATFORM_JUPYTER_URL", "").strip().rstrip("/")
    if not url:
        return ""
    if urlsplit(url).scheme != "https" and urlsplit(url).hostname not in ("localhost", "127.0.0.1"):
        return ""            # a token is never sent in clear to another host
    return url


def jwt_mode() -> bool:
    """Whether the hub is reached as each signed-in user, with the platform's own sign-in
    (``AGENT_PLATFORM_JUPYTER_AUTH=jwt``, stage 193.7), rather than as one configured account."""
    return os.environ.get("AGENT_PLATFORM_JUPYTER_AUTH", "").strip().lower() == "jwt"


def configured() -> bool:
    """Whether this deployment reaches a hub at all. Cheap and the same for every caller, so the
    gates and the catalog (built as nobody) ask this, never ``settings()``."""
    if not hub_url():
        return False
    if jwt_mode():
        return True
    return bool(os.environ.get("AGENT_PLATFORM_JUPYTER_USER", "").strip()
                and os.environ.get("AGENT_PLATFORM_JUPYTER_TOKEN", "").strip())


def settings() -> Optional[Tuple[str, str, str]]:
    """``(url, user, token)`` to act with, or None. One configured account; or, in JWT mode, the
    signed-in caller's own hub account and a token minted for it (``hub_auth``). Raises HubError
    when the hub refuses the caller's sign-in."""
    url = hub_url()
    if not url:
        return None
    if jwt_mode():
        from . import hub_auth

        got = hub_auth.for_caller(url)
        return (url, got[0], got[1]) if got else None
    user = os.environ.get("AGENT_PLATFORM_JUPYTER_USER", "").strip()
    token = os.environ.get("AGENT_PLATFORM_JUPYTER_TOKEN", "").strip()
    if not (user and token):
        return None
    return url, user, token


def hub_host() -> str:
    return urlsplit(hub_url()).hostname or ""


# --- uploads ----------------------------------------------------------------------------------

def _named(code: str, name: str) -> bool:
    from agent_runtime.langchain_exec_tools import _names_file

    return _names_file(code, name)


def inputs_for(code: str, workspace: Path, notebook: Path,
               input_file_ids: Optional[List[str]]) -> Tuple[List[Tuple[str, Path]], List[str]]:
    """The files the cells name, as ``[(remote relative path, local path)]``, and what was left
    out and why. Working-directory files keep their relative path; conversation files go by their
    filename; a ``file_…`` id the code spells is uploaded under that id, as the sandbox stages it."""
    from agent_runtime import langchain_exec_tools as lex
    from agent_runtime.code_execution import RESERVED_DIRS
    from agent_runtime.file_store import get_file_record, resolve_file_id

    chosen: Dict[str, Path] = {}
    root = workspace.resolve()
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root)
        if not path.is_file() or path.resolve() == notebook.resolve():
            continue
        if any(part in RESERVED_DIRS or part.startswith(".") for part in rel.parts):
            continue
        if _named(code, path.name) or _named(code, rel.as_posix()):
            chosen.setdefault(rel.as_posix(), path)
    for record in lex._conversation_files_named_in(code, set(chosen), workspace):
        name = str(record.get("filename") or "")
        if name and name not in chosen:
            chosen[name] = resolve_file_id(record["file_id"])
    ids, _refused = lex._readable_ids(lex._file_ids_named_in(code))
    for fid in ids:
        record = get_file_record(fid)
        if record and fid not in chosen:
            chosen[fid] = resolve_file_id(fid)
    for fid in input_file_ids or []:
        record = get_file_record(fid)
        name = str((record or {}).get("filename") or "")
        if record and name and name not in chosen and _named(code, name):
            chosen[name] = resolve_file_id(fid)
    files, left_out, total = [], [], 0
    for rel, path in chosen.items():
        size = path.stat().st_size
        if total + size > UPLOAD_MB * 2 ** 20:
            left_out.append(f"{rel}: over the {_hub.size_text(UPLOAD_MB)} the run may upload")
            continue
        total += size
        files.append((rel, path))
    return files, left_out


# --- the run ----------------------------------------------------------------------------------

def run_on_hub(hub: Hub, nb: Dict[str, Any], name: str, files: List[Tuple[str, Path]], *,
               upto: Optional[int], cell_seconds: float, total_seconds: float,
               clock=time.monotonic) -> Dict[str, Any]:
    """Run ``nb``'s code cells on the hub; ``nb`` gets the outputs in place. The report has the
    cells that ran (index and outcome), the first error, a timeout, and what was cleaned up."""
    started = clock()
    run_id = uuid.uuid4().hex[:12]
    remote_dir = f"{REMOTE_ROOT}/{run_id}"
    remote_nb = f"{remote_dir}/{name}"
    report: Dict[str, Any] = {"run": run_id, "ran": [], "error": None}
    kernel = str(((nb.get("metadata") or {}).get("kernelspec") or {}).get("name") or "python3")
    report["kernel"] = kernel
    uploaded: List[str] = []
    session_id = None
    removed_by_kernel = False
    try:
        hub.ensure_server(min(START_SECONDS, total_seconds))
        # A kernel the server lacks is found before anything is uploaded: without a kernel there
        # is nothing to clean up from, and the contents API's deletions go to the trash.
        kernels = hub.kernel_names()
        if kernels and kernel not in kernels:
            raise HubError(f"the hub has no kernel {kernel!r}; it has {kernels}. "
                           "Set the notebook's kernelspec to one of them")
        hub.make_dir(REMOTE_ROOT)
        hub.make_dir(remote_dir)
        made = {REMOTE_ROOT, remote_dir}
        for rel, path in files:
            parent = remote_dir
            for part in Path(rel).parts[:-1]:
                parent = f"{parent}/{part}"
                if parent not in made:
                    hub.make_dir(parent)
                    made.add(parent)
            hub.put_path(f"{remote_dir}/{rel}", path)
            uploaded.append(rel)
        # The notebook as the reader will open it, without the outputs of an earlier run.
        clean = json.loads(json.dumps(nb))
        for cell in clean["cells"]:
            if cell.get("cell_type") == "code":
                cell["outputs"], cell["execution_count"] = [], None
        hub.put_notebook(remote_nb, clean)
        report["uploaded"] = uploaded
        session_id, kernel_id = hub.start_session(remote_nb, kernel)
        ws = hub.connect(kernel_id, session_id)
        kernel_dir = None
        try:
            kernel_dir = _kernel_dir(ws, session_id, remote_dir, clock)
            # Like "Restart and run all": no cell in the range keeps an earlier run's outputs.
            for i, cell in enumerate(nb["cells"]):
                if cell.get("cell_type") == "code" and (upto is None or i <= upto):
                    cell["outputs"], cell["execution_count"] = [], None
            for i, cell in enumerate(nb["cells"]):
                if upto is not None and i > upto:
                    break
                if cell.get("cell_type") != "code":
                    continue
                left = total_seconds - (clock() - started)
                if not source_of(cell).strip():
                    continue
                if left <= 0:
                    report["timed_out"] = {"cell": i, "after_seconds": int(total_seconds),
                                           "limit": "the whole run"}
                    break
                got = execute(ws, source_of(cell), session_id, min(cell_seconds, left), clock=clock,
                              stop=turn_control.cancel_requested)
                cell["outputs"] = got["outputs"]
                cell["execution_count"] = got["execution_count"]
                report["ran"].append(i)
                if got["timed_out"]:
                    hub.interrupt(kernel_id)
                    if got.get("stopped"):
                        report["error"] = {"cell": i, "ename": "Stopped", "evalue": turn_control.STOPPED}
                    else:
                        report["timed_out"] = {"cell": i, "after_seconds": int(min(cell_seconds, left)),
                                               "limit": "one cell" if cell_seconds <= left else "the whole run"}
                    break
                errors = [o for o in got["outputs"] if o.get("output_type") == "error"]
                if errors or got["status"] != "ok":
                    first = errors[0] if errors else {"ename": got["status"], "evalue": ""}
                    report["error"] = {"cell": i, "ename": first.get("ename", ""),
                                       "evalue": str(first.get("evalue", ""))[:1000]}
                    break
        finally:
            if kernel_dir:
                ws, removed_by_kernel = _remove_from_kernel(hub, ws, kernel_id, session_id, kernel_dir, clock)
            try:
                ws.close()
            except Exception:  # noqa: BLE001 - a closed socket is the goal
                pass
    except HubError as exc:
        report["hub_error"] = str(exc)
    finally:
        if session_id:
            hub.end_session(session_id)
        if not hub.server_url:
            report["cleanup"] = {"removed": True}
        elif removed_by_kernel and not hub.exists(remote_dir):
            report["cleanup"] = {"removed": True, "via": "kernel"}
        else:
            report["cleanup"] = {**_remove(hub, remote_dir, uploaded, name), "via": "contents API",
                                 "note": TRASH_NOTE}
    report["seconds"] = round(clock() - started, 1)
    return report


TRASH_NOTE = ("removed through the contents API, which on a server with delete_to_trash "
              "(jupyter_server's default) moves the files to the account's trash rather than "
              "deleting them, and cannot remove hidden files")
CLEANUP_SECONDS = 60


def _kernel_dir(ws: Any, session: str, remote_dir: str, clock) -> Optional[str]:
    """The kernel's working directory, the run's directory on the server's disk, asked of the
    kernel itself without running anything in the notebook's namespace (a silent request whose
    user expression reads it). None when the kernel cannot say (a kernel in another language) or
    the answer is not the run's directory, and then the contents API cleans up."""
    got = execute(ws, "", session, CLEANUP_SECONDS, clock=clock, silent=True,
                  user_expressions={"cwd": "__import__('os').getcwd()"})
    cwd = expression_value(got, "cwd")
    if isinstance(cwd, str) and cwd.replace("\\", "/").rstrip("/").endswith("/" + remote_dir):
        return cwd
    return None


def _remove_from_kernel(hub: Hub, ws: Any, kernel_id: str, session: str, kernel_dir: str,
                        clock) -> Tuple[Any, bool]:
    """Remove the run's directory from inside its kernel. The contents API cannot do it fully:
    jupyter_server's DELETE sends files to the trash by default, refuses hidden files (the
    ``.ipynb_checkpoints`` it writes itself beside every notebook it saves, and whatever a cell
    hides), and refuses a non-empty directory when the trash is off. A kernel still busy with a
    timed-out cell is restarted first; its working directory survives a restart."""
    code = f"__import__('shutil').rmtree({kernel_dir!r}, ignore_errors=True)"
    check = {"left": f"__import__('os').path.exists({kernel_dir!r})"}
    for attempt in range(2):
        try:
            got = execute(ws, code, session, CLEANUP_SECONDS, clock=clock, silent=True,
                          user_expressions=check)
            # ipykernel answers the first request after an error (an interrupted cell's
            # KeyboardInterrupt included) with "aborted", unrun, under stop_on_error: ask again.
            for _ in range(3):
                if got.get("status") != "aborted":
                    break
                time.sleep(0.2)
                got = execute(ws, code, session, CLEANUP_SECONDS, clock=clock, silent=True,
                              user_expressions=check)
        except HubError:
            got = {"timed_out": True}
        if not got["timed_out"]:
            return ws, expression_value(got, "left") is False
        if attempt or not hub.restart(kernel_id):
            break
        try:
            ws.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            ws = hub.connect(kernel_id, session)
        except HubError:
            break
    return ws, False


def _remove(hub: Hub, remote_dir: str, uploaded: List[str], name: str) -> Dict[str, Any]:
    """Delete what the run put there and anything its cells wrote, then the directory."""
    left: List[str] = []

    def tree(path: str) -> None:
        try:
            status, model = hub.call("GET", hub._contents(path) + "?content=1", ok=(200, 404))
        except HubError:
            status, model = 0, {}
        if status == 404:
            return
        model = model if isinstance(model, dict) else {}
        for child in model.get("content") or []:
            child_path = child.get("path") or f"{path}/{child.get('name')}"
            if child.get("type") == "directory":
                tree(child_path)
            elif not hub.delete(child_path):
                left.append(child_path)
        if not hub.delete(path):
            left.append(path)

    for rel in [name, *uploaded]:
        hub.delete(f"{remote_dir}/{rel}")
    tree(remote_dir)
    return {"removed": not left, **({"left_on_the_hub": left[:20]} if left else {})}


# --- the tool ---------------------------------------------------------------------------------

def make_platform_jupyter_tools(session_id: Optional[str], input_file_ids: Optional[List[str]] = None,
                                hub_factory=None) -> List[Any]:
    from langchain_core.tools import StructuredTool

    from agent_runtime.tool_args import accept_null_defaults

    if not session_id or not configured():
        return []

    def _fail(message: str) -> str:
        return json.dumps({"ok": False, "error": message}, ensure_ascii=False)

    def notebook_test_on_platform(path: str, upto: Optional[int] = None,
                                  timeout_seconds: Optional[int] = None) -> str:
        from agent_runtime.code_execution import resolve_workspace_file, session_workspace_dir
        from agent_runtime.file_store import create_output_file_from_path

        try:
            got = settings()
        except HubError as exc:
            return _fail(str(exc))
        if got is None:
            return _fail(NO_SIGN_IN if jwt_mode() else
                         "the platform's JupyterHub is not configured for this deployment")
        try:
            ws = session_workspace_dir(session_id)
            if ws is None:
                raise NotebookError("this conversation has no working directory for notebooks")
            if not str(path or "").strip().lower().endswith(".ipynb"):
                raise NotebookError(f"{path!r} does not end in .ipynb; name the notebook's file")
            target = resolve_workspace_file(session_id, path)
            if not target.is_file():
                raise NotebookError(
                    f"no notebook {path!r} in the working directory; notebook_read copies an "
                    "attached one in, and notebook_edit creates one")
            nb = load(target)
            if upto is not None and not 0 <= int(upto) < len(nb["cells"]):
                raise NotebookError(f"upto {upto} is outside the notebook's {len(nb['cells'])} cells")
            code = "\n".join(source_of(c) for i, c in enumerate(nb["cells"])
                             if c.get("cell_type") == "code" and (upto is None or i <= int(upto)))
            if not code.strip():
                raise NotebookError("the notebook has no code cells to run")
            files, left_out = inputs_for(code, ws, target, input_file_ids)
        except (NotebookError, ValueError, OSError) as exc:
            return _fail(str(exc))
        url, user, token = got
        hub = hub_factory(url, user, token) if hub_factory else Hub(url, user, token)
        total = float(min(TOTAL_SECONDS, max(30, int(timeout_seconds or TOTAL_SECONDS))))
        report = run_on_hub(hub, nb, target.name, files, upto=None if upto is None else int(upto),
                            cell_seconds=min(CELL_SECONDS, total), total_seconds=total)
        rel = target.relative_to(ws.resolve()).as_posix()
        out: Dict[str, Any] = {
            "ok": bool(report["ran"]) and report["error"] is None and not report.get("timed_out")
            and not report.get("hub_error"),
            "path": rel, "where": f"{urlsplit(url).hostname}, as {'the user' if jwt_mode() else 'the test account'} {user}",
            "kernel": report["kernel"], "cells_total": len(nb["cells"]), "upto": upto,
            "ran": [cell_view(i, nb["cells"][i]) for i in report["ran"]],
            "error": report["error"], "seconds": report["seconds"], "cleanup": report["cleanup"],
        }
        for key in ("timed_out", "hub_error", "uploaded"):
            if report.get(key):
                out[key] = report[key]
        if left_out:
            out["not_uploaded"] = left_out
        if report["ran"]:
            try:
                save(target, nb)
                record = create_output_file_from_path(target, filename=target.name)
                out["notebook"] = {k: record[k] for k in ("file_id", "filename", "download_url") if k in record}
            except (OSError, ValueError) as exc:
                out["save_error"] = str(exc)
        out["note"] = ("A fresh kernel on the platform's JupyterHub ran the code cells from the top, "
                       "with the hub's packages and network; the first error stopped it. Its outputs "
                       "are in the notebook in the working directory.")
        return json.dumps(out, ensure_ascii=False, default=str)

    tools = [StructuredTool.from_function(
        func=accept_null_defaults(notebook_test_on_platform), name=TOOL,
        description=(
            "Test a notebook in the working directory on the platform's JupyterHub, where it will "
            "be published: a fresh kernel there runs its code cells from the top (all, or up to "
            "cell `upto`) with the hub's own packages and network, as "
            f"{'the user' if jwt_mode() else 'a dedicated test account'}. "
            "Files in the working directory or the conversation that the cells name are uploaded "
            "beside it, and removed afterwards. The outputs are written into the notebook and the "
            "result gives each cell's outputs in short and the first error with its cell index. "
            "The user approves each run. Use notebook_run in the sandbox while working on the "
            "notebook; this is the final check that it runs on the platform. `timeout_seconds`: "
            "the whole run, at most 1800."),
    )]
    # The account's files and what works in it: whoever may have a kernel there (hub_kernel.allowed).
    from . import hub_files as _hub_files
    from .hub_kernel import allowed

    if allowed() is None:
        tools.extend(_hub_files.tools(session_id, hub_factory))
    return tools


def _tools(ctx: Any) -> List[Any]:
    return make_platform_jupyter_tools(ctx.child_thread("codeexec"), ctx.file_ids_or_none())


def _when(ctx: Any) -> bool:
    # A new capability works in the single loop only (AGENTS.md: the peers are frozen). The
    # working directory is the code-execution one, so the sandbox must be on for there to be one.
    from agent_runtime.code_execution import is_code_exec_enabled

    on = ctx.code_exec if ctx.code_exec is not None else is_code_exec_enabled()
    return bool(configured() and on and ctx.thread_id and ctx.handles.get("single_loop"))


def approval(call: Dict[str, Any]) -> str:
    from agent_runtime.ask_user import code_span

    args = call.get("args") or {}
    path = code_span(args["path"]) if args.get("path") else "the notebook"
    upto = args.get("upto")
    which = "its code cells" if upto is None else f"its code cells up to cell {upto}"
    where = (f"{hub_host()}, as you" if jwt_mode() else
             f"{hub_host()} as the test account {os.environ.get('AGENT_PLATFORM_JUPYTER_USER', '').strip()}")
    return (f"Run {which} of {path} on the platform's JupyterHub ({where})? The cells run there with "
            "the hub's network, and the files they name are uploaded for the run and removed after.")


def hub_write_question(call: Dict[str, Any]) -> Optional[str]:
    """The question for a hub write that overwrites or removes, or None (stage 193.6). Making a
    folder, a copy, a new notebook or a restore point, a rename (it never overwrites) and a save to
    a free path are not asked: each adds, and can be undone from the same browser."""
    from agent_runtime.ask_user import code_span

    name, args = call.get("name"), call.get("args") or {}
    path = code_span(args.get("path"))
    if name == "hub_save" and args.get("replace"):
        to = code_span(args["to"]) if args.get("to") else "its place"
        return (f"Overwrite {to} on your JupyterHub with {code_span(args.get('source'))} "
                "from this conversation? The hub's current version is replaced.")
    if name == "hub_manage" and str(args.get("action") or "").lower() == "delete":
        return (f"Delete {path} from your JupyterHub? Unless the hub keeps a trash, it cannot be "
                "brought back.")
    if name == "hub_manage" and str(args.get("action") or "").lower() == "restore":
        return f"Revert {path} on your JupyterHub to its last restore point? Changes made since are lost."
    return None


#: The kind of this plugin's ask for a hub command (stage 329), and for a run of the
#: conversation's code while the user has all of it on the hub (stage 332). Only these two asks carry
#: one, so the user's auto approval may answer them: a run the agent proposes by itself, a conda env, a notebook test, an overwrite, a delete and a revert are asked of the
#: user every time, whatever plugins are installed.
SHELL_KIND = "hub_shell"
RUN_KIND = "hub_run_code"


def _before_tool(call: Dict[str, Any], ctx: Any) -> Any:
    from agent_runtime.plugins.host import Decision

    from .hub_project import shell_question
    from .hub_conda import question as conda_question
    from . import hub_run
    from .hub_run import question as run_question

    shell = shell_question(call)
    question = shell or (approval(call) if call.get("name") == TOOL else
                         hub_write_question(call) or run_question(call) or conda_question(call))
    if not question:
        return None
    try:
        settings()
    except HubError as exc:
        # Nobody is asked to approve what cannot happen: the hub does not let them in, or does not answer.
        return Decision("deny", str(exc))
    # The kind lets another plugin's allow answer: the user's auto approval of a command (stage 329) and,
    # where they chose the hub for this conversation's code, of a run (stage 332). A run that the agent
    # proposes by itself is the user's alone to answer (stage 368).
    kind = SHELL_KIND if shell else RUN_KIND if call.get("name") == RUN_KIND and hub_run.on() else ""
    return Decision("ask", question, kind=kind)


def restrict(ctx: Any, names: Any) -> Optional[List[str]]:
    """While the user has this conversation's code on the hub (stage 193.9), the sandbox's
    execute_code is left out, so a run cannot land in the other place by the model's choice."""
    from . import hub_run
    from .hub_kernel import allowed

    if hub_run.on() and allowed() is None and hub_run.TOOL in set(names or ()):
        return ["execute_code"]
    return None


def prompt_sections(ctx: Any) -> Optional[List[str]]:
    from . import hub_run
    from .hub_kernel import allowed

    text = ("\nA notebook meant for the platform can be tested where it will run: "
            f"{TOOL} runs it on the platform's JupyterHub, after the user approves. Work on it with "
            "notebook_run in the sandbox first; test it there once it runs.\n")
    if allowed() is None:
        text += ("The user's JupyterHub home can be read and managed: hub_files lists a folder, "
                 "hub_fetch copies a file into the working directory (as hub/<its path>), hub_save "
                 "sends a file or notebook back, and hub_manage makes folders and notebooks, renames, "
                 "duplicates, deletes and keeps restore points.\n"
                 "A project whose files are on the hub is worked on in place: hub_read, hub_write and "
                 "hub_edit change its files there (each change keeps a restore point), and hub_shell "
                 "runs a command in its folder as the user, with the hub's packages (the user "
                 "approves each command). Copy a result in with hub_fetch to show it or offer it. "
                 "The hub is Linux without root: software pip cannot give (GDAL, R, Node.js) comes from "
                 "hub_conda_kernel, a conda environment in the user's home registered as a kernel.\n")
        if hub_run.on():
            text += ("The user chose to run this conversation's code on their JupyterHub: hub_run_code "
                     "runs Python there, with their hub's packages and network, and its outputs come "
                     "back into the working directory with file_ids, as a sandbox run's do. The sandbox's "
                     "execute_code is not available while this is chosen.\n")
        else:
            text += ("Code that needs a network can run there too: hub_run_code runs Python on the hub, the "
                     "user approves each run, and its outputs come back into the working directory with "
                     "file_ids, as a sandbox run's do.\n")
    return [text]


def result_note(call: Any, result: Any, ctx: Any) -> Optional[str]:
    """After code that needed what the sandbox does not have: that the user's hub has it (stage 368)."""
    from agent_runtime.code_execution import went_without

    from . import hub_run
    from .hub_kernel import allowed

    needed = went_without(result)
    if not needed or hub_run.on() or allowed() is not None:
        return None
    if needed == "network":
        return f"The user's JupyterHub has a network: {hub_run.TOOL} runs Python there, and the user approves each run."
    return ("On the user's JupyterHub, hub_shell can install it with pip, which builds from source there, and "
            f"{hub_run.TOOL} runs Python with it. The user approves each.")


#: The hub browser (stages 193.4 and 193.6). The page's ``hub-files`` widget draws the account's
#: folders; these controls are all its buttons may do: list a folder, copy a file in (or again,
#: "replace" pinned), send one back, and each hub_manage action with its action pinned.
PANEL = {
    "title": "JupyterHub", "slot": "composer", "widget": "hub-files",
    "controls": [
        {"type": "text", "text": (
            "Files in your JupyterHub home. Opening one copies it into this conversation, "
            "under hub/; nothing on the hub changes.")},
        {"type": "input", "id": "path", "label": "Path in your hub home"},
        {"type": "button", "label": "List", "action": "tool", "tool": "hub_files",
         "args": {"path": "{path}"}},
        {"type": "button", "label": "Open", "action": "tool", "tool": "hub_fetch",
         "args": {"path": "{path}"}},
        {"type": "button", "label": "Copy again", "action": "tool", "tool": "hub_fetch",
         "args": {"path": "{path}", "replace": True}},
        # Writes (stage 193.6). Overwrite, delete and revert ask first (before_tool).
        {"type": "input", "id": "to", "label": "New path on the hub"},
        {"type": "input", "id": "source", "label": "File in this conversation"},
        {"type": "button", "label": "Files to send", "action": "tool", "tool": "hub_sendable",
         "args": {"limit": 300}},
        {"type": "button", "label": "Save to hub", "action": "tool", "tool": "hub_save",
         "args": {"source": "{source}", "to": "{to}"}},
        {"type": "button", "label": "Replace on hub", "action": "tool", "tool": "hub_save",
         "args": {"source": "{source}", "to": "{to}", "replace": True}},
        {"type": "button", "label": "New folder", "action": "tool", "tool": "hub_manage",
         "args": {"action": "mkdir", "path": "{path}"}},
        {"type": "button", "label": "New notebook", "action": "tool", "tool": "hub_manage",
         "args": {"action": "new_notebook", "path": "{path}"}},
        {"type": "button", "label": "Rename", "action": "tool", "tool": "hub_manage",
         "args": {"action": "rename", "path": "{path}", "to": "{to}"}},
        {"type": "button", "label": "Duplicate", "action": "tool", "tool": "hub_manage",
         "args": {"action": "duplicate", "path": "{path}"}},
        {"type": "button", "label": "Delete", "action": "tool", "tool": "hub_manage",
         "args": {"action": "delete", "path": "{path}"}},
        {"type": "button", "label": "Save restore point", "action": "tool", "tool": "hub_manage",
         "args": {"action": "checkpoint", "path": "{path}"}},
        {"type": "button", "label": "Restore points", "action": "tool", "tool": "hub_manage",
         "args": {"action": "checkpoints", "path": "{path}"}},
        {"type": "button", "label": "Revert", "action": "tool", "tool": "hub_manage",
         "args": {"action": "restore", "path": "{path}"}},
        # The kernel selector (stage 193.8): which of the hub's kernels a notebook starts.
        {"type": "input", "id": "kernel", "label": "Kernel"},
        {"type": "button", "label": "Kernels", "action": "tool", "tool": "hub_kernels",
         "args": {"path": "{path}"}},
        {"type": "button", "label": "Use kernel", "action": "tool", "tool": "hub_kernels",
         "args": {"path": "{path}", "name": "{kernel}"}},
    ],
}


# A live notebook kernel on the hub, for notebook_execute and the pane (stage 193.3).
from agent_runtime import live_kernels as _live_kernels  # noqa: E402
from . import hub_kernel as _hub_kernel  # noqa: E402
from . import hub_run as _hub_run  # noqa: E402
from . import hub_plugins as _hub_plugins  # noqa: E402
from agent_runtime import sandboxed_plugins as _sandboxed_plugins  # noqa: E402

# A user's own tool plugin may run on their hub server instead of the sandbox (stage 193.11).
_sandboxed_plugins.register_runner(_hub_plugins.NAME, _hub_plugins.run, _hub_plugins.available)

_live_kernels.register_launcher(_hub_kernel.NAME, _hub_kernel.launch,
                                lambda: _hub_kernel.allowed() is None)


def _describe(tool, args, name):
    """A hub call in words (stage 322). Hub paths are the hub's own, shown as given."""
    from agent_runtime import tool_phrases as phrases

    path = phrases.text(args.get("path"))
    if tool == "notebook_test_on_platform":
        n = phrases.cell(args.get("upto"))
        return phrases.join("Testing the notebook", phrases.named(args.get("path"), name), "on the platform's JupyterHub",
                    f"up to cell {n}" if n else "")
    if tool == "hub_files":
        return phrases.join("Listing your hub files", f"in {path}" if path else "")
    if tool == "hub_fetch":
        return phrases.join("Copying", path or "a file", "from your hub")
    if tool == "hub_save":
        return phrases.join("Saving", phrases.named(args.get("source"), name), "to your hub",
                    f"as {phrases.text(args.get('to'))}" if args.get("to") else "")
    if tool == "hub_sendable":
        return "Listing files that can go to your hub"
    if tool == "hub_manage":
        verbs = {"mkdir": "Making the folder", "rename": "Renaming", "duplicate": "Duplicating",
                 "delete": "Deleting", "new_notebook": "Making a new notebook in",
                 "checkpoint": "Keeping a restore point of", "checkpoints": "Listing restore points of",
                 "restore": "Restoring"}
        return phrases.join(verbs.get(phrases.text(args.get("action")).lower(), "Changing"), path or "a hub file",
                    f"to {phrases.text(args.get('to'))}" if args.get("to") else "", "on your hub")
    if tool == "hub_read":
        return phrases.join("Reading", path or "a file", "on your hub")
    if tool == "hub_write":
        return phrases.join("Writing", path or "a file", "on your hub")
    if tool == "hub_edit":
        return phrases.join("Editing", path or "a file", "on your hub")
    if tool == "hub_shell":
        return phrases.join("Running", phrases.quote(args.get("command"), 60), "on your hub",
                    f"in {phrases.text(args.get('cwd'))}" if args.get("cwd") else "")
    if tool == "hub_kernels":
        if args.get("name"):
            return phrases.join("Choosing the kernel", phrases.quote(args.get("name")), f"for {path}" if path else "")
        return phrases.join("Listing your hub's kernels", f"for {path}" if path else "")
    if tool == "hub_run_code":
        from agent_runtime.plugins.builtin_phrases import code_run

        return code_run(args).replace("Executing code", "Running code on your hub", 1)
    if tool == "hub_conda_kernel":
        return phrases.join("Making the conda kernel", phrases.quote(args.get("name")),
                    f"with {phrases.listing(args.get('packages'), 4)}" if args.get("packages") else "")
    return None


PLUGIN = Plugin(
    id="platform_jupyter", peers=ANALYZE, order=206, tools=_tools, when=_when, describe=_describe,
    before_tool=_before_tool, prompt_sections=prompt_sections, restrict=restrict, result_note=result_note,
    request_fields=_hub_run.FIELDS, read_request=_hub_run.read_request, bind_request=_hub_run.bind_request,
    # What runs code there ends at the call's own timeout_seconds, and what copies a file waits as
    # long as the client does for each request.
    flags={TOOL: ToolFlags(idempotent=False, executes_code=True, timeout_s=OWN_LIMIT),
           # A copy writes the working directory, and the hub's file may have changed since.
           "hub_fetch": ToolFlags(idempotent=False, timeout_s=OWN_LIMIT),
           "hub_save": ToolFlags(idempotent=False, timeout_s=OWN_LIMIT),
           "hub_manage": ToolFlags(idempotent=False),
           # Working on a project in place (stage 193.8).
           "hub_write": ToolFlags(idempotent=False),
           "hub_edit": ToolFlags(idempotent=False),
           "hub_shell": ToolFlags(idempotent=False, executes_code=True, timeout_s=OWN_LIMIT),
           "hub_kernels": ToolFlags(idempotent=False),
           # Code that needs what the sandbox does not have (stages 193.9 and 368).
           "hub_run_code": ToolFlags(idempotent=False, executes_code=True, timeout_s=OWN_LIMIT),
           "hub_conda_kernel": ToolFlags(idempotent=False, timeout_s=OWN_LIMIT)},
    panel=PANEL,
    about="testing a notebook on the platform's JupyterHub, and working with the user's files there; "
          "what runs or replaces something is approved by the user",
    summary="testing a notebook on the platform's JupyterHub, where it will be published",
    summary_order=156,
    enabled_by="AGENT_PLATFORM_JUPYTER_URL, with _AUTH=jwt or _USER and _TOKEN, code execution, in the single loop",
)
