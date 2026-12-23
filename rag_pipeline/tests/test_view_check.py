"""The host opens a view headless before the user does (stage 208).

Under test: the frame and helper are the page's own (read from bridge.ts); the check is off unless
``AGENT_VIEW_CHECK_IMAGE`` is set, and ``local`` only in local mode; the container it starts has no
network, a read-only root and no capabilities; ``plugin_draft_test`` reports what the check saw and
fails a draft whose view threw, was refused or tried to load from outside; and, where there is a
browser (Python Playwright with a Chromium, or the image that ``RUN_BROWSER_TESTS_IMAGE`` names), the
shipped view template passes in it while broken pages fail for the reason they are broken."""
from __future__ import annotations

import importlib.util
import json
import os
import re
from pathlib import Path

import pytest

from agent_runtime import admin_containers, create_mode, view_check as vc

from .test_create_mode_guide import call, env, tools, write  # noqa: F401

BRIDGE = Path(__file__).resolve().parents[2] / "map-ui-prototype/src/plugins/views/bridge.ts"
NAMED = os.environ.get("RUN_BROWSER_TESTS_IMAGE")
IMAGE = NAMED or ("local" if importlib.util.find_spec("playwright") else "")


@pytest.fixture
def local(monkeypatch):
    monkeypatch.setenv("AGENT_MODE", "local")
    monkeypatch.setenv(vc.ENV, IMAGE or "local")


# --- the page's frame, not a copy that drifted ---------------------------------------------------


def _ts_const(name: str, src: str) -> str:
    m = re.search(rf"const {name} = ((?:\"[^\"]*\"\s*\+?\s*)+);", src)
    assert m, name
    return "".join(re.findall(r'"([^"]*)"', m.group(1)))


@pytest.mark.skipif(not BRIDGE.exists(), reason="the frontend is not in this checkout")
def test_the_policy_helper_and_limits_are_the_pages():
    src = BRIDGE.read_text(encoding="utf-8")
    assert _ts_const("VIEW_CSP", src) == vc.VIEW_CSP
    assert re.search(r"const SANDBOX = '([^']*)'", src).group(1) == vc.SANDBOX
    boot = re.search(r"const BOOTSTRAP = `(.*?)`;", src, re.S).group(1)
    assert boot == vc.BOOTSTRAP
    exts = re.search(r"SAVE_EXTENSIONS = \[([^\]]*)\]", src).group(1)
    assert tuple(re.findall(r"'([^']+)'", exts)) == vc.SAVE_EXTENSIONS
    assert "MAX_FILE_BYTES = 2 * 1024 * 1024" in src and vc.MAX_FILE_BYTES == 2 * 1024 * 1024


def test_the_view_document_takes_off_the_lines_it_adds():
    doc = vc.view_document("<p>hi</p>")
    assert doc.endswith("<p>hi</p>") and "__OFFSET__" not in doc
    assert f"e.lineno - {vc.PREFIX_LINES}" in doc


def test_the_harness_escapes_the_page_into_its_attribute():
    page = vc.harness('"></iframe><script>parent.x=1</script>', "T", [])
    assert page.count("<iframe") == 1
    assert '&quot;&gt;' not in page or "srcdoc=" in page
    assert '"></iframe><script>parent.x=1' not in page


# --- off unless asked ----------------------------------------------------------------------------


def test_off_by_default(monkeypatch):
    monkeypatch.delenv(vc.ENV, raising=False)
    assert vc.available() is False
    assert vc.check_package(create_mode.template_files("view")) is None


def test_local_is_for_local_mode_only(monkeypatch):
    monkeypatch.setenv(vc.ENV, "local")
    monkeypatch.setenv("AGENT_MODE", "dev")
    assert vc.mode() is None
    monkeypatch.setenv("AGENT_MODE", "local")
    assert vc.mode() == "local"


def test_a_package_without_a_view_is_not_checked(local):
    assert vc.check_package(create_mode.template_files("tool")) is None


