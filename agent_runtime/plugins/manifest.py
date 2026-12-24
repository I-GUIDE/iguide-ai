"""A plugin's manifest: what it is, where it binds, and what its tools are allowed to mean.

The manifest is data. It is validated before any of the plugin's code runs, so a bad one stops
the boot with its id instead of surfacing as a missing tool mid-turn.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, FrozenSet, List, Mapping, Optional, Union

from agent_runtime.plugins.hookspecs import hookimpl
from agent_runtime.plugins.profile import RIGHTS, PluginError   # which runs without the rest of this

API_VERSION = 1
#: ``ToolFlags.timeout_s`` of a tool that keeps a time limit of its own (stage 382), as one that
#: runs code does. The host steps in only when that one failed: longer than any of them allows.
OWN_LIMIT = 7200.0
PEERS = frozenset({"analyze", "code"})
#: The three values a manifest's ``peers`` takes, named once for builtin.py and for the plugins
#: that live in package directories (stage 131).
BOTH = PEERS
ANALYZE = frozenset({"analyze"})
CODE = frozenset({"code"})
_ID_RE = re.compile(r"^[a-z][a-z0-9_]{1,47}$")
_EVENT_RE = re.compile(r"^[a-z][a-z0-9_]{1,47}$")
_REQUEST_FIELD_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{1,47}$")

#: The chat request's fields the host reads itself (``gateway/request_contract.py``, the
#: server's routes, the switches each module reads), in both spellings. A plugin may not declare
#: one (stage 151): it would be handed, and could rebind, what the host decides.
HOST_REQUEST_FIELDS = frozenset("""
    user_input userQuery thread_id threadId memory_id memoryId turn_id turnId
    chatOnly chat_only createMode create_mode gatewayMemory agentLoop agent_loop validation validate
    model provider reasoning_effort reasoningEffort llmModel llm_model llmProvider llm_provider
    file_ids fileIds filePaths file_paths codeExec code_exec codePeer code_peer codePeerModel
    code_peer_model includeMcpTools include_mcp_tools mcpModules mcp_modules enabledSearchMethods
    enabled_search_methods toolStrategy tool_strategy usePersistentMemory use_persistent_memory
    smartToolRouting smart_tool_routing skillPaths skill_paths skillRoots skill_roots
    availableSkills available_skills agentDev agent_dev verbose forcedIntent forced_intent
    unifiedPeer unified_peer conversationName conversation_name recentK recent_k reactHistory
    react_history keepFiles rewindTo rewind_to turnKey turn_key
