"""A search whose server did not answer is not a search that found nothing (architecture stage 403)."""
from __future__ import annotations

import json

import pytest

from agent_runtime import langchain_granular_tools as tools
from agent_runtime import turn_log
from rag_pipeline.search import agents, failures, keyword, neo4j, opengeodata, semantic, spatial

SECRET = "http://someone:hidden@10.0.0.7:9200"


class Down:
    def search(self, **_):
        raise ConnectionError(f"{SECRET} refused")


class Empty:
    def search(self, **_):
        return {"hits": {"hits": []}}


def down(*_a, **_k):
    raise ConnectionError(f"{SECRET} refused")


@pytest.fixture
def servers(monkeypatch):
    """Servers that answer and have nothing; a test takes one of them down."""
    monkeypatch.setenv("OPENSEARCH_INDEX", "kb")
    monkeypatch.setenv("USE_TEXT2CYPHER", "false")
    monkeypatch.setenv("GOOGLE_MAPS_API_KEY", "x")
    for module in (keyword, semantic, spatial):
        monkeypatch.setattr(module, "_os_client", Empty)
    monkeypatch.setattr(semantic, "get_embedding", lambda q: [0.1])
    monkeypatch.setattr(spatial, "extract_locations_from_query", lambda q: ["Urbana"])
    monkeypatch.setattr(spatial, "get_bounding_box", lambda place: {"type": "polygon", "coordinates": []})
    monkeypatch.setattr(spatial, "_BBOX_CACHE", {})
    monkeypatch.setattr(neo4j, "_neo4j_run", lambda *a, **k: [])
    monkeypatch.setattr(agents, "_neo4j_run", lambda *a, **k: [])
    monkeypatch.setattr(opengeodata, "run_opengeodata", lambda **k: {"assets": [], "count": 0})
    return monkeypatch


def related(q):
    return tools.neo4j_explore_related_nodes_tool("6f1c0a6e-3a34-4a6e-9f7e-1d2f3a4b5c6d")


def by_id(q):
    return tools.neo4j_get_element_by_id_tool("6f1c0a6e-3a34-4a6e-9f7e-1d2f3a4b5c6d")


SEARCHES = {
    "keyword": (tools.keyword_search_tool, [(keyword, "_os_client", Down)], "search server did not answer"),
    "semantic": (tools.semantic_search_tool, [(semantic, "_os_client", Down)], "search server did not answer"),
    "embedding": (tools.semantic_search_tool, [(semantic, "get_embedding", lambda q: None)], "embedding server"),
    "spatial": (tools.spatial_search_tool, [(spatial, "_os_client", Down)], "search server did not answer"),
    "no place": (tools.spatial_search_tool, [(spatial, "extract_locations_from_query", lambda q: [])], "needs a place"),
    "graph": (tools.neo4j_search_tool, [(neo4j, "_neo4j_run", down), (agents, "_neo4j_run", down)], "graph did not answer"),
    "by id": (by_id, [(agents, "_neo4j_run", down)], "graph did not answer"),
    "related": (related, [(agents, "_neo4j_run", down)], "graph did not answer"),
    "open data": (tools.opengeodata_search_tool, [(opengeodata, "run_opengeodata", down)], "open data catalogues failed"),
}


@pytest.mark.parametrize("name", SEARCHES)
def test_a_search_that_found_nothing_and_one_that_could_not_look_are_told_apart(servers, name):
    tool, faults, words = SEARCHES[name]
    said = tool("dams dataset near Urbana")
    assert json.loads(said)["count"] == 0 and "error" not in json.loads(said), said
    assert turn_log.parse_result(said)["ok"]
    for module, attribute, fault in faults:
        servers.setattr(module, attribute, fault)
    said = tool("dams dataset near Urbana")
    body = json.loads(said)
    assert body["count"] == 0 and body["documents"] == []
    assert words in body["error"] and "nothing about what there is" in body["hint"]
    assert "10.0.0.7" not in said and "hidden" not in said          # the kind of the failure, not its text
    assert not turn_log.parse_result(said)["ok"]


def test_what_was_found_is_given_without_a_failure_beside_it(servers):
    servers.setattr(tools, "get_keyword_search_results",
                    lambda q, size: failures.failed("a second server is down") or [{"_id": "a", "_source": {"title": "Dams"}}])
    body = json.loads(tools.keyword_search_tool("dams"))
    assert body["count"] == 1 and "error" not in body


def test_a_catalogue_that_is_down_is_named_and_the_others_are_asked(monkeypatch):
    asked = []
    monkeypatch.setattr(opengeodata, "search_stac", down)
    monkeypatch.setattr(opengeodata, "search_ogc_records", lambda e, **k: asked.append(e) or [])
    monkeypatch.setattr(opengeodata, "search_ckan", down)
    monkeypatch.setattr(opengeodata, "search_cmr_collections", down)
    with failures.listening() as heard:
        opengeodata.discover("dams", providers={"stac": ["https://stac"], "records": ["https://records"],
                                                "ckan": [("https://ckan", None)], "cmr": True})
    assert asked == ["https://records"]
    assert heard == ["the catalogue https://stac did not answer (ConnectionError)",
                     "the catalogue https://ckan did not answer (ConnectionError)",
                     "NASA's catalogue did not answer (ConnectionError)"]


def test_a_place_that_could_not_be_looked_up_is_asked_for_again(monkeypatch):
    """It was remembered as a place that does not exist, until the agent was started again."""
    monkeypatch.setenv("GOOGLE_MAPS_API_KEY", "x")
    monkeypatch.setattr(spatial, "_BBOX_CACHE", {})
    monkeypatch.setattr(spatial, "extract_locations_from_query", lambda q: ["Urbana"])
    here = {"geometry": {"location": {"lat": 40.1, "lng": -88.2}}}
    replies = [spatial.requests.ConnectionError("no route"), {"status": "OVER_QUERY_LIMIT", "results": []},
               {"status": "OK", "results": [here]}]

    class Reply:
        def __init__(self, body): self.body = body
        def raise_for_status(self): pass
        def json(self): return self.body

    def get(*_a, **_k):
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return Reply(reply)

    monkeypatch.setattr(spatial.requests, "get", get)
    for words in ("did not answer (ConnectionError)", "refused (OVER_QUERY_LIMIT)"):
        with failures.listening() as heard:
            assert spatial.resolve_query_bbox("dams near Urbana") is None
        assert heard and words in heard[0]
    with failures.listening() as heard:
        assert spatial.resolve_query_bbox("dams near Urbana")
    assert heard == [] and "urbana" in spatial._BBOX_CACHE


def test_nobody_listens_to_a_search_outside_a_tool():
    failures.failed("a server")                                      # the peers' searches: nothing to do
    with failures.listening() as heard:
        failures.failed("a server")
        failures.failed("a server")
    assert heard == ["a server"]
