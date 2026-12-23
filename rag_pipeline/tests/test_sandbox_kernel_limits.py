"""How many notebook kernels the sandbox holds, for whom, and how much one may write and print (stage 396).

A kernel is played by a channel that answers "ready"; with a real one it is in
``plugin_packages/notebook/test_live_kernel.py``.
"""
import json
import sys
import threading
import time

import pytest

from agent_runtime import code_execution as ce
from agent_runtime import identity, live_kernels as lk
from agent_runtime.plugins.packages.notebook import protocol


class Channel(lk.KernelChannel):
    backend = "docker"

    def __init__(self):
        self.closed = False

    def recv(self, timeout=None):
        return {"bridge": "ready"}

    def alive(self):
        return not self.closed

    def close(self):
        self.closed = True


@pytest.fixture(autouse=True)
def sandbox(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_CODE_EXEC_WORK_ROOT", str(tmp_path / "work"))
    monkeypatch.setattr(lk, "_ensure_reaper", lambda: None)
    monkeypatch.setattr(lk, "_launch", lambda *_a, **_k: Channel())
    monkeypatch.setattr(lk, "_KERNELS", {})
    lk._ENDED.clear()
    yield
    lk.shutdown_all()
    assert lk._STARTING == [], "every place that was taken for a start is given back"


def start(who, path="a.ipynb", conversation=None):
    token = identity.set_user(identity.User(id=who, role=4) if who else None)
    try:
        return lk.start(folder(conversation or who), path, executor=object())
    finally:
        identity.reset_user(token)


def folder(conversation):
    return ce.session_workspace_dir(f"{conversation}::codeexec").resolve()


def running():
    return sorted((k.owner, k.key[1]) for k in lk._KERNELS.values())


def test_a_third_kernel_of_one_person_takes_the_place_of_their_oldest():
    start("ana", "1.ipynb")
    start("ana", "2.ipynb", "another conversation")
    start("ben", "x.ipynb")
    _kernel, gone = start("ana", "3.ipynb")
    assert gone == ["1.ipynb"]
    assert running() == [("ana", "2.ipynb"), ("ana", "3.ipynb"), ("ben", "x.ipynb")]
    assert "make room" in lk.why_ended(folder("ana"), "1.ipynb")
    assert lk.why_ended(folder("ana"), "1.ipynb") == "", "told once"


def test_a_kernel_that_runs_a_cell_is_never_taken():
    oldest, _ = start("ana", "1.ipynb")
    second, _ = start("ana", "2.ipynb")
    with oldest.lock:
        assert start("ana", "3.ipynb")[1] == ["2.ipynb"], "the oldest is at work"
        with lk._KERNELS[lk._key(folder("ana"), "3.ipynb")].lock:
            with pytest.raises(lk.KernelUnavailable, match="2 notebook kernels.*all at work"):
                start("ana", "4.ipynb")
    assert running() == [("ana", "1.ipynb"), ("ana", "3.ipynb")]


def test_somebody_elses_kernel_is_taken_only_once_nobody_used_it_for_a_while(monkeypatch):
    monkeypatch.setenv(lk.MAX_ENV, "2")
    first, _ = start("ana")
    start("ben")
    with pytest.raises(lk.KernelUnavailable, match="every place .* Try again"):
        start("cem")
    first.last_used -= lk.SPARED_S + 1
    with first.lock, pytest.raises(lk.KernelUnavailable):
        start("cem")
    _kernel, gone = start("cem")
    assert running() == [("ben", "a.ipynb"), ("cem", "a.ipynb")]
    assert gone == [], "nobody hears of another person's notebook"
    assert "make room" in lk.why_ended(folder("ana"), "a.ipynb")


def test_where_nobody_signs_in_only_the_total_counts(monkeypatch):
    monkeypatch.setenv(lk.MAX_ENV, "3")
    for i in range(4):
        gone = start(None, f"{i}.ipynb", "dev")[1]
    assert gone == ["0.ipynb"] and len(running()) == 3


def test_a_start_under_way_holds_its_place_and_gives_it_back(monkeypatch):
    monkeypatch.setenv(lk.MAX_ENV, "1")
    begun, go = threading.Event(), threading.Event()

    def slow(*_a, **_k):
        begun.set()
        go.wait(10)
        raise lk.KernelUnavailable("no container")

    ready = lk._launch
    monkeypatch.setattr(lk, "_launch", slow)
    failed = []

    def first():
        try:
            start("ana")
        except lk.KernelUnavailable as exc:
            failed.append(str(exc))

    thread = threading.Thread(target=first)
    thread.start()
    assert begun.wait(10)
    monkeypatch.setattr(lk, "_launch", ready)
    with pytest.raises(lk.KernelUnavailable, match="every place"):
        start("ben")
    go.set()
    thread.join(10)
    assert failed == ["no container"]
    start("ben")


def test_a_kernel_elsewhere_takes_no_place(monkeypatch):
    monkeypatch.setitem(lk.LAUNCHERS, "another place", lambda *_a: Channel())
    monkeypatch.setenv(lk.BACKEND_ENV, "another place")
    for i in range(3):
        assert start("ana", f"{i}.ipynb")[1] == []
    monkeypatch.setenv(lk.BACKEND_ENV, "sandbox")
    assert start("ana", "s.ipynb")[1] == [] and len(running()) == 4


def test_an_idle_kernel_ends_and_its_user_hears_why(caplog):
    kernel, _ = start("ana")
    assert lk.reap(time.monotonic() + lk.idle_seconds() - 5) == []
    with kernel.lock:
        assert lk.reap(time.monotonic() + lk.idle_seconds() + 5) == []
    with caplog.at_level("INFO", logger=lk.logger.name):
        assert lk.reap(time.monotonic() + lk.idle_seconds() + 5) == ["a.ipynb"]
    assert "Live kernel ended for a.ipynb: nobody used it for 30 minutes (0 left)" in caplog.text
    assert kernel.channel.closed and not kernel.folder.path.exists()
    assert lk.why_ended(folder("ana"), "a.ipynb") == "nobody used it for 30 minutes"


def test_a_kernel_that_writes_too_much_ends_and_keeps_what_was_carried_before(monkeypatch):
    monkeypatch.setattr(ce, "MAX_WORK_MB", 3)
    (folder("ana") / "big.bin").write_bytes(b"0" * 3_500_000)       # more than the limit, but it was there
    kernel, _ = start("ana")
    own = kernel.folder.path
    (own / "result.csv").write_text("a\n1\n")
    kernel.exchange()
    lk._drop_the_too_large()
    assert running(), "a cell can still make room"
    (own / "__pycache__").mkdir()
    (own / "__pycache__" / "more.bin").write_bytes(b"0" * 2_000_000)
    (own / "part.csv").write_text("x")
    lk._drop_the_too_large()
    assert running() == [] and kernel.channel.closed and not own.exists()
    assert kernel.exchange() == set() and not (folder("ana") / "part.csv").exists()
    assert (folder("ana") / "result.csv").exists()
    why = lk.why_ended(folder("ana"), "a.ipynb")
    assert "held 5 MB, and may hold 3 MB" in why and "delete" in why


def child(code, **more):
    return lk.PipeProcess([sys.executable, "-u", "-c", code], **more)


def all_lines(proc):
    got, ended = [], False
    while not ended:
        lines, ended = proc.read_lines(5)
        assert lines or ended, "nothing came for five seconds"
        got += lines
    return got


def test_what_nobody_reads_waits_in_the_kernel_and_not_here(monkeypatch):
    monkeypatch.setattr(lk, "MAX_WAITING", 100_000)
    proc = child("for i in range(3000): print(str(i).zfill(1000))")
    time.sleep(1)
    assert 100_000 <= proc._waiting < 102_000 and proc.alive()
    got = all_lines(proc)
    assert [int(x) for x in got] == list(range(3000))
    proc.close()


def test_a_kernel_with_unread_output_can_be_closed(monkeypatch):
    monkeypatch.setattr(lk, "MAX_WAITING", 1000)
    proc = child("import sys, threading\nthreading.Thread(target=sys.stdin.read, daemon=False).start()\n"
                 "for i in range(3000): print('x' * 1000)")
    began = time.monotonic()
    proc.close()
    assert time.monotonic() - began < 8 and not proc.alive()


def test_a_line_that_is_too_long_is_dropped_whole(monkeypatch):
    monkeypatch.setattr(lk, "MAX_LINE", 1000)
    proc = child("print('a'); print('b' * 2500); print('c' * 1000); print('d' * 998); print('e')")
    got = all_lines(proc)
    assert got == ["a", "d" * 998, "e"]
    proc.close()


def test_a_container_that_does_not_end_by_itself_is_ended_by_its_name(monkeypatch):
    ran = []
    monkeypatch.setattr(lk.fork_safe, "run", lambda argv, **_k: ran.append(argv))
    proc = child("import time; time.sleep(60)", container="agentkernel_x")
    real = proc.proc.wait
    monkeypatch.setattr(proc.proc, "wait", lambda timeout=None: real(0.1))
    proc.close()
    assert ran == [["docker", "kill", "agentkernel_x"]]
    real(5)


class Socket:
    """A kernel that answers a request with these messages (kind, content, what else is in the message)."""

    def __init__(self, *messages):
        self.messages = list(messages)

    def send(self, text):
        self.id = json.loads(text)["header"]["msg_id"]

    def recv(self, timeout=None):
        if not self.messages:
            raise TimeoutError
        kind, content, *more = self.messages.pop(0)
        return {**(more[0] if more else {}), "header": {"msg_type": kind}, "parent_header": {"msg_id": self.id}, "content": content}


DONE = [("execute_reply", {"status": "ok"}), ("status", {"execution_state": "idle"})]


def text(n):
    return ("stream", {"name": "stdout", "text": "x" * n})


def test_a_cell_that_prints_without_end_is_stopped_and_its_beginning_kept(monkeypatch):
    monkeypatch.setattr(protocol, "MAX_OUTPUT", 1000)
    monkeypatch.setattr(protocol, "KEPT_OF_TOO_MUCH", 100)
    got = protocol.execute(Socket(*[text(300)] * 50), "c", "s", 5)
    assert got["too_much"] and got["timed_out"] and got["status"] == "error"
    assert "".join(got["outputs"][0]["text"]) == "x" * 100 + "\n[the rest was left out]\n"
    picture = ("display_data", {"data": {"image/png": "p" * 1100}})
    assert protocol.execute(Socket(picture, *DONE), "c", "s", 5)["too_much"]


def test_what_the_bridge_left_out_counts_as_printed(monkeypatch):
    monkeypatch.setattr(protocol, "MAX_OUTPUT", 1000)
    assert protocol.execute(Socket((*text(100), {"left_out": 5000}), *DONE), "c", "s", 5)["too_much"]
    page = ("display_data", {"data": {"text/plain": "left out"}}, {"left_out": 5000})
    assert protocol.execute(Socket(page, *DONE), "c", "s", 5)["status"] == "ok", "one large output does not stop a cell"


def test_output_that_a_cell_clears_does_not_count(monkeypatch):
    monkeypatch.setattr(protocol, "MAX_OUTPUT", 1000)
    for wait in (True, False):
        frames = [text(600), ("clear_output", {"wait": wait})] * 5
        got = protocol.execute(Socket(*frames, text(600), *DONE), "c", "s", 5)
        assert not got.get("too_much") and got["status"] == "ok"
        assert len("".join(got["outputs"][0]["text"])) == 600
    assert not protocol.execute(Socket(text(1000), *DONE), "c", "s", 5).get("too_much")