""".split())


#: The hooks a manifest may supply, by the name of its field and of the specification.
HOOKS = ("tools", "before_tool", "turn_end_check", "prompt_sections", "after_tool", "step_context",
         "on_request_error", "restrict", "result_note", "prompt_slot")


@dataclass(frozen=True)
class ToolFlags:
    """What the host needs to know about one tool beyond its schema.

    These replace sets of tool names kept beside the code that reads them. A flag is declared by
    the plugin that owns the tool, so a new tool takes part in a behaviour by saying so.
    """
    #: A repeat of an identical call may be answered from the turn's log (stage 42). False for a
    #: call with an effect beyond its result.
    idempotent: bool = True
    #: The tool's only output is a layer on the client's map: not offered to a chat-only client.
    map_only: bool = False
    #: Not offered to a chat-only client for another reason (its hits do not fit that client).
    chat_only_blocked: bool = False
    #: Needs a vector file: dropped when every upload is tabular.
    vector_only: bool = False
    #: Seconds a call may take before the turn goes on without it (stages 141 and 382,
    #: ``tool_limits``). None for the host's default, ``OWN_LIMIT`` for a tool with a time limit of
    #: its own, 0 for none. ``AGENT_TOOL_TIMEOUTS`` overrides it per tool.
    timeout_s: Optional[float] = None
    #: Times a call that RAISED is tried again, for an idempotent tool only (at most 2).
    retries: int = 0
    #: The outside service every call of this tool needs ("rs_embed"), several of them with a space
    #: between ("search embedding"), or "" for none. A plugin
    #: that knows the service's health may leave the tool out of a turn while it is down (stage
    #: 143, ``unreachable_services``).
    service: str = ""
    #: The tool runs code in the sandbox, or on another kernel, and its JSON result says whether
    #: the run succeeded as ``ok`` (stage 197). Such a call is an execution record for the checks
    #: that ask whether code shown in an answer was run: ``notebook_run`` runs ``execute_code``
    #: itself, and the code-not-run check, which looked for the name ``execute_code``, fired on a
    #: turn whose notebook had just run.
    executes_code: bool = False
    # The flags below replaced sets of names in ``supervisor/graph.py`` and ``client_profile.py``
    # (stage 204). A tool two plugins bind is declared the same way by both
    # (``test_tool_flags_replace_the_name_sets.py`` holds that).
    #: Puts a result on the map from geometry already in hand (``add_map_layer``): bound with no
    #: upload, and a map turn that held one may be asked to use it.
    map_delivery: bool = False
    #: A successful call is expected to deliver a map layer. Documentation and a test invariant,
    #: not a delivery signal: whether a layer arrived is asked of the result
    #: (``map_layers.delivers_map_layer``).
    map_layer: bool = False
    #: The result is evidence: its hits become the turn's retrieved documents.
    retrieval: bool = False
    #: The result is rows from the method library (symbol, signature, import line), rendered as
    #: documents rather than harvested.
    method_source: bool = False
    #: A search: its ledger row keeps the method and the count, renamed for the reader.
    ledger_search: bool = False
    #: A knowledge-base tool the code-writing peers hold (``_peer_kb_tools``), so a peer that is
    #: about to re-implement a step can find the method the platform already has.
    kb_source: bool = False


def _always(ctx: Any) -> bool:
    return True


# --- a declared panel (plugin-system-plan.md, "Frontend contributions", level 1; stage 118) ----
#
# A panel is data the map UI draws with its own components, so no plugin code runs in the browser.
# Two forms:
#   {"title", "slot", "widget": "<name>"}    a panel the frontend ships, named by the plugin. For
#                                            a built-in whose controls are bespoke (rs-embed).
#   {"title", "slot", "elements": [...]}     drawn from elements: text, an input, a choice, and a
#                                            button that puts a prompt built from them in the
#                                            composer, or (stage 187) runs one of the plugin's own
#                                            tools with arguments built from them
#                                            (``agent_runtime/panel_run.py``).
# A frontend that does not know a widget's name shows nothing for it.
#
# A widget may declare ``controls`` (stage NB1): elements of the same shapes, which the widget
# draws its own way. They are what its buttons may do: a widget runs a tool or stages a prompt
# only as a control declares, because panel_run reads the same declaration. A ``source`` element
# is a field holding a block of text a user edits (a notebook cell's source), longer than an
# input's one line.

#: Where a panel goes: above the composer, in the Tools sidebar, as a card on the map (stage 227),
#: or under each answer that used one of its plugin's tools (stage 229).
PANEL_SLOTS = frozenset({"composer", "sidebar", "map", "answer"})
PANEL_ELEMENTS = frozenset({"text", "input", "choice", "source", "button", "table", "layers", "legend"})
#: A field of a tool's JSON result, dotted for a nested one (a table's rows and columns, stage 223).
_PATH_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}(\.[A-Za-z_][A-Za-z0-9_]{0,63}){0,5}$")
PANEL_ACTIONS = frozenset({"prompt", "tool", "map"})
#: What a ``map`` button may do to layers already on the map (stage 221): the page's own layer
#: changes, which the agent's ``map_action`` also has (a test holds the two together). A press
#: never reaches the server; the page applies it as it applies a press in the layer panel.
MAP_BUTTON_ACTIONS = frozenset({"show", "hide", "show_only", "remove", "bring_to_front",
                                "send_to_back", "zoom_to", "group", "ungroup", "opacity", "color"})
#: What a ``map`` button's ``layers`` may match on, as a user's layer rules do (stage 220).
MAP_BUTTON_CONDITIONS = ("tool", "source", "label", "group")
_HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
#: What a ``source`` element holds, for how the page draws it.
SOURCE_LANGUAGES = frozenset({"python", "markdown", "text"})
_TOOL_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_FIELD_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
_PLACEHOLDER_RE = re.compile(r"\{([a-z][a-z0-9_]{0,31})\}")
_WIDGET_RE = re.compile(r"^[a-z][a-z0-9-]{1,47}$")


def _text(value: Any, limit: int) -> bool:
    return isinstance(value, str) and 0 < len(value.strip()) <= limit


#: What an ``input`` holds (stage 230): one line of text (the default, as before), a number, a date
#: written YYYY-MM-DD, or an area: the region drawn on the map, written ``west,south,east,north`` in
#: degrees. A number or a date may declare ``min`` and ``max``; an area's value comes from the map,
#: so it has no default.
INPUT_KINDS = frozenset({"text", "number", "date", "area"})
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _number(value: Any) -> Optional[Union[int, float]]:
    """*value* as a number, from a number or a numeric string; None for anything else (true/false
    included, which Python counts as numbers)."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return value if value == value and abs(value) != float("inf") else None
    if isinstance(value, str):
        text = value.strip()
        try:
            return int(text)
        except ValueError:
            pass
        try:
            out = float(text)
        except ValueError:
            return None
        return out if out == out and abs(out) != float("inf") else None
    return None


