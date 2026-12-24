"""Jupyter notebooks the agent reads, edits cell by cell, and runs in the sandbox (stage 192).

The maintainer's ask (2026-12-04): "a plugin that executes and edits jupyter notebooks inside the
agent env. The agent should be able to read the notebook and edit the cells."

Three tools, on a ``.ipynb`` in the conversation's working directory, the same directory
``execute_code`` and the workspace file tools use:

- ``notebook_read`` lists the cells with their index, type and source, and each output in short
  (a stream's text clipped, an image as its size). A notebook attached to the conversation, named
  by filename or file_id, is copied into the working directory first.
- ``notebook_edit`` replaces, patches (an exact snippet, as ``edit_workspace_file`` does),
  inserts or deletes one cell. A missing notebook is created by an insert. An edited cell's
  outputs are cleared, because they no longer describe its source.
- ``notebook_run`` runs the code cells from the first one down (all, or up to ``upto``), in the
  sandbox, through ``execute_code`` (``sandbox_runner.txt`` has how). The notebook is written back
  with its outputs and is offered as a download; the result says what each cell did.

Why the whole notebook from the top on every run, and not one cell: each sandbox run is a fresh
container, so there is no kernel whose state a single cell could build on. Running from the top is
what "Restart and run all" does, and it is the result a reader of the notebook will get.

Stage 210 adds the other way of working, a live kernel (``kernel_tools.py``):

- ``notebook_execute`` runs one cell or a range in the notebook's own IPython kernel, kept alive
  in the sandbox (``agent_runtime/live_kernels.py``), so a cell builds on the state the earlier
  ones left, and ``%`` magics and ``!`` lines run;
- ``notebook_kernel`` reports, interrupts, restarts or shuts down that kernel.

After every notebook tool call the notebook is sent to the page (``live.py``, a ``notebook``
stream event), where the notebook pane shows it and lets the user run or edit a cell through the
panel actions this manifest declares.

Only code that the sandbox runs ever executes a cell. This module reads and writes JSON in the
workspace and starts the run; it never executes a cell itself.
"""
from __future__ import annotations

import json
import re
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from agent_runtime.plugins.manifest import ANALYZE, OWN_LIMIT, Plugin, ToolFlags

RUNNER = ".notebook/runner.py"
JOB = ".notebook/job.json"
OUTPUT_CHARS = 1500           # of one output, shown by notebook_read and notebook_run
READ_CHARS = 30000            # of one notebook_read result, before the remaining cells are left out
ACTIONS = ("replace", "patch", "insert", "delete", "move")
LIST_LIMIT = 100
_PIP_RE = re.compile(r"^\s*[!%]\s*pip\s+install\s+(.+)$")

EMPTY = {
    "cells": [],
    "metadata": {"kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
                 "language_info": {"name": "python"}},
    "nbformat": 4,
    "nbformat_minor": 5,
}


class NotebookError(ValueError):
    """A request the notebook cannot satisfy, with what to do instead."""


# --- the notebook as data ------------------------------------------------------------------------

def source_of(cell: Dict[str, Any]) -> str:
    src = cell.get("source", "")
    return "".join(src) if isinstance(src, list) else str(src or "")


def _as_lines(text: str) -> List[str]:
    return str(text or "").splitlines(True)


def load(path: Path) -> Dict[str, Any]:
    try:
        nb = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise NotebookError(f"{path.name} is not a readable notebook: {exc}") from exc
    if not isinstance(nb, dict) or not isinstance(nb.get("cells"), list):
        raise NotebookError(f"{path.name} has no list of cells, so it is not a Jupyter notebook")
    if int(nb.get("nbformat") or 0) < 4:
        raise NotebookError(f"{path.name} is nbformat {nb.get('nbformat')}; only version 4 is read")
    return nb


