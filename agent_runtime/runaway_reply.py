"""A model reply that runs away, stopped while it streams (architecture stage 305).

Stage 285 found the admin engine's hang. At temperature 0 (how every Lumen client is built), one
request made Lumen deepseek-v4-flash deliberate without end: content arrived every ~10 ms at about
390 characters a second, with no tool call, until Lumen cut the stream at 600 s with "Upstream
error". The client then sent the same request twice more. Greedy decoding gives the same output
to the same request, so each retry repeated the loop, and the run died after half an hour.
Stage 300 saw it again in seeded run S1: 201,416 characters of one false belief, repeated. Neither
limit the loop had could fire. The model call's limit (``AGENT_LLM_TIMEOUT_SECONDS``) is on
silence between chunks, and this reply is never silent. The step limit counts model calls, and the
loop is one call.

The user chose the remedy (2026-12-05, "go ahead with your recommendation"):

1. **Interrupt on repetition.** ``RunawayGuard`` watches the reply's text as it streams. It stops
   the reply when the newest stretch mostly repeats what the reply already said, or when the text
   passes a length no engine step needs. Raising from a LangChain callback ends the stream, and
   both clients then close the connection (measured: the server saw the pipe close).
2. **One retry at the provider's default temperature.** The same request again, sampled, with no
   ``temperature`` sent. It is never the same request at 0, which would loop the same way.
3. **Then stop the run as "needs input".** If the retry runs away too, ``NeedsInput`` ends the
   engine's run. The admin run keeps what was written, and the admin can continue it with a
   follow-up.

Only the content's text is watched: both clients call ``on_llm_new_token`` for it and not for a
tool call's arguments, so a long file written through a tool is never counted. Reasoning text a
provider sends separately is not watched. The loops measured so far were content.

``GuardedChatModel`` wraps the engine's model and is the only caller. The chat loop is unchanged.
"""
from __future__ import annotations

import logging
import os
import re
from typing import Any, Callable, Dict, List, Optional

from langchain_core.callbacks import BaseCallbackHandler

from agent_runtime.llm_timeout import LLMCallTimeout

logger = logging.getLogger(__name__)

#: Off with ``0``; on otherwise.
ENABLED_ENV = "AGENT_ADMIN_RUNAWAY_GUARD"
#: The most content one reply may stream before it is stopped as too long.
MAX_CHARS_ENV = "AGENT_ADMIN_REPLY_MAX_CHARS"
#: About 20,000 tokens, which the runaway in stage 285 passed at about 200 s. An engine step's
#: content is its reasoning: files are written through tool calls, which are not counted.
DEFAULT_MAX_CHARS = 80_000

#: Repetition is judged on word 6-grams once the reply has this many words...
MIN_WORDS = 1_200
#: ...over the newest WINDOW words, every STRIDE words...
WINDOW = 400
STRIDE = 200
#: ...and the reply is stopped when at least this share of the window's 6-grams appeared earlier
#: in the reply.
REPEAT_SHARE = 0.6
SHINGLE = 6
_WORD_RE = re.compile(r"\w+|[^\w\s]")


def enabled() -> bool:
    return (os.getenv(ENABLED_ENV) or "").strip().lower() not in ("0", "off", "false", "no")


def max_chars() -> int:
    try:
        value = int((os.getenv(MAX_CHARS_ENV) or "").strip() or DEFAULT_MAX_CHARS)
    except ValueError:
        return DEFAULT_MAX_CHARS
    return value if value > 0 else DEFAULT_MAX_CHARS


class RunawayReply(Exception):
    """The guard stopped a reply. ``reason`` is ``repeats`` or ``length``."""

    def __init__(self, reason: str, chars: int, excerpt: str, text: str = "") -> None:
        super().__init__(f"the reply was stopped after {chars:,} characters ({reason})")
        self.reason, self.chars, self.excerpt = reason, chars, excerpt
        #: The whole stopped reply, at most ``max_chars()`` plus one chunk, so a stop can be judged
        #: afterwards: a reply that quotes a prompt and then drafts a near copy also scores as
        #: repeating (stage 308).
        self.text = text


class NeedsInput(LLMCallTimeout):
    """The reply ran away twice, the second time at the provider's default temperature. A
    subclass of ``LLMCallTimeout`` so no plugin is asked to retry it (``request_errors.fatal``): a
    third attempt is what the user chose not to make."""

    def __init__(self, first: RunawayReply, second: RunawayReply, model: Optional[str]) -> None:
        super().__init__(
            f"the model's reply ran away twice (at its set temperature: {first}; at the "
            f"provider's default: {second})", model=model)
        self.first, self.second = first, second


class RunawayGuard(BaseCallbackHandler):
    """Watches one reply's streamed text and stops it when it runs away. One guard per request."""

    raise_error = True          # the exception ends the stream instead of being logged

    def __init__(self, *, limit: Optional[int] = None) -> None:
        self.limit = limit or max_chars()
        self.parts: List[str] = []
        self.chars = 0
        self._pending = ""
        self._words: List[str] = []
        self._next_check = MIN_WORDS

    def on_llm_new_token(self, token: str, **kwargs: Any) -> None:
        if not token:
            return
        self.parts.append(token)
        self.chars += len(token)
        if self.chars > self.limit:
            raise RunawayReply("length", self.chars, self.excerpt(), "".join(self.parts))
        self._pending += token
        cut = max(self._pending.rfind(" "), self._pending.rfind("\n"))
        if cut < 0:
            return
        self._words.extend(w.lower() for w in _WORD_RE.findall(self._pending[:cut]))
        self._pending = self._pending[cut:]
        if len(self._words) >= self._next_check:
            self._next_check = len(self._words) + STRIDE
            if repeated_share(self._words) >= REPEAT_SHARE:
                raise RunawayReply("repeats", self.chars, self.excerpt(), "".join(self.parts))

    def excerpt(self, size: int = 600) -> str:
        return "".join(self.parts)[-size:]