def _date(value: Any) -> Optional[str]:
    import datetime as _dt

    if not isinstance(value, str) or not _DATE_RE.match(value.strip()):
        return None
    try:
        return _dt.date.fromisoformat(value.strip()).isoformat()
    except ValueError:
        return None


def field_value(el: Mapping[str, Any], value: Any) -> Any:
    """*value* as a typed ``input`` *el* holds it (stage 230), or ``ValueError`` saying why not. A
    number comes back as a number, a date and an area as their normal text. A text field's value is
    returned as it is."""
    kind = el.get("kind") or "text"
    if kind == "number":
        num = _number(value)
        if num is None:
            raise ValueError(f"{value!r} is not a number")
        if el.get("min") is not None and num < el["min"]:
            raise ValueError(f"{num} is below min {el['min']}")
        if el.get("max") is not None and num > el["max"]:
            raise ValueError(f"{num} is above max {el['max']}")
        return num
    if kind == "date":
        day = _date(value)
        if day is None:
            raise ValueError(f"{value!r} is not a date written YYYY-MM-DD")
        if el.get("min") and day < el["min"]:
            raise ValueError(f"{day!r} is before min {el['min']}")
        if el.get("max") and day > el["max"]:
            raise ValueError(f"{day!r} is after max {el['max']}")
        return day
    if kind == "area":
        parts = value.split(",") if isinstance(value, str) else []
        nums = [_number(p) if p.strip() else None for p in parts]
        if len(nums) != 4 or any(n is None for n in nums):
            raise ValueError(f"{value!r} is not an area written west,south,east,north in degrees")
        west, south, east, north = nums
        if not (-180 <= west <= 180 and -180 <= east <= 180):
            raise ValueError("an area's longitude must be between -180 and 180")
        if not (-90 <= south <= 90 and -90 <= north <= 90):
            raise ValueError("an area's latitude must be between -90 and 90")
        if west >= east:
            raise ValueError("an area's west is not less than east")
        if south >= north:
            raise ValueError("an area's south is not less than north")
        return ",".join(f"{n:g}" if isinstance(n, float) else str(n) for n in nums)
    return value


def _validate_input_kind(bad: Callable[[str], "PluginError"], el: Mapping[str, Any], where: str) -> None:
    kind = el.get("kind", "text")
    if kind not in INPUT_KINDS:
        raise bad(f"{where}: kind must be one of {sorted(INPUT_KINDS)}")
    bounds = [b for b in ("min", "max") if el.get(b) is not None]
    if kind == "area":
        if el.get("default") is not None:
            raise bad(f"{where}: an area has no default; its value is the region drawn on the map")
        if bounds:
            raise bad(f"{where}: an area has no min or max")
        return
    if kind == "text":
        if bounds:
            raise bad(f"{where}: only a number or a date has a min or max")
        return
    read = _date if kind == "date" else _number
    for b in bounds:
        ok = read(el[b]) is not None and (kind == "date" or not isinstance(el[b], str))
        if not ok:
            raise bad(f"{where}: {b} must be " + ("a date written YYYY-MM-DD" if kind == "date" else "a number"))
    if len(bounds) == 2 and read(el["min"]) > read(el["max"]):
        raise bad(f"{where}: min is more than max")
    if el.get("default") is not None:
        try:
            field_value(el, el["default"])
        except ValueError as exc:
            raise bad(f"{where}: default {exc}") from None


