"""A browser for admin mode (architecture stage 350, ``agent_runtime/admin_browser.py``).

Under test:
- what the browser is given, what it is told, and what is said when it does not get that far;
- the part beside the browser: the page served as a deployment serves it, ``/agent/`` passed on to the
  changed agent;
- the engine's ``open_page``: the page its files make, on the agent it changed, what it reads of it and
  what it is reminded of at the end;
- the pictures: kept with the run, given to its admin only, gone when it is forgotten;
- the grade: a page that does not build or breaks fails it, and what the base's page does too does not;
- and, where there is a browser, all of that on a small real page. That is this Python's own Playwright,
  or the image that ``RUN_BROWSER_TESTS_IMAGE`` names (``sandbox/viewcheck.Dockerfile``).
"""
from __future__ import annotations

import base64
import http.server
import importlib.util
import json
import os
import shutil
import socketserver
import struct
import subprocess
import tempfile
import threading
import time
from pathlib import Path

import httpx
import pytest

from agent_runtime import admin_ask, admin_browser, admin_browser_run as beside, admin_engine as ae
from agent_runtime import admin_containers, admin_frontend, admin_gate, admin_run as ar, admin_try
from rag_pipeline.tests.test_admin_ask import (WRITES, a_run, an_engine, last, of, pytestmark, source,  # noqa: F401
                                               the_changed_agent)
from rag_pipeline.tests.test_admin_engine import ScriptedModel
from rag_pipeline.tests.test_admin_frontend import BASE_FILES, Recorder, front, pkg
from rag_pipeline.tests.test_admin_run import git
from rag_pipeline.tests.test_admin_run_goes_on import TEST
from rag_pipeline.tests.test_admin_try import page as client  # noqa: F401

PNG = b"\x89PNG\r\n\x1a\n and so on"


def a_page(folder, html="<html><head></head><body></body></html>", script="", style=""):
    page = folder / "page"
    page.mkdir(parents=True)
    (page / "page.json").write_text(json.dumps({"html": html, "script": script, "style": style, "hosts": []}))
    return page


@pytest.fixture
def agent():
    """A changed agent: it says what it was asked, and answers a message in two parts."""
    folder = Path(tempfile.mkdtemp(prefix="look", dir="/tmp"))      # a socket's path has to be short

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def address_string(self):
            return "the page"

        def do_POST(self):
            said = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
            self.send_response(200)
            self.send_header("X-Agent", "changed")
            self.end_headers()
            if self.path == "/agent/chat/stream":
                self.wfile.write(b"one ")
                time.sleep(0.3)
                self.wfile.write(f"two: {said}".encode())
            else:
                self.wfile.write(json.dumps([self.command, self.path, said, self.headers.get("X-Page")]).encode())

        do_GET = do_POST

    class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
        daemon_threads = True

    server = Server(str(folder / "agent.sock"), Handler)
    admin_gate.grading_user(folder)                                # as a try's folder is its container's
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield folder / "agent.sock"
    server.shutdown()
    server.server_close()
    shutil.rmtree(folder)


# --- what the browser is given ---------------------------------------------------------------------

