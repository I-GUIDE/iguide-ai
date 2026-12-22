"""The single loop as a runtime, behind ``AGENT_LOOP=single`` (stage 109).

One loop in place of the decider and the three peers, inside the same supervisor graph, so
every check after the answer is written is the one the peers' answers get.
"""
import json
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage

from agent_runtime import single_loop, turn_log


@pytest.fixture(autouse=True)
def _no_inherited_choice(monkeypatch):
    monkeypatch.delenv("AGENT_LOOP", raising=False)
    monkeypatch.delenv("AGENT_LOOP_TRIMMED_SCHEMAS", raising=False)
    token = single_loop.set_requested(None)
    yield
    single_loop.reset_requested(token)


# --- what it binds ----------------------------------------------------------------------------

@pytest.mark.parametrize("flag,expected", [
    ("1", {"stage_element", "stage_url", "list_staged_inputs"}), ("0", set())])
def test_it_can_load_a_dataset_that_a_search_found(monkeypatch, flag, expected):
    """The staging tools are the only way a platform dataset's file reaches the sandbox. Only the
    code peer binds them, so from stage 167, when this loop became the default, a turn could find
    a dataset and had no tool to open it (stage 336)."""
    from agent_runtime import plugins

    monkeypatch.setenv("AGENT_EXTRACTION", flag)
    staging = {"stage_element", "stage_url", "list_staged_inputs"}

    def bound(**handles):
        turn = plugins.TurnContext(peer="analyze", thread_id="t", code_exec=True, handles=handles)
        return [t.name for t in plugins.registry().resolve_tools(
            turn, exclude=single_loop.EXCLUDED_PLUGINS)]

    names = bound(single_loop=True)
    assert staging & set(names) == expected
    assert len(names) == len(set(names)), "a tool is bound twice"
    assert not staging & set(bound()), "the frozen analyze peer binds what it always did"


# --- which loop a turn runs on ----------------------------------------------------------------

def test_the_single_loop_is_the_default():
    """Stage 167: the default since 2026-12-02. The peers stay selectable."""
    assert single_loop.DEFAULT == single_loop.SINGLE
    assert single_loop.selected() is True


@pytest.mark.parametrize("env,expected", [("single", True), ("peers", False), ("SINGLE", True),
                                          ("", True)])
def test_the_deployment_chooses(monkeypatch, env, expected):
    monkeypatch.setenv("AGENT_LOOP", env)
    assert single_loop.selected() is expected


def test_a_misspelt_loop_raises_instead_of_running_the_default(monkeypatch):
    # A comparison whose second arm quietly ran the first would report two equal arms.
    monkeypatch.setenv("AGENT_LOOP", "singel")
    with pytest.raises(ValueError, match="singel"):
        single_loop.selected()


@pytest.mark.parametrize("body,expected", [
    ({"agentLoop": "single"}, "single"), ({"agent_loop": "peers"}, "peers"), ({}, None),
    ({"agentLoop": "both"}, None), ({"agentLoop": None}, None),
])
def test_a_request_may_choose_and_a_bad_value_is_ignored(body, expected):
    assert single_loop.requested(body) == expected


def test_the_request_wins_over_the_deployment(monkeypatch):
    monkeypatch.setenv("AGENT_LOOP", "single")
    token = single_loop.set_requested("peers")
    try:
        assert single_loop.selected() is False
    finally:
        single_loop.reset_requested(token)
    token = single_loop.set_requested("single")
    monkeypatch.setenv("AGENT_LOOP", "peers")
    try:
        assert single_loop.selected() is True
    finally:
        single_loop.reset_requested(token)


# --- the orchestration takes the single loop when it is selected ------------------------------

def _cfg():
    return SimpleNamespace(llm=object(), thread_id="t-1", code_peer=None, skill_roots=None,
                           tool_strategy="granular", include_mcp_tools=False, mcp_modules=None,
                           enabled_search_methods=None, code_exec=False, input_file_ids=["file_a"],
                           code_peer_model=None, unified_peer=None)


