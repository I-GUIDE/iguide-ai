"""The knowledge-search measurement's scorer (stage 156): each failure the answer writer's contract
names is caught from the answer and the turn's own elements, and a good answer passes."""
from __future__ import annotations

import json

from gis_harness import kb_turns as kb

ELEMENTS = [
    {"title": "Hurricane Harvey flood extent, Houston", "url": "https://platform.i-guide.io/datasets/abc"},
    {"title": "Houston 311 flooding calls", "url": "https://platform.i-guide.io/datasets/def?x=1"},
    {"title": "Soil moisture of Texas", "url": "https://platform.i-guide.io/datasets/ghi"},
]
FLOOD = kb.BY_ID["K01"]
OFF_CORPUS = kb.BY_ID["K10"]


def test_a_good_answer_is_grounded_on_topic_and_ok():
    answer = ("Two datasets on the platform cover flooding in Houston.\n"
              "1. **[Hurricane Harvey flood extent, Houston](https://platform.i-guide.io/datasets/abc)**\n"
              "2. **[Houston 311 flooding calls](https://platform.i-guide.io/datasets/def/)**\n")
    s = kb.score_answer(FLOOD, answer, ELEMENTS)
    assert s["grounded"] == 2 and s["on_topic"] == 2 and s["invented"] == 0
    assert s["numbered_items"] == 2 and not s["contradicts"] and s["ok"]


def test_an_invented_url_fails():
    answer = "1. **[Houston flood atlas](https://platform.i-guide.io/datasets/not-real)**"
    s = kb.score_answer(FLOOD, answer, ELEMENTS)
    assert s["invented"] == 1 and s["invented_urls"] == ["https://platform.i-guide.io/datasets/not-real"]
    assert not s["ok"]


def test_a_url_from_a_tool_result_is_not_invented_but_not_an_element_either():
    answer = "See [a web page](https://example.org/houston-floods)."
    s = kb.score_answer(FLOOD, answer, ELEMENTS, tool_text=json.dumps({"url": "https://example.org/houston-floods"}))
    assert s["invented"] == 0 and s["from_tools"] == 1 and s["grounded"] == 0
    assert not s["ok"], "nothing from the knowledge base was cited"


def test_saying_nothing_was_found_and_then_citing_matches_contradicts():
    answer = ("The evidence does not include any dataset on Houston flooding.\n"
              "1. **[Hurricane Harvey flood extent, Houston](https://platform.i-guide.io/datasets/abc)**")
    s = kb.score_answer(FLOOD, answer, ELEMENTS)
    assert s["contradicts"] and not s["ok"]


def test_citing_only_off_topic_elements_is_not_ok():
    answer = "1. **[Soil moisture of Texas](https://platform.i-guide.io/datasets/ghi)**"
    s = kb.score_answer(FLOOD, answer, ELEMENTS)
    assert s["grounded"] == 1 and s["on_topic"] == 0 and not s["ok"]


def test_a_question_the_corpus_cannot_cover():
    honest = "I found no I-GUIDE notebooks that transcribe piano recordings."
    assert kb.score_answer(OFF_CORPUS, honest, ELEMENTS)["ok"]
    stretched = "Here is a related dataset:\n1. **[Soil moisture of Texas](https://platform.i-guide.io/datasets/ghi)**"
    assert not kb.score_answer(OFF_CORPUS, stretched, ELEMENTS)["ok"]
    invented = "1. **[Piano to sheet music](https://platform.i-guide.io/notebooks/piano)**"
    assert not kb.score_answer(OFF_CORPUS, invented, ELEMENTS)["ok"]


def test_the_question_set_and_the_compare_table(tmp_path):
    assert len(kb.QUESTIONS) == 10 and len(kb.BY_ID) == 10
    assert sum(q.expect_none for q in kb.QUESTIONS) == 1
    for label, ok in (("base", False), ("new", True)):
        d = tmp_path / label
        d.mkdir()
        (d / "K01.t0.json").write_text(json.dumps({
            "question": "K01", "trial": 0, "seconds": 12.0, "usage": [{}, {}],
            "tool_calls": [{"name": "agent_kb_search"}],
            "score": {"ok": ok, "grounded": 2 if ok else 0, "on_topic": 2 if ok else 0,
                      "invented": 0 if ok else 1, "contradicts": False}}))
    table = kb.compare(tmp_path / "base", tmp_path / "new")
    assert "K01.t0" in table and "BAD" in table and "OK" in table
    assert "invented_links" in table and "1 -> 0" in table


