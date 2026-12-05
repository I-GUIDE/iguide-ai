"""Web search and page reads through the gateway's fetch proxy (architecture stage 290).

With ``AGENT_WEB_SERVICE_URL`` set, ``run_web_search`` asks the proxy to run each provider and
``fetch_and_extract`` asks it to fetch each page. The proxy applies web_fetch's own guard from its
environment and records every search and page read by user digest and turn. No test reaches the
network: the proxy's providers and its page opener are replaced.
"""
from __future__ import annotations

import json

import pytest

pytest.importorskip("starlette")
pytest.importorskip("httpx")

from starlette.testclient import TestClient  # noqa: E402

from agent_runtime import model_proxy  # noqa: E402
from gateway.fetch_proxy import records, server  # noqa: E402
from rag_pipeline.search import web as W  # noqa: E402
from rag_pipeline.search import web_fetch as WF  # noqa: E402
from rag_pipeline.search import web_service as WS  # noqa: E402
from rag_pipeline.search import web_utils as WU  # noqa: E402

PAGE = "https://www.census.gov/programs-surveys/geography/about/glossary.html"
HTML = (b"<html><head><title>Glossary</title></head><body><p>A census tract is a small, "
        b"relatively permanent statistical subdivision of a county.</p></body></html>")


class Resp:
    def __init__(self, status=200, body=b"", headers=None):
        self.status_code, self._body, self.headers = status, body, dict(headers or {})

    def iter_content(self, chunk_size=65536):
        for i in range(0, len(self._body), chunk_size):
            yield self._body[i:i + chunk_size]

    def close(self):
        pass


class HttpxAsRequests:
    def __init__(self, r):
        self.status_code, self.headers, self._r = r.status_code, r.headers, r

    def iter_content(self, chunk_size=65536):
        body = self._r.content
        for i in range(0, len(body), chunk_size):
            yield body[i:i + chunk_size]

    def json(self):
        return self._r.json()

    def close(self):
        pass


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))
    for name in (WS.SERVICE_ENV, "AGENT_PUBLIC_FETCH_SERVICE_TOKEN", "AGENT_WEB_PROVIDER",
                 "AGENT_WEB_MAX_SEARCHES_PER_TURN", "AGENT_WEB_MAX_FETCHES_PER_TURN", "AGENT_WEB_ENABLED"):
        monkeypatch.delenv(name, raising=False)
    server._counts.clear()
    WF._CACHE.clear() if hasattr(WF, "_CACHE") else None
    WU.begin_turn()
    return monkeypatch


def wire(env, *, pages=None, providers=None):
    """The proxy app in-process, the agent's client posting to it."""
    client = TestClient(server.app)
    asked = []

    def open_page(url):
        asked.append(url)
        return pages[url], url

    env.setattr(server, "_open_page", open_page)
    # The agent must not fetch a page itself: a regression that bypasses the proxy fails here
    # rather than reaching the network (the proxy's own opener is the stub above).
    env.setattr(WF, "_http_get", lambda *a, **k: pytest.fail("the agent fetched the page itself"))
    env.setattr(server, "_providers", lambda: providers or {})
    env.setenv(WS.SERVICE_ENV, "http://fetch-proxy:5059")

    def post(url, json=None, headers=None, **kw):
        return HttpxAsRequests(client.post(url.replace("http://fetch-proxy:5059", ""), json=json,
                                           headers=headers))
    env.setattr(WS, "_post", post)
    return client, asked


def test_off_unless_the_service_url_is_set(env):
    assert WS.service_url() is None
    env.setenv(WS.SERVICE_ENV, "http://fetch-proxy:5059/")
    assert WS.service_url() == "http://fetch-proxy:5059"


def test_a_page_read_through_the_proxy_is_extracted_and_recorded(env):
    _, asked = wire(env, pages={PAGE: Resp(200, HTML, {"Content-Type": "text/html; charset=utf-8"})})
    env.setattr(WF, "validate_url", lambda url: (url, ["152.199.4.33"]))
    out = WF.fetch_and_extract(PAGE, focus="census tract")
    assert out.get("error") is None, out
    assert "census tract" in out["text"].lower() and out["title"] == "Glossary"
    assert asked == [PAGE]
    [row] = records.read_fetches()
    assert row["kind"] == "web_page" and row["url"] == PAGE and row["status"] == 200
    assert row["bytes"] == len(HTML) and row["host"] == "www.census.gov"


def test_the_proxy_applies_its_own_guard_and_the_agent_reads_the_refusal(env):
    wire(env, pages={})
    env.setattr(WF, "validate_url", lambda url: (url, ["152.199.4.33"]))     # the agent's check passes

    def refuse(url):
        raise WF.BlockedURL(f"refusing {url}: it resolves to 10.0.0.5 (private network)")
    env.setattr(server, "_open_page", refuse)
    out = WF.fetch_and_extract("https://inside.example/admin")
    assert out.get("blocked") is True and "private network" in out["error"]
    [row] = records.read_fetches()
    assert row["kind"] == "web_page" and "private network" in row["refused"]


