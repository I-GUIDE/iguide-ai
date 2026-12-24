"""Working on a project in the user's JupyterHub home, where its files are (stage 193.8).

Until now the agent worked on copies: ``hub_fetch`` brought a file into the conversation's working
directory, and ``hub_save`` sent it back. A project of many files that live on the hub, run with the
hub's packages, is worked on in place instead:

- ``hub_read`` reads a text file (a range of lines, numbered), ``hub_write`` writes one, and
  ``hub_edit`` replaces one exact snippet, through the server's contents API. Before a file that
  exists is changed, the server keeps a restore point of it (``hub_manage action='restore'`` goes
  back), and an edit is refused when the file changed on the hub since it was read in the call.
- ``hub_shell`` runs a shell command in a folder of the home, as the user, with the hub's
  packages, files and network: ``python main.py``, ``pip install``, ``git status``, ``ls``. It runs
  in a kernel started for the call in that folder (a process group, killed at the time limit) and
  answers with the exit code, stdout and stderr. A terminal would carry the same shell, but as a
  screen: colour codes and prompts mixed into the output, and no exit code without markers. Every
  command asks the user first (the plugin's ``before_tool``), with the command and the folder.
- ``hub_kernels`` lists the server's kernels, and sets which one a notebook starts
  (its ``kernelspec``); the hub kernel (193.3) starts the notebook's own.
"""
from __future__ import annotations

import contextlib
import uuid
from typing import Any, Callable, Dict, List, Optional

from agent_runtime import turn_control
from agent_runtime.plugins.packages.notebook import protocol

from .hub import Hub, HubError, execute, expression_value
from .hub_files import HubFilesError, _exists, _lab, _parents, clean_path

READ_TOOL = "hub_read"
WRITE_TOOL = "hub_write"
EDIT_TOOL = "hub_edit"
SHELL_TOOL = "hub_shell"
KERNELS_TOOL = "hub_kernels"
TEXT_MB = 5                    # a file read or written as text
READ_LINES = 400               # lines a read returns unless it asks for fewer
OUTPUT_CHARS = 20000           # of stdout and of stderr, the end kept
SHELL_SECONDS = 120            # unless the call says otherwise
SHELL_MAX_SECONDS = 1800
SETTLE_SECONDS = 10            # for a command that was interrupted to end
SHELL_NOTEBOOK = ".iguide-agent-shell.ipynb"   # names the kernel's folder; never written


def _text(hub: Hub, path: str) -> tuple:
    """``(text, last_modified)`` of a text file on the hub."""
    info = hub.stat(path)
    kind = info.get("type")
    if kind == "directory":
        raise HubFilesError(f"{path!r} is a folder; hub_files lists it")
    if kind == "notebook":
        raise HubFilesError(f"{path!r} is a notebook: hub_fetch copies it in for the notebook tools, or "
                            "hub_shell runs it in place (jupyter nbconvert --to notebook --execute)")
    size = int(info.get("size") or 0)
    if size > TEXT_MB * 2 ** 20:
        raise HubFilesError(f"{path!r} is {size / 2 ** 20:.0f} MB, over the {TEXT_MB} MB read as text; "
                            "hub_shell can look into it (head, grep, wc)")
    try:
        return hub.read_file(path).decode("utf-8"), str(info.get("last_modified") or "")
    except UnicodeDecodeError:
        raise HubFilesError(f"{path!r} is not UTF-8 text; hub_fetch copies it in as bytes") from None


def read(hub: Hub, path: Optional[str], offset: int = 1, limit: int = READ_LINES) -> Dict[str, Any]:
    target = clean_path(path)
    if not target:
        raise HubFilesError("name a file in the hub home, like 'project/main.py'")
    hub.ensure_server()
    text, modified = _text(hub, target)
    lines = text.splitlines()
    start = max(1, int(offset or 1))
    count = max(1, min(2000, int(limit or READ_LINES)))
    shown = lines[start - 1:start - 1 + count]
    out: Dict[str, Any] = {"ok": True, "path": target, "lines": len(lines), "from": start,
                           "to": start + len(shown) - 1, "modified": modified[:19],
                           "text": "\n".join(f"{start + i:>5}  {line}" for i, line in enumerate(shown))}
    if start - 1 + len(shown) < len(lines):
        out["more"] = f"lines {start + len(shown)} to {len(lines)}: hub_read with offset={start + len(shown)}"
    return out


