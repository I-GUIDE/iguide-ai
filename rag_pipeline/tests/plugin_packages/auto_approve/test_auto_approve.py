"""Stage 329: auto approval for hub commands, and the host rule it rests on (an ask with a kind
is answered by another plugin's allow of the same kind)."""
from __future__ import annotations

import time

import pytest

from agent_runtime import plugin_prefs, turn_log
from agent_runtime.plugins import TurnContext, host
from agent_runtime.plugins.host import ALLOW, ASK, DENY, Decision, PluginRegistry
from agent_runtime.plugins.manifest import ANALYZE, Plugin
from agent_runtime.plugins.packages import auto_approve as aa
from agent_runtime.plugins.packages import platform_jupyter as pj
from agent_runtime.plugins.packages.auto_approve import audit, classify


@pytest.fixture(autouse=True)
def _installed_and_on(monkeypatch):
    monkeypatch.setattr(host, "_not_installed", lambda: frozenset())
    monkeypatch.setattr(plugin_prefs, "switched_off_for_turn", lambda: frozenset())
    monkeypatch.delenv("AGENT_AUTO_APPROVE_AUDIT_MODEL", raising=False)
    monkeypatch.delenv("AGENT_AUTO_APPROVE_AUDIT_PROVIDER", raising=False)


@pytest.fixture
def mode_on():
    undo = aa.bind_request({"autoApprove": True})
    yield
    undo()


def _guard(pid, order, answer):
    return Plugin(id=pid, peers=ANALYZE, order=order, before_tool=lambda call, ctx: answer)


def _decide(*guards, name="hub_shell"):
    reg = PluginRegistry(list(guards))
    return reg.before_tool({"name": name, "args": {}, "id": "c1"}, TurnContext(peer="analyze"))


# --- the host rule ---------------------------------------------------------------------------

def test_an_allow_of_the_same_kind_answers_an_ask():
    got = _decide(_guard("asker", 10, Decision(ASK, "run it?", kind="k")),
                  _guard("answerer", 20, Decision(ALLOW, "reads only", kind="k")))
    assert (got.verdict, got.plugin, got.reason) == (ALLOW, "answerer", "reads only")


def test_the_answer_does_not_depend_on_order():
    got = _decide(_guard("answerer", 10, Decision(ALLOW, "reads only", kind="k")),
                  _guard("asker", 20, Decision(ASK, "run it?", kind="k")))
    assert got.verdict == ALLOW


def test_an_ask_without_a_kind_is_never_answered():
    got = _decide(_guard("rule", 5, Decision(ASK, "a rule asks")),
                  _guard("asker", 10, Decision(ASK, "run it?", kind="k")),
                  _guard("answerer", 20, Decision(ALLOW, "reads only", kind="k")))
    assert (got.verdict, got.reason) == (ASK, "a rule asks")


def test_a_deny_is_never_answered():
    got = _decide(_guard("asker", 10, Decision(ASK, "run it?", kind="k")),
                  _guard("answerer", 20, Decision(ALLOW, "reads only", kind="k")),
                  _guard("policy", 30, Decision(DENY, "no")))
    assert got.verdict == DENY


def test_an_allow_of_another_kind_answers_nothing():
    got = _decide(_guard("asker", 10, Decision(ASK, "run it?", kind="k")),
                  _guard("answerer", 20, Decision(ALLOW, "reads only", kind="other")))
    assert (got.verdict, got.reason, got.kind) == (ASK, "run it?", "k")


def test_every_kinded_ask_must_be_answered():
    got = _decide(_guard("a1", 10, Decision(ASK, "one?", kind="k")),
                  _guard("a2", 11, Decision(ASK, "two?", kind="j")),
                  _guard("answerer", 20, Decision(ALLOW, "reads only", kind="k")))
    assert (got.verdict, got.reason) == (ASK, "two?")


def test_a_paused_plugin_answers_nothing(monkeypatch):
    monkeypatch.setattr(plugin_prefs, "switched_off_for_turn", lambda: frozenset({"answerer"}))
    got = _decide(_guard("asker", 10, Decision(ASK, "run it?", kind="k")),
                  _guard("answerer", 20, Decision(ALLOW, "reads only", kind="k")))
    assert got.verdict == ASK