def test_the_browser_has_the_page_the_agents_socket_and_nothing_else(tmp_path, agent, monkeypatch):
    page, ran = a_page(tmp_path), []

    def run(kind, timeout, there, built, run):
        ran.append({"kind": kind, "timeout": timeout, "there": there, "built": built, "run": run,
                    "spec": json.loads((there / "spec.json").read_text()),
                    "files": sorted(p.relative_to(there).as_posix() for p in there.rglob("*") if p.is_file())})
        return 0, 'a word of the image\n{"steps": []}\n', ""

    monkeypatch.setenv("AGENT_VIEW_CHECK_IMAGE", "browser:1")
    monkeypatch.setattr(admin_containers, "run", run)
    data = tmp_path / "of the repository" / "points.csv"
    data.parent.mkdir()
    data.write_text("x\n1\n")
    steps = [{"attach": str(data)}, {"send": "hello"}]
    assert admin_browser.look(page, tmp_path, agent=agent, steps=steps, part=".adm", phone=True, saved={"a": "b"}) == {"steps": []}
    admin_browser.look(page, tmp_path, tour=True)

    asked, alone = ran
    # The folder of the socket: the socket is in a folder that the changed agent writes (stage 353).
    assert (asked["kind"], asked["built"], asked["run"]) == ("browser", page, agent.parent)
    assert alone["run"] is None and alone["spec"]["agent"] is None and alone["spec"]["tour"]
    spec = asked["spec"]
    assert (spec["page"], spec["agent"], spec["width"], spec["part"], spec["saved"]) == ("/page", "/agent/agent.sock", 390, ".adm", {"a": "b"})
    assert spec["steps"] == [{"attach": "/look/0/points.csv"}, {"send": "hello"}] and steps[0]["attach"] == str(data)
    assert asked["files"] == ["0/points.csv", "run.py", "spec.json"]
    assert asked["timeout"] > admin_browser.TURN_S > alone["timeout"], "as long as its steps may take"
    assert not asked["there"].exists() and not alone["there"].exists()


@pytest.mark.parametrize("ends, says", [
    ((1, "", "Traceback\nTimeoutError: Page.goto: Timeout 30000ms exceeded."), "the browser ended with 1: Traceback\nTimeoutError"),
    ((0, "no line of JSON", ""), "the browser ended with 0"),
    (subprocess.TimeoutExpired("docker", 90), "had not finished after 90 seconds"), (OSError("no room"), "no room")])
def test_a_browser_that_does_not_get_that_far_says_so(tmp_path, monkeypatch, ends, says):
    def run(*_, **__):
        if isinstance(ends, Exception):
            raise ends
        return ends

    monkeypatch.setenv("AGENT_VIEW_CHECK_IMAGE", "browser:1")
    monkeypatch.setattr(admin_containers, "run", run)
    page = a_page(tmp_path)
    assert says in admin_browser.look(page, tmp_path)["error"] and list(tmp_path.iterdir()) == [page]


def test_a_browser_that_could_not_start_is_no_fault_of_the_page(tmp_path, monkeypatch):
    """Stage 353: the grade ends without a verdict, where it used to say "it could not be opened"."""
    def run(*_, **__):
        raise admin_containers.NoContainer("Docker could not start it")

    monkeypatch.setenv("AGENT_VIEW_CHECK_IMAGE", "browser:1")
    monkeypatch.setattr(admin_browser, "why_not", lambda: "")
    monkeypatch.setattr(admin_containers, "run", run)
    monkeypatch.setattr(admin_frontend, "build_page", lambda app, work, runner=None: a_page(work))
    with pytest.raises(admin_containers.NoContainer):
        admin_browser.opens(tmp_path / "head", tmp_path / "base", tmp_path / "w", None)


def test_where_no_page_can_be_opened(monkeypatch):
    monkeypatch.delenv("AGENT_VIEW_CHECK_IMAGE", raising=False)
    assert admin_browser.why_not() == "AGENT_VIEW_CHECK_IMAGE is not set"
    monkeypatch.setenv("AGENT_VIEW_CHECK_IMAGE", "browser:1")
    monkeypatch.setattr(shutil, "which", lambda name: None)
    assert "Docker" in admin_browser.why_not()
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/docker")
    assert admin_browser.why_not() == ""
    monkeypatch.setenv("AGENT_VIEW_CHECK_IMAGE", "local")
    monkeypatch.setenv("AGENT_MODE", "local")
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: None)
    assert "Playwright" in admin_browser.why_not()


# --- the part beside the browser -------------------------------------------------------------------

