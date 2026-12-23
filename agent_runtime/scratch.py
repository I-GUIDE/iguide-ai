"""Folders for a tool's temporary files, removed when its call has ended (stage 393).

A tool writes its result into such a folder, and the file store takes a copy. Nothing removed the folders, so a
server kept two copies of every result until its next restart, and longer without a container.
"""
from __future__ import annotations

import shutil
import tempfile
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Iterator, List, Optional

_MADE: ContextVar[Optional[List[str]]] = ContextVar("agent_scratch_folders", default=None)


def folder(prefix: str) -> str:
    """A new folder, for as long as the tool call lasts. Outside a call it stays."""
    path = tempfile.mkdtemp(prefix=prefix)
    made = _MADE.get()
    if made is not None:
        made.append(path)
    return path


@contextmanager
def cleared() -> Iterator[None]:
    """Remove the folders made meanwhile, whatever became of the call that made them."""
    made: List[str] = []
    token = _MADE.set(made)
    try:
        yield
    finally:
        _MADE.reset(token)
        for path in made:
            shutil.rmtree(path, ignore_errors=True)


__all__ = ["cleared", "folder"]
