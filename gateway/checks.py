"""The gateway's final judges: whether an answer may claim what it claims (gateway G3c).

The agent checks its own answer after writing it (``supervisor/graph.py``:
``_correct_artifact_claims``, the code-not-run retry). Those checks read the agent's own record of
its turn. The judges here apply the same rules to records the GATEWAY holds, which nothing inside
the agent can write:

===========================  ====================================================================
The answer says              The gateway's record
===========================  ====================================================================
something is on a map,       its own chat-only decision for the turn (``decide_turn``)
on a chat-only turn
"add the layer to the map"   the ``map_layer`` events it relayed this turn, and the layers the
                             client said were already on the map (``mapState``)
code was run                 the runs the code execution service started for the turn
                             (``gateway/code_exec/records.py``)
(no source for data the      the downloads the fetch proxy made for the turn and answered with
turn downloaded)             data (``gateway/fetch_proxy/records.py``, stage 286)
===========================  ====================================================================

A judge only appends a marked correction, in the agent's own banner (``agent_runtime/verdict.py``),
so an answer still carries at most one. It never retries: a retry needs the loop, and the gateway
runs none. A correction the agent already made is not made twice.

The rules themselves are shared, so the gateway and the agent cannot disagree about what a claim
is: ``_DENIES_MAP_RE`` and ``_claims_map_in_text`` in ``agent_runtime/answer_checks.py`` (moved
there from the supervisor in G3e), and ``CHAT_ONLY_CORRECTION`` in ``client_profile``.

**Validation off means the judges are off.** The agent skips its checks when the turn's validation
is off (the request's ``validation``, else ``AGENT_VALIDATION``), and whether the chat-only
correction should run anyway is an open decision the maintainer deferred (plan, open decisions).
The gateway follows the agent until that is decided.

Off unless ``AGENT_GATEWAY_CHECKS=1`` on the front.

**Not judged here: an embedding model named that did not run.** The agent calls the embedding
service directly, so the gateway has no record of which model ran. That judge needs the service
behind the gateway first.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional

ENV = "AGENT_GATEWAY_CHECKS"

MAP_ALREADY_NOTE = (
    "The layer is already on your interactive map — it was added automatically. "
    "There is no need to add it from a URL; the download link is only if you want a "
    "copy of the file."
)
CODE_NOT_RUN_NOTE = (
    "No code ran in this turn: the code execution service has no run for it. Any output, "
    "figure or file described above as the result of running code is not established."
)



def fetched_note(hosts: List[str]) -> str:
    """The correction for data a turn downloaded and the answer does not attribute (stage 286)."""
    them = "it" if len(hosts) == 1 else "them"
    return (f"This turn downloaded data from {', '.join(hosts)} (the gateway's fetch record). The "
            f"answer does not name {them} as a source; figures drawn from that data come from there.")


# An answer that says code was executed. Narrow on purpose: "ran" alone also describes a tool
# ("I ran the buffer"), which is not a code run and has no record here.
_CLAIMS_CODE_RAN_RE = re.compile(
    r"\b(?:ran|executed|have\s+run|after\s+running|i['’]ve\s+run)\s+(?:the|this|that|your|my|a)?\s*"
    r"(?:\w+\s+)?(?:code|script|program|snippet|notebook)\b"
    r"|\b(?:code|script|program|snippet)\s+(?:ran|executed|was\s+run|was\s+executed|"
    r"has\s+been\s+run|has\s+been\s+executed|completed\s+successfully|ran\s+successfully)\b",
    re.I)

_BANNER_MARK = "\n\n---\n\n"
_PROBLEM_HEAD = "⚠️ **Check this answer.** A check found a problem:"
_INCOMPLETE_HEAD = "ℹ️ **This answer may be incomplete.**"


def enabled() -> bool:
    return (os.getenv(ENV) or "").strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class TurnFacts:
    """What the gateway knows about one turn, from its own decisions and records."""
    chat_only: bool = False
    validation: bool = True
    map_before: bool = False          # the client's mapState listed a layer
    map_delivered: bool = False       # a map_layer event was relayed this turn
    turn_id: Optional[str] = None
    code_runs_known: bool = False     # code runs go through the gateway's service
    # Looked up when an answer is judged, not before: the runs happen during the turn.
    code_runs: Optional[Callable[[Optional[str]], Optional[List[Dict[str, Any]]]]] = None
    fetches_known: bool = False       # fetch_public_data's downloads go through the fetch proxy
    fetches: Optional[Callable[[Optional[str]], Optional[List[Dict[str, Any]]]]] = None


def facts_for(body: Dict[str, Any], data: Dict[str, Any]) -> TurnFacts:
    """``body``: the turn as the front decided it. ``data``: the client's own request."""
    from agent_runtime import client_profile
    from gateway.code_exec import records

    asked = client_profile.requested_validation(data)
    layers = ((body.get("mapState") or {}).get("layers")) if isinstance(body.get("mapState"),
                                                                        dict) else None
    return TurnFacts(
        chat_only=bool(body.get("chatOnly")),
        validation=client_profile.validation_default() if asked is None else bool(asked),
        map_before=bool(layers),
        # Every code run goes through the service when it is set, so its record is complete.
        # (Until stage 171 a CLI code peer ran code the service never saw.)
        code_runs_known=bool((os.getenv("AGENT_CODE_EXEC_SERVICE_URL") or "").strip()),
        code_runs=records.runs,
        # The agent's own setting, read on the front as code_runs_known reads the service's: when
        # it is set, every fetch_public_data download passes the proxy and is in its record.
        fetches_known=bool((os.getenv("AGENT_PUBLIC_FETCH_SERVICE_URL") or "").strip()),
        fetches=_fetches_of)