def test_the_page_is_served_as_a_deployment_serves_it(tmp_path, agent):
    page = a_page(tmp_path, "<html><head><title>x</title></head><body></body></html>", "go()", "p{}")
    (page / "words.svg").write_text("<svg/>")
    (tmp_path / "outside.txt").write_text("not the page's")
    address = beside.serve(page, str(agent))
    html = httpx.get(address).text
    assert html.index("/page.css") < html.index("__page_location") < html.index('src="/page.js"') < html.index("</head>")
    assert [httpx.get(address + part).text for part in ("page.js", "page.css", "words.svg")] == ["go()", "p{}", "<svg/>"]
    assert httpx.get(address + "words.svg").headers["content-type"] == "image/svg+xml"
    assert [httpx.get(address + part).status_code for part in ("none.js", "%2e%2e/outside.txt", "../outside.txt")] == [404] * 3

    asked = httpx.put(address + "agent/files/upload?x=1", content=b"body" * 1_000_000, headers={"X-Page": "yes"})
    assert asked.status_code == 501, "what the agent does not take is answered by the agent, before it has read it"
    asked = httpx.post(address + "agent/files/upload?x=1", content=b"body", headers={"X-Page": "yes"})
    assert asked.json() == ["POST", "/agent/files/upload?x=1", "body", "yes"] and asked.headers["x-agent"] == "changed"

    asked_before, parts = beside.Turns.asked, []
    with httpx.stream("POST", address + "agent/chat/stream", content=b"hi") as turn:
        for data in turn.iter_raw():
            parts.append(data)
            if len(parts) == 1:
                assert beside.Turns.asked == asked_before + 1 and beside.Turns.ended == asked_before
    assert b"".join(parts) == b"one two: hi" and len(parts) > 1, "as it comes"
    assert beside.Turns.ended == beside.Turns.asked


def test_where_no_agent_is_the_page_gets_one_fixed_answer(tmp_path):
    address = beside.serve(a_page(tmp_path), None)
    assert httpx.get(address + "agent/plugins").status_code == 502, "as while a deployment's agent is down"
    turn = httpx.post(address + "agent/chat/stream", content=b"{}")
    events = [dict(line.split(": ", 1) for line in block.splitlines()) for block in turn.text.strip().split("\n\n")]
    assert turn.headers["content-type"] == "text/event-stream" and [e["event"] for e in events] == [name for name, _ in beside.TURN]
    layer, = [json.loads(e["data"]) for e in events if e["event"] == "map_layer"]
    points = httpx.get(address.rstrip("/") + layer["url"]).json()
    assert len(points["features"]) == layer["count"] == 2, "its layer has a file"
    assert beside.ANSWER in json.loads(events[-1]["data"])["answer"]


def test_which_functions_an_error_names():
    stack = ("TypeError: x is not a function\n    at drawLayer (http://127.0.0.1:1/page.js:9:1)\n    at async new Panel.show (http://…)\n"
             "    at Tb$1 (http://…)\n    at http://127.0.0.1:1/page.js:3:3")
    assert beside.names(stack) == "drawLayer" and beside.names(None) == "", "a library's are shortened and say nothing"


def test_a_close_up_of_a_part_stays_in_the_window():
    spec = {"width": 390, "height": 800}
    assert beside.close_up([{"x": 100, "y": 200, "width": 30, "height": 10}, {"x": 160, "y": 190, "width": 30, "height": 10}], spec) == {
        "x": 76, "y": 166, "width": 138, "height": 68}, "around all of them"
    assert beside.close_up([{"x": 370, "y": -5, "width": 9000, "height": 900}], spec) == {"x": 346, "y": 0, "width": 44, "height": 800}
    assert beside.close_up([{"x": 0, "y": 2000, "width": 30, "height": 10}], spec) is None, "the whole window, then"


# --- the engine opens the page it changed ----------------------------------------------------------

