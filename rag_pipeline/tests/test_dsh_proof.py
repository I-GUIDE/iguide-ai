"""The dsh proof's own guarantees (dsh_proof/, docs/deepseek-harness-evaluation.md).

Three are held offline everywhere: the schema translation dsh's registry accepts, the tenancy rule
(only the gateway can say whose a session is, and a tool runs as that user in that conversation),
and the verifier's one-retry map check. The fourth drives the whole stack — dsh, both plugins, the
tool server, the gateway — against a scripted local model, and skips where the dsh SDK is not
installed (it is not in requirements.txt; see dsh_proof/README.md).
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request

import pytest

from dsh_proof import tool_server as ts


def _tool(name, fn):
    from langchain_core.tools import StructuredTool

    return StructuredTool.from_function(func=fn, name=name, description=f"{name} (test stub)")


# --------------------------------------------------------------------------- schema


def test_optional_becomes_a_single_type_and_stays_out_of_required():
    schema = {
        "type": "object",
        "properties": {
            "area": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None},
            "bbox": {"anyOf": [{"type": "array", "items": {"type": "number"}}, {"type": "null"}]},
            "size": {"type": "integer", "minimum": 1, "title": "Size"},
            "spec": {"$ref": "#/$defs/Spec"},
        },
        "required": ["size"],
        "$defs": {"Spec": {"type": "object", "properties": {"k": {"type": ["string", "null"]}}}},
    }
    out = ts.dsh_schema(schema)
    assert out["properties"]["area"] == {"type": "string"}
    assert out["properties"]["bbox"] == {"type": "array", "items": {"type": "number"}}
    assert out["properties"]["size"] == {"type": "integer"}          # minimum, title dropped
    assert out["properties"]["spec"] == {"type": "object", "properties": {"k": {"type": "string"}}}
    assert out["required"] == ["size"]


def test_every_exposed_tool_translates_into_the_subset_dsh_accepts():
    allowed = ts._CONSTRAINT_KEYS | ts._ANNOTATION_KEYS

    def walk(node):
        assert set(node) <= allowed, set(node) - allowed
        assert not isinstance(node.get("type"), list)
        for child in (node.get("properties") or {}).values():
            walk(child)
        if isinstance(node.get("items"), dict):
            walk(node["items"])

    entries = ts.catalog(ts.build_tools())
    assert [e["name"] for e in entries] == list(ts.EXPOSED)
    for entry in entries:
        walk(entry["parameters"])


# --------------------------------------------------------------------------- tenancy


@pytest.fixture()
def server():
    from agent_runtime import file_store, identity

    def whoami() -> str:
        """Report the caller and conversation this call runs as."""
        return json.dumps({"user": identity.current_user_id(), "session": file_store.current_session()})

    srv = ts.Server(("127.0.0.1", 0), {"whoami": _tool("whoami", whoami)}, "gw", "rt")
    import threading

    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def _post(base, path, body, token):
    req = urllib.request.Request(base + path, data=json.dumps(body).encode(), method="POST",
                                 headers={"Authorization": f"Bearer {token}",
                                          "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read())


def test_only_the_gateway_can_say_whose_a_session_is(server):
    code, _ = _post(server, "/sessions", {"session_id": "s1", "thread_key": "t", "user_id": "mallory"}, "rt")
    assert code == 403
    code, _ = _post(server, "/sessions", {"session_id": "s1", "thread_key": "t", "user_id": "x"}, "nope")
    assert code == 401


def test_a_tool_runs_as_the_registered_user_in_the_registered_conversation(server):
    assert _post(server, "/sessions", {"session_id": "s1", "thread_key": "sess-1@u-abc",
                                       "user_id": "alice", "role": 8}, "gw")[0] == 200
    code, rec = _post(server, "/call/whoami", {"session_id": "s1", "arguments": {}}, "rt")
    assert code == 200
    assert json.loads(rec["content"]) == {"user": "alice", "session": "sess-1@u-abc"}
    # ...and that identity does not leak into the next call on the server's threads.
    assert _post(server, "/sessions", {"session_id": "s2", "thread_key": "sess-2"}, "gw")[0] == 200
    rec = _post(server, "/call/whoami", {"session_id": "s2", "arguments": {}}, "rt")[1]
    assert json.loads(rec["content"]) == {"user": None, "session": "sess-2"}


def test_an_unregistered_session_is_404_and_a_bound_one_cannot_be_rebound(server):
    code, body = _post(server, "/call/whoami", {"session_id": "never", "arguments": {}}, "rt")
    assert (code, body["error"]) == (404, "unknown session")
    _post(server, "/sessions", {"session_id": "s1", "thread_key": "k", "user_id": "alice"}, "gw")
    code, _ = _post(server, "/sessions", {"session_id": "s1", "thread_key": "k", "user_id": "bob"}, "gw")
    assert code == 409


def test_session_ids_follow_the_scoped_key_not_the_raw_thread_id():
    from dsh_proof.gateway import session_id_for

    assert session_id_for("sess-1@u-aaaa") != session_id_for("sess-1@u-bbbb")
    assert session_id_for("sess-1") == session_id_for("sess-1")


# --------------------------------------------------------------------------- verifier

_LAYER = json.dumps({"ok": True, "file_id": "file_0123456789ab", "filename": "x.geojson",
                     "download_url": "/agent/files/file_0123456789ab/download",
                     "map_layer": {"render": "shapes", "url": "/agent/files/file_0123456789ab/download",
                                   "file_id": "file_0123456789ab"}})


def _sess(query, calls=(), chat_only=False, files=("file_aaaaaaaaaaaa",)):
    s = ts.Session(user_id=None, role=None, thread_key="k", chat_only=chat_only,
                   input_file_ids=list(files))
    s.turn = ts.Turn(query=query, calls=[{"name": n, "content": c} for n, c in calls])
    return s


def test_a_map_asked_for_and_not_delivered_steers_once_then_ships():
    s = _sess("Show Champaign County on the map")
    first = ts.verify(s, "Here it is.")
    assert first["steer"].startswith("This turn has no add_map_layer record")
    second = ts.verify(s, "Here it is.")
    assert second.get("exhausted") and "steer" not in second


def test_a_claimed_map_counts_as_asked_and_a_delivered_layer_satisfies_it():
    assert "steer" in ts.verify(_sess("Describe Champaign County"), "It is on the map now.")
    assert ts.verify(_sess("Show it on the map", [("add_map_layer", _LAYER)]), "Done.")["ok"]


def test_like_the_supervisor_it_only_steers_a_conversation_with_attached_files():
    # graph.py retries on `input_file_ids and wants_map and not on_map`. Without the first term
    # the port steered a follow-up whose answer mentioned an earlier turn's layer (cmp1, #4).
    assert ts.verify(_sess("Show it on the map", files=()), "It is on the map.")["ok"]


def test_a_failed_tool_delivers_nothing_and_chat_only_turns_are_never_steered():
    failed = json.dumps({"ok": False, "error": "3 places named Springfield"})
    assert "steer" in ts.verify(_sess("Show Springfield on the map", [("admin_boundary", failed)]), "")
    assert ts.verify(_sess("Show it on the map", chat_only=True), "")["ok"]


# --------------------------------------------------------------------------- whole stack


def test_the_verifier_turns_a_claimed_map_into_a_delivered_layer(tmp_path, monkeypatch):
    """dsh + both plugins + tool server + gateway, against a scripted model on localhost.

    The model first claims a map without calling anything. The verifier plugin must steer it with
    the supervisor's observation, the model then calls add_map_layer (a stub returning a real
    descriptor), and the gateway must emit that layer. Also holds the slim profile: the model is
    offered our tools and nothing of dsh's own.
    """
    pytest.importorskip("deepseek_harness")
    from dsh_proof import gateway as gw_mod
    from dsh_proof.tests.fake_model import FakeModel

    model = FakeModel()
    tools = {"add_map_layer": _tool("add_map_layer", lambda file_id, render="auto": _LAYER)}
    srv = ts.Server(("127.0.0.1", 0), tools, "gw", "rt")
    import threading

    threading.Thread(target=srv.serve_forever, daemon=True).start()
    route = tmp_path / "fake-route.cordis.yml"
    route.write_text(
        "- id: llm-pi-ai\n  config:\n    providers:\n      fake:\n"
        "        api: openai-completions\n"
        f"        baseURL: http://127.0.0.1:{model.port}/v1\n"
        "        apiKeyEnv: FAKE_MODEL_KEY\n"
        "        models:\n          - id: fake-model\n            contextWindow: 65536\n"
        "            reasoningEfforts: false\n")
    monkeypatch.setenv("FAKE_MODEL_KEY", "unused")
    patches = (route, gw_mod.HERE / "dsh" / "slim.cordis.yml", gw_mod.HERE / "dsh" / "iguide.cordis.yml")
    gw = gw_mod.DshGateway(tool_server=f"http://127.0.0.1:{srv.server_address[1]}",
                           gateway_token="gw", runtime_token="rt", dsh_home=str(tmp_path / "home"),
                           work_root=str(tmp_path / "work"), provider="fake", model="fake-model",
                           patches=patches)
    try:
        events = []
        gw.upload("sess-offline", "county.geojson", b'{"type": "FeatureCollection", "features": []}')
        result = gw.turn("Show Champaign County on the map.", "sess-offline",
                         emit=lambda e, d: events.append(e))
    finally:
        gw.close()
        srv.shutdown()
        model.close()

    assert result.finish_reason == "completed"
    assert result.verify_steers == 1
    assert [c["name"] for c in result.tool_calls] == ["add_map_layer"]
    assert len(result.map_layers) == 1 and "map_layer" in events
    assert result.downloads == [{"file_id": "file_0123456789ab", "filename": "x.geojson",
                                 "download_url": "/agent/files/file_0123456789ab/download"}]
    assert result.answer == "The county outline is now a layer on your map."
    offered = {t["function"]["name"] for t in model.requests[0].get("tools", [])}
    assert offered == {"add_map_layer"}


# --------------------------------------------------------------------------- the ported checks


def test_the_supervisors_synthesis_checks_run_around_a_dsh_turn(monkeypatch):
    """checks.run_checked_turn: the dsh turn is the analyze peer, synthesis passes its answer
    through, and the current stack's own pipeline adds the Sources line and runs the audit.

    The gateway is a stub returning one real-shaped admin_boundary record, so the Sources line
    must name the Census (source_catalog), from the record, whatever the answer said.
    """
    from types import SimpleNamespace

    from langchain_core.language_models.fake_chat_models import FakeListChatModel

    from dsh_proof.checks import run_checked_turn

    record = {"name": "admin_boundary", "arguments": {"area": "Champaign", "state": "IL"},
              "ok": True, "content": json.dumps({
                  "ok": True, "level": "county", "source": "Census TIGERweb",
                  "matched": [{"geoid": "17019", "name": "Champaign County"}],
                  "file_id": "file_0123456789ab", "filename": "Champaign_County.geojson",
                  "download_url": "/agent/files/file_0123456789ab/download"})}
    seen = []

    class Gateway:
        def turn(self, text, thread_id, **kw):
            seen.append((text, kw.get("emit_result")))
            return SimpleNamespace(answer="Champaign County (GEOID 17019) is the county asked about.",
                                   records=[record])

    audit = json.dumps({"hallucination_detected": False, "severity": "none", "issues": [],
                        "summary": "supported"})
    llm = FakeListChatModel(responses=[audit] * 20)
    state = run_checked_turn(Gateway(), "Which county is Champaign, Illinois in? Give its GEOID.",
                             "sess-checks", llm=llm, emit=lambda *_: None)
    final = state.get("final_answer") or ""
    assert seen == [("Which county is Champaign, Illinois in? Give its GEOID.", False)]
    assert final.startswith("Champaign County (GEOID 17019)")
    assert "**Sources:**" in final and "Census" in final.split("**Sources:**", 1)[1]
    assert state.get("actions") == ["analyze", "done"]


def test_the_python_loop_gives_the_same_single_map_retry(monkeypatch):
    """python_loop.make_analyze_fn: the control loop's only in-loop check is the one dsh's
    verifier gives — once, with files attached, when a map was asked for and none was drawn."""
    from types import SimpleNamespace

    from agent_runtime import executor_factory
    from dsh_proof import python_loop
    from dsh_proof import tool_server as ts_mod

    runs = []

    class Session:
        def __init__(self):
            self.turn_artifacts = {"tool_calls": [], "tool_results": []}

        def run(self, text):
            runs.append(text)
            first = len(runs) == 1
            arts = {"tool_calls": [] if first else [{"id": "c1", "name": "add_map_layer", "args": {}}],
                    "tool_results": [] if first else [{"tool_call_id": "c1", "name": "add_map_layer",
                                                       "content": _LAYER}]}
            for k in arts:
                self.turn_artifacts[k].extend(arts[k])
            msg = "It is on the map." if first else "Added the layer."
            return SimpleNamespace(resp={"output": msg, "messages": []}, artifacts=arts)

    monkeypatch.setattr(ts_mod, "analyze_tools", lambda files, thread: {})
    monkeypatch.setattr(executor_factory, "build_agent_executor", lambda **kw: object())
    monkeypatch.setattr(executor_factory, "open_peer_session", lambda ex, cfg: Session())
    import agent_runtime.runtime_utils as ru
    monkeypatch.setattr(ru, "extract_final_answer", lambda resp: resp["output"])

    fn = python_loop.make_analyze_fn(llm=None, input_file_ids=["file_aaaaaaaaaaaa"])
    out = fn("Show the county on the map", [], {"thread_id": "t"})
    assert len(runs) == 2 and runs[1].startswith("This turn has no add_map_layer record")
    assert out["on_map"] is True and out["summary"] == "Added the layer."

    runs.clear()
    out = python_loop.make_analyze_fn(llm=None, input_file_ids=[])("Show it on the map", [], {"thread_id": "t"})
    assert len(runs) == 1 and out["on_map"] is False      # no files: no retry, as in the supervisor


def test_a_dsh_turn_that_ended_on_an_error_is_a_failed_peer_not_an_answer():
    """Measured: Lumen's mid-stream "Upstream error" ended dsh turns whose last streamed text
    ("Let me inspect it.") was then scored as the answer. It now takes the supervisor's
    peer-failure path, and the half-written text is not shipped as if it were complete."""
    from types import SimpleNamespace

    from langchain_core.language_models.fake_chat_models import FakeListChatModel

    from dsh_proof.checks import run_checked_turn

    class Gateway:
        def turn(self, text, thread_id, **kw):
            return SimpleNamespace(answer="Let me inspect it.", records=[], finish_reason="error",
                                   error="Upstream error. Please try again.")

    state = run_checked_turn(Gateway(), "Count the crimes per area.", "sess-err",
                             llm=FakeListChatModel(responses=["{}"] * 20), emit=lambda *_: None)
    failures = state.get("peer_failures") or []
    assert any("Upstream error" in str(f.get("error")) for f in failures)
    assert (state.get("final_answer") or "").strip() != "Let me inspect it."


def test_the_dsh_arm_gives_the_checks_the_bound_tool_docs_the_analyze_peer_gives():
    """Without bound_tool_docs the number scan's producer check is skipped and every unsupported
    figure counts as producible, so the turn is sent back instead of the figure being cut.
    Measured: 10 re-grounding passes in 18 tasks for dsh against 6 for the Python loop."""
    from types import SimpleNamespace

    from langchain_core.language_models.fake_chat_models import FakeListChatModel

    from dsh_proof.checks import run_checked_turn

    class Gateway:
        def tool_docs(self):
            return {"admin_boundary": "Look up a US state, county or city BY NAME."}

        def turn(self, text, thread_id, **kw):
            return SimpleNamespace(answer="Done.", records=[], finish_reason="completed")

    state = run_checked_turn(Gateway(), "Which county?", "sess-docs",
                             llm=FakeListChatModel(responses=["{}"] * 20), emit=lambda *_: None)
    # analysis_node lifts them out of the peer result into the state key the producer check
    # reads (state["bound_tool_docs"]).
    assert state["bound_tool_docs"] == {
        "admin_boundary": "Look up a US state, county or city BY NAME."}


def test_the_trimmed_schemas_are_the_dsh_subset_and_smaller_than_langchains():
    from langchain_core.utils.function_calling import convert_to_openai_tool

    from dsh_proof.python_loop import simple_tool_payload

    tools = list(ts.analyze_tools(["file_000000000000"], "t").values())
    trimmed = simple_tool_payload(tools)
    full = [convert_to_openai_tool(t) for t in tools]
    assert [t["function"]["name"] for t in trimmed] == [t["function"]["name"] for t in full]
    assert len(json.dumps(trimmed)) < 0.9 * len(json.dumps(full))
    allowed = ts._CONSTRAINT_KEYS | ts._ANNOTATION_KEYS

    def walk(node):
        assert set(node) <= allowed and not isinstance(node.get("type"), list)
        for child in (node.get("properties") or {}).values():
            walk(child)
        if isinstance(node.get("items"), dict):
            walk(node["items"])

    for t in trimmed:
        walk(t["function"]["parameters"])


def test_the_own_arm_runs_the_framework_loop_with_the_trimmed_schemas_bound(monkeypatch):
    from types import SimpleNamespace

    from agent_runtime import code_loop
    from dsh_proof import python_loop

    bound = {}

    class Session:
        def __init__(self):
            self.tools, self.turn_artifacts, self.checks_handled = [], {"tool_calls": [], "tool_results": []}, set()

        def run(self, text):
            return SimpleNamespace(resp={"output": "ok"}, artifacts={"tool_calls": [], "tool_results": []})

    class LLM:
        def bind_tools(self, payload):
            bound["payload"] = payload
            return self

    opened = {}
    monkeypatch.setattr(ts, "analyze_tools", lambda files, thread: {})
    monkeypatch.setattr(code_loop, "open_session", lambda **kw: opened.update(kw) or Session())
    import agent_runtime.runtime_utils as ru
    monkeypatch.setattr(ru, "extract_final_answer", lambda resp: resp["output"])
    out = python_loop.make_analyze_fn(LLM(), [], loop="own", simple_schemas=True)(
        "Show the county", [], {"thread_id": "t"})
    assert opened["thread_key"] == "t::analysis" and opened["task"] == "Show the county"
    assert bound["payload"] == [] and out["summary"] == "ok"
