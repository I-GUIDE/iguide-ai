"""The Jupyter kernel messaging protocol (v5.3), client side (architecture stages 193.1 and 194).

One request at a time over a channel with ``send(text)`` and ``recv(timeout)``: a kernel websocket
on a hub (``platform_jupyter.hub``) or a live kernel in the sandbox (``agent_runtime.live_kernels``).
A message is matched to its request by ``parent_header.msg_id``; the outputs are nbformat's.
"""
from __future__ import annotations

import ast
import json
import struct
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

PROTOCOL = "5.3"
#: How often a request with a ``stop`` asks it.
STOP_POLL_S = 0.5
#: How long an interrupted kernel has to answer before it is interrupted again.
AGAIN_S = 4.0
#: How many characters one cell may put out, and how much of its text is kept once it has put out more.
MAX_OUTPUT = 20_000_000
KEPT_OF_TOO_MUCH = 100_000


class ChannelClosed(RuntimeError):
    """The channel to the kernel closed, or the kernel died, during a request."""


class _Stopped(Exception):
    pass


def read_frame(raw: Any) -> Optional[Dict[str, Any]]:
    """One message from a legacy-framed kernel websocket. A text frame is the message's JSON. A
    binary frame (a message with buffers, e.g. a widget's) is jupyter_server's
    ``serialize_binary_message``: a big-endian uint32 count of offsets, the offsets, then the JSON
    and the buffers; only the JSON is read. Anything unreadable is None and skipped."""
    if isinstance(raw, dict):
        return raw
    try:
        if isinstance(raw, (bytes, bytearray)):
            data = bytes(raw)
            if data[:1] in (b"{", b" "):
                return json.loads(data.decode("utf-8"))
            (count,) = struct.unpack("!I", data[:4])
            offsets = struct.unpack(f"!{count}I", data[4:4 + 4 * count])
            end = offsets[1] if count > 1 else len(data)
            return json.loads(data[offsets[0]:end].decode("utf-8"))
        return json.loads(raw)
    except (ValueError, struct.error, IndexError, UnicodeDecodeError):
        return None


def _send(ws: Any, msg: Dict[str, Any]) -> None:
    try:
        ws.send(json.dumps(msg))
    except Exception as exc:  # noqa: BLE001
        raise ChannelClosed(f"the kernel's channel closed ({type(exc).__name__})") from None


def _recv(ws: Any, left: float, stop: Optional[Callable[[], bool]]) -> Any:
    """The next frame, or TimeoutError after *left* seconds, or _Stopped once *stop* says so."""
    while stop is not None:
        if stop():
            raise _Stopped
        if left <= STOP_POLL_S:
            break
        try:
            return ws.recv(timeout=STOP_POLL_S)
        except TimeoutError:
            left -= STOP_POLL_S
    return ws.recv(timeout=left)


