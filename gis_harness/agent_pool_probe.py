"""Measure the gateway's agent pool live: a user's first turn, their next, and a burst (stage 279).

Stage 277 built an agent per signed-in user behind ``AGENT_GATEWAY_AGENT_PER_USER``, measured only
against fakes. This driver talks to a running front with the pool on, as several users, and records
for each turn the time to the first byte of the stream and to its end, and the pool's counts from
the front's ``/health`` after it:

1. **sequential**: each of ``--users`` users sends one turn, then each sends a second. A first turn
   claims a warm agent or starts one (stage 276: a cold start is about 10 s); a second turn reuses
   it.
2. **burst**: the same users send one turn each at once.

Before the first turn it waits for the pool's warm agents to answer (``warm_ready``, stage 287) and
records how long in ``wait_for_warm``, so a boot the front started does not land in user 1's first
byte. ``--out``'s directory is created.

It mints each user's sign-in cookie with ``JWT_ACCESS_TOKEN_SECRET``, so it is for a scratch
deployment whose secret is a throwaway one, never the platform's. The users are
``probe-user-<n>``, and the question needs no tool.

    JWT_ACCESS_TOKEN_SECRET=<scratch secret> python -m gis_harness.agent_pool_probe \\
        --front http://127.0.0.1:5080 --users 3 --out runs/agent_pool_probe.json
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from typing import Any, Callable, Dict, List, Optional

QUESTION = "In one sentence, what is a census tract?"


def mint(user: str, secret: str, *, role: int = 4, ttl_s: int = 3600) -> str:
    import jwt

    return jwt.encode({"id": user, "role": role, "exp": int(time.time()) + ttl_s}, secret, algorithm="HS256")


def one_turn(front: str, cookie_name: str, token: str, *, timeout_s: float = 300,
             post: Optional[Callable[..., Any]] = None, clock=time.monotonic) -> Dict[str, Any]:
    """POST one turn; the time to the first byte and to the end, the status, and the answer's start."""
    import requests

    send = post or requests.post
    start = clock()
    first = None
    body = b""
    try:
        resp = send(f"{front}/agent/chat/stream", json={"userQuery": QUESTION, "agentLoop": "single"},
                    cookies={cookie_name: token}, stream=True, timeout=(10, timeout_s))
        for chunk in resp.iter_content(chunk_size=None):
            if chunk and first is None:
                first = clock() - start
            body += chunk or b""
        status = resp.status_code
    except Exception as exc:  # noqa: BLE001 - the failure is the measurement
        return {"error": f"{type(exc).__name__}", "total_s": round(clock() - start, 2)}
    text = body.decode("utf-8", "replace")
    out = {"status": status, "first_byte_s": round(first, 2) if first is not None else None,
           "total_s": round(clock() - start, 2), "answered": '"answer"' in text or "event: answer" in text}
    if status != 200:
        out["body"] = text[:200]
    return out


def pool_stats(front: str, get: Optional[Callable[..., Any]] = None) -> Dict[str, Any]:
    import requests

    try:
        return ((get or requests.get)(f"{front}/health", timeout=10).json() or {}).get("agent_pool") or {}
    except Exception as exc:  # noqa: BLE001
        return {"error": type(exc).__name__}


def wait_ready(front: str, *, stats=pool_stats, clock=time.monotonic, sleep=time.sleep,
               timeout_s: float = 120) -> Dict[str, Any]:
    """Wait until the pool's warm agents all answer /health, so the first turn does not measure a
    boot the front started before the probe (stage 287). ``ready`` is None for a front that does
    not report ``warm_ready`` (older than 287): nothing to wait on."""
    began = clock()
    while True:
        s = stats(front)
        if "warm_ready" not in s:
            return {"waited_s": 0.0, "ready": None}
        if s.get("warm_ready", 0) >= s.get("warm", 0):
            return {"waited_s": round(clock() - began, 2), "ready": True}
        if clock() - began >= timeout_s:
            return {"waited_s": round(clock() - began, 2), "ready": False}
        sleep(1.0)


def run(front: str, users: int, secret: str, cookie_name: str, *, turn=one_turn, stats=pool_stats) -> Dict[str, Any]:
    tokens = {f"probe-user-{n}": mint(f"probe-user-{n}", secret) for n in range(1, users + 1)}
    report: Dict[str, Any] = {"front": front, "users": users, "before": stats(front), "sequential": [], "burst": []}
    for round_no in (1, 2):
        for user, token in tokens.items():
            row = {"user": user, "turn": round_no, **turn(front, cookie_name, token)}
            row["pool"] = stats(front)
            report["sequential"].append(row)
    results: List[Dict[str, Any]] = []
    lock = threading.Lock()

    def burst_one(user: str, token: str) -> None:
        row = {"user": user, **turn(front, cookie_name, token)}
        with lock:
            results.append(row)

    threads = [threading.Thread(target=burst_one, args=item) for item in tokens.items()]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    report["burst"] = sorted(results, key=lambda r: r["user"])
    report["after"] = stats(front)
    return report


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m gis_harness.agent_pool_probe", description=__doc__.split("\n")[0])
    parser.add_argument("--front", default="http://127.0.0.1:5080")
    parser.add_argument("--users", type=int, default=3)
    parser.add_argument("--out")
    args = parser.parse_args(argv)
    secret = os.getenv("JWT_ACCESS_TOKEN_SECRET") or ""
    if not secret:
        print("JWT_ACCESS_TOKEN_SECRET is required (a scratch deployment's throwaway secret)", file=sys.stderr)
        return 2
    from agent_runtime.identity import cookie_name

    front = args.front.rstrip("/")
    waited = wait_ready(front)
    report = {"wait_for_warm": waited, **run(front, max(1, args.users), secret, cookie_name())}
    text = json.dumps(report, indent=1)
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(text)
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
