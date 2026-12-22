"""Answer validation can be turned off: per request (`validation: false`) or for the server
(`AGENT_VALIDATION=0`). That turns off the model's half of the checking; the rule-based checks run
either way (stage 344). The verdict of an answer no model audited is never "verified", and the
answer text itself carries no line about it.

Measured on the Chicago SKATER step, 2026-10-15: checking the answer took 4 min 55 s of 7 min
48 s, mostly two grounding audits and a second analysis run for one disputed sentence.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from agent_runtime import client_profile as cp
from agent_runtime import verdict as V


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    monkeypatch.delenv(cp.VALIDATION_ENV, raising=False)


@pytest.fixture
def validation_off():
    token = cp.set_validation(False)
    yield
    cp.reset_validation(token)


# --- the switch -------------------------------------------------------------------------------

def test_on_by_default():
    assert cp.validation_enabled() is True


@pytest.mark.parametrize("raw", ["0", "false", "off", "no", "OFF"])
def test_the_server_default_turns_it_off(monkeypatch, raw):
    monkeypatch.setenv(cp.VALIDATION_ENV, raw)
    assert cp.validation_enabled() is False


def test_the_request_wins_over_the_server_default(monkeypatch):
    monkeypatch.setenv(cp.VALIDATION_ENV, "0")
    token = cp.set_validation(True)
    try:
        assert cp.validation_enabled() is True
    finally:
        cp.reset_validation(token)


@pytest.mark.parametrize("body,expected", [
    ({"validation": False}, False), ({"validate": "false"}, False), ({"validation": "off"}, False),
    ({"validation": True}, True), ({}, None), ({"validation": None}, None),
    ({"validation": "maybe"}, None)])
def test_the_request_field(body, expected):
    assert cp.requested_validation(body) is expected


# --- the request edge and the result ------------------------------------------------------------

def test_the_result_says_it_was_not_checked(validation_off):
    import api.server as server

    assert server._format_agent_chat_result({"answer": "a"})["validation"] is False


def test_a_checked_result_carries_no_flag():
    import api.server as server

    assert "validation" not in server._format_agent_chat_result({"answer": "a"})


# --- the peers are not offered the audit tool ---------------------------------------------------

def _bound(monkeypatch):
    import langchain.agents as la
    from agent_runtime import executor_factory as ef

    seen = {}
    monkeypatch.setattr(la, "create_agent",
                        lambda *, tools, **_kw: seen.setdefault("tools", [t.name for t in tools]))
    ef.build_agent_executor(llm=object(), preloaded_tools=[
        SimpleNamespace(name="audit_answer_grounding"), SimpleNamespace(name="keyword_search")])
    return seen["tools"]


def test_the_audit_tool_is_not_bound_when_off(monkeypatch, validation_off):
    tools = _bound(monkeypatch)
    assert "audit_answer_grounding" not in tools and "keyword_search" in tools


def test_it_is_bound_when_on(monkeypatch):
    assert "audit_answer_grounding" in _bound(monkeypatch)


# --- the turn -----------------------------------------------------------------------------------

ANALYSIS = {"summary": "Counted crimes per area.", "tool_calls": [{"name": "execute_code"}],
            "tool_results": [{"name": "execute_code", "ok": True,
                              "content": {"ok": True, "stdout": "citywide rate 30.35"}}]}
ANSWER = "The citywide rate is 30.35 per 1,000. Fuller Park leads at 118.0 per 1,000."


def _turn(monkeypatch):
    """A turn whose analysis ran and whose answer states a figure the record lacks (118.0).
    Validation on would audit it and could send the work back; off, neither may happen."""
    from agent_runtime.supervisor import graph as g

    audits, analyses = [], []
    monkeypatch.setattr(g, "audit_answer_grounding",
                        lambda *a, **k: audits.append(1) or {"severity": "none", "issues": []})

    def analyze(*_a, **_k):
        analyses.append(1)
        return ANALYSIS

    decided = []

    def decide(state, _payload):
        decided.append(1)
        return "analyze" if not state.get("actions") else "done"

    graph = g.build_supervisor_graph(
        search_fn=lambda q, s: [], analyze_fn=analyze, synthesize_fn=lambda *a: ANSWER,
        decide_fn=decide, do_rerank=False)
    out = graph.invoke({"query": "rate per 1,000 by community area", "thread_id": "t-valid",
                        "actions": [], "evidence": []})
    return out, audits, analyses


def test_off_no_model_audits_the_turn_and_it_says_so(monkeypatch, validation_off):
    out, audits, analyses = _turn(monkeypatch)
    assert audits == [], "the grounding audit ran"
    assert len(analyses) == 1, "a re-grounding pass re-ran the analysis"
    assert "118.0" in out["final_answer"], "the number scan cut a statement"
    assert out["final_answer"].rstrip().endswith("118.0 per 1,000."), (
        "nothing is printed: whoever turned validation off chose it")
    findings = out["verdict"]["findings"]
    assert [f["check"] for f in findings] == ["validation"]
    assert V.status([V.Finding(**f) for f in findings]) == "unverified"


def test_on_the_same_turn_is_audited(monkeypatch):
    out, audits, _ = _turn(monkeypatch)
    assert audits, "control: with validation on the audit runs"
    assert not [f for f in out["verdict"]["findings"] if f["check"] == "validation"]


def test_nothing_is_printed_for_an_answer_no_model_audited():
    """The verdict payload says "unverified"; the answer text carries no line about it."""
    findings = [V.Finding("validation", V.UNVERIFIABLE, cp.VALIDATION_OFF_FINDING)]
    assert V.render("Answer.", findings) == "Answer."
    assert V.status(findings) == "unverified"


# --- the chat-only correction runs whatever validation says (stage 293) -----------------------
#
# Decided by the user, 2026-12-05 (the plan's open decision, deferred to its end): "On a chat-only
# turn with answer validation off, does the 'no map in this view' correction still run?" Yes. It
# is a deterministic text check that costs no model call, and production runs with validation off.

MAP_CLAIM = "The tracts are shown on the interactive map; zoom in to see Fuller Park."


def _chat_only_turn(monkeypatch, answer):
    from agent_runtime.supervisor import graph as g

    monkeypatch.setattr(g, "audit_answer_grounding",
                        lambda *a, **k: {"severity": "none", "issues": []})
    token = cp.set_chat_only(True)
    try:
        graph = g.build_supervisor_graph(
            search_fn=lambda q, s: [], analyze_fn=lambda *a, **k: ANALYSIS,
            synthesize_fn=lambda *a: answer,
            decide_fn=lambda state, _p: "analyze" if not state.get("actions") else "done",
            do_rerank=False)
        return graph.invoke({"query": "rate per 1,000 by community area", "thread_id": "t-chat",
                             "actions": [], "evidence": []})
    finally:
        cp.reset_chat_only(token)


def test_off_a_chat_only_answer_that_claims_a_map_is_still_corrected(monkeypatch, validation_off):
    out = _chat_only_turn(monkeypatch, MAP_CLAIM)
    assert cp.CHAT_ONLY_CORRECTION in out["final_answer"]
    checks = [f["check"] for f in out["verdict"]["findings"]]
    assert checks == ["validation", "correction"], "and it still says no model audited it"


def test_off_a_chat_only_answer_without_a_map_claim_is_left_alone(monkeypatch, validation_off):
    out = _chat_only_turn(monkeypatch, ANSWER)
    assert cp.CHAT_ONLY_CORRECTION not in out["final_answer"]
    assert [f["check"] for f in out["verdict"]["findings"]] == ["validation"]


def test_on_the_correction_is_made_once(monkeypatch):
    out = _chat_only_turn(monkeypatch, MAP_CLAIM)
    assert out["final_answer"].count(cp.CHAT_ONLY_CORRECTION) == 1


# --- the rule-based checks run whatever validation says (stage 344) ----------------------------
#
# The plan's change 4, accepted by the user on 2026-12-22. The switch turns off the model's half of
# the checking: the audit, the claim check, the number scan's cut (it asks the model which tool
# could produce a figure) and the rework they ask for. What reads only the turn's own record calls
# no model, so it runs either way.

GSE_RUN = {"summary": "Embedded Urbana.", "tool_calls": [{"name": "embed_region"}],
           "tool_results": [{"name": "embed_region", "tool_call_id": "c1", "content": json.dumps({
               "ok": True, "model": "gse",
               "map_layer": {"url": "/f/1", "label": "gse embedding (PCA-RGB)"}})}]}
WRONG_MODEL = ("Here is the Clay v1.5 embedding for Urbana. To see it, add it to the map from the "
               "URL above: in the sidebar choose \"Add Layer -> From URL\".")


def _ruled_turn(monkeypatch, analysis, answer, log=None):
    """One turn whose model-side checks may not run: any of them fails the test."""
    from agent_runtime.supervisor import graph as g

    def never(name):
        def fail(*_a, **_k):
            raise AssertionError(f"{name} ran with validation off")
        return fail

    for name in ("audit_answer_grounding", "_check_disputed_claims", "_producing_tools"):
        monkeypatch.setattr(g, name, never(name))
    monkeypatch.setattr(g, "_EMBED_MODELS_CACHE", frozenset({"clay", "gse"}))
    analyses = []
    graph = g.build_supervisor_graph(
        search_fn=lambda q, s: [], analyze_fn=lambda *a, **k: analyses.append(1) or analysis,
        synthesize_fn=lambda *a: answer,
        decide_fn=lambda state, _p: "analyze" if not state.get("actions") else "done",
        do_rerank=False)
    out = graph.invoke({"query": "show me the embedding of Urbana", "thread_id": "t-ruled",
                        "actions": [], "evidence": [], **({"turn_log_id": log.id} if log else {})})
    assert len(analyses) == 1, "the work was sent back"
    return out


def test_off_a_wrong_model_and_a_denied_layer_are_still_corrected(monkeypatch, validation_off):
    out = _ruled_turn(monkeypatch, GSE_RUN, WRONG_MODEL)
    assert "produced by the **gse** model, not clay" in out["final_answer"]
    assert "already on your interactive map" in out["final_answer"]
    checks = [f["check"] for f in out["verdict"]["findings"]]
    assert sorted(checks) == ["correction", "correction", "validation"]


def test_off_a_failed_code_check_still_reaches_the_answer(monkeypatch, validation_off):
    report = {"verdict": "fail", "inspected": ["gdf"], "counts": {"fail": 1},
              "findings": [{"check": "projected_crs", "status": "fail", "target": "gdf",
                            "message": "EPSG:4326 is GEOGRAPHIC"}]}
    analysis = {"summary": "Measured.", "tool_calls": [{"name": "execute_code"}],
                "tool_results": [{"name": "execute_code", "tool_call_id": "c1", "content": json.dumps(
                    {"ok": True, "stdout": "AREA: 0.196\n", "exit_code": 0,
                     "verification": report})}]}
    out = _ruled_turn(monkeypatch, analysis, "The total area is 0.196 km².")
    assert "EPSG:4326 is GEOGRAPHIC" in out["final_answer"]
    assert [f["check"] for f in out["verdict"]["findings"]] == ["gate", "validation"]


def test_off_two_runs_that_disagree_are_still_reported(monkeypatch, validation_off):
    from agent_runtime import turn_log

    log = turn_log.new_log()
    for cid, name, value in (("c1", "kriging_zinc", 309.531), ("c2", "krige_zinc", 295.06)):
        log.record_call(peer="code", run=None, name="execute_code",
                        args={"input_files": ["file_m"]}, call_id=cid)
        log.record_result(peer="code", run=None, name="execute_code",
                          args={"input_files": ["file_m"]}, call_id=cid, content=json.dumps(
                              {"ok": True, "stdout": "", "verification": {"outputs": [
                                  {"name": name, "value": value, "unit": "ppm",
                                   "source": "execute_code"}]}}))
    out = _ruled_turn(monkeypatch, {"summary": "Kriged.", "tool_calls": [{"name": "execute_code"}],
                                    "tool_results": []},
                      "The kriged zinc is 295.06 ppm.", log=log)
    assert "309.531" in out["final_answer"], "the reader is told of the other run's value"
    assert [f["check"] for f in out["verdict"]["findings"]] == ["agreement", "validation"]