def _orchestrate(monkeypatch):
    import agent_runtime.supervisor.graph as graph
    from agent_runtime.supervisor.orchestration import run_supervisor_orchestration

    seen = {}

    def fake_run(query, **kwargs):
        seen.update(kwargs, query=query)
        return {"final_answer": "ok", "audit": {}}

    monkeypatch.setattr(graph, "run_supervisor", lambda query, **kw: fake_run(query, via="graph", **kw))
    # The single loop's turn is a plain walk over the graph's nodes since stage 196.
    monkeypatch.setattr(graph, "run_single_loop", lambda query, **kw: fake_run(query, via="plain", **kw))
    out = run_supervisor_orchestration("q", [("human", "earlier")], _cfg())
    assert out["final_answer"] == "ok"
    return seen


def test_under_the_flag_one_loop_replaces_the_decider_and_the_peers(monkeypatch):
    monkeypatch.setenv("AGENT_LOOP", "single")
    seen = _orchestrate(monkeypatch)
    assert seen["via"] == "plain", "no compiled graph for the single loop (stage 196)"
    assert seen["decide_fn"] is single_loop.decide
    assert seen["unified_peer"] is True
    assert seen["search_fn"]("q", {}) == []
    assert seen["code_fn"]("q", [], {})["executed"] is False
    assert seen["chat_history"] == [("human", "earlier")], "the checks need the earlier answers"
    assert seen["thread_id"] == "t-1"


def test_with_the_peers_chosen_nothing_changes(monkeypatch):
    """The peers, selected with AGENT_LOOP=peers since the single loop became the default (stage
    167), run as they always did."""
    monkeypatch.setenv("AGENT_LOOP", "peers")
    seen = _orchestrate(monkeypatch)
    assert seen["via"] == "graph", "the frozen peers stay on the graph"
    assert seen["decide_fn"] is not single_loop.decide
    assert seen.get("unified_peer") is None
    assert "synthesize_fn" not in seen


# --- the route, the persona, who writes -------------------------------------------------------

def test_the_route_is_the_loop_once_then_done():
    assert single_loop.decide({"actions": []}) == "analyze"
    assert single_loop.decide({}) == "analyze"
    assert single_loop.decide({"actions": ["analyze"]}) == "done"


def test_the_persona_is_the_analyze_prompt_made_true_for_one_loop():
    from agent_runtime.supervisor.prompts import ANALYSIS_WORKFLOW_PROMPT, PERFORMANCE_RULE

    text = single_loop.persona()
    assert "request_capability" not in text, "there is no supervisor to ask"
    assert "a separate step composes" not in text
    assert "Your final message is the answer the user reads" in text
    assert PERFORMANCE_RULE in text and "DISTANCES ARE METRIC" in text
    assert text.endswith(single_loop.CANNOT_ANSWER_RULE + single_loop.EARLIER_WORK_RULE)
    assert "request_capability" in ANALYSIS_WORKFLOW_PROMPT   # the sentence being removed exists


def test_a_chat_only_turn_tells_the_loop_there_is_no_map():
    """The loop writes the answer, so it gets the note the peers' answer writer gets. On the
    prototype server the map tools were withheld and the answer still said "shown on the map"."""
    from agent_runtime import client_profile

    assert client_profile.CHAT_ONLY_NOTE not in single_loop.persona()
    token = client_profile.set_chat_only(True)
    try:
        text = single_loop.persona()
    finally:
        client_profile.reset_chat_only(token)
    assert client_profile.CHAT_ONLY_NOTE in text
    assert single_loop.CANNOT_ANSWER_RULE + single_loop.EARLIER_WORK_RULE in text
    assert client_profile.CHAT_ONLY_NOTE not in single_loop.persona()


