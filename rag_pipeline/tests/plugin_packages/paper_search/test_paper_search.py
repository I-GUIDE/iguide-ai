"""paper_search: find papers by title or topic, with their DOIs (architecture stage 275).

Fixtures are the live answers of 2026-12-05, trimmed. No test reaches a network: ``requests.get``
is replaced.
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_runtime.plugins.packages import paper_search as P

DATA = Path(__file__).parent / "data"


class Resp:
    def __init__(self, text, status=200):
        self.text, self.status_code = text, status

    def json(self):
        return json.loads(self.text)


@pytest.fixture
def got(monkeypatch):
    seen, answers = [], {}

    def get(url, params=None, timeout=None, headers=None):
        seen.append(SimpleNamespace(url=url, params=params, headers=headers or {}))
        answer = answers.get(url)
        if isinstance(answer, Exception):
            raise answer
        return answer

    import requests
    monkeypatch.setattr(requests, "get", get)
    return SimpleNamespace(seen=seen, answers=answers)


def _run(**kw):
    return json.loads(P.paper_search(**kw))


def test_openalex_answers_with_each_paper_s_doi_and_open_copy(got):
    got.answers[P.OPENALEX_URL] = Resp((DATA / "openalex.json").read_text(encoding="utf-8"))
    out = _run(query="deep learning rainfall-runoff ungauged basins", limit=2)
    assert out["ok"] and out["index"] == "openalex" and out["count"] == 2 and "fallback" not in out
    first, second = out["papers"]
    assert first["doi"] == "10.1029/2019wr026065" and first["year"] == 2019
    assert first["title"].startswith("Toward Improved Predictions in Ungauged Basins")
    assert second["doi"] == "10.5194/hess-26-1673-2022" and second["open_access"] is True
    assert second["license"] == "cc-by" and second["venue"] == "Hydrology and earth system sciences"
    assert second["authors"] == "Daniel Klotz, Frederik Kratzert, Martin Gauch et al."
    assert got.seen[0].params["search"] == "deep learning rainfall-runoff ungauged basins"
    assert got.seen[0].params["per-page"] == 2


def test_requests_name_no_one(got):
    """AGENTS.md: no user's details in a request to an outside service; no contact address."""
    got.answers[P.OPENALEX_URL] = Resp((DATA / "openalex.json").read_text(encoding="utf-8"))
    _run(query="q")
    sent = json.dumps([s.params for s in got.seen]) + json.dumps([s.headers for s in got.seen])
    assert "mailto" not in sent and "@" not in sent
    assert got.seen[0].headers["User-Agent"] == P.USER_AGENT


def test_openalex_failing_or_empty_hands_over_to_crossref(got):
    import requests
    got.answers[P.OPENALEX_URL] = requests.ConnectionError("boom")
    got.answers[P.CROSSREF_URL] = Resp((DATA / "crossref.json").read_text(encoding="utf-8"))
    out = _run(query="gauged to ungauged india")
    assert out["index"] == "crossref" and out["count"] == 2
    assert out["fallback"] == ["openalex: api.openalex.org could not be reached (ConnectionError)"]
    assert out["papers"][0]["doi"] == "10.22541/au.173801002.25089607/v1" and out["papers"][0]["year"] == 2025
    assert out["papers"][1]["doi"] == "10.1002/9781119951001.ch10"
    assert out["papers"][1]["venue"] == "Rainfall‐Runoff Modelling"
    got.answers[P.OPENALEX_URL] = Resp('{"meta": {"count": 0}, "results": []}')
    out = _run(query="gauged to ungauged india")
    assert out["index"] == "crossref" and out["fallback"] == ["openalex: no works matched"]


def test_nothing_found_says_why_each_index_did_not_answer(got):
    got.answers[P.OPENALEX_URL] = Resp("slow down", status=429)
    got.answers[P.CROSSREF_URL] = Resp('{"message": {"items": []}}')
    out = _run(query="zzz")
    assert out["ok"] is False
    assert "api.openalex.org answered HTTP 429" in out["error"] and "crossref: no works matched" in out["error"]
    assert "exact title" in out["error"]


def test_an_empty_query_is_refused_and_the_limit_is_bounded(got):
    assert _run(query="  ")["ok"] is False and not got.seen
    got.answers[P.OPENALEX_URL] = Resp('{"results": []}')
    got.answers[P.CROSSREF_URL] = Resp('{"message": {"items": []}}')
    _run(query="q", limit=500)
    assert got.seen[0].params["per-page"] == P.MAX_LIMIT and got.seen[1].params["rows"] == P.MAX_LIMIT


def test_an_abstract_is_put_back_in_order_and_cut():
    assert P._abstract({"world": [1], "hello": [0]}) == "hello world"
    long = {f"w{i}": [i] for i in range(200)}
    assert len(P._abstract(long)) == P.ABSTRACT_CHARS + 1 and P._abstract(long).endswith("…")
    assert P._abstract(None) == ""


def test_a_doi_is_bare_and_lower_case():
    assert P.bare_doi("https://doi.org/10.1029/2019WR026065") == "10.1029/2019wr026065"
    assert P.bare_doi("doi:10.5194/X") == "10.5194/x" and P.bare_doi("not a doi") == ""


def test_it_is_in_the_market_and_in_nobody_s_turn_until_installed():
    assert P.PLUGIN.offer == "install" and P.PLUGIN.id == "paper_search"
    tools = P.PLUGIN.tools(None)
    assert [t.name for t in tools] == ["paper_search"]
    assert set(tools[0].args) == {"query", "limit"}


def test_it_is_offered_only_where_papers_are_read_by_doi(monkeypatch):
    """A Market built-in with an open gate adds an install note to every turn's prompt
    (stage 182), so an ungated paper_search changed every default turn. It serves the DOI route,
    and is gated with it."""
    from agent_runtime import plugins

    ctx = plugins.TurnContext(peer="analyze", thread_id="t")
    monkeypatch.delenv("AGENT_PAPER_DOI", raising=False)
    assert P.PLUGIN.when(ctx) is False
    assert "paper_search" not in plugins.with_sections("BASE", ctx)
    monkeypatch.setenv("AGENT_PAPER_DOI", "1")
    assert P.PLUGIN.when(ctx) is True
