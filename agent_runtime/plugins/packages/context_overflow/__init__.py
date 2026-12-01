"""A request the provider refused as too long is compacted and sent again (architecture stage
142; plugin-system-plan.md, mount point 2).

The single loop fits its history to a budget before each request, but the budget is an estimate:
the window is configured per model, not reported, and the token count is approximate. When the
estimate is wrong the provider answers 400 ("Input length (140018 tokens) exceeds the maximum
allowed length (136737 tokens)") and, before this, that ended the turn with the provider's text in
front of the user.

This plugin answers such a refusal with ``compact``. The host lowers the session's budget from the
lengths the refusal states and sends the request again, fitted with the loop's own compaction or
trim. It answers nothing else: any other failure ends the turn as it did.

It binds no tool, so there is nothing for a user to switch off.
"""
from __future__ import annotations

from typing import Any, Mapping, Optional

from agent_runtime.plugins.manifest import BOTH, Plugin


def on_request_error(error: Mapping[str, Any], ctx: Any) -> Optional[str]:
    from agent_runtime.request_errors import COMPACT, is_context_overflow

    return COMPACT if is_context_overflow(dict(error)) else None


PLUGIN = Plugin(
    id="context_overflow", peers=BOTH, order=97,
    on_request_error=on_request_error,
    about="when the model's provider refuses a request as longer than its window, compacts the "
          "conversation and sends the request again",
)