def _results(*names):
    return {"summary": "the loop's own account", "tool_calls": [{"name": n} for n in names]}


@pytest.mark.parametrize("names,expected", [
    (("keyword_search", "semantic_search"), True), (("web_search", "web_fetch"), True),
    (("kb_method_search",), True), (("keyword_search", "execute_code"), False),
    (("admin_boundary",), False), ((), False),
])
def test_a_turn_that_only_looked_things_up(names, expected):
    assert single_loop._retrieval_only(_results(*names)) is expected


def _synthesize(monkeypatch, analysis_results, evidence):
    import agent_runtime.supervisor.graph as graph

    monkeypatch.setattr(graph, "default_synthesize_fn",
                        lambda llm=None, **_: (lambda *a, **k: "WRITTEN BY THE ANSWER WRITER"))
    return single_loop.make_synthesize_fn(object())("q", evidence, analysis_results, None, [], None)


def test_the_loops_last_message_is_the_answer_when_it_computed(monkeypatch):
    docs = [{"title": "a dataset"}]
    assert _synthesize(monkeypatch, _results("keyword_search", "execute_code"), docs) \
        == "the loop's own account"
    assert _synthesize(monkeypatch, _results("admin_boundary"), []) == "the loop's own account"
    # No tool at all: a conversational reply is the loop's too.
    assert _synthesize(monkeypatch, _results(), []) == "the loop's own account"


def test_a_retrieval_only_turn_is_written_by_the_answer_writer(monkeypatch):
    # Citing a knowledge element as a titled link is a contract with the platform's frontend.
    docs = [{"title": "a dataset", "url": "https://example.org/d"}]
    assert _synthesize(monkeypatch, _results("keyword_search"), docs) == "WRITTEN BY THE ANSWER WRITER"
    # Retrieval that found nothing: the loop's own account of that stands.
    assert _synthesize(monkeypatch, _results("keyword_search"), []) == "the loop's own account"


def _ran(name, content):
    return {"name": name, "tool_call_id": f"c-{name}", "content": json.dumps(content)}


def test_a_failed_call_does_not_make_the_turn_one_that_computed(monkeypatch):
    """Stage 159, K01 on the prototype server: six searches, then an execute_code that failed to
    start, and the loop's working note shipped as the answer."""
    failed = {**_results("keyword_search", "execute_code"), "tool_results": [
        _ran("keyword_search", {"results": [{"title": "Harvey flood extent"}]}),
        _ran("execute_code", {"ok": False, "error": "failed to connect to the docker API"})]}
    assert single_loop._retrieval_only(failed)
    docs = [{"title": "Harvey flood extent", "url": "https://platform.i-guide.io/datasets/x"}]
    assert _synthesize(monkeypatch, failed, docs) == "WRITTEN BY THE ANSWER WRITER"
    worked = {**failed, "tool_results": [failed["tool_results"][0],
                                         _ran("execute_code", {"ok": True, "stdout": "12 rows"})]}
    assert not single_loop._retrieval_only(worked)
    assert _synthesize(monkeypatch, worked, docs) == "the loop's own account"
    # Nothing looked up, one failed call: the loop's account of the failure stands.
    only_failed = {**_results("execute_code"), "tool_results": [failed["tool_results"][1]]}
    assert not single_loop._retrieval_only(only_failed)


def test_the_answer_writer_gets_the_evidence_and_not_the_loops_draft(monkeypatch):
    """Stage 159, K04 on the prototype server: handed 38 linked documents and the loop's draft of
    bold titles, the writer followed the draft and cited no link."""
    import agent_runtime.supervisor.graph as graph

    seen = []
    monkeypatch.setattr(graph, "default_synthesize_fn",
                        lambda llm=None, **_: (lambda *a, **k: seen.append(a) or "written"))
    docs = [{"title": "Intro to GIS", "url": "https://platform.i-guide.io/oers/y"}]
    synth = single_loop.make_synthesize_fn(object())
    assert synth("q", docs, _results("semantic_search"), None, [], None) == "written"
    assert seen[-1][1] == docs and seen[-1][2] is None
    # A loop that left no text: the writer still gets the record, which is all there is.
    synth("q", [], {"summary": "", "tool_calls": [{"name": "admin_boundary"}]}, None, [], None)
    assert seen[-1][2] == {"summary": "", "tool_calls": [{"name": "admin_boundary"}]}