class Browser:
    """Stands in for the browser: what it was asked, and what it answers with."""

    def __init__(self):
        self.asked, self.built, self.seen = [], [], {}

    def build(self, frontend_folder, work, where=None):
        source_file = frontend_folder / "src/App.tsx"
        self.built.append(source_file.read_text() if source_file.is_file() else "")
        if "does not build" in self.built[-1]:
            raise RuntimeError("src/App.tsx (1:1): Unexpected end of file")
        (work / "page").mkdir()
        return work / "page"

    def look(self, page, work, **asked):
        assert page.is_dir()
        self.asked.append({"page": page, **asked})
        return {"steps": [""] * len(asked["steps"]), "errors": [], "printed": [], "not_loaded": [], "asked": [], "cut_off": [],
                "shows": "- button \"Send\"", "picture": base64.b64encode(PNG).decode(), "seconds": 1.5, **self.seen}


@pytest.fixture
def browser(monkeypatch):
    stand_in = Browser()
    monkeypatch.setenv(admin_frontend.IMAGE_ENV, "front:1")
    monkeypatch.setattr(admin_browser, "why_not", lambda: "")
    monkeypatch.setattr(admin_browser, "look", stand_in.look)
    monkeypatch.setattr(admin_frontend, "build_page", stand_in.build)
    return stand_in


def opened(job):
    return [e["result"] for e in of(job, "result") if e["name"] == "open_page"]


def test_the_engine_opens_the_page_on_the_agent_it_changed(source, browser, monkeypatch, client):  # noqa: F811
    monkeypatch.setenv("AGENT_ADMIN_MODEL", "a-model")
    look = {"steps": [{"attach": TEST}, {"send": "double 21"}], "part": ".panel", "phone": True}
    engine = an_engine(*WRITES, ("try_change", {"message": "double 21"}), ("open_page", look), ("open_page", {}), "Done.")
    job = a_run(engine)
    assert job["state"] == "graded", job["error"]
    asked, plain = browser.asked
    assert asked["agent"].name == "agent.sock" and asked["agent"] == plain["agent"], "the one that it had asked already"
    assert asked["part"] == ".panel" and asked["phone"] is True and plain["steps"] == [] and plain["phone"] is False
    assert asked["steps"][0]["attach"].endswith(f"/{TEST}") and asked["steps"][1] == {"send": "double 21"}
    assert json.loads(asked["saved"]["iguide-map-ui"]) == {"cfg": {"model": "a-model"}}, "it answers with the engine's model"
    assert browser.built == [""], "built once for two looks"
    assert opened(job) == [{"ok": True, "shows": '- button "Send"', "seconds": 1.5, "picture": f"{n}.png"} for n in (1, 2)]
    assert "open_page" in engine.sent[0][0].content and not of(job, "check"), "the change is not to the page"
    assert not asked["page"].exists()

    web, who = client
    route = f"/agent/admin/changes/{job['id']}/pictures/"
    assert web.get(route + "2.png").data == PNG
    assert [web.get(route + name).status_code for name in ("3.png", "2", "..%2F2.png")] == [404] * 3
    who["owner"] = "admin-2"
    assert web.get(route + "2.png").status_code == 404
    who["owner"] = None
    assert web.get(route + "2.png").status_code == 403
    assert len(ar.pictures(job["id"])) == 2 and ar.forget(job["id"], "admin-1") and not ar.pictures(job["id"])


def test_without_a_place_or_a_browser_the_engine_has_no_such_tool(source, browser, monkeypatch):  # noqa: F811
    bound = []
    monkeypatch.setattr(ScriptedModel, "bind_tools", lambda self, tools, **k: bound.append({t.name for t in tools}) or self)
    for missing in (None, (admin_browser, "why_not", lambda: "none here"), (admin_try, "no_place", lambda: "none here")):
        if missing:
            monkeypatch.setattr(*missing)
        engine = an_engine(*WRITES, "Done.")
        a_run(engine)
        assert ("open_page" in bound[-1]) is ("open_page" in engine.sent[0][0].content) is (missing is None)
    monkeypatch.undo()


class Agent:
    """The changed agent, for the tests of the page alone."""

    def __init__(self, state="ready"):
        self.state, self.used, self.error, self.log, self.starts = state, 0.0, "it fell over", "its last words", 0

    def start(self):
        self.starts += 1

    def ready(self):
        return self

    def socket(self):
        return Path("/a/run/agent.sock")

    not_running = staticmethod(admin_ask.ChangedAgent.not_running)


