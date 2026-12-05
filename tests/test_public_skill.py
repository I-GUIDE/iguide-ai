"""The public-skill driver (architecture stage 255), offline: the server's routes and the stream
are replaced, so what is tested is what the driver reads and the order it leaves the store in."""
from __future__ import annotations

from gis_harness import public_skill as ps


def _turn(calls, answer):
    return {"tool_calls": [{"name": n, "args": a} for n, a in calls], "answer": answer,
            "usage": [{}] * (len(calls) + 1), "seconds": 1.0}


def test_loaded_reads_load_skill_by_the_skill_s_name():
    assert ps.loaded(_turn([("load_skill", {"name": "brand-guidelines"})], ""), "brand-guidelines")
    assert not ps.loaded(_turn([("load_skill", {"name": "other"})], ""), "brand-guidelines")
    assert not ps.loaded(_turn([("web_search", {"q": "brand-guidelines"})], ""), "brand-guidelines")


def test_a_run_asks_with_then_without_and_deletes_the_skill(tmp_path):
    log = []
    answers = iter(["Progress: x. Plans: y. Problems: z."] * 3 + ["Here is an update."] * 3)

    def stream(base, body, raw, timeout):
        installed = "uninstall" not in log
        calls = [("load_skill", {"name": "internal-comms"})] if installed else []
        return _turn(calls, next(answers))

    result = ps.run("http://x", "https://github.com/acme/skills", "skills/internal-comms", "Write a 3P update",
                    ["progress", "plans", "problems"], tmp_path, trials=3, stream=stream,
                    importer=lambda *a: log.append("import") or {"id": "sk_1", "name": "internal-comms",
                                                                 "source": {"commit": "a" * 40}},
                    set_installed=lambda b, sid, on: log.append("install" if on else "uninstall"),
                    delete=lambda b, sid: log.append("delete"))
    assert log == ["import", "uninstall", "delete"]
    assert result["summary"]["with"] == {"trials": 3, "loaded": 3, "correct": 3, "median_model_calls": 2}
    assert result["summary"]["without"]["loaded"] == 0 and result["summary"]["without"]["correct"] == 0
    assert (tmp_path / "result.json").exists()


def test_the_skill_is_deleted_even_when_a_turn_raises(tmp_path):
    log = []

    def stream(*a):
        raise RuntimeError("server gone")

    try:
        ps.run("http://x", "u", "", "t", ["x"], tmp_path, trials=1, stream=stream,
               importer=lambda *a: {"id": "sk_1", "name": "n"}, set_installed=lambda *a: None,
               delete=lambda b, sid: log.append(sid))
    except RuntimeError:
        pass
    assert log == ["sk_1"]
