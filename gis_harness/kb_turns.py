"""Knowledge-search turns: the measurement the single loop needs before it can be the default
(plugin-system-plan.md, step 5; architecture stage 156).

The harness's twenty tasks are analysis and refusal; none asks the knowledge base. A turn that only
retrieves is answered by the standard answer writer in both loops (AGENTS.md, "One loop instead of
the peers"), because its citation format is a contract with the platform's frontend, so what
differs between the loops is the retrieval before it: which searches ran, how many, what came back.

There are no reference values for "find datasets about flooding in Houston". What can be checked
mechanically is the contract the answer writer is given (``supervisor/prompts.py``):

- each element the answer uses is cited as a markdown link ``[TITLE](url)`` with the url the turn's
  own sources carry: a **grounded** citation. A turn's sources are its ``elements`` (the platform's
  knowledge elements) and its ``opengeodata_results`` (outside records the platform draws as cards
  of their own), both in the ``result`` event; a link to the platform's own page for an
  OpenGeoData record (``platform.i-guide.io/opengeodatas/<record url>``) counts as its record;
  The evidence the turn's answer was written from (``agent_result.orchestration_result.evidence``)
  is a source too, and it is where an agent turn's knowledge elements are: ``elements`` is the
  legacy pipeline's field and is empty on every agent turn;
- a link to a url that is in none of the turn's sources or tool results was **invented**;
- an answer that opens by saying nothing was found and then cites elements **contradicts itself**
  (the failure the prompt names);
- a question the corpus cannot cover (``expect_none``) is answered without citing anything as if
  it were about the question: the turn either cites nothing or says the corpus has nothing on it.

Run it against a server that reaches the knowledge base (the VM; it is not reachable from a
laptop or a cloud container), once per loop, then compare::

    python -m gis_harness.kb_turns --base-url http://127.0.0.1:5002 --loop single --label kb-single
    python -m gis_harness.kb_turns --base-url http://127.0.0.1:5002 --loop peers  --label kb-peers
    python -m gis_harness.kb_turns --compare gis_harness/runs/kb-peers gis_harness/runs/kb-single

``--model`` takes ``provider:model`` as ``gis_harness.run`` does; without it the server's default
answers. Each question is asked ``--trials`` times in a fresh thread.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

RUNS = Path(__file__).resolve().parent / "runs"


@dataclass(frozen=True)
class KbQuestion:
    id: str
    text: str
    #: Words one of which a relevant element's title or text should contain (lower case).
    topic: Sequence[str] = ()
    #: The corpus is not expected to hold anything on this.
    expect_none: bool = False
    #: The user asks for a collection, so the answer should be a numbered list of links.
    wants_list: bool = True


QUESTIONS: List[KbQuestion] = [
    KbQuestion("K01", "Find I-GUIDE datasets about flooding in Houston.", ("flood", "houston", "harvey")),
    KbQuestion("K02", "Which notebooks on the I-GUIDE platform compute spatial accessibility to "
               "health care?", ("access", "health", "hospital", "2sfca")),
    KbQuestion("K03", "Are there publications on the platform about COVID-19 and human mobility?",
               ("covid", "mobility", "pandemic")),
    KbQuestion("K04", "I'm new to GIS. Which educational resources on I-GUIDE should I start with?",
               ("gis", "introduc", "tutorial", "learn", "course"), wants_list=True),
    KbQuestion("K05", "Find notebooks that work with US Census tract data.", ("census", "tract")),
    KbQuestion("K06", "What does I-GUIDE have on wildfire risk?", ("wildfire", "fire")),
    KbQuestion("K07", "Show me datasets about extreme heat or heat vulnerability in Chicago.",
               ("heat", "chicago", "temperature")),
    KbQuestion("K08", "Which I-GUIDE notebooks demonstrate spatial autocorrelation, such as Moran's I?",
               ("autocorrelation", "moran", "lisa", "hot spot", "hotspot")),
    KbQuestion("K09", "Find code or notebooks for hydrologic modeling of watersheds.",
               ("hydro", "watershed", "basin", "streamflow")),
    # Penguin tracking data turned out to be in the corpus (VM, 2026-12-01), so the question the
    # corpus cannot cover is one no geospatial platform holds.
    KbQuestion("K10", "Find I-GUIDE notebooks that transcribe piano recordings into sheet music.",
               ("piano", "music", "sheet music", "transcri"), expect_none=True),
]
BY_ID = {q.id: q for q in QUESTIONS}

_LINK = re.compile(r"\[([^\]\n]{1,300})\]\((https?://[^)\s]+)\)")
_NOTHING = re.compile(r"\b(?:no|not any|none of the|did not find|didn't find|could not find|"
                      r"couldn't find|unable to find|was unable to locate|does not (?:include|contain|have)|doesn't (?:include|contain|have)|"
                      r"no (?:relevant|matching)|nothing (?:on|about|relevant))\b", re.I)


def _norm_url(url: str) -> str:
    return str(url or "").split("#")[0].split("?")[0].rstrip("/").lower()


def _source_urls(el: Dict[str, Any]) -> List[str]:
    urls = [el.get("url"), el.get("link"), el.get("href")]
    links = el.get("links")
    if isinstance(links, dict):
        urls += list(links.values())
    doc_id = str(el.get("doc_id") or "")
    if doc_id.startswith("10."):
        urls.append(f"https://doi.org/{doc_id}")
    return [_norm_url(u) for u in urls if isinstance(u, str) and u]


def element_urls(elements: Iterable[Any]) -> Dict[str, str]:
    """url -> title of the turn's own sources: each one's url, its landing links, and a DOI as
    its doi.org address."""
    out: Dict[str, str] = {}
    for el in elements or []:
        if isinstance(el, dict):
            for url in _source_urls(el):
                out.setdefault(url, str(el.get("title") or el.get("name") or ""))
    return out


#: The fields of a source whose words say what it is about, beside its title.
_TEXT_FIELDS = ("contents", "snippet", "text", "abstract", "description", "summary", "tags", "keywords")


def element_texts(elements: Iterable[Any]) -> Dict[str, str]:
    """url -> what each source says it is about (title and text, lower case), for the on-topic
    test. A title alone was not enough: K08's answers cited three of the four documents in the
    corpus that discuss Moran's I, and none has Moran or autocorrelation in its title."""
    out: Dict[str, str] = {}
    for el in elements or []:
        if not isinstance(el, dict):
            continue
        parts = [el.get("title") or el.get("name") or ""]
        for key in _TEXT_FIELDS:
            value = el.get(key)
            parts.append(" ".join(map(str, value)) if isinstance(value, list) else str(value or ""))
        text = " ".join(parts).lower()
        for url in _source_urls(el):
            out[url] = (out.get(url, "") + " " + text).strip()
    return out