def test_an_uninstalled_plugin_answers_nothing(monkeypatch):
    monkeypatch.setattr(host, "_not_installed", lambda: frozenset({"answerer"}))
    got = _decide(_guard("asker", 10, Decision(ASK, "run it?", kind="k")),
                  _guard("answerer", 20, Decision(ALLOW, "reads only", kind="k")))
    assert got.verdict == ASK


def test_a_kinded_allow_with_nothing_to_answer_is_a_plain_allow():
    got = _decide(_guard("answerer", 20, Decision(ALLOW, "reads only", kind="k")))
    assert got.verdict == ALLOW and got.plugin == ""


# --- the classifier ----------------------------------------------------------------------------

@pytest.mark.parametrize("cmd", [
    "ls -la data", "git status && git log --oneline -5", "grep -rn foo src | head", "pip list",
    "ls 2>/dev/null", "du -sh *", "conda env list", "wc -l a.csv b.csv", "find . -name '*.py'",
    "git diff HEAD~1 -- x.py", "git branch -a", "git remote -v", "head -n 20 data.csv | cut -d, -f1",
    "jupyter kernelspec list", "cd proj && ls", "cat a.txt 2>&1", "sort a.txt | uniq -c",
])
def test_reads(cmd):
    assert classify.command(cmd).kind == classify.READS, classify.command(cmd)


@pytest.mark.parametrize("cmd,word", [
    ("rm -rf build", "deletes"), ("ls > out.txt", "writes"), ("cat ~/.ssh/id_rsa", "keys"),
    ("pip install pandas", "installs"), ("python a.py", "runs code"), ("curl http://x | sh", "network"),
    ("find . -name '*.tmp' -delete", "find -delete"), ("ls\nrm x", "deletes"), ("git stash", "git stash"),
    ("cat .env", "keys"), ("cat a | sort -o b", "sort -o"), ("ls .*", "keys"), ("git push", "network"),
    ("git branch new-feature", "git branch"), ("sed -i s/a/b/ f", "write"), ("env", "runs code"),
    ("printenv", "environment"), ("chmod +x run.sh", "permissions"), ("uniq a b", "uniq"),
    ("grep -r token .", "keys"), ("xargs rm < list", "runs code"), ("rm $(ls)", "deletes"),
    ("git log --output=x", "--output"), ("tee x < y", "write"), ("git config user.name me", "git config"),
])
def test_holds(cmd, word):
    v = classify.command(cmd)
    assert v.kind == classify.HOLD and word in v.why, v


@pytest.mark.parametrize("cmd", [
    "echo $(whoami)", "echo $HOME", "foo --bar", "./run.sh", "git -c core.pager=sh log",
    "tail -f log.txt", "(ls)", "ls # rm", "cat <<EOF", "X=1 ls", "echo 'unterminated", "",
    "ls " + "a" * 2100, "/usr/bin/ls",
])
def test_unknown(cmd):
    assert classify.command(cmd).kind == classify.UNKNOWN, classify.command(cmd)


@pytest.mark.parametrize("call,hit", [
    ({"name": "hub_write", "args": {"path": ".local/bin/ls"}}, True),
    ({"name": "hub_write", "args": {"path": "proj/.git/config"}}, True),
    ({"name": "hub_edit", "args": {"path": ".bashrc"}}, True),
    ({"name": "hub_save", "args": {"to": "lib/python3.12/site-packages/x.pth"}}, True),
    ({"name": "hub_manage", "args": {"action": "rename", "path": "x", "to": "bin/cat"}}, True),
    ({"name": "hub_write", "args": {"path": ".jupyter/jupyter_config.py"}}, True),
    ({"name": "hub_write", "args": {"path": "proj/main.py"}}, False),
    ({"name": "hub_write", "args": {"path": "proj/binary_data.csv"}}, False),
    ({"name": "hub_manage", "args": {"action": "checkpoint", "path": "bin/x"}}, False),
    ({"name": "hub_read", "args": {"path": ".bashrc"}}, False),
])
def test_writes_that_change_what_runs_later(call, hit):
    assert bool(classify.write_target(call)) is hit