def _keep_restore_point(hub: Hub, path: str) -> bool:
    try:
        hub.create_checkpoint(path)
        return True
    except HubError:
        return False


def write(hub: Hub, path: Optional[str], content: Optional[str]) -> Dict[str, Any]:
    target = clean_path(path)
    if not target:
        raise HubFilesError("name the file to write, like 'project/main.py'")
    if target.lower().endswith(".ipynb"):
        raise HubFilesError("a notebook is written with the notebook tools on a copy (hub_fetch, then "
                            "hub_save), so it stays a valid notebook")
    data = str(content if content is not None else "").encode("utf-8")
    if len(data) > TEXT_MB * 2 ** 20:
        raise HubFilesError(f"that is over the {TEXT_MB} MB written as text")
    hub.ensure_server()
    there = _exists(hub, target)
    kept = _keep_restore_point(hub, target) if there else False
    _parents(hub, target)
    hub.put_file(target, data)
    out = {"ok": True, "path": target, "bytes": len(data), "replaced": there, "lab": _lab(hub, target)}
    if there:
        out["restore_point"] = kept
        out["note"] = ("Replaced. The version before is the file's restore point: hub_manage "
                       "action='restore' goes back to it." if kept else
                       "Replaced; the hub kept no restore point of the version before.")
    return out


def edit(hub: Hub, path: Optional[str], old_text: Optional[str], new_text: Optional[str],
         replace_all: bool = False) -> Dict[str, Any]:
    target = clean_path(path)
    old = str(old_text or "")
    if not target or not old:
        raise HubFilesError("hub_edit needs the file's `path` and the exact `old_text` to replace")
    hub.ensure_server()
    text, modified = _text(hub, target)
    count = text.count(old)
    if count == 0:
        raise HubFilesError(f"`old_text` is not in {target}; hub_read shows its current text")
    if count > 1 and not replace_all:
        raise HubFilesError(f"`old_text` is in {target} {count} times; give more surrounding lines so it "
                            "appears exactly once, or replace_all=true")
    new = text.replace(old, str(new_text or "")) if replace_all else text.replace(old, str(new_text or ""), 1)
    # Someone may be editing it in JupyterLab: write only what was read.
    if str(hub.stat(target).get("last_modified") or "") != modified:
        raise HubFilesError(f"{target} changed on the hub while this edit was made; hub_read it again")
    kept = _keep_restore_point(hub, target)
    hub.put_file(target, new.encode("utf-8"))
    return {"ok": True, "path": target, "replaced": count if replace_all else 1, "restore_point": kept,
            "note": "Edited in place on the hub." + (" hub_manage action='restore' undoes it." if kept else "")}


# --- commands ---------------------------------------------------------------------------------

def _shell_code(command: str, seconds: int) -> str:
    # A process group of its own, so the time limit and an interrupt kill what the shell started
    # too. The kernel's end would not reach it. The kernel's own interpreter comes first on PATH, so
    # `python` and `pip` in the command are the environment of the kernel the command was started in,
    # not whatever the server's PATH finds first (stage 326).
    return (
        "import subprocess as _iguide_s, os as _iguide_o, signal as _iguide_g, sys as _iguide_y\n"
        "_iguide_e = dict(_iguide_o.environ, PATH=_iguide_o.path.dirname(_iguide_y.executable) "
        "+ _iguide_o.pathsep + _iguide_o.environ.get('PATH', ''))\n"
        f"_iguide_p = _iguide_s.Popen({command!r}, shell=True, stdin=_iguide_s.DEVNULL, "
        "stdout=_iguide_s.PIPE, stderr=_iguide_s.PIPE, start_new_session=True, env=_iguide_e)\n"
        "try:\n"
        f"    _iguide_out, _iguide_err = _iguide_p.communicate(timeout={int(seconds)}); _iguide_late = False\n"
        "except _iguide_s.TimeoutExpired:\n"
        "    _iguide_o.killpg(_iguide_p.pid, _iguide_g.SIGKILL)\n"
        "    _iguide_out, _iguide_err = _iguide_p.communicate(); _iguide_late = True\n"
        "except BaseException:\n"
        "    _iguide_o.killpg(_iguide_p.pid, _iguide_g.SIGKILL)\n"
        "    raise\n"
        "_iguide_r = {'exit': None if _iguide_late else _iguide_p.returncode, 'timed_out': _iguide_late, "
        "'cwd': _iguide_o.getcwd(), 'python': _iguide_y.executable, "
        f"'stdout': _iguide_out.decode('utf-8', 'replace')[-{OUTPUT_CHARS}:], "
        f"'stderr': _iguide_err.decode('utf-8', 'replace')[-{OUTPUT_CHARS}:], "
        f"'cut': [len(_iguide_out) > {OUTPUT_CHARS}, len(_iguide_err) > {OUTPUT_CHARS}]}}\n")


