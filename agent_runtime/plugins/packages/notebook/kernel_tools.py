"""Running cells in a live kernel (architecture stage 210): ``notebook_execute`` and ``notebook_kernel``.

``notebook_run`` (stage 192) runs the whole notebook from the top in a fresh interpreter. These two
keep a real IPython kernel per notebook in the sandbox (``agent_runtime/live_kernels.py``), so the
agent works as a person does in Jupyter: run one cell, read its output, change it, run it again,
with the variables the earlier cells left. ``%`` magics and ``!`` shell lines run, because the
kernel is IPython.

The cells still run only in the sandbox. This module reads and writes the notebook's JSON and sends
each cell's source to the kernel; it never executes a cell itself.
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import live as _live
from . import protocol

CALL_SECONDS = 300             # one notebook_execute call, unless asked otherwise
MAX_CALL_SECONDS = 1800
SETTLE_SECONDS = 15            # for an interrupted kernel to answer again before it is restarted
FILES_OFFERED = 10             # files the cells wrote, offered as downloads per call
_SKIP_DIRS = {".deps", ".piptmp", "__pycache__", ".notebook", ".ipynb_checkpoints"}


def _snapshot(ws: Path) -> Dict[str, Tuple[int, int]]:
    """Files in the working directory a person would call results, with size and mtime."""
    out: Dict[str, Tuple[int, int]] = {}
    root = ws.resolve()
    for path in root.rglob("*"):
        rel = path.relative_to(root)
        if any(p in _SKIP_DIRS or p.startswith(".") for p in rel.parts) or not path.is_file():
            continue
        try:
            st = path.stat()
        except OSError:
            continue
        out[rel.as_posix()] = (st.st_size, st.st_mtime_ns)
        if len(out) >= 5000:
            break
    return out


def _offered(ws: Path, before: Dict[str, Tuple[int, int]], skip: str) -> List[Dict[str, Any]]:
    """The files the cells wrote or changed, as downloads (``file_id``, ``filename`` and
    ``download_url`` naming one file, as the Downloads panel reads them)."""
    from agent_runtime.file_store import create_output_file_from_path

    after = _snapshot(ws)
    changed = [rel for rel, sig in after.items() if before.get(rel) != sig and rel != skip]
    offered: List[Dict[str, Any]] = []
    for rel in sorted(changed)[:FILES_OFFERED]:
        try:
            record = create_output_file_from_path(ws / rel, filename=Path(rel).name)
        except (OSError, ValueError):
            continue
        offered.append({"path": rel, **{k: record[k] for k in ("file_id", "filename", "download_url")
                                         if k in record}})
    if len(changed) > FILES_OFFERED:
        offered.append({"more": f"{len(changed) - FILES_OFFERED} more changed files are in the "
                                "working directory"})
    return offered


def _for_kernel(source: str) -> str:
    """A cell's source as the kernel gets it: a ``!pip install`` / ``%pip install`` line becomes
    a comment, because the host installs its packages before the cell (the sandbox has no
    network). Everything else, magics and shell lines included, is the kernel's to run."""
    from . import _PIP_RE

    lines = []
    for line in source.splitlines():
        lines.append(f"# {line.strip()}  (installed by the host before this cell)"
                     if _PIP_RE.match(line) else line)
    return "\n".join(lines)


def _install(executor: Any, session: str, code: str, explicit: List[str]) -> Tuple[List[str], Optional[str]]:
    """Install what the cells import or a pip line asks for and the sandbox does not have, into
    the conversation's dependency cache, which the kernel has on its path. Done by one trivial run
    through ``execute_code``'s executor, so the install phase is exactly a run's: the same
    network rules, the image's version pins, the same cache."""
    from agent_runtime import code_execution as ce

    from . import _PIP_RE, _clip

    asked = [d for d in explicit if str(d).strip()]
    for line in code.splitlines():
        match = _PIP_RE.match(line)
        if match:
            asked += [w for w in match.group(1).split() if not w.startswith("-") and w not in asked]
    deps, _rejected = ce._sanitize_deps(asked)
    deps += ce._infer_deps(code, deps)
    deps, _have = ce._drop_preinstalled(deps, executor.preinstalled())
    deps, _cached = ce._drop_preinstalled(deps, ce.cached_dep_names(ce.workspace_deps_dir(session)))
    if not deps:
        return [], None
    # An entrypoint run, so no source file is saved as one of the conversation's downloads.
    ws = ce.session_workspace_dir(session)
    stub = ws / ".notebook" / "install.py"
    stub.parent.mkdir(parents=True, exist_ok=True)
    stub.write_text("pass\n", encoding="utf-8")
    got = executor.execute("", dependencies=deps, session=session, entrypoint=".notebook/install.py")
    if got.error:
        return deps, f"installing {deps} failed: {got.error}. {_clip(got.stderr, 1500)}"
    return deps, None