def validate_panel(plugin_id: str, panel: Any) -> None:
    """Raise ``PluginError`` naming the first thing wrong with a declared panel."""
    def bad(why: str) -> PluginError:
        return PluginError(f"plugin {plugin_id}: panel: {why}")

    if not isinstance(panel, Mapping):
        raise bad("must be a mapping")
    if not _text(panel.get("title"), 60):
        raise bad("needs a title of at most 60 characters")
    if panel.get("slot") not in PANEL_SLOTS:
        raise bad(f"slot must be one of {sorted(PANEL_SLOTS)}")
    widget, elements = panel.get("widget"), panel.get("elements")
    if (widget is None) == (elements is None):
        raise bad("needs exactly one of widget or elements")
    controls = panel.get("controls")
    if widget is not None:
        if not isinstance(widget, str) or not _WIDGET_RE.match(widget):
            raise bad("widget must be a lowercase name with hyphens")
        if controls is None:
            return
        if not isinstance(controls, list) or not 0 < len(controls) <= 30:
            raise bad("controls must be a list of 1 to 30 entries")
        _validate_elements(bad, controls, "controls")
        return
    if controls is not None:
        raise bad("controls are a widget's; a panel of elements declares its buttons there")
    if not isinstance(elements, list) or not 0 < len(elements) <= 30:
        raise bad("elements must be a list of 1 to 30 entries")
    _validate_elements(bad, elements, "elements", from_turn=panel.get("slot") == "answer")


def _validate_table(bad: Callable[[str], PluginError], el: Mapping[str, Any], where: str,
                    runs: Optional[set]) -> None:
    """A table of the latest result of one of the panel's own tool buttons (stage 223): ``rows``
    names the result's list of objects (dotted; absent, the result itself is one row), and each
    column a field of a row. The page draws the values as text."""
    unknown = sorted(set(el) - {"type", "tool", "rows", "columns", "label"})
    if unknown:
        raise bad(f"{where}: unknown key {unknown[0]}")
    # Under an answer (``runs`` None) a table shows the turn's result of a tool, button or not;
    # a user's plugin is held to its own tool where its package is checked (sandboxed_plugins).
    if runs is None:
        if not isinstance(el.get("tool"), str) or not _TOOL_RE.match(el["tool"]):
            raise bad(f"{where}: table must name a tool")
    elif el.get("tool") not in runs:
        raise bad(f"{where}: table names {el.get('tool')}, which no tool button of this panel runs")
    if el.get("rows") is not None and not (isinstance(el["rows"], str) and _PATH_RE.match(el["rows"])):
        raise bad(f"{where}: rows must be a field name of the result, dotted for a nested one")
    if el.get("label") is not None and not _text(el["label"], 60):
        raise bad(f"{where}: label needs 1 to 60 characters")
    columns = el.get("columns")
    if not isinstance(columns, list) or not 0 < len(columns) <= 8:
        raise bad(f"{where}: columns must be 1 to 8 entries of {{key, label}}")
    for c in columns:
        if not isinstance(c, Mapping) or not isinstance(c.get("key"), str) or not _PATH_RE.match(c["key"]):
            raise bad(f"{where}: a column's key must be a field name of a row, dotted for a nested one")
        if not _text(c.get("label"), 40):
            raise bad(f"{where}: a column's label needs 1 to 40 characters")