APP = "map-ui-prototype/src/App.tsx"


@pytest.fixture
def page(source, browser, tmp_path):  # noqa: F811
    """The page as an engine that may change it has it: ``(page, repo)``."""
    root = source[0]
    (root / APP).parent.mkdir(parents=True)
    (root / APP).write_text("export const a = 1;\n")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "a page")
    work = tmp_path / "clone"
    git(tmp_path, "clone", "-q", "--no-local", str(root), str(work))
    repo = ae.RepoTools(work, scope="core", work_root=tmp_path / "w")
    (tmp_path / "w").mkdir()
    return admin_ask.ChangedPage(repo, ar.Job(id="a" * 12, task="t", owner="o"), Agent()), repo


def test_a_page_is_built_again_once_its_files_changed_and_only_then(page, browser):
    changed, repo = page
    assert changed.not_opened("") is None, "nothing of the page has changed"
    repo.write_file(APP, "export const a = 2;\n")
    assert changed.not_opened("") == admin_ask.NOT_OPENED
    assert changed.open_page()["ok"] and changed.not_opened("") is None
    repo.write_file("agent_runtime/retries.py", "RETRIES = 0\n")
    repo.write_file("map-ui-prototype/src/a.check.ts", "// a check\n")
    assert changed.open_page()["ok"] and changed.not_opened("") is None, "no part of the page"
    assert browser.built == ["export const a = 2;\n", "export const a = 1;\n"], "each once, with the page as it was"
    repo.write_file(APP, "export const a = 3;\n")
    assert changed.not_opened("") == admin_ask.NOT_OPENED, "what it showed was an earlier version"
    first = browser.asked[-1]["page"]
    assert changed.open_page()["ok"] and browser.built[2:] == ["export const a = 3;\n"] and not first.exists()
    changed.close()
    assert not browser.asked[-1]["page"].exists()


def test_what_the_engine_reads_of_a_page(page, browser):
    changed, _ = page
    browser.seen = {"steps": ["", "nothing that shows is called “Admin”. There is: “Chats”"], "shows": "x" * 9000,
                    "cut_off": ["Admin"], "not_loaded": ["tiles.example.net"], "at": [{"x": 0, "y": 57}]}
    got = changed.open_page([{"click": "Tools"}, {"click": "Admin"}, {"click": "Start"}])
    assert not got["ok"] and got["error"].startswith("nothing that shows is called") and got["stopped_at"] == {"click": "Admin"}
    assert len(got["shows"]) < 8200 and "Name a part" in got["note"] and got["at"] == [{"x": 0, "y": 57}]
    assert got["cut_off_at_an_edge"] == ["Admin"] and got["not_loaded_because_there_is_no_network_here"] == ["tiles.example.net"]
    assert "errors" not in got and "console" not in got and "dialogs_accepted" not in got, "nothing is said of nothing"

    browser.seen = {"errors": [{"error": "TypeError: x is not a function", "in": "drawLayer"}], "printed": ["it went wrong"],
                    "shows": "", "picture": None}
    got = changed.open_page()
    assert not got["ok"] and got["error"] == "the page broke: TypeError: x is not a function" and got["finding"]
    assert "picture" not in got, "there is nothing to see"
    assert got["errors"] == browser.seen["errors"] and got["console"] == ["it went wrong"] and "stopped_at" not in got
    browser.seen = {"no_part": "nothing that shows is called “.adm”"}
    assert "called “.adm”" in changed.open_page(part=".adm")["error"]
    browser.seen = {"error": "the browser had not finished after 90 seconds"}
    assert changed.open_page() == {"ok": False, "error": browser.seen["error"]}