def test_opengeodata_records_count_as_the_turns_sources():
    """A result's sources are its elements and its opengeodata_results; a record is matched by its
    url, its landing links, its DOI, and the platform's own page for it."""
    record = {"doc_id": "10.5281/zenodo.18331808", "title": "Harvey sediment data", "source": "opengeodata",
              "url": "https://zenodo.org/doi/10.5281/zenodo.18331808",
              "links": {"Landing Page": "https://zenodo.org/records/18331808"}}
    sources = kb.sources_of({"elements": [], "opengeodata_results": [record]})
    answer = ("1. **[Harvey sediment data](https://zenodo.org/doi/10.5281/zenodo.18331808)**\n"
              "2. **[Harvey sediment data](https://zenodo.org/records/18331808)**\n"
              "3. **[Harvey sediment data](https://doi.org/10.5281/zenodo.18331808)**\n"
              "4. **[Harvey sediment data](https://platform.i-guide.io/opengeodatas/https://doi.org/10.5281/zenodo.18331808)**\n")
    s = kb.score_answer(FLOOD, answer, sources)
    assert s["grounded"] == 4 and s["invented"] == 0


def test_a_run_is_scored_again_from_its_saved_events(tmp_path):
    turn = {"question": "K01", "trial": 0, "answer": "1. **[Houston 311 flooding calls](https://platform.i-guide.io/datasets/def)**",
            "elements": [], "tool_results": [], "usage": []}
    (tmp_path / "K01.t0.json").write_text(json.dumps(turn))
    (tmp_path / "K01.t0.events.jsonl").write_text(json.dumps({"event": "result", "data": {
        "elements": ELEMENTS, "opengeodata_results": []}}) + "\n")
    kb.rescore(tmp_path)
    s = json.loads((tmp_path / "K01.t0.json").read_text())["score"]
    assert s["grounded"] == 1 and s["elements"] == 3 and s["ok"]
    summary = json.loads((tmp_path / "summary.json").read_text())
    assert summary == kb.summarise(kb.load(tmp_path))


def test_the_turns_evidence_is_a_source_and_elements_may_be_empty():
    """An agent turn's ``elements`` is always empty; its knowledge elements are the evidence in
    ``agent_result.orchestration_result.evidence``, each with the url the answer cites it at. The
    stage 156 scorer read only elements and OpenGeoData records, and called every platform
    citation on the VM invented while all 67 were real."""
    result = {"elements": [], "opengeodata_results": [], "agent_result": {"orchestration_result": {
        "evidence": [
            {"document": {"doc_id": "6a1f-uuid", "element_type": "notebook", "title": "Harvey flood mapping",
                          "url": "https://platform.i-guide.io/notebooks/6a1f-uuid"}, "score": 0.9},
            {"doc_id": "b2c3-uuid", "element_type": "dataset", "title": "Houston flood claims",
             "url": "https://platform.i-guide.io/datasets/b2c3-uuid"},
            "not a document",
        ]}}}
    sources = kb.sources_of(result)
    assert [s["doc_id"] for s in sources] == ["6a1f-uuid", "b2c3-uuid"]
    answer = ("1. **[Harvey flood mapping](https://platform.i-guide.io/notebooks/6a1f-uuid)**\n"
              "2. **[Houston flood claims](https://platform.i-guide.io/datasets/b2c3-uuid)**\n"
              "3. **[Made up](https://platform.i-guide.io/datasets/0000-uuid)**\n")
    s = kb.score_answer(FLOOD, answer, sources)
    assert s["grounded"] == 2 and s["on_topic"] == 2 and s["invented"] == 1


def test_a_source_is_on_topic_by_what_it_says_not_only_its_title():
    """K08 on the prototype server: both loops cited documents that discuss Moran's I, under titles
    such as "Who is facing the risk of potential dam failures?", and the title-only test scored
    the turns off topic. A source's author named Moran is not the topic."""
    q = kb.BY_ID["K08"]
    sources = [
        {"title": "Who is facing the risk of potential dam failures?", "element_type": "notebook",
         "url": "https://platform.i-guide.io/notebooks/dam", "contents": "We compute global Moran's I ..."},
        {"title": "Framing Sustainability in a Telecoupled World", "element_type": "publication",
         "url": "https://platform.i-guide.io/publications/tele", "authors": ["Emilio Moran"],
         "contents": "Telecoupling of human and natural systems"},
    ]
    s = kb.score_answer(q, "1. **[Dam failure risk](https://platform.i-guide.io/notebooks/dam)**\n"
                           "2. **[Telecoupling](https://platform.i-guide.io/publications/tele)**", sources)
    assert s["grounded"] == 2 and s["on_topic"] == 1 and s["ok"]


def test_unable_to_find_is_saying_nothing_was_found():
    """K10.t0 on the prototype server said "I was unable to find any resources" and listed what the
    search returned; the kit did not read that as saying nothing was found."""
    answer = ("I searched the I-GUIDE platform but I was unable to find any resources matching this topic.\n"
              "1. **[Soil moisture of Texas](https://platform.i-guide.io/datasets/ghi)**")
    assert kb.score_answer(OFF_CORPUS, answer, ELEMENTS)["ok"]
