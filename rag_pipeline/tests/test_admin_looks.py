"""Admin mode works on how the page looks (architecture stage 408).

Under test:
- the page before and after a change to it, at the same steps, as pictures that are kept with the run;
- ``Eyes``: what a model that sees pictures is asked of them, and what it says to the engine;
- a question to the admin with pictures, and what the next round is told of them;
- the pictures that go with the report: of the change as it now stands, and of nothing earlier;
- which model looks, and that nobody is told of one where there is none.
"""
from __future__ import annotations

import base64
import json

import pytest

from agent_runtime import admin_ask, admin_browser, admin_files, admin_run as ar
from agent_runtime.plugins.packages import look_at_image as vision
from rag_pipeline.tests.test_admin_ask import (WRITES, a_run, an_engine, of, pytestmark, source,  # noqa: F401
                                               the_changed_agent)
from rag_pipeline.tests.test_admin_browser import APP, PNG, browser, opened, page  # noqa: F401
from rag_pipeline.tests.test_admin_engine import ScriptedModel
from rag_pipeline.tests.test_admin_run import git

BEFORE, AFTER = (base64.b64encode(PNG + name).decode() for name in (b"before", b"after"))
SKETCH = PNG + b"a sketch"


@pytest.fixture
def seen(monkeypatch):
    """The model that sees pictures: what it was asked, and with which pictures."""
    asked = []
    monkeypatch.setenv("LUMEN_API_KEY", "x")
    monkeypatch.setattr(vision, "lumen_offered", lambda: True)
    monkeypatch.setattr(vision, "ask", lambda question, pictures: asked.append((question, list(pictures))) or "The ring is cut off.")
    return asked


@pytest.fixture
def pages(browser, monkeypatch):  # noqa: F811
    """A browser that shows another picture of the page as it was than of the page as it is."""
    def look(page, work, **asked):  # noqa: F811
        old = browser.built[-1:] and page in befores
        return {**browser.look(page, work, **asked), "picture": BEFORE if old else AFTER, **(browser.old if old else {})}

    def build(folder, work, where=None):
        made = browser.build(folder, work)
        if browser.built[-1] == "export const a = 1;\n":
            befores.add(made)
        return made

    befores, browser.old = set(), {}
    monkeypatch.setattr(admin_browser, "look", look)
    monkeypatch.setattr(admin_ask.admin_frontend, "build_page", build)
    return browser


def look_of(page, seen_by=True):  # noqa: F811
    changed, repo = page
    if seen_by:
        changed.eyes = admin_ask.Eyes(repo, changed.job)
    repo.write_file(APP, "export const a = 2;\n")
    return changed, repo


def test_the_page_is_looked_at_before_and_after_the_change(page, pages, seen):  # noqa: F811
    changed, repo = look_of(page)
    changed.job.task, changed.job.messages = "Put a ring around the button", ["In blue"]
    steps = [{"click": "Tools"}]
    got = changed.open_page(steps, phone=True)
    assert got["ok"] and (got["before"], got["picture"]) == ("1.png", "2.png") and got["looks"] == "The ring is cut off."
    kept = [ar._jobs_dir() / f"{changed.job.id}.{name}" for name in ("1.png", "2.png")]
    assert [path.read_bytes() for path in kept] == [base64.b64decode(p) for p in (BEFORE, AFTER)]
    (question, pictures), = seen
    assert pictures == [base64.b64decode(p) for p in (BEFORE, AFTER)] and "The first is the page before" in question
    assert "Put a ring around the button\nIn blue" in question and '{"click": "Tools"}' in question
    first, second = pages.asked
    assert {k: v for k, v in first.items() if k != "page"} == {k: v for k, v in second.items() if k != "page"}, "the same steps"

    repo.write_file(APP, "export const a = 3;\n")
    got = changed.open_page(steps, phone=True)
    assert (got["before"], got["picture"]) == ("1.png", "3.png") and len(pages.asked) == 3, "the page before is one picture"
    assert changed.open_page()["before"] == "4.png", "of another view there is another one"
    changed.close()
    assert not list(repo.work_root.glob("admin-engine-page-*"))


def test_what_the_page_before_cannot_show_is_no_fault_of_the_change(page, pages, seen):  # noqa: F811
    changed, _ = look_of(page)
    pages.old = {"steps": ["nothing that shows is called “Ring”"], "errors": [{"error": "TypeError: x", "in": ""}]}
    got = changed.open_page([{"click": "Ring"}, {"press": "Escape"}])
    assert got["ok"] and got["before"] == "1.png" and got["not_there_before"].endswith("“Ring”") and "errors" not in got
    pages.old = {"no_part": "nothing that shows is called “.ring”"}
    assert changed.open_page(part=".ring")["not_there_before"].endswith("“.ring”")
    pages.old = {"error": "the browser had not finished after 90 seconds", "picture": None}
    got = changed.open_page()
    assert got["ok"] and "before" not in got and got["picture"], "the change is looked at alone"
    assert len(seen[-1][1]) == 1 and "The first is the page before" not in seen[-1][0]


