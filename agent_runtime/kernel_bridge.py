"""The bridge between a live Jupyter kernel in the sandbox and the agent (architecture stage 210).

This file runs INSIDE the sandbox, as ``python -c <this source> <cwd>``, never in the agent's
process: ``live_kernels`` reads its text and passes it to the container. It needs the standard
library and ``jupyter_client``/``ipykernel`` (the sandbox image ships both).

Why a bridge and not the kernel's own sockets: a kernel speaks ZMQ over TCP ports, and the
sandbox runs with ``--network none``, so nothing outside the container can reach those ports.
The bridge starts the kernel inside the container, talks to it over the container's loopback,
and relays the kernel protocol (v5.3) to the agent over its own stdin and stdout, one JSON
object per line. The container keeps no network.

To the bridge, on stdin:

- a kernel message with its ``channel`` (``shell`` or ``control``), as a client sends it;
- ``{"op": "interrupt"}``, ``{"op": "restart"}``, ``{"op": "shutdown"}``.

From the bridge, on stdout:

- every message the kernel sends on iopub, shell and control, with its ``channel``, and without
  binary buffers (a widget's), which the agent does not read;
- ``{"bridge": "ready" | "restarted" | "dead" | "error", ...}`` about the kernel itself.

The bridge ends when its stdin closes, which is how a dropped agent process stops it: the
container exits with it.
"""


def main(cwd):  # pragma: no cover - runs in the sandbox; exercised by test_live_kernels
    import json
    import os
    import queue
    import sys
    import threading

    # The protocol's stream is a copy of fd 1; fd 1 itself goes to stderr, so a stray print in
    # this process or the kernel's cannot corrupt it.
    out = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)
    lock = threading.Lock()

    def emit(obj):
        try:
            line = json.dumps(obj, default=str)
        except (TypeError, ValueError):
            return
        if len(line) > 25_000_000:        # the agent drops a line above live_kernels.MAX_LINE
            content = obj.get("content") or {}
            obj["left_out"] = len(line)
            note = f"[an output of {len(line) // 1_000_000} MB was left out: write it to a file]"
            if "data" in content:
                content["data"] = {"text/plain": note}
            else:
                obj["content"] = {k: v[:100_000] + "\n" + note if isinstance(v, str) and len(v) > 100_000 else
                                  [note] if k == "traceback" else v for k, v in content.items()}
            line = json.dumps(obj, default=str)
        with lock:
            out.write(line + "\n")
            out.flush()

    try:
        from jupyter_client.manager import KernelManager
    except Exception as exc:  # noqa: BLE001
        emit({"bridge": "error", "error": f"no Jupyter kernel in this sandbox: {exc}"})
        return 2
    os.makedirs(os.environ.get("JUPYTER_RUNTIME_DIR", "/tmp/jupyter-runtime"), exist_ok=True)
    km = KernelManager(kernel_name="python3")
    log = open(os.path.join(os.environ.get("JUPYTER_RUNTIME_DIR", "/tmp"), "kernel.log"), "ab")
    try:
        km.start_kernel(cwd=cwd, stdout=log, stderr=log)
        kc = km.blocking_client()
        kc.start_channels()
        kc.wait_for_ready(timeout=90)
    except Exception as exc:  # noqa: BLE001
        emit({"bridge": "error", "error": f"the kernel did not start: {type(exc).__name__}: {exc}"})
        try:
            km.shutdown_kernel(now=True)
        except Exception:  # noqa: BLE001
            pass
        return 3
    stop = threading.Event()
    # The bridge's own kernel_info requests (``nudge``): answered here, never relayed.
    internal = {}

    def pump(channel, get):
        while not stop.is_set():
            try:
                msg = get(timeout=0.5)
            except queue.Empty:
                continue
            except Exception:  # noqa: BLE001 - channels closed under us
                if stop.is_set():
                    return
                continue
            parent = (msg.get("parent_header") or {}).get("msg_id")
            if parent in internal:
                if channel == "iopub":
                    internal[parent].set()
                continue
            msg.pop("buffers", None)
            msg["channel"] = channel
            emit(msg)

    for name, get in (("iopub", kc.get_iopub_msg), ("shell", kc.get_shell_msg),
                      ("control", kc.get_control_msg)):
        threading.Thread(target=pump, args=(name, get), daemon=True).start()

    restarting = threading.Event()

    def watch():
        while not stop.wait(1.0):
            if restarting.is_set():
                continue          # the old process has ended and the new one is starting
            try:
                alive = km.is_alive()
            except Exception:  # noqa: BLE001
                alive = False
            if not alive and not stop.is_set() and not restarting.is_set():
                emit({"bridge": "dead", "error": "the kernel process ended"})
                stop.wait(5.0)

    threading.Thread(target=watch, daemon=True).start()

    def nudge(timeout=90.0):
        """Until iopub answers a kernel_info request. After a restart the kernel's new iopub
        socket is joined late (ZMQ's slow joiner), and a request sent before that loses its
        status messages, so the agent would wait for an idle that never comes. JupyterLab's
        server nudges for the same reason."""
        import time as _time

        deadline = _time.monotonic() + timeout
        while _time.monotonic() < deadline and not stop.is_set():
            event = threading.Event()
            mid = kc.kernel_info()
            internal[mid] = event
            if event.wait(1.0):
                return True
        return False
    emit({"bridge": "ready", "kernel": "python3", "cwd": cwd, "pid": os.getpid()})
    for raw in sys.stdin:
        raw = raw.strip()
        if not raw:
            continue
        try:
            msg = json.loads(raw)
        except ValueError:
            continue
        op = msg.get("op") if isinstance(msg, dict) else None
        try:
            if op == "interrupt":
                km.interrupt_kernel()
            elif op == "restart":
                restarting.set()
                try:
                    km.restart_kernel(now=True)
                    ok = nudge()
                finally:
                    restarting.clear()
                emit({"bridge": "restarted"} if ok else
                     {"bridge": "error", "error": "the kernel did not answer after its restart"})
            elif op == "shutdown":
                break
            elif isinstance(msg, dict) and "header" in msg:
                channel = msg.pop("channel", "shell")
                (kc.control_channel if channel == "control" else kc.shell_channel).send(msg)
        except Exception as exc:  # noqa: BLE001 - say it, keep the bridge up
            emit({"bridge": "error", "error": f"{op or 'send'} failed: {type(exc).__name__}: {exc}"})
    stop.set()
    try:
        kc.stop_channels()
    except Exception:  # noqa: BLE001
        pass
    try:
        km.shutdown_kernel(now=True)
    except Exception:  # noqa: BLE001
        pass
    return 0


if __name__ == "__main__":  # pragma: no cover
    import sys as _sys

    raise SystemExit(main(_sys.argv[1] if len(_sys.argv) > 1 else "."))
