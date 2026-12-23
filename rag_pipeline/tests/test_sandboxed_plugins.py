"""Tool plugins users write, run in the sandbox (architecture stage 121).

Offline: the sandbox is a fake executor that runs the generated harness with this Python in a
temporary directory, which exercises the harness, the result marker and the comparison rules
without Docker. The real sandbox run is recorded in the stage's entry.

Under test: the package checks name the problem; the host's test run grades a package and refuses
a failing one; the store keeps a plugin's grade, refuses to list a grade-3 one, keeps a create-mode
draft uninstalled until its owner installs it, and refuses two installed tools of one name; the
user_plugins gate opens only for a caller with a plugin installed, and the tool it builds runs the
plugin through the executor.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_runtime import catalogue, identity, plugins, sandboxed_plugins as sp, user_skills
from rag_pipeline.tests.moderation import listed, taken_down

ALICE = "http://cilogon.org/serverE/users/137206"
BOB = "http://cilogon.org/serverE/users/999999"

TOOL_PY = b'''
def run(args, files):
    text = open(files["doc"]).read() if files.get("doc") else args.get("text", "")
    words = text.split()
    with open("out/words.txt", "w") as f:
        f.write("\\n".join(words))
    return {"count": len(words), "first": words[0] if words else None, "upper": args.get("upper", False)}
'''


def package(**over):
    manifest = {"name": "word-count", "description": "Counts words.", "license": "MIT",
                "tool": {"name": "count_words_tool", "description": "Count the words in a text or a file.",
                         "parameters": {"text": {"type": "string", "default": "", "description": "Text."},
                                        "doc": {"type": "file", "default": "", "description": "A text file."}}}}
    manifest.update(over.pop("manifest", {}))
    files = {"plugin.json": json.dumps(manifest).encode(), "tool.py": TOOL_PY,
             "tests.json": json.dumps([{"name": "three words", "args": {"text": "a b c"},
                                        "expect": {"count": 3, "first": "a"}}]).encode(),
             "tests/doc.txt": b"one two"}
    files.update(over)
    return files


class LocalExecutor:
    """Runs the harness with this interpreter, in a temp dir, as the sandbox would."""

    def __init__(self, tmp):
        self.tmp, self.calls = tmp, []

    def execute(self, code, **kw):
        self.calls.append(kw)
        work = Path(self.tmp) / f"run{len(self.calls)}"
        work.mkdir()
        for spec in kw.get("input_files") or []:
            (work / spec["dest"]).write_bytes(Path(spec["source"]).read_bytes())
        p = subprocess.run([sys.executable, "-c", code], cwd=work, capture_output=True, text=True, timeout=60)
        return SimpleNamespace(stdout=p.stdout, stderr=p.stderr, error=None if p.returncode == 0 else "failed",
                               artifacts=[], exit_code=p.returncode)


@pytest.fixture
def local(monkeypatch, tmp_path):
    ex = LocalExecutor(tmp_path)
    monkeypatch.setattr(sp, "_executor", lambda: ex)
    return ex


@pytest.fixture(autouse=True)
def store(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))


def user(uid):
    return identity.User(id=uid, role=4)


# --- checks ---------------------------------------------------------------------------------

def test_a_good_package_passes_the_checks():
    c = sp.check(package())
    assert c["ok"], c["issues"]
    assert c["tool"]["name"] == "count_words_tool" and c["kind"] == "plugin"


@pytest.mark.parametrize("over,needle", [
    ({"plugin.json": b"{"}, "not valid JSON"),
    ({"manifest": {"name": "Word Count"}}, "is not valid"),
    ({"manifest": {"tool": {"name": "X", "description": "d"}}}, "must be 3 to 48"),
    ({"manifest": {"tool": {"name": "admin_boundary", "description": "d"}}}, "already has"),
    ({"manifest": {"tool": {"name": "count_words_tool", "description": "d",
                            "parameters": {"n": {"type": "dataframe"}}}}}, "type must be one of"),
    ({"tool.py": b"def other(a, f):\n    return {}\n"}, "must define run"),
    ({"manifest": {"requirements": ["torch"]}}, "outside what the sandbox may install"),
    ({"tests.json": b"[]"}, "1 to 20 cases"),
    ({"tests.json": json.dumps([{"args": {}, "files": {"doc": "tests/none.txt"}}]).encode()}, "is not in the plugin"),
])
def test_the_checks_name_the_problem(over, needle):
    c = sp.check(package(**over))
    assert not c["ok"] and any(needle in i["message"] for i in c["issues"]), c["issues"]


def test_a_package_whose_tests_check_nothing_is_warned():
    c = sp.check(package(**{"tests.json": json.dumps([{"args": {"text": "x"}}]).encode()}))
    assert c["ok"] and any("can be kept but not listed" in i["message"] for i in c["issues"])


# --- the host's test run --------------------------------------------------------------------

def test_the_host_runs_the_tests_and_grades(local):
    r = sp.run_tests(package())
    assert r["ok"] and r["grade"] == 2 and r["results"][0]["result"]["count"] == 3
    unchecked = sp.run_tests(package(**{"tests.json": json.dumps([{"args": {"text": "x"}}]).encode()}))
    assert unchecked["ok"] and unchecked["grade"] == 3


def test_a_failing_case_and_a_crash_are_reported(local):
    wrong = sp.run_tests(package(**{"tests.json": json.dumps(
        [{"name": "w", "args": {"text": "a b"}, "expect": {"count": 3}}]).encode()}))
    assert not wrong["ok"] and wrong["results"][0]["failed"] == {"count": {"expected": 3, "got": 2}}
    crash = sp.run_tests(package(**{"tool.py": b"def run(a, f):\n    raise ValueError('nope')\n"}))
    assert not crash["ok"] and "ValueError: nope" in crash["results"][0]["error"]


def test_a_packaged_test_file_is_read(local):
    r = sp.run_tests(package(**{"tests.json": json.dumps(
        [{"args": {}, "files": {"doc": "tests/doc.txt"}, "expect": {"count": 2, "first": "one"}}]).encode()}))
    assert r["ok"], r


def test_approx_and_contains(local):
    r = sp.run_tests(package(**{"tests.json": json.dumps([{"args": {"text": "alpha beta"}, "expect": {
        "count": {"approx": 2.0004, "tol": 0.001}, "first": {"contains": "alp"}}}]).encode()}))
    assert r["ok"], r


# --- the store ------------------------------------------------------------------------------

def test_the_store_keeps_the_grade_and_refuses_a_failing_plugin(local):
    rec = user_skills.create(user(ALICE), package())
    assert rec["kind"] == "plugin" and rec["tool"] == "count_words_tool" and rec["verification"]["grade"] == 2
    view = user_skills.view(rec, user(ALICE), full=True)
    assert "def run(" in view["entrySource"] and "count_words_tool" in view["pluginJson"]
    with pytest.raises(user_skills.Invalid, match="tests did not pass"):
        user_skills.create(user(ALICE), package(manifest={"name": "word-count-two"}, **{"tests.json": json.dumps(
            [{"args": {"text": "a"}, "expect": {"count": 9}}]).encode()}))


def test_what_cannot_be_kept_is_refused_before_its_tests_run(local, monkeypatch):
    """Stage 392: the tests take up to three minutes of the sandbox."""
    kept = user_skills.create(user(ALICE), package())
    ran = len(local.calls)
    with pytest.raises(user_skills.Conflict):
        user_skills.create(user(ALICE), package())
    with pytest.raises(user_skills.NotFound):
        user_skills.update(user(BOB), kept["id"], package())
    monkeypatch.setenv("AGENT_SKILLS_MAX_PER_USER", "1")
    with pytest.raises(user_skills.LimitReached):
        user_skills.create(user(ALICE), package(manifest={"name": "word-count-two"}))
    assert len(local.calls) == ran


def test_the_tests_of_a_tool_run_in_a_place_of_its_owners_turns(local, monkeypatch):
    from agent_runtime import turn_control

    monkeypatch.setenv("AGENT_MAX_TURNS_PER_USER", "1")
    monkeypatch.setattr(turn_control, "_TURNS", {})
    monkeypatch.setattr(turn_control, "PATIENCE_S", 0)
    with turn_control.in_place(ALICE):
        with pytest.raises(user_skills.Busy, match="Try again"):
            user_skills.create(user(ALICE), package())
        assert not local.calls
        user_skills.create(user(BOB), package())                 # nobody waits for somebody else's turn
    user_skills.create(user(ALICE), package())


def test_a_grade_three_plugin_is_kept_but_not_listed(local):
    rec = user_skills.create(user(ALICE), package(**{"tests.json": json.dumps([{"args": {"text": "x"}}]).encode()}))
    assert rec["verification"]["grade"] == 3
    with pytest.raises(user_skills.Invalid, match="grade 3"):
        catalogue.ask(user(ALICE), rec["id"])


def test_a_listed_plugin_edited_to_grade_three_stays_as_it_was_for_everyone(local):
    """Stage 343: an update must not slip a version past the check that a listing has to pass."""
    rec = user_skills.create(user(ALICE), package())
    listed(user(ALICE), rec["id"])
    edited = user_skills.update(
        user(ALICE), rec["id"], package(**{"tests.json": json.dumps([{"args": {"text": "x"}}]).encode()}))
    assert edited["verification"]["grade"] == 3
    assert user_skills.get(user(BOB), rec["id"])["verification"]["grade"] == 2
    with pytest.raises(user_skills.Invalid, match="grade 3"):
        catalogue.ask(user(ALICE), rec["id"])


def test_a_draft_waits_for_its_owner_to_install_it(local):
    rec = user_skills.create(user(ALICE), package(), install=False, draft=True)
    assert user_skills.installed_plugins(user(ALICE)) == []
    assert user_skills.view(rec, user(ALICE))["draft"] is True
    user_skills.install(user(ALICE), rec["id"])
    assert [r["id"] for r, _f in user_skills.installed_plugins(user(ALICE))] == [rec["id"]]
    assert user_skills.get(user(ALICE), rec["id"])["draft"] is False


def test_two_installed_tools_of_one_name_are_refused(local):
    a = user_skills.create(user(ALICE), package())
    listed(user(ALICE), a["id"])
    user_skills.create(user(BOB), package(manifest={"name": "word-count-b"}))
    with pytest.raises(user_skills.Conflict, match="tool is named"):
        user_skills.install(user(BOB), a["id"])


# --- the turn -------------------------------------------------------------------------------

def test_the_gate_opens_only_for_a_caller_with_a_plugin_and_the_tool_runs(local, tmp_path, monkeypatch):
    reg = plugins.registry()
    ctx = lambda: plugins.TurnContext(peer="analyze", thread_id="t", code_exec=True)  # noqa: E731
    token = identity.set_user(user(ALICE))
    try:
        assert "count_words_tool" not in [t.name for t in reg.resolve_tools(ctx())]
        user_skills.create(user(ALICE), package())
        tools = {t.name: t for t in reg.resolve_tools(ctx())}
        assert "count_words_tool" in tools
        out = json.loads(tools["count_words_tool"].invoke({"text": "x y z w"}))
        assert out["ok"] and out["result"]["count"] == 4 and out["verified"] == 2
    finally:
        identity.reset_user(token)
    assert "count_words_tool" not in [t.name for t in reg.resolve_tools(ctx())], "Alice's tool is hers"


# --- stage 129: a file parameter reaches the tool in args too -------------------------------

ARGS_READER = b'''
def run(args, files):
    path = args.get("doc")
    if not path:
        return {"count": None}
    return {"count": len(open(path).read().split()), "same": path == files.get("doc")}
'''


def test_a_file_parameter_reaches_the_tool_in_args_as_well_as_files(local, tmp_path):
    """Live, 2026-12-01: a drafted tool gated its file on args["file"], the host passed the path
    only in files, and five test runs failed with 'expected 3, got missing' and nothing else."""
    r = sp.run_tests(package(**{"tool.py": ARGS_READER, "tests.json": json.dumps(
        [{"args": {}, "files": {"doc": "tests/doc.txt"}, "expect": {"count": 2, "same": True}}]).encode()}))
    assert r["ok"], r
    # The turn path hands the harness a staged path (not packaged): the same rule holds there.
    staged = tmp_path / "staged.txt"
    staged.write_text("a b c")
    out = local.execute(sp._harness(package(**{"tool.py": ARGS_READER}), "tool.py",
                                    [{"name": "t", "args": {}, "files": {"doc": str(staged)}}]))
    assert sp._parse(out.stdout)[0]["result"] == {"count": 3, "same": True}


def test_a_failing_case_says_what_the_tool_was_called_with(local):
    r = sp.run_tests(package(**{"tests.json": json.dumps(
        [{"name": "w", "args": {"text": "a b"}, "files": {"doc": "tests/doc.txt"},
          "expect": {"count": 3}}]).encode()}))
    row = r["results"][0]
    assert not r["ok"] and row["called_with"]["args"] == ["doc", "text"]
    assert row["called_with"]["files"]["doc"].endswith("tests/doc.txt")
    crash = sp.run_tests(package(**{"tool.py": b"def run(a, f):\n    raise ValueError('nope')\n"}))
    assert crash["results"][0]["called_with"] == {"args": ["text"], "files": {}}
    passing = sp.run_tests(package())
    assert "called_with" not in passing["results"][0]


def test_contains_reads_text_as_text(local):
    """Live, 2026-12-01: an expected "Card \u2014 Sample Points" never matched a result holding
    exactly that, because the comparison escaped the result as ASCII JSON first."""
    tool = "def run(args, files):\n    return {'card': '# Card \u2014 Sample\\n\\n## Size', 'rows': ['caf\u00e9', 'b']}\n"
    r = sp.run_tests(package(**{"tool.py": tool.encode("utf-8"), "tests.json": json.dumps([{"args": {}, "expect": {
        "card": {"contains": "card \u2014 sample"}, "rows": {"contains": "caf\u00e9"},
        "card ": {"contains": "nothing"}}}]).encode()}))
    failed = r["results"][0]["failed"]
    assert set(failed) == {"card "}, failed
    multiline = sp.run_tests(package(**{"tool.py": tool.encode("utf-8"), "tests.json": json.dumps(
        [{"args": {}, "expect": {"card": {"contains": "Sample\n\n## Size"}}}]).encode()}))
    assert multiline["ok"], multiline


# --- the gallery's turn rules, for a tool plugin (stage 245) --------------------------------

def test_a_public_tool_plugin_reaches_only_installers_and_a_takedown_removes_it(local):
    """plugin-system-plan.md, The plugin gallery, "Done when": "a public plugin is absent from the
    turn of a user who has not installed it" and "a takedown removes the plugin from an installer's
    next turn". Held for skills since stage 115; here for a tool plugin, whose code is what runs."""
    reg = plugins.registry()

    def tools_of(uid):
        token = identity.set_user(user(uid))
        try:
            ctx = plugins.TurnContext(peer="analyze", thread_id="t", code_exec=True)
            return [t.name for t in reg.resolve_tools(ctx)]
        finally:
            identity.reset_user(token)

    item = user_skills.create(user(ALICE), package())
    listed(user(ALICE), item["id"])
    assert "count_words_tool" in tools_of(ALICE)
    assert "count_words_tool" not in tools_of(BOB), "public is not installed"
    user_skills.install(user(BOB), item["id"])
    assert "count_words_tool" in tools_of(BOB)
    taken_down(item["id"])
    assert "count_words_tool" not in tools_of(BOB), "a takedown reaches the installer's next turn"
    assert user_skills.list_for(user(BOB))["market"] == []


# --- a tolerance means what it says on decimals (stage 246) -----------------------------------

BIG_TOOL = b"def run(args, files):\n    return {'y_m': 4139145.7}\n"


def test_a_tolerance_equal_to_the_difference_passes_at_any_magnitude(local):
    """C11 on the scratch server (create-lumen-c8-11): a tool rounding to 0.1 m returned
    4139145.7 against {"approx": 4139145.6, "tol": 0.1}, and the case failed, because in binary the
    difference is 0.1000000000931. The author wrote 0.1 and meant it; a tighter tolerance still
    fails."""
    def run(tol):
        files = package(**{"tool.py": BIG_TOOL, "tests.json": json.dumps([
            {"name": "y", "args": {}, "expect": {"y_m": {"approx": 4139145.6, "tol": tol}}}]).encode()})
        return sp.run_tests(files)["results"][0]["ok"]
    assert run(0.1) is True
    assert run(0.09) is False
    assert run(0.0999) is False
