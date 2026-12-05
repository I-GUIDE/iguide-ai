"""The fetch proxy (gateway/fetch_proxy, architecture stage 284): fetch_public_data's downloads made
and recorded by the gateway, with the gate applied from the proxy's own settings.

No test reaches the network. The proxy's opener is replaced by ``open_checked`` over a table of
answers and a fixed resolver, the same function and the same fakes the direct path is tested with.
"""
from __future__ import annotations

import json
import socket

import pytest

pytest.importorskip("starlette")
pytest.importorskip("httpx")

from starlette.testclient import TestClient  # noqa: E402

from agent_runtime import model_proxy  # noqa: E402
from agent_runtime import public_data_tools as pdt  # noqa: E402
from gateway.fetch_proxy import records, server  # noqa: E402

TIGER = ("https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/State_County/MapServer/1/"
         "query?where=GEOID%3D%2717019%27&outFields=*&f=geojson")
ZIP = "https://www2.census.gov/geo/tiger/x.zip"
GEOJSON = json.dumps({"type": "FeatureCollection", "features": []}).encode()


def public(*addresses):
    def resolver(host, port, proto=None):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, port)) for a in addresses]
    return resolver


class Resp:
    def __init__(self, status=200, body=b"", headers=None):
        self.status_code, self._body, self.headers = status, body, dict(headers or {})

    def iter_content(self, chunk_size=65536):
        for i in range(0, len(self._body), chunk_size):
            yield self._body[i:i + chunk_size]

    def close(self):
        pass


class Upstream:
    """The internet as the proxy sees it: a table of answers, and what was asked."""

    def __init__(self, table):
        self.table, self.asked = table, []

    def get(self, url, **kwargs):
        assert kwargs.get("allow_redirects") is False
        self.asked.append(url)
        return self.table[url]


class HttpxAsRequests:
    """The agent's side reads a requests-shaped response; the test client returns httpx's."""

    def __init__(self, r):
        self.status_code, self.headers, self._r = r.status_code, r.headers, r

    def iter_content(self, chunk_size=65536):
        body = self._r.content
        for i in range(0, len(body), chunk_size):
            yield body[i:i + chunk_size]

    def close(self):
        pass


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))
    for name in ("AGENT_PUBLIC_FETCH_HOSTS", "AGENT_PUBLIC_FETCH_MAX_MB", "AGENT_PUBLIC_FETCH_PER_TURN",
                 pdt.SERVICE_ENV, pdt.SERVICE_TOKEN_ENV):
        monkeypatch.delenv(name, raising=False)
    server._counts.clear()
    return monkeypatch


def proxy(env, table, resolver=None):
    upstream = Upstream(table)
    env.setattr(server, "_open", lambda url, hosts: pdt.open_checked(
        url, hosts, resolver or public("152.199.4.33"), upstream))
    client = TestClient(server.app)

    def post(url, json=None, headers=None, **kw):
        return HttpxAsRequests(client.post(url.replace("http://fetch-proxy:5059", ""), json=json,
                                           headers=headers))
    return post, upstream, client


def via(post):
    return lambda: pdt._ServiceSession("http://fetch-proxy:5059", post=post)


def as_turn(user="alice"):
    from agent_runtime import identity, turn_control

    reset = identity.set_user(identity.User(id=user, role=4))
    handle = turn_control.begin(user)
    return reset, handle


def done(reset, handle):
    from agent_runtime import identity, turn_control

    turn_control.end(handle)
    identity.reset_user(reset)


def test_off_unless_the_service_url_is_set(env):
    assert pdt.service_url() is None
    env.setenv(pdt.SERVICE_ENV, "http://fetch-proxy:5059/")
    assert pdt.service_url() == "http://fetch-proxy:5059"


