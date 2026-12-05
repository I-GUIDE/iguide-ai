"""The hub live check's order, cleanup and secrecy, against a fake hub (architecture stage 281)."""
from __future__ import annotations

import json

import pytest

from gis_harness import hub_live_check as H


class FakeHub:
    """Records what is made and removed; ``rm -rf`` through the shell removes it."""

    def __init__(self, url, user, token, *, fail_shell=False):
        self.paths = set()
        self.fail_shell = fail_shell

    def ensure_server(self):
        return "http://hub/user/u/"

    def exists(self, path):
        return any(p == path or p.startswith(path + "/") for p in self.paths)


@pytest.fixture
def fake(monkeypatch):
    from agent_runtime.plugins.packages import platform_jupyter as pj
    from agent_runtime.plugins.packages.platform_jupyter import hub as hubmod
    from agent_runtime.plugins.packages.platform_jupyter import hub_project, hub_run

    seen = {}
    monkeypatch.setattr(pj, "settings", lambda: ("https://hub", "u", "minted"))

    def write(hub, path, content):
        hub.paths.add(path)
        seen.setdefault("files", {})[path] = content
        return {"ok": True}

    def edit(hub, path, old, new, all_):
        seen["files"][path] = seen["files"][path].replace(old, new)
        return {"ok": True}

    def shell(hub, command, cwd, seconds):
        if command.startswith("rm -rf"):
            seen["rm"] = command
            for t in [x.strip("'") for x in command.split()[2:]]:
                hub.paths = {p for p in hub.paths if not (p == t or p.startswith(t + "/"))}
            return {"ok": True, "stdout": ""}
        return {"ok": True, "stdout": "42\n" if "return 42" in seen["files"].get(f"{cwd}/helper.py", "") else "41\n"}

    def run_code(hub, session, code, timeout):
        hub.paths.add(f"iguide-agent/{session}/agent_run.py")
        return {"ok": True, "outputs": [{"path": "hub_check_out.txt", "file_id": "file_000000000000"}]}

    monkeypatch.setattr(hub_project, "write", write)
    monkeypatch.setattr(hub_project, "edit", edit)
    monkeypatch.setattr(hub_project, "read", lambda hub, path: {"ok": True, "content": seen["files"][path]})
    monkeypatch.setattr(hub_project, "shell", shell)
    monkeypatch.setattr(hub_project, "kernels", lambda hub, s: {"kernels": [{"name": "geoai"}, {"name": "python3"}]})
    monkeypatch.setattr(hub_run, "run_code", run_code)
    monkeypatch.setattr(hub_run, "folder_for", lambda ws: f"iguide-agent/{ws.name}")
    monkeypatch.setattr(hubmod, "execute", lambda ch, code, sid, t: {"outputs": [{"text": "42\n"}]})
    FakeHub.start_session = lambda self, path, kernel: ("sid", "kid")
    FakeHub.connect = lambda self, kid, sid: type("C", (), {"close": lambda s: None})()
    FakeHub.end_session = lambda self, sid: seen.setdefault("ended", []).append(sid)
    return seen


def test_every_step_runs_and_the_hub_is_left_as_it_was(fake, tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path))
    hubs = []

    def factory(*a):
        hubs.append(FakeHub(*a))
        return hubs[-1]

    report = H.check_hub("secret-platform-token", hub_factory=factory)
    assert [r["step"] for r in report["steps"]] == [
        "sign in", "server ready", "hub_write", "hub_edit", "hub_read", "hub_shell", "hub_kernels",
        "kernel geoai", "hub_run_code", "clean up"]
    assert report["ok"], report["steps"]
    assert hubs[0].paths == set(), "the check folder, the run folder and iguide-agent/ (made here) are gone"
    assert "iguide-agent'" in fake["rm"] and fake["ended"] == ["sid"]


def test_a_folder_that_was_there_before_is_kept(fake, tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path))

    def factory(*a):
        hub = FakeHub(*a)
        hub.paths.add("iguide-agent/someone-elses-run/x.py")
        return hub

    report = H.check_hub("t", hub_factory=factory)
    assert report["ok"] and "'iguide-agent'" not in fake["rm"]


def test_no_settings_stops_at_sign_in(monkeypatch):
    from agent_runtime.plugins.packages import platform_jupyter as pj

    monkeypatch.setattr(pj, "settings", lambda: None)
    report = H.check_hub("t")
    assert report["steps"][0]["ok"] is False and len(report["steps"]) == 1


def test_the_token_never_reaches_the_report(monkeypatch, capsys):
    monkeypatch.setenv("IGUIDE_ACCESS_TOKEN", "tok-123")
    monkeypatch.setattr(H, "check_hub", lambda token, kernel: {"ok": False, "steps": [
        {"step": "sign in", "ok": False, "problem": f"refused {token}"}]})
    assert H.main([]) == 1
    out = capsys.readouterr().out
    assert "tok-123" not in out and "<token>" in out
    assert json.loads(out)["steps"][0]["problem"] == "refused <token>"
