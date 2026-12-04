"""A widget's declared controls, and what a panel button may send (architecture stage NB1).

A panel the page draws with its own widget (the notebook's) declares its buttons as ``controls``,
in the shapes a panel of elements uses, plus a ``source`` field for a block of text the user edits.
panel_run reads the same declaration, so the widget can run a tool only as a control declares,
and a value a control writes as it is (``action: "replace"``) is the only value it can send.
"""
from __future__ import annotations

import json

import pytest

from agent_runtime import panel_run, plugins, session_memory
from agent_runtime.plugins.manifest import PluginError, validate_panel

THREAD = "widget-thread"
SAVE = {"type": "button", "label": "Save", "action": "tool", "tool": "edit_cell",
        "args": {"path": "{path}", "action": "replace", "index": "{index}", "source": "{source}"}}
RUN_ALL = {"type": "button", "label": "Run all", "action": "tool", "tool": "run_book",
           "args": {"path": "{path}"}}
RUN_UPTO = {"type": "button", "label": "Run up to", "action": "tool", "tool": "run_book",
            "args": {"path": "{path}", "upto": "{upto}"}}
CONTROLS = [
    {"type": "input", "id": "path", "label": "Notebook"},
    {"type": "input", "id": "index", "label": "Cell"},
    {"type": "input", "id": "upto", "label": "Up to"},
    {"type": "source", "id": "source", "label": "Cell source", "language": "python"},
    SAVE, RUN_ALL, RUN_UPTO,
    {"type": "button", "label": "Explain", "action": "prompt",
     "template": "Explain cell {index} of {path}:\n{source}"},
]
PANEL = {"title": "Book", "slot": "composer", "widget": "book", "controls": CONTROLS}


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))
    session_memory.clear_session(THREAD)
    yield
    session_memory.clear_session(THREAD)


def _registry(monkeypatch, calls):
    from langchain_core.tools import StructuredTool

    def edit_cell(path: str, action: str, index: int = 0, source: str = "") -> str:
        """Edit a cell."""
        calls.append(("edit_cell", path, action, index, source))
        return json.dumps({"ok": True})

    def run_book(path: str, upto: int = -1) -> str:
        """Run the book."""
        calls.append(("run_book", path, upto))
        return json.dumps({"ok": True})

    reg = plugins.PluginRegistry([plugins.Plugin(
        id="book", peers={"analyze", "code"}, order=1, panel=PANEL,
        tools=lambda ctx: [StructuredTool.from_function(edit_cell),
                           StructuredTool.from_function(run_book)])])
    monkeypatch.setattr(plugins, "registry", lambda: reg)
    return reg


# --- the declaration --------------------------------------------------------------------------

def test_a_widget_declares_its_controls_and_a_source_field():
    validate_panel("p", PANEL)


@pytest.mark.parametrize("panel,needle", [
    ({**PANEL, "controls": []}, "controls must be a list of 1 to 30"),
    ({**PANEL, "controls": [{"type": "source", "id": "source", "label": "S", "language": "sh"}]},
     "language must be one of"),
    ({**PANEL, "controls": [{"type": "source", "id": "Source", "label": "S"}]},
     "controls\\[0\\]: id must be a unique"),
    ({**PANEL, "controls": [SAVE]}, "no earlier input or choice declares"),
    ({"title": "T", "slot": "composer", "elements": [{"type": "text", "text": "x"}],
      "controls": CONTROLS}, "controls are a widget's"),
])
def test_bad_controls_stop_the_boot(panel, needle):
    with pytest.raises(PluginError, match=needle):
        validate_panel("p", panel)


def test_a_panel_of_elements_can_have_a_source_field_too():
    validate_panel("p", {"title": "T", "slot": "sidebar", "elements": CONTROLS})


# --- running a control ------------------------------------------------------------------------

def test_a_control_runs_its_tool_through_the_panel_path(monkeypatch):
    calls = []
    _registry(monkeypatch, calls)
    out = panel_run.run("book", "edit_cell", {"path": "a.ipynb", "action": "replace", "index": 2,
                                              "source": "x = 1\nprint(x)\n"}, thread_id=THREAD)
    assert out["status"] == "ran" and out["ok"]
    assert calls == [("edit_cell", "a.ipynb", "replace", 2, "x = 1\nprint(x)\n")]
    rows = [r for r in session_memory.get_session_actions(THREAD) if r.get("tool") == "edit_cell"]
    assert rows and rows[0]["via"] == "panel"


@pytest.mark.parametrize("args,needle", [
    ({"path": "a.ipynb", "action": "delete", "index": 2}, "sends action='replace', not 'delete'"),
    ({"path": "a.ipynb", "action": "Replace"}, "not 'Replace'"),
    ({"path": "a.ipynb", "cell_type": "markdown"}, "does not send cell_type"),
])
def test_a_value_a_control_writes_as_it_is_cannot_be_changed(monkeypatch, args, needle):
    calls = []
    _registry(monkeypatch, calls)
    with pytest.raises(panel_run.PanelRunError, match=needle):
        panel_run.run("book", "edit_cell", args, thread_id=THREAD)
    assert calls == []


def test_two_buttons_for_one_tool_are_told_apart_by_what_they_send(monkeypatch):
    calls = []
    _registry(monkeypatch, calls)
    panel_run.run("book", "run_book", {"path": "a.ipynb"}, thread_id=THREAD)
    panel_run.run("book", "run_book", {"path": "a.ipynb", "upto": 3}, thread_id=THREAD)
    assert calls == [("run_book", "a.ipynb", -1), ("run_book", "a.ipynb", 3)]
    assert panel_run.declared_button(plugins.registry().get("book"), "run_book",
                                     {"path": "a", "upto": 1})["label"] == "Run up to"
    with pytest.raises(panel_run.PanelRunError, match="does not send other"):
        panel_run.run("book", "run_book", {"path": "a.ipynb", "other": 1}, thread_id=THREAD)


# --- the plugin list --------------------------------------------------------------------------

@pytest.mark.parametrize("loop,state", [("single", "on"), ("peers", "off")])
def test_a_single_loop_plugin_is_listed_on_where_the_single_loop_is_the_default(monkeypatch, loop, state):
    """The Tools tab offers a panel only for a plugin listed "on". The list built its sample turn
    without the single loop's handle, so the notebook plugin (single loop only) read "off" in the
    deployment whose default the single loop is, and its panel could not be opened."""
    from agent_runtime.plugins import catalog

    monkeypatch.setenv("AGENT_LOOP", loop)
    monkeypatch.setenv("AGENT_CODE_EXEC", "1")
    plugins.reset_registry()
    catalog.clear_cache()
    try:
        row = next(r for r in catalog.describe(fresh=True)["plugins"] if r["id"] == "notebook")
    finally:
        plugins.reset_registry()
        catalog.clear_cache()
    assert row["state"] == state
    assert row["panel"]["widget"] == "notebook"
