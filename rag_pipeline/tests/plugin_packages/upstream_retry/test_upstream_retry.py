"""The upstream_retry plugin (architecture stage 217): a model request the provider failed in
passing is sent again; anything else is left to end the run."""
from __future__ import annotations

import pytest

from agent_runtime.plugins.packages import upstream_retry as ur

LUMEN_BLIP = "Upstream error. Please try again."


@pytest.mark.parametrize("error", [
    {"type": "APIError", "status": None, "code": None, "message": LUMEN_BLIP},
    {"type": "InternalServerError", "status": 502, "code": None, "message": "Bad Gateway"},
    {"type": "ProviderError", "status": 503, "code": None, "message": "Service Unavailable"},
    {"type": "APIError", "status": 529, "code": None, "message": "Overloaded"},
    {"type": "APIConnectionError", "status": None, "code": None, "message": "Server disconnected"},
])
def test_a_passing_failure_is_retried(error):
    assert ur.on_request_error(error, None) == "retry"


@pytest.mark.parametrize("error", [
    {"type": "BadRequestError", "status": 400, "code": None,
     "message": "Input length (140018 tokens) exceeds the maximum allowed length (136737 tokens)"},
    {"type": "AuthenticationError", "status": 401, "code": None, "message": "invalid key"},
    {"type": "RateLimitError", "status": 429, "code": None, "message": "please try again later"},
    {"type": "NotFoundError", "status": 404, "code": None, "message": "model not found"},
    {"type": "ValueError", "status": None, "code": None, "message": "could not parse the reply"},
])
def test_anything_else_is_left_alone(error):
    assert ur.on_request_error(error, None) is None


def test_it_is_a_built_in_that_binds_no_tool():
    from agent_runtime import plugins

    plugin = next(p for p in plugins.registry().plugins() if p.id == "upstream_retry")
    assert plugin.on_request_error is not None
    assert plugins.registry().has_request_error()