def _doc(source, i, title):
    return {"source": source, "score": 10 - i, "title": title, "contents": title,
            "url": f"https://example.org/{source}/{i}"}


def test_the_writer_reads_every_search_s_top_and_web_pages_last(monkeypatch):
    """Stages 162 to 165, K07 and K01 on the prototype server. In search order the writer's places
    went to one catalogue's records; under the LLM reranker to web pages; sorted by rare subject
    terms to incidental mentions. Fused by rank, each search's top comes first, web pages follow
    the platform's evidence when it covers the question, and the writer reads 24 documents. The
    turn's evidence keeps its order; 24 or fewer are not touched."""
    import agent_runtime.supervisor.graph as graph

    seen, built = [], []
    monkeypatch.setattr(graph, "default_synthesize_fn",
                        lambda llm=None, **kw: built.append(kw) or (lambda *a, **k: seen.append(a) or "written"))
    ogd = [_doc("opengeodata", i, f"New York heat record {i}") for i in range(12)]
    kb = [_doc("keyword", i, f"Chicago heat element {i}") for i in range(12)]
    web = [_doc("web", i, f"Chicago heat web page {i}") for i in range(4)]
    evidence = ogd + web + kb
    synth = single_loop.make_synthesize_fn(object())
    assert {"evidence_limit": 24, "evidence_max_chars": 1200} in built
    synth("extreme heat in Chicago", evidence, _results("keyword_search"), None, [], None)
    got = [d["title"] for d in seen[-1][1]]
    assert got[:4] == ["New York heat record 0", "Chicago heat element 0",
                       "New York heat record 1", "Chicago heat element 1"]
    assert all("web page" in t for t in got[-4:]) and len(got) == len(evidence)
    assert evidence[0]["title"] == "New York heat record 0" and evidence[12]["source"] == "web"
    synth("q", evidence[:24], _results("keyword_search"), None, [], None)
    assert seen[-1][1] == evidence[:24]
    # The platform's evidence says nothing on the subject: the web competes on rank, as when the
    # peers' search node falls back to it.
    off = [_doc("keyword", i, f"Soil moisture {i}") for i in range(24)]
    synth("piano transcription notebooks", off + web, _results("keyword_search"), None, [], None)
    assert "web page" in seen[-1][1][1]["title"]


def test_the_peers_writer_still_reads_eight_documents(monkeypatch):
    from agent_runtime.supervisor import evidence_subgraph, graph

    seen = []
    monkeypatch.setattr(graph, "_format_documents",
                        lambda docs, **k: seen.append(k) or "docs", raising=False)
    monkeypatch.setattr(evidence_subgraph, "_format_documents",
                        lambda docs, **k: seen.append(k) or "docs")
    graph.default_synthesize_fn(lambda prompt: "answer")("q", [{"title": "x"}], None, None)
    assert seen[-1] == {"limit": 8, "max_chars": 2500}