def test_what_the_engine_is_told_when_the_page_cannot_be_opened(page, browser):
    changed, repo = page
    for wrong in ({"press_on": "Tools"}, {}, {"into": "Search"}, {"click": "a", "then": "b"}):
        assert "a step is one of send, click, type, press, attach, wait_for" in changed.open_page([wrong])["error"]
    assert "at most 12" in changed.open_page([{"press": "Tab"}] * 13)["error"]
    with pytest.raises(ValueError):
        changed.open_page([{"attach": "../../etc/passwd"}])
    assert not browser.asked and not changed.agent.starts, "refused before anything starts"

    repo.write_file(APP, "this does not build\n")
    got = changed.open_page()
    assert got["finding"] == "the page does not build" and "Unexpected end of file" in got["said"]
    assert changed.not_opened("") == admin_ask.NOT_OPENED and not list((changed.repo.work_root).glob("admin-engine-page-*"))
    repo.write_file(APP, "export const a = 4;\n")
    changed.agent.state = "failed"
    got = changed.open_page()
    assert got["finding"] == "the agent does not run with this change" and got["log"] == "its last words" and not browser.asked
    changed.agent.state, changed.opened = "ready", admin_ask.MAX_OPENINGS
    assert "limit" in changed.open_page()["error"] and changed.not_opened("") is None


# --- the grade -------------------------------------------------------------------------------------

@pytest.fixture
def grade(tmp_path, browser, monkeypatch):
    """The grade of a change to a page whose files say what is wrong with it."""
    monkeypatch.setattr(admin_browser, "look", lambda built, work, **asked: looks[work.name].pop(0))
    looks = {"head": [], "base": []}

    def page_of(name, app, *seen):
        looks[name] = [{"steps": [], "errors": [], "printed": [], "shows": "- button", **s} for s in seen]
        return front(tmp_path, name, {**BASE_FILES, "vite.config.ts": "", "src/App.tsx": app})

    def run(head, base=("", {}), fail=()):
        folders = page_of("base", *base), page_of("head", *head)
        got = admin_frontend.grade(*folders, [{"path": "src/App.tsx", "status": "M"}], runner=Recorder(fail=fail),
                                   work_root=tmp_path / "w")
        shutil.rmtree(tmp_path / "base"), shutil.rmtree(tmp_path / "head")
        return got

    return run


BROKE = {"errors": [{"error": "TypeError: x is not a function", "in": "drawLayer"}]}


def test_a_page_that_breaks_fails_the_grade(grade, browser):
    good = grade(("fine", {}))
    assert good["ok"] and good["page"] == {"ok": True, "opened": True, "wrong": {}, "on_base_too": {}}
    assert admin_frontend.summary(good).endswith("the page builds and opens") and browser.built == ["fine"], "and not the base's"
    for seen, wrong in (({**BROKE, "shows": ""}, "it breaks when it is opened: TypeError: x is not a function (in drawLayer)"),
                        ({"shows": " "}, "it shows nothing"),
                        ({"printed": ["plugin map was not loaded: Error: no"]}, "plugin map was not loaded: Error: no"),
                        ({"steps": ["it does not show the answer"]}, "it does not show the answer")):
        got = grade(("breaks", seen))
        assert not got["ok"] and list(got["page"]["wrong"]) == [wrong] and f"the page: {wrong}" in admin_frontend.summary(got)
        report = {"frontend": got, "reasons": []}
        assert admin_gate.failing(report) == [f"the page: {wrong}"], "another fault after this one is progress"
        assert admin_gate.engine_can_act(report) and "printed" not in admin_gate.findings(report)
        too = grade(("breaks", seen), ("breaks", seen))
        assert too["ok"] and list(too["page"]["on_base_too"]) == [wrong] and not admin_gate.failing({"frontend": too})
    got = grade(("does not build",))
    assert not got["ok"] and list(got["page"]["wrong"]) == ["it does not build"]
    assert "the page: it does not build printed, at its end:\nsrc/App.tsx (1:1): Unexpected end" in admin_gate.findings({"frontend": got})