def execute(ws: Any, code: str, session: str, timeout_s: float,
            clock: Callable[[], float] = time.monotonic, *, silent: bool = False,
            user_expressions: Optional[Dict[str, str]] = None,
            stop: Optional[Callable[[], bool]] = None,
            on_output: Optional[Callable[[Callable[[], List[Dict[str, Any]]], Optional[int]], None]] = None,
            ) -> Dict[str, Any]:
    """Run one cell's code on an open kernel channel. ``{outputs, status, execution_count,
    timed_out, user_expressions}`` with outputs in nbformat's shape.

    The request is done when both its ``execute_reply`` (shell) and its ``status: idle`` (iopub)
    have arrived, in either order: the two channels are not ordered with respect to each other, and
    iopub output can still arrive after the reply. Only messages whose parent is this request
    count. A ``silent`` request (the host's own, never a cell) runs without history or a count.

    ``stop`` is for a request that runs what a user or the model wrote (stage 382). Once it is true
    the request is not sent, or the wait ends as it does at the time limit, and the answer says
    ``stopped`` too. The code may still run: the caller interrupts the kernel (``settle``). The same
    holds for ``too_much``: the request's output passed ``MAX_OUTPUT``.

    ``on_output(outputs, execution_count)`` is called each time the outputs change, so that the
    notebook pane can show a cell's output while it runs (stage 328). ``outputs()`` gives them so
    far: it goes over all of them, so a view asks only when it shows them. An error in a view is
    ignored and the request goes on."""
    outputs: List[Dict[str, Any]] = []
    size = 0
    status, count, replied, idle = "ok", None, False, False
    expressions: Dict[str, Any] = {}
    clear_pending = False

    def _gone(**why: bool) -> Dict[str, Any]:
        return {"outputs": _finish(outputs, KEPT_OF_TOO_MUCH if why.get("too_much") else None), "status": "error", "execution_count": count,
                "timed_out": True, "user_expressions": expressions, **why}

    if stop is not None and stop():
        return _gone(stopped=True)
    msg_id = uuid.uuid4().hex
    _send(ws, {
        "header": {"msg_id": msg_id, "username": "iguide-agent", "session": session,
                   "msg_type": "execute_request", "version": PROTOCOL,
                   "date": datetime.now(timezone.utc).isoformat()},
        "parent_header": {}, "metadata": {}, "channel": "shell", "buffers": [],
        "content": {"code": code, "silent": silent, "store_history": not silent,
                    "user_expressions": user_expressions or {},
                    "allow_stdin": False, "stop_on_error": not silent},
    })
    deadline = clock() + timeout_s
    while not (replied and idle):
        left = deadline - clock()
        if left <= 0:
            return _gone()
        try:
            raw = _recv(ws, left, stop)
        except _Stopped:
            return _gone(stopped=True)
        except TimeoutError:
            return _gone()
        except Exception as exc:  # noqa: BLE001 - the socket closed under the request
            raise ChannelClosed(f"the kernel's channel closed during a request ({type(exc).__name__})") from None
        msg = read_frame(raw)
        if isinstance(msg, dict) and msg.get("bridge") == "dead":
            # A live kernel's bridge (agent_runtime/kernel_bridge.py): the kernel process ended.
            raise ChannelClosed("the kernel died during the request (out of memory, or the "
                                "process was killed); its state is gone")
        if not isinstance(msg, dict) or (msg.get("parent_header") or {}).get("msg_id") != msg_id:
            continue
        kind = (msg.get("header") or {}).get("msg_type") or msg.get("msg_type")
        content = msg.get("content") or {}
        if clear_pending and kind in ("stream", "display_data", "execute_result", "error"):
            # clear_output(wait=True): the clear happens when the next output arrives.
            outputs.clear()
            size = 0
            clear_pending = False
        if kind == "stream":
            if outputs and outputs[-1].get("output_type") == "stream" and outputs[-1]["name"] == content.get("name"):
                outputs[-1]["text"] += content.get("text", "")
            else:
                outputs.append({"output_type": "stream", "name": content.get("name", "stdout"),
                                "text": content.get("text", "")})
        elif kind == "display_data":
            out = {"output_type": "display_data", "data": content.get("data") or {},
                   "metadata": content.get("metadata") or {}}
            shown = (content.get("transient") or {}).get("display_id")
            if shown:
                out["_display_id"] = shown
            outputs.append(out)
        elif kind == "update_display_data":
            # Updates the earlier display with the same display_id in place; adds nothing.
            shown = (content.get("transient") or {}).get("display_id")
            for out in outputs:
                if shown and out.get("_display_id") == shown:
                    out["data"] = content.get("data") or {}
                    out["metadata"] = content.get("metadata") or {}
        elif kind == "execute_result":
            count = content.get("execution_count", count)
            outputs.append({"output_type": "execute_result", "execution_count": count,
                            "data": content.get("data") or {}, "metadata": content.get("metadata") or {}})
        elif kind == "error":
            outputs.append({"output_type": "error", "ename": content.get("ename", ""),
                            "evalue": content.get("evalue", ""), "traceback": content.get("traceback") or []})
        elif kind == "clear_output":
            if content.get("wait"):
                clear_pending = True
            else:
                outputs.clear()
                size = 0
        elif kind == "execute_input":
            count = content.get("execution_count", count)
        elif kind == "execute_reply":
            replied = True
            status = content.get("status", "ok")
            count = content.get("execution_count", count)
            expressions = content.get("user_expressions") or {}
        elif kind == "status" and content.get("execution_state") == "idle":
            idle = True
        if kind in ("stream", "display_data", "execute_result"):
            if kind == "stream":             # what the bridge left out of it was printed too
                size += int(msg.get("left_out") or 0)
            size += len(content.get("text") or "") + sum(len(str(v)) for v in (content.get("data") or {}).values())
            if size > MAX_OUTPUT:
                return _gone(too_much=True)
        if on_output is not None and kind in _OUTPUT_KINDS:
            try:
                on_output(lambda: _finish(outputs), count)
            except Exception:  # noqa: BLE001 - a view of the run; the run goes on without it
                pass
    return {"outputs": _finish(outputs), "status": status, "execution_count": count,
            "timed_out": False, "user_expressions": expressions}


_OUTPUT_KINDS = frozenset({"stream", "display_data", "update_display_data", "execute_result", "error",
                           "clear_output"})


def settle(ws: Any, session: str, interrupt: Callable[[], None], seconds: float) -> bool:
    """Interrupt a kernel that runs something, and whether it answers again within *seconds*. A
    kernel lets an interrupt pass that comes before it has begun with a request, so one that does
    not answer is interrupted again."""
    left, again = seconds, True
    while left > 0:
        if again:
            interrupt()
        got = execute(ws, "", session, min(left, AGAIN_S), silent=True)
        again = got["timed_out"]
        # ipykernel answers the first request after an error with "aborted", unrun: ask once more.
        if not again and got["status"] != "aborted":
            return True
        left -= AGAIN_S if again else 0.2
    return False


def _finish(outputs: List[Dict[str, Any]], text_most: Optional[int] = None) -> List[Dict[str, Any]]:
    done = []
    for out in outputs:
        out = {k: v for k, v in out.items() if k != "_display_id"}
        if text_most and len(out.get("text") or "") > text_most:
            out["text"] = out["text"][:text_most] + "\n[the rest was left out]\n"
        if out.get("output_type") == "stream" and isinstance(out.get("text"), str):
            out["text"] = out["text"].splitlines(True)
        done.append(out)
    return done


def expression_value(reply: Dict[str, Any], name: str) -> Any:
    """A user expression's value from an execute_reply, read back from its ``text/plain`` repr, or
    None when the kernel could not evaluate it (another language, an error)."""
    got = (reply.get("user_expressions") or {}).get(name) or {}
    if got.get("status") != "ok":
        return None
    try:
        return ast.literal_eval(str((got.get("data") or {}).get("text/plain", "")))
    except (ValueError, SyntaxError):
        return None