def _settle(kernel: Any) -> str:
    """Interrupt the running cell: ``interrupted`` once the kernel answers again, or ``restarted``
    when it does not within SETTLE_SECONDS (a cell stuck in C code that ignores SIGINT)."""
    try:
        if protocol.settle(kernel.channel, kernel.session, lambda: kernel.channel.op("interrupt"),
                           SETTLE_SECONDS):
            return "interrupted"
    except protocol.ChannelClosed:
        pass
    return restart(kernel)


def _unrun_hint(nb: Dict[str, Any], cell: int, ran: set) -> Optional[str]:
    """A NameError in cell ``cell`` when code cells above it have not run in this kernel: the name
    is most likely one of theirs. Cells counted from 1, as the pane shows them, with the index."""
    from . import source_of

    missing = [j for j in range(cell) if nb["cells"][j].get("cell_type") == "code"
               and source_of(nb["cells"][j]).strip() and j not in ran]
    if not missing:
        return None
    shown = ", ".join(f"{j + 1} (index {j})" for j in missing[:6]) + (" and more" if len(missing) > 6 else "")
    return (f"cell {cell + 1} (index {cell}) uses a name that is not defined, and code cells above "
            f"it have not run in this kernel: {shown}. Run them first, or run all.")


def restart(kernel: Any) -> str:
    kernel.channel.op("restart")
    kernel.executed, kernel.begun = 0, True
    kernel.ran.clear()
    try:
        got = protocol.execute(kernel.channel, "", kernel.session, 90, silent=True)
    except protocol.ChannelClosed:
        return "dead"
    return "restarted" if not got["timed_out"] else "dead"


#: Words in an error that say a cell could not reach a network service: the code may be right, and
#: the kernel's network is what failed (stage 328). Measured 2026-12-09: on the user's hub,
#: OSMnx's call to the Overpass API died on ConnectionRefusedError, which OSMnx 1.9 then reported
#: as UnboundLocalError ('response' referenced before assignment); the agent rewrote the cell
#: three times and made a second notebook, none of which could change the network.
_NETWORK_MARKS = ("Connection refused", "ConnectionRefusedError", "Max retries exceeded",
                  "NewConnectionError", "Temporary failure in name resolution",
                  "Name or service not known", "nodename nor servname", "Network is unreachable",
                  "ConnectTimeout", "Connection timed out", "RemoteDisconnected")


def _next_after_error(error: Dict[str, Any], outputs: List[Dict[str, Any]], kernel: Any) -> str:
    """What a failed cell leaves to do, stated as what the tools can do: fix the cell where it is
    and go on from it, or, when the error is the network's, that an edit does not change that."""
    i = error["cell"]
    text = " ".join([str(error.get("evalue") or "")] + [
        "\n".join(str(t) for t in o.get("traceback") or []) for o in outputs if o.get("output_type") == "error"])
    mark = next((m for m in _NETWORK_MARKS if m in text), None)
    if mark:
        where = getattr(kernel, "backend", None) or "kernel"
        return (f"cell {i} could not reach a network service ({mark}): the request left the {where}'s "
                f"kernel and was not answered, so editing the code does not change it. The user can "
                f"be told which service and what it refused; another source, or the same request "
                f"later, may work. notebook_execute(cells='{i}-') goes on from this cell when it does.")
    return (f"cell {i} can be fixed where it is: notebook_edit(action='patch' or 'replace', index={i}) "
            f"changes it in the notebook the user sees, then notebook_execute(cells='{i}-') runs it and "
            f"the cells after it in this kernel, which keeps what the cells before it defined.")


STREAM_SECONDS = 0.5     # at most one in-flight output event per cell this often
STREAM_TEXT = 20_000     # characters of an output's text in one: its end, which is what is new
#: Characters that one cell's run may send that way. Each event stays in the turn's log for a page that
#: comes back (stage 361), so a cell that prints or draws for ten minutes shows the rest when it ends.
STREAM_MOST = 4_000_000


