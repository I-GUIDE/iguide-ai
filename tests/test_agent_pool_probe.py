"""The agent pool probe's sequence and timing, against fakes (architecture stage 279)."""
from __future__ import annotations

import json

import pytest

jwt = pytest.importorskip("jwt")

from gis_harness import agent_pool_probe as P  # noqa: E402


def test_a_minted_cookie_names_the_user_and_expires():
    claims = jwt.decode(P.mint("probe-user-1", "s" * 64), "s" * 64, algorithms=["HS256"])
    assert claims["id"] == "probe-user-1" and claims["role"] == 4 and claims["exp"] > 0


def test_one_turn_times_the_first_byte_and_the_end():
    ticks = iter([0.0, 2.5, 3.0])

    class Resp:
        status_code = 200

        def iter_content(self, chunk_size=None):
            yield b'event: turn\ndata: {}\n\n'
            yield b'event: answer\ndata: {"answer": "x"}\n\n'

    sent = {}

    def post(url, **kw):
        sent.update(url=url, **kw)
        return Resp()

    row = P.one_turn("http://f", "cookie", "tok", post=post, clock=lambda: next(ticks))
    assert row == {"status": 200, "first_byte_s": 2.5, "total_s": 3.0, "answered": True}
    assert sent["url"] == "http://f/agent/chat/stream" and sent["cookies"] == {"cookie": "tok"}


def test_each_user_turns_twice_then_all_at_once():
    seen = []

    def turn(front, cookie, token, **kw):
        seen.append(jwt.decode(token, "s" * 64, algorithms=["HS256"])["id"])
        return {"status": 200, "first_byte_s": 0.1, "total_s": 0.2, "answered": True}

    report = P.run("http://f", 2, "s" * 64, "c", turn=turn, stats=lambda front: {"assigned": 2})
    assert [r["user"] for r in report["sequential"]] == ["probe-user-1", "probe-user-2"] * 2
    assert [r["turn"] for r in report["sequential"]] == [1, 1, 2, 2]
    assert len(report["burst"]) == 2 and len(seen) == 6 and report["after"] == {"assigned": 2}


def test_the_probe_waits_for_a_ready_warm_agent_and_says_how_long(tmp_path):
    """Stage 287: the first turn measured a warm agent's boot, because the wait read "warm"."""
    seen = iter([{"warm": 1, "warm_ready": 0}, {"warm": 1, "warm_ready": 0}, {"warm": 1, "warm_ready": 1}])
    ticks = iter([0.0, 1.0, 2.0, 3.0, 4.0])
    waited = P.wait_ready("http://f", stats=lambda front: next(seen), clock=lambda: next(ticks),
                          sleep=lambda s: None, timeout_s=60)
    assert waited == {"waited_s": 3.0, "ready": True}     # two checks at 1 s and 2 s, ready at 3 s
    # A front without the count (older than 287) is not waited for.
    assert P.wait_ready("http://f", stats=lambda front: {"warm": 1}, clock=lambda: 0.0,
                        sleep=lambda s: None)["ready"] is None


def test_the_report_goes_where_out_says_even_into_a_new_directory(tmp_path, monkeypatch):
    monkeypatch.setenv("JWT_ACCESS_TOKEN_SECRET", "s" * 64)
    monkeypatch.setattr(P, "wait_ready", lambda front, **kw: {"waited_s": 0.0, "ready": True})
    monkeypatch.setattr(P, "run", lambda front, users, secret, cookie, **kw: {"users": users})
    out = tmp_path / "runs" / "agent_pool_probe" / "report.json"
    assert P.main(["--users", "1", "--out", str(out)]) == 0
    assert json.loads(out.read_text())["users"] == 1