def _python_kernel(hub: Hub, wanted: Optional[str] = None) -> str:
    """The kernel a command runs in: ``wanted`` when it is one of the hub's Python kernels,
    else the hub's ``python3``, else its first Python kernel."""
    specs = hub.kernel_specs()
    names = [s["name"] for s in specs]
    python = [s["name"] for s in specs if s.get("language", "").lower() == "python"]
    wanted = str(wanted or "").strip()
    if wanted:
        if wanted not in names:
            raise HubFilesError(f"the hub has no kernel {wanted!r}; its Python kernels are {python or 'none'}")
        if wanted not in python:
            raise HubFilesError(f"{wanted!r} is not a Python kernel, and a command is started from one; "
                                f"the hub's Python kernels are {python}")
        return wanted
    if "python3" in names:
        return "python3"
    if not python:
        raise HubFilesError(f"the hub has no Python kernel to run commands with; it has {names or 'none'}")
    return python[0]


def shell(hub: Hub, command: Optional[str], cwd: Optional[str] = "", timeout_seconds: Optional[int] = None,
          clock: Any = None, stop: Optional[Callable[[], bool]] = turn_control.cancel_requested,
          kernel: Optional[str] = None) -> Dict[str, Any]:
    """Run a command in a kernel of its own there, one of the Python kernel ``kernel`` where it names
    one. ``stop=None`` for one that has to run after Stop too, as a clean-up."""
    cmd = str(command or "").strip()
    if not cmd:
        raise HubFilesError("name the command to run")
    folder = clean_path(cwd)
    seconds = max(1, min(SHELL_MAX_SECONDS, int(timeout_seconds or SHELL_SECONDS)))
    hub.ensure_server()
    if folder:
        info = hub.stat(folder)
        if info.get("type") != "directory":
            raise HubFilesError(f"{folder!r} is a {info.get('type') or 'file'}, not a folder; `cwd` is a folder")
    kernel = _python_kernel(hub, kernel)
    session_id, kernel_id = hub.start_session(f"{folder}/{SHELL_NOTEBOOK}" if folder else SHELL_NOTEBOOK, kernel)
    try:
        ws = hub.connect(kernel_id, session_id)
        try:
            kw = {"clock": clock} if clock else {}
            got = execute(ws, _shell_code(cmd, seconds), uuid.uuid4().hex, seconds + 30, silent=True,
                          user_expressions={"r": "_iguide_r"}, stop=stop, **kw)
            if got["timed_out"]:
                # The interrupt ends the command. The end of its kernel would not.
                with contextlib.suppress(protocol.ChannelClosed):
                    protocol.settle(ws, uuid.uuid4().hex, lambda: hub.interrupt(kernel_id), SETTLE_SECONDS)
        finally:
            try:
                ws.close()
            except Exception:  # noqa: BLE001
                pass
    finally:
        hub.end_session(session_id)
    if got.get("stopped"):
        raise HubFilesError(turn_control.STOPPED)
    result = expression_value(got, "r")
    if not isinstance(result, dict):
        errors = [o for o in got.get("outputs") or [] if o.get("output_type") == "error"]
        why = (f"{errors[0].get('ename')}: {errors[0].get('evalue')}" if errors else
               "the kernel did not answer in time" if got.get("timed_out") else "the kernel gave no result")
        raise HubFilesError(f"the command could not be run on the hub ({why})")
    out: Dict[str, Any] = {"ok": result.get("exit") == 0, "command": cmd, "cwd": folder or "(home)",
                           "exit": result.get("exit"), "stdout": result.get("stdout", ""),
                           "stderr": result.get("stderr", "")}
    if result.get("timed_out"):
        out["timed_out"] = f"stopped after {seconds} s, with what it started"
    cut = result.get("cut") or [False, False]
    if any(cut):
        out["cut"] = (f"only the last {OUTPUT_CHARS} characters of "
                      + " and ".join(n for n, c in zip(("stdout", "stderr"), cut) if c) + " are shown")
    out["kernel"] = kernel
    if result.get("python"):
        out["python"] = result["python"]
    out["where"] = (f"the user's JupyterHub server, as the user, in the environment of the {kernel!r} "
                    "kernel: its packages, the user's files and the hub's network. A notebook runs in the "
                    "kernel its kernelspec names (hub_kernels with `path`), which may be another environment.")
    return out