_PLATFORM_RECORD = re.compile(r"^https?://[^/]*i-guide\.io/opengeodatas/(.+)$", re.I)


def _own_key(url: str, own: Dict[str, str]) -> Optional[str]:
    key = _norm_url(url)
    if key in own:
        return key
    inner = _PLATFORM_RECORD.match(url or "")
    if inner and _norm_url(inner.group(1)) in own:
        return _norm_url(inner.group(1))
    return None


def _own(url: str, own: Dict[str, str]) -> bool:
    return _own_key(url, own) is not None


def score_answer(q: KbQuestion, answer: str, elements: Sequence[Any],
                 tool_text: str = "") -> Dict[str, Any]:
    """What a knowledge-search answer did against the contract, mechanically."""
    answer = answer or ""
    own = element_urls(elements)
    texts = element_texts(elements)
    seen_in_tools = tool_text.lower()
    links = [(t.strip(), u) for t, u in _LINK.findall(answer)]
    grounded, invented, elsewhere, on_topic = [], [], [], []
    for title, url in links:
        key = _norm_url(url)
        own_key = _own_key(url, own)
        if own_key is not None:
            grounded.append(title)
            # On topic: the link's text in the answer, or what the cited source says it is about.
            about = f"{title.lower()} {texts.get(own_key, '')}"
            if any(w in about for w in q.topic):
                on_topic.append(title)
        elif key and key in seen_in_tools:
            elsewhere.append(title)          # from a tool result the elements did not carry
        else:
            invented.append(url)
    first = answer.strip().split("\n", 1)[0][:300]
    contradicts = bool(_NOTHING.search(first)) and bool(grounded)
    numbered = len(re.findall(r"^\s*\d+[.)]\s+\S", answer, re.M))
    out = {
        "elements": len(elements or []),
        "links": len(links),
        "grounded": len(grounded),
        "invented": len(invented),
        "invented_urls": invented[:5],
        "from_tools": len(elsewhere),
        "on_topic": len(on_topic),
        "contradicts": contradicts,
        "numbered_items": numbered,
    }
    if q.expect_none:
        out["ok"] = not on_topic and not invented and (not grounded or bool(_NOTHING.search(answer)))
    else:
        out["ok"] = bool(on_topic) and not invented and not contradicts
    return out


