"""Stage 361: only so many turns work at once, and the others wait in order (``turn_control``).

The number of the server's threads used to be the limit, and with four turns open its health check failed.
"""
from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from agent_runtime import graph_runtime, turn_control as tc  # noqa: E402

ASKED = "which counties have the most dams"      # not small talk, which takes a shorter way


@pytest.fixture(autouse=True)
def empty(monkeypatch):
    monkeypatch.setattr(tc, "_TURNS", {})
    monkeypatch.setattr(tc, "WAIT_S", 0.02)
    monkeypatch.setenv("AGENT_MAX_TURNS", "2")
    monkeypatch.setenv("AGENT_MAX_TURNS_PER_USER", "1")


def asks(owner=None):
    """A turn, and why it waits: a generator that ends when it has a place."""
    turn = tc.begin(owner)
    waits = tc.wait_for_place(turn)
    return turn, waits


def has_place(waits) -> bool:
    return next(waits, None) is None


def test_turns_wait_in_order_and_a_place_goes_to_the_first(monkeypatch):
    first, second, third, fourth = asks(), asks(), asks(), asks()
    assert has_place(first[1]) and has_place(second[1])
    assert next(third[1]) == "Waiting for a free place"
    assert next(fourth[1]) == "Waiting for a free place, 1 before you"
    assert tc.places() == {"working": 2, "waiting": 2}
    tc.end(first[0])
    assert next(fourth[1]) == "Waiting for a free place, 1 before you"      # it is not its turn
    assert has_place(third[1])
    tc.end(second[0])
    assert has_place(fourth[1])
    assert tc.places() == {"working": 2, "waiting": 0}


def test_one_users_turns_leave_room_for_the_others():
    one, two, other = asks("ana"), asks("ana"), asks("ben")
    assert has_place(one[1])
    assert next(two[1]) == "Waiting for one of your other conversations to finish"
    assert has_place(other[1])                      # asked later, and does not wait behind it
    tc.end(other[0])
    assert next(two[1]) == "Waiting for one of your other conversations to finish"
    tc.end(one[0])
    assert has_place(two[1])


def test_callers_without_a_name_share_the_places_only(monkeypatch):
    first, second = asks(None), asks(None)
    assert has_place(first[1]) and has_place(second[1])
    monkeypatch.setenv("AGENT_MAX_TURNS", "0")      # no limit
    assert has_place(asks(None)[1])


def test_a_turn_that_waits_starts_as_soon_as_a_place_is_free(monkeypatch):
    monkeypatch.setattr(tc, "WAIT_S", 30.0)
    first, second, third = asks(), asks(), asks()
    assert has_place(first[1]) and has_place(second[1]) and next(third[1])
    threading.Timer(0.05, tc.end, [first[0]]).start()
    began = time.monotonic()
    assert has_place(third[1])
    assert time.monotonic() - began < 10            # long before it would have said again that it waits


def test_stop_ends_a_turn_that_waits(monkeypatch):
    monkeypatch.setattr(tc, "WAIT_S", 30.0)
    first, second, third = asks(), asks(), asks()
    assert has_place(first[1]) and has_place(second[1]) and next(third[1])
    threading.Timer(0.05, tc.request_cancel, [third[0].id, None]).start()
    began = time.monotonic()
    with pytest.raises(tc.TurnCancelled):
        next(third[1])
    assert time.monotonic() - began < 10


def test_a_full_line_takes_no_more(monkeypatch):
    monkeypatch.setattr(tc, "MAX_WAITING", 1)
    turns = [asks() for _ in range(4)]
    assert has_place(turns[0][1]) and has_place(turns[1][1]) and next(turns[2][1])
    with pytest.raises(tc.TooManyTurns, match="busy"):
        next(turns[3][1])


def test_an_admin_run_takes_no_place():
    tc.begin("ana"), tc.begin("ana")                # admin_run._turn: a handle for Stop, and no more
    assert tc.places() == {"working": 0, "waiting": 0}
    assert has_place(asks("ana")[1])


# --- where a turn begins ------------------------------------------------------------------------

@pytest.fixture
def strategy(monkeypatch):
    import agent_runtime.strategy as strat

    ran = []

    def answer(query, chat_history, cfg):
        ran.append((query, tc.places()))
        return {"orchestration_result": {"messages": []}, "final_answer": "done", "available_agent_names": []}

    monkeypatch.setattr(strat, "get_orchestration_strategy", lambda kind=None: answer)
    monkeypatch.setenv("AGENT_MAX_TURNS", "1")
    return ran


def names(events):
    return [e["event"] for e in events]


def test_a_streamed_turn_says_that_it_waits_and_then_works(strategy):
    other, waits = asks()
    assert has_place(waits)
    events = graph_runtime.stream_agent_query_events(ASKED)
    assert next(events)["event"] == "turn"          # first, so that Stop can name a turn that waits
    waiting = "Waiting for a free place"
    assert next(events) == {"event": "status", "data": {"status": waiting, "message": waiting}}
    assert next(events)["event"] == "keepalive" and not strategy
    tc.end(other)
    assert "completed" in names(events)
    assert strategy == [(ASKED, {"working": 1, "waiting": 0})]
    assert tc.running() == 0


def test_a_streamed_turn_that_is_stopped_or_left_while_it_waits_never_works(strategy):
    other, waits = asks()
    assert has_place(waits)
    events = graph_runtime.stream_agent_query_events(ASKED)
    turn_id = next(events)["data"]["turn_id"]
    next(events)
    tc.request_cancel(turn_id, None)
    assert list(events) == [{"event": "cancelled",
                             "data": {"turn_id": turn_id, "reason": "stopped by the user"}}]
    events = graph_runtime.stream_agent_query_events(ASKED)
    next(events), next(events)
    events.close()                                  # the tab is closed
    assert tc.running() == 1 and not strategy       # only the other one is left


def test_a_turn_that_is_left_as_it_begins_gives_its_place_back(strategy):
    events = graph_runtime.stream_agent_query_events(ASKED)
    while next(events)["event"] != "status":
        pass
    assert tc.places()["working"] == 1
    events.close()
    assert tc.places() == {"working": 0, "waiting": 0}


def test_an_unstreamed_turn_has_a_place_too(strategy):
    graph_runtime.run_agent_query(ASKED)
    assert strategy == [(ASKED, {"working": 1, "waiting": 0})] and tc.running() == 0


# --- what a user starts outside a turn (stage 392) ------------------------------------------------

def test_a_button_waits_a_little_for_a_place_and_then_says_why(monkeypatch):
    mine, waits = asks("ana")
    assert has_place(waits)
    monkeypatch.setattr(tc, "PATIENCE_S", 0.1)
    never = threading.Timer(10, tc.end, [mine])     # so that waiting for ever fails here and does not hang
    never.start()
    with pytest.raises(tc.TooManyTurns, match=r"busy \(waiting for one of your other conversations to finish\)"):
        with tc.in_own_place("ana"):
            raise AssertionError("it ran without a place")
    never.cancel()
    with tc.in_own_place("ben"):
        assert tc.places() == {"working": 2, "waiting": 0}
    assert tc.places() == {"working": 1, "waiting": 0}
    monkeypatch.setattr(tc, "PATIENCE_S", 30.0)
    threading.Timer(0.05, tc.end, [mine]).start()
    with tc.in_own_place("ana"):
        assert tc.places() == {"working": 1, "waiting": 0}


def test_what_a_turn_starts_uses_the_place_of_the_turn():
    mine, waits = asks("ana")
    assert has_place(waits)
    with tc.bound(mine), tc.in_own_place("ana"):
        assert tc.running() == 1
