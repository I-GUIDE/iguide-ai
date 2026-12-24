"""The notebook as the user sees it, beside the chat (architecture stages 210 and NB1).

After each notebook tool call, the notebook it acted on is sent to the page as a ``notebook``
stream event: its cells and outputs as they now stand on disk, and its kernel's state. The page's
notebook pane (``map-ui-prototype/src/plugins/notebook/``) draws it, so the user watches the agent
edit and run cells, and can run or edit one themselves (a declared panel action, through
``panel_run``, the path every tool call takes).

The event carries the notebook, not a diff: the pane may have missed earlier events (a reload, a
second tab), and one notebook is small. Images past ``IMAGE_BUDGET`` in total are replaced by a
line saying so, to keep one event bounded; the file on disk keeps them.
"""
from __future__ import annotations

import copy
import json
from typing import Any, Dict, Mapping

EVENT = "notebook"
TOOLS = frozenset({"notebook_read", "notebook_edit", "notebook_run", "notebook_execute",
                   "notebook_kernel"})
IMAGE_BUDGET = 3 * 1024 * 1024       # characters of base64 image data in one event
CELL_BUDGET = 200_000                # characters of one cell's non-image output text


def _bounded(nb: Dict[str, Any]) -> Dict[str, Any]:
    nb = copy.deepcopy(nb)
    used = 0
    for cell in nb.get("cells") or []:
        for out in cell.get("outputs") or []:
            data = out.get("data")
            if isinstance(data, dict):
                for mime in [m for m in data if m.startswith("image/")]:
                    raw = data[mime]
                    size = len(raw if isinstance(raw, str) else "".join(raw))
                    if used + size > IMAGE_BUDGET:
                        data.pop(mime)
                        data.setdefault("text/plain", f"[an image of {size * 3 // 4 // 1024} KB is in "
                                                      "the notebook file; it was left out of the live view]")
                    else:
                        used += size
            text = out.get("text")
            if isinstance(text, list):
                text = "".join(text)
            if isinstance(text, str) and len(text) > CELL_BUDGET:
                out["text"] = text[:CELL_BUDGET] + f"\n[... {len(text) - CELL_BUDGET} more characters in the file]"
    return nb


def view(ws: Any, rel: str) -> Dict[str, Any]:
    """The event's payload for the notebook at ``rel`` in the workspace ``ws``."""
    from agent_runtime import live_kernels

    from . import load

    kernel = live_kernels.get(ws, rel)
    return {"path": rel, "notebook": _bounded(load(ws / rel)),
            "kernel": kernel.status() if kernel else {"state": "none"}}


def kernel_event(rel: str, kernel: Any, cell: Any = None) -> None:
    """A ``notebook`` event that carries only a kernel's state, sent while a call is still
    running (a cell starting), so the pane's chip says busy for the whole run rather than idle
    until the call returns. No notebook in it: the pane keeps the view it has and moves no tab.
    Outside a streamed turn or panel run there is nobody to send it to, and it goes nowhere."""
    from agent_runtime.client_profile import chat_only
    from agent_runtime.streaming_trace import emit_trace_event

    if chat_only():
        return
    try:
        state = dict(kernel.status())
        if cell is not None:
            state["cell"] = cell
        emit_trace_event(EVENT, {"path": rel, "kernel": state})
    except Exception:  # noqa: BLE001 - the chip is a view; the run goes on without it
        pass


def run_started(ws: Any, rel: str) -> None:
    """The whole notebook, once, as the agent's run begins (stage 328), marked as notebook_execute's
    so the pane brings it to the front and has every cell before the run's cell events arrive. The
    pane may never have shown this notebook, and a cell event alone changes only a notebook it has."""
    from agent_runtime.client_profile import chat_only
    from agent_runtime.streaming_trace import emit_trace_event

    if chat_only():
        return
    try:
        payload = view(ws, rel)
        payload.update(tool="notebook_execute", ok=True)
        emit_trace_event(EVENT, payload)
    except Exception:  # noqa: BLE001 - a view of the run; the run goes on without it
        pass


def cell_event(rel: str, index: int, cell: Mapping[str, Any], kernel: Any = None) -> None:
    """A ``notebook`` event carrying one cell as a run leaves it (stage 328): cleared as it starts,
    its output as it arrives, and its outputs as saved when it ends, with the kernel's state. The
    pane replaces that cell when its source is the one on screen, so a run shows cell by cell
    instead of all at once when the call returns. Bounded like the whole notebook's event."""
    from agent_runtime.client_profile import chat_only
    from agent_runtime.streaming_trace import emit_trace_event

    if chat_only():
        return
    try:
        shown = _bounded({"cells": [dict(cell)]})["cells"][0]
        payload: Dict[str, Any] = {"path": rel, "cell": {"index": int(index), **shown}}
        if kernel is not None:
            payload["kernel"] = dict(kernel.status())
        emit_trace_event(EVENT, payload)
    except Exception:  # noqa: BLE001 - a view of the run; the run goes on without it
        pass


def after_tool(call: Mapping[str, Any], result: Mapping[str, Any], ctx: Any) -> None:
    name = str(call.get("name") or "")
    if name not in TOOLS or not getattr(ctx, "thread_id", None):
        return
    from agent_runtime.client_profile import chat_only

    if chat_only():                       # a chat-only client has no pane to draw it in
        return
    try:
        got = json.loads(str(result.get("content") or ""))
    except ValueError:
        return
    from agent_runtime.code_execution import session_workspace_dir
    from agent_runtime.streaming_trace import emit_trace_event

    if isinstance(got, dict) and isinstance(got.get("notebooks"), list):
        # notebook_read with no path: the conversation's notebooks, for the pane's picker (NB1).
        emit_trace_event(EVENT, {"notebooks": got["notebooks"]})
        return
    rel = got.get("path") if isinstance(got, dict) else None
    if not isinstance(rel, str) or not rel:
        return
    if name == "notebook_kernel" and isinstance(got.get("kernel"), dict) and \
            str((call.get("args") or {}).get("action") or "status").strip().lower() in ("status", "start"):
        # Asking about a kernel, or starting one, changes nothing in the file: its state alone,
        # not the whole notebook again (the pane asks every few seconds while it is open).
        emit_trace_event(EVENT, {"path": rel, "kernel": got["kernel"]})
        return

    from . import NotebookError

    ws = session_workspace_dir(ctx.child_thread("codeexec"))
    if ws is None or not (ws / rel).is_file():
        return
    try:
        payload = view(ws, rel)
    except NotebookError:
        return
    payload.update(tool=name, ok=bool(got.get("ok")))
    if name in ("notebook_run", "notebook_execute"):
        # The run's outcome, for the pane's status line: the file's outputs alone cannot say a
        # run timed out, or which cell stopped it.
        error = got.get("error") if isinstance(got.get("error"), dict) else None
        payload["run"] = {"ok": bool(got.get("ok")), "tool": name,
                          **({"error_cell": error.get("cell")} if error else {}),
                          **({"timed_out": True} if got.get("timed_out") else {}),
                          **({"notes": got["notes"][:3]} if got.get("notes") else {}),
                          **({"error": str(got.get("error"))[:500]} if got.get("ok") is False
                             and not error and got.get("error") else {})}
    emit_trace_event(EVENT, payload)
