"""A plugin's fields of the chat request (stage 151; plugin-system-plan.md, step 4).

Under test: a plugin declares the fields it reads and supplies how to clean and bind them; a bad
name, a field without its functions, a host field and a field two plugins declare are refused at
load; the registry reads only declared fields, binds them for a turn and undoes them, and a raising
plugin costs nothing; the map's own field binds the map's state through it; the gateway front
strips every declared field and forwards what the plugins read, except on a chat-only turn; the
server and the front name no plugin's field.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from agent_runtime import map_control, plugins
from agent_runtime.plugins import Plugin, PluginError, PluginRegistry
from agent_runtime.plugins.manifest import BOTH

ROOT = Path(__file__).resolve().parents[2]


def _viewing(seen=None, name="viewState", pid="views", read=None, bind=None):
    def default_read(body):
        return {name: str(body[name]).upper()} if name in body else {}

    def default_bind(fields):
        if seen is not None:
            seen.append(("bound", dict(fields)))
        return lambda: seen.append(("released", dict(fields))) if seen is not None else None

    return Plugin(id=pid, peers=BOTH, order=1, request_fields=frozenset({name}),
                  read_request=read or default_read, bind_request=bind or default_bind)


@pytest.mark.parametrize("make,match", [
    (lambda: Plugin(id="views", peers=BOTH, order=1, request_fields=frozenset({"view-state"}),
                    read_request=lambda b: {}, bind_request=lambda f: None), "not an identifier"),
    (lambda: Plugin(id="views", peers=BOTH, order=1, request_fields=frozenset({"viewState"})),
     "need read_request and bind_request"),
])
def test_a_bad_declaration_is_refused_at_load(make, match):
    with pytest.raises(PluginError, match=match):
        make()


def test_a_host_field_is_refused():
    with pytest.raises(PluginError, match="host's own request fields"):
        PluginRegistry([_viewing(name="chatOnly")])


def test_a_field_two_plugins_declare_is_refused():
    with pytest.raises(PluginError, match="both declare the request field"):
        PluginRegistry([_viewing(pid="views"), _viewing(pid="other")])


def test_only_declared_fields_are_read_and_a_raise_costs_nothing():
    reg = PluginRegistry([
        _viewing(),
        Plugin(id="noisy", peers=BOTH, order=2, request_fields=frozenset({"noise"}),
               read_request=lambda b: 1 / 0, bind_request=lambda f: None),
        Plugin(id="greedy", peers=BOTH, order=3, request_fields=frozenset({"mine"}),
               read_request=lambda b: {"mine": 1, "chatOnly": True}, bind_request=lambda f: None),
    ])
    body = {"viewState": "a", "noise": 1, "mine": 0, "other": 2}
    assert reg.request_fields() == frozenset({"viewState", "noise", "mine"})
    assert reg.read_request(body) == {"viewState": "A", "mine": 1}


def test_fields_are_bound_for_the_turn_and_released_after():
    seen = []
    reg = PluginRegistry([_viewing(seen)])
    release = reg.bind_request({"viewState": "a"})
    assert seen == [("bound", {"viewState": "A"})]
    release()
    assert seen[-1] == ("released", {"viewState": "A"})


def test_a_bind_or_a_release_that_raises_costs_nothing():
    def bad_release():
        raise RuntimeError("no")

    reg = PluginRegistry([_viewing(pid="views", bind=lambda f: 1 / 0),
                          _viewing(pid="later", name="laterState", bind=lambda f: bad_release)])
    release = reg.bind_request({"viewState": "a", "laterState": "b"})
    release()


def test_the_maps_field_binds_the_maps_state_through_the_registry():
    reg = plugins.registry()
    assert {"mapState", "map_state"} <= reg.request_fields()
    release = reg.bind_request({"mapState": {"layers": [{"id": "l1", "label": "Tracts",
                                                         "geometry": {"type": "Point"}}]}})
    try:
        assert map_control.state() == [{"id": "l1", "label": "Tracts", "kind": "", "visible": True}]
    finally:
        release()
    assert map_control.state() is None
    release = reg.bind_request({"userQuery": "no map state"})
    assert map_control.state() is None
    release()


def test_the_front_strips_every_declared_field_and_forwards_what_plugins_read(monkeypatch):
    from gateway.front import server as front

    reg = PluginRegistry([_viewing()])
    monkeypatch.setattr(plugins, "registry", lambda: reg)
    # The two answers decide_turn reads from the HTTP request.
    monkeypatch.setattr(front.signin, "_service_key_presented", lambda: False)
    monkeypatch.setattr(front.signin, "_request_chat_only", lambda data: False)
    out = front.decide_turn({"userQuery": "q", "viewState": "a"}, None)
    assert out["viewState"] == "A"
    monkeypatch.setattr(front.signin, "_request_chat_only", lambda data: True)
    out = front.decide_turn({"userQuery": "q", "viewState": "a"}, None)
    assert "viewState" not in out and out["chatOnly"] is True


def test_the_server_and_the_front_name_no_plugins_field():
    server = (ROOT / "api" / "server.py").read_text(encoding="utf-8")
    assert "mapState" not in server and "map_control" not in server
    front = (ROOT / "gateway" / "front" / "server.py").read_text(encoding="utf-8")
    code = front.split('"""', 2)[2]       # past the module docstring, which explains the rule
    assert '"mapState"' not in code and "map_control" not in code