def test_only_a_change_that_passes_its_checks_has_its_page_opened(grade, browser, tmp_path):
    assert grade(("fine", {}), fail=["tabs"])["page"] is None and grade(("fine", {}), fail=["tsc"])["page"] is None
    assert not browser.built
    base = front(tmp_path, "none", BASE_FILES)
    assert admin_frontend.grade(base, base, [], runner=Recorder(), work_root=tmp_path / "w")["page"] is None, "it has no page"


def test_a_browser_that_does_not_open_is_not_the_changes_fault(grade, browser, monkeypatch):
    none = {"error": "the browser ended with 125: no such image"}
    got = grade(("fine", none, none), ("", none, none))
    assert got["ok"] and not got["page"]["opened"] and "no such image" in got["page"]["on_base_too"]["it could not be opened"]
    assert admin_frontend.summary(got).endswith("the page builds"), "it does not say that it opens"
    assert grade(("fine", none, {}))["page"]["opened"], "asked once more"
    assert not grade(("hangs", none, none), ("", {}))["ok"], "but the base's opens"
    monkeypatch.setattr(admin_browser, "why_not", lambda: "none here")
    got = grade(("fine",))
    assert got["ok"] and not got["page"]["opened"]


# --- in a real browser -----------------------------------------------------------------------------

IMAGE = os.environ.get("RUN_BROWSER_TESTS_IMAGE") or ("local" if importlib.util.find_spec("playwright") else "")
SMALL = """<nav role="tablist" style="display:flex;width:130px;overflow-x:auto;scrollbar-width:none">
  <button role="tab">Chats</button><button role="tab">Tools</button><button role="tab" style="margin-left:90px">Admin</button></nav>
<label>Place <input></label> <select aria-label="Colour"><option>Red</option><option>Blue</option></select>
<button aria-pressed="false" title="Show the map">M</button><input type="file" hidden>
<textarea placeholder="Ask me anything"></textarea><output></output><div style="height:3px;width:9000px"></div>"""
SCRIPT = """document.getElementById('root').innerHTML = %s;
const all = (what) => [...document.querySelectorAll(what)];
const say = (text) => { all('output')[0].textContent += `${text}; `; };
function breakTheMap() { const e = new TypeError('no map here'); console.error(e); throw e; }
all('[role=tab]')[1].onclick = () => breakTheMap();
all('[role=tab]')[2].onclick = () => { if (confirm('Really?')) say('Admin opened'); };
all('[aria-pressed]')[0].onclick = () => { console.error('plugin map was not loaded:', new Error(`at ${location.href}map`)); fetch('https://tiles.example.net/1').catch((e) => console.error(`https://tiles.example.net/1 ${e}`)); };
all('[type=file]')[0].onchange = async (e) => say(`${e.target.files[0].name} has ${await e.target.files[0].text()}`);
for (const e of all('label input, select')) e.oninput = () => say(e.value);
document.onkeydown = (e) => { if (e.key === 'Escape') say('Escape'); };
say(localStorage.getItem('kept'));
all('textarea')[0].onkeydown = async (e) => {
  if (e.key !== 'Enter') return;
  say(await (await fetch('/agent/chat/stream', { method: 'POST', body: e.target.value })).text());
};
""" % json.dumps(SMALL)


@pytest.fixture
def small(tmp_path, monkeypatch):
    if not IMAGE:
        pytest.skip("Python Playwright is not installed here, and RUN_BROWSER_TESTS_IMAGE names no image")
    monkeypatch.setenv("AGENT_MODE", "local")
    monkeypatch.setenv("AGENT_VIEW_CHECK_IMAGE", IMAGE)
    os.chmod(tmp_path, 0o755)
    page = a_page(tmp_path, '<!doctype html><html><head></head><body><div id="root"></div></body></html>', SCRIPT)
    return lambda *steps, **more: admin_browser.look(page, tmp_path, steps=list(steps), **more)