def _fetches_of(turn_id: Optional[str]) -> Optional[List[Dict[str, Any]]]:
    """The fetch proxy's rows for a turn; None when there is no turn to look up. Two days, so a
    turn that crosses midnight is read whole."""
    if not turn_id:
        return None
    from gateway.fetch_proxy import records as fetch_records

    try:
        return fetch_records.read_fetches(turn=str(turn_id), days=2)
    except Exception:  # noqa: BLE001 - an unreadable record gives no verdict, never an error
        return None


def _site(host: str) -> str:
    """The name a reader would cite for a host: its last two labels (``census.gov`` for
    ``www2.census.gov``), or three under a two-letter country code with a short second label
    (``ons.gov.uk``)."""
    parts = host.lower().strip(".").split(".")
    if len(parts) >= 3 and len(parts[-1]) == 2 and len(parts[-2]) <= 3:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def _unnamed_fetch_hosts(text: str, rows: List[Dict[str, Any]]) -> List[str]:
    """Hosts that answered a fetch with data and that the answer names neither by host nor site."""
    lowered = text.lower()
    out: List[str] = []
    for row in rows:
        if not isinstance(row, dict) or row.get("refused") or row.get("status") != 200:
            continue
        if row.get("kind", "public_data") != "public_data":   # a page read or a search (stage 290)
            continue
        host = str(row.get("host") or "").lower()
        if not host or host in out:
            continue
        if host in lowered or _site(host) in lowered:
            continue
        out.append(host)
    return out


def notes(answer: str, facts: TurnFacts) -> List[str]:
    """The corrections this answer needs, each a sentence. Empty when it needs none."""
    text = str(answer or "")
    if not text.strip():
        return []
    from agent_runtime import answer_checks
    from agent_runtime.client_profile import CHAT_ONLY_CORRECTION

    out: List[str] = []
    if facts.chat_only:
        # Runs whatever validation says (stage 293): a text check that costs no model call.
        if answer_checks._claims_map_in_text(_body_of(text)):
            out.append(CHAT_ONLY_CORRECTION)
    if not facts.validation:
        return [n for n in out if n not in text]
    if not facts.chat_only and answer_checks._DENIES_MAP_RE.search(text) \
            and (facts.map_delivered or facts.map_before):
        out.append(MAP_ALREADY_NOTE)
    if facts.code_runs_known and facts.code_runs is not None \
            and _CLAIMS_CODE_RAN_RE.search(_body_of(text)):
        ran = facts.code_runs(facts.turn_id)
        if ran is not None and not ran:        # None: the record cannot be read, so no verdict
            out.append(CODE_NOT_RUN_NOTE)
    if facts.fetches_known and facts.fetches is not None:
        rows = facts.fetches(facts.turn_id)
        hosts = _unnamed_fetch_hosts(_body_of(text), rows) if rows else []
        if hosts:
            out.append(fetched_note(hosts))
    return [n for n in out if n not in text]