def test_a_page_before_that_does_not_build_is_left_out(page, browser, seen):  # noqa: F811
    changed, repo = page
    root = repo.work
    (root / APP).write_text("this does not build\n")
    git(root, "-c", "user.name=T", "-c", "user.email=t@example.org", "commit", "-aqm", "a page that is broken")
    repo.write_file(APP, "export const a = 2;\n")
    got = changed.open_page()
    assert got["ok"] and "before" not in got and got["picture"] == "1.png"


def test_a_change_that_leaves_the_page_alone_has_no_page_before(page, pages, seen):  # noqa: F811
    changed, repo = page
    repo.write_file("agent_runtime/retries.py", "RETRIES = 0\n")
    got = changed.open_page()
    assert "before" not in got and len(pages.asked) == 1 and "looks" not in got, "and nobody looks where nobody can"


def test_a_model_that_does_not_answer_costs_only_its_impression(page, pages, seen, monkeypatch):  # noqa: F811
    changed, _ = look_of(page)

    def down(question, pictures):
        raise RuntimeError("HTTP 503")
    monkeypatch.setattr(vision, "ask", down)
    got = changed.open_page()
    assert got["ok"] and got["not_looked_at"].endswith("did not answer: HTTP 503") and got["shows"] and got["picture"]


def test_the_engine_has_a_picture_looked_at(page, pages, seen):  # noqa: F811
    changed, repo = look_of(page)
    folder = admin_files.folder(changed.job.id)
    folder.mkdir()
    (folder / "sketch.png").write_bytes(SKETCH)
    repo.attached = folder
    ar._save(changed.job)
    changed.open_page()
    eyes = changed.eyes
    got = eyes.look_at(["attached/sketch.png", "2.png"], "What differs?")
    assert got == {"ok": True, "looks": "The ring is cut off."} and seen[-1] == ("What differs?", [SKETCH, base64.b64decode(AFTER)])
    for wrong in ("9.png", "../../etc/passwd", "attached/none.png"):
        with pytest.raises(ValueError):
            eyes.look_at([wrong], "What is it?")
    assert "ask a question" in eyes.look_at([], "What?")["error"] and "ask a question" in eyes.look_at(["2.png"], " ")["error"]
    assert "1 to 4" in eyes.look_at(["2.png"] * 5, "What?")["error"] and len(seen) == 2
    eyes.looked = admin_ask.MAX_LOOKS
    assert "limit" in eyes.look_at(["2.png"], "What?")["error"]


# --- what the admin is shown --------------------------------------------------------------------

@pytest.fixture
def of_the_page(source, pages, seen, monkeypatch):  # noqa: F811
    """Runs that change the page, whose grade is not what is tested here."""
    root = source[0]
    (root / APP).parent.mkdir(parents=True)
    (root / APP).write_text("export const a = 1;\n")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "a page")
    monkeypatch.setattr(ar.admin_gate, "gate", lambda *a, **k: {"verdict": "pass", "reasons": []})
    monkeypatch.setattr(ar, "pr_body", lambda job: "the pull request")


def test_the_report_comes_with_the_page_before_and_after(of_the_page):
    engine = an_engine(*WRITES, ("write_file", {"path": APP, "content": "export const a = 2;\n"}), ("open_page", {}),
                       ("write_file", {"path": APP, "content": "export const a = 3;\n"}),
                       ("open_page", {"steps": [{"click": "Tools"}]}), ("open_page", {"phone": True}),
                       ("try_change", {"message": "double 1"}), ("open_page", {"phone": True}), "It has a ring now.")
    job = a_run(engine)
    assert job["state"] == "graded", job["error"]
    shown, = of(job, "shown")
    assert [(p["picture"], p["before"], p["steps"], p["phone"]) for p in shown["pictures"]] == [
        ("4.png", "3.png", [{"click": "Tools"}], False), ("7.png", "5.png", [], True)], "each view once, and not what an earlier version showed"
    kinds = [e["kind"] for e in ar.events(job["id"])]
    assert kinds.index("shown") + 1 == kinds.index("engine")
    prompt = engine.sent[0][0].content
    assert "look_at are what a model that can see" in prompt and "work as a designer does" in prompt