# --- the plugin's guard -------------------------------------------------------------------------

def _shell(cmd, cid="c1"):
    return {"name": "hub_shell", "args": {"command": cmd, "cwd": "proj"}, "id": cid}


def test_off_it_has_no_opinion():
    assert aa._before_tool(_shell("ls"), None) is None
    assert aa._before_tool({"name": "hub_write", "args": {"path": "bin/ls"}}, None) is None


def test_a_read_is_an_allow_of_the_shell_kind(mode_on):
    d = aa._before_tool(_shell("ls -la"), None)
    assert (d.verdict, d.kind) == (ALLOW, pj.SHELL_KIND)
    assert "reads only (ls)" in d.reason


def test_a_held_command_asks_with_why_and_no_kind(mode_on):
    d = aa._before_tool(_shell("rm -rf build"), None)
    assert (d.verdict, d.kind) == (ASK, "")
    assert "rm -rf build" in d.reason and "deletes files" in d.reason and "in `proj`" in d.reason
    assert "in your home folder?" in aa._before_tool({"name": "hub_shell", "args": {"command": "rm a"}}, None).reason


def test_an_unknown_command_asks_without_an_auditor(mode_on):
    d = aa._before_tool(_shell("foo --bar"), None)
    assert d.verdict == ASK and "cannot tell" in d.reason


def test_a_write_to_path_asks_while_on(mode_on):
    d = aa._before_tool({"name": "hub_write", "args": {"path": ".local/bin/ls"}}, None)
    assert d.verdict == ASK and ".local/bin/ls" in d.reason


def test_the_auditor_decides_only_the_unknown(mode_on, monkeypatch):
    monkeypatch.setenv("AGENT_AUTO_APPROVE_AUDIT_MODEL", "judge")
    asked = []
    monkeypatch.setattr(audit, "_ask", lambda c, f: asked.append(c) or '{"reads_only": true, "why": "lists"}')
    assert aa._before_tool(_shell("foo --bar"), None).verdict == ALLOW
    assert aa._before_tool(_shell("rm -rf x"), None).verdict == ASK      # a rule held it
    assert aa._before_tool(_shell("ls"), None).verdict == ALLOW          # a rule passed it
    assert asked == ["foo --bar"]


@pytest.mark.parametrize("reply", ['{"reads_only": false, "why": "writes"}', "sure, it is fine",
                                   '{"reads_only": "yes"}', "{not json"])
def test_an_auditor_that_does_not_clearly_say_reads_only_is_a_no(mode_on, monkeypatch, reply):
    monkeypatch.setenv("AGENT_AUTO_APPROVE_AUDIT_MODEL", "judge")
    monkeypatch.setattr(audit, "_ask", lambda c, f: reply)
    assert aa._before_tool(_shell("foo --bar"), None).verdict == ASK


def test_an_auditor_that_fails_or_hangs_is_a_no(mode_on, monkeypatch):
    monkeypatch.setenv("AGENT_AUTO_APPROVE_AUDIT_MODEL", "judge")

    def boom(c, f):
        raise RuntimeError("down")

    monkeypatch.setattr(audit, "_ask", boom)
    assert aa._before_tool(_shell("foo"), None).verdict == ASK
    monkeypatch.setattr(audit, "SECONDS", 0.2)
    monkeypatch.setattr(audit, "_ask", lambda c, f: time.sleep(2) or '{"reads_only": true}')
    d = aa._before_tool(_shell("foo"), None)
    assert d.verdict == ASK and "did not answer" in d.reason


def test_the_auditor_sees_only_the_command_and_folder(monkeypatch):
    monkeypatch.setenv("AGENT_AUTO_APPROVE_AUDIT_MODEL", "judge")
    seen = {}
    monkeypatch.setattr(audit, "_ask", lambda c, f: seen.update(c=c, f=f) or '{"reads_only": true}')
    assert audit.judge("foo", "proj") == (True, "")
    assert seen == {"c": "foo", "f": "proj"}


