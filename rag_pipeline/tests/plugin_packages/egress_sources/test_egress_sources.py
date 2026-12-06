"""The answer names the hosts its networked code fetched from (architecture stage 253)."""
from __future__ import annotations

import json
from types import SimpleNamespace

from agent_runtime import plugins
import pytest

from agent_runtime.plugins.packages import egress_sources as es

SINGLE = SimpleNamespace(handles={"single_loop": True}, peer="code", thread_id="t")


@pytest.fixture(autouse=True)
def _on(monkeypatch):
    """The check is off by default (stage 307); these tests are about what it does when on."""
    monkeypatch.setenv(es.FLAG, "1")


def _run(stderr, name="execute_code"):
    return {"name": name, "tool_call_id": "c1",
            "content": json.dumps({"exit_code": 0, "stdout": "ok", "stderr": stderr})}


def _note(hosts):
    """The proxy's own line, as `gateway/egress/log.note_for_run` writes it, so this test reads
    what the producer writes and not a copy of its format."""
    from gateway.egress import log

    rows = [{"host": h, "allowed": True, "code": 200, "run": "r1"} for h in hosts]
    return log.note_for_run(rows)


def test_an_answer_that_does_not_name_the_fetched_host_is_handed_back():
    note = _note(["pypi.org", "services.arcgis.com", "data.cityofchicago.org"])
    assert "reached through the proxy" in note
    turn = {"answer": "There were 412 thefts in the area.", "tool_results": [_run("warn\n" + note)]}
    observation = es.sources_check(turn, SINGLE)
    assert observation and "data.cityofchicago.org, services.arcgis.com" in observation
    assert "pypi.org" not in observation, "the install phase is not a source"

    cited = dict(turn, answer="There were 412 thefts (source: data.cityofchicago.org).")
    assert es.sources_check(cited, SINGLE) is None
    by_site = dict(turn, answer="Boundaries from ArcGIS.com; 412 thefts.")
    assert es.sources_check(by_site, SINGLE) is None, "a host is named by its site too"


def test_only_runs_that_reached_a_data_host_count_and_only_in_the_single_loop():
    pip_only = {"answer": "Done.", "tool_results": [_run(_note(["pypi.org", "files.pythonhosted.org"]))]}
    assert es.sources_check(pip_only, SINGLE) is None
    other_tool = {"answer": "Done.", "tool_results": [_run(_note(["example.org"]), name="web_search")]}
    assert es.sources_check(other_tool, SINGLE) is None
    no_egress = {"answer": "Done.", "tool_results": [_run("")]}
    assert es.sources_check(no_egress, SINGLE) is None
    peers = SimpleNamespace(handles={}, peer="code", thread_id="t")
    turn = {"answer": "Done.", "tool_results": [_run(_note(["example.org"]))]}
    assert es.sources_check(turn, peers) is None
    assert es.sources_check(turn, SINGLE)


def test_the_registry_asks_it_when_the_answer_is_written():
    turn = {"answer": "Done.", "tool_results": [_run(_note(["example.org"]))], "tool_calls": []}
    raised = plugins.registry().turn_end_checks(
        turn, plugins.TurnContext(peer="code", thread_id="t", handles={"single_loop": True}))
    assert raised and raised[0] == "plugin:egress_sources"


def test_the_observation_asks_for_the_whole_answer_again_and_is_not_the_users():
    """Stage 303: on the server, the first wording was answered as a user's complaint, with a note
    about sources that replaced the answer and its result (3 of 5 fires). The retry's reply is what
    the user reads, so the observation has to ask for all of it."""
    turn = {"answer": "Moran's I is 0.597.", "tool_results": [_run(_note(["api.censusreporter.org"]))]}
    observation = es.sources_check(turn, SINGLE)
    assert observation.startswith("(A check by the host, not a message from the user.)")
    assert "api.censusreporter.org" in observation
    assert "write the whole answer again, with every result, figure and explanation" in observation
    assert "keep the answer as it was" in observation
    assert "do not call a tool" in observation


def test_it_is_off_unless_the_deployment_switches_it_on(monkeypatch):
    """Stage 307: the Sources line names the fetched hosts (stage 304), so the check and its retry
    run only where the deployment asks for them, and the plugin list says how."""
    from agent_runtime.plugins import catalog

    turn = {"answer": "Done.", "tool_results": [_run(_note(["example.org"]))], "tool_calls": []}
    monkeypatch.delenv(es.FLAG)
    assert es.sources_check(turn, SINGLE) is None
    assert plugins.registry().turn_end_checks(
        turn, plugins.TurnContext(peer="code", thread_id="t", handles={"single_loop": True})) is None
    assert catalog._unmet(es.PLUGIN) == f"needs {es.FLAG}=1"
    monkeypatch.setenv(es.FLAG, "1")
    assert es.sources_check(turn, SINGLE)
    assert catalog._unmet(es.PLUGIN) is None
