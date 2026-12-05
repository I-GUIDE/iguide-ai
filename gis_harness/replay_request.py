"""Send a saved model request again and record what the provider streams, line by line (stage 278).

A1's admin run hung on one request three times: 600 s each, then Lumen's "Upstream error", while
every earlier call answered in 1 to 24 s. The engine's limit is on silence between chunks (240 s),
so something kept the stream from being silent, or the limit never saw it. This tool reads a request
``engine_log`` saved (``<task>.failed_request.json``), sends it to the same provider with
``stream=True``, and writes one line per line of the server-sent stream with its arrival time and
kind:

- ``comment``: an SSE comment (``: keep-alive``), which a client's silence timer may count as data;
- ``reasoning``: a delta carrying ``reasoning_content`` or ``reasoning``;
- ``content``: a delta carrying text;
- ``tool_call``: a delta carrying a tool call;
- ``error``: an error frame;
- ``done``, ``other``.

It stops at ``--max-seconds`` (default 900) and prints a summary: time to the first line, to the
first reasoning, content and tool call, the count of each kind, and how the stream ended. With
``--no-stream`` it sends one non-streamed request instead and reports the time and the usage.

    python -m gis_harness.replay_request runs/admin_seeded_a1_instr/A1.failed_request.json \\
        --out runs/admin_seeded_a1_instr/A1.replay.jsonl

The provider is Lumen unless ``--base-url`` is given: ``LUMEN_URL`` (or Lumen's default) and
``LUMEN_API_KEY``, or the model proxy where ``AGENT_MODEL_PROXY_URL`` is set. The key is read from
the environment and never printed or written.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, Optional, Tuple


def classify(line: str) -> Tuple[str, Any]:
    """The kind of one line of a chat-completions event stream, and its parsed data."""
    if not line.strip():
        return "blank", None
    if line.startswith(":"):
        return "comment", line[1:].strip()[:80]
    if not line.startswith("data:"):
        return "other", line[:80]
    data = line[5:].strip()
    if data == "[DONE]":
        return "done", None
    try:
        obj = json.loads(data)
    except ValueError:
        return "other", data[:80]
    if obj.get("error"):
        return "error", obj["error"]
    choices = obj.get("choices") or []
    delta = (choices[0] or {}).get("delta") or {} if choices else {}
    if delta.get("tool_calls"):
        return "tool_call", None
    if delta.get("reasoning_content") or delta.get("reasoning"):
        return "reasoning", len(str(delta.get("reasoning_content") or delta.get("reasoning")))
    if delta.get("content"):
        return "content", len(str(delta["content"]))
    if obj.get("usage"):
        return "usage", obj["usage"]
    return "other", (choices[0] or {}).get("finish_reason") if choices else None


def summarize(events: Iterable[Dict[str, Any]], ended: str) -> Dict[str, Any]:
    counts: Dict[str, int] = {}
    first: Dict[str, float] = {}
    last_t = 0.0
    reasoning_chars = content_chars = 0
    error = None
    for e in events:
        kind = e["kind"]
        if kind == "blank":
            continue
        counts[kind] = counts.get(kind, 0) + 1
        first.setdefault(kind, e["t"])
        last_t = e["t"]
        if kind == "reasoning":
            reasoning_chars += int(e.get("data") or 0)
        elif kind == "content":
            content_chars += int(e.get("data") or 0)
        elif kind == "error":
            error = e.get("data")
    return {"ended": ended, "last_line_s": round(last_t, 1), "counts": counts,
            "first_s": {k: round(v, 1) for k, v in first.items()},
            "reasoning_chars": reasoning_chars, "content_chars": content_chars, "error": error}


def _endpoint(base_url: Optional[str]) -> Tuple[str, str]:
    from agent_runtime import model_proxy
    from agent_runtime.executor_factory import _lumen_base_url

    if base_url:
        return base_url.rstrip("/"), os.getenv("LUMEN_API_KEY") or ""
    ep = model_proxy.endpoint("lumen", os.getenv("LUMEN_API_KEY"), _lumen_base_url())
    return str(ep["base_url"]).rstrip("/"), str(ep["api_key"] or "")


def stream_lines(url: str, key: str, body: Dict[str, Any], max_seconds: float) -> Iterator[str]:
    import httpx

    headers = {"Authorization": f"Bearer {key}", "Accept": "text/event-stream"}
    timeout = httpx.Timeout(connect=30, read=max_seconds, write=60, pool=30)
    with httpx.Client(timeout=timeout) as client:
        with client.stream("POST", url, json=body, headers=headers) as resp:
            if resp.status_code != 200:
                yield f'data: {{"error": {{"status": {resp.status_code}, "body": {json.dumps(resp.read().decode("utf-8", "replace")[:300])}}}}}'
                return
            yield from resp.iter_lines()


DEFAULT = "default"


def _sampling(request: Dict[str, Any], temperature: Any) -> Dict[str, Any]:
    """The temperature to send: the saved request's unless overridden, none for ``"default"``
    (stage 285: A1 hung at the engine's 0.0 and answered at the provider's default)."""
    if temperature == DEFAULT:
        return {}
    value = request.get("temperature") if temperature is None else float(temperature)
    return {"temperature": value} if isinstance(value, (int, float)) else {}


def replay(request: Dict[str, Any], *, out: Optional[Path], max_seconds: float, base_url: Optional[str],
           model: Optional[str], lines=stream_lines, clock=time.monotonic,
           temperature: Any = None) -> Dict[str, Any]:
    base, key = _endpoint(base_url)
    body: Dict[str, Any] = {"model": model or request.get("model"), "messages": request["messages"],
                            "stream": True, "stream_options": {"include_usage": True},
                            **_sampling(request, temperature)}
    if request.get("tools"):
        body["tools"] = request["tools"]
    events = []
    start = clock()
    ended = "stream closed"
    sink = out.open("w", encoding="utf-8") if out else None
    try:
        try:
            for line in lines(f"{base}/chat/completions", key, body, max_seconds):
                t = clock() - start
                kind, data = classify(line)
                event = {"t": round(t, 3), "kind": kind, "data": data}
                events.append(event)
                if sink and kind != "blank":
                    sink.write(json.dumps(event) + "\n")
                    sink.flush()
                if kind in ("done", "error"):
                    ended = kind
                    break
                if t >= max_seconds:
                    ended = f"stopped at {int(max_seconds)} s"
                    break
        except Exception as exc:  # noqa: BLE001 - how it ended is the measurement
            ended = f"{type(exc).__name__} after {clock() - start:.1f} s"
    finally:
        if sink:
            sink.close()
    summary = summarize(events, ended)
    summary["total_s"] = round(clock() - start, 1)
    summary["messages"] = len(request["messages"])
    summary["temperature"] = body.get("temperature", DEFAULT)
    return summary


def replay_once(request: Dict[str, Any], *, base_url: Optional[str], model: Optional[str],
                max_seconds: float, temperature: Any = None) -> Dict[str, Any]:
    import httpx

    base, key = _endpoint(base_url)
    body: Dict[str, Any] = {"model": model or request.get("model"), "messages": request["messages"],
                            **_sampling(request, temperature)}
    if request.get("tools"):
        body["tools"] = request["tools"]
    start = time.monotonic()
    try:
        resp = httpx.post(f"{base}/chat/completions", json=body, timeout=max_seconds,
                          headers={"Authorization": f"Bearer {key}"})
        data = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {}
        choice = (data.get("choices") or [{}])[0]
        return {"status": resp.status_code, "total_s": round(time.monotonic() - start, 1),
                "temperature": body.get("temperature", DEFAULT),
                "usage": data.get("usage"), "finish_reason": choice.get("finish_reason"),
                "error": data.get("error")}
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__} after {time.monotonic() - start:.1f} s"}


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m gis_harness.replay_request", description=__doc__.split("\n")[0])
    parser.add_argument("request", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--max-seconds", type=float, default=900)
    parser.add_argument("--base-url")
    parser.add_argument("--model")
    parser.add_argument("--no-stream", action="store_true")
    parser.add_argument("--temperature", help="override the saved request's temperature; "
                        f"'{DEFAULT}' sends none, so the provider's default applies")
    args = parser.parse_args(argv)
    request = json.loads(args.request.read_text(encoding="utf-8"))
    if args.no_stream:
        result = replay_once(request, base_url=args.base_url, model=args.model, max_seconds=args.max_seconds,
                             temperature=args.temperature)
    else:
        result = replay(request, out=args.out, max_seconds=args.max_seconds, base_url=args.base_url,
                        model=args.model, temperature=args.temperature)
    print(json.dumps(result, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
