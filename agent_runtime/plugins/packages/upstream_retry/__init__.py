"""A model request the provider failed in passing is sent again (architecture stage 217;
plugin-system-plan.md, mount point 2).

Measured on a scratch server (2026-12-04): an admin-mode replay run ended after 688 s on Lumen's
``APIError: Upstream error. Please try again.``, raised from the loop's model request, with no
change made. The client retries an HTTP 5xx on its own, but this error arrives inside a reply
with no status, so nothing retried it and the whole run was lost to one blip.

This plugin answers such a failure with ``retry``. The host waits a moment, sends the same
request again and caps the attempts (``request_errors.MAX_RECOVERIES``); it never asks about a
time-out or a model proxy refusal. A failure counts as passing when the provider says so: a 5xx
status (500, 502, 503, 504, 529), or no status and a message that reads as transient ("upstream
error", "try again", "overloaded", "temporarily unavailable", "bad gateway", "service
unavailable", "connection reset"). A 4xx (a bad request, a refused key, a rate limit) is not.

It binds no tool, so there is nothing for a user to switch off.
"""
from __future__ import annotations

import re
from typing import Any, Mapping, Optional

from agent_runtime.plugins.manifest import BOTH, Plugin

TRANSIENT_STATUS = (500, 502, 503, 504, 529)
_TRANSIENT_RE = re.compile(
    r"upstream error|try again|overloaded|temporarily unavailable|bad gateway|"
    r"service unavailable|connection reset|server disconnected", re.I)


def is_transient(error: Mapping[str, Any]) -> bool:
    status = error.get("status")
    if isinstance(status, int):
        return status in TRANSIENT_STATUS
    return bool(_TRANSIENT_RE.search(str(error.get("message") or "")))


def on_request_error(error: Mapping[str, Any], ctx: Any) -> Optional[str]:
    from agent_runtime.request_errors import RETRY

    return RETRY if is_transient(error) else None


PLUGIN = Plugin(
    id="upstream_retry", peers=BOTH, order=98,
    on_request_error=on_request_error,
    about="when the model's provider fails a request in passing (an upstream error, a 5xx), sends "
          "the same request again after a moment",
)