def test_a_search_runs_its_provider_at_the_proxy_and_is_recorded(env):
    hits = [WU.WebHit(url="https://www.census.gov/glossary", title="Glossary", snippet="census tract",
                      provider="duckduckgo", rank=1),
            WU.WebHit(url="https://en.wikipedia.org/wiki/Census_tract", title="Census tract",
                      snippet="A census tract is", provider="duckduckgo", rank=2)]
    seen = {}

    def ddg(query, *, limit=6, recency_days=None):
        seen.update(query=query, limit=limit)
        return hits
    wire(env, providers={"duckduckgo": ddg})
    env.setattr(W, "search_duckduckgo", lambda *a, **k: pytest.fail("the agent searched itself"))
    out = W.run_web_search("what is a census tract", limit=5)
    assert out.get("error") is None, out
    assert [r["url"] for r in out["results"]] == [h.url for h in hits]
    assert seen["limit"] == 5
    [row] = records.read_fetches()
    assert row["kind"] == "web_search" and row["provider"] == "duckduckgo" and row["results"] == 2
    assert row["urls"] == [h.url for h in hits] and row["query"] == seen["query"]


def test_a_provider_refusal_at_the_proxy_carries_its_status_so_the_chain_rests_it(env):
    class Refused(RuntimeError):
        status = 429

    def tavily(query, **kw):
        raise Refused("rate limited")
    wire(env, providers={"tavily": tavily})
    with pytest.raises(RuntimeError) as exc:
        WS.search("tavily", "census tract", limit=3, recency_days=None)
    assert getattr(exc.value, "status", None) == 429 and "rate limited" in str(exc.value)
    assert "rate limited" in records.read_fetches()[0]["refused"]


def test_the_proxy_caps_a_turns_searches_and_reads(env):
    env.setenv("AGENT_WEB_MAX_SEARCHES_PER_TURN", "1")
    env.setenv("AGENT_WEB_MAX_FETCHES_PER_TURN", "1")
    client, _ = wire(env, pages={PAGE: Resp(200, HTML, {"Content-Type": "text/html"})},
                     providers={"duckduckgo": lambda q, **k: []})
    head = {model_proxy.TURN_HEADER: "turn-0001-abcdef"}
    assert client.post("/v1/web/search", json={"provider": "duckduckgo", "query": "q"}, headers=head).status_code == 200
    r = client.post("/v1/web/search", json={"provider": "duckduckgo", "query": "q"}, headers=head)
    assert r.status_code == 429 and "at most 1 web searches per turn" in r.json()["error"]
    assert client.post("/v1/web/fetch", json={"url": PAGE}, headers=head).status_code == 200
    r = client.post("/v1/web/fetch", json={"url": PAGE}, headers=head)
    assert r.status_code == 429 and "at most 1 page reads per turn" in r.json()["error"]


def test_the_judge_reads_only_public_data_rows(env):
    """Stage 286's judge is about data a turn downloaded; a page read or a search is not that."""
    from gateway import checks

    rows = [{"kind": "web_page", "host": "en.wikipedia.org", "status": 200},
            {"kind": "web_search", "provider": "duckduckgo", "status": 200}]
    facts = checks.TurnFacts(turn_id="t", fetches_known=True, fetches=lambda t: rows)
    assert checks.notes("A census tract is a county subdivision.", facts) == []
    rows.append({"kind": "public_data", "host": "tigerweb.geo.census.gov", "status": 200})
    assert checks.notes("A census tract is a county subdivision.", facts) \
        == [checks.fetched_note(["tigerweb.geo.census.gov"])]


def test_the_public_fetch_row_says_its_kind(env):
    from agent_runtime import public_data_tools as pdt

    env.setattr(server, "_open", lambda url, hosts: (Resp(200, b"{}", {"Content-Type": "application/json"}),
                                                     url, "tigerweb.geo.census.gov"))
    client = TestClient(server.app)
    assert client.post("/v1/fetch", json={"url": "https://tigerweb.geo.census.gov/x"}).status_code == 200
    assert records.read_fetches()[0]["kind"] == "public_data"
    assert pdt  # imported for the env names the proxy shares


def test_with_the_service_unset_nothing_goes_to_it(env):
    env.setattr(WS, "_post", lambda *a, **k: pytest.fail("posted to the proxy"))
    env.setattr(W, "_PROVIDERS", {"duckduckgo": lambda q, **k: []})
    out = W.run_web_search("census tract")
    assert out["count"] == 0
    assert json.dumps(out)