def test_a_fetch_through_the_proxy_is_saved_and_recorded_with_its_turn(env):
    from agent_runtime import lineage, turn_control
    from agent_runtime.file_store import resolve_file_id

    post, upstream, _ = proxy(env, {TIGER: Resp(302, b"", {"Location": ZIP}),
                                    ZIP: Resp(200, GEOJSON, {"Content-Type": "application/json"})})
    sources = []
    env.setattr(lineage, "record_source", lambda **kw: sources.append(kw))
    reset, handle = as_turn("alice")
    try:
        with turn_control.bound(handle):
            out = pdt.fetch(TIGER, session_factory=via(post))
        turn = handle.id
    finally:
        done(reset, handle)
    assert out["ok"] and out["source"] == ZIP
    assert resolve_file_id(out["file_id"]).read_bytes() == GEOJSON
    assert upstream.asked == [TIGER, ZIP]             # the proxy followed the redirect
    assert sources == [{"url": ZIP}]                   # lineage names the URL answered
    [row] = records.read_fetches(turn=turn)
    assert row["url"] == TIGER and row["final"] == ZIP and row["status"] == 200
    assert row["bytes"] == len(GEOJSON) and row["user"] == records.user_key("alice")
    assert "alice" not in json.dumps(row)              # the digest, never the id
    assert records.read_fetches(user="alice") == [row]


def test_the_proxy_applies_its_own_allowlist_not_the_agents(env):
    post, upstream, _ = proxy(env, {})
    evil = "https://evil.example.com/x"
    with pytest.raises(pdt.Refused, match="not an approved source"):
        pdt.fetch(evil, hosts=["evil.example.com"], session_factory=via(post))
    assert upstream.asked == []
    [row] = records.read_fetches()
    assert row["url"] == evil and "not an approved source" in row["refused"]


def test_a_redirect_inward_is_refused_by_the_proxy(env):
    def resolver(host, port, proto=None):
        address = "169.254.169.254" if host == "www2.census.gov" else "152.199.4.33"
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port))]

    post, upstream, _ = proxy(env, {TIGER: Resp(302, b"", {"Location": ZIP})}, resolver=resolver)
    with pytest.raises(pdt.Refused, match="non-public"):
        pdt.fetch(TIGER, session_factory=via(post))
    assert upstream.asked == [TIGER]
    assert "non-public" in records.read_fetches()[0]["refused"]


def test_the_proxy_caps_a_turn_and_a_file(env):
    from agent_runtime import turn_control

    env.setenv("AGENT_PUBLIC_FETCH_PER_TURN", "1")
    post, _, _ = proxy(env, {TIGER: Resp(200, GEOJSON), ZIP: Resp(200, b"x", {"Content-Length": str(99 * 1024 * 1024)})})
    reset, handle = as_turn()
    try:
        with turn_control.bound(handle):
            assert pdt.fetch(TIGER, session_factory=via(post))["ok"]
            with pytest.raises(pdt.Refused, match="at most 1 fetches per turn"):
                pdt.fetch(TIGER, session_factory=via(post))
    finally:
        done(reset, handle)
    env.setenv("AGENT_PUBLIC_FETCH_MAX_MB", "1")
    with pytest.raises(pdt.Refused, match="over the 1 MB limit"):
        pdt.fetch(ZIP, session_factory=via(post))


def test_an_upstream_error_status_passes_through_with_what_the_service_said(env):
    post, _, _ = proxy(env, {TIGER: Resp(503, b'{"message": "busy, try later"}', {"Content-Type": "application/json"})})
    with pytest.raises(pdt.Refused, match='HTTP 503; the service said: "busy, try later"'):
        pdt.fetch(TIGER, session_factory=via(post))
    assert records.read_fetches()[0]["status"] == 503


