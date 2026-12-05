"""The record of every public fetch the fetch proxy made: who, which turn, what URL, what came back.

One JSON line per fetch, in one file per day under ``<file store>/public_fetches/``, beside the
model proxy's ``model_calls/`` and in the same shape: the user is the credit ledger's digest
(``usage_limit.owner_key``), never the id. A refused fetch is recorded too, with the reason. Kept
``KEEP_DAYS`` days. Read it with :func:`read_fetches` or the proxy's ``GET /v1/fetches``.
"""
from __future__ import annotations

import json
import logging
import os
import threading
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

from gateway.model_proxy.records import user_key

logger = logging.getLogger(__name__)

KEEP_DAYS = 31
_lock = threading.Lock()


def _dir() -> Path:
    from agent_runtime.file_store import storage_root

    return Path(storage_root()) / "public_fetches"


def append(row: Mapping[str, Any]) -> None:
    """Write one fetch's record. Never raises: a record that cannot be written is logged."""
    from agent_runtime.usage_limit import today

    day = today()
    line = json.dumps({"at": datetime.now(timezone.utc).isoformat(timespec="milliseconds"), **row},
                      default=str, separators=(",", ":")) + "\n"
    try:
        with _lock:
            d = _dir()
            d.mkdir(parents=True, exist_ok=True)
            fd = os.open(d / f"{day.isoformat()}.jsonl", os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o640)
            try:
                os.write(fd, line.encode("utf-8"))
            finally:
                os.close(fd)
            cutoff = day - timedelta(days=KEEP_DAYS)
            for f in d.glob("*.jsonl"):
                try:
                    if date.fromisoformat(f.stem) < cutoff:
                        f.unlink()
                except (ValueError, OSError):
                    continue
    except Exception:  # noqa: BLE001 - a missing record must never fail the fetch it records
        logger.warning("public fetch record not written", exc_info=True)


def read_fetches(*, turn: Optional[str] = None, user: Optional[str] = None,
                 days: int = 1, limit: int = 1000) -> List[Dict[str, Any]]:
    """Recorded fetches, oldest first: of one turn, one user (by id; matched by digest), or all,
    today and the ``days - 1`` days before."""
    from agent_runtime.usage_limit import today

    want = user_key(user) if user else None
    out: List[Dict[str, Any]] = []
    for i in reversed(range(max(1, days))):
        try:
            with open(_dir() / f"{(today() - timedelta(days=i)).isoformat()}.jsonl", encoding="utf-8") as fh:
                for line in fh:
                    try:
                        row = json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(row, dict) or (turn and row.get("turn") != turn) \
                            or (want and row.get("user") != want):
                        continue
                    out.append(row)
        except FileNotFoundError:
            continue
    return out[-max(1, limit):]