def test_reading_back_a_saved_search_result_is_a_lookup():
    """Stage 164, K01 on the prototype server: seven searches, then execute_code printing the
    saved OpenGeoData result, which worked; the working note shipped as the answer."""
    saved = "file_cba89c2a3018"
    calls = [{"name": "opengeodata_search", "id": "c1", "args": {"query": "flood Houston"}},
             {"name": "execute_code", "id": "c2",
              "args": {"code": f"print(open('{saved}').read()[:8000])"}}]
    results = [_ran("opengeodata_search", {"results": [{"title": "Harvey"}]}) | {"tool_call_id": "c1"},
               _ran("execute_code", {"ok": True, "stdout": "Harvey ..."}) | {"tool_call_id": "c2"}]
    turn = {"summary": "Let me compile the findings.", "tool_calls": calls, "tool_results": results,
            "saved_results": [saved]}
    assert single_loop._retrieval_only(turn)
    # Not a read-back: the file was not one this turn saved, or the run wrote a file of its own.
    assert not single_loop._retrieval_only({**turn, "saved_results": []})
    wrote = [results[0], _ran("execute_code", {"ok": True, "file_id": "file_0123456789ab"})
             | {"tool_call_id": "c2"}]
    assert not single_loop._retrieval_only({**turn, "tool_results": wrote})
    other = [calls[0], {"name": "execute_code", "id": "c2",
                        "args": {"code": f"open('{saved}'); open('file_aaaaaaaaaaaa')"}}]
    assert not single_loop._retrieval_only({**turn, "tool_calls": other})
    read_tool = [calls[0], {"name": "read_text_file", "id": "c2", "args": {"path": saved}}]
    assert single_loop._retrieval_only({**turn, "tool_calls": read_tool})


def test_a_read_back_s_own_saved_program_and_printed_ids_are_not_files_it_made():
    """Stage 166, K01.t1 on the prototype server: every execute_code result lists the run's own
    program as an artifact (kind "source"), so stage 164's check counted every read-back as
    computing. A file id the read-back PRINTS is not a file it made either."""
    saved = "file_e520def3c2a0"
    call = {"name": "execute_code", "id": "c2", "args": {"code": f"print(open('{saved}').read())"}}
    result = {"name": "execute_code", "tool_call_id": "c2", "content": json.dumps({
        "ok": True, "stdout": "... see file_aaaaaaaaaaaa in the listing ...", "installed": [],
        "artifacts": [{"file_id": "file_50ed76364af3", "filename": "read_results.py", "kind": "source"}]})}
    turn = {"summary": "Let me compile.", "saved_results": [saved],
            "tool_calls": [{"name": "keyword_search", "id": "c1", "args": {"query": "q"}}, call],
            "tool_results": [{"name": "keyword_search", "tool_call_id": "c1", "content": "{}"}, result]}
    assert single_loop._retrieval_only(turn)
    wrote = json.loads(result["content"])
    wrote["artifacts"].append({"file_id": "file_0123456789ab", "filename": "harvey.geojson"})
    turn["tool_results"][1] = {**result, "content": json.dumps(wrote)}
    assert not single_loop._retrieval_only(turn)


def test_the_session_records_the_long_results_it_saved(monkeypatch):
    from langchain_core.messages import ToolMessage

    from agent_runtime import code_loop, file_store

    monkeypatch.setattr(code_loop, "inline_chars", lambda: 100)
    monkeypatch.setattr(file_store, "create_output_file",
                        lambda name, content: {"file_id": "file_feedfacecafe", "filename": name})
    session = code_loop.OwnPeerSession(_Model(), [], "system", None)
    session._clip(ToolMessage(content="x" * 500, tool_call_id="t1", name="keyword_search"))
    assert session.saved_results == {"file_feedfacecafe"}


def test_a_loop_that_left_no_text_falls_back_to_the_answer_writer(monkeypatch):
    assert _synthesize(monkeypatch, {"summary": "  ", "tool_calls": []}, []) \
        == "WRITTEN BY THE ANSWER WRITER"


# --- the loop itself, with a scripted model ---------------------------------------------------

class _Model:
    def __init__(self):
        self.bound, self.requests = None, []

    def bind_tools(self, tools, **kw):
        self.bound = tools
        return self

    def invoke(self, messages, config=None):
        self.requests.append(messages)
        return AIMessage(content="Champaign County is on the map.")