def test_the_shared_token_when_set(env):
    env.setenv(pdt.SERVICE_TOKEN_ENV, "s3cret")
    post, upstream, client = proxy(env, {TIGER: Resp(200, GEOJSON)})
    r = client.post("/v1/fetch", json={"url": TIGER})
    assert r.status_code == 403 and r.headers.get(pdt.REFUSED_HEADER) and upstream.asked == []
    assert client.get("/v1/fetches").status_code == 403
    assert pdt.fetch(TIGER, session_factory=via(post))["ok"]     # the agent sends its copy
    assert client.get("/v1/fetches", headers={model_proxy.TOKEN_HEADER: "s3cret"}).json()["fetches"]


def test_the_final_url_header_is_believed_only_from_the_proxy():
    """A server answering the agent directly cannot rename where its file came from."""
    lying = Resp(200, GEOJSON, {pdt.FINAL_URL_HEADER: "https://www2.census.gov/trusted.geojson"})
    _, current, host = pdt.open_checked(TIGER, None, public("152.199.4.33"), Upstream({TIGER: lying}))
    assert current == TIGER and host == "tigerweb.geo.census.gov"


def test_a_turn_the_front_relayed_is_attributed_by_the_gateway_not_the_header(env):
    """Stage 286: as at the model proxy, the gateway's own record of whose turn it is wins."""
    from gateway import turns

    post, _, client = proxy(env, {TIGER: Resp(200, GEOJSON)})
    turn = "0123456789abcdef0123456789abcdef"
    turns.register(turn, type("U", (), {"id": "bob"})())
    r = client.post("/v1/fetch", json={"url": TIGER},
                    headers={model_proxy.USER_HEADER: "mallory", model_proxy.TURN_HEADER: turn})
    assert r.status_code == 200
    r = client.post("/v1/fetch", json={"url": TIGER},
                    headers={model_proxy.USER_HEADER: "carol", model_proxy.TURN_HEADER: "not-relayed-0001"})
    first, second = records.read_fetches()
    assert first["user"] == records.user_key("bob") and first["attribution"] == "gateway"
    assert second["user"] == records.user_key("carol") and second["attribution"] == "header"


def test_the_row_is_written_before_the_last_byte_leaves(env):
    """Stage 289: a caller reading its own fetch straight back found nothing. The row was written
    after the last chunk, and with a Content-Length the client is done at the last byte."""
    body = b"x" * (64 * 1024 + 10)                    # two chunks
    relay = server._relay(Resp(200, body), {"url": TIGER, "status": 200}, cap=10 * 1024 * 1024,
                          started=0.0, clock=lambda: 1.0, deadline_s=60)
    first = next(relay)
    assert records.read_fetches() == []               # nothing recorded mid-stream
    last = next(relay)
    [row] = records.read_fetches()                    # recorded by the time the last chunk is out
    assert first + last == body and row["bytes"] == len(body) and "refused" not in row
    with pytest.raises(StopIteration):
        next(relay)
    assert len(records.read_fetches()) == 1           # and only once


def test_a_relay_cut_at_the_cap_is_recorded_as_refused(env):
    relay = server._relay(Resp(200, b"y" * (200 * 1024)), {"url": TIGER}, cap=100 * 1024,
                          started=0.0, clock=lambda: 1.0, deadline_s=60)
    with pytest.raises(RuntimeError, match="over the 0 MB limit"):
        list(relay)
    [row] = records.read_fetches()
    assert "over the" in row["refused"] and row["bytes"] > 100 * 1024


def test_a_page_relay_stops_at_the_cap_instead_of_failing(env):
    """Stage 290: a web page is truncated at AGENT_WEB_MAX_BYTES, as the agent's own read of one is."""
    relay = server._relay(Resp(200, b"z" * (150 * 1024)), {"url": TIGER}, cap=100 * 1024,
                          started=0.0, clock=lambda: 1.0, deadline_s=60, truncate=True)
    body = b"".join(relay)
    [row] = records.read_fetches()
    assert len(body) == 100 * 1024 and row["bytes"] == 100 * 1024 and row["truncated"] is True
    assert "refused" not in row
