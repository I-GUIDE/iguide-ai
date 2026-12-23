"""Stage 393: a tool's temporary folders go when its call has ended (``scratch``)."""
from __future__ import annotations

import ast
import sys
import tempfile
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from agent_runtime import scratch, tool_limits  # noqa: E402
from agent_runtime.plugins import ToolFlags  # noqa: E402


@pytest.fixture(autouse=True)
def temp(monkeypatch, tmp_path):
    (tmp_path / "tmp").mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "tmp"))
    return tmp_path / "tmp"


def test_a_calls_folders_are_removed_whatever_becomes_of_it(temp):
    def works():
        Path(scratch.folder("one_"), "a.txt").write_text("x")
        assert len(list(temp.iterdir())) == 1
        return "done"

    def fails():
        scratch.folder("two_")
        raise ValueError("no")

    assert tool_limits.run_limited("t", works) == "done"            # a tool without a limit
    assert tool_limits.run_limited("t", works, ToolFlags()) == "done"
    with pytest.raises(ValueError):
        tool_limits.run_limited("t", fails, ToolFlags())
    assert list(temp.iterdir()) == []


def test_the_folder_of_a_call_that_was_given_up_on_stays_until_it_ends(temp):
    go, ended = threading.Event(), threading.Event()

    def slow():
        there = Path(scratch.folder("slow_"))
        go.wait(20)
        (there / "late.txt").write_text("x")                        # it still needs its folder
        ended.set()

    assert "did not finish" in tool_limits.run_limited("slow_tool", slow, ToolFlags(timeout_s=0.3))
    assert len(list(temp.iterdir())) == 1
    go.set()
    assert ended.wait(20)
    until = threading.Event()
    for _ in range(100):
        if not list(temp.iterdir()):
            break
        until.wait(0.1)
    assert list(temp.iterdir()) == []


def test_a_call_inside_another_leaves_the_outer_ones_folder(temp):
    with scratch.cleared():
        outer = Path(scratch.folder("outer_"))
        with scratch.cleared():
            inner = Path(scratch.folder("inner_"))
        assert outer.is_dir() and not inner.exists()
    assert not outer.exists()


#: Modules that make a temporary folder of their own and remove it themselves: ``finally``, or with what it is for.
OWN = {"admin_ask.py", "admin_browser.py", "admin_engine.py", "admin_frontend.py", "admin_gate.py", "admin_try.py",
       "code_execution.py", "element_resolver.py", "live_kernels.py", "scratch.py", "tool_bridge.py", "user_packages.py",
       "view_check.py"}


def test_no_tool_makes_a_temporary_folder_that_nobody_removes():
    found = set()
    for path in [*(ROOT / "agent_runtime").rglob("*.py"), ROOT / "extractors/geo_handles.py"]:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Attribute) and node.attr == "mkdtemp":
                found.add(path.name)
    assert found == OWN, "use scratch.folder(), which removes the folder when the tool's call has ended"
