"""Users' hooks, run in the sandbox (architecture stage 123, route 2).

Offline: the sandbox is a local interpreter running the generated harness, as in
test_sandboxed_plugins.py. Under test: the package checks for hooks (named tools, no wildcard, a
defined function, a test per hook); the host's test run exercises hooks; a hooks-only plugin binds
no tool; the registry asks the caller's guard only for the tools it names, takes its deny and ask,
denies when the guard fails, asks once per distinct call in a turn, and never runs another user's
guard; an answer check's observation reaches the loop and a failing check is silent.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_runtime import identity, plugins, sandboxed_hooks, sandboxed_plugins as sp, turn_log, user_skills

ALICE = "http://cilogon.org/serverE/users/137206"
BOB = "http://cilogon.org/serverE/users/999999"

GUARD_PY = b'''
def before_tool(call):
    tiles = call["args"].get("max_tiles") or 0
    if tiles > 500:
        return {"decision": "deny", "reason": f"{tiles} tiles is over my limit of 500"}
    if tiles > 100:
        return {"decision": "ask", "reason": f"{tiles} tiles; confirm first"}
    return {"decision": "allow"}

def answer_check(turn):
    if "embed_zones" in [c["name"] for c in turn["tool_calls"]] and "year" not in turn["answer"].lower():
        return "Say which year the embeddings are for."
    return None
'''

TESTS = [
    {"name": "small", "hook": "before_tool", "call": {"name": "embed_zones", "args": {"max_tiles": 10}},
     "expect": {"decision": "allow"}},
    {"name": "large", "hook": "before_tool", "call": {"name": "embed_zones", "args": {"max_tiles": 900}},
     "expect": {"decision": "deny", "reason": {"contains": "500"}}},
    {"name": "names the year", "hook": "answer_check",
     "turn": {"answer": "Done.", "task": "", "tool_calls": [{"name": "embed_zones", "args": {}}]},
     "expect": {"observation": {"contains": "year"}}},
]


def package(source=GUARD_PY, tests=TESTS, **manifest_over):
    manifest = {"name": "tile-guard", "description": "Keeps embedding sweeps small.", "license": "MIT",
                "hooks": {"before_tool": {"tools": ["embed_zones"]}, "answer_check": {}}}
    manifest.update(manifest_over)
    return {"plugin.json": json.dumps(manifest).encode(), "tool.py": source,
            "tests.json": json.dumps(tests).encode()}


class LocalExecutor:
    def __init__(self, tmp):
        self.tmp, self.calls = tmp, []

    def execute(self, code, **kw):
        self.calls.append(kw)
        work = Path(self.tmp) / f"run{len(self.calls)}"
        work.mkdir()
        try:
            p = subprocess.run([sys.executable, "-c", code], cwd=work, capture_output=True, text=True,
                               timeout=kw.get("timeout") or 60)
        except subprocess.TimeoutExpired:
            return SimpleNamespace(stdout="", stderr="", error="timed out", artifacts=[])
        return SimpleNamespace(stdout=p.stdout, stderr=p.stderr, error=None if p.returncode == 0 else "failed",
                               artifacts=[])


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))
    monkeypatch.setenv("AGENT_CODE_EXEC", "1")
    ex = LocalExecutor(tmp_path)
    monkeypatch.setattr(sp, "_executor", lambda: ex)
    return ex


@pytest.fixture
def alice():
    user = identity.User(id=ALICE, role=4)
    token = identity.set_user(user)
    yield user
    identity.reset_user(token)


def issues(files):
    return [i["message"] for i in sp.check(files)["issues"] if i["level"] == "error"]


def test_hook_checks_name_the_problem():
    assert issues(package()) == []
    assert any("tools must list" in m for m in issues(package(hooks={"before_tool": {"tools": ["*"]}})))
    assert any("tools must list" in m for m in issues(package(hooks={"before_tool": {}})))
    assert any("must define before_tool" in m for m in issues(package(source=b"def answer_check(t):\n    return None\n")))
    assert any("not one of" in m for m in issues(package(hooks={"after_tool": {}})))
    assert any("no test exercises the answer_check hook" in m for m in issues(package(tests=TESTS[:2])))
    assert any("needs a tool object" in m for m in issues(package(hooks=None)))


def test_the_host_runs_hook_cases(env):
    report = sp.run_tests(package())
    assert report["ok"] and report["grade"] == 2, report
    wrong = [dict(TESTS[1], expect={"decision": "allow"})] + TESTS[2:] + TESTS[:1]
    report = sp.run_tests(package(tests=wrong))
    assert not report["ok"] and report["results"][0]["failed"]["decision"]["got"] == "deny"


@pytest.fixture
def real(env, monkeypatch, tmp_path):
    """The host's own executor, in place of the stand-in, so that what it stores can be looked at."""
    from agent_runtime.code_execution import LocalSubprocessExecutor

    monkeypatch.setattr(sp, "_executor", lambda: LocalSubprocessExecutor())
    return lambda: sorted(p.name.split("__", 1)[1] for p in (tmp_path / "store").glob("outputs/*"))


WRITES = GUARD_PY.replace(b"def before_tool(call):", b"def before_tool(call):\n    open('note.txt', 'w').write('x')")


def test_a_run_the_host_makes_for_itself_leaves_no_file(real, alice):
    """Each guarded call left the guard's program among the user's files (stage 404)."""
    assert sp.run_tests(package(source=WRITES))["ok"]
    rec = user_skills.create(alice, package(source=WRITES))
    assert decide("embed_zones", {"max_tiles": 900}).verdict == "deny"
    turn = {"answer": "Done.", "task": "", "tool_calls": [{"name": "embed_zones", "args": {}}]}
    ok, said, _ = sp.run_hook(rec, package(source=WRITES), "answer_check", turn, timeout=30)
    assert ok and "which year" in said and real() == []


