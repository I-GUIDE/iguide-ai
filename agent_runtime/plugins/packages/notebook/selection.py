"""Cells the user selected in the notebook pane, as context for their message (stage 210.4).

The page sends only where the selection is: ``notebookSelection: {"path", "cells": [indexes]}``.
The cells themselves (source, outputs, error) are read here from the notebook in the
conversation's working directory, the file the notebook tools work on. So the model sees each
cell as it is saved, not as a page says it is, and a page cannot put text in front of the model
by calling it a cell.

The text goes to the model through ``step_context``, which the single loop stores in the history
as a marked message, so the conversation's record holds what the question was about.
"""
from __future__ import annotations

import contextvars
import re
from typing import Any, Dict, List, Mapping, Optional

#: The request fields, camel and snake, as every request field is accepted.
FIELDS = frozenset({"notebookSelection", "notebook_selection"})
MAX_CELLS = 20
# The single loop keeps at most 2,000 characters of one plugin's step note (code_loop
# STEP_CONTEXT_MAX_CHARS), so the cells are cut to fit, saying so, and notebook_read has the rest.
_SOURCE_CHARS = 700
_OUTPUT_CHARS = 400
_TOTAL_CHARS = 1900
_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")

_SELECTED: contextvars.ContextVar[Optional[Dict[str, Any]]] = contextvars.ContextVar(
    "notebook_selection", default=None)


def clean(raw: Any) -> Optional[Dict[str, Any]]:
    """``{"path", "cells"}`` from what a client sent, or ``None``: a relative ``.ipynb`` path and
    up to ``MAX_CELLS`` distinct cell indexes (from 0), sorted."""
    if not isinstance(raw, Mapping):
        return None
    path = str(raw.get("path") or "").strip()
    if not path.lower().endswith(".ipynb") or path.startswith("/") or len(path) > 512:
        return None
    cells = raw.get("cells")
    if not isinstance(cells, list):
        return None
    picked = sorted({c for c in cells if isinstance(c, int) and not isinstance(c, bool) and 0 <= c < 100000})
    if not picked:
        return None
    return {"path": path, "cells": picked[:MAX_CELLS]}


def read_request(body: Mapping[str, Any]) -> Mapping[str, Any]:
    for name in FIELDS:
        got = clean(body.get(name))
        if got:
            return {"notebookSelection": got}
    return {}


def bind_request(fields: Mapping[str, Any]) -> Any:
    token = _SELECTED.set(clean(fields.get("notebookSelection")))
    return lambda: _SELECTED.reset(token)


def current() -> Optional[Dict[str, Any]]:
    return _SELECTED.get()


def _lines(text: str, limit: int) -> str:
    text = _ANSI.sub("", text)
    return text if len(text) <= limit else text[:limit] + f"\n… ({len(text) - limit} more characters)"


def _outputs(cell: Mapping[str, Any]) -> List[str]:
    out: List[str] = []
    for o in cell.get("outputs") or []:
        kind = o.get("output_type")
        if kind == "stream":
            text = "".join(o.get("text") or []) if isinstance(o.get("text"), list) else str(o.get("text") or "")
            out.append(f"{o.get('name') or 'stdout'}:\n{_lines(text, _OUTPUT_CHARS)}")
        elif kind == "error":
            tb = "\n".join(_ANSI.sub("", str(t)) for t in o.get("traceback") or [])
            tb = "\n".join(tb.strip().split("\n")[-12:])
            out.append(f"error: {o.get('ename')}: {o.get('evalue')}" + (f"\n{tb}" if tb else ""))
        elif kind in ("execute_result", "display_data"):
            data = o.get("data") or {}
            images = [m for m in data if str(m).startswith("image/")]
            if "text/plain" in data:
                raw = data["text/plain"]
                out.append("result:\n" + _lines("".join(raw) if isinstance(raw, list) else str(raw), _OUTPUT_CHARS))
            if images:
                out.append(f"an image ({images[0]})")
    return out


def describe(session: Optional[str], selected: Mapping[str, Any]) -> str:
    """The text the model is given about the selection: each cell numbered as the pane numbers it
    (from 1) with its index (from 0, as the tools take it), its source, and its saved outputs."""
    from agent_runtime.code_execution import resolve_workspace_file

    from . import NotebookError, load, source_of

    path = selected["path"]
    numbers = ", ".join(str(i + 1) for i in selected["cells"])
    head = (f"The user selected {'cell' if len(selected['cells']) == 1 else 'cells'} {numbers} of the "
            f"notebook {path} in the notebook pane; their message is about "
            f"{'it' if len(selected['cells']) == 1 else 'them'}.")
    try:
        target = resolve_workspace_file(session, path)
        nb = load(target) if target.is_file() else None
    except (ValueError, NotebookError) as exc:
        return f"{head} It could not be read: {exc}"
    if nb is None:
        return f"{head} There is no {path} in the working directory; notebook_read reads it from the conversation's files."
    parts = [head + " As saved (the user may have edits in the pane they have not saved):"]
    cells = nb["cells"]
    for i in selected["cells"]:
        if i >= len(cells):
            parts.append(f"Cell {i + 1} (index {i}): the notebook has only {len(cells)} cells.")
            continue
        cell = cells[i]
        block = [f"Cell {i + 1} (index {i}), {cell.get('cell_type', 'code')}:",
                 "```", _lines(source_of(cell), _SOURCE_CHARS), "```"]
        outs = _outputs(cell)
        block.append("Its outputs:\n" + "\n".join(outs) if outs
                     else "It has no saved outputs." if cell.get("cell_type") == "code" else "")
        parts.append("\n".join(b for b in block if b))
    text = "\n\n".join(parts)
    if len(text) > _TOTAL_CHARS or "more characters)" in text:
        lo, hi = selected["cells"][0], selected["cells"][-1]
        span = str(lo) if lo == hi else f"{lo}-{hi}"
        more = f"\n\nCut to fit; notebook_read(path={path!r}, cells={span!r}) reads them whole."
        text = text[:_TOTAL_CHARS - len(more)] + more
    return text


def step_context(ctx: Any) -> Optional[str]:
    """Read once, at the turn's first step, and the same text after: the cells as they were when
    the user asked. Re-read at each step, an edit the agent made would put the cell in front of the
    model again, as if the user had said something new."""
    selected = current()
    if not selected:
        return None
    key = "notebook_selection_text"
    if key not in ctx.handles:
        ctx.handles[key] = describe(ctx.child_thread("codeexec"), selected)
    return ctx.handles[key]
