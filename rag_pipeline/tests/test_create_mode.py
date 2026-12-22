"""Create mode (architecture stage 122).

Under test: only the request turns it on (the model cannot); its tools bind only then, never in a
subagent and never without code execution; a draft's paths stay inside the draft; the test tool
reports the host's checks and each case; submitting stores a draft that is not installed, and is
refused for nobody signed in; the single loop is told it is in create mode.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_runtime import create_mode, identity, plugins, sandboxed_plugins as sp, single_loop, user_skills
from rag_pipeline.tests.moderation import listed

ALICE = "http://cilogon.org/serverE/users/137206"
TOOL_PY = "def run(args, files):\n    return {'double': args['x'] * 2}\n"
MANIFEST = {"name": "doubler", "description": "Doubles a number.", "license": "MIT",
            "tool": {"name": "double_a_number", "description": "Double x.",
                     "parameters": {"x": {"type": "number", "description": "A number."}}}}
TESTS = [{"name": "two", "args": {"x": 2}, "expect": {"double": 4}}]


class LocalExecutor:
    def __init__(self, tmp):
        self.tmp, self.n = tmp, 0

    def execute(self, code, **kw):
        self.n += 1
        work = Path(self.tmp) / f"run{self.n}"
        work.mkdir()
        p = subprocess.run([sys.executable, "-c", code], cwd=work, capture_output=True, text=True, timeout=60)
        return SimpleNamespace(stdout=p.stdout, stderr=p.stderr, error=None, artifacts=[])


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))
    monkeypatch.setenv("AGENT_CODE_EXEC_WORK_ROOT", str(tmp_path / "work"))
    (tmp_path / "work").mkdir()
    ex = LocalExecutor(tmp_path)
    monkeypatch.setattr(sp, "_executor", lambda: ex)


@pytest.fixture
def on():
    token = create_mode.set_on(True)
    yield
    create_mode.reset(token)


def tools(session="conv::codeexec"):
    return {t.name: t for t in create_mode.make_create_tools(session)}


def call(t, **kw):
    return json.loads(t.invoke(kw))


def test_only_the_request_turns_it_on():
    assert create_mode.requested({"createMode": True}) and create_mode.requested({"create_mode": "true"})
    assert not create_mode.requested({}) and not create_mode.requested({"createMode": False})


def test_its_tools_bind_only_in_create_mode_and_never_in_a_subagent(on):
    reg = plugins.registry()
    names = lambda **kw: [t.name for t in reg.resolve_tools(  # noqa: E731
        plugins.TurnContext(peer="analyze", thread_id="t", code_exec=True, **kw))]
    assert "plugin_draft_submit" in names()
    assert "plugin_draft_submit" not in names(depth=1)
    token = create_mode.set_on(False)
    try:
        assert "plugin_draft_submit" not in names()
    finally:
        create_mode.reset(token)
    assert not any(reg.flags(n).idempotent for n in ("plugin_draft_write", "plugin_draft_read",
                                                     "plugin_draft_test", "plugin_draft_submit"))


def test_a_drafts_paths_stay_inside_it():
    t = tools()
    assert call(t["plugin_draft_write"], path="tool.py", content=TOOL_PY)["ok"]
    for bad in ("../escape.py", ".env", "/etc/passwd"):
        assert call(t["plugin_draft_write"], path=bad, content="x")["ok"] is False
    assert call(t["plugin_draft_read"], path="tool.py")["content"] == TOOL_PY
    assert call(t["plugin_draft_read"])["files"] == {"tool.py": len(TOOL_PY)}


def test_the_test_tool_reports_checks_then_cases():
    t = tools()
    call(t["plugin_draft_write"], path="tool.py", content=TOOL_PY)
    first = call(t["plugin_draft_test"])
    assert first["ok"] is False and first["stage"] == "checks"
    call(t["plugin_draft_write"], path="plugin.json", content=json.dumps(MANIFEST))
    call(t["plugin_draft_write"], path="tests.json", content=json.dumps([{"name": "two", "args": {"x": 2},
                                                                          "expect": {"double": 5}}]))
    wrong = call(t["plugin_draft_test"])
    assert wrong["stage"] == "tests" and wrong["ok"] is False
    assert wrong["cases"][0]["failed"] == {"double": {"expected": 5, "got": 4}}
    call(t["plugin_draft_write"], path="tests.json", content=json.dumps(TESTS))
    right = call(t["plugin_draft_test"])
    assert right["ok"] and right["grade"] == 2


def test_submit_stores_a_draft_that_is_not_installed():
    t = tools()
    for path, content in (("tool.py", TOOL_PY), ("plugin.json", json.dumps(MANIFEST)), ("tests.json", json.dumps(TESTS))):
        call(t["plugin_draft_write"], path=path, content=content)
    assert "not signed in" in call(t["plugin_draft_submit"])["error"]
    token = identity.set_user(identity.User(id=ALICE, role=4))
    try:
        out = call(t["plugin_draft_submit"])
    finally:
        identity.reset_user(token)
    assert out["ok"] and out["grade"] == 2 and "NOT active" in out["next"]
    alice = identity.User(id=ALICE, role=4)
    rec = user_skills.get(alice, out["submitted"])
    assert rec["draft"] is True and rec["source"] == {"kind": "create_mode"}
    assert user_skills.installed_plugins(alice) == [], "a plugin an agent wrote is not active"


def _prompt(**kw):
    """The single loop's system prompt for a turn (stage 137: the note is its plugin's section)."""
    return single_loop.system_prompt(plugins.TurnContext(peer="analyze", thread_id="t", **kw))


def test_the_single_loop_is_told(on):
    assert "CREATE MODE IS ON" in _prompt(code_exec=True)


def test_the_single_loop_is_not_told_otherwise():
    assert "CREATE MODE IS ON" not in _prompt(code_exec=True)


def test_the_note_comes_with_the_tools_or_not_at_all(on):
    # A draft is tested in the sandbox, so with code execution off the draft tools are not
    # bound. The note used to be added whenever create mode was on, tools or no tools.
    assert "CREATE MODE IS ON" not in _prompt(code_exec=False)
    assert "CREATE MODE IS ON" not in _prompt(code_exec=True, depth=1)      # never a subagent


def _write_all(t, tests=TESTS):
    for path, content in (("tool.py", TOOL_PY), ("plugin.json", json.dumps(MANIFEST)),
                          ("tests.json", json.dumps(tests))):
        call(t["plugin_draft_write"], path=path, content=content)


def test_submitting_again_revises_the_same_draft_until_it_is_installed():
    """Measured live: the re-grounding pass re-ran the loop, which submitted the same draft again
    and was told the name was taken. A revision (a later turn's fix, or that re-run) lands on the
    same item; once the owner installs it, an agent can no longer replace it."""
    t = tools()
    _write_all(t)
    alice = identity.User(id=ALICE, role=4)
    token = identity.set_user(alice)
    try:
        first = call(t["plugin_draft_submit"])
        again = call(t["plugin_draft_submit"])
        assert again["ok"] and again["unchanged"] and again["submitted"] == first["submitted"]
        _write_all(t, TESTS + [{"name": "three", "args": {"x": 3}, "expect": {"double": 6}}])
        revised = call(t["plugin_draft_submit"])
        assert revised["ok"] and revised["submitted"] == first["submitted"] and not revised.get("unchanged")
        rec = user_skills.get(alice, first["submitted"])
        assert rec["draft"] is True and len(rec["verification"]["cases"]) == 2
        assert user_skills.installed_plugins(alice) == []
        user_skills.install(alice, first["submitted"])
        installed = user_skills._install_of(ALICE, first["submitted"])["version"]
        _write_all(t, TESTS + [{"name": "four", "args": {"x": 4}, "expect": {"double": 8}}])
        # Stage 139: once installed, a resubmit is a new version the owner updates to. It was
        # refused here before, which left a user who asked for a fix with no way to get it short
        # of a new name. Either way the agent cannot change what the owner has installed.
        later = call(t["plugin_draft_submit"])
        assert later["ok"] and later["new_version_of_installed"] is True
        assert later["submitted"] == first["submitted"]
        assert user_skills._install_of(ALICE, first["submitted"])["version"] == installed
        assert user_skills.view(user_skills.get(alice, first["submitted"]), alice)["updateAvailable"] is True
    finally:
        identity.reset_user(token)


# --- stage 127: other starting points ------------------------------------------------------

def test_gallery_search_finds_own_and_public_tools_and_not_private_ones_of_others():
    from agent_runtime import sandboxed_plugins as sp

    alice, bob = identity.User(id=ALICE, role=4), identity.User(id="http://cilogon.org/serverE/users/2", role=4)
    files = {"tool.py": TOOL_PY.encode(), "plugin.json": json.dumps(MANIFEST).encode(),
             "tests.json": json.dumps(TESTS).encode()}
    mine = user_skills.create(alice, files)
    other = dict(MANIFEST, name="tripler", description="Triples a number.",
                 tool=dict(MANIFEST["tool"], name="triple_a_number"))
    theirs = user_skills.create(bob, {**files, "plugin.json": json.dumps(other).encode()})
    hits = create_mode.gallery_search(alice, "double a number")
    assert [h["name"] for h in hits] == ["doubler"] and hits[0]["by"] == "you" and hits[0]["verified_grade"] == 2
    assert create_mode.gallery_search(alice, "triples") == [], "another user's private tool is not found"
    listed(bob, theirs["id"])
    found = create_mode.gallery_search(alice, "triples numbers")
    assert found and found[0]["name"] == "tripler" and found[0]["installed"] is False
    assert create_mode.gallery_search(alice, "a") == [], "no usable word"
    assert sp and mine


def test_from_conversation_returns_this_conversations_scripts_and_what_was_produced(monkeypatch, tmp_path):
    from agent_runtime import file_store, session_memory

    token = file_store.set_session("conv-1")
    try:
        file_store.create_output_file("slope_stats.py", "import numpy as np\nprint(np.mean([1, 2, 3]))\n")
        file_store.create_output_file("notes.txt", "not code")
    finally:
        file_store.reset_session(token)
    other = file_store.set_session("conv-2")
    try:
        file_store.create_output_file("someone_elses.py", "print('other conversation')\n")
        session_memory.append_session_actions("thread-1", [
            {"tool": "execute_code", "args": {"label": "slope stats"}, "facts": {"mean": 2.0}}])
        token = file_store.set_session("conv-1")
        try:
            t = {x.name: x for x in create_mode.make_create_tools("conv-1::codeexec", "thread-1")}
            out = call(t["plugin_draft_from_conversation"])
        finally:
            file_store.reset_session(token)
    finally:
        file_store.reset_session(other)
    assert out["ok"] and [s["filename"] for s in out["scripts"]] == ["slope_stats.py"]
    assert "np.mean" in out["scripts"][0]["code"]
    assert any("execute_code" in line for line in out["produced"])
    empty = {x.name: x for x in create_mode.make_create_tools("conv-9::codeexec", "thread-9")}
    token = file_store.set_session("conv-9")
    try:
        assert call(empty["plugin_draft_from_conversation"])["ok"] is False
    finally:
        file_store.reset_session(token)


def test_provenance_is_checked_kept_and_shown():
    from agent_runtime import sandboxed_plugins as sp

    def files(prov):
        return {"tool.py": TOOL_PY.encode(), "tests.json": json.dumps(TESTS).encode(),
                "plugin.json": json.dumps(dict(MANIFEST, provenance=prov)).encode()}

    errors = lambda prov: [i["message"] for i in sp.check(files(prov))["issues"] if i["level"] == "error"]  # noqa: E731
    assert errors({"from": "conversation", "note": "the slope run of this chat"}) == []
    assert any("provenance.from" in m for m in errors({"from": "a dream"}))
    assert any("unknown fields" in m for m in errors({"from": "paper", "trust_me": "yes"}))
    assert any("at most 64" in m for m in errors({"from": "repository", "commit": "x" * 80}))
    alice = identity.User(id=ALICE, role=4)
    rec = user_skills.create(alice, files({"from": "repository", "repo": "owner/name", "commit": "abc123"}))
    assert user_skills.view(rec, alice)["provenance"] == {"from": "repository", "repo": "owner/name", "commit": "abc123"}


def test_the_new_tools_bind_with_the_others(on):
    names = [t.name for t in plugins.registry().resolve_tools(
        plugins.TurnContext(peer="analyze", thread_id="t", code_exec=True))]
    assert {"plugin_gallery_search", "plugin_draft_from_conversation"} <= set(names)
    assert "plugin_gallery_search" in _prompt(code_exec=True) and "plugin_draft_from_conversation" in _prompt(code_exec=True)


def test_the_draft_test_summary_keeps_what_a_failing_case_was_called_with():
    """Stage 129: without it the model saw 'expected 3, got missing' and could not tell that its
    tool never looked where the host put the file."""
    called = {"args": ["file", "title"], "files": {"file": "/work/_iguide_plugin/tests/x.geojson"}}
    out = create_mode._summary({"ok": False, "results": [
        {"name": "c", "ok": False, "failed": {"n": {"expected": 3, "got": ["__missing__"]}},
         "called_with": called}]})
    assert out["cases"][0]["called_with"] == called
    assert "args[param] and files[param]" in create_mode.PACKAGE_SPEC


def test_a_refused_submit_with_none_stored_after_it_is_handed_back():
    """Stage 252: on the server's run of stage 244, all nine trials whose submit was refused went
    on to a passing test, never submitted again, and answered that the tool was ready."""
    from agent_runtime import plugins

    def result(name, payload):
        return {"name": name, "tool_call_id": name, "content": json.dumps(payload)}

    refused = result("plugin_draft_submit", {"ok": False, "error": "test 'c': the quoted result is not in README.md"})
    passed = result("plugin_draft_test", {"ok": True, "grade": 2})
    stored = result("plugin_draft_submit", {"ok": True, "submitted": "skill_1", "name": "geodist"})
    turn = {"answer": "Your tool is ready under Tools.", "tool_calls": [], "tool_results": [refused, passed]}
    observation = create_mode.unstored_submit(turn)
    assert observation and "nothing is stored" in observation and "not in README.md" in observation
    assert create_mode.unstored_submit(dict(turn, tool_results=[refused, passed, stored])) is None
    assert create_mode.unstored_submit(dict(turn, tool_results=[passed])) is None, "no submit is not this check's"
    assert create_mode.unstored_submit(dict(turn, tool_results=[stored, refused])) is not None

    raised = plugins.registry().turn_end_checks(turn, plugins.TurnContext(peer="code", thread_id="t"))
    assert raised and raised[0] == "plugin:create_mode"
