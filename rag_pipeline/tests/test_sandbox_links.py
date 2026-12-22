"""A link that sandboxed code makes leads the host nowhere outside its folder (stage 352).

Code runs write in folders that the host reads and writes afterwards as itself. A link in one that
names a file of the host's was followed: the file came back as the run's own output.
"""
import os

import pytest

from agent_runtime import code_execution as ce

pytestmark = pytest.mark.skipif(not hasattr(os, "fwalk"), reason="folders are not read by descriptor here")
S = "links::codeexec"


@pytest.fixture(autouse=True)
def folders(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_CODE_EXEC_WORK_ROOT", str(tmp_path / "work"))
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))


@pytest.fixture
def outside(tmp_path):
    path = tmp_path / "outside.txt"
    path.write_text("the host's")
    return path


def run(leave, **kwargs):
    """A run whose code does ``leave(folder)``."""
    class Executor(ce.CodeExecutor):
        backend = "fake"

        def preinstalled(self):
            return {}

        def _run(self, work, timeout, deps, deps_cache=None, entrypoint=None):
            leave(work)
            return 0, "", "", False, None

    return Executor().execute("print(1)", session=S, **kwargs)


def test_a_link_out_of_a_runs_folder_is_no_output_of_the_run(tmp_path, outside):
    def leave(work):
        (work / "own.txt").write_text("the run's")
        (work / "link.txt").symlink_to(outside)
        (work / "folder").symlink_to(tmp_path)

    names = [a["filename"] for a in run(leave).artifacts]
    assert "own.txt" in names and "link.txt" not in names and outside.name not in names
    kept = ce.session_workspace_dir(S)
    assert {p.name for p in kept.iterdir()} >= {"own.txt"} and not (kept / "link.txt").exists()
    assert not (kept / "folder").exists()


def test_a_link_inside_the_folder_still_stands_for_the_file_it_names():
    def leave(work):
        (work / "run_3.csv").write_text("a,b\n")
        (work / "latest.csv").symlink_to("run_3.csv")

    assert {"run_3.csv", "latest.csv"} <= {a["filename"] for a in run(leave).artifacts}
    assert (ce.session_workspace_dir(S) / "latest.csv").read_text() == "a,b\n"


def test_the_runs_record_is_not_written_through_a_link(outside, monkeypatch):
    monkeypatch.setattr(ce, "artifacts_enabled", lambda: True)
    from agent_runtime import artifacts

    run(lambda work: [(work / name).symlink_to(outside) for name in (
        artifacts.MANIFEST_FILENAME, artifacts.RUN_FILENAME, artifacts.INPUTS_FILENAME)])
    assert outside.read_text() == "the host's"


def test_a_link_in_the_conversations_folder_is_gone_before_anything_uses_it(tmp_path, outside):
    """No sandboxed code has that folder itself since stage 360. This holds if something ever does."""
    folder = ce.session_workspace_dir(S)
    (folder / "data").mkdir()
    (folder / "data" / "deep.txt").symlink_to(outside)
    (folder / "out.txt").symlink_to(outside)
    (folder / "elsewhere").symlink_to(tmp_path)
    seen = []
    run(lambda work: (seen.extend(sorted(p.name for p in work.rglob("*"))),
                      (work / "out.txt").write_text("the run's")))
    assert not {"deep.txt", "out.txt", "elsewhere"} & set(seen)
    assert outside.read_text() == "the host's"
    assert (folder / "out.txt").read_text() == "the run's"

    (folder / "elsewhere").symlink_to(tmp_path)
    ce.session_workspace_dir(S)
    assert not os.path.lexists(folder / "elsewhere")


def test_no_link_is_followed_that_appears_after_the_check(tmp_path, outside):
    """What a live kernel can do in its folder between the look at a path and its use."""
    folder = ce.session_workspace_dir(S)
    (folder / "out.txt").symlink_to(outside)
    (folder / "elsewhere").symlink_to(tmp_path)
    for rel in ("out.txt", f"elsewhere/{outside.name}"):
        for flags in (os.O_RDONLY, os.O_WRONLY | os.O_CREAT | os.O_TRUNC):
            with pytest.raises(OSError):
                ce._open_in(folder, ce.Path(rel), flags)
    assert outside.read_text() == "the host's"


def test_a_graded_tree_has_no_link_out_of_it_when_the_tests_have_ended(tmp_path, outside, monkeypatch):
    """The host reads the tree again after a change's tests wrote in it: to grade, and for the engine."""
    from agent_runtime import admin_containers, admin_gate

    tree = tmp_path / "tree"
    tree.mkdir()
    (tree / "AGENTS.md").write_text("read me")
    (tree / "CLAUDE.md").symlink_to("AGENTS.md")

    def run(kind, timeout, **given):
        (tree / "notes.md").symlink_to(outside)
        raise TimeoutError("it took too long")

    monkeypatch.setattr(admin_containers, "run", run)
    monkeypatch.setattr(admin_gate, "grading_user", lambda tree: "1000:1000")
    assert admin_gate.container_runner(tree, ["-m", "pytest"], 5)[0] == 124
    assert sorted(p.name for p in tree.iterdir()) == ["AGENTS.md", "CLAUDE.md"]


def test_a_copy_keeps_a_files_time_and_its_right_to_run(tmp_path):
    src, dst = tmp_path / "a", tmp_path / "b"
    (src / "deep").mkdir(parents=True)
    dst.mkdir()
    script = src / "deep" / "run.sh"
    script.write_text("echo")
    script.chmod(0o755)
    os.utime(script, ns=(1_700_000_000_123_456_789,) * 2)
    ce._copy_tree(src, dst)
    copied = (dst / "deep" / "run.sh").stat()
    assert (copied.st_mode & 0o777, copied.st_mtime_ns) == (0o755, 1_700_000_000_123_456_789)


def test_the_package_cache_is_not_walked(monkeypatch):
    """Tens of thousands of files that the host only mounts, and every tool call asks for the folder."""
    folder = ce.session_workspace_dir(S)
    (folder / ce.DEPS_DIRNAME / "numpy").mkdir(parents=True)
    walked = []
    real = os.fwalk

    def fwalk(top):
        for at, dirs, files, fd in real(top):
            walked.append(at)
            yield at, dirs, files, fd

    monkeypatch.setattr(os, "fwalk", fwalk)
    ce.session_workspace_dir(S)
    assert walked == [os.path.realpath(folder)]
