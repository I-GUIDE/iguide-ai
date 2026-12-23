"""What a search says when its server did not answer (architecture stage 403).

Every search here gives an empty list when its request fails, because the peers ask several at once and
one that is down must not end the turn. So "nothing matches" and "nothing was asked" looked the same: the
model read ``"count": 0`` and told the user that the platform has no such dataset. A search that fails
now also says so here, and the tool that called it (``listening``) puts it into its result.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from typing import Iterator, List, Optional

_HEARD: ContextVar[Optional[List[str]]] = ContextVar("search_failures", default=None)


@contextmanager
def listening() -> Iterator[List[str]]:
    """The failures of the searches made inside, each once, in words."""
    heard: List[str] = []
    token = _HEARD.set(heard)
    try:
        yield heard
    finally:
        _HEARD.reset(token)


def failed(what: str, exc: Optional[BaseException] = None) -> None:
    """``what`` did not answer. Of the exception only its kind is kept: its text may hold an address."""
    heard = _HEARD.get()
    line = f"{what} ({type(exc).__name__})" if exc is not None else what
    if heard is not None and line not in heard:
        heard.append(line)


SEARCH_SERVER = "the knowledge base's search server did not answer"
GRAPH = "the knowledge graph did not answer"
PLACES = "the service that finds the place in a request"
