"""Many people asking at once: does a server stay up, and how long does each of them wait?

    python -m gis_harness.load_test --base-url https://staging.example.org --at-once 8 --turns 40

Each of ``--at-once`` people asks, reads the answer to its end and asks the next question in a new conversation,
until ``--turns`` questions were asked. They do it as the page does, over ``POST /agent/chat/stream`` with a
``turnKey``. A share of them (``--leave``) closes the page in the middle of a turn and comes back
later. The answer has to be there. Meanwhile ``/health`` is asked every second.

The run ends with exit code 1 unless every question got an answer within ``--deadline`` seconds, the server gave no
5xx, and ``/health`` answered within ``--health-s`` each time. ``summary.md`` in ``--out`` says how long people
waited, for a place and for the answer, and what the turns cost.

**It spends real model credits,** those of whoever pays for the server's key. Start with ``--turns 4``. Never point it at
the deployment that people use: their questions would wait behind these.

Who asks: where people sign in, put one platform token on each line of a file and name it in
``LOAD_TEST_TOKENS_FILE``. A profile lets one person have only so many turns at once, so 8 at once need several accounts,
or most of the run measures that rule. A token is good for an hour. Where there is an API key instead, it is read from
``AGENT_CHAT_API_KEY``. Neither is printed or written to the results.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Optional, Sequence, Tuple

import requests

TOKENS_FILE = "LOAD_TEST_TOKENS_FILE"

# One of each kind of work: a search, a boundary on the map, code in the sandbox, a second search, a kernel.
QUESTIONS = (
    "Which I-GUIDE datasets are about dams in the United States? Name up to three.",
    "Show Champaign County, Illinois on the map and give its area in square kilometres.",
    "Use Python to draw 500 random points in a square of 10 km with seed 7, and report their mean nearest-neighbour "
    "distance in metres.",
    "Which I-GUIDE notebooks are about flood mapping, and what does the best match do?",
    "Make a notebook with one cell that prints the sum of the first 1000 squares, and run it.",
)

QUIET_S = 60.0          # the server sends a comment every 15 s, so a connection this quiet is broken
AWAY_S = 5.0            # how long somebody who closed the page stays away
_END = ": end"


class Refused(Exception):
    """The server took the question on not at all, and said why."""


def _blocks(resp: requests.Response) -> Iterator[Tuple[Optional[int], str, Dict[str, Any]]]:
    """``(number, event, data)`` for each block. A comment comes as its text, without number and data."""
    lines: List[str] = []
    for raw in resp.iter_lines(chunk_size=1):
        line = raw.decode("utf-8", "replace")
        if line:
            lines.append(line)
            continue
        number, name, data = None, "", []
        for part in lines:
            if part.startswith(":"):
                name = part
            elif part.startswith("id:"):
                number = int(part[3:])
            elif part.startswith("event:"):
                name = part[6:].strip()
            elif part.startswith("data:"):
                data.append(part[5:].strip())
        lines = []
        try:
            yield number, name, json.loads("\n".join(data) or "{}")
        except ValueError:
            yield number, name, {}


def _why(resp: requests.Response) -> str:
    try:
        said = resp.json()
        return str(said.get("code") or said.get("error") or "")[:200]
    except (ValueError, AttributeError):
        return "an answer that is not the agent's"


def ask(base: str, question: str, headers: Dict[str, str], *, leaves: bool, deadline_s: float,
        away_s: float = AWAY_S) -> Dict[str, Any]:
    """One turn, read to its end over as many connections as it takes."""
    key = uuid.uuid4().hex
    turn: Dict[str, Any] = {"question": question, "left": False, "status": [], "answer": None, "error": None,
                            "waits": None, "waited_s": 0.0, "first_step_s": None, "coins": 0.0, "usd": 0.0, "tools": 0, "breaks": 0}
    body = {"userQuery": question, "threadId": f"load-{key[:16]}", "turnKey": key, "agentDev": True}
    began, last, ended = time.monotonic(), 0, False

    def seconds() -> float:
        return round(time.monotonic() - began, 1)

    try:
        while not ended:
            if seconds() > deadline_s:
                turn["error"] = f"no answer after {deadline_s:.0f} s"
                break
            try:
                if not turn["status"]:
                    resp = requests.post(f"{base}/agent/chat/stream", json=body, headers=headers, stream=True,
                                         timeout=(15, QUIET_S))
                else:
                    resp = requests.get(f"{base}/agent/chat/turns/{key}/events", params={"after": last},
                                        headers=headers, stream=True, timeout=(15, QUIET_S))
                with resp:
                    turn["status"].append(resp.status_code)
                    if resp.status_code >= 400:
                        raise Refused(f"HTTP {resp.status_code}: {_why(resp)}")
                    for number, name, data in _blocks(resp):
                        if name == _END:
                            ended = True
                            break
                        last = number or last
                        _note(turn, name, data, seconds())
                        if seconds() > deadline_s:
                            break
                        if leaves and not turn["left"] and turn["first_step_s"] is not None:
                            turn["left"] = True
                            break
            except requests.RequestException as exc:
                turn["breaks"] += 1
                if not turn["status"]:
                    # Nobody knows whether the question arrived. Asked again with its key, it is still one turn.
                    turn["status_unknown"] = type(exc).__name__
                    if turn["breaks"] >= 5:
                        raise Refused(f"no connection: {type(exc).__name__}") from None
            if not ended:
                time.sleep(away_s if turn["left"] and turn["breaks"] == 0 else 1.0)
    except Refused as exc:
        turn["error"] = str(exc)
    if ended and not turn["answer"] and not turn["error"]:
        turn["error"] = "the turn ended without an answer"
    turn["seconds"] = seconds()
    return turn


def _note(turn: Dict[str, Any], name: str, data: Dict[str, Any], now: float) -> None:
    if name == "status" and data.get("message") and turn["first_step_s"] is None:
        turn["waits"] = data["message"]
    elif name == "node":
        if turn["first_step_s"] is None:
            turn["first_step_s"], turn["waited_s"] = now, now if turn["waits"] else 0.0
        step = data.get("detail") if isinstance(data.get("detail"), dict) else {}
        if step.get("status") == "error":   # the answer then only says what failed
            turn["error"] = f"a step failed: {step.get('message')}"[:200]
    if data.get("type") == "tool_call":
        turn["tools"] += 1
    if name == "result":
        turn["answer"] = data.get("answer")
        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        turn["coins"], turn["usd"] = float(usage.get("cost_coins") or 0), float(usage.get("cost_usd") or 0)
    elif name == "error":
        turn["error"] = str(data.get("code") or data.get("error"))[:200]


class Health:
    """Asks ``/health`` every second, on a thread of its own, for as long as the run takes."""

    def __init__(self, base: str, every_s: float = 1.0) -> None:
        self.base, self.every_s, self.asked = base, every_s, []  # type: ignore[var-annotated]
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="health", daemon=True)

    def _run(self) -> None:
        while not self._stop.is_set():
            began = time.monotonic()
            try:
                status = requests.get(f"{self.base}/health", timeout=30).status_code
            except requests.RequestException as exc:
                status = type(exc).__name__
            self.asked.append({"status": status, "seconds": round(time.monotonic() - began, 3)})
            self._stop.wait(self.every_s)

    def __enter__(self) -> "Health":
        self._thread.start()
        return self

    def __exit__(self, *exc: Any) -> None:
        self._stop.set()
        self._thread.join(35)


def _at(values: Sequence[float], share: float) -> float:
    """The value that ``share`` of them do not pass."""
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(share * len(ordered)))] if ordered else 0.0


def faults(turns: Sequence[Dict[str, Any]], health: Sequence[Dict[str, Any]], *, health_s: float) -> List[str]:
    """What keeps this run from passing, in words. Empty when it passed."""
    out = []
    bad = [t for t in turns if t["error"] or not t["answer"]]
    if bad:
        reasons: Dict[str, int] = {}
        for t in bad:
            why = t["error"] or "no answer"
            reasons[why] = reasons.get(why, 0) + 1
        out.append(f"{len(bad)} of {len(turns)} questions got no answer: "
                   + "; ".join(f"{n} × {why}" for why, n in sorted(reasons.items(), key=lambda kv: -kv[1])))
    broken = sum(isinstance(s, int) and s >= 500 for t in turns for s in t["status"])
    if broken:
        out.append(f"the server answered {broken} requests of turns with a 5xx")
    down = [h for h in health if h["status"] != 200]
    if down:
        out.append(f"/health failed {len(down)} of {len(health)} times")
    slow = [h for h in health if h["seconds"] > health_s]
    if slow:
        out.append(f"/health took longer than {health_s:g} s {len(slow)} of {len(health)} times, at most "
                   f"{max(h['seconds'] for h in slow):.1f} s")
    if not turns or not health:
        out.append("nothing was measured")
    return out


def summary(turns: Sequence[Dict[str, Any]], health: Sequence[Dict[str, Any]], *, at_once: int, people: int,
            seconds: float, found: Sequence[str]) -> str:
    done = [t for t in turns if t["answer"] and not t["error"]]
    left = [t for t in turns if t["left"]]
    took, waited = [t["seconds"] for t in done], [t["waited_s"] for t in turns if t["waits"]]
    coins, usd = sum(t["coins"] for t in turns), sum(t["usd"] for t in turns)
    asked = [h["seconds"] for h in health]
    lines = [
        "# Load test", "",
        "**Passed.**" if not found else "**Did not pass:**", *[f"- {f}" for f in found], "",
        "| | |", "|---|---|",
        f"| Questions | {len(turns)}, {at_once} at once, from {people or 'no'} signed-in "
        f"{'person' if people == 1 else 'people'} |",
        f"| Answered | {len(done)} |",
        f"| Page closed and opened again | {len(left)}, of which {sum(t in done for t in left)} answered |",
        f"| Connections that broke | {sum(t['breaks'] for t in turns)} |",
        f"| Until the answer | half within {_at(took, .5):.0f} s, 95 % within {_at(took, .95):.0f} s, at most "
        f"{max(took, default=0):.0f} s |",
        f"| Waited for a place | {len(waited)} questions, half within {_at(waited, .5):.0f} s, at most {max(waited, default=0):.0f} s |",
        f"| Answers per hour | {len(done) / max(seconds, 1) * 3600:.0f} |",
        f"| Cost | {coins:.2f} coins and {usd:.2f} dollars, {(coins + usd) / max(len(done), 1):.3f} credits an answer |",
        f"| /health | 95 % within {_at(asked, .95) * 1000:.0f} ms, at most {max(asked, default=0) * 1000:.0f} ms |",
        "", "| Question | Asked | Answered | Half within | At most | Tool calls each |", "|---|---|---|---|---|---|"]
    for q in dict.fromkeys(t["question"] for t in turns):
        mine = [t for t in turns if t["question"] == q]
        ok = [t["seconds"] for t in mine if t in done]
        lines.append(f"| {q[:70].replace('|', ' ')} | {len(mine)} | {len(ok)} | {_at(ok, .5):.0f} s | "
                     f"{max(ok, default=0):.0f} s | {sum(t['tools'] for t in mine) / len(mine):.1f} |")
    return "\n".join(lines) + "\n"


def who_asks() -> List[Dict[str, str]]:
    """The headers of each person who asks; one without any where the server asks nobody."""
    path = os.getenv(TOKENS_FILE)
    if path:
        tokens = [ln.strip() for ln in Path(path).read_text().splitlines() if ln.strip()]
        if not tokens:
            raise SystemExit(f"{TOKENS_FILE} names a file without a token")
        return [{"Authorization": f"Bearer {t}"} for t in tokens]
    key = os.getenv("AGENT_CHAT_API_KEY")
    return [{"X-API-KEY": key}] if key else [{}]


def run(base: str, questions: Sequence[str], people: Sequence[Dict[str, str]], *, at_once: int, turns: int,
        leave: float, deadline_s: float, health_s: float, away_s: float = AWAY_S,
        say: Any = print) -> Tuple[List[Dict[str, Any]], str, List[str]]:
    began = time.monotonic()
    said = threading.Lock()
    results: List[Dict[str, Any]] = []

    def one(n: int) -> None:
        leaves = int((n + 1) * leave) > int(n * leave)
        t = ask(base, questions[n % len(questions)], people[n % len(people)], leaves=leaves, deadline_s=deadline_s,
                away_s=away_s)
        with said:
            results.append({"n": n, "person": n % len(people), **t})
            say(f"{len(results):>4} of {turns}  {t['seconds']:>6.1f} s  {t['error'] or 'answered'}")

    with Health(base) as health, ThreadPoolExecutor(at_once) as pool:
        list(pool.map(one, range(turns)))
    results.sort(key=lambda t: t["n"])
    found = faults(results, health.asked, health_s=health_s)
    signed_in = sum("Authorization" in p for p in people)
    return results, summary(results, health.asked, at_once=at_once, people=signed_in,
                            seconds=time.monotonic() - began, found=found), found


def main(argv: Optional[Iterable[str]] = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--base-url", required=True, help="the gateway, or the agent where there is none")
    p.add_argument("--at-once", type=int, default=8, help="how many people ask at the same time (default 8)")
    p.add_argument("--turns", type=int, default=40, help="how many questions in all (default 40)")
    p.add_argument("--leave", type=float, default=0.25, help="the share of turns whose page is closed (default 0.25)")
    p.add_argument("--questions", type=Path, help="a file with one question on each line, instead of the five here")
    p.add_argument("--deadline", type=float, default=1800, help="seconds a turn may take (default 1800)")
    p.add_argument("--health-s", type=float, default=2, help="seconds /health may take (default 2)")
    p.add_argument("--out", type=Path, default=None, help="a folder for turns.jsonl and summary.md")
    a = p.parse_args(None if argv is None else list(argv))
    if a.at_once < 1 or a.turns < 1 or not 0 <= a.leave <= 1:
        p.error("--at-once and --turns are at least 1, and --leave is between 0 and 1")
    questions = [ln.strip() for ln in a.questions.read_text(encoding="utf-8").splitlines() if ln.strip()] \
        if a.questions else list(QUESTIONS)
    if not questions:
        p.error(f"{a.questions} has no question")
    out = a.out or Path(__file__).parent / "runs" / time.strftime("load-%Y%m%d-%H%M%S")
    out.mkdir(parents=True, exist_ok=True)
    results, text, found = run(a.base_url.rstrip("/"), questions, who_asks(), at_once=a.at_once, turns=a.turns,
                               leave=a.leave, deadline_s=a.deadline, health_s=a.health_s)
    (out / "turns.jsonl").write_text("".join(json.dumps(t, ensure_ascii=False) + "\n" for t in results),
                                     encoding="utf-8")
    (out / "summary.md").write_text(text, encoding="utf-8")
    print(f"\n{text}\n{out}")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
