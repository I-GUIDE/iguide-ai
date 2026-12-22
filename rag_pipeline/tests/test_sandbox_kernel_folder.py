"""A live notebook kernel works in its own copy of the conversation's folder (stage 360).

What is carried over between the two, without a kernel: the kernel's side is played by writing in its
folder. What a notebook sees of it is in ``plugin_packages/notebook/test_live_kernel.py``, with a real one.
"""
import os
from pathlib import Path

import pytest

from agent_runtime import code_execution as ce
from agent_runtime import live_kernels

pytestmark = pytest.mark.skipif(not hasattr(os, "fwalk"), reason="folders are not read by descriptor here")


@pytest.fixture
def two(tmp_path, monkeypatch):
    """The conversation's folder with one file, and a kernel's folder that has it too."""
    monkeypatch.setenv("AGENT_CODE_EXEC_WORK_ROOT", str(tmp_path / "work"))
    ws = ce.session_workspace_dir("kernel::codeexec").resolve()
    (ws / "data").mkdir()
    (ws / "data" / "in.csv").write_text("a\n1\n")
    folder = live_kernels.KernelFolder(ws)
    assert folder.exchange() == set()
    assert (folder.path / "data" / "in.csv").read_text() == "a\n1\n"
    return ws, folder


@pytest.fixture
def copied(monkeypatch):
    """Which files are copied, and to which folder."""
    seen, real = [], ce._copy_file
    monkeypatch.setattr(ce, "_copy_file", lambda src, source, dst, target: (
        seen.append((dst.name, str(target))), real(src, source, dst, target)))
    return seen


def test_each_folder_gets_what_changed_in_the_other_and_nothing_twice(two, copied):
    ws, folder = two
    own = folder.path
    (own / "out").mkdir()
    (own / "out" / "result.csv").write_text("from a cell")
    (ws / "upload.csv").write_text("from the user")
    assert folder.exchange() == set()
    assert (ws / "out" / "result.csv").read_text() == "from a cell"
    assert (own / "upload.csv").read_text() == "from the user"
    assert copied == [(ws.name, "out/result.csv"), (own.name, "upload.csv")]

    copied.clear()
    folder.exchange()
    assert copied == [], "nothing changed"

    (own / "upload.csv").write_text("cleaned by a cell")
    (ws / "data" / "in.csv").write_text("edited by a tool")
    folder.exchange()
    assert (ws / "upload.csv").read_text() == "cleaned by a cell"
    assert (own / "data" / "in.csv").read_text() == "edited by a tool", "the kernel's older copy is not written back"
    assert len(copied) == 2


def test_a_file_that_a_cell_deleted_is_deleted(two):
    ws, folder = two
    (folder.path / "data" / "in.csv").unlink()
    folder.exchange()
    assert not (ws / "data" / "in.csv").exists()
    folder.exchange()
    assert not (folder.path / "data" / "in.csv").exists(), "and does not come back"
    # The host stages an attached file again at every turn, with the time it had.
    (ws / "data" / "in.csv").write_text("a\n1\n")
    folder.exchange()
    assert (folder.path / "data" / "in.csv").read_text() == "a\n1\n", "put back there, it is a new file"


def test_a_file_that_was_changed_since_is_not_deleted(two):
    ws, folder = two
    (folder.path / "data" / "in.csv").unlink()
    (ws / "data" / "in.csv").write_text("the user's new version")
    folder.exchange()
    for where in (ws, folder.path):
        assert (where / "data" / "in.csv").read_text() == "the user's new version"


def test_a_file_that_cannot_be_looked_at_is_not_deleted(two, monkeypatch):
    """A cell can take away the right to read a folder. The files in it are still there."""
    ws, folder = two
    real = os.stat

    def stat(path, *args, **kwargs):
        if str(path).startswith(str(folder.path / "data")):
            raise PermissionError(13, "Permission denied", str(path))
        return real(path, *args, **kwargs)

    monkeypatch.setattr(os, "stat", stat)
    folder.exchange()
    assert (ws / "data" / "in.csv").read_text() == "a\n1\n"