def repeated_share(words: List[str], window: int = WINDOW, n: int = SHINGLE) -> float:
    """The share of the newest ``window`` words' n-grams that already appeared before them."""
    if len(words) < window + n:
        return 0.0
    split = len(words) - window
    earlier = {tuple(words[i:i + n]) for i in range(0, split - n + 1)}
    recent = [tuple(words[i:i + n]) for i in range(split, len(words) - n + 1)]
    if not recent:
        return 0.0
    return sum(1 for g in recent if g in earlier) / len(recent)


#: What a ``runaway`` event keeps of the stopped reply: its opening and its end. The event store
#: cuts a string at 6,000 characters, which kept only the opening, while the guard judges the
#: newest words: for 13 of 14 stops on the server the text that tripped it was not in the event
#: (stage 309).
REPLY_HEAD, REPLY_TAIL = 2_000, 3_500


def recorded_reply(text: str) -> str:
    """The stopped reply as an event keeps it: whole when short, else its opening and its end."""
    if len(text) <= REPLY_HEAD + REPLY_TAIL + 100:
        return text
    cut = len(text) - REPLY_HEAD - REPLY_TAIL
    return f"{text[:REPLY_HEAD]}\n[... {cut:,} characters ...]\n{text[-REPLY_TAIL:]}"


def _model_name(llm: Any) -> Optional[str]:
    return getattr(llm, "model_name", None) or getattr(llm, "model", None)


def _at_default_temperature(llm: Any) -> Any:
    """The same model with no temperature sent, so the provider samples at its default."""
    fields = getattr(type(llm), "model_fields", None) or {}
    if "temperature" in fields and getattr(llm, "temperature", None) is not None:
        return llm.model_copy(update={"temperature": None})
    return llm


def _with_guard(config: Any, guard: RunawayGuard) -> Dict[str, Any]:
    config = dict(config or {})
    callbacks = config.get("callbacks")
    if callbacks is None:
        config["callbacks"] = [guard]
    elif isinstance(callbacks, list):
        config["callbacks"] = [*callbacks, guard]
    else:                                   # a callback manager
        manager = callbacks.copy()
        manager.add_handler(guard, inherit=True)
        config["callbacks"] = manager
    return config


class _GuardedBound:
    """``llm.bind_tools(tools)`` with the guard on every request (``invoke``)."""

    def __init__(self, llm: Any, tools: Any, kwargs: Dict[str, Any],
                 on_event: Optional[Callable[..., None]]) -> None:
        self._llm, self._tools, self._kwargs, self._on_event = llm, tools, kwargs, on_event
        self._bound = llm.bind_tools(tools, **kwargs)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._bound, name)

    def _emit(self, name: str, **data: Any) -> None:
        if self._on_event is None:
            return
        try:
            self._on_event(name, **data)
        except Exception:  # noqa: BLE001 - reporting must never cost the run
            logger.debug("runaway guard: the event was not recorded", exc_info=True)

    def invoke(self, messages: Any, config: Any = None, **kwargs: Any) -> Any:
        try:
            return self._bound.invoke(messages, config=_with_guard(config, RunawayGuard()), **kwargs)
        except RunawayReply as first:
            logger.warning("runaway guard: %s; asking once more at the provider's default "
                           "temperature", first)
            self._emit("runaway", reason=first.reason, chars=first.chars, attempt=1,
                       temperature=getattr(self._llm, "temperature", None), excerpt=first.excerpt,
                       reply=recorded_reply(first.text))
            retry = _at_default_temperature(self._llm).bind_tools(self._tools, **self._kwargs)
            try:
                return retry.invoke(messages, config=_with_guard(config, RunawayGuard()), **kwargs)
            except RunawayReply as second:
                logger.warning("runaway guard: %s again at the default temperature; the run "
                               "needs input", second)
                self._emit("runaway", reason=second.reason, chars=second.chars, attempt=2,
                           temperature="provider default", excerpt=second.excerpt,
                           reply=recorded_reply(second.text))
                raise NeedsInput(first, second, _model_name(self._llm)) from second


class GuardedChatModel:
    """The engine's model with the guard on each request. Everything else is the model's own."""

    def __init__(self, llm: Any, *, on_event: Optional[Callable[..., None]] = None) -> None:
        self._llm, self._on_event = llm, on_event

    def __getattr__(self, name: str) -> Any:
        return getattr(self._llm, name)

    def bind_tools(self, tools: Any, **kwargs: Any) -> _GuardedBound:
        return _GuardedBound(self._llm, tools, kwargs, self._on_event)


__all__ = ["DEFAULT_MAX_CHARS", "ENABLED_ENV", "GuardedChatModel", "MAX_CHARS_ENV", "NeedsInput",
           "RunawayGuard", "RunawayReply", "enabled", "max_chars", "repeated_share"]
