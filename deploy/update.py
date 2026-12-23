#!/usr/bin/env python3
"""Update the agent without cutting an answer short (stage 380).

    deploy/update.py                    everything that has changed
    deploy/update.py agent-api          this service alone

1. The images are built, while the agent goes on working.
2. The agent takes no new question (gateway/pause.py). Whoever asks one meanwhile reads on the page that the agent is
   being updated, and the page sends the question again until it has an answer.
3. The turns under way go on to their end. If that takes longer than --wait, nothing is changed.
4. Docker Compose starts what has changed, and this command waits until the agent answers.

Run it on the machine that the agent runs on, after `git pull`. It needs Python 3 and Docker Compose, and reads the same
.env as `docker compose` does in this checkout. If it is cut off, the agent takes questions again after ten minutes, or
at once with `docker compose exec agent-api python -m gateway.pause off`.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Iterable, List, Optional, Sequence

ROOT = Path(__file__).resolve().parents[1]
AGENT = "agent-api"
#: The services that carry turns, and the port on which each of them answers inside its container. The agent comes
#: first: a turn that it has ended is still counted by the gateway, which saves it.
SERVERS = {AGENT: 5002, "gateway": 5080}
_HEALTH = "import sys, urllib.request as u; print(u.urlopen(f'http://localhost:{sys.argv[1]}/health', timeout=10).read().decode())"
LOOK_S = 5              # how often the turns are counted
HOLD_MIN = 10           # how long the agent takes no question without hearing from this command
SILENT = 6              # so many looks in a row without an answer: the server does not answer
STARTS_MIN = 10         # how long the new agent may take to answer


def say(text: str) -> None:
    print(time.strftime("%H:%M:%S"), text, flush=True)


def compose(*args: str) -> bool:
    """Run ``docker compose``, which prints as it goes. Whether that went well."""
    return subprocess.run(["docker", "compose", *args], cwd=ROOT).returncode == 0


def asked(*args: str) -> Optional[str]:
    """What ``docker compose`` prints, or None when it fails or takes longer than a minute."""
    try:
        done = subprocess.run(["docker", "compose", *args], cwd=ROOT, capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired:
        return None
    return done.stdout if done.returncode == 0 else None


def health(service: str) -> Optional[dict]:
    said = asked("exec", "-T", service, "python", "-c", _HEALTH, str(SERVERS[service]))
    return json.loads(said) if said else None


def pause() -> bool:
    return asked("exec", "-T", AGENT, "python", "-m", "gateway.pause", "on", "--minutes", str(HOLD_MIN)) is not None


def turns(servers: Iterable[str]) -> Optional[int]:
    """How many turns are under way or in line, or None when one of the servers does not say. Behind the gateway both
    servers carry the same turn."""
    counts = [(health(name) or {}).get("turns") for name in servers]
    return max(sum(count.values()) for count in counts) if all(counts) else None


def wait_for_turns(servers: Sequence[str], minutes: float) -> Optional[str]:
    """Wait until every turn has ended. Returns why that did not come about, or None."""
    until, left, silent = time.monotonic() + minutes * 60, None, 0
    while True:
        now = turns(servers) if pause() else None
        if now == 0:
            return None
        silent = silent + 1 if now is None else 0
        if silent >= SILENT:
            return ("The agent does not say how many turns it works on. If it hangs, the watchdog restarts it "
                    "(journalctl -u iguide-agent-watchdog).")
        if now is not None and now != left:
            say(f"Waiting for {now} turn{'s' * (now > 1)} to end.")
            left = now
        if time.monotonic() >= until:
            return f"The turns under way did not end within {minutes:g} minutes."
        time.sleep(LOOK_S)


def wait_for_answer(servers: Sequence[str]) -> bool:
    until = time.monotonic() + STARTS_MIN * 60
    while None in map(health, servers):
        if time.monotonic() >= until:
            return False
        time.sleep(1)
    return True


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="deploy/update.py", formatter_class=argparse.RawDescriptionHelpFormatter,
                                     description=__doc__)
    parser.add_argument("services", nargs="*", metavar="SERVICE", help="only these services")
    parser.add_argument("--wait", type=float, default=35, metavar="MINUTES",
                        help="how long the turns under way may take (default: %(default)s)")
    parser.add_argument("--no-build", action="store_true", help="start the images that are there")
    parser.add_argument("--now", action="store_true", help="do not wait: this ends the turns under way")
    args = parser.parse_args(argv)

    runs, known = asked("ps", "--services", "--status", "running"), asked("config", "--services")
    if runs is None or known is None:
        say("Docker Compose does not say what runs here (docker compose ps). Nothing was changed.")
        return 1
    up: List[str] = [name for name in SERVERS if name in runs.split()]
    if not {*up} <= {*known.split()}:
        say("The gateway runs here, but Docker Compose does not know it in this checkout, and would start an agent that does "
            "not use it. Name the gateway's files and profile in .env (docs/DEPLOYMENT.md, 5). Nothing was changed.")
        return 1
    then = [name for name in SERVERS if name in {*up, *(args.services or known.split())}]
    if not args.no_build:
        say("Building the images. The agent goes on working.")
        if not compose("build", *args.services):
            say("The images could not be built. Nothing was changed.")
            return 1
    began, paused = time.monotonic(), False
    try:
        if AGENT in up and not args.now:
            paused = pause()
            if not paused:
                say("The agent that runs now cannot be paused: it is from before this command, or it does not answer. Nothing "
                    "was changed. Find a quiet moment, and then use --now, which ends the turns under way.")
                return 1
            say("The agent takes no new question now.")
            why = wait_for_turns(up, args.wait)
            if why:
                say(f"{why} Nothing was changed, and the agent takes questions again.")
                return 1
        say("Starting what has changed.")
        if not compose("up", "-d", *(["--no-deps", *args.services] if args.services else [])):
            say("Docker Compose could not start it. See above.")
            return 1
        if not wait_for_answer(then):
            say(f"The agent does not answer after {STARTS_MIN} minutes. See journalctl CONTAINER_NAME={AGENT}")
            return 1
        say(f"The agent answers. New questions had to wait for {time.monotonic() - began:.0f} seconds.")
        return 0
    except KeyboardInterrupt:
        say("Stopped.")
        return 130
    finally:
        if paused:          # a server that has started since is not paused; one that was left as it is, is
            asked("exec", "-T", AGENT, "python", "-m", "gateway.pause", "off")


if __name__ == "__main__":
    sys.exit(main())