def test_no_link_of_a_kernels_reaches_the_conversations_folder(two, tmp_path, monkeypatch):
    ws, folder = two
    outside = tmp_path / "outside.txt"
    outside.write_text("the host's")
    # Links that appear after the host has looked for them, as a cell can do at any time.
    monkeypatch.setattr(ce, "drop_links", lambda folder: None)
    (folder.path / "secret.txt").symlink_to(outside)
    (folder.path / "elsewhere").symlink_to(tmp_path)
    (folder.path / "latest.csv").symlink_to("data/in.csv")
    (folder.path / "notes.txt").symlink_to(outside)
    (ws / "notes.txt").write_text("from the user")
    folder.exchange()
    assert sorted(p.name for p in ws.iterdir()) == ["data", "latest.csv", "notes.txt"]
    assert not any(p.is_symlink() for p in ws.rglob("*")), "a link inside the folder comes as the file it names"
    assert (ws / "latest.csv").read_text() == "a\n1\n"
    assert outside.read_text() == "the host's", "nor is a file written through one"


def test_what_could_not_be_copied_is_named_and_tried_again(two, monkeypatch):
    ws, folder = two
    (folder.path / "big.tif").write_text("a cell's")
    (ws / "data" / "in.csv").write_text("the user's new version")
    real, full = ce._copy_file, OSError(28, "No space left on device")
    monkeypatch.setattr(ce, "_copy_file", lambda *a: (_ for _ in ()).throw(full))
    assert folder.exchange() == {"big.tif", "data/in.csv"}
    monkeypatch.setattr(ce, "_copy_file", real)
    assert folder.exchange() == set()
    assert (ws / "big.tif").read_text() == "a cell's"
    assert (ws / "data" / "in.csv").read_text() == "the user's new version", "not the kernel's older copy"
    assert (folder.path / "data" / "in.csv").read_text() == "the user's new version"


def test_what_was_written_after_the_last_call_is_kept_when_the_kernel_ends(two, copied):
    ws, folder = two
    (folder.path / "late.csv").write_text("by a thread that a cell started")
    (ws / "new.tif").write_text("from the user")
    folder.close()
    assert (ws / "late.csv").read_text() == "by a thread that a cell started"
    assert copied == [(ws.name, "late.csv")], "nothing is brought into a folder that is going"
    assert not folder.path.exists()
    assert folder.exchange() == set(), "a call that was still waiting for the kernel"


# --- what a kernel's container is given -----------------------------------------------------------

class Ready:
    """A container that says its kernel is ready."""

    started = []

    def __init__(self, argv, **_kwargs):
        self.started.append(argv)

    def read_lines(self, wait):
        return ['{"bridge": "ready"}'], False

    def send_line(self, line):
        pass

    def alive(self):
        return True

    def close(self):
        pass


@pytest.fixture
def containers(monkeypatch):
    monkeypatch.setattr(Ready, "started", [])
    monkeypatch.setattr(live_kernels, "PipeProcess", Ready)
    yield Ready.started
    live_kernels.shutdown_all()


def _mounts(argv):
    return [value for flag, value in zip(argv, argv[1:]) if flag == "-v"]


def test_a_container_gets_the_kernels_folder_and_never_the_conversations(two, containers):
    ws, _ = two
    kernel, _evicted = live_kernels.start(ws, "data/a.ipynb", executor=ce.DockerCodeExecutor(image="img"),
                                          deps_cache=ws / ce.DEPS_DIRNAME)
    own = kernel.folder.path
    assert own != ws and (own / "data" / "in.csv").exists()
    assert _mounts(containers[0]) == [f"{own}:/work:rw", f"{ws}/{ce.DEPS_DIRNAME}:/work/{ce.DEPS_DIRNAME}:ro"]
    live_kernels.shutdown(ws, "data/a.ipynb")
    assert not own.exists()


def test_the_code_execution_service_takes_that_folder(two, containers, monkeypatch):
    from gateway.code_exec import server

    ws, _ = two
    monkeypatch.setattr(server, "_executor", ce.DockerCodeExecutor(image="img"))

    class Client:
        def call(self, method, path, json_body=None, **_kwargs):
            if path == "/v1/kernels":
                import json

                return json.loads(server.start_kernel(None, json_body).body)
            return {"lines": ['{"bridge": "ready"}'], "ended": False}

    executor = ce.ServiceCodeExecutor(url="http://service", image="img")
    executor._client = Client()
    kernel, _evicted = live_kernels.start(ws, "data/a.ipynb", executor=executor)
    assert _mounts(containers[0]) == [f"{kernel.folder.path}:/work:rw"]


def test_a_kernel_that_does_not_start_leaves_no_folder(two, tmp_path, monkeypatch):
    ws, folder = two
    folder.close()
    with pytest.raises(live_kernels.KernelUnavailable):
        live_kernels.start(ws, "a.ipynb", executor=ce.DisabledExecutor("no docker here"))
    assert [p.name for p in Path(tmp_path / "work").iterdir()] == [ws.name]