def _streamer(rel: str, index: int, source: str, kernel: Any) -> Any:
    """The output callback for one cell: sends its outputs so far to the pane, at most every
    ``STREAM_SECONDS``, so a long cell's prints show while it runs without one event per line."""
    last, sent = [0.0], [0]

    def send(outputs: Any, count: Optional[int]) -> None:
        now = time.monotonic()
        if now - last[0] < STREAM_SECONDS or sent[0] >= STREAM_MOST:
            return
        last[0] = now
        shown = outputs()
        for out in shown:
            text = "".join(out.get("text") or [])
            if len(text) > STREAM_TEXT:
                out["text"] = f"[... {len(text) - STREAM_TEXT} characters before this]\n" + text[-STREAM_TEXT:]
        sent[0] += len(json.dumps(shown, default=str))
        _live.cell_event(rel, index, {"cell_type": "code", "source": source, "outputs": shown,
                                      "execution_count": count}, kernel)
    return send


def _save_cell(target: Path, index: int, source: str, got: Dict[str, Any]) -> None:
    """Write one cell's outputs into the notebook as it now is on disk, if the cell there still has
    the source that ran (the user or the agent may have edited it meanwhile)."""
    from . import NotebookError, load, save, source_of

    try:
        nb = load(target)
        if index < len(nb["cells"]) and source_of(nb["cells"][index]) == source:
            nb["cells"][index]["outputs"] = got["outputs"]
            nb["cells"][index]["execution_count"] = got["execution_count"]
            save(target, nb)
    except (NotebookError, OSError, ValueError):
        pass                                     # the write after the run tries again