def _validate_elements(bad: Callable[[str], PluginError], elements: List[Any], name: str,
                       from_turn: bool = False) -> None:
    fields: Dict[str, Any] = {}
    # The tools this panel's buttons run, which a table may show the result of (stage 223). A
    # panel under an answer is filled from the turn's results instead (stage 229).
    runs = None if from_turn else {el.get("tool") for el in elements if isinstance(el, Mapping)
                                   and el.get("type") == "button" and el.get("action") == "tool"}
    for i, el in enumerate(elements):
        where = f"{name}[{i}]"
        if not isinstance(el, Mapping) or el.get("type") not in PANEL_ELEMENTS:
            raise bad(f"{where}: type must be one of {sorted(PANEL_ELEMENTS)}")
        kind = el["type"]
        if kind == "table":
            _validate_table(bad, el, where, runs)
            continue
        if kind in ("layers", "legend"):
            _validate_layer_view(bad, el, where)
            continue
        if kind == "text":
            if not _text(el.get("text"), 500):
                raise bad(f"{where}: text needs 1 to 500 characters")
            continue
        if kind in ("input", "choice", "source"):
            fid = el.get("id")
            if not isinstance(fid, str) or not _FIELD_RE.match(fid) or fid in fields:
                raise bad(f"{where}: id must be a unique lowercase identifier")
            if not _text(el.get("label"), 60):
                raise bad(f"{where}: label needs 1 to 60 characters")
            if kind == "choice":
                options = el.get("options")
                if not isinstance(options, list) or not 0 < len(options) <= 12 or not all(
                        isinstance(o, Mapping) and _text(o.get("value"), 80) and _text(o.get("label"), 60)
                        for o in options):
                    raise bad(f"{where}: options must be 1 to 12 entries of {{value, label}}")
                values = [o["value"] for o in options]
                if len(set(values)) != len(values):
                    raise bad(f"{where}: option values repeat")
                if el.get("default") is not None and el.get("default") not in values:
                    raise bad(f"{where}: default is not one of the options")
            if kind == "input":
                _validate_input_kind(bad, el, where)
            if kind == "source" and el.get("language") not in (None, *SOURCE_LANGUAGES):
                raise bad(f"{where}: language must be one of {sorted(SOURCE_LANGUAGES)}")
            fields[fid] = el
            continue
        # a button
        if not _text(el.get("label"), 40):
            raise bad(f"{where}: label needs 1 to 40 characters")
        if el.get("action") not in PANEL_ACTIONS:
            raise bad(f"{where}: action must be one of {sorted(PANEL_ACTIONS)}")
        if el["action"] == "map":
            _validate_map_button(bad, el, where, fields)
            continue
        if el["action"] == "tool":
            # Runs one of the plugin's own tools (stage 187). Which tools the plugin binds is known
            # only for a turn, so that is checked when the button is pressed (panel_run).
            if not isinstance(el.get("tool"), str) or not _TOOL_RE.match(el["tool"]):
                raise bad(f"{where}: tool must name one of the plugin's tools")
            # record: false, a read the page repeats (a status poll): panel_run writes no ledger
            # row for it, since the agent's next turn would only read the same answer many times.
            if "record" in el and not isinstance(el["record"], bool):
                raise bad(f"{where}: record must be true or false")
            args = el.get("args")
            if not isinstance(args, Mapping) or not args or len(args) > 12:
                raise bad(f"{where}: args must map 1 to 12 of the tool's parameters to values")
            for param, value in args.items():
                if not isinstance(param, str) or not _FIELD_RE.match(param):
                    raise bad(f"{where}: args: {param!r} is not a parameter name")
                if isinstance(value, bool) or isinstance(value, (int, float)):
                    continue
                if not _text(value, 200):
                    raise bad(f"{where}: args.{param} must be a number, true/false, or text of "
                              "1 to 200 characters")
                unknown = [n for n in _PLACEHOLDER_RE.findall(value) if n not in fields]
                if unknown:
                    raise bad(f"{where}: args.{param} names {unknown}, which no earlier input or "
                              "choice declares")
            continue
        template = el.get("template")
        if not _text(template, 1000):
            raise bad(f"{where}: template needs 1 to 1000 characters")
        unknown = [n for n in _PLACEHOLDER_RE.findall(template) if n not in fields]
        if unknown:
            raise bad(f"{where}: template names {unknown}, which no earlier input or choice declares")


def _validate_selector(bad: Callable[[str], PluginError], layers: Any, where: str, name: str,
                       placeholders: Callable[[str, str], None]) -> None:
    """Which layers on the map a map button or a layer view names: by what drew them (``tool``, one
    name or a list), their ``source``, a part of their ``label`` or their ``group``; never by id,
    which is minted per turn."""
    if not isinstance(layers, Mapping) or not layers:
        raise bad(f"{where}: {name} must name at least one of {list(MAP_BUTTON_CONDITIONS)}")
    for key, value in layers.items():
        if key not in MAP_BUTTON_CONDITIONS:
            raise bad(f"{where}: {name}: unknown condition {key} "
                      f"(one of {list(MAP_BUTTON_CONDITIONS)})")
        if key == "tool":
            names = value if isinstance(value, list) else [value]
            if not 0 < len(names) <= 12 or not all(isinstance(n, str) and _TOOL_RE.match(n)
                                                   for n in names):
                raise bad(f"{where}: {name}.tool must be a tool name or a list of 1 to 12")
            continue
        if not _text(value, 80):
            raise bad(f"{where}: {name}.{key} needs 1 to 80 characters")
        placeholders(value, f"{name}.{key}")