def _body_of(text: str) -> str:
    """The answer without its banner, so a correction's own words are not read as a claim."""
    body, mark, tail = text.rpartition(_BANNER_MARK)
    if mark and tail.lstrip().startswith((_PROBLEM_HEAD, _INCOMPLETE_HEAD)):
        return body
    return text


def correct(answer: str, facts: TurnFacts) -> str:
    """The answer with the gateway's corrections in its one banner, or unchanged."""
    found = notes(answer, facts)
    if not found:
        return answer
    from agent_runtime import verdict

    text = str(answer)
    lines = [f"- Problem: Correction: {n}" for n in found]
    body, mark, tail = text.rpartition(_BANNER_MARK)
    if mark and tail.lstrip().startswith(_PROBLEM_HEAD):
        head, _, rest = tail.partition("\n")
        return body + mark + "\n".join([head, *lines]) + ("\n" + rest if rest else "")
    if mark and tail.lstrip().startswith(_INCOMPLETE_HEAD):
        _, _, rest = tail.partition("\n")
        return body + mark + "\n".join([_PROBLEM_HEAD, *lines]) + ("\n" + rest if rest else "")
    return verdict.render(text, [verdict.Finding("correction", verdict.PROBLEM, f"Correction: {n}")
                                 for n in found])


class StreamJudge:
    """The relayed stream, judged as it passes.

    Events are passed on whole and in order. Every event but the final answer's is passed on
    untouched, byte for byte; ``map_layer`` and ``turn`` are only noticed by name, never parsed
    (a layer's geometry can be megabytes). The events that carry the final answer (``result``
    and ``answer``) are parsed, and rewritten only when a correction applies. An event is held
    only until its own blank line arrives, and the agent writes each event in one piece.
    """

    def __init__(self, facts: TurnFacts, sse_event: Callable[[str, Any], str]):
        self.facts = facts
        self._sse = sse_event
        self._buf = b""
        self.corrected = 0

    def feed(self, chunk: bytes) -> bytes:
        self._buf += chunk
        out = []
        while True:
            at = self._buf.find(b"\n\n")
            if at < 0:
                break
            block, self._buf = self._buf[:at + 2], self._buf[at + 2:]
            out.append(self._block(block))
        return b"".join(out)

    def finish(self) -> bytes:
        rest, self._buf = self._buf, b""
        return rest

    def _block(self, block: bytes) -> bytes:
        head, _, _ = block.partition(b"\n")
        if not head.startswith(b"event:"):
            return block
        name = head[6:].strip().decode("ascii", "replace")
        if name == "map_layer":
            self.facts.map_delivered = True
            return block
        if name == "turn":
            self.facts.turn_id = self._field(block, "turn_id") or self.facts.turn_id
            return block
        if name not in ("result", "answer"):
            return block
        try:
            _, _, raw = block.partition(b"\ndata:")
            data = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return block
        if not isinstance(data, dict) or not self._rewrite(data):
            return block
        self.corrected += 1
        return self._sse(name, data).encode("utf-8")

    def _rewrite(self, data: Dict[str, Any]) -> bool:
        changed = False
        for holder in (data, data.get("detail") if isinstance(data.get("detail"), dict) else None):
            if holder is None:
                continue
            for key in ("answer", "final_answer"):
                value = holder.get(key)
                if isinstance(value, str):
                    fixed = correct(value, self.facts)
                    if fixed != value:
                        holder[key] = fixed
                        changed = True
        return changed

    @staticmethod
    def _field(block: bytes, key: str) -> Optional[str]:
        try:
            _, _, raw = block.partition(b"\ndata:")
            value = json.loads(raw.decode("utf-8")).get(key)
            return str(value) if value else None
        except (ValueError, UnicodeDecodeError, AttributeError):
            return None


__all__ = ["ENV", "enabled", "TurnFacts", "facts_for", "notes", "correct", "StreamJudge",
           "MAP_ALREADY_NOTE", "CODE_NOT_RUN_NOTE", "fetched_note"]
