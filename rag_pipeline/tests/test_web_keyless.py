"""Keyless search APIs and the fallback chain between providers (architecture stage 273).

Under test:
- each keyless provider reads its own answer shape (recorded from the live services on 2026-12-05,
  trimmed, in ``data/web_keyless/``) into ``WebHit``s, with the request each service expects;
- ``AGENT_WEB_PROVIDER`` names a chain; a provider that fails or answers nothing hands over to the
  next, and the result says which answered and why the others did not;
- a refusal of an anonymous tier (401/402/403/429) rests that provider, and the chain skips it;
- unset, the chain is ``duckduckgo`` alone and the payload is what it was.

No test reaches a network: ``requests.post`` is replaced, and the conftest stubs every provider.
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

import rag_pipeline.search.web as W
import rag_pipeline.search.web_keyless as K
import rag_pipeline.search.web_utils as WU

DATA = Path(__file__).parent / "data" / "web_keyless"


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    for var in ("AGENT_WEB_ENABLED", "AGENT_WEB_MAX_SEARCHES_PER_TURN", "AGENT_WEB_PROVIDER"):
        monkeypatch.delenv(var, raising=False)
    WU.begin_turn()
    K.forget()
    yield
    K.forget()


class Resp:
    def __init__(self, text, status=200):
        self.text, self.status_code = text, status

    def json(self):
        import json
        return json.loads(self.text)


@pytest.fixture
def posted(monkeypatch):
    seen = []
    answers = {}

    def post(url, json=None, headers=None, timeout=None):
        seen.append(SimpleNamespace(url=url, json=json, headers=headers or {}))
        answer = answers.get(url)
        if isinstance(answer, Exception):
            raise answer
        return answer

    import requests
    monkeypatch.setattr(requests, "post", post)
    return SimpleNamespace(seen=seen, answers=answers)


CASES = [
    ("tavily", K.TAVILY_URL, "tavily.json", "https://pubs.usgs.gov/of/2019/1096/ofr20191096.pdf"),
    ("exa", K.EXA_MCP_URL, "exa.sse", "https://usgs.gov/national-hydrography/nhdplus-high-resolution"),
    ("keenable", K.KEENABLE_MCP_URL, "keenable.json", "https://pubs.usgs.gov/publication/sir20255031/full"),
    ("parallel", K.PARALLEL_MCP_URL, "parallel.json", "https://pubs.usgs.gov/publication/sir20255031"),
    ("anysearch", K.ANYSEARCH_URL, "anysearch.json",
     "https://www.usgs.gov/publications/users-guide-national-hydrography-dataset-plus-high-resolution-nhdplus-hr"),
]


@pytest.mark.parametrize("name,url,fixture,first", CASES)
def test_each_provider_reads_its_recorded_answer(posted, name, url, fixture, first):
    posted.answers[url] = Resp((DATA / fixture).read_text(encoding="utf-8"))
    hits = K.PROVIDERS[name]("NHDPlus HR documentation", limit=5)
    assert len(hits) == 2 and hits[0].url == first and [h.rank for h in hits] == [1, 2]
    assert all(h.provider == name and h.title and h.snippet for h in hits)
    assert all(len(h.snippet) <= WU.search_snippet_chars() and "\n" not in h.snippet for h in hits)
    assert posted.seen[0].url == url


def test_each_provider_asks_as_its_service_expects(posted):
    for name, url, fixture, _ in CASES:
        posted.answers[url] = Resp((DATA / fixture).read_text(encoding="utf-8"))
        K.PROVIDERS[name]("q", limit=4)
    by = {s.url: s for s in posted.seen}
    assert by[K.TAVILY_URL].headers["x-tavily-access-mode"] == "keyless"
    assert "authorization" not in {k.lower() for s in posted.seen for k in s.headers}
    assert by[K.EXA_MCP_URL].json["params"] == {"name": "web_search_exa", "arguments": {"query": "q", "numResults": 4}}
    assert by[K.KEENABLE_MCP_URL].json["params"]["name"] == "search_web_pages"
    assert by[K.PARALLEL_MCP_URL].json["params"]["arguments"] == {"objective": "q", "search_queries": ["q"]}
    assert all(by[u].json["method"] == "tools/call" for u in (K.EXA_MCP_URL, K.KEENABLE_MCP_URL, K.PARALLEL_MCP_URL))


def test_an_mcp_error_and_a_non_200_are_provider_errors(posted):
    posted.answers[K.EXA_MCP_URL] = Resp('{"jsonrpc":"2.0","id":1,"error":{"code":-32000,"message":"rate limited"}}')
    with pytest.raises(K.ProviderError, match="rate limited"):
        K.search_exa("q")
    posted.answers[K.TAVILY_URL] = Resp("slow down", status=429)
    with pytest.raises(K.ProviderError) as err:
        K.search_tavily("q")
    assert err.value.status == 429


def _fake(name, n, calls):
    def search(query, *, limit=6, recency_days=None):
        calls.append(name)
        return [WU.WebHit(url=f"https://{name}.example.org/{i}", title=f"Dam safety {i}",
                          snippet="Dam safety in Illinois.", provider=name, rank=i) for i in range(1, n + 1)]
    return search


def _failing(name, calls, status=None):
    def search(query, *, limit=6, recency_days=None):
        calls.append(name)
        raise K.ProviderError(name, f"HTTP {status}" if status else "request failed: ConnectTimeout", status)
    return search


def test_unset_the_chain_is_duckduckgo_alone_and_the_payload_unchanged(monkeypatch):
    calls = []
    monkeypatch.setitem(W._PROVIDERS, "duckduckgo", _fake("duckduckgo", 3, calls))
    assert W.provider_chain() == ["duckduckgo"]
    out = W.run_web_search("dam safety")
    assert calls == ["duckduckgo"] and out["provider"] == "duckduckgo" and "fallback" not in out
    monkeypatch.setitem(W._PROVIDERS, "duckduckgo", _failing("duckduckgo", calls))
    out = W.run_web_search("dam safety")
    assert out["error"].startswith("web search provider unavailable:") and out["provider"] == "duckduckgo"


def test_a_failed_or_empty_provider_hands_over_to_the_next(monkeypatch):
    monkeypatch.setenv("AGENT_WEB_PROVIDER", "tavily, exa ,nonsense,duckduckgo")
    calls = []
    monkeypatch.setitem(W._PROVIDERS, "tavily", _failing("tavily", calls))
    monkeypatch.setitem(W._PROVIDERS, "exa", _fake("exa", 0, calls))
    monkeypatch.setitem(W._PROVIDERS, "duckduckgo", _fake("duckduckgo", 2, calls))
    assert W.provider_chain() == ["tavily", "exa", "duckduckgo"]
    out = W.run_web_search("dam safety")
    assert calls == ["tavily", "exa", "duckduckgo"] and out["provider"] == "duckduckgo" and out["count"] == 2
    assert out["fallback"] == ["tavily: tavily: request failed: ConnectTimeout", "exa: no results"]


def test_a_refused_anonymous_tier_is_rested_and_skipped(monkeypatch):
    monkeypatch.setenv("AGENT_WEB_PROVIDER", "tavily,exa")
    calls = []
    monkeypatch.setitem(W._PROVIDERS, "tavily", _failing("tavily", calls, status=429))
    monkeypatch.setitem(W._PROVIDERS, "exa", _fake("exa", 2, calls))
    W.run_web_search("dam safety")
    W.run_web_search("dam safety")
    assert calls == ["tavily", "exa", "exa"]
    assert K.resting("tavily") is not None and K.resting("exa") is None


def test_every_provider_failing_says_why_each_did(monkeypatch):
    monkeypatch.setenv("AGENT_WEB_PROVIDER", "tavily,duckduckgo")
    calls = []
    monkeypatch.setitem(W._PROVIDERS, "tavily", _failing("tavily", calls, status=500))
    monkeypatch.setitem(W._PROVIDERS, "duckduckgo", _fake("duckduckgo", 0, calls))
    out = W.run_web_search("dam safety")
    assert out["count"] == 0 and out["error"].startswith("every web search provider failed")
    assert "HTTP 500" in out["error"] and "duckduckgo: no results" in out["error"]
    assert K.resting("tavily") is None     # a 500 is an outage, not a refusal


def test_the_suite_reaches_no_keyless_provider():
    """The conftest replaces every provider, the keyless ones included."""
    for name in K.PROVIDERS:
        with pytest.raises(ConnectionError):
            W._PROVIDERS[name]("q")


def test_a_rate_limit_said_inside_an_mcp_answer_rests_the_provider(posted, monkeypatch):
    posted.answers[K.PARALLEL_MCP_URL] = Resp('{"jsonrpc":"2.0","id":1,"result":{"content":[{"type":"text",'
                                              '"text":"You\'ve hit the free-tier rate limit for Parallel MCP."}],'
                                              '"isError":true}}')
    with pytest.raises(K.ProviderError) as err:
        K.search_parallel("q")
    assert err.value.status == 429
    monkeypatch.setenv("AGENT_WEB_PROVIDER", "parallel,exa")
    calls = []
    monkeypatch.setitem(W._PROVIDERS, "exa", _fake("exa", 1, calls))
    monkeypatch.setitem(W._PROVIDERS, "parallel", K.search_parallel)
    W.run_web_search("dam safety")
    assert K.resting("parallel") is not None and calls == ["exa"]


def test_the_deployment_s_chain_names_only_known_providers():
    """docker-compose.yml sets the maintainer's chain (2026-12-05). A misspelt name would be dropped
    without a word by ``provider_chain``, so the file is held to the providers that exist."""
    import re

    text = (Path(__file__).resolve().parents[2] / "docker-compose.yml").read_text(encoding="utf-8")
    m = re.search(r"AGENT_WEB_PROVIDER=\$\{AGENT_WEB_PROVIDER:-([^}]+)\}", text)
    assert m, "docker-compose.yml no longer sets the web search chain"
    names = m.group(1).split(",")
    assert names == ["duckduckgo", "exa", "keenable", "anysearch", "parallel", "tavily"]
    assert set(names) <= set(W._PROVIDERS)