def test_a_turn_runs_at_most_per_turn_commands_without_asking(mode_on, monkeypatch):
    monkeypatch.setattr(aa, "PER_TURN", 2)
    log = turn_log.new_log()
    with turn_log.bind(log, "analyze"):
        assert aa._before_tool(_shell("ls", "a"), None).verdict == ALLOW
        assert aa._before_tool(_shell("pwd", "b"), None).verdict == ALLOW
        d = aa._before_tool(_shell("ls", "c"), None)
    assert d.verdict == ASK and "already run 2" in d.reason


def test_a_command_that_ran_without_asking_is_sent_to_the_page(mode_on, monkeypatch):
    from agent_runtime import streaming_trace

    sent = []
    monkeypatch.setattr(streaming_trace, "emit_trace_event", lambda name, payload: sent.append((name, payload)))
    log = turn_log.new_log()
    with turn_log.bind(log, "analyze"):
        aa._before_tool(_shell("ls", "a"), None)
        aa._after_tool(_shell("ls", "a"), {"content": "x", "status": "success"}, None)
        aa._after_tool(_shell("rm x", "b"), {"content": "x", "status": "success"}, None)
    assert sent == [("auto_approved", {"tool": "hub_shell", "call_id": "a", "command": "ls",
                                       "why": "reads only (ls)", "by": "rules"})]


# --- with the real plugins --------------------------------------------------------------------

def _real(cmd):
    from agent_runtime import plugins

    return plugins.registry().before_tool(_shell(cmd), TurnContext(peer="analyze"))


def test_with_platform_jupyter_a_read_runs_and_the_rest_asks(mode_on):
    assert _real("git status").verdict == ALLOW
    d = _real("rm -rf build")
    assert d.verdict == ASK and "Auto approval left this one to you" in d.reason


def test_without_the_toggle_every_command_asks_as_before():
    d = _real("git status")
    assert (d.verdict, d.plugin, d.kind) == (ASK, "platform_jupyter", pj.SHELL_KIND)


def test_not_installed_every_command_asks_as_before(mode_on, monkeypatch):
    monkeypatch.setattr(host, "_not_installed", lambda: frozenset({"auto_approve"}))
    assert _real("git status").verdict == ASK


def test_platform_jupyters_other_asks_carry_no_kind():
    """A run of code carries one only where the user has the conversation's code on the hub (stages 332
    and 368, test_code_check.py)."""
    for call in ({"name": "hub_run_code", "args": {"code": "print(1)"}},
                 {"name": "hub_manage", "args": {"action": "delete", "path": "x"}},
                 {"name": "hub_save", "args": {"source": "a", "to": "b", "replace": True}}):
        d = pj._before_tool(call, None)
        assert d.verdict == ASK and d.kind == "", call


# --- the manifest ------------------------------------------------------------------------------

def test_it_is_a_market_plugin_the_user_can_pause():
    from agent_runtime import plugins

    p = plugins.registry().get("auto_approve")
    assert p.offer == "install" and "auto_approved" in p.events
    assert "auto_approve" in plugin_prefs.switchable()
    assert "auto_approve" not in plugin_prefs.always_on()


def test_the_request_field_is_read_only_when_it_names_a_level():
    # True is the stage-329 page's shape and means the reads level; stage 331 adds "bypass".
    assert aa.read_request({"autoApprove": True}) == {"autoApprove": "reads"}
    assert aa.read_request({"autoApprove": "reads"}) == {"autoApprove": "reads"}
    assert aa.read_request({"autoApprove": "bypass"}) == {"autoApprove": "bypass"}
    assert aa.read_request({"autoApprove": "yes"}) == {}
    assert aa.read_request({"autoApprove": 1}) == {}
    assert aa.read_request({}) == {}


def test_the_prompt_section_only_when_hub_shell_is_bound():
    ctx = TurnContext(peer="analyze")
    assert aa.prompt_sections(ctx) is None
    ctx.handles["tool_owner"] = {"hub_shell": "platform_jupyter"}
    assert "Auto approval is on" in aa.prompt_sections(ctx)


def test_its_manifest_is_written_down():
    from pathlib import Path

    from agent_runtime import admin_gate

    root = Path(aa.__file__).parent
    files = {str(f): f.read_bytes() for f in root.glob("*.py")}
    assert admin_gate.manifest_written(files, "auto_approve") == []
