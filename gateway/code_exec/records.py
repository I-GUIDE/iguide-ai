"""Which code runs each turn started, as the code execution service launched them (gateway G3c).

The service appends one line per run it starts to ``<AGENT_CODE_RUNS_DIR>/<turn>.jsonl``. The
gateway's front reads it when it judges an answer that says code ran (``gateway/checks.py``). The
record is the service's own: a line exists only because the service started a container, which
nothing inside the agent can do for it. The turn id is the agent's word, so a run can be filed
under the wrong turn, but a run that never happened cannot be filed at all.

Only runs are recorded, not the install phase: installing a package is not running the code.
Files older than ``KEEP_S`` are pruned.
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

KEEP_S = 6 * 3600
_TURN_ID = re.compile(r"[A-Za-z0-9-]{8,64}")
_last_prune = 0.0


DIR_ENV = "AGENT_CODE_RUNS_DIR"


def _dir() -> Path:
    """``AGENT_CODE_RUNS_DIR``, else ``<file store>/code_runs``. In compose it is its own small
    volume: the service holds the Docker socket and mounts nothing of the file store, and the
    front mounts this one read-only."""
    named = (os.getenv(DIR_ENV) or "").strip()
    if named:
        return Path(named)
    from agent_runtime.file_store import storage_root

    return Path(storage_root()) / "code_runs"


def note(turn_id: Optional[str], run_id: str) -> bool:
    """Record that the service started ``run_id`` for ``turn_id``. Never raises: a record that
    cannot be written must not stop the run."""
    global _last_prune
    if not isinstance(turn_id, str) or not _TURN_ID.fullmatch(turn_id):
        return False
    try:
        folder = _dir()
        folder.mkdir(parents=True, exist_ok=True)
        with open(folder / f"{turn_id}.jsonl", "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"run": run_id, "at": time.time()}) + "\n")
        now = time.time()
        if now - _last_prune > 600:
            _last_prune = now
            for path in folder.glob("*.jsonl"):
                if now - path.stat().st_mtime > KEEP_S:
                    path.unlink(missing_ok=True)
        return True
    except OSError as exc:
        logger.warning("code run record for turn %s not written: %s", turn_id, exc)
        return False


def runs(turn_id: Optional[str]) -> Optional[List[Dict[str, Any]]]:
    """The runs recorded for a turn: ``[]`` when there are none, None when the record cannot be
    read (so a caller can tell "no run" from "cannot say")."""
    if not isinstance(turn_id, str) or not _TURN_ID.fullmatch(turn_id):
        return None
    path = _dir() / f"{turn_id}.jsonl"
    try:
        if not path.exists():
            return [] if _dir().exists() or _dir().parent.exists() else None
        out = []
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
        return out
    except OSError:
        return None


__all__ = ["note", "runs", "KEEP_S"]