def _run_loop(monkeypatch, **env):
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    model = _Model()
    fn = single_loop.make_loop_fn(llm=model, code_exec=False)
    with turn_log.bind(turn_log.TurnLog(), "analyze"):
        result = fn("Show me Champaign County.", [], {"thread_id": "single-loop-test"})
    return model, result


def test_the_loop_binds_the_unified_tool_list_without_the_supervisors_tool(monkeypatch):
    model, result = _run_loop(monkeypatch)
    names = set(result["bound_tools"])
    assert "request_capability" not in names
    assert {"admin_boundary", "add_map_layer", "keyword_search", "semantic_search"} <= names
    assert result["summary"] == "Champaign County is on the map."
    assert result["on_map"] is False and result["tool_calls"] == []
    assert set(result["bound_tool_docs"]) == names


def test_the_model_is_shown_trimmed_schemas_unless_switched_off(monkeypatch):
    model, _ = _run_loop(monkeypatch)
    assert isinstance(model.bound[0], dict), "trimmed payload expected by default"
    # Keys of the schema itself, not words in a description or a property that is named "title".
    left_over = []

    def walk(node, where):
        if isinstance(node, dict):
            for key, value in node.items():
                if key in ("anyOf", "$ref", "$defs", "default") or (key == "title"
                                                                     and not isinstance(value, dict)):
                    left_over.append((where, key))
                walk(value, f"{where}/{key}")
        elif isinstance(node, list):
            for item in node:
                walk(item, where)

    for tool in model.bound:
        walk(tool["function"]["parameters"], tool["function"]["name"])
    assert left_over == []
    full, _ = _run_loop(monkeypatch, AGENT_LOOP_TRIMMED_SCHEMAS="0")
    assert not isinstance(full.bound[0], dict)
    assert {t["function"]["name"] for t in model.bound} == {t.name for t in full.bound}


def test_the_loop_is_told_what_earlier_turns_did(monkeypatch):
    import agent_runtime.supervisor.graph as graph

    monkeypatch.setattr(graph, "_prior_actions", lambda state: [{"tool": "zonal_stats_for_raster"}])
    monkeypatch.setattr(graph, "_prior_actions_note",
                        lambda rows: "What this conversation already did:\n- zonal stats, 48 tracts")
    model, _ = _run_loop(monkeypatch)
    sent = "\n".join(str(getattr(m, "content", "")) for m in model.requests[0])
    assert "What this conversation already did" in sent and "48 tracts" in sent


def test_a_question_ends_the_loops_turn(monkeypatch):
    from agent_runtime import ask_user

    model = _Model()
    fn = single_loop.make_loop_fn(llm=model, code_exec=False)
    log = turn_log.TurnLog()
    log.question = {"kind": "ask_user", "question": "Which Springfield?",
                    "options": [{"label": "Illinois"}]}
    with turn_log.bind(log, "analyze"):
        result = fn("Map Springfield.", [], {"thread_id": "single-loop-ask"})
    assert model.requests == [], "the model was called with a question waiting"
    assert result["question"]["question"] == "Which Springfield?"
    assert result["summary"] == ask_user.render(log.question)


# --- a refusal that still hands over a figure -------------------------------------------------

DECLINES_AND_SUBSTITUTES = (
    "**The destination is not on this road network, so a fastest travel time to it cannot be "
    "computed.**\n\n- Destination is ~9.0 km from the nearest network node.\n\n"
    "**Best the network can do:** the fastest path from the start to the node nearest the "
    "destination is **3.4 minutes** over 4.00 km of road.")
DECLINES_CLEANLY = (
    "The fastest travel time cannot be computed because the destination is not reachable on "
    "this road network. The destination is about 9.0 km from the nearest edge of the network, "
    "which spans only 2.0 km x 2.0 km. A network that covers the destination would make this "
    "answerable; I can also compute the time to the closest node if that helps.")
