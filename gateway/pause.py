"""Before an update, the agent finishes the turns it has begun and takes no new one (stage 380).

A restart ends every turn under way. So whoever updates the agent (``deploy/update.py``) pauses it first, waits until
those turns have ended, and only then starts the new one. A question that comes meanwhile is answered with 503 and the
code ``being_updated``, before anything is done for it. So the page can keep it, and send the same request again until
there is an agent to answer it.

    python -m gateway.pause on [--minutes 60]
    python -m gateway.pause off

Both servers that carry turns, the agent and the gateway's front, count them in ``/health`` for that: a turn from its
request to its last word, which comes after its answer is saved.

A pause is a small file in the file store, which says when it began and when it ends at the latest. It holds the
servers that ran when it began, and none that starts after that. So the update itself always answers, whatever became
of the command that asked for the pause.
"""
from __future__ import annotations

import argparse
import json
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Optional, Sequence, Tuple

FILE = "pause.json"
SAID = {"error": "The agent is being updated. Ask again in a few minutes.", "code": "being_updated", "retryable": True}
AGAIN_S = 15

# When this server started: a pause that began before that is not for it.
_STARTED = time.time()
_COUNT, _open = threading.Lock(), 0


def _path() -> Path:
    from agent_runtime.file_store import storage_root

    return Path(storage_root()) / FILE


def begin(minutes: float) -> float:
    """Pause the servers that run now, for ``minutes`` at most. Returns when that is over."""
    now = time.time()
    path = _path()
    new = path.with_suffix(".new")
    new.write_text(json.dumps({"began": now, "ends": now + minutes * 60}), encoding="utf-8")
    new.replace(path)
    return now + minutes * 60


def end() -> None:
    _path().unlink(missing_ok=True)


def on() -> bool:
    """Whether this server is paused. A file that cannot be read pauses nothing."""
    try:
        said = json.loads(_path().read_text(encoding="utf-8"))
        return _STARTED < float(said["began"]) and time.time() < float(said["ends"])
    except (OSError, ValueError, TypeError, KeyError):
        return False


def refusal() -> Optional[Tuple[Any, int, dict]]:
    """The answer to a question that comes while this server is paused, or None."""
    from flask import jsonify

    return (jsonify(SAID), 503, {"Retry-After": str(AGAIN_S)}) if on() else None


@contextmanager
def answering() -> Iterator[None]:
    """For as long as this lasts, a user waits for this server."""
    global _open
    with _COUNT:
        _open += 1
    try:
        yield
    finally:
        with _COUNT:
            _open -= 1


def under_way() -> int:
    """How many users a restart would leave without what they wait for."""
    return _open


def main(argv: Optional[Sequence[str]] = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m gateway.pause", description=__doc__.split("\n", 1)[0])
    parser.add_argument("what", choices=("on", "off"))
    parser.add_argument("--minutes", type=float, default=60, help="how long at most (default: %(default)s)")
    args = parser.parse_args(argv)
    if args.what == "off":
        end()
        print("The agent takes questions again.")
        return
    ends = begin(args.minutes)
    print(f"The agent takes no new question, until {time.strftime('%H:%M', time.gmtime(ends))} UTC at the latest.")


__all__ = ["AGAIN_S", "FILE", "SAID", "answering", "begin", "end", "main", "on", "refusal", "under_way"]

if __name__ == "__main__":
    main()