def test_the_admin_chooses_between_pictures(of_the_page):
    asked = {"question": "Which one?", "options": ["The ring", "The bar"], "notes": "The ring is a = 2, the bar a = 3.",
             "pictures": [{"picture": "2.png", "shows": "The  ring"}, {"picture": "3.png", "shows": "The bar"}]}
    engine = an_engine(*WRITES, ("write_file", {"path": APP, "content": "export const a = 2;\n"}), ("open_page", {}),
                       ("write_file", {"path": APP, "content": "export const a = 3;\n"}), ("open_page", {}),
                       ("ask_admin", {**asked, "pictures": [{"picture": "7.png"}]}),
                       ("ask_admin", {**asked, "pictures": [{"picture": "2.png"}] * 5}), ("ask_admin", asked))
    job = a_run(engine)
    assert job["state"] == "needs_input" and not of(job, "shown"), "it is not done"
    refused = [e["result"]["error"] for e in of(job, "result") if e["name"] == "ask_admin" and not e["ok"]]
    assert "'7.png'" in refused[0] and "at most 4" in refused[1]
    event, = of(job, "question")
    assert event["pictures"] == job["question"]["pictures"] == [
        {"picture": "2.png", "shows": "The ring"}, {"picture": "3.png", "shows": "The bar"}]

    engine = an_engine("As it is, then.", "Nothing was left to do.", "Nothing was left to do.")
    job = ar.follow_up(job["id"], "admin-1", "The bar", engine=engine, background=False)
    assert "They were shown:\n1. The ring (2.png)\n2. The bar (3.png)\n" in engine.prompts[0]
    assert job["state"] == "graded" and job["rounds"] == 2, job["error"]
    shown, = of(job, "shown")
    assert [p["picture"] for p in shown["pictures"]] == ["3.png"], "what it showed before the answer is still so"


# --- which model looks --------------------------------------------------------------------------

def test_where_no_model_sees_pictures_the_engine_has_none(of_the_page, monkeypatch):
    monkeypatch.delenv("LUMEN_API_KEY")
    bound = []
    monkeypatch.setattr(ScriptedModel, "bind_tools", lambda self, tools, **k: bound.append({t.name for t in tools}) or self)
    engine = an_engine(*WRITES, "Done.")
    a_run(engine)
    assert "look_at are" not in engine.sent[0][0].content and "open_page opens" in engine.sent[0][0].content
    assert "open_page" in bound[-1] and "look_at" not in bound[-1] and ar.about()["sees"] is False
    monkeypatch.setenv("LUMEN_API_KEY", "x")
    assert ar.about()["sees"] is True


@pytest.mark.parametrize("env, offered, says", [
    ({"LUMEN_API_KEY": "x"}, True, ""), ({}, True, "LUMEN_API_KEY"), ({"AGENT_MODEL_PROXY_URL": "http://proxy"}, True, ""),
    ({"LUMEN_API_KEY": "x"}, False, "AGENT_VISION_PROVIDER"), ({"AGENT_VISION_PROVIDER": "openai"}, False, "AGENT_VISION_MODEL"),
    ({"AGENT_VISION_PROVIDER": "OpenAI", "AGENT_VISION_MODEL": "sees"}, False, "")])
def test_which_model_looks(monkeypatch, env, offered, says):
    for name in ("LUMEN_API_KEY", "AGENT_MODEL_PROXY_URL", "AGENT_VISION_PROVIDER", "AGENT_VISION_MODEL"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(vision, "lumen_offered", lambda: offered)
    assert (says in vision.why_not()) if says else vision.why_not() == ""


def test_the_provider_is_the_operators(monkeypatch):
    built = []

    class Model:
        def invoke(self, messages):
            built.append(messages[0].content)
            return type("Reply", (), {"content": "Red"})()
    monkeypatch.setenv("AGENT_VISION_PROVIDER", "openai")
    monkeypatch.setenv("AGENT_VISION_MODEL", "sees")
    monkeypatch.setattr(vision, "build_llm", lambda provider, model: built.append((provider, model)) or Model())
    assert vision.ask("Which colour?", [PNG, SKETCH]) == "Red" and built[0] == ("openai", "sees")
    text, *pictures = built[1]
    assert text["text"] == "Which colour?" and [json.dumps(p).count("data:image/png;base64,") for p in pictures] == [1, 1]
    with pytest.raises(ValueError, match="not an image"):
        vision.ask("What?", [b"text"])
    monkeypatch.setattr(vision, "lumen_offered", lambda: False)
    assert vision._when(None) is True, "a user's picture is looked at by the same one"
