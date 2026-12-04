"""Test a notebook on the platform's JupyterHub, as a dedicated test account (architecture stage 193).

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
5. the session and the run's directory are removed. The server is left to the hub's idle culler.

Every call asks the user first (``before_tool``): the cells run on the platform's infrastructure,
with its network, in an account other conversations share.

Configured by the deployment, off unless all three are set:

- ``AGENT_PLATFORM_JUPYTER_URL``: the hub's base URL (``https://jupyter.example.org``);
- ``AGENT_PLATFORM_JUPYTER_USER``: the dedicated test account's hub user name;
- ``AGENT_PLATFORM_JUPYTER_TOKEN``: an API token of that account, scoped to its own server
  (``servers!user=<name>``, ``access:servers!user=<name>``, ``read:users!user=<name>``). A
  deployment secret: never in the repository, and listed in ``SECRET_NAMES`` so a no-secrets
  agent refuses to start while holding it.

The token goes only to the configured host, in a header, with redirects off, and is never in a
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

from agent_runtime.plugins.manifest import ANALYZE, Plugin, ToolFlags
from agent_runtime.plugins.packages.notebook import (NotebookError, cell_view, load, save,
                                                     source_of)

from .hub import Hub, HubError, execute

TOOL = "notebook_test_on_platform"
REMOTE_ROOT = "iguide-agent-tests"
UPLOAD_MB = 50                 # all uploaded files together, the notebook excluded
CELL_SECONDS = 600             # one cell, unless the call's timeout is shorter
TOTAL_SECONDS = 1800           # the whole run, server start included
START_SECONDS = 300            # the account's server becoming ready
_FILE_ID = re.compile(r"file_[0-9a-f]{12}")


def settings() -> Optional[Tuple[str, str, str]]:
    """``(url, user, token)`` when the deployment configured all three, else None."""
    url = os.environ.get("AGENT_PLATFORM_JUPYTER_URL", "").strip()
    user = os.environ.get("AGENT_PLATFORM_JUPYTER_USER", "").strip()
    token = os.environ.get("AGENT_PLATFORM_JUPYTER_TOKEN", "").strip()
    if not (url and user and token):
        return None
    if urlsplit(url).scheme != "https" and urlsplit(url).hostname not in ("localhost", "127.0.0.1"):
        return None          # the token is never sent in clear to another host
    return url, user, token


def hub_host() -> str:
    got = settings()
    return urlsplit(got[0]).hostname or "" if got else ""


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
            left_out.append(f"{rel}: over the {UPLOAD_MB} MB the run may upload")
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
    try:
        hub.ensure_server(min(START_SECONDS, total_seconds))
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
            hub.put_file(f"{remote_dir}/{rel}", path.read_bytes())
            uploaded.append(rel)
        # The notebook as the reader will open it, without the outputs of an earlier run.
        clean = json.loads(json.dumps(nb))
        for cell in clean["cells"]:
            if cell.get("cell_type") == "code":
                cell["outputs"], cell["execution_count"] = [], None
        hub.put_notebook(remote_nb, clean)
        report["uploaded"] = uploaded
        session_id, kernel_id = hub.start_session(remote_nb, kernel)
        ws = hub.connect(kernel_id)
        try:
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
                got = execute(ws, source_of(cell), session_id, min(cell_seconds, left), clock=clock)
                cell["outputs"] = got["outputs"]
                cell["execution_count"] = got["execution_count"]
                report["ran"].append(i)
                if got["timed_out"]:
                    hub.interrupt(kernel_id)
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
            try:
                ws.close()
            except Exception:  # noqa: BLE001 - a closed socket is the goal
                pass
    except HubError as exc:
        report["hub_error"] = str(exc)
    finally:
        if session_id:
            hub.end_session(session_id)
        report["cleanup"] = _remove(hub, remote_dir, uploaded, name) if hub.server_url else {"removed": True}
    report["seconds"] = round(clock() - started, 1)
    return report


def _remove(hub: Hub, remote_dir: str, uploaded: List[str], name: str) -> Dict[str, Any]:
    """Delete what the run put there and anything its cells wrote, then the directory."""
    left: List[str] = []

    def tree(path: str) -> None:
        try:
            model = hub.request("GET", hub._contents(path) + "?content=1", ok=(200, 404)) or {}
        except HubError:
            model = {}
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

    if not session_id or settings() is None:
        return []

    def _fail(message: str) -> str:
        return json.dumps({"ok": False, "error": message}, ensure_ascii=False)

    def notebook_test_on_platform(path: str, upto: Optional[int] = None,
                                  timeout_seconds: Optional[int] = None) -> str:
        from agent_runtime.code_execution import resolve_workspace_file, session_workspace_dir
        from agent_runtime.file_store import create_output_file_from_path

        got = settings()
        if got is None:
            return _fail("the platform's JupyterHub is not configured for this deployment")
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
            "path": rel, "where": f"{urlsplit(url).hostname}, as the test account {user}",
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

    return [StructuredTool.from_function(
        func=accept_null_defaults(notebook_test_on_platform), name=TOOL,
        description=(
            "Test a notebook in the working directory on the platform's JupyterHub, where it will "
            "be published: a fresh kernel there runs its code cells from the top (all, or up to "
            "cell `upto`) with the hub's own packages and network, as a dedicated test account. "
            "Files in the working directory or the conversation that the cells name are uploaded "
            "beside it, and removed afterwards. The outputs are written into the notebook and the "
            "result gives each cell's outputs in short and the first error with its cell index. "
            "The user approves each run. Use notebook_run in the sandbox while working on the "
            "notebook; this is the final check that it runs on the platform. `timeout_seconds`: "
            "the whole run, at most 1800."),
    )]


def _tools(ctx: Any) -> List[Any]:
    return make_platform_jupyter_tools(ctx.child_thread("codeexec"), ctx.file_ids_or_none())


def _when(ctx: Any) -> bool:
    # A new capability works in the single loop only (AGENTS.md: the peers are frozen). The
    # working directory is the code-execution one, so the sandbox must be on for there to be one.
    from agent_runtime.code_execution import is_code_exec_enabled

    on = ctx.code_exec if ctx.code_exec is not None else is_code_exec_enabled()
    return bool(settings() and on and ctx.thread_id and ctx.handles.get("single_loop"))


def approval(call: Dict[str, Any]) -> str:
    args = call.get("args") or {}
    path = str(args.get("path") or "the notebook")[:200]
    upto = args.get("upto")
    which = "its code cells" if upto is None else f"its code cells up to cell {upto}"
    got = settings()
    where = f"{urlsplit(got[0]).hostname} as the test account {got[1]}" if got else "the platform"
    return (f"Run {which} of {path} on the platform's JupyterHub ({where})? The cells run there with "
            "the hub's network, and the files they name are uploaded for the run and removed after.")


def _before_tool(call: Dict[str, Any], ctx: Any) -> Any:
    if call.get("name") != TOOL:
        return None
    from agent_runtime.plugins.host import Decision

    return Decision("ask", approval(call))


def prompt_sections(ctx: Any) -> Optional[List[str]]:
    return ["\nA notebook meant for the platform can be tested where it will run: "
            f"{TOOL} runs it on the platform's JupyterHub, after the user approves. Work on it with "
            "notebook_run in the sandbox first; test it there once it runs.\n"]


PLUGIN = Plugin(
    id="platform_jupyter", peers=ANALYZE, order=206, tools=_tools, when=_when,
    before_tool=_before_tool, prompt_sections=prompt_sections,
    flags={TOOL: ToolFlags(idempotent=False, executes_code=True)},
    about="testing a notebook on the platform's JupyterHub as a dedicated test account; each run "
          "is approved by the user",
    summary="testing a notebook on the platform's JupyterHub, where it will be published",
    summary_order=156,
    enabled_by="AGENT_PLATFORM_JUPYTER_URL, _USER and _TOKEN, code execution, in the single loop",
)