def test_the_browser_gets_its_folder_and_nothing_else(monkeypatch, tmp_path):
    """By a path that the Docker host knows too, also when the agent runs in a container (stage 353)."""
    monkeypatch.setenv(vc.ENV, "registry.example/viewcheck:1")
    monkeypatch.setenv("AGENT_CODE_EXEC_WORK_ROOT", str(tmp_path))
    seen = {}

    def run(kind, timeout, **given):
        there = given.pop("there")
        seen.update(kind=kind, timeout=timeout, more=given, there=there, files=sorted(p.name for p in there.iterdir()),
                    spec=json.loads((there / "spec.json").read_text()))
        return 0, "a word of the image\n" + json.dumps({"opened": True, "report": {}}), ""

    monkeypatch.setattr(admin_containers, "run", run)
    out = vc.check("<p>x</p>", title="T", capabilities=[])
    assert out["checked"] and out["ok"]
    assert (seen["kind"], seen["timeout"], seen["more"]) == ("browser", vc._timeout(), {})
    assert seen["files"] == ["harness.html", "run.py", "spec.json"] and seen["spec"]["harness"] == "/look/harness.html"
    assert seen["there"].parent == tmp_path / "view_checks" and not seen["there"].exists()


def test_a_browser_that_does_not_start_is_not_a_verdict(monkeypatch):
    monkeypatch.setenv(vc.ENV, "registry.example/viewcheck:1")

    def missing(*a, **kw):
        raise admin_containers.NoContainer("Docker is not there")

    monkeypatch.setattr(admin_containers, "run", missing)
    out = vc.check("<p>x</p>", title="T", capabilities=[])
    assert out["checked"] is False and out["ok"] is True and "could not start" in out["error"]
    assert vc.next_step(out) is None


# --- the verdict ---------------------------------------------------------------------------------


def test_one_error_reported_twice_is_one_error_with_its_line():
    out = vc._verdict({"opened": True, "page_errors": ["nope is not defined"],
                       "report": {"errors": [{"message": "Uncaught ReferenceError: nope is not defined",
                                              "where": "line 3"}]}})
    assert out["errors"] == [{"message": "Uncaught ReferenceError: nope is not defined", "where": "line 3"}]
    assert out["ok"] is False and "line 3" in vc.next_step(out)


def test_a_refusal_the_page_rethrows_is_listed_once():
    refusal = 'this view did not declare "files.read", so it may not files.list'
    out = vc._verdict({"opened": True, "page_errors": [],
                       "report": {"errors": [{"message": refusal, "where": "a promise"}],
                                  "refused": [{"type": "files.list", "error": refusal}]}})
    assert out["errors"] == [] and out["refused"] and out["ok"] is False
    assert "files.list" in vc.next_step(out) and "Declare" in vc.next_step(out)


def test_a_blocked_load_fails_the_check():
    out = vc._verdict({"opened": True, "blocked": ["Loading the image 'https://x/a.png' violates …"],
                       "report": {}})
    assert out["ok"] is False and "self-contained" in vc.next_step(out)


def test_many_buttons_say_how_many_were_pressed():
    out = vc._verdict({"opened": True, "controls_total": 40, "report": {}})
    assert str(vc.MAX_CONTROLS) in out["note"] and "40" in out["note"]


# --- create mode reports it ----------------------------------------------------------------------


def _fake(monkeypatch, result):
    monkeypatch.setenv(vc.ENV, "registry.example/viewcheck:1")
    monkeypatch.setattr(vc, "check", lambda html, **kw: dict(result))


def _view_draft():
    t = tools()
    assert call(t["plugin_draft_start"], template="view")["ok"]
    return t


def test_a_view_that_opens_cleanly_is_reported(monkeypatch):
    _fake(monkeypatch, {"checked": True, "ok": True, "errors": [], "refused": [], "blocked": [],
                        "requests": ["files.list"], "controls_used": 4})
    out = call(_view_draft()["plugin_draft_test"])
    assert out["ok"] is True and out["stage"] == "view"
    assert out["view_check"]["controls_used"] == 4
    assert "headless" in out["next"]


def test_a_view_that_throws_fails_the_test_and_says_where(monkeypatch):
    _fake(monkeypatch, {"checked": True, "ok": False, "refused": [], "blocked": [],
                        "errors": [{"message": "Uncaught TypeError: x is null", "where": "line 12"}]})
    out = call(_view_draft()["plugin_draft_test"])
    assert out["ok"] is False
    assert "x is null" in out["next"] and "line 12" in out["next"]


