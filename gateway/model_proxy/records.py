"""The record of every call the model proxy carried: who, which turn, which model, what it cost.

One JSON line per call, in one file per day (the credit limit's day, ``usage_limit.today``) under
``<file store>/model_calls/``. The user is stored as the same digest the credit ledger keys by
(``usage_limit.owner_key``), never the id itself, so the two can be joined and neither holds the
id. Refused calls are recorded too, with the refusal's code.

This is what G3's answer checks will read for "which model answered", in place of the agent's own
account of itself. Read it with :func:`read_calls` or the proxy's ``GET /v1/calls``.
Kept ``KEEP_DAYS`` days, like the ledger.
"""
from __future__ import annotations

import json
import logging
import os
import threading
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Mapping, Optional

logger = logging.getLogger(__name__)

KEEP_DAYS = 31
_lock = threading.Lock()
_pruned_on: Optional[date] = None


def _dir() -> Path:
    from agent_runtime.file_store import storage_root

    return Path(storage_root()) / "model_calls"


def _path(day: date) -> Path:
    return _dir() / f"{day.isoformat()}.jsonl"


def user_key(owner: Optional[str]) -> Optional[str]:
    if not owner:
        return None
    from agent_runtime.usage_limit import owner_key

    return owner_key(owner)


def append(row: Mapping[str, Any]) -> None:
    """Write one call's record. Never raises: a record that cannot be written is logged."""
    global _pruned_on
    from agent_runtime.usage_limit import today

    day = today()
    line = json.dumps({"at": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                       **row}, default=str, separators=(",", ":")) + "\n"
    try:
        with _lock:
            path = _path(day)
            path.parent.mkdir(parents=True, exist_ok=True)
            # One write of one line, appended: lines from two processes do not interleave.
            fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o640)
            try:
                os.write(fd, line.encode("utf-8"))
            finally:
                os.close(fd)
            if _pruned_on != day:
                _pruned_on = day
                _prune(day)
    except Exception:  # noqa: BLE001 - a missing record must never fail the call it records
        logger.warning("model call record not written", exc_info=True)


def _prune(day: date) -> None:
    cutoff = day - timedelta(days=KEEP_DAYS)
    for f in _dir().glob("*.jsonl"):
        try:
            if date.fromisoformat(f.stem) < cutoff:
                f.unlink()
        except (ValueError, OSError):
            continue


def _rows(day: date) -> Iterator[Dict[str, Any]]:
    try:
        with open(_path(day), encoding="utf-8") as fh:
            for line in fh:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict):
                    yield row
    except FileNotFoundError:
        return


def read_calls(*, turn: Optional[str] = None, user: Optional[str] = None,
               day: Optional[date] = None, days: int = 1, limit: int = 1000) -> List[Dict[str, Any]]:
    """Recorded calls, oldest first: of one turn, one user (by id; matched by digest), or all, on
    ``day`` (default today) and the ``days - 1`` days before it."""
    from agent_runtime.usage_limit import today

    want_user = user_key(user) if user else None
    first = day or today()
    out: List[Dict[str, Any]] = []
    for i in reversed(range(max(1, days))):
        for row in _rows(first - timedelta(days=i)):
            if turn and row.get("turn") != turn:
                continue
            if want_user and row.get("user") != want_user:
                continue
            out.append(row)
    return out[-max(1, limit):]