# --- kernels ----------------------------------------------------------------------------------

def kernels(hub: Hub, session: str, path: Optional[str] = "", name: Optional[str] = "") -> Dict[str, Any]:
    """The hub's kernels; with ``path`` (a notebook in the working directory), the one it starts;
    with ``name`` too, set it, and stop the notebook's running kernel so the next run starts it."""
    from agent_runtime import live_kernels
    from agent_runtime.code_execution import resolve_workspace_file, session_workspace_dir
    from agent_runtime.plugins.packages.notebook import NotebookError, load, save

    hub.ensure_server()
    specs = hub.kernel_specs()
    out: Dict[str, Any] = {"ok": True, "kernels": specs}
    nb_path = str(path or "").strip()
    if not nb_path:
        return out
    ws = session_workspace_dir(session)
    if ws is None:
        raise HubFilesError("this conversation has no working directory for notebooks")
    target = resolve_workspace_file(session, nb_path)
    if not target.is_file():
        raise HubFilesError(f"no notebook {nb_path!r} in the working directory")
    try:
        nb = load(target)
    except NotebookError as exc:
        raise HubFilesError(str(exc)) from None
    rel = target.relative_to(ws.resolve()).as_posix()
    want = str(name or "").strip()
    if want:
        spec = next((s for s in specs if s["name"] == want), None)
        if spec is None:
            raise HubFilesError(f"the hub has no kernel {want!r}; it has {', '.join(s['name'] for s in specs)}")
        nb.setdefault("metadata", {})["kernelspec"] = {
            "name": spec["name"], "display_name": spec["display_name"], "language": spec["language"]}
        save(target, nb)
        stopped = live_kernels.shutdown(ws, rel)
        out["note"] = (f"{rel} now starts {spec['display_name']}"
                       + ("; its running kernel was stopped, and the next run starts the new one." if stopped
                          else "."))
    current = ((nb.get("metadata") or {}).get("kernelspec") or {}).get("name") or "python3"
    out.update(path=rel, kernel=current, on_hub=any(s["name"] == current for s in specs))
    return out


def run(op: str, hub: Hub, session: str, **args: Any) -> Dict[str, Any]:
    if op == READ_TOOL:
        return read(hub, args.get("path"), args.get("offset") or 1, args.get("limit") or READ_LINES)
    if op == WRITE_TOOL:
        return write(hub, args.get("path"), args.get("content"))
    if op == EDIT_TOOL:
        return edit(hub, args.get("path"), args.get("old_text"), args.get("new_text"), bool(args.get("replace_all")))
    if op == SHELL_TOOL:
        return shell(hub, args.get("command"), args.get("cwd"), args.get("timeout_seconds"),
                     kernel=args.get("kernel"))
    return kernels(hub, session, args.get("path"), args.get("name"))


