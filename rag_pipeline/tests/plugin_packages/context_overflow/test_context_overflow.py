"""The context_overflow plugin (stage 142): a provider's "too long" is answered with ``compact``,
and nothing else is answered at all."""
from __future__ import annotations

import httpx
import openai
import pytest

from agent_runtime import request_errors
from agent_runtime.plugins import TurnContext, packages
from agent_runtime.plugins.catalog import _kind
from agent_runtime.plugins.packages.context_overflow import PLUGIN

# Lumen's answer to a request one window too long, as measured on 2026-12-01 (gemma-4-31b-it).
LUMEN_BODY = {"error": {"message": "Input length (140018 tokens) exceeds the maximum allowed length "
                                   "(136737 tokens). Use a shorter input or enable "
                                   "--allow-auto-truncate.", "type": "BadRequestError"}}


def _error(cls, status, body):
    response = httpx.Response(status, request=httpx.Request("POST", "https://lumen.invalid/v1/chat/completions"))
    return cls(f"Error code: {status} - {body}", response=response, body=body)


def _answer(exc):
    return PLUGIN.on_request_error(request_errors.describe(exc), TurnContext(peer="analyze"))


def test_lumens_too_long_is_compacted():
    exc = _error(openai.BadRequestError, 400, LUMEN_BODY)
    assert _answer(exc) == request_errors.COMPACT
    assert request_errors.reported_lengths(request_errors.describe(exc)) == (140018, 136737)


@pytest.mark.parametrize("cls,status,body", [
    (openai.BadRequestError, 400, {"error": {"message": "tool_choice is not supported"}}),
    (openai.RateLimitError, 429, {"error": {"message": "Rate limit reached"}}),
    (openai.InternalServerError, 500, {"error": {"message": "upstream error"}}),
])
def test_any_other_failure_is_left_alone(cls, status, body):
    assert _answer(_error(cls, status, body)) is None


def test_it_is_discovered_as_a_recovery_that_binds_nothing():
    found = {p.id: p for p in packages.discover()}
    assert found["context_overflow"] is PLUGIN or found["context_overflow"].id == PLUGIN.id
    assert PLUGIN.tools is None and _kind(PLUGIN) == "recovery"