def execute_cells(*, session: str, ws: Path, target: Path, rel: str, cells: str,
                  timeout_seconds: Optional[int], dependencies: Optional[List[str]],
                  restart_first: bool, executor: Any = None) -> Dict[str, Any]:
    from agent_runtime import code_execution as ce
    from agent_runtime import live_kernels, turn_control

    from . import NotebookError, _range, cell_view, cells_named, keep, load, save, source_of

    nb = load(target)
    picked = [i for i in _range(cells, len(nb["cells"])) if nb["cells"][i].get("cell_type") == "code"
              and source_of(nb["cells"][i]).strip()]
    if not picked:
        raise NotebookError(f"cells {cells or 'all'} hold no code to run")
    budget = float(min(MAX_CALL_SECONDS, max(10, int(timeout_seconds or CALL_SECONDS))))
    started = time.monotonic()
    executor = executor if executor is not None else ce.get_code_executor()
    code = "\n".join(source_of(nb["cells"][i]) for i in picked)
    kernel = live_kernels.get(ws, rel)
    notes: List[str] = []
    # A kernel outside the sandbox (stage 193.3, the hub) has its own packages: the sandbox's
    # install step would install where that kernel cannot import from.
    if live_kernels.elsewhere(kernel):
        installed, install_error = [], None
        if dependencies:
            notes.append(f"not installed: {', '.join(dependencies)}. This kernel runs on the hub, with the "
                         "hub's packages; a cell with %pip install adds one there")
    else:
        installed, install_error = _install(executor, session, code, list(dependencies or []))
    if install_error:
        return {"ok": False, "path": rel, "error": install_error}
    if kernel is None or not kernel.begun:
        ended = live_kernels.why_ended(ws, rel)
        if ended:
            notes.append(f"the kernel this notebook had was shut down: {ended}. Its variables are gone")
    if kernel is None:
        chosen = live_kernels.chosen_backend()
        try:
            # ensure, not start: the pane may be starting this notebook's kernel right now.
            kernel, evicted, _new = live_kernels.ensure(ws, rel, executor=executor,
                                                        deps_cache=ce.workspace_deps_dir(session))
        except live_kernels.KernelUnavailable as exc:
            if live_kernels.chosen_backend() != chosen:
                # The hub has just said that it does not let this user in (stage 368): in the sandbox, then.
                return execute_cells(session=session, ws=ws, target=target, rel=rel, cells=cells,
                                     timeout_seconds=timeout_seconds, dependencies=dependencies,
                                     restart_first=restart_first, executor=executor)
            return {"ok": False, "path": rel,
                    "error": f"{exc}. notebook_run still runs the notebook from the top without a kernel."}
        if evicted:
            notes.append(f"to make room, the kernels of {evicted} were shut down")
    new_kernel, kernel.begun = not kernel.begun, True        # new to the agent, whoever started it
    if not kernel.lock.acquire(timeout=3):
        return {"ok": False, "path": rel, "kernel": kernel.status(),
                "error": "the kernel is busy with another request (the user may be running a cell "
                         "from the notebook pane); wait, or notebook_kernel(action='interrupt')"}
    ran: List[Tuple[int, Dict[str, Any]]] = []
    error = timed_out = None
    state_note = None
    try:
        if restart_first and not new_kernel:
            state_note = restart(kernel)
        if installed:
            protocol.execute(kernel.channel, "__import__('importlib').invalidate_caches()",
                             kernel.session, 30, silent=True)
        not_carried = kernel.exchange()
        before = _snapshot(ws)
        _live.run_started(ws, rel)
        for i in picked:
            left = budget - (time.monotonic() - started)
            if left <= 1:
                timed_out = {"cell": i, "limit_seconds": int(budget), "not_started": True}
                break
            source = source_of(nb["cells"][i])
            # The pane follows the run cell by cell (stage 328), not only when the call returns:
            # the cell clears and its chip says busy as it starts, its output shows as it arrives,
            # and its outputs are saved into the file as it ends, so a turn that stops mid-run
            # leaves what ran saved.
            kernel.current = i
            shown = {"cell_type": "code", "source": source, "outputs": [], "execution_count": None}
            _live.cell_event(rel, i, shown, kernel)
            try:
                got = protocol.execute(kernel.channel, _for_kernel(source), kernel.session, left,
                                       stop=turn_control.cancel_requested,
                                       on_output=_streamer(rel, i, source, kernel))
            except protocol.ChannelClosed as exc:
                live_kernels.shutdown(ws, rel)
                error = {"cell": i, "ename": "KernelDied", "evalue": live_kernels.why_ended(ws, rel) or str(exc)}
                state_note = "dead"
                break
            kernel.executed += 1
            kernel.ran.add(i)
            ran.append((i, {"source": source, **got}))
            _save_cell(target, i, source, got)
            _live.cell_event(rel, i, {**shown, "outputs": got["outputs"],
                                      "execution_count": got["execution_count"]}, kernel)
            if got["timed_out"]:
                try:
                    state_note = _settle(kernel)
                except ConnectionError:
                    state_note = "dead"
                if state_note == "dead":
                    live_kernels.shutdown(ws, rel)
                if got.get("stopped"):
                    error = {"cell": i, "ename": "Stopped", "evalue": turn_control.STOPPED}
                elif got.get("too_much"):
                    error = {"cell": i, "ename": "TooMuchOutput", "evalue": (
                        f"stopped: the cell's output passed {protocol.MAX_OUTPUT // 1_000_000} MB. Print a summary, "
                        "and write data to a file")}
                else:
                    timed_out = {"cell": i, "limit_seconds": int(budget)}
                break
            errors = [o for o in got["outputs"] if o.get("output_type") == "error"]
            if errors or got["status"] != "ok":
                first = errors[0] if errors else {"ename": got["status"], "evalue": ""}
                error = {"cell": i, "ename": first.get("ename", ""), "evalue": str(first.get("evalue", ""))[:1000]}
                hint = _unrun_hint(nb, i, kernel.ran) if error["ename"] == "NameError" else None
                if hint:
                    error["hint"] = hint
                    notes.insert(0, hint)
                break
        not_carried |= kernel.exchange()
        files = _offered(ws, before, rel)
    finally:
        kernel.touch()
        kernel.current = None
        kernel.lock.release()
    # Written into the notebook as it is now: the user may have edited it meanwhile. A cell whose
    # source changed since it was sent keeps its outputs off, since they describe the old source.
    nb = load(target)
    stale: List[int] = []
    for i, got in ran:
        if i >= len(nb["cells"]) or source_of(nb["cells"][i]) != got["source"]:
            stale.append(i)
            continue
        nb["cells"][i]["outputs"] = got["outputs"]
        nb["cells"][i]["execution_count"] = got["execution_count"]
    save(target, nb)
    if "not_kept" in (kept := keep(target, rel)):
        notes.append(kept["not_kept"])
    out: Dict[str, Any] = {
        "ok": bool(ran) and error is None and timed_out is None,
        "path": rel, "ran_cells": cells_named([i for i, _ in ran], len(nb["cells"])),
        "ran": [cell_view(i, nb["cells"][i]) for i, _ in ran if i not in stale],
        "error": error, "kernel": live_kernels.get(ws, rel).status() if live_kernels.get(ws, rel)
        else {"state": "none"},
    }
    if new_kernel:
        out["new_kernel"] = True
        first = min(i for i, _ in ran) if ran else picked[0]
        earlier = [j for j in range(first) if nb["cells"][j].get("cell_type") == "code"]
        if earlier:
            notes.append(f"this is a new kernel: code cells {earlier[0]}..{earlier[-1]} have not run in "
                         "it, so names they define do not exist yet; run them first or pass cells=''")
    if error and error.get("ename") != "KernelDied":
        failed = dict(ran[-1][1]) if ran and ran[-1][0] == error["cell"] else {}
        out["next"] = _next_after_error(error, failed.get("outputs") or [], live_kernels.get(ws, rel))
    if timed_out:
        out["timed_out"] = timed_out
    if state_note in ("restarted", "dead"):
        notes.append("the kernel was restarted, so every variable is gone" if state_note == "restarted"
                     else "the kernel died; the next call starts a new one")
    elif state_note == "interrupted":
        notes.append("the cell was interrupted (KeyboardInterrupt); the kernel kept its other state")
    if installed:
        out["installed"] = installed
    if kernel.backend == "docker" and ce.found_no_network(json.dumps([got["outputs"] for _, got in ran])):
        out["no_network"] = True
        notes.insert(0, ce.NO_NETWORK)
    live = live_kernels.get(ws, rel)
    if live is not None and live_kernels.elsewhere(live):
        where = getattr(live.channel, "where", "")
        notes.append(f"this kernel runs on the {live.backend}, with its packages and network; a file a "
                     f"cell writes is there{f' (in {where})' if where else ''}, not in the working directory")
    if not_carried:
        names = sorted(not_carried)
        notes.append("the kernel works in a copy of the working directory, and these files could not be "
                     f"copied between the two: {', '.join(names[:10])}" + (" and more" if names[10:] else ""))
    if stale:
        out["not_written"] = {"cells": stale, "why": "the cell was edited while it ran"}
    if files:
        out["files"] = files
    if notes:
        out["notes"] = notes
    return out


