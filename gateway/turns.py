"""Which signed-in user each turn belongs to, as the gateway decided it (gateway G3a).

The gateway's front relays every streamed turn, and the first event of a turn names its id. The
front records ``turn id -> user`` here at that moment, before the turn makes its first model call.
The model proxy (G1) then charges and records each call by THIS record rather than the
``X-Iguide-User`` header the agent sends. A turn the gateway relayed is therefore attributed by the
gateway's own sign-in, which nothing inside the agent can change.

One small file per turn under ``<file store>/gateway_turns/``: the front and the proxy are separate
processes in compose and share that volume. Records older than ``KEEP_S`` are pruned.
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

KEEP_S = 6 * 3600
_TURN_ID = re.compile(r"[A-Za-z0-9-]{8,64}")
_last_prune = 0.0


def _dir() -> Path:
    from agent_runtime.file_store import storage_root

    return Path(storage_root()) / "gateway_turns"


def register(turn_id: str, user: Any) -> bool:
    """Record whose turn this is. ``user`` is an ``identity.User`` or None (no signed-in user:
    recorded too, so the proxy knows the gateway relayed it and treats it as anonymous)."""
    global _last_prune
    if not isinstance(turn_id, str) or not _TURN_ID.fullmatch(turn_id):
        return False
    row: Dict[str, Any] = {"at": time.time(),
                           "user": getattr(user, "id", None) if user is not None else None}
    try:
        d = _dir()
        d.mkdir(parents=True, exist_ok=True)
        tmp = d / f".{turn_id}.{os.getpid()}.tmp"
        tmp.write_text(json.dumps(row))
        tmp.replace(d / f"{turn_id}.json")
        if time.time() - _last_prune > 600:
            _last_prune = time.time()
            _prune(d)
        return True
    except OSError:
        logger.warning("turn %s not registered", turn_id, exc_info=True)
        return False


def lookup(turn_id: Optional[str]) -> Optional[Dict[str, Any]]:
    """``{"user": id-or-None}`` when the gateway relayed this turn, else None."""
    if not turn_id or not _TURN_ID.fullmatch(str(turn_id)):
        return None
    try:
        row = json.loads((_dir() / f"{turn_id}.json").read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(row, dict) or time.time() - float(row.get("at") or 0) > KEEP_S:
        return None
    return {"user": row.get("user")}


def _prune(d: Path) -> None:
    cutoff = time.time() - KEEP_S
    for f in d.glob("*.json"):
        try:
            if f.stat().st_mtime < cutoff:
                f.unlink()
        except OSError:
            continue
