"""How much one person may store and send, and how they make room again (stage 391)."""
from __future__ import annotations

import io
import json

import pytest

import api.server as server
from agent_runtime import file_store, identity, user_examples
from agent_runtime.code_execution import _persist_artifacts
from gateway import request_contract
from rag_pipeline.tests.test_conversation_delete import (ALICE, BOB, as_user, client_as, conversation, mm,
                                                         store)  # noqa: F401

KB = 1024


@pytest.fixture(autouse=True)
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))
    monkeypatch.setenv(file_store.LIMIT_ENV, str(100 / KB))
    return tmp_path / "store"


def upload(who, *kilobytes, thread="t1"):
    files = [(io.BytesIO(b"x" * k * KB), f"f{n}.csv") for n, k in enumerate(kilobytes)]
    return client_as(who).post("/agent/files/upload", data={"files": files, "threadId": thread})


def names(root, folder):
    return sorted(p.name for p in (root / folder).glob("*"))


def made(who, kilobytes, tmp_path, thread="t1"):
    source = tmp_path / "result.tif"
    source.write_bytes(b"x" * kilobytes * KB)
    session = file_store.set_session(thread)
    try:
        return as_user(who, lambda: file_store.create_output_file_from_path(source))
    finally:
        file_store.reset_session(session)


# --- the room of one account ---------------------------------------------------------------------

def test_an_upload_that_does_not_fit_is_refused_whole_with_the_way_on(root):
    assert upload(ALICE, 60).status_code == 200
    res = upload(ALICE, 30, 30)
    assert res.status_code == 413
    assert res.get_json()["reason"] == "storage_full"
    assert "delete a conversation together with its files" in res.get_json()["error"]
    assert len(names(root, "uploads")) == len(names(root, "metadata")) == 1
    assert upload(ALICE, 40).status_code == 200                              # exactly full
    assert upload(BOB, 60).status_code == 200                                # each account has its own


def test_what_tools_make_counts_like_what_was_uploaded(root, tmp_path):
    upload(ALICE, 50)
    made(ALICE, 40, tmp_path)
    assert file_store.stored_bytes(ALICE) == 90 * KB
    with pytest.raises(file_store.StoreFull, match="one account"):
        made(ALICE, 20, tmp_path)
    assert len(names(root, "outputs")) == 1


def test_a_conversation_goes_on_without_room(root):
    upload(ALICE, 100)
    text = as_user(ALICE, lambda: file_store.create_output_file("run.py", "print(1)"))
    assert file_store.resolve_file_id(text["file_id"]).read_text() == "print(1)"
    with pytest.raises(file_store.StoreFull):
        as_user(ALICE, lambda: file_store.create_output_file("big.txt", "x" * (file_store.ALWAYS_BYTES + 1)))


def test_nobody_is_limited_without_a_limit_or_a_sign_in(root, tmp_path, monkeypatch):
    made(None, 200, tmp_path)
    monkeypatch.delenv(file_store.LIMIT_ENV)
    made(ALICE, 200, tmp_path)


def test_files_that_others_wrote_or_removed_are_counted(root):
    """The gateway's front, a user's own agent and the clean-up write in the same folder."""
    file_id = upload(ALICE, 10).get_json()["files"][0]["file_id"]
    assert file_store.stored_bytes(ALICE) == 10 * KB
    meta = root / "metadata"
    (meta / "file_other.json").write_text(json.dumps({"owner_id": ALICE, "size_bytes": 5 * KB}))
    (meta / "file_half.json").write_text('{"owner_id": "http')
    assert file_store.stored_bytes(ALICE) == 15 * KB
    (meta / "file_half.json").write_text(json.dumps({"owner_id": ALICE, "size_bytes": KB}))
    (meta / f"{file_id}.json").unlink()
    assert file_store.stored_bytes(ALICE) == 6 * KB


def test_a_file_that_is_written_again_counts_once_with_its_new_size(root):
    session = file_store.set_session("t1")
    try:
        for size in (30, 20):
            as_user(ALICE, lambda: file_store.create_output_file("a.txt", "x" * size * KB, overwrite=True))
            assert file_store.stored_bytes(ALICE) == size * KB
    finally:
        file_store.reset_session(session)


