"""Stage 393: how much one code run may write and print.

A run works in a folder on the host's disk, beside everybody's files, and what it prints was read into the
agent's memory whole. Its time was the only limit: three minutes of printing are gigabytes.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from agent_runtime import code_execution as ce  # noqa: E402

SESSION = "conversation::codeexec"


@pytest.fixture(autouse=True)
def small(monkeypatch, tmp_path):
    (tmp_path / "work").mkdir()
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))
    monkeypatch.setenv(ce.WORK_ROOT_ENV, str(tmp_path / "work"))
    monkeypatch.setattr(ce, "MAX_WORK_MB", 5)
    monkeypatch.setattr(ce, "MAX_PRINTED_MB", 1)


def run(code: str, **kwargs):
    return ce.LocalSubprocessExecutor().execute(code, session=SESSION, timeout=60, **kwargs)


def left() -> set:
    folder = ce.session_workspace_dir(SESSION)
    return {name for name in ce._stat_map(folder) if name.endswith((".bin", ".txt"))}


def test_a_run_that_goes_on_writing_is_stopped_and_nothing_of_it_is_kept():
    run("open('before.txt', 'w').write('kept')")
    began = time.monotonic()
    done = run("import time\nopen('new.txt', 'w').write('x')\nn = 0\nwhile True:\n    n += 1\n"
               "    open(f'{n}.bin', 'wb').write(bytes(1_000_000))\n    time.sleep(0.05)")
    assert time.monotonic() - began < 30 and not done.timed_out
    assert done.interrupted == "too_much" and "may hold 5 MB" in done.error and not done.ok
    assert left() == {"before.txt"}
    assert [a["filename"] for a in done.artifacts if not a["filename"].endswith(".py")] == []
    assert any(a["filename"].endswith(".py") for a in done.artifacts)          # its code can be read


def test_a_run_that_wrote_too_much_before_anybody_looked_is_refused_too():
    done = run("open('big.bin', 'wb').write(bytes(6_000_000))")
    assert done.interrupted == "too_much" and left() == set()


def test_a_run_may_make_room_in_a_folder_that_is_too_full(monkeypatch):
    run("open('big.bin', 'wb').write(bytes(4_000_000))")
    monkeypatch.setattr(ce, "MAX_WORK_MB", 2)
    done = run("import time\ntime.sleep(1.5)\nprint('done')")
    assert done.ok and done.stdout.strip() == "done"                # what was there before stops nobody
    assert run("open('more.bin', 'wb').write(bytes(2_000_000))").interrupted == "too_much"
    monkeypatch.setattr(ce, "MAX_WORK_MB", 0)                       # no limit
    assert run("open('more.bin', 'wb').write(bytes(2_000_000))").ok


@pytest.mark.parametrize("stream", ["stdout", "stderr"])
def test_a_run_that_goes_on_printing_is_stopped(stream):
    done = run(f"import sys\nwhile True:\n    sys.{stream}.write('0123456789' * 1000)")
    assert done.interrupted == "too_much" and "printed more than 1 MB" in done.error
    assert len(done.stdout) + len(done.stderr) < 3 * ce.MAX_OUTPUT_CHARS


def test_an_ordinary_run_keeps_what_it_wrote():
    done = run("open('table.txt', 'w').write('a')\nprint('x' * 900_000)")
    assert done.ok and done.interrupted is None and left() == {"table.txt"}