def test_a_person_s_steps_in_a_real_browser(small, agent, tmp_path):
    (tmp_path / "points.csv").write_text("1,2")
    got = small({"type": "Urbana", "into": "Place"}, {"type": "Blue", "into": "Colour"}, {"press": "Escape"},
                {"attach": str(tmp_path / "points.csv")}, {"wait_for": "has 1,2"}, {"send": "hello"},
                agent=agent, saved={"kept": "what the browser remembers"})
    assert got["steps"] == [""] * 6 and got["errors"] == got["printed"] == [], got
    assert "what the browser remembers; Urbana; Blue; Escape; points.csv has 1,2; one two: hello" in got["shows"], got["shows"]
    assert base64.b64decode(got["picture"]).startswith(b"\x89PNG") and got["cut_off"] == ["Admin"]
    assert small({"click": "Admin"})["asked"] == ["Really?"], "a dialog is accepted, and told of"


def size(got):
    return struct.unpack(">II", base64.b64decode(got["picture"])[16:24])


def test_what_breaks_and_what_is_missing_in_a_real_browser(small, monkeypatch):
    got = small({"click": "Tools"}, {"press": "Escape"})
    assert got["errors"] == [{"error": "TypeError: no map here", "in": "breakTheMap"}] or "breakTheMap" in got["errors"][0]["in"]
    got = small({"press": "Escape"}, {"click": "Workflows"}, {"press": "Escape"})
    assert got["steps"][0] == "" and len(got["steps"]) == 2, "it stops there"
    assert "called “Workflows”" in got["steps"][1] and "“Chats”" in got["steps"][1] and "“Show the map”" not in got["steps"][1]
    monkeypatch.setattr(admin_browser, "WAIT_S", 2)
    assert "did not come up" in small({"wait_for": "never"})["steps"][0]
    assert "called “Size”" in small({"type": "x", "into": "Size"})["steps"][0]
    strip = small(part="[role=tablist]", phone=True)
    assert strip["at"][0]["width"] == 130 and 'tab "Admin"' in strip["shows"] and "textbox" not in strip["shows"]
    at = strip["at"][0]
    assert size(strip) == (2 * (at["x"] + 130 + 24), 2 * (at["y"] + at["height"] + 24)), "close to it, at twice the pixels"
    assert size(small()) == size(small(part=".none")) == (1280, 800), "otherwise the window"
    assert small(part="[role=tab]")["shows"].splitlines() == ['- tab "Chats"', '- tab "Tools"', '- tab "Admin"']
    assert small(part="Colour")["shows"].startswith('- combobox "Colour"')
    assert "called “.none”" in small(part=".none")["no_part"]


def test_the_grade_s_tour_in_a_real_browser(small, monkeypatch):
    got = small(tour=True)
    assert [e["error"] for e in got["errors"]] == ["TypeError: no map here"] and got["asked"] == ["Really?"]
    assert got["printed"] == ["plugin map was not loaded: Error: at /map"], (
        "the same words each time, once, and nothing of a host that cannot be reached here")
    assert got["not_loaded"] == ["tiles.example.net"] and not any(got["steps"]) and "Two schools" in got["shows"]


@pytest.mark.parametrize("wrong, says", [
    (("say(await (await fetch('/agent/chat/stream', { method: 'POST', body: e.target.value })).text());",
      "await fetch('/agent/chat/stream', { method: 'POST' });"), "it does not show the answer that it was given"),
    (("if (e.key !== 'Enter') return;", "return;"), "the page did not send it to the agent"),
    (("say(localStorage", "all('textarea')[0].remove(); say(localStorage"), "the page shows no box to write a message in")])
def test_a_page_that_does_not_answer_in_a_real_browser(small, wrong, says, tmp_path):
    kept = tmp_path / "page" / "page.json"
    page = json.loads(kept.read_text())
    assert wrong[0] in page["script"]
    kept.write_text(json.dumps({**page, "script": page["script"].replace(*wrong)}))
    assert small(tour=True)["steps"] == [says]


assert pkg and last          # the helpers of the files this one shares its set-up with