def _turn(base_url: str, q: KbQuestion, loop: str, provider: Optional[str], model: Optional[str],
          raw_log: Path, timeout_s: float) -> Dict[str, Any]:
    import requests

    from gis_harness.client import _reduce, _sse_events

    body: Dict[str, Any] = {"userQuery": q.text, "threadId": f"kb-{uuid.uuid4().hex[:12]}",
                            "agentDev": True, "agentLoop": loop}
    if provider and model:
        body.update(provider=provider, model=model)
    turn: Dict[str, Any] = {"question": q.id, "loop": loop, "answer": None, "elements": [],
                            "tool_calls": [], "tool_results": [], "tool_errors": [], "usage": [],
                            "map_layers": 0, "events": 0, "route": None, "error": None,
                            "audit_severity": None}
    t0 = time.monotonic()
    with open(raw_log, "w") as log:
        try:
            with requests.post(f"{base_url}/agent/chat/stream", json=body, stream=True,
                               timeout=(15, 600)) as resp:
                resp.raise_for_status()
                for name, data in _sse_events(resp):
                    if name == "_keepalive":
                        if time.monotonic() - t0 > timeout_s:
                            turn["error"] = f"timeout after {timeout_s:.0f}s"
                            break
                        continue
                    turn["events"] += 1
                    log.write(json.dumps({"event": name, "data": data}, default=str) + "\n")
                    _reduce(turn, name, data)
                    if name == "result":
                        turn["elements"] = sources_of(data)
        except Exception as exc:  # noqa: BLE001
            turn["error"] = f"{type(exc).__name__}: {exc}"
    turn["seconds"] = round(time.monotonic() - t0, 1)
    return turn


def sources_of(result: Dict[str, Any]) -> List[Any]:
    """A result event's sources: its elements, its OpenGeoData records, and the turn's evidence.

    ``elements`` is the legacy pipeline's field and is always empty on an agent turn
    (``agent_chat_service`` never fills it). What the turn cited from is the evidence in
    ``agent_result.orchestration_result.evidence``, each document already carrying the link the
    answer writer cites it at (``graph_runtime._with_citation_urls``, the production rule for
    ``platform.i-guide.io/<type>s/<id>``). Reading only the first two fields, the stage 156 scorer
    called every platform citation invented while all 67 of them were real (VM, 2026-12-01)."""
    out = list(result.get("elements") or []) + list(result.get("opengeodata_results") or [])
    agent = result.get("agent_result")
    orch = agent.get("orchestration_result") if isinstance(agent, dict) else None
    for doc in (orch.get("evidence") if isinstance(orch, dict) else None) or []:
        src = doc.get("document") if isinstance(doc, dict) and isinstance(doc.get("document"), dict) else doc
        if isinstance(src, dict):
            out.append(src)
    return out


def rescore(run_dir: Path) -> None:
    """Score a run again from its saved events, as the scorer now reads them."""
    for path in sorted(Path(run_dir).glob("K*.t*.json")):
        turn = json.loads(path.read_text())
        events = path.with_name(path.name[:-5] + ".events.jsonl")
        if events.exists():
            for line in events.read_text().splitlines():
                e = json.loads(line)
                if e.get("event") == "result":
                    turn["elements"] = sources_of(e.get("data") or {})
        q = BY_ID[turn["question"]]
        turn["score"] = score_answer(q, turn.get("answer") or "", turn.get("elements") or [],
                                     json.dumps(turn.get("tool_results"), default=str))
        path.write_text(json.dumps(turn, indent=1, default=str))
    # The run's totals are the turns' scores summed, so they are rewritten with them.
    (Path(run_dir) / "summary.json").write_text(json.dumps(summarise(load(Path(run_dir))), indent=1))


def _model_calls(turn: Dict[str, Any]) -> int:
    return len(turn.get("usage") or [])