def _validate_layer_view(bad: Callable[[str], PluginError], el: Mapping[str, Any], where: str) -> None:
    """A list of the layers on the map that ``layers`` names, each with a switch to show or hide
    it, or their legends (stage 226). Both are live views of the map the page draws from its own
    layer state, so they take no placeholders: a field's value would not be a layer list's."""
    unknown = sorted(set(el) - {"type", "layers", "label"})
    if unknown:
        raise bad(f"{where}: unknown key {unknown[0]}")

    def no_placeholders(value: str, name: str) -> None:
        if _PLACEHOLDER_RE.search(value):
            raise bad(f"{where}: {name}: a {el['type']} element shows what is on the map and "
                      "takes no placeholders")

    _validate_selector(bad, el.get("layers"), where, "layers", no_placeholders)
    if el.get("label") is not None and not _text(el["label"], 60):
        raise bad(f"{where}: label needs 1 to 60 characters")


def _validate_map_button(bad: Callable[[str], PluginError], el: Mapping[str, Any], where: str,
                         fields: Mapping[str, Any]) -> None:
    """A button that changes layers already on the map (stage 221): ``map`` names the change and
    the layers it applies to, by what drew them (``tool``, one name or a list), their ``source``,
    a part of their ``label`` or their ``group``. Text may name an earlier field ({name})."""
    m = el.get("map")
    if not isinstance(m, Mapping):
        raise bad(f"{where}: map must be an object naming an action and the layers it acts on")
    unknown = sorted(set(m) - {"action", "layers", "label", "value", "color"})
    if unknown:
        raise bad(f"{where}: map: unknown key {unknown[0]}")
    if m.get("action") not in MAP_BUTTON_ACTIONS:
        raise bad(f"{where}: map.action must be one of {sorted(MAP_BUTTON_ACTIONS)}")

    def placeholders(value: str, name: str) -> None:
        missing = [n for n in _PLACEHOLDER_RE.findall(value) if n not in fields]
        if missing:
            raise bad(f"{where}: {name} names {missing}, which no earlier input or choice declares")

    _validate_selector(bad, m.get("layers"), where, "map.layers", placeholders)
    action = m["action"]
    if action == "group":
        if not _text(m.get("label"), 60):
            raise bad(f"{where}: map.label needs the group's name, 1 to 60 characters")
        placeholders(m["label"], "map.label")
    if action == "opacity":
        v = m.get("value")
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= 1:
            raise bad(f"{where}: map.value must be an opacity from 0 to 1")
    if action == "color" and not (isinstance(m.get("color"), str) and _HEX_RE.match(m["color"])):
        raise bad(f"{where}: map.color must be #rrggbb")


#: How a built-in reaches a user (``Plugin.offer``, stage 182).
OFFERS = frozenset({"always", "install"})


