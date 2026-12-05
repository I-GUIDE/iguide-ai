"""Keyless search APIs, and a chain that falls back between them (architecture stage 273).

``ddgs`` scrapes search pages, and a scraped page answers "No results found" when the engine
throttles or walls the caller. Measured on 2026-12-05 with one query ("NHDPlus HR documentation"):
from a cloud sandbox both of its backends returned nothing; from the prototype VM ``auto`` returned
five results and the ``duckduckgo`` backend nothing; and a turn on that VM earlier the same day was
told "the web search provider is unavailable". Five providers that publish an anonymous tier for
agents answered 200 from both networks, with relevant results, in 0.1 to 5.6 s:

- Tavily's search API in keyless mode (``x-tavily-access-mode: keyless``);
- Exa's, Keenable's and Parallel's hosted MCP servers, called as plain JSON-RPC ``tools/call``;
- AnySearch's search API, anonymous.

The endpoints, request shapes and the idea of a fallback chain come from dsh-free-search
(https://github.com/dddmuc/dsh-free-search, MIT), a DeepSeek Harness plugin that wires 44 engines;
this is a port of the five keyless ones that answered, in this repository's ``WebHit`` shape.

Anonymous tiers have quotas their providers do not publish, shared by every user behind the
deployment's address. A provider that answers 401, 402 or 429 is rested for ``COOLDOWN_S`` in this
process, and the chain moves on.
"""

from __future__ import annotations

import json
import re
import threading
import time
from typing import Any, Callable, Dict, List, Optional

from . import web_utils as WU

TAVILY_URL = "https://api.tavily.com/search"
EXA_MCP_URL = "https://mcp.exa.ai/mcp"
KEENABLE_MCP_URL = "https://api.keenable.ai/mcp"
PARALLEL_MCP_URL = "https://search.parallel.ai/mcp"
ANYSEARCH_URL = "https://api.anysearch.com/v1/search"

COOLDOWN_S = 600
_REST_STATUSES = {401, 402, 403, 429}
_RESTING: Dict[str, float] = {}
_LOCK = threading.Lock()


class ProviderError(RuntimeError):
    """A provider's failure, with the HTTP status when there was one."""

    def __init__(self, provider: str, message: str, status: Optional[int] = None):
        super().__init__(f"{provider}: {message}")
        self.provider, self.status = provider, status


def resting(name: str) -> Optional[float]:
    """Seconds left of a provider's rest, or None."""
    with _LOCK:
        until = _RESTING.get(name)
        if until is None:
            return None
        left = until - time.monotonic()
        if left <= 0:
            _RESTING.pop(name, None)
            return None
        return left


def rest(name: str, seconds: float = COOLDOWN_S) -> None:
    with _LOCK:
        _RESTING[name] = time.monotonic() + seconds


def forget() -> None:
    with _LOCK:
        _RESTING.clear()


def _post(provider: str, url: str, *, json_body: Dict[str, Any], headers: Dict[str, str]) -> Any:
    import requests

    try:
        resp = requests.post(url, json=json_body, headers=headers, timeout=WU.web_timeout())
    except Exception as exc:  # noqa: BLE001 - a network failure is the next provider's turn
        raise ProviderError(provider, f"request failed: {type(exc).__name__}") from None
    if resp.status_code != 200:
        raise ProviderError(provider, f"HTTP {resp.status_code}", resp.status_code)
    return resp


def _hit(provider: str, rank: int, url: Any, title: Any, snippet: Any,
         published: Any = None) -> Optional[WU.WebHit]:
    url = str(url or "").strip()
    if not url.startswith(("http://", "https://")):
        return None
    pub = str(published or "").strip()
    return WU.WebHit(url=url, title=str(title or url).strip()[:300],
                     snippet=" ".join(str(snippet or "").split())[: WU.search_snippet_chars()],
                     provider=provider, rank=rank,
                     published=pub if pub and pub.upper() != "N/A" else None)


def _ranked(hits: List[Optional[WU.WebHit]], limit: int) -> List[WU.WebHit]:
    kept = [h for h in hits if h is not None][:limit]
    for i, h in enumerate(kept, start=1):
        h.rank = i
    return kept


# --- MCP over HTTP ------------------------------------------------------------------------------

def _mcp_text(provider: str, url: str, tool: str, arguments: Dict[str, Any]) -> str:
    """One ``tools/call`` to a hosted MCP server; the text of its first content block."""
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": tool, "arguments": arguments}}
    resp = _post(provider, url, json_body=body,
                 headers={"content-type": "application/json",
                          "accept": "application/json, text/event-stream"})
    return mcp_result_text(provider, resp.text)


def mcp_result_text(provider: str, raw: str) -> str:
    """The text of an MCP answer, sent as JSON or as server-sent events."""
    raw = raw or ""
    if raw.lstrip().startswith("event:") or "\ndata:" in raw or raw.startswith("data:"):
        datas = [line[5:].strip() for line in raw.splitlines() if line.startswith("data:")]
        raw = datas[-1] if datas else ""
    try:
        data = json.loads(raw)
    except ValueError:
        raise ProviderError(provider, "the answer was not JSON") from None
    if data.get("error"):
        message = str((data["error"] or {}).get("message") or data["error"])[:160]
        raise ProviderError(provider, message, _refusal_status(message))
    result = data.get("result") or {}
    texts = [c.get("text") for c in result.get("content") or [] if isinstance(c, dict) and c.get("text")]
    if result.get("isError"):
        message = (texts[0] if texts else "the tool reported an error")[:160]
        raise ProviderError(provider, message, _refusal_status(message))
    return "\n".join(texts)


