"""A dataset loaded from a link comes from where it may, whole, in time and under a name of its own (stage 401)."""
import json
from types import SimpleNamespace

import pytest

from agent_runtime import staging, turn_control
from agent_runtime.staging import StagingError, stage_object, stage_url, staged_inputs
from extractors import sources
from rag_pipeline.search import web_fetch

PUBLIC, INSIDE = "93.184.216.34", "10.0.0.5"


class Answer:
    def __init__(self, body=b"a,b\n1,2\n", status=200, to=None, peer=PUBLIC, parts=None, broken=False):
        self.status_code, self.peer, self.broken, self.closed = status, peer, broken, False
        self.headers = {"Content-Type": "text/csv", **({"Location": to} if to else {})}
        self.parts = parts or [body]

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        self.closed = True

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def iter_content(self, chunk_size):
        yield from self.parts
        if self.broken:
            raise ConnectionError("the server went away")


@pytest.fixture
def web(tmp_path, monkeypatch):
    """``answers`` by URL, ``asked`` in the order of the requests, and ``where`` each host is."""
    monkeypatch.setenv("AGENT_CODE_EXEC_WORK_ROOT", str(tmp_path / "work"))
    for name in ("AGENT_STAGING_ALLOW_PRIVATE", *web_fetch._INTERNAL_URL_ENV_VARS):
        monkeypatch.delenv(name, raising=False)
    web = SimpleNamespace(answers={}, asked=[], where={})

    def get(url, *, allow_redirects, **_):
        assert allow_redirects is False, "requests would follow a redirect without asking"
        web.asked.append(url)
        return web.answers[url]

    monkeypatch.setattr(web_fetch, "fetch_session", lambda: SimpleNamespace(get=get, headers={}))
    monkeypatch.setattr(web_fetch, "_peer_address", lambda answer: answer.peer)
    monkeypatch.setattr(staging, "_addresses_for", lambda host: [web.where.get(host, PUBLIC)])
    return web


def inputs():
    return staging.inputs_dir("s")


def names():
    return sorted(p.name for p in inputs().iterdir())


def refused(url, kind):
    with pytest.raises(StagingError) as said:
        stage_url(url, "s")
    assert said.value.kind == kind, said.value
    return str(said.value)


def test_a_link_that_leads_on_is_followed(web):
    web.answers = {"https://doi.example/1": Answer(status=302, to="/2"),
                   "https://doi.example/2": Answer(status=301, to="https://data.example/roads.csv"),
                   "https://data.example/roads.csv": Answer(b"id\n7\n")}
    stage_url("https://doi.example/1", "s", filename="roads.csv")
    assert (inputs() / "roads.csv").read_text() == "id\n7\n"
    assert web.answers["https://doi.example/1"].closed


@pytest.mark.parametrize("to", ["http://inside.example/x", "ftp://data.example/x"])
def test_it_is_not_followed_to_where_the_first_link_may_not_go(web, to):
    web.where["inside.example"] = INSIDE
    web.answers = {"https://data.example/x": Answer(status=302, to=to)}
    refused("https://data.example/x", "scheme" if to.startswith("ftp") else "blocked")
    assert web.asked == ["https://data.example/x"], "the second address was never asked"
    assert names() == []


def test_a_name_that_leads_elsewhere_when_the_connection_is_made(web):
    web.answers = {"https://data.example/x": Answer(peer=INSIDE)}
    refused("https://data.example/x", "blocked")
    assert names() == []


def test_a_link_that_leads_round_in_circles_ends(web):
    web.answers = {"https://data.example/x": Answer(status=302, to="/x")}
    assert "more than 10" in refused("https://data.example/x", "network")
    assert len(web.asked) == 11


def test_the_deployments_own_services_are_refused_and_its_object_store_is_not(web, monkeypatch):
    monkeypatch.setenv("MCP_SERVER_URL", f"http://{PUBLIC}:8000")
    monkeypatch.setenv("MINIO_ENDPOINT", "https://storage.example")
    web.where = {"other-name.example": PUBLIC, "storage.example": "93.184.216.35"}
    monkeypatch.setattr(web_fetch, "_resolved_denied_ips", lambda hosts: frozenset(web.where[h] for h in hosts))
    assert "own services" in refused("https://other-name.example/x", "blocked")
    web.answers = {"https://storage.example/roads.csv": Answer(peer="93.184.216.35")}
    assert stage_url("https://storage.example/roads.csv", "s")["filename"] == "roads.csv"


