"""A request body may narrow what a deployment offers, never widen it (stage 106).

Two fields did widen it. ``skillPaths`` handed caller-chosen server directories to skill
discovery, and ``codeExec: true`` switched the sandbox on over ``AGENT_CODE_EXEC=0``. Both are
honoured only where the caller is the team: ``dev`` and ``local`` mode.
"""
import pytest

from agent_runtime import deployment_mode


def _normalize(monkeypatch, mode, body, **env):
    from api import server

    monkeypatch.setenv("AGENT_MODE", mode)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    return server._normalize_agent_chat_request({"user_input": "hi", **body})


@pytest.mark.parametrize("mode,kept", [("dev", True), ("local", True), ("token", False),
                                        ("demo", False)])
def test_skill_roots_from_the_request_only_for_the_team(monkeypatch, mode, kept):
    out = _normalize(monkeypatch, mode, {"skillPaths": ["/srv/somewhere"]})
    assert (out["skill_roots"] == ["/srv/somewhere"]) is kept


@pytest.mark.parametrize("mode,kept", [("dev", True), ("local", True), ("token", False),
                                        ("demo", False)])
def test_code_exec_cannot_be_switched_on_over_the_deployment(monkeypatch, mode, kept):
    out = _normalize(monkeypatch, mode, {"codeExec": True}, AGENT_CODE_EXEC="0")
    assert (out["code_exec"] is True) is kept


@pytest.mark.parametrize("mode", ["dev", "token", "demo"])
def test_a_request_can_always_narrow(monkeypatch, mode):
    out = _normalize(monkeypatch, mode, {"codeExec": False}, AGENT_CODE_EXEC="1")
    assert out["code_exec"] is False


def test_code_exec_true_passes_where_the_deployment_has_it_on(monkeypatch):
    out = _normalize(monkeypatch, "token", {"codeExec": True}, AGENT_CODE_EXEC="1")
    assert out["code_exec"] is True


def test_which_modes_may_widen(monkeypatch):
    for mode, expected in (("dev", True), ("local", True), ("token", False), ("demo", False)):
        monkeypatch.setenv("AGENT_MODE", mode)
        assert deployment_mode.request_may_widen() is expected