_RATE_LIMIT_RE = re.compile(r"rate.?limit|quota|too many requests", re.I)


def _refusal_status(message: str) -> Optional[int]:
    """A hosted MCP server says "rate limit" inside a 200 (Parallel's free tier did, live, on the
    second call of 2026-12-05): read as the 429 it is, so the provider is rested."""
    return 429 if _RATE_LIMIT_RE.search(message or "") else None


_BLOCK_RE = re.compile(r"(?m)^Title: ")


def _labelled_blocks(text: str) -> List[Dict[str, str]]:
    """Exa's and Keenable's text answers: blocks of ``Title:``, ``URL:``, other ``Key:`` lines,
    and a body under ``Highlights:`` or ``Snippets:``."""
    out = []
    for block in _BLOCK_RE.split(text or ""):
        if not block.strip():
            continue
        lines = ("Title: " + block).splitlines()
        fields: Dict[str, str] = {}
        body: List[str] = []
        in_body = False
        for line in lines:
            match = re.match(r"^(Title|URL|Published|Author|Acquired|Highlights|Snippets):\s?(.*)$", line)
            if match and not in_body:
                key, value = match.group(1).lower(), match.group(2)
                if key in ("highlights", "snippets"):
                    in_body = True
                    if value:
                        body.append(value)
                else:
                    fields[key] = value
            elif in_body:
                body.append(line)
        fields["body"] = " ".join(line.strip("#-• ").strip() for line in body if line.strip()
                                  and line.strip() != "...")
        out.append(fields)
    return out


# --- providers ----------------------------------------------------------------------------------

def search_tavily(query: str, *, limit: int = 6, recency_days: Optional[int] = None) -> List[WU.WebHit]:
    body: Dict[str, Any] = {"query": query, "max_results": max(1, limit)}
    if recency_days:
        body["days"] = int(recency_days)
        body["topic"] = "news" if recency_days <= 31 else "general"
    resp = _post("tavily", TAVILY_URL, json_body=body,
                 headers={"content-type": "application/json", "accept": "application/json",
                          "x-tavily-access-mode": "keyless"})
    try:
        results = resp.json().get("results") or []
    except ValueError:
        raise ProviderError("tavily", "the answer was not JSON") from None
    return _ranked([_hit("tavily", i, r.get("url"), r.get("title"), r.get("content"),
                         r.get("published_date")) for i, r in enumerate(results, 1)
                    if isinstance(r, dict)], limit)


def search_exa(query: str, *, limit: int = 6, recency_days: Optional[int] = None) -> List[WU.WebHit]:
    text = _mcp_text("exa", EXA_MCP_URL, "web_search_exa", {"query": query, "numResults": max(1, limit)})
    return _ranked([_hit("exa", i, b.get("url"), b.get("title"), b.get("body"), b.get("published"))
                    for i, b in enumerate(_labelled_blocks(text), 1)], limit)


def search_keenable(query: str, *, limit: int = 6, recency_days: Optional[int] = None) -> List[WU.WebHit]:
    text = _mcp_text("keenable", KEENABLE_MCP_URL, "search_web_pages", {"query": query})
    return _ranked([_hit("keenable", i, b.get("url"), b.get("title"), b.get("body"))
                    for i, b in enumerate(_labelled_blocks(text), 1)], limit)


def search_parallel(query: str, *, limit: int = 6, recency_days: Optional[int] = None) -> List[WU.WebHit]:
    text = _mcp_text("parallel", PARALLEL_MCP_URL, "web_search",
                     {"objective": query, "search_queries": [query]})
    try:
        results = json.loads(text).get("results") or []
    except ValueError:
        raise ProviderError("parallel", "the answer was not JSON") from None
    return _ranked([_hit("parallel", i, r.get("url"), r.get("title"),
                         " ".join(r.get("excerpts") or [])[:2000], r.get("publish_date"))
                    for i, r in enumerate(results, 1) if isinstance(r, dict)], limit)


def search_anysearch(query: str, *, limit: int = 6, recency_days: Optional[int] = None) -> List[WU.WebHit]:
    resp = _post("anysearch", ANYSEARCH_URL, json_body={"query": query, "max_results": max(1, limit)},
                 headers={"content-type": "application/json", "accept": "application/json"})
    try:
        data = resp.json()
    except ValueError:
        raise ProviderError("anysearch", "the answer was not JSON") from None
    if data.get("code") not in (0, None):
        raise ProviderError("anysearch", str(data.get("message") or data.get("code"))[:160])
    results = (data.get("data") or {}).get("results") or []
    return _ranked([_hit("anysearch", i, r.get("url"), r.get("title"),
                         r.get("snippet") or r.get("content"), r.get("published_at"))
                    for i, r in enumerate(results, 1) if isinstance(r, dict)], limit)


PROVIDERS: Dict[str, Callable[..., List[WU.WebHit]]] = {
    "tavily": search_tavily,
    "exa": search_exa,
    "keenable": search_keenable,
    "parallel": search_parallel,
    "anysearch": search_anysearch,
}

__all__ = ["COOLDOWN_S", "PROVIDERS", "ProviderError", "forget", "mcp_result_text", "rest", "resting"]