def test_a_download_that_breaks_off_leaves_the_file_that_was_there(web):
    url = "https://data.example/roads.csv"
    web.answers[url] = Answer(b"whole")
    stage_url(url, "s")
    web.answers[url] = Answer(b"ha", broken=True)
    refused(url, "network")
    assert (inputs() / "roads.csv").read_text() == "whole" and names() == ["roads.csv"]


def test_one_that_is_too_large_says_how_to_go_on(web, monkeypatch):
    monkeypatch.setattr(sources, "MAX_BYTES", 5)
    web.answers = {"https://data.example/x.csv": Answer(b"123456")}
    assert "attach it" in refused("https://data.example/x.csv", "too_large")
    assert names() == []


def test_one_that_takes_too_long_is_given_up(web, monkeypatch):
    clock = iter(range(0, 10_000, 100))
    monkeypatch.setattr(staging.time, "monotonic", lambda: next(clock))
    web.answers = {"https://data.example/x.csv": Answer(parts=[b"1"] * 50)}
    refused("https://data.example/x.csv", "too_slow")
    assert names() == []


def test_stop_ends_a_download(web):
    handle = turn_control.begin(None)

    def parts():
        yield b"1"
        turn_control.request_cancel(handle.id, None)
        yield b"2"
        raise AssertionError("it read on after Stop")

    web.answers = {"https://data.example/x.csv": Answer(parts=parts())}
    try:
        with turn_control.bound(handle), pytest.raises(turn_control.TurnCancelled):
            stage_url("https://data.example/x.csv", "s")
    finally:
        turn_control.end(handle)
    assert names() == []


def test_two_links_that_end_alike_are_two_files(web):
    layer = "https://gis.example/MapServer/{}/query?f=geojson"
    web.answers = {layer.format(n): Answer(str(n).encode()) for n in (1, 2)}
    first, second, again = (stage_url(layer.format(n), "s") for n in (1, 2, 1))
    assert [r["filename"] for r in (first, second, again)] == ["query", "query-2", "query"]
    assert (inputs() / "query").read_text() == "1" and (inputs() / "query-2").read_text() == "2"
    (inputs() / "roads.csv").write_text("written by code")
    web.answers["https://data.example/roads.csv"] = Answer()
    assert stage_url("https://data.example/roads.csv", "s")["staged_path"] == "/work/inputs/roads-2.csv"


def test_a_name_that_was_asked_for_is_the_name(web):
    web.answers = {f"https://data.example/{n}": Answer(str(n).encode()) for n in (1, 2)}
    for n in (1, 2):
        assert stage_url(f"https://data.example/{n}", "s", filename="a.csv")["filename"] == "a.csv"
    assert (inputs() / "a.csv").read_text() == "2"


class Store:
    def __init__(self, size):
        self.size, self.loaded = size, []

    def head_object(self, Bucket, Key):
        return {"ContentLength": self.size}

    def download_file(self, bucket, key, dest):
        self.loaded.append(key)
        with open(dest, "wb") as fh:
            fh.write(key.encode())


def test_a_deposited_dataset_has_a_limit_too(web, monkeypatch):
    store = Store(600_000_000)
    monkeypatch.setattr(sources, "_s3_client", lambda: store)
    with pytest.raises(StagingError) as said:
        stage_object("iguide", "a/roads.csv", "s")
    assert said.value.kind == "too_large" and "600 MB" in str(said.value) and store.loaded == []
    store.size = 10
    assert stage_object("iguide", "a/roads.csv", "s")["filename"] == "roads.csv"
    second = stage_object("iguide", "b/roads.csv", "s")
    assert second["filename"] == "roads-2.csv" and second["bytes"] == len("b/roads.csv")


def test_the_model_is_not_told_where_the_file_lies_on_the_server(web):
    from agent_runtime.langchain_granular_tools import list_staged_inputs_tool, stage_url_tool

    web.answers = {"https://data.example/x.csv": Answer()}
    said = json.loads(stage_url_tool("https://data.example/x.csv", "s"))
    assert said["ok"] and said["staged_path"] == "/work/inputs/x.csv"
    assert "host_path" in staged_inputs("s")[0]
    assert "host_path" not in said and "host_path" not in json.loads(list_staged_inputs_tool("s"))["inputs"][0]