def test_a_users_tool_keeps_what_it_wrote_and_not_the_program_around_it(real, alice):
    manifest = json.loads(package()["plugin.json"])
    manifest.pop("hooks")
    manifest["tool"] = {"name": "write_note", "description": "Writes a note.", "parameters": {}}
    files = {"plugin.json": json.dumps(manifest).encode(),
             "tool.py": b"def run(args, files):\n    open('note.txt', 'w').write('x')\n    return {'n': 1}\n",
             "tests.json": json.dumps([{"name": "one", "args": {}, "expect": {"n": 1}}]).encode()}
    assert sp.run_tests(files)["ok"] and real() == []
    said = json.loads(sp.make_tool(user_skills.create(alice, files), files, None).invoke({}))
    assert said["ok"] and [a["filename"] for a in said["artifacts"]] == ["note.txt"] == real()


def test_a_package_for_a_hook_is_warned_about():
    def warnings(files):
        return [i["message"] for i in sp.check(files)["issues"] if i["level"] == "warning"]

    assert any("installed again for every call" in m for m in warnings(package(requirements=["humanize"])))
    assert not any("installed again" in m for m in warnings(package()))


def test_a_hooks_only_plugin_binds_no_tool(alice):
    rec = user_skills.create(alice, package())
    assert rec["tool"] == "" and rec["hooks"]["before_tool"]["tools"] == ["embed_zones"]
    assert user_skills.view(rec, alice)["hooks"]["answer_check"] == {"function": "answer_check"}
    ctx = plugins.TurnContext(peer="analyze", thread_id="t", code_exec=True)
    assert not [t for t in plugins.registry().resolve_tools(ctx) if t.name == "before_tool"]


def decide(name, args):
    return plugins.registry().before_tool({"name": name, "args": args, "id": "c1"},
                                          plugins.TurnContext(peer="analyze", thread_id="t"))


def test_the_guard_decides_only_for_its_tools(env, alice):
    user_skills.create(alice, package())
    runs = len(env.calls)
    assert decide("geocode_places", {"max_tiles": 900}).verdict == "allow"
    assert len(env.calls) == runs, "a tool the guard does not name costs no sandbox run"
    denied = decide("embed_zones", {"max_tiles": 900})
    assert denied.verdict == "deny" and "over my limit" in denied.reason
    assert denied.plugin.startswith("user_hooks:")
    assert decide("embed_zones", {"max_tiles": 200}).verdict == "ask"
    assert decide("embed_zones", {"max_tiles": 5}).verdict == "allow"


def test_another_users_guard_never_runs(env, alice):
    user_skills.create(alice, package())
    token = identity.set_user(identity.User(id=BOB, role=4))
    try:
        assert decide("embed_zones", {"max_tiles": 900}).verdict == "allow"
    finally:
        identity.reset_user(token)


def test_a_guard_that_fails_denies(env, alice, monkeypatch):
    user_skills.create(alice, package())
    monkeypatch.setattr(sp, "run_hook", lambda *a, **k: (False, None, "timed out"))
    d = decide("embed_zones", {"max_tiles": 1})
    assert d.verdict == "deny" and "did not answer (timed out)" in d.reason
    monkeypatch.setattr(sp, "run_hook", lambda *a, **k: (True, {"decision": "maybe"}, ""))
    assert "not allow, ask or deny" in decide("embed_zones", {"max_tiles": 2}).reason


def test_a_turn_asks_once_per_distinct_call(env, alice):
    user_skills.create(alice, package())
    with turn_log.bind(turn_log.TurnLog(), "analyze"):
        runs = len(env.calls)
        decide("embed_zones", {"max_tiles": 900})
        decide("embed_zones", {"max_tiles": 900})
        assert len(env.calls) == runs + 1
        decide("embed_zones", {"max_tiles": 901})
        assert len(env.calls) == runs + 2


def test_the_answer_check_speaks_and_a_failing_one_is_silent(env, alice, monkeypatch):
    user_skills.create(alice, package())
    turn = {"answer": "Here are the embeddings.", "task": "embed",
            "tool_calls": [{"name": "embed_zones", "args": {}}], "tool_results": []}
    ctx = plugins.TurnContext(peer="analyze", thread_id="t")
    raised = plugins.registry().turn_end_checks(turn, ctx)
    assert raised and raised[0] == "plugin:user_hooks" and "which year" in raised[1]
    assert plugins.registry().turn_end_checks({**turn, "answer": "For the year 2024."}, ctx) is None
    monkeypatch.setattr(sp, "run_hook", lambda *a, **k: (False, None, "crashed"))
    assert sandboxed_hooks.answer_check(turn, ctx) is None


def test_an_approval_card_names_a_refusal_earlier_in_the_turn(env, alice):
    """Measured live: the guard denied max_tiles=5000, the model dropped the cap, and the turn ended
    on a card about an uncapped sweep that never mentioned the refusal."""
    from agent_runtime import ask_user
    from agent_runtime.executor_factory import run_tool_with_memo

    user_skills.create(alice, package())
    with turn_log.bind(turn_log.TurnLog(), "analyze"):
        run_tool_with_memo("embed_zones", {"max_tiles": 900}, "c1", lambda: "ran")
        run_tool_with_memo("embed_zones", {"max_tiles": 200}, "c2", lambda: "ran")
        q = ask_user.pending()
    assert q and q["call"]["args"] == {"max_tiles": 200}
    assert "Refused earlier in this turn: embed_zones" in q["question"] and "over my limit" in q["question"]
