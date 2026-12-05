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

``--sample-every S`` samples each pool agent's memory (``docker stats``) and the host's MemAvailable
every S seconds while the turns run, and reports the peaks and how many agents of the peak size the
host could hold (stage 288). Run it on the host with ``--users 10`` or more for users per host
under load.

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


AGENT_PREFIX = "iguide-agent-"
_UNITS = {"B": 1 / 1048576, "KiB": 1 / 1024, "kB": 1 / 1024, "MiB": 1.0, "MB": 1.0, "GiB": 1024.0,
          "GB": 1024.0}


def _docker_stats() -> str:
    from agent_runtime import fork_safe

    return fork_safe.run(["docker", "stats", "--no-stream", "--format", "{{json .}}"],
                         capture_output=True, text=True, timeout=30).stdout


def _meminfo() -> str:
    with open("/proc/meminfo", encoding="ascii") as fh:
        return fh.read()


def _mib(usage: str) -> Optional[float]:
    import re

    m = re.match(r"\s*([\d.]+)\s*([A-Za-z]+)", usage or "")
    if not m or m.group(2) not in _UNITS:
        return None
    return round(float(m.group(1)) * _UNITS[m.group(2)], 1)


def sample(*, docker: Callable[[], str] = _docker_stats, meminfo: Callable[[], str] = _meminfo,
           clock=time.monotonic) -> Dict[str, Any]:
    """One reading (stage 288): each pool agent's memory from ``docker stats`` and the host's
    MemAvailable. A failure is recorded in the sample, never raised: the turns are the run."""
    out: Dict[str, Any] = {"t": clock(), "agents": {}}
    try:
        for line in docker().splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            name = str(row.get("Name") or "")
            mib = _mib(str(row.get("MemUsage") or ""))
            if name.startswith(AGENT_PREFIX) and mib is not None:
                out["agents"][name] = mib
    except Exception as exc:  # noqa: BLE001
        out["error"] = type(exc).__name__
    try:
        for line in meminfo().splitlines():
            if line.startswith("MemAvailable:"):
                out["available_mib"] = int(line.split()[1]) // 1024
    except Exception:  # noqa: BLE001
        pass
    return out


def summarise(samples: List[Dict[str, Any]]) -> Dict[str, Any]:
    """The peaks over a run, and how many agents of the peak size the host could hold at 80% of
    what it had for them: per sample, its free memory plus what the agents held then; the least."""
    if not samples:
        return {"samples": 0}
    peak_agent = max((m for s in samples for m in s["agents"].values()), default=0.0)
    totals = [round(sum(s["agents"].values()), 1) for s in samples]
    out: Dict[str, Any] = {"samples": len(samples),
                           "peak_agents": max(len(s["agents"]) for s in samples),
                           "peak_agent_mib": peak_agent, "peak_total_mib": max(totals)}
    avail = [s["available_mib"] for s in samples if "available_mib" in s]
    if avail:
        out["min_available_mib"] = min(avail)
        room = min(s["available_mib"] + t for s, t in zip(samples, totals) if "available_mib" in s)
        if peak_agent:
            out["agents_per_host_at_80pct"] = int(room * 0.8 // peak_agent)
    return out


class Sampler:
    """``sample()`` every ``every_s`` seconds on a thread, from start to stop."""

    def __init__(self, every_s: float, take: Callable[[], Dict[str, Any]] = sample):
        self.every_s, self.take, self.samples = every_s, take, []
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def _loop(self) -> None:
        while not self._stop.is_set():
            self.samples.append(self.take())
            self._stop.wait(self.every_s)

    def __enter__(self) -> "Sampler":
        self._thread.start()
        return self

    def __exit__(self, *exc: Any) -> None:
        self._stop.set()
        self._thread.join(60)
        self.samples.append(self.take())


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
    parser.add_argument("--sample-every", type=float, default=0,
                        help="seconds between memory samples of the pool's agents (docker stats and the "
                             "host's MemAvailable); 0 takes none. Needs the docker CLI on this host.")
    args = parser.parse_args(argv)
    secret = os.getenv("JWT_ACCESS_TOKEN_SECRET") or ""
    if not secret:
        print("JWT_ACCESS_TOKEN_SECRET is required (a scratch deployment's throwaway secret)", file=sys.stderr)
        return 2
    from agent_runtime.identity import cookie_name

    front = args.front.rstrip("/")
    waited = wait_ready(front)
    if args.sample_every > 0:
        with Sampler(args.sample_every) as sampler:
            report = {"wait_for_warm": waited, **run(front, max(1, args.users), secret, cookie_name())}
        report["memory"] = {**summarise(sampler.samples), "every_s": args.sample_every,
                            "series": sampler.samples}
    else:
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