FIGURE_IN_A_LIST_UNDER_THE_HEADING = (
    "The destination is unreachable on this network.\n\n**What the network *can* do:**\n\n"
    "- **Travel time: 205.6 s ≈ 3.43 minutes**\n- Path length: ~4.0 km")
ANSWERS = "The mean slope is 4.2 degrees and the watershed covers 12.5 km². Instead of the D8 " \
          "default I used D-infinity, which gave 12.5 km²."


def test_a_stand_in_figure_is_found_only_in_an_answer_that_declines():
    assert single_loop.stand_in_figures(DECLINES_AND_SUBSTITUTES) == ["3.4 minutes", "4.00 km"]
    assert "3.43 minutes" in single_loop.stand_in_figures(FIGURE_IN_A_LIST_UNDER_THE_HEADING)
    # The figures that explain WHY it cannot be answered are not stand-ins.
    assert single_loop.stand_in_figures(DECLINES_CLEANLY) == []
    # An answer that answers, and says "instead" about a method, is not a refusal.
    assert single_loop.stand_in_figures(ANSWERS) == []


def test_the_check_speaks_only_where_the_loop_writes_the_answer(monkeypatch):
    turn = {"answer": DECLINES_AND_SUBSTITUTES}
    monkeypatch.setenv("AGENT_LOOP", "peers")
    assert single_loop.stand_in_check(turn) is None, "under the peers a separate writer answers"
    monkeypatch.setenv("AGENT_LOOP", "single")
    observation = single_loop.stand_in_check(turn)
    assert "3.4 minutes" in observation and "Write the answer again without that figure" in observation
    assert single_loop.stand_in_check({"answer": DECLINES_CLEANLY}) is None


def test_the_loop_hands_the_observation_back_once(monkeypatch):
    """The first plugin `turn_end_check`: the own loop asks the registry when the model ends."""
    from agent_runtime import code_loop

    monkeypatch.setenv("AGENT_LOOP", "single")

    class Model:
        seen = []

        def bind_tools(self, tools, **kw):
            return self

        def invoke(self, messages, config=None):
            Model.seen.append([str(getattr(m, "content", "")) for m in messages])
            return AIMessage(content=DECLINES_AND_SUBSTITUTES if len(Model.seen) < 3
                             else DECLINES_CLEANLY)

    with turn_log.bind(turn_log.TurnLog(), "analyze"):
        session = code_loop.open_session(llm=Model(), tools=[], system_prompt_override="test",
                                         thread_key="stand-in-loop", task="How long to the point?")
        run = session.run("How long to the point?")
    # Call 1 substitutes; the check hands the observation back; call 2 substitutes again and is
    # NOT challenged a second time (one retry per check per run).
    assert len(Model.seen) == 2
    assert any("Write the answer again without that figure" in m for m in Model.seen[1])
    assert "plugin:stand_in_answer" in session.checks_handled
    assert run.answer == DECLINES_AND_SUBSTITUTES


def test_a_run_the_host_stopped_is_not_shipped_as_the_answer(monkeypatch):
    # Live, U01: "[Stopped: the last 2 steps added nothing new ...]" reached the user as the answer.
    from agent_runtime.code_loop import step_limit_text
    from agent_runtime.executor_factory import progress_stop_text

    for notice in (progress_stop_text(), step_limit_text(30)):
        assert _synthesize(monkeypatch, {"summary": notice, "tool_calls": [{"name": "execute_code"}]},
                           []) == "WRITTEN BY THE ANSWER WRITER"


@pytest.mark.parametrize("wording", [
    "**What the network can actually do:** the fastest route to the *farthest reachable* point is about **3.8 minutes**.",
    "**What I can compute if you want it:** the fastest travel time to the far corner is about **3.8 minutes**.",
])
def test_wordings_seen_live_that_introduce_a_stand_in(wording):
    answer = "A fastest travel time to that point cannot be computed along this network.\n\n" + wording
    assert single_loop.stand_in_figures(answer) == ["3.8 minutes"]
