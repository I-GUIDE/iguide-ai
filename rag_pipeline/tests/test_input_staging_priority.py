"""The files a run asks for are staged before the conversation's other files (stage 334).

On 2026-12-18 a user uploaded the 50 USDA state profile PDFs into a conversation that already
held one. `execute_code` stages at most AGENT_CODE_EXEC_MAX_INPUT_FILES files (20 then), and it
applied the cap in the order conversation files first, requested files after. So every run got
Alabama to Maryland, and a run that listed Massachusetts onwards in `input_files`, even five of
them, was told they were skipped. The agent answered from 20 states.
"""

import json

import pytest

from agent_runtime import langchain_exec_tools as lx
from agent_runtime.code_execution import ExecResult


class _Stub:
    def __init__(self):
        self.calls = []

    def execute(self, code, language="python", timeout=None, dependencies=None,
                input_files=None, **kwargs):
        self.calls.append(input_files)
        return ExecResult(exit_code=0, stdout="", stderr="", backend="stub")


@pytest.fixture
def store(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path))
    monkeypatch.delenv("AGENT_CODE_EXEC_MAX_INPUT_FILES", raising=False)
    from agent_runtime.file_store import create_output_file

    def make(names):
        return [create_output_file(n, "x\n")["file_id"] for n in names]
    return make


def _run(attached, **args):
    stub = _Stub()
    tool = lx.make_code_execution_tools(executor=stub, default_input_file_ids=attached)[0]
    return json.loads(tool.invoke({"code": "print(1)", **args})), stub


def _staged(out):
    return [i["file_id"] for i in out.get("input_files") or []]


def test_requested_files_are_staged_when_the_conversation_fills_the_cap(store, monkeypatch):
    monkeypatch.setenv("AGENT_CODE_EXEC_MAX_INPUT_FILES", "20")
    ids = store([f"state_{i:02d}.pdf" for i in range(51)])
    batch = ids[20:40]
    out, _ = _run(ids, input_files=batch)
    assert set(batch) <= set(_staged(out))
    assert len(_staged(out)) == 20


def test_a_few_requested_files_get_in_and_the_rest_of_the_cap_is_filled(store, monkeypatch):
    monkeypatch.setenv("AGENT_CODE_EXEC_MAX_INPUT_FILES", "20")
    ids = store([f"state_{i:02d}.pdf" for i in range(51)])
    five = ids[40:45]
    out, _ = _run(ids, input_files=five)
    staged = _staged(out)
    assert set(five) <= set(staged) and len(staged) == 20
    assert set(staged) - set(five) == set(ids[:15])      # then the conversation's, oldest first


def test_an_id_the_code_names_counts_as_requested(store, monkeypatch):
    monkeypatch.setenv("AGENT_CODE_EXEC_MAX_INPUT_FILES", "3")
    ids = store([f"f{i}.csv" for i in range(6)])
    stub = _Stub()
    tool = lx.make_code_execution_tools(executor=stub, default_input_file_ids=ids)[0]
    out = json.loads(tool.invoke({"code": f"open('{ids[5]}')"}))
    assert ids[5] in _staged(out)


def test_the_skip_is_explained_in_one_note(store, monkeypatch):
    monkeypatch.setenv("AGENT_CODE_EXEC_MAX_INPUT_FILES", "2")
    ids = store(["a.csv", "b.csv", "c.csv"])
    out, _ = _run(ids)
    assert [s["filename"] for s in out["input_files_skipped"]] == ["c.csv"]
    note = out["input_files_note"]
    assert "1 file(s) were not copied" in note and "at most 2 input files" in note
    assert "input_files" in note and "2 were copied" in note


def test_no_note_when_nothing_is_skipped(store):
    out, _ = _run(store(["a.csv"]))
    assert "input_files_skipped" not in out and "input_files_note" not in out


def test_the_default_cap_takes_a_50_file_upload(store):
    assert lx.DEFAULT_MAX_INPUT_FILES == 50
    out, _ = _run(store([f"s{i}.pdf" for i in range(50)]))
    assert len(_staged(out)) == 50 and "input_files_skipped" not in out


def test_filename_ownership_still_follows_the_conversation_order(store, monkeypatch):
    # Priority decides who gets IN, not who owns a contested name: the newer upload of
    # data.csv keeps the plain name even when the run asked for the older one.
    old, new = store(["data.csv", "data.csv"])
    out, stub = _run([old, new], input_files=[old])
    dests = {s["dest"]: s["source"] for s in stub.calls[0]}
    owner = {i["file_id"]: i["available_as"] for i in out["input_files"]}
    assert "data.csv" in owner[new] and "data.csv" not in owner[old]
    assert dests["data.csv"].endswith("data.csv")


def test_the_description_states_the_live_cap(monkeypatch):
    monkeypatch.setenv("AGENT_CODE_EXEC_MAX_INPUT_FILES", "7")
    tool = lx.make_code_execution_tools(executor=_Stub())[0]
    assert "at most 7 input files" in tool.description