def kernel_action(*, ws: Path, rel: Optional[str], action: str, session: Optional[str] = None,
                  executor: Any = None) -> Dict[str, Any]:
    from agent_runtime import live_kernels

    action = str(action or "status").strip().lower()
    if action == "status" and not rel:
        return {"ok": True, "kernels": {p: k.status() for p, k in live_kernels.kernels_in(ws).items()}}
    if not rel:
        return {"ok": False, "error": f"{action} needs the notebook's path"}
    kernel = live_kernels.get(ws, rel)
    if action == "status":
        if kernel is None:
            return {"ok": True, "path": rel, "kernel": {"state": "starting" if live_kernels.starting(ws, rel)
                                                       else "none"}}
        # Asks the kernel itself where it can (the hub's): a cell run from JupyterLab, a culled kernel.
        state = kernel.status(probe=True)
        if state["state"] == "dead":
            live_kernels.shutdown(ws, rel)
            return {"ok": True, "path": rel, "kernel": {"state": "none"}, "note": "the kernel had stopped"}
        return {"ok": True, "path": rel, "kernel": state}
    if action == "start":
        # As Jupyter does when a notebook opens. Never at another notebook's expense: a kernel
        # shut down to make room would lose that notebook's variables.
        if kernel is not None:
            return {"ok": True, "path": rel, "kernel": kernel.status()}
        from agent_runtime import code_execution as ce

        chosen = live_kernels.chosen_backend()
        try:
            kernel, _, _ = live_kernels.ensure(ws, rel, executor=executor,
                                               deps_cache=ce.workspace_deps_dir(session) if session else None,
                                               evict=False)
        except live_kernels.KernelUnavailable as exc:
            if live_kernels.chosen_backend() != chosen:      # the hub does not let them in, as in execute_cells
                return kernel_action(ws=ws, rel=rel, action=action, session=session, executor=executor)
            return {"ok": False, "path": rel, "kernel": {"state": "none"}, "error": str(exc)}
        return {"ok": True, "path": rel, "kernel": kernel.status()}
    if action not in ("interrupt", "restart", "shutdown"):
        return {"ok": False, "error": "action is one of status, start, interrupt, restart, shutdown"}
    if kernel is None:
        return {"ok": True, "path": rel, "kernel": {"state": "none"},
                "note": "no kernel is running for this notebook; notebook_execute starts one"}
    if action == "interrupt":
        kernel.channel.op("interrupt")      # not under the lock: the point is to stop a running cell
        return {"ok": True, "path": rel, "kernel": kernel.status(), "note": "interrupt sent"}
    if action == "shutdown":
        live_kernels.shutdown(ws, rel)
        return {"ok": True, "path": rel, "kernel": {"state": "none"}}
    if not kernel.lock.acquire(timeout=3):
        kernel.channel.op("interrupt")
        if not kernel.lock.acquire(timeout=SETTLE_SECONDS + 5):
            return {"ok": False, "path": rel, "error": "the kernel is busy and did not stop; shut it down"}
    try:
        state = restart(kernel)
    finally:
        kernel.lock.release()
    if state == "dead":
        live_kernels.shutdown(ws, rel)
    return {"ok": state == "restarted", "path": rel, "kernel": kernel.status() if state != "dead"
            else {"state": "none"}, "note": f"kernel {state}; every variable is gone"}


def _json(obj: Dict[str, Any]) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str)