def test_without_a_browser_the_old_answer_stands(monkeypatch):
    monkeypatch.delenv(vc.ENV, raising=False)
    out = call(_view_draft()["plugin_draft_test"])
    assert out["ok"] is True and out["stage"] == "checks" and "view_check" not in out
    assert "not been opened" in out["next"]


def test_a_tool_with_a_view_that_throws_is_not_ok(monkeypatch):
    """A package with a tool and a view: its tests pass, its view throws, the verdict is the view's."""
    _fake(monkeypatch, {"checked": True, "ok": False, "refused": [], "blocked": [],
                        "errors": [{"message": "boom", "where": ""}]})
    t = tools()
    assert call(t["plugin_draft_start"], template="tool")["ok"]
    manifest = json.loads(call(t["plugin_draft_read"], path="plugin.json")["content"])
    manifest["view"] = {"title": "Its panel", "entry": "view.html", "capabilities": []}
    write(t, "plugin.json", json.dumps(manifest))
    write(t, "view.html", "<p>panel</p>")
    out = call(t["plugin_draft_test"])
    assert out["ok"] is False and "boom" in out["next"] and out["view_check"]["errors"]


# --- in a real browser ---------------------------------------------------------------------------

needs_browser = pytest.mark.skipif(
    not IMAGE, reason="Python Playwright is not installed here, and RUN_BROWSER_TESTS_IMAGE names no image")


def seen(out):
    """What the browser saw. Playwright alone may have no Chromium to start; an image that was named has one."""
    if not out.get("checked") and not NAMED:
        pytest.skip(f"no browser: {out.get('error')}")
    assert out.get("checked"), out
    return out


@needs_browser
def test_the_shipped_view_template_passes_in_a_browser(local):
    out = seen(vc.check_package(create_mode.template_files("view")))
    assert out["ok"], out
    assert {"files.list", "files.read", "files.save", "composer.stage"} <= set(out["requests"])
    assert out["saved"] and out["staged"]


@needs_browser
def test_a_broken_page_fails_for_each_reason_in_a_browser(local):
    page = ('<button onclick="nope()">Go</button>'
            '<script>iguide.call("files.list").catch(() => {});</script>'
            '<img src="https://example.com/a.png">')
    out = seen(vc.check(page, title="Broken", capabilities=[]))
    assert out["ok"] is False
    assert any("nope" in e["message"] for e in out["errors"])
    assert out["refused"] and out["refused"][0]["type"] == "files.list"
    assert any("example.com" in b for b in out["blocked"])


# --- the case study's bug: an error the page catches itself ---------------------------------------

CASE_PAGE = Path(__file__).parent / "data" / "view_case_study_page.html"


def test_a_caught_programming_error_is_an_error_with_its_line_in_the_page():
    raw = {"opened": True, "caught": [{"message": "TypeError: Cannot set properties of null",
                                       "line": vc.PREFIX_LINES + 16}], "report": {}}
    out = vc._verdict(raw)
    assert out["errors"] == [{"message": "TypeError: Cannot set properties of null",
                              "where": "line 17, caught by the page"}]
    assert out["ok"] is False and "caught by the page" in vc.next_step(out)


@needs_browser
def test_the_case_studys_bug_is_caught_in_a_browser(local):
    """docs/case-studies/csv-view-editor.md: the page wrote a row count to an element it never
    created, inside its own try/catch, and showed "Could not read it: Cannot set properties of
    null (setting 'textContent')" in a status line. Nothing went uncaught."""
    out = seen(vc.check(CASE_PAGE.read_text(encoding="utf-8"), title="CSV table editor",
                        capabilities=["files.read", "files.save"]))
    assert out["ok"] is False
    assert out["errors"] == [{"message": "TypeError: Cannot set properties of null (setting 'textContent')",
                              "where": "line 17, caught by the page"}]


@needs_browser
def test_a_refusal_the_page_catches_is_a_refusal_not_an_error(local):
    page = "<script>iguide.call('files.list').catch((e) => { document.title = e.message; });</script>"
    out = seen(vc.check(page, title="T", capabilities=[]))
    assert out["errors"] == [] and [r["type"] for r in out["refused"]] == ["files.list"]