@dataclass(eq=False)
class Plugin:
    """One toolset, as the host sees it.

    ``order`` is the position its tools take in the list a loop binds, lowest first, ties broken
    by id. It may differ per loop (``{"analyze": 10, "code": 70}``): the two peers grew their
    lists in different orders, and the order a model is shown is not changed by a refactor.
    """
    id: str
    #: Which loops bind it.
    peers: FrozenSet[str]
    order: Union[int, Mapping[str, int]]
    #: ``tools(ctx) -> list``. Called every turn; may close over per-turn state.
    tools: Optional[Callable[[Any], Any]] = None
    #: ``when(ctx) -> bool``. The gate. Not asked for a loop outside ``peers``.
    when: Callable[[Any], bool] = _always
    #: What the plugin is, in one line, for a person reading the plugin list. Left empty where
    #: ``summary`` already says it.
    about: str = ""
    #: What switches it on, for a person reading the plugin list, when its gate depends on a
    #: setting or on the kind of turn (``when`` is code and cannot be shown).
    enabled_by: str = ""
    #: The ``make_*_tools`` factory behind it, for the capability registry and its drift test.
    factory: str = ""
    #: The clause the supervisor reads for this toolset; empty when it is told nothing.
    summary: str = ""
    #: Where that clause stands among a peer's clauses, lowest first.
    summary_order: int = 0
    extraction_summary: str = ""
    requires_extraction: bool = False
    requires_skills: bool = False
    requires_flag: str = ""
    #: Per-tool flags, by tool name. ``"*"`` holds the limits (``timeout_s``, ``retries``) of every
    #: tool it binds and does not name, for one whose tools' names are not known beforehand.
    flags: Dict[str, ToolFlags] = field(default_factory=dict)
    #: A tool of this plugin whose name is already bound is dropped, where otherwise a duplicate
    #: name is an error. For a toolset merged over others on purpose, and for tools listed by a
    #: remote server.
    yields: bool = False
    #: Log a failure to build with its traceback (``True``) or one line (``False``).
    loud: bool = False
    before_tool: Optional[Callable[..., Any]] = None
    turn_end_check: Optional[Callable[..., Any]] = None
    #: ``prompt_sections(ctx)``: text added to the loop's system prompt while the gate is open.
    prompt_sections: Optional[Callable[..., Any]] = None
    #: ``after_tool(call, result, ctx)``: sees each result of a call that ran. Changes nothing.
    after_tool: Optional[Callable[..., Any]] = None
    #: ``step_context(ctx)``: text added before a model step of the single loop (stage 140).
    step_context: Optional[Callable[..., Any]] = None
    #: ``on_request_error(error, ctx)``: ``retry``, ``compact`` or ``fail`` for a failed model
    #: request of the single loop (stage 142, ``request_errors``).
    on_request_error: Optional[Callable[..., Any]] = None
    #: ``restrict(ctx, names)``: names of this turn's tools to leave out, once a turn, in the
    #: single loop (stage 143). It can only remove.
    restrict: Optional[Callable[..., Any]] = None
    #: ``result_note(call, result, ctx)``: a note the model reads after a tool's result, in the
    #: single loop (stage 144). The result itself, and what the checks read, are unchanged.
    result_note: Optional[Callable[..., Any]] = None
    #: ``prompt_slot(name, ctx)``: the text of a named slot of the single loop's persona, or
    #: None (stage 205). Asked whatever the gate says this turn: the function reads ``ctx``.
    prompt_slot: Optional[Callable[..., Any]] = None
    #: Stream events this plugin sends to the client, by name (the map's ``map_layer``). The
    #: server forwards an event a loaded plugin declares, as it is, to every client: a declared
    #: event is something the user sees happen, not a detail of how the turn ran.
    events: FrozenSet[str] = frozenset()
    #: Fields of the chat request body this plugin reads (the map's ``mapState``), every spelling
    #: (stage 151). The server and the gateway front name none of them: the front strips them and
    #: forwards what ``read_request`` returns, and the agent binds that with ``bind_request``.
    request_fields: FrozenSet[str] = frozenset()
    #: ``read_request(body) -> Mapping``: this plugin's fields from a request body, cleaned, keyed
    #: by the spelling to forward. Empty when the body has none.
    read_request: Optional[Callable[..., Any]] = None
    #: ``bind_request(fields) -> undo``: bind what ``read_request`` returned for the turn; the
    #: host calls the returned function when the turn ends.
    bind_request: Optional[Callable[..., Any]] = None
    #: ``upload_fields(record) -> Mapping``: fields this plugin adds to the record the upload route
    #: returns for each stored file (the map's ``layer_id``, stage 157). A field the record already
    #: has is not replaced.
    upload_fields: Optional[Callable[..., Any]] = None
    #: ``describe(tool, args, name) -> str | None``: what a call of one of this plugin's tools is
    #: doing, in words ("Editing cell 3 of the notebook a.ipynb"), or None for a tool it does not
    #: know (stage 322, ``agent_runtime/tool_phrases.py``). ``name(file_id)`` gives a file's name
    #: as its owner knows it. Sent with every ``tool_call`` event as ``phrase``; a tool no plugin
    #: describes gets its name in words. Not a pluggy hook: the host asks the tool's own plugin.
    describe: Optional[Callable[..., Any]] = None
    #: A panel the map UI draws for this plugin (``validate_panel``); None for none.
    panel: Optional[Mapping[str, Any]] = None
    # How a user comes to have it (stage 182). "always": on for every turn its gate allows, as every
    # built-in was. "install": listed in the Tools tab's Market and off until the user installs it,
    # like a shared plugin. For an admin-made plugin, so that each one does not lengthen every
    # user's tool list.
    offer: str = "always"
    #: Why a user may not switch it off, in the words the Tools tab shows; "" for the usual rule
    #: (stage 200). For a plugin whose job is to say what the user switched off: switching
    #: everything off switched it off too, and the model was told nothing.
    always_on: str = ""
    #: What a user needs a right for to have it (``access.RIGHTS``, stage 365); "" for nothing. Without
    #: the right the plugin is no part of their turns, whatever they switch, and the Tools tab says why.
    right: str = ""
    api_version: int = API_VERSION

    def __post_init__(self) -> None:
        if not _ID_RE.match(str(self.id or "")):
            raise PluginError(f"plugin id {self.id!r} is not a lowercase identifier")
        if self.api_version != API_VERSION:
            raise PluginError(f"plugin {self.id}: api_version {self.api_version} is not "
                              f"{API_VERSION}, the version this host implements")
        self.peers = frozenset(self.peers)
        unknown = self.peers - PEERS
        if not self.peers or unknown:
            raise PluginError(f"plugin {self.id}: peers must be a non-empty subset of "
                              f"{sorted(PEERS)}, got {sorted(self.peers)}")
        if isinstance(self.order, Mapping):
            missing = self.peers - set(self.order)
            if missing:
                raise PluginError(f"plugin {self.id}: no order for {sorted(missing)}")
        elif not isinstance(self.order, int) or isinstance(self.order, bool):
            raise PluginError(f"plugin {self.id}: order must be a number or one per peer")
        for name, flags in self.flags.items():
            if type(flags) is not ToolFlags:       # exactly, as for Plugin itself (stage 313)
                raise PluginError(f"plugin {self.id}: flags[{name!r}] is not a ToolFlags")
            if name == "*" and flags != ToolFlags(timeout_s=flags.timeout_s, retries=flags.retries):
                raise PluginError(f"plugin {self.id}: flags['*'] may hold only timeout_s and retries; "
                                  "the others are read as sets of tool names")
        if self.panel is not None:
            validate_panel(self.id, self.panel)
        if self.offer not in OFFERS:
            raise PluginError(f"plugin {self.id}: offer must be one of {sorted(OFFERS)}, "
                              f"not {self.offer!r}")
        if self.right and self.right not in RIGHTS:
            raise PluginError(f"plugin {self.id}: right must be one of {', '.join(RIGHTS)}, not {self.right!r}")
        self.request_fields = frozenset(self.request_fields)
        for name in self.request_fields:
            if not isinstance(name, str) or not _REQUEST_FIELD_RE.match(name):
                raise PluginError(f"plugin {self.id}: request field {name!r} is not an identifier")
        if self.describe is not None and not callable(self.describe):
            raise PluginError(f"plugin {self.id}: describe is not callable")
        if self.request_fields and not (callable(self.read_request) and callable(self.bind_request)):
            raise PluginError(f"plugin {self.id}: request fields need read_request and "
                              "bind_request")
        self.events = frozenset(self.events)
        for event in self.events:
            if not isinstance(event, str) or not _EVENT_RE.match(event):
                raise PluginError(f"plugin {self.id}: event name {event!r} is not a lowercase "
                                  "identifier")
        # pluggy finds an implementation by its marker, so the hooks a manifest supplies are
        # marked here and the ones it does not supply are simply absent from the object.
        for hook in HOOKS:
            fn = getattr(self, hook)
            if fn is None:      # pluggy skips an attribute that is not a routine
                continue
            if not callable(fn):
                raise PluginError(f"plugin {self.id}: {hook} is not callable")
            hookimpl(fn)

    def order_for(self, peer: str) -> int:
        return int(self.order[peer]) if isinstance(self.order, Mapping) else int(self.order)
