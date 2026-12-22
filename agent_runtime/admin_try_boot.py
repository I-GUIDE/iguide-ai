"""What a try runs first (architecture stage 345): the changed agent, served on a Unix socket.

``admin_try`` hands this file's text to ``python -c`` with the changed tree as the working directory,
so every import after it is the change's and none is this checkout's. Standard library only until the
agent itself is imported.

The agent here has no address of its own. It answers on ``TRY_AGENT_SOCKET``, and reaches models,
search and code runs through the door (``admin_door``), a Unix socket its HTTP clients cannot dial. So
each of the door's sockets gets a loopback port that passes connections on, and ``{door}`` and
``{net}`` in the environment become those ports' addresses.
"""
import os
import socket
import threading
import time


def _copy(source, dest):
    try:
        while True:
            data = source.recv(65536)
            if not data:
                break
            dest.sendall(data)
    except OSError:
        pass
    finally:
        try:
            dest.shutdown(socket.SHUT_WR)
        except OSError:
            pass


def _pass_on(client, path):
    with client, socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as up:
        try:
            up.connect(path)
        except OSError:
            return
        back = threading.Thread(target=_copy, args=(up, client), daemon=True)
        back.start()
        _copy(client, up)
        back.join()


def port_for(path):
    """A loopback port whose connections go to the Unix socket at ``path``."""
    server = socket.create_server(("127.0.0.1", 0), backlog=128)

    def accept():
        while True:
            client, _ = server.accept()
            threading.Thread(target=_pass_on, args=(client, path), daemon=True).start()

    threading.Thread(target=accept, daemon=True).start()
    return server.getsockname()[1]


def watch(path, seconds, pause=5.0):
    """End this process when its time is up, or when nobody answers at the door any more: whoever
    started the try is gone, and nothing can reach it."""
    end, missed = time.monotonic() + seconds, 0
    while time.monotonic() < end and missed < 3:
        time.sleep(pause)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
            probe.settimeout(5)
            try:
                probe.connect(path)
                missed = 0
            except OSError:
                missed += 1
    print("This try is over: " + ("nobody answers at its door." if missed else "its time is up."), flush=True)
    os._exit(0)


def main():
    door, net, agent, seconds = (os.environ.pop(name, "") for name in
                                 ("TRY_DOOR", "TRY_NET", "TRY_AGENT_SOCKET", "TRY_SECONDS"))
    threading.Thread(target=watch, args=(door, float(seconds)), daemon=True).start()
    ports = {"{door}": port_for(door), **({"{net}": port_for(net)} if net else {})}
    for name, value in list(os.environ.items()):
        for mark, port in ports.items():
            if mark in value:
                os.environ[name] = value = value.replace(mark, f"http://127.0.0.1:{port}")
    from werkzeug.serving import run_simple

    from api.server import app

    run_simple(f"unix://{agent}", 0, app, threaded=True)


if __name__ == "__main__":
    main()
