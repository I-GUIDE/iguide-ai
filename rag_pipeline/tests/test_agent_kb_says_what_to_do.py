"""An id that the agent KB does not hold names the next step, an empty store says that it is empty, and the log
says which store the server reads (stage 397). The Postgres half with an entry's parts is in
``test_agent_kb_fetch_follows_db.py``."""
import logging
import threading
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from extractors import kb_db, kb_store
from extractors.indices import all_agent_indices
from rag_pipeline.search import agent_kb


@pytest.fixture(autouse=True)
def local(monkeypatch, tmp_path):
    for name in ("AGENT_KB_DB", "AGENT_KB_BACKEND", "OPENSEARCH_NODE", "AGENT_EXTRACTION"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AGENT_KB_STORE_DIR", str(tmp_path))


def stored(doc_id="ab12::block::0"):
    kb_store.local_upsert(all_agent_indices()[0], doc_id, {
        "doc_id": doc_id, "title": "Dams", "contents": "dams",
        "extracted": {"kind": "notebook_block", "parent_doc_id": doc_id.split("::")[0], "block": {"code": "x"}}})


class Cluster:
    """An OpenSearch client that holds nothing, or that does not answer."""

    def __init__(self, status=404, count=0):
        self.status, self.found = status, count
        self.indices = SimpleNamespace(exists=lambda index: True)

    def get(self, index, id):
        raise type("Refused", (Exception,), {"status_code": self.status})("https://user:secret@cluster")

    def search(self, index, body):
        return {"hits": {"hits": []}}

    def count(self, index, ignore_unavailable):
        assert ignore_unavailable, "an index that was never made is no error"
        return {"count": self.found}


@pytest.mark.parametrize("client, backend", [(None, "local"), (Cluster(), "opensearch")])
def test_an_element_that_was_not_extracted_names_the_way_to_its_file(monkeypatch, client, backend):
    monkeypatch.setenv("AGENT_EXTRACTION", "1")
    got = agent_kb.get_kb_block("265e6957", client=client)
    assert got["found"] is False and got["backend"] == backend
    assert "stage_element('265e6957')" in got["note"] and "does not mean" in got["note"]
    monkeypatch.delenv("AGENT_EXTRACTION")
    assert "stage_element" not in agent_kb.get_kb_block("265e6957", client=client)["note"], "the turn has no such tool"


def test_a_wrong_part_of_an_element_names_the_parts_there_are():
    stored("ab12::block::0")
    stored("ab12::block::1")
    got = agent_kb.get_kb_block("ab12::block::7")
    assert got["available"] == ["ab12::block::0", "ab12::block::1"] and "ab12 has no such entry" in got["note"]
    assert all(agent_kb.get_kb_block(i)["found"] for i in got["available"])


def test_a_cluster_that_does_not_answer_is_not_a_missing_entry():
    note = agent_kb.get_kb_block("265e6957", client=Cluster(status=503))["note"]
    assert "did not answer" in note and "secret" not in note


def test_an_empty_store_says_so_and_one_that_is_not_empty_does_not():
    assert "nothing has been extracted" in agent_kb.agent_kb_search("dams")["note"]
    stored()
    assert agent_kb.agent_kb_search("dams")["count"] == 1
    assert "note" not in agent_kb.agent_kb_search("volcanoes")


def postgres(monkeypatch, elements):
    """The record with this many elements, and a search of it that finds nothing."""
    cursor = SimpleNamespace(execute=lambda sql: None, fetchone=lambda: ("2026-08-29",))

    @contextmanager
    def of(thing):
        yield thing

    conn = SimpleNamespace(info=SimpleNamespace(dbname="iguide_agent", host="agent-db", port=5432),
                           cursor=lambda: of(cursor))
    monkeypatch.setenv("AGENT_KB_DB", "1")
    monkeypatch.setattr(kb_db, "connect", lambda: of(conn))
    monkeypatch.setattr(kb_db, "table_counts", lambda c: {"element": elements, "unit": 7, "block": 9})
    monkeypatch.setattr(kb_db, "search_kb", lambda *_a, **_k: [])
    monkeypatch.setattr(kb_db, "parent_elements", lambda *_a: {})


def test_an_empty_record_says_so_too(monkeypatch):
    postgres(monkeypatch, 0)
    assert "nothing has been extracted" in agent_kb.agent_kb_search("dams")["note"]
    postgres(monkeypatch, 3)
    assert "note" not in agent_kb.agent_kb_search("dams")


def test_the_state_names_the_store_and_what_is_in_it(monkeypatch, tmp_path):
    stored()
    assert agent_kb.store_state() == {"backend": "local", "where": str(tmp_path), "documents": 1}
    assert agent_kb.store_state(Cluster(count=5))["documents"] == 5
    postgres(monkeypatch, 543)
    assert agent_kb.store_state() == {"backend": "postgres", "where": "iguide_agent at agent-db:5432", "elements": 543,
                                      "units": 7, "blocks": 9, "newest": "2026-08-29"}


def test_no_password_of_the_cluster_is_in_the_state(monkeypatch):
    monkeypatch.setenv("AGENT_KB_BACKEND", "opensearch")
    assert "OPENSEARCH_NODE" in agent_kb.store_state()["error"]
    monkeypatch.setattr(agent_kb, "_cluster", lambda: ("https://user:secret@cluster:9200", "", ""))
    monkeypatch.setattr(agent_kb, "_os_client", lambda: Cluster(count=5))
    assert agent_kb.store_state() == {"backend": "opensearch", "where": "cluster:9200", "documents": 5}


def logged(caplog):
    with caplog.at_level(logging.INFO, agent_kb.__name__):
        agent_kb.log_store_state()
        for thread in threading.enumerate():
            if thread.name == "agent-kb-state":
                thread.join(10)
    return [(r.levelname, r.getMessage()) for r in caplog.records if r.getMessage().startswith("agent KB: ")]


def test_a_server_logs_its_store_as_it_starts(monkeypatch, caplog):
    [(level, line)] = logged(caplog)
    assert level == "WARNING" and "backend=local" in line and "documents=0 (empty" in line
    caplog.clear()
    postgres(monkeypatch, 543)
    [(level, line)] = logged(caplog)
    assert level == "INFO" and "backend=postgres" in line and "elements=543" in line and "newest=2026-08-29" in line
    caplog.clear()
    monkeypatch.setattr(kb_db, "connect", lambda: 1 / 0)
    [(level, line)] = logged(caplog)
    assert level == "WARNING" and "backend=postgres" in line and "error=ZeroDivisionError" in line
