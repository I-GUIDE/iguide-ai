"""Gateway G3e: sign-in, the request rules and the map-claim rules have ONE copy each
(docs/agent-architecture-changes.md, Stage G3e).

They moved out of ``api/server.py`` and ``supervisor/graph.py``; both import them back. If a
second copy appears on either side, the gateway and the agent can disagree about a caller or a
claim, which is what the move exists to prevent.
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

pytest.importorskip("flask")

import api.server as server  # noqa: E402
from agent_runtime import answer_checks  # noqa: E402
from agent_runtime.supervisor import graph  # noqa: E402
from gateway import request_contract, signin  # noqa: E402


def test_the_agent_uses_the_gateways_copy():
    for module in (signin, request_contract):
        for name in module.__all__:
            assert getattr(server, name) is getattr(module, name), name
    for name in answer_checks.__all__:
        assert getattr(graph, name) is getattr(answer_checks, name), name


def _top_level_names(path: Path) -> set:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            out.add(node.name)
        elif isinstance(node, ast.Assign):
            out.update(t.id for t in node.targets if isinstance(t, ast.Name))
    return out


def test_neither_side_defines_a_second_copy():
    in_server = _top_level_names(ROOT / "api" / "server.py")
    assert not in_server & (set(signin.__all__) | set(request_contract.__all__))
    in_graph = _top_level_names(ROOT / "agent_runtime" / "supervisor" / "graph.py")
    assert not in_graph & set(answer_checks.__all__)


def test_the_front_does_not_reach_into_the_agent_for_sign_in():
    source = (ROOT / "gateway" / "front" / "server.py").read_text(encoding="utf-8")
    for name in (*signin.__all__, *request_contract.__all__):
        assert f"agent_api.{name}" not in source and f"_agent().{name}" not in source, name