def save(path: Path, nb: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(nb, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


def keep(path: Path, rel: str) -> Dict[str, str]:
    """Copy the notebook ``rel`` into the conversation's files, over the copy kept before. Its working folder goes
    when the conversation is not used for three days, and what the user changed used to go with it (stage 398).
    Returns what the result has to say when that did not work, and nothing when it did."""
    from agent_runtime.file_store import StoreFull, create_output_file_from_path, current_session

    if not current_session():               # nobody's file: no conversation would find it again
        return {}
    try:
        create_output_file_from_path(path, filename=rel, workspace_path=rel)
    except (StoreFull, OSError) as exc:
        return {"not_kept": f"the notebook is saved for now, but no lasting copy of it could be made: {exc}"}
    return {}


def _kept(name: str) -> Optional[Dict[str, Any]]:
    """The copy ``keep`` made of the notebook ``name`` (its path or its file's name), unless a file of that name
    came to the conversation later."""
    from agent_runtime.file_store import conversation_files

    return next((r for filename, r in conversation_files().items()
                 if r.get("workspace_path") and name in (r["workspace_path"], filename)), None)


def new_cell(cell_type: str, source: str) -> Dict[str, Any]:
    if cell_type not in ("code", "markdown", "raw"):
        raise NotebookError(f"cell_type {cell_type!r} is not one of code, markdown, raw")
    cell: Dict[str, Any] = {"cell_type": cell_type, "id": uuid.uuid4().hex[:8], "metadata": {},
                            "source": _as_lines(source)}
    if cell_type == "code":
        cell.update(outputs=[], execution_count=None)
    return cell


def _clip(text: str, limit: int = OUTPUT_CHARS) -> str:
    text = str(text or "")
    if len(text) <= limit:
        return text
    head = int(limit * 0.7)
    return text[:head] + f"\n[... {len(text) - limit} characters not shown ...]\n" + text[-(limit - head):]


def output_summary(output: Dict[str, Any]) -> Dict[str, Any]:
    """One output as the model reads it: text clipped, an image as its kind and size."""
    kind = output.get("output_type")
    if kind == "stream":
        return {"type": output.get("name", "stdout"), "text": _clip(source_of({"source": output.get("text")}))}
    if kind == "error":
        tb = output.get("traceback") or []
        return {"type": "error", "ename": output.get("ename"), "evalue": _clip(output.get("evalue"), 500),
                "traceback": _clip(re.sub(r"\x1b\[[0-9;]*m", "", "".join(tb)), 1200)}
    data = output.get("data") or {}
    out: Dict[str, Any] = {"type": kind}
    if "text/plain" in data:
        out["text"] = _clip(source_of({"source": data["text/plain"]}))
    images = [m for m in data if m.startswith("image/")]
    if images:
        raw = data[images[0]]
        size = len(raw if isinstance(raw, str) else "".join(raw)) * 3 // 4
        out["image"] = f"{images[0]}, about {max(1, size // 1024)} KB"
    if "text/html" in data and "text" not in out:
        out["text"] = _clip(source_of({"source": data["text/html"]}))
    return out


def cell_view(index: int, cell: Dict[str, Any], *, outputs: bool = True) -> Dict[str, Any]:
    view: Dict[str, Any] = {"index": index, "type": cell.get("cell_type"), "source": source_of(cell)}
    if cell.get("cell_type") == "code":
        view["execution_count"] = cell.get("execution_count")
        if outputs:
            view["outputs"] = [output_summary(o) for o in cell.get("outputs") or []]
    return view


def _range(cells: Optional[str], total: int) -> range:
    """"" for all, "3" for one, "2-5" for a span (inclusive), "4-" from 4 to the last (stage 328:
    going on from a cell just fixed, without counting the cells)."""
    raw = str(cells or "").strip()
    if not raw:
        return range(total)
    match = re.fullmatch(r"(\d+)\s*(?:(-)\s*(\d+)?)?", raw)
    if not match:
        raise NotebookError(f"cells {raw!r} is not a cell index or a range like '2-5' or '4-'")
    lo = int(match.group(1))
    hi = int(match.group(3)) if match.group(3) is not None else (total - 1 if match.group(2) else lo)
    if match.group(2) and match.group(3) is None and lo >= total:
        hi = lo                                  # reported below, as an index past the end
    # Refused, not clamped (stage 322.1): deepseek-v4-flash passed cells='1-3' for the three cells
    # of a three-cell notebook, counting from 1 as the steps and the pane do. Clamped, that ran
    # indexes 1 and 2, skipped the first cell, and failed on a NameError it could not explain.
    if hi < lo or hi >= total:
        if total == 0:
            raise NotebookError("the notebook has no cells")
        raise NotebookError(
            f"cells={raw!r} asks for index {hi if hi >= total else lo}, but the notebook has {total} "
            f"cell{'s' if total != 1 else ''}, indexes 0 to {total - 1}: `cells` counts from 0, so "
            f"index 0 is cell 1 as the user counts. All of them: cells='' or '0-{total - 1}'")
    return range(lo, hi + 1)


def cells_named(indexes: List[int], total: int) -> str:
    """The cells a call touched, as the user counts them and as the tool does (stage 322.1)."""
    if not indexes:
        return "none"
    if len(indexes) == 1:
        return f"cell {indexes[0] + 1} of {total} (index {indexes[0]})"
    if indexes == list(range(indexes[0], indexes[-1] + 1)):
        return (f"cells {indexes[0] + 1} to {indexes[-1] + 1} of {total} "
                f"(indexes {indexes[0]} to {indexes[-1]})")
    return (f"cells {', '.join(str(i + 1) for i in indexes)} of {total} "
            f"(indexes {', '.join(str(i) for i in indexes)})")


def read(nb: Dict[str, Any], cells: Optional[str] = None, outputs: bool = True) -> Dict[str, Any]:
    picked = _range(cells, len(nb["cells"]))
    views, used, cut = [], 0, None
    for i in picked:
        view = cell_view(i, nb["cells"][i], outputs=outputs)
        size = len(json.dumps(view))
        if views and used + size > READ_CHARS:
            cut = i
            break
        views.append(view)
        used += size
    out: Dict[str, Any] = {"cells_total": len(nb["cells"]), "cells": views}
    if cut is not None:
        out["more"] = (f"cells {cut} to {picked[-1]} were left out to keep this short; read them "
                       f"with cells='{cut}-{picked[-1]}'")
    return out


def edit(nb: Dict[str, Any], action: str, *, index: Optional[int], source: Optional[str],
         cell_type: Optional[str], old_text: Optional[str], new_text: Optional[str],
         to: Optional[int] = None) -> Dict[str, Any]:
    """Apply one edit to ``nb`` in place and return the cell as it now reads (or the deletion)."""
    cells = nb["cells"]
    action = str(action or "").strip().lower()
    if action not in ACTIONS:
        raise NotebookError(f"action {action!r} is not one of {', '.join(ACTIONS)}")
    if action == "insert":
        at = len(cells) if index is None else int(index)
        if not 0 <= at <= len(cells):
            raise NotebookError(f"insert index {at} is outside 0 to {len(cells)} (the end)")
        cells.insert(at, new_cell(cell_type or "code", source or ""))
        return {"inserted": cell_view(at, cells[at])}
    if action == "patch" and index is None:
        if not old_text:
            raise NotebookError("patch needs old_text, the exact snippet to replace")
        hits = [i for i, c in enumerate(cells) if old_text in source_of(c)]
        if len(hits) != 1:
            raise NotebookError(
                f"old_text appears in {len(hits)} cells" + (f" ({hits[:10]})" if hits else "")
                + "; pass index to say which cell, or quote more of it")
        index = hits[0]
    if index is None:
        raise NotebookError(f"{action} needs index, the cell's number from notebook_read")
    index = int(index)
    if not 0 <= index < len(cells):
        raise NotebookError(f"index {index} is outside the notebook's {len(cells)} cells "
                            f"(0 to {len(cells) - 1})")
    cell = cells[index]
    if action == "delete":
        cells.pop(index)
        return {"deleted": index, "cells_total": len(cells)}
    if action == "move":
        # The pane's Move up and Move down (stage 327); the cell keeps its id, source and outputs.
        if to is None:
            raise NotebookError("move needs to, the index the cell is to have afterwards")
        to = int(to)
        if not 0 <= to < len(cells):
            raise NotebookError(f"move to {to} is outside the notebook's {len(cells)} cells "
                                f"(0 to {len(cells) - 1})")
        cells.insert(to, cells.pop(index))
        return {"moved": index, "to": to, "cell": cell_view(to, cells[to])}
    if action == "replace":
        if source is None:
            raise NotebookError("replace needs source, the cell's whole new text")
        text = source
    else:
        if not old_text:
            raise NotebookError("patch needs old_text, the exact snippet to replace")
        current = source_of(cell)
        hits = current.count(old_text)
        if hits != 1:
            raise NotebookError(
                f"old_text appears {hits} times in cell {index}; "
                + ("read the cell and copy the text exactly, indentation included" if hits == 0
                   else "quote more of it to make it unique"))
        text = current.replace(old_text, new_text or "")
    if cell_type and cell_type != cell.get("cell_type"):
        replacement = new_cell(cell_type, text)
        replacement["id"] = cell.get("id", replacement["id"])
        cells[index] = cell = replacement
    else:
        cell["source"] = _as_lines(text)
        if cell.get("cell_type") == "code":
            cell["outputs"], cell["execution_count"] = [], None
    return {"edited": cell_view(index, cell)}


def pip_lines(nb: Dict[str, Any], upto: Optional[int]) -> List[str]:
    """Packages a ``!pip install`` or ``%pip install`` line of a code cell asks for."""
    found: List[str] = []
    for i, cell in enumerate(nb["cells"]):
        if upto is not None and i > upto:
            break
        if cell.get("cell_type") != "code":
            continue
        for line in source_of(cell).splitlines():
            match = _PIP_RE.match(line)
            if match:
                found += [w for w in match.group(1).split() if not w.startswith("-")]
    return found


def code_of(nb: Dict[str, Any], upto: Optional[int]) -> str:
    return "\n".join(source_of(c) for i, c in enumerate(nb["cells"])
                     if c.get("cell_type") == "code" and (upto is None or i <= upto))


def run_report(nb: Dict[str, Any], run_id: str) -> Dict[str, Any]:
    """What this run did, from the cells it marked, and the notebook without its marks."""
    ran, error = [], None
    for i, cell in enumerate(nb["cells"]):
        mark = (cell.get("metadata") or {}).pop("iguide_run", None)
        if not isinstance(mark, dict) or mark.get("id") != run_id:
            continue
        view = cell_view(i, cell)
        if mark.get("skipped_lines"):
            view["not_run"] = {"lines": mark["skipped_lines"][:10],
                               "why": "IPython magics and shell commands are not Python; a "
                                      "'!pip install' becomes the run's dependencies instead"}
        ran.append(view)
        errors = [o for o in view.get("outputs", []) if o.get("type") == "error"]
        if errors:
            error = {"cell": i, **errors[0]}
    return {"ran": ran, "error": error}


# --- the conversation's notebooks (stage NB1) ----------------------------------------------------

def _skip(rel: Path) -> bool:
    return any(part.startswith(".") or part == "skills" for part in rel.parts[:-1])


def list_notebooks(workspace: Optional[Path]) -> List[Dict[str, Any]]:
    """The conversation's notebooks: those in its working directory, and those attached or
    written to its files that are not copied in yet (the first read copies one)."""
    from agent_runtime.file_store import current_owner, current_session, find_files, record_owner

    found: Dict[str, Dict[str, Any]] = {}
    if workspace is not None and workspace.is_dir():
        for path in sorted(workspace.rglob("*.ipynb")):
            rel = path.relative_to(workspace)
            if path.is_file() and not _skip(rel):
                found[rel.as_posix()] = {"path": rel.as_posix(), "where": "working directory"}
            if len(found) >= LIST_LIMIT:
                break
    session = current_session()
    if session:
        owner = current_owner()
        for record in find_files(suffix=".ipynb", session=session, include_unowned=False,
                                 limit=LIST_LIMIT):
            name = str(record.get("workspace_path") or record.get("filename") or "")
            if (name and name not in found and record.get("session") == session
                    and record_owner(record) == owner):
                found[name] = {"path": name, "where": "conversation files",
                               "file_id": record.get("file_id")}
    return list(found.values())[:LIST_LIMIT]


# --- the tools --------------------------------------------------------------------------------

def make_notebook_tools(session_id: Optional[str], input_file_ids: Optional[List[str]] = None,
                        executor: Any = None) -> List[Any]:
    from langchain_core.tools import StructuredTool

    from agent_runtime.tool_args import accept_null_defaults

    if not session_id:
        return []

    def _fail(exc: Exception) -> str:
        return json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False)

    def _workspace() -> Path:
        from agent_runtime.code_execution import session_workspace_dir

        ws = session_workspace_dir(session_id)
        if ws is None:
            raise NotebookError("this conversation has no working directory for notebooks")
        return ws

    def _target(path: str) -> Path:
        from agent_runtime.code_execution import resolve_workspace_file

        if not str(path or "").strip().lower().endswith(".ipynb") and not \
                re.fullmatch(r"file_[0-9a-f]{12}", str(path or "").strip()):
            raise NotebookError(f"{path!r} does not end in .ipynb; name the notebook's file")
        return resolve_workspace_file(session_id, path)

    def _find(path: str) -> Path:
        """The notebook in the working directory, copying it in from the conversation's files
        (by filename or file_id) the first time it is named."""
        target = _target(path)
        if target.is_file():
            return target
        from agent_runtime import langchain_exec_tools as lex
        from agent_runtime.file_store import get_file_record, resolve_file_id

        name = str(path).strip()
        record = _kept(name)
        if record is not None:
            pass
        elif re.fullmatch(r"file_[0-9a-f]{12}", name):
            ok, _refused = lex._readable_ids([name])
            record = get_file_record(name) if ok else None
        else:
            for fid in input_file_ids or []:
                rec = get_file_record(fid)
                if rec and rec.get("filename") == name:
                    record = rec
                    break
            if record is None:
                found = lex._conversation_files_named_in(json.dumps(name), set(), None)
                record = found[0] if found else None
        if record is None:
            raise NotebookError(
                f"no notebook {name!r} in the working directory or among this conversation's "
                "files; notebook_edit with action='insert' creates a new one")
        record = _kept(str(record.get("filename"))) or record
        filename = str(record.get("workspace_path") or record.get("filename") or name)
        if not filename.lower().endswith(".ipynb"):
            raise NotebookError(f"{name!r} is {filename!r}, not a notebook")
        dest = _target(filename)
        if dest.is_file():
            # The working copy was made from this file before and may hold edits and outputs
            # since. Copying again by file_id threw them away (measured, stage NB1).
            return dest
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(resolve_file_id(record["file_id"]).read_bytes())
        return dest

    def _rel(target: Path) -> str:
        return target.relative_to(_workspace().resolve()).as_posix()

    def notebook_read(path: str = "", cells: str = "", outputs: bool = True) -> str:
        if not str(path or "").strip():
            try:
                ws = _workspace()
            except NotebookError:
                ws = None
            return json.dumps({"ok": True, "notebooks": list_notebooks(ws)}, ensure_ascii=False)
        try:
            target = _find(path)
            out = {"ok": True, "path": _rel(target), **read(load(target), cells, outputs)}
        except (NotebookError, ValueError, OSError) as exc:
            return _fail(exc)
        return json.dumps(out, ensure_ascii=False)

    def notebook_edit(path: str, action: str, index: Optional[int] = None,
                      source: Optional[str] = None, cell_type: Optional[str] = None,
                      old_text: Optional[str] = None, new_text: Optional[str] = None,
                      to: Optional[int] = None) -> str:
        try:
            try:
                target = _find(path)
                nb = load(target)
            except NotebookError:
                if str(action).strip().lower() != "insert":
                    raise
                target = _target(path)
                if target.exists():
                    raise
                nb = json.loads(json.dumps(EMPTY))
            got = edit(nb, action, index=index, source=source, cell_type=cell_type,
                       old_text=old_text, new_text=new_text, to=to)
            save(target, nb)
        except (NotebookError, ValueError, OSError) as exc:
            return _fail(exc)
        got.update(keep(target, _rel(target)))
        return json.dumps({"ok": True, "path": _rel(target), "cells_total": len(nb["cells"]), **got},
                          ensure_ascii=False)

    def notebook_run(path: str, upto: Optional[int] = None, dependencies: Optional[List[str]] = None,
                     timeout_seconds: Optional[int] = None, purpose: Optional[str] = None) -> str:
        from agent_runtime import langchain_exec_tools as lex
        from agent_runtime.code_execution import NO_NETWORK, _infer_deps, found_no_network

        try:
            target = _find(path)
            nb = load(target)
            rel = _rel(target)
            if upto is not None and not 0 <= int(upto) < len(nb["cells"]):
                raise NotebookError(f"upto {upto} is outside the notebook's {len(nb['cells'])} cells")
            code = code_of(nb, upto)
            if not code.strip():
                raise NotebookError("the notebook has no code cells to run")
            ws = _workspace()
            run_id = uuid.uuid4().hex[:12]
            runner = ws / RUNNER
            runner.parent.mkdir(parents=True, exist_ok=True)
            runner.write_text(Path(__file__).with_name("sandbox_runner.txt").read_text(encoding="utf-8"),
                              encoding="utf-8")
            (ws / JOB).write_text(json.dumps({"path": rel, "upto": upto, "run_id": run_id}),
                                  encoding="utf-8")
        except (NotebookError, ValueError, OSError) as exc:
            return _fail(exc)
        # The cells' own inputs and imports, found the way execute_code finds a program's: the
        # runner is the program it sees, and it names none of them.
        named, _refused = lex._readable_ids(lex._file_ids_named_in(code))
        by_name = [r["file_id"] for r in lex._conversation_files_named_in(code, set(), ws)]
        deps = [str(d) for d in (dependencies or []) if str(d).strip()]
        deps += [d for d in pip_lines(nb, upto) if d not in deps]
        deps += _infer_deps(code, deps)
        # The working copy IS the notebook. An attachment of the same name staged beside it
        # replaced it in /work, so the original ran and came back as the working copy, undoing
        # every edit since (measured in the browser, stage NB1).
        from agent_runtime.file_store import get_file_record

        attached = [fid for fid in input_file_ids or []
                    if str((get_file_record(fid) or {}).get("filename") or "") != rel]
        tool = lex.make_code_execution_tools(executor=executor, default_input_file_ids=attached or None,
                                             session_id=session_id)[0]
        args: Dict[str, Any] = {"entrypoint": RUNNER, "label": f"notebook_{Path(rel).stem}",
                                "purpose": purpose or f"run the notebook {Path(rel).name}"}
        if deps:
            args["dependencies"] = deps
        if named or by_name:
            args["input_files"] = list(dict.fromkeys([*named, *by_name]))
        if timeout_seconds:
            args["timeout_seconds"] = timeout_seconds
        try:
            run = json.loads(tool.invoke(args))
        except Exception as exc:  # noqa: BLE001 - a run that cannot start is the answer
            return _fail(exc)
        total = len(nb["cells"])
        try:
            after = load(target)
            report = run_report(after, run_id)
            save(target, after)                      # without the run marks
            report.update(keep(target, rel))
            total = len(after["cells"])
        except NotebookError as exc:
            report = {"ran": [], "error": None, "notebook_error": str(exc)}
        out: Dict[str, Any] = {"ok": bool(report["ran"]) and report["error"] is None
                               and not run.get("timed_out") and run.get("exit_code") == 0,
                               "path": rel, "cells_total": total, "upto": upto, **report}
        if not report["ran"]:
            out["stderr"] = _clip(str(run.get("stderr") or run.get("error") or ""), 3000)
        for key in ("timed_out", "stuck_at", "installed", "interrupted", "review", "input_file_errors"):
            if run.get(key):
                out[key] = run[key]
        artifacts = [a for a in run.get("artifacts") or []
                     if a.get("filename") not in ("runner.py", "job.json")]
        book = [a for a in artifacts if a.get("filename") == Path(rel).name]
        if book:
            out["notebook"] = book[0]                 # the executed notebook, as a download
        others = [a for a in artifacts if a not in book]
        if others:
            out["files"] = others                    # what the cells wrote
        out["note"] = ("Each run starts a fresh interpreter and runs the code cells from the top, "
                       "like 'Restart and run all'; the first error stops it.")
        if run.get("no_network") or (run.get("backend") == "docker"
                                     and found_no_network(json.dumps([c.get("outputs") for c in report["ran"]]))):
            out["no_network"] = True
            out["note"] = f"{NO_NETWORK} {out['note']}"
        return json.dumps(out, ensure_ascii=False, default=str)

    def notebook_execute(path: str, cells: str = "", timeout_seconds: Optional[int] = None,
                         dependencies: Optional[List[str]] = None, restart: bool = False) -> str:
        from .kernel_tools import _json, execute_cells

        try:
            target = _find(path)
            out = execute_cells(session=session_id, ws=_workspace(), target=target, rel=_rel(target),
                                cells=cells, timeout_seconds=timeout_seconds,
                                dependencies=dependencies, restart_first=bool(restart),
                                executor=executor)
        except (NotebookError, ValueError, OSError) as exc:
            return _fail(exc)
        return _json(out)

    def notebook_kernel(path: str = "", action: str = "status") -> str:
        from .kernel_tools import _json, kernel_action

        try:
            rel = _rel(_target(path)) if str(path or "").strip() else None
            out = kernel_action(ws=_workspace(), rel=rel, action=action, session=session_id,
                                executor=executor)
        except (NotebookError, ValueError, OSError) as exc:
            return _fail(exc)
        return _json(out)

    return [
        StructuredTool.from_function(
            func=accept_null_defaults(notebook_execute), name="notebook_execute",
            description=(
                "Run code cells of a notebook in its live Jupyter (IPython) kernel, the kernel the "
                "notebook pane shows, as a person runs cells in Jupyter: the kernel keeps its "
                "variables between calls, so a cell can use what earlier cells defined, and %magics "
                "and !shell lines run. `cells` are notebook_read's indexes, counted from 0 (index 0 "
                "is the first cell): '3' for one, '2-5' for a span, '4-' from 4 to the last, '' for "
                "all, in order; the first error stops, and the result says how to go on from it. "
                "The pane shows each cell running and its output as it arrives, and each cell's "
                "outputs are saved into the notebook as it finishes. The kernel starts on first use "
                "(a new kernel has run nothing yet); `restart=true` restarts it first. Outputs are "
                "summarised here; files the cells wrote are offered as downloads. Packages the "
                "cells import, '!pip install' lines and `dependencies` are installed before the "
                "cells run, which reach the network only as execute_code's runs do. `timeout_seconds`: the whole call, default "
                "300, at most 1800; a cell past it is interrupted."),
        ),
        StructuredTool.from_function(
            func=accept_null_defaults(notebook_kernel), name="notebook_kernel",
            description=(
                "The live kernel of a notebook (see notebook_execute). `action`: 'status' (with "
                "no `path`, every kernel of this conversation), 'start' one without running a "
                "cell, 'interrupt' a running cell, 'restart' (every variable is lost), 'shutdown'. "
                "Idle kernels shut down by themselves after a while."),
        ),
        StructuredTool.from_function(
            func=accept_null_defaults(notebook_read), name="notebook_read",
            description=(
                "Read a Jupyter notebook (.ipynb) in this conversation's working directory: each "
                "cell's index, type and source, and its outputs in short (text clipped, images by "
                "size). A notebook attached to the conversation can be named by filename or "
                "file_id; it is copied into the working directory. `cells`: '' for all, '3' or "
                "'2-5', indexes counted from 0. `outputs=false` leaves outputs out. With no `path`, lists the "
                "conversation's notebooks."),
        ),
        StructuredTool.from_function(
            func=accept_null_defaults(notebook_edit), name="notebook_edit",
            description=(
                "Change one cell of a notebook in the working directory. `action`: 'replace' "
                "(`source` is the cell's whole new text), 'patch' (`old_text` must appear exactly "
                "once in cell `index`, or in exactly one cell when `index` is left out, and becomes "
                "`new_text`), 'insert' (a new cell of `cell_type` code|markdown|raw with `source`, "
                "before `index`, or at the end), 'delete', 'move' (cell `index` goes to index `to`, "
                "outputs kept). Indexes are notebook_read's. An insert "
                "into a notebook that does not exist creates it. An edited code cell's outputs "
                "are cleared."),
        ),
        StructuredTool.from_function(
            func=accept_null_defaults(notebook_run), name="notebook_run",
            description=(
                "Run a notebook's code cells in the sandbox, in order from the first, in a fresh "
                "interpreter (like 'Restart and run all'), all of them or up to cell `upto`. That "
                "interpreter is not the kernel the notebook pane shows (where a hub runs kernels, "
                "it is not on the hub and lacks the hub's packages), and the pane shows the outputs "
                "only when the whole run ends. The "
                "first error stops the run. The notebook is saved with its outputs (stdout, the "
                "last expression's value, display(), matplotlib figures) and offered as a "
                "download; the result gives each cell's outputs in short and the error with its "
                "cell index. Packages a cell imports, and a '!pip install' line's, are installed "
                "before the run (whose network is execute_code's), and `dependencies` adds "
                "more. Files attached to the conversation are in the working directory, as for "
                "execute_code. `purpose`: a few words for the user."),
        ),
    ]


def _tools(ctx: Any) -> List[Any]:
    return make_notebook_tools(ctx.child_thread("codeexec"), ctx.file_ids_or_none())


def _when(ctx: Any) -> bool:
    from agent_runtime.code_execution import is_code_exec_enabled

    on = ctx.code_exec if ctx.code_exec is not None else is_code_exec_enabled()
    # A new capability works in the single loop only (AGENTS.md: the peers are frozen).
    return bool(on and ctx.thread_id and ctx.handles.get("single_loop"))


def prompt_sections(ctx: Any) -> Optional[List[str]]:
    return ["\nJupyter notebooks: notebook_execute runs cells in the live kernel the notebook pane "
            "shows, which keeps its state between calls, as in Jupyter; the user watches each cell "
            "run and its output arrive there, and each cell's outputs are saved as it finishes. A "
            "cell that fails stops the run at that cell, which notebook_edit can change in the same "
            "notebook (patch or replace), and notebook_execute(cells='<that index>-') then goes on "
            "from it with the earlier cells' variables still defined. notebook_run runs the whole "
            "notebook from the top in a separate fresh interpreter, not the pane's kernel, the "
            "result a reader gets. The user can run or edit cells in the pane too, so read a cell "
            "again before patching it. When the user has a notebook open in the pane, a step note "
            "names it.\n"]


#: The notebook panel (stages NB1, 210.2 and 210.4). The page's ``notebook`` widget draws it: a
#: picker, the cells with their outputs, the kernel's state. These controls are everything its
#: buttons may do. The tool buttons run through panel_run (guards, the turn log, a ledger row the
#: agent's next turn reads), and a value written here as it is ("replace", "interrupt", ``True``)
#: is the only value its button can send. Asking about a cell is not a button since 210.4: the
#: user selects cells and writes to the agent in the chat (``selection``).
PANEL = {
    "title": "Notebook", "slot": "composer", "widget": "notebook",
    "controls": [
        {"type": "text", "text": (
            # Where the kernel runs is the pane's to say, from the kernel's own state: the
            # sandbox by default, a JupyterHub with AGENT_NOTEBOOK_KERNEL=hub (stage 193.3).
            "Cells run in a live kernel that keeps its variables between runs, as in Jupyter; "
            "Run all restarts it and runs every cell from the top.")},
        {"type": "input", "id": "path", "label": "Notebook"},
        {"type": "input", "id": "index", "label": "Cell index (from 0, as the tools count)"},
        {"type": "source", "id": "source", "label": "Cell source", "language": "python"},
        {"type": "input", "id": "last", "label": "The notebook's last cell index"},
        {"type": "input", "id": "to", "label": "Index the cell moves to"},
        {"type": "input", "id": "cell_type", "label": "Cell type (code or markdown)"},
        {"type": "button", "label": "Open", "action": "tool", "tool": "notebook_read",
         "args": {"path": "{path}"}},
        {"type": "button", "label": "Run this cell", "action": "tool", "tool": "notebook_execute",
         "args": {"path": "{path}", "cells": "{index}"}},
        {"type": "button", "label": "Run all", "action": "tool", "tool": "notebook_execute",
         "args": {"path": "{path}", "restart": True}},
        # Opening a notebook starts its kernel, as Jupyter does; the chip then asks how it is,
        # quietly (record: false, no ledger row: the agent's next turn has no use for a poll).
        {"type": "button", "label": "Start kernel", "action": "tool", "tool": "notebook_kernel",
         "args": {"path": "{path}", "action": "start"}},
        {"type": "button", "label": "Kernel status", "action": "tool", "tool": "notebook_kernel",
         "args": {"path": "{path}", "action": "status"}, "record": False},
        {"type": "button", "label": "Interrupt", "action": "tool", "tool": "notebook_kernel",
         "args": {"path": "{path}", "action": "interrupt"}},
        {"type": "button", "label": "Restart", "action": "tool", "tool": "notebook_kernel",
         "args": {"path": "{path}", "action": "restart"}},
        {"type": "button", "label": "Save cell", "action": "tool", "tool": "notebook_edit",
         "args": {"path": "{path}", "action": "replace", "index": "{index}", "source": "{source}"}},
        # The pane's add-cell buttons and its right-click menu on a cell (stage 327). `last` is
        # the notebook's last index, filled in by the pane.
        {"type": "button", "label": "Run from here", "action": "tool", "tool": "notebook_execute",
         "args": {"path": "{path}", "cells": "{index}-{last}"}},
        {"type": "button", "label": "Run up to here", "action": "tool", "tool": "notebook_execute",
         "args": {"path": "{path}", "cells": "0-{index}"}},
        {"type": "button", "label": "Insert cell", "action": "tool", "tool": "notebook_edit",
         "args": {"path": "{path}", "action": "insert", "index": "{index}", "cell_type": "{cell_type}"}},
        {"type": "button", "label": "Move cell", "action": "tool", "tool": "notebook_edit",
         "args": {"path": "{path}", "action": "move", "index": "{index}", "to": "{to}"}},
        {"type": "button", "label": "Change cell type", "action": "tool", "tool": "notebook_edit",
         "args": {"path": "{path}", "action": "replace", "index": "{index}", "source": "{source}",
                  "cell_type": "{cell_type}"}},
        {"type": "button", "label": "Delete cell", "action": "tool", "tool": "notebook_edit",
         "args": {"path": "{path}", "action": "delete", "index": "{index}"}},
    ],
}

from . import live as _live  # noqa: E402
from . import selection as _selection  # noqa: E402


def _describe(tool, args, name):
    """A notebook call in words (stage 322): the notebook by its name, its cells counted from 1."""
    from agent_runtime import tool_phrases as phrases

    book = phrases.named(args.get("path"), name)
    if tool == "notebook_read":
        return phrases.join("Reading", f"{phrases.cells(args.get('cells'))} of" if phrases.cells(args.get("cells")) else "",
                    "the notebook", book)
    if tool == "notebook_edit":
        action, n = str(args.get("action") or "").strip().lower(), phrases.cell(args.get("index"))
        if action == "insert":
            return phrases.join("Adding a cell", f"at position {n}" if n else "at the end", "of the notebook", book)
        if action == "move":
            to = phrases.cell(args.get("to"))
            return phrases.join("Moving", f"cell {n}" if n else "a cell", f"to position {to}" if to else "",
                                "in the notebook", book)
        return phrases.join("Deleting" if action == "delete" else "Editing", f"cell {n}" if n else "a cell",
                    "of the notebook", book)
    if tool == "notebook_run":
        n = phrases.cell(args.get("upto"))
        return phrases.join("Running the notebook", book, f"up to cell {n}" if n else "")
    if tool == "notebook_execute":
        return phrases.join("Running", f"{phrases.cells(args.get('cells'))} of" if phrases.cells(args.get("cells")) else "",
                    "the notebook", book)
    if tool == "notebook_kernel":
        action = str(args.get("action") or "status").strip().lower()
        verb = {"restart": "Restarting", "shutdown": "Shutting down", "interrupt": "Interrupting",
                "start": "Starting"}.get(action, "Checking")
        return phrases.join(verb, "the kernel of", book or "the notebook")
    return None


PLUGIN = Plugin(
    id="notebook", peers=ANALYZE, order=205, tools=_tools, when=_when, describe=_describe,
    # None answered from the turn's log: a read must see the last edit, and a run has effects.
    flags={"notebook_read": ToolFlags(idempotent=False),
           "notebook_edit": ToolFlags(idempotent=False),
           "notebook_kernel": ToolFlags(idempotent=False),
           # A run is an execution record (stage 197): notebook_run runs execute_code itself, and
           # notebook_execute runs cells in the sandbox's live kernel (stage 210). Both end at the
           # call's own timeout_seconds.
           "notebook_run": ToolFlags(idempotent=False, executes_code=True, timeout_s=OWN_LIMIT),
           "notebook_execute": ToolFlags(idempotent=False, executes_code=True, timeout_s=OWN_LIMIT)},
    after_tool=_live.after_tool, events=frozenset({_live.EVENT}), panel=PANEL,
    prompt_sections=prompt_sections,
    # The cells the user selected in the pane: where, from the page; what, from the file.
    request_fields=_selection.FIELDS,
    read_request=_selection.read_request, bind_request=_selection.bind_request,
    step_context=_selection.step_context,
    about="reading, editing and running Jupyter notebooks, in a live kernel or from the top; cells "
          "run in the sandbox",
    summary="reading, editing cell by cell, and running Jupyter notebooks in a live kernel in the "
            "sandbox",
    summary_order=155,
    enabled_by="code execution, in the single loop",
)