def shell_question(call: Dict[str, Any]) -> Optional[str]:
    if call.get("name") != SHELL_TOOL:
        return None
    from agent_runtime.ask_user import code_block, code_span

    args = call.get("args") or {}
    folder = str(args.get("cwd") or "").strip().strip("/")
    kernel = str(args.get("kernel") or "").strip()
    env = f"the environment of the kernel {code_span(kernel)}" if kernel else "the hub's default Python environment"
    return (f"Run this command on your JupyterHub, as you, in {code_span(folder) if folder else 'your home folder'}, "
            f"with {env}?\n\n"
            f"{code_block(str(args.get('command') or '').strip(), 'sh')}\n\n"
            "It can change any of your hub files and use the hub's network.")


def tool_defs(call_tool: Any) -> List[Any]:
    """The five tools, each calling ``call_tool(op, **args)`` (hub_files.tools makes the hub)."""
    from langchain_core.tools import StructuredTool

    from agent_runtime.tool_args import accept_null_defaults

    def hub_read(path: str, offset: int = 1, limit: int = READ_LINES) -> str:
        return call_tool(READ_TOOL, path=path, offset=offset, limit=limit)

    def hub_write(path: str, content: str) -> str:
        return call_tool(WRITE_TOOL, path=path, content=content)

    def hub_edit(path: str, old_text: str, new_text: str, replace_all: bool = False) -> str:
        return call_tool(EDIT_TOOL, path=path, old_text=old_text, new_text=new_text, replace_all=replace_all)

    def hub_shell(command: str, cwd: str = "", timeout_seconds: int = SHELL_SECONDS, kernel: str = "") -> str:
        return call_tool(SHELL_TOOL, command=command, cwd=cwd, timeout_seconds=timeout_seconds, kernel=kernel)

    def hub_kernels(path: str = "", name: str = "") -> str:
        return call_tool(KERNELS_TOOL, path=path, name=name)

    return [
        StructuredTool.from_function(
            func=accept_null_defaults(hub_read), name=READ_TOOL,
            description=("Read a text file in the user's JupyterHub home, in place: lines `offset` on "
                         f"(from 1), at most `limit` (default {READ_LINES}), numbered.")),
        StructuredTool.from_function(
            func=accept_null_defaults(hub_write), name=WRITE_TOOL,
            description=("Write a text file in the user's JupyterHub home, in place (missing folders "
                         "are made). A file that exists is replaced, and its version before is kept as "
                         "its restore point. Not for notebooks.")),
        StructuredTool.from_function(
            func=accept_null_defaults(hub_edit), name=EDIT_TOOL,
            description=("Change a text file in the user's JupyterHub home in place: `old_text`, which "
                         "must appear exactly once (or replace_all), becomes `new_text`. Prefer it to "
                         "hub_write for a change to part of a file. The version before is the restore point.")),
        StructuredTool.from_function(
            func=accept_null_defaults(hub_shell), name=SHELL_TOOL,
            description=("Run a shell command on the user's JupyterHub server, as the user, in folder "
                         "`cwd` of their home: the hub's packages, files and network (python main.py, "
                         "pip install, git, ls). Answers exit code, stdout and stderr. No input can be "
                         "typed, so a command that waits for input runs until `timeout_seconds` "
                         f"(default {SHELL_SECONDS}, at most {SHELL_MAX_SECONDS}). The user approves each command. "
                         # Stage 328: told "Just edit and run the notebook", the agent proposed
                         # nbconvert here, which the pane never shows.
                         "A notebook of this conversation runs in the pane's kernel with notebook_execute, "
                         "where the user watches it cell by cell; executing one here (nbconvert, papermill) "
                         "writes the hub's copy and shows nothing in the pane. "
                         "It runs in the environment of Python kernel `kernel` (default: the hub's python3), "
                         "so `python` and `pip` are that kernel's. Each kernel is its own environment, with "
                         "its own package versions: to check what a notebook's cells will import, pass the "
                         "kernel that notebook starts (hub_kernels with `path` names it).")),
        StructuredTool.from_function(
            func=accept_null_defaults(hub_kernels), name=KERNELS_TOOL,
            description=("The kernels the user's JupyterHub offers (name, display name, language). With "
                         "`path`, a notebook in the working directory: which kernel it starts; with "
                         "`name` too, make it start that one (its running kernel is stopped).")),
    ]
