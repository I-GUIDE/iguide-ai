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


DOCKER_STATS = "\n".join([
    '{"Name":"iguide-agent-u-71f09adb66ab","MemUsage":"637.6MiB / 2GiB","CPUPerc":"0.40%"}',
    '{"Name":"iguide-agent-w-1","MemUsage":"552.9MiB / 2GiB","CPUPerc":"0.10%"}',
    '{"Name":"g-front","MemUsage":"180MiB / 7.7GiB","CPUPerc":"0.20%"}',
    '{"Name":"iguide-agent-u-c8efa5711ca8","MemUsage":"1.1GiB / 2GiB","CPUPerc":"130.0%"}',
])


def test_one_sample_reads_the_agents_memory_and_the_hosts_free_memory():
    """Stage 288: users per host needs memory under load, sampled while the probe runs."""
    meminfo = "MemTotal: 16000000 kB\nMemAvailable:    8192000 kB\n"
    s = P.sample(docker=lambda: DOCKER_STATS, meminfo=lambda: meminfo, clock=lambda: 12.5)
    assert s["t"] == 12.5 and s["available_mib"] == 8000
    assert s["agents"] == {"iguide-agent-u-71f09adb66ab": 637.6, "iguide-agent-w-1": 552.9,
                           "iguide-agent-u-c8efa5711ca8": 1126.4}          # g-front is not an agent


def test_samples_summarise_to_the_peaks_and_an_estimate_per_host():
    samples = [{"t": 0, "available_mib": 8000, "agents": {"a": 550.0}},
               {"t": 7, "available_mib": 6500, "agents": {"a": 640.0, "b": 900.0}},
               {"t": 14, "available_mib": 7000, "agents": {"a": 640.0, "b": 700.0}}]
    out = P.summarise(samples)
    assert out == {"samples": 3, "peak_agents": 2, "peak_agent_mib": 900.0, "peak_total_mib": 1540.0,
                   "min_available_mib": 6500,
                   # What the host had before the agents plus what they held, per peak agent, at 80%.
                   "agents_per_host_at_80pct": int((6500 + 1540.0) * 0.8 // 900.0)}
    assert P.summarise([]) == {"samples": 0}


def test_a_sample_that_cannot_reach_docker_is_recorded_not_raised():
    def broken():
        raise FileNotFoundError("docker")
    s = P.sample(docker=broken, meminfo=lambda: "MemAvailable: 1024 kB\n", clock=lambda: 1.0)
    assert s["agents"] == {} and s["error"] == "FileNotFoundError" and s["available_mib"] == 1


def test_the_sampler_reads_from_start_to_stop_and_once_more_at_the_end():
    n = iter(range(100))
    with P.Sampler(0.01, take=lambda: {"t": next(n), "agents": {}}) as sampler:
        import time
        time.sleep(0.05)
    ts = [s["t"] for s in sampler.samples]
    assert len(ts) >= 3 and ts == sorted(ts) and ts[0] == 0