def test_a_run_says_which_of_its_files_have_no_link(root, tmp_path):
    upload(ALICE, 95)
    work = tmp_path / "work"
    (work / "maps").mkdir(parents=True)
    (work / "maps" / "large.tif").write_bytes(b"x" * 20 * KB)
    (work / "small.csv").write_bytes(b"x" * KB)
    no_room = []
    kept = as_user(ALICE, lambda: _persist_artifacts(work, set(), no_room))
    assert [k["filename"] for k in kept] == ["small.csv"]
    assert len(no_room) == 1 and no_room[0].startswith("maps/large.tif: Your stored files take")


def test_the_data_of_a_persons_workflows_has_the_same_limit(root):
    def make(user, kilobytes):
        step = {"label": "Look", "prompt": "What is in it?"}
        return user_examples.create(user, {"title": "Tracts", "category": "Census", "steps": [step]},
                                    [("a.csv", io.BytesIO(b"x" * kilobytes * KB))])

    alice, bob = (identity.User(id=who, role=4) for who in (ALICE, BOB))
    first = make(alice, 60)
    with pytest.raises(user_examples.LimitReached, match="all your workflows together"):
        make(alice, 50)
    make(bob, 50)
    # An edit that puts a new file in place of the old one is measured without the old one.
    data = {"title": "Tracts", "category": "Census", "steps": first["steps"]}
    user_examples.update(alice, first["id"], data, [], [("b.csv", io.BytesIO(b"x" * 90 * KB))])


# --- making room ---------------------------------------------------------------------------------

def talk(who, thread):
    mid = conversation(who)
    as_user(who, lambda: mm.save_session_snapshot(mid, {"title": "Flood risk", "threadId": thread,
                                                        "messages": [], "layers": []}))
    return mid


def test_a_conversation_is_deleted_with_its_files_when_asked(store, root, tmp_path):  # noqa: F811
    kept_talk, gone_talk = talk(ALICE, "t1"), talk(ALICE, "t2")
    upload(ALICE, 10, thread="t1"), upload(ALICE, 20, 30, thread="t2")
    made(ALICE, 5, tmp_path, "t2")
    upload(BOB, 7, thread="t2")                       # somebody else's conversation of the same name
    kept = client_as(ALICE).delete(f"/agent/conversations/{kept_talk}").get_json()
    assert "files" not in kept and file_store.stored_bytes(ALICE) == 65 * KB
    gone = client_as(ALICE).delete(f"/agent/conversations/{gone_talk}?files=1").get_json()
    assert gone["files"] == 3
    assert (file_store.stored_bytes(ALICE), file_store.stored_bytes(BOB)) == (10 * KB, 7 * KB)
    assert len(names(root, "uploads")) == 2 and names(root, "outputs") == []


def test_nobody_elses_conversation_loses_files(store, root):  # noqa: F811
    theirs = talk(BOB, "t1")
    upload(BOB, 10), upload(ALICE, 10)
    assert client_as(ALICE).delete(f"/agent/conversations/{theirs}?files=1").status_code == 404
    assert len(names(root, "uploads")) == 2
    assert file_store.delete_conversation_files("t1") == {"files": 0, "bytes": 0}      # nobody is signed in


# --- how much one request may bring --------------------------------------------------------------

def test_a_request_that_is_too_large_is_refused_before_it_is_read(root, monkeypatch):
    monkeypatch.setattr(request_contract, "upload_max_mb", lambda: 1)
    res = upload(ALICE, 600, 600)
    assert (res.status_code, res.get_json()["reason"]) == (413, "too_large")
    assert "1 MB" in res.get_json()["error"]
    assert not (root / "uploads").exists() or names(root, "uploads") == []

    # What it says of itself is enough: nothing more has come yet.
    says = {"CONTENT_LENGTH": str(65 * 1024 * 1024)}
    res = client_as(ALICE).post("/agent/chat", data="{", content_type="application/json", environ_overrides=says)
    assert (res.status_code, res.get_json()["reason"]) == (413, "too_large")


def test_the_page_is_told_the_limit():
    assert server.app.test_client().get("/agent/ui-config").get_json()["max_upload_mb"] == 500


def test_the_gateways_front_has_the_same_limit(monkeypatch):
    from gateway.front import server as front

    monkeypatch.setattr(request_contract, "upload_max_mb", lambda: 1)
    res = front.app.test_client().post("/agent/files/upload", data={"file": (io.BytesIO(b"x" * 2048 * KB), "a.csv")})
    assert (res.status_code, res.get_json()["reason"]) == (413, "too_large")