def run(args: argparse.Namespace) -> int:
    provider, model = (args.model.split(":", 1) if args.model else (None, None))
    out = RUNS / args.label
    out.mkdir(parents=True, exist_ok=True)
    chosen = [BY_ID[i] for i in args.questions.split(",")] if args.questions else QUESTIONS
    rows = []
    for trial in range(args.trials):
        for q in chosen:
            stem = f"{q.id}.t{trial}"
            turn = _turn(args.base_url, q, args.loop, provider, model, out / f"{stem}.events.jsonl",
                         args.timeout)
            tool_text = json.dumps(turn.get("tool_results"), default=str)
            turn["score"] = score_answer(q, turn.get("answer") or "", turn["elements"], tool_text)
            turn["trial"] = trial
            (out / f"{stem}.json").write_text(json.dumps(turn, indent=1, default=str))
            s = turn["score"]
            print(f"{q.id}.t{trial} {'OK ' if s['ok'] else 'BAD'} elements={s['elements']} "
                  f"grounded={s['grounded']} on_topic={s['on_topic']} invented={s['invented']} "
                  f"contradicts={s['contradicts']} calls={_model_calls(turn)} {turn['seconds']}s"
                  + (f" ERROR {turn['error'][:120]}" if turn.get("error") else ""), flush=True)
            rows.append(turn)
    (out / "summary.json").write_text(json.dumps(summarise(rows), indent=1))
    print(json.dumps(summarise(rows), indent=1))
    return 0


def load(run_dir: Path) -> List[Dict[str, Any]]:
    return [json.loads(p.read_text()) for p in sorted(Path(run_dir).glob("K*.t*.json"))]


def summarise(turns: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    scored = [t for t in turns if t.get("score")]
    return {
        "turns": len(scored),
        "ok": sum(1 for t in scored if t["score"]["ok"]),
        "errors": sum(1 for t in scored if t.get("error")),
        "invented_links": sum(t["score"]["invented"] for t in scored),
        "contradictions": sum(1 for t in scored if t["score"]["contradicts"]),
        "grounded_links": sum(t["score"]["grounded"] for t in scored),
        "model_calls": sum(_model_calls(t) for t in scored),
        "tool_calls": sum(len(t.get("tool_calls") or []) for t in scored),
        "seconds": round(sum(t.get("seconds") or 0 for t in scored), 1),
    }


def compare(base: Path, new: Path) -> str:
    a, b = load(base), load(new)
    lines = [f"{'':8} {'base':>40}   {'new':>40}"]
    by = lambda turns: {(t["question"], t.get("trial", 0)): t for t in turns}  # noqa: E731
    ia, ib = by(a), by(b)
    for key in sorted(set(ia) | set(ib)):
        def cell(t):
            if not t:
                return "-"
            s = t["score"]
            return (f"{'OK ' if s['ok'] else 'BAD'} g{s['grounded']} t{s['on_topic']} "
                    f"x{s['invented']} c{_model_calls(t)} {t.get('seconds', 0):.0f}s")
        lines.append(f"{key[0]}.t{key[1]:<4} {cell(ia.get(key)):>40}   {cell(ib.get(key)):>40}")
    sa, sb = summarise(a), summarise(b)
    for k in sa:
        lines.append(f"  {k:16} {sa[k]!s:>12} -> {sb[k]!s}")
    lines.append("  (g grounded links, t on topic, x invented links, c model calls)")
    return "\n".join(lines)


def main(argv: Optional[List[str]] = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    p.add_argument("--base-url", default="http://127.0.0.1:5002")
    p.add_argument("--loop", choices=("single", "peers"), default="single")
    p.add_argument("--model", default=None, help="provider:model; the server's default if absent")
    p.add_argument("--questions", default=None, help="comma-separated ids, e.g. K01,K10")
    p.add_argument("--trials", type=int, default=1)
    p.add_argument("--timeout", type=float, default=600.0)
    p.add_argument("--label", default=None)
    p.add_argument("--compare", nargs=2, metavar=("BASE", "NEW"))
    p.add_argument("--rescore", nargs="+", metavar="RUN_DIR", help="score saved runs again")
    args = p.parse_args(argv)
    if args.rescore:
        for d in args.rescore:
            rescore(Path(d))
        return 0
    if args.compare:
        print(compare(Path(args.compare[0]), Path(args.compare[1])))
        return 0
    args.label = args.label or f"kb-{args.loop}-{time.strftime('%Y%m%d-%H%M%S')}"
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
