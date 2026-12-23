"""What happens when a model request fails (architecture stage 142; plugin-system-plan.md, mount
point 2).

Before this, a failed request in the single loop ended the turn, whatever the failure. The client
already retries once and Lumen fails over, but a provider's refusal of a request that is too long
was never recovered: the context budget is an estimate made before sending, and when it is wrong
the provider's 400 reached the user.

``on_request_error(error, ctx)`` lets a reviewed plugin answer such a failure with one word:

- ``retry``: send the same request again, after a short pause;
- ``compact``: send the request again with the history fitted to a smaller budget (the thread's
  compaction or the trim, whichever the loop uses), which the host derives from the failure;
- ``fail``: end the turn now, as before.

A plugin never changes the model, its reasoning effort or the request's content: the answer is
a word, and the host does the rest. The host caps the attempts (``MAX_RECOVERIES`` per model
request) and never asks about a failure that is fatal on purpose: a request past its time limit
(``LLMCallTimeout``) and a refusal by the model proxy (its subclass), which another attempt would
meet again.

``error`` is shown to a plugin as a plain description, not the client's exception object, so a
plugin does not depend on the SDK's classes: ``{"type", "status", "code", "message"}``.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

RETRY, COMPACT, FAIL = "retry", "compact", "fail"
ACTIONS = (RETRY, COMPACT, FAIL)

#: Recoveries the host allows for one model request; past it the failure ends the turn.
MAX_RECOVERIES = 2
#: Seconds before a ``retry`` is sent.
RETRY_PAUSE_S = 2.0
#: The share of the provider's stated limit a compacted request is fitted to, when the failure
#: names both lengths; the estimate the budget uses is not the provider's count.
COMPACT_MARGIN = 0.85
#: Without the lengths, the share of the failed request's estimated size to fit to.
COMPACT_BLIND = 0.6

# Three providers' wording, each seen:
#   AnvilGPT (vLLM):  "Input length (66,275) exceeds model's maximum context length (65,536)"
#   Lumen:            "Input length (140018 tokens) exceeds the maximum allowed length
#                      (136737 tokens)" (measured 2026-12-01, gemma-4-31b-it)
#   OpenAI:           code "context_length_exceeded", "This model's maximum context length is
#                      128000 tokens. However, your messages resulted in 130123 tokens."
_OVERFLOW_RE = re.compile(
    r"context_length_exceeded|maximum (?:context|allowed) length|context length|"
    r"context window|too many tokens|prompt is too long", re.I)
_VLLM_RE = re.compile(r"input length \(([\d,]+)(?: tokens)?\) exceeds .*?\(([\d,]+)(?: tokens)?\)",
                      re.I | re.S)
_OPENAI_RE = re.compile(r"maximum context length is ([\d,]+) tokens.*?resulted in ([\d,]+) tokens",
                        re.I | re.S)


def describe(exc: BaseException) -> Dict[str, Any]:
    """What a plugin is shown of a failed request."""
    status = getattr(exc, "status_code", None)
    if status is None:
        status = getattr(getattr(exc, "response", None), "status_code", None)
    code = getattr(exc, "code", None)
    body = getattr(exc, "body", None)
    if code is None and isinstance(body, dict):
        inner = body.get("error") if isinstance(body.get("error"), dict) else body
        code = inner.get("code")
    return {"type": type(exc).__name__, "status": status if isinstance(status, int) else None,
            "code": str(code) if code else None, "message": str(exc)[:2000]}


def is_context_overflow(error: Dict[str, Any]) -> bool:
    """A provider's refusal of a request longer than the model's window."""
    if error.get("status") not in (None, 400, 413):
        return False
    text = f"{error.get('code') or ''} {error.get('message') or ''}"
    return bool(_OVERFLOW_RE.search(text))


def reported_lengths(error: Dict[str, Any]) -> Optional[Tuple[int, int]]:
    """``(input, limit)`` in the provider's tokens, when its message states both."""
    text = str(error.get("message") or "")
    m = _VLLM_RE.search(text)
    if m:
        return int(m.group(1).replace(",", "")), int(m.group(2).replace(",", ""))
    m = _OPENAI_RE.search(text)
    if m:
        return int(m.group(2).replace(",", "")), int(m.group(1).replace(",", ""))
    return None


def compacted_budget(error: Dict[str, Any], sent_estimate: int) -> int:
    """The budget, in the loop's own estimate, a compacted request is fitted to.

    The provider counts differently from the estimate, so the target is the estimate scaled by
    the provider's own ratio of limit to input, less a margin. Without the two numbers, a fixed
    share of what was sent."""
    lengths = reported_lengths(error)
    if lengths and lengths[0] > 0:
        ratio = min(1.0, lengths[1] / lengths[0]) * COMPACT_MARGIN
    else:
        ratio = COMPACT_BLIND
    return max(1, int(sent_estimate * ratio))


def fatal(exc: BaseException) -> bool:
    """A failure no plugin is asked about: another attempt would meet it again."""
    from agent_runtime.llm_timeout import LLMCallTimeout

    return isinstance(exc, LLMCallTimeout)


# What an HTTP status of the model's service means to the person who asked. The first three do not
# pass by themselves.
_OPERATOR = ("The service that runs the model does not accept this agent's {what}. Only the people who run this "
             "server can change that, so asking again does not help.")
_BY_STATUS = {
    401: _OPERATOR.format(what="key"), 403: _OPERATOR.format(what="key"), 402: _OPERATOR.format(what="account"),
    404: "The model that was asked for is not offered any more. Choose another one.",
    429: "The service that runs the model has too many requests right now. Ask again in a few minutes.",
}


def lasting(exc: BaseException) -> bool:
    """Whether the next request of the turn would meet the same failure: a time-out that already had its
    retries, a refusal by the model proxy, a key or a model that is not accepted."""
    return fatal(exc) or describe(exc)["status"] in (401, 402, 403, 404) and _of_the_model(exc)


def _of_the_model(exc: BaseException) -> bool:
    import openai

    return isinstance(exc, openai.OpenAIError)


def for_user(exc: BaseException) -> str:
    """What happened, and what to do, for the person who asked (stage 394). An exception's own text is for the
    log: it holds whatever the service sent, a proxy's page or the name of a machine."""
    from agent_runtime.model_proxy import ModelProxyRefusal

    if isinstance(exc, ModelProxyRefusal):
        return str(exc)                              # written for the user: a limit of theirs, and what to do
    if fatal(exc):
        return "The model did not answer in time. Ask again in a few minutes, or choose another model."
    error = describe(exc)
    if not _of_the_model(exc):
        return (f"Something went wrong inside the agent ({error['type']}). Ask again. If it happens again, tell the "
                "people who run this server when it happened.")
    if is_context_overflow(error):
        return ("This conversation has become too long for the model. Ask in a new conversation, or choose a model "
                "that takes more text.")
    return _BY_STATUS.get(error["status"], "The service that runs the model failed. Ask again in a few minutes, or "
                                           "choose another model.")


__all__ = ["ACTIONS", "COMPACT", "COMPACT_BLIND", "COMPACT_MARGIN", "FAIL", "MAX_RECOVERIES",
           "RETRY", "RETRY_PAUSE_S", "compacted_budget", "describe", "fatal",
           "for_user", "is_context_overflow", "lasting", "reported_lengths"]
