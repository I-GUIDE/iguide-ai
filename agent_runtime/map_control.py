"""The agent's control of the layers on the user's map (plugin-system-plan.md, "Frontend
contributions", level 2; architecture stage 117).

The agent could add or replace a layer (``add_map_layer``, ``add_raster_layer``) and nothing else,
so "hide everything except the flood depth" had no route, and the agent could not even know what
was on screen: the map's state existed only in the browser.

Two parts:

- **The request carries the map's state.** The map UI sends ``mapState``: each layer's id, label,
  kind and visibility, in drawing order, and never its geometry (AGENTS.md: geometry stays out of
  what the model reads). ``requested`` reads it, and ``set_state`` binds it for the turn, as
  ``single_loop`` binds its switch. A layer the turn itself delivers joins it (``note_delivered``),
  so the agent can act on what it just drew.
- **``map_action``,** one tool: ``list``, ``show``, ``hide``, ``show_only``, ``remove``,
  ``rename``, ``opacity``, ``zoom_to``, ``bring_to_front``, ``send_to_back``. Its result carries a
  ``map_action`` object, which the stream sends to the client as a ``map_action`` event beside
  ``map_layer`` (``streaming_trace``). The event is additive: a client that ignores it is
  unchanged, and a chat-only turn never binds the tool (the plugin is flagged map-only).

Layers are named by id or by label. A label matches exactly, ignoring case, or else by a unique
substring. A name that matches nothing, or several layers, is refused with the layers present, so
the next call can be right.
"""
from __future__ import annotations

import json
import re
from contextvars import ContextVar, Token
from typing import Any, Dict, List, Mapping, Optional

MAX_LAYERS = 60
MAX_LABEL = 120
ACTIONS = ("list", "show", "hide", "show_only", "remove", "rename", "opacity", "zoom_to",
           "bring_to_front", "send_to_back", "group", "ungroup", "color")
# A colour by name, for "the schools in red" (stage 219); anything else is #rrggbb. The values are
# Tailwind's 600 shades, legible on the light basemap.
COLORS = {"red": (220, 38, 38), "orange": (234, 88, 12), "yellow": (202, 138, 4), "green": (22, 163, 74),
          "teal": (13, 148, 136), "cyan": (8, 145, 178), "blue": (37, 99, 235), "purple": (147, 51, 234),
          "magenta": (192, 38, 211), "pink": (219, 39, 119), "brown": (146, 64, 14), "gray": (75, 85, 99),
          "grey": (75, 85, 99), "black": (17, 24, 39), "white": (255, 255, 255)}

# None: the client sent no map state (an older client, a chat-only caller, the harness), and the
# tool is not offered. A list, empty or not: a map is on the other end.
_STATE: ContextVar[Optional[List[Dict[str, Any]]]] = ContextVar("agent_map_state", default=None)
# What this turn's map_action calls changed, in words. A 'list' at the end of a turn reads the map
# as it now is; without this, the model read its own changes as the state it found, and answered
# "the map is already in the state you asked for" after hiding and zooming itself (measured live,
# stage 117).
_DONE: ContextVar[Optional[List[str]]] = ContextVar("agent_map_done", default=None)


def _clean_layer(raw: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, Mapping):
        return None
    layer_id = str(raw.get("id") or "").strip()[:200]
    if not layer_id:
        return None
    label = " ".join(str(raw.get("label") or layer_id).split())[:MAX_LABEL]
    kind = str(raw.get("kind") or "").strip()[:20]
    out = {"id": layer_id, "label": label, "kind": kind, "visible": raw.get("visible") is not False}
    group = " ".join(str(raw.get("group") or "").split())[:MAX_LABEL]
    if group:
        out["group"] = group
    return out


def requested(body: Optional[Mapping[str, Any]]) -> Optional[List[Dict[str, Any]]]:
    """The map's layers from a request body, or None when it sent none."""
    if not isinstance(body, Mapping):
        return None
    raw = body.get("mapState", body.get("map_state"))
    if raw is None:
        return None
    layers = raw.get("layers") if isinstance(raw, Mapping) else raw
    if not isinstance(layers, list):
        return []
    out = []
    for item in layers[:MAX_LAYERS]:
        layer = _clean_layer(item)
        if layer and all(layer["id"] != l["id"] for l in out):
            out.append(layer)
    return out


def set_state(layers: Optional[List[Dict[str, Any]]]) -> Token:
    _DONE.set([])
    return _STATE.set(None if layers is None else [dict(l) for l in layers])


def reset_state(token: Optional[Token]) -> None:
    if token is None:
        return
    try:
        _STATE.reset(token)
    except (ValueError, LookupError):
        pass


def state() -> Optional[List[Dict[str, Any]]]:
    return _STATE.get()


def offered() -> bool:
    """Whether this turn has a map to control."""
    return _STATE.get() is not None


def note_delivered(layer: Mapping[str, Any]) -> None:
    """A layer this turn delivered (a ``map_layer`` event) joins the map's state, on top."""
    layers = _STATE.get()
    if layers is None:
        return
    entry = _clean_layer({"id": layer.get("id"), "label": layer.get("label") or layer.get("name"),
                          "kind": layer.get("kind") or "", "visible": True})
    if not entry:
        return
    for i, existing in enumerate(layers):
        if existing["id"] == entry["id"]:
            layers[i] = {**existing, "label": entry["label"] or existing["label"], "visible": True}
            return
    layers.append(entry)


def on_page(rows: List[Dict[str, Any]], per_row: int = MAX_LAYERS) -> List[Dict[str, Any]]:
    """The conversation's ledger rows, each naming only its layers that are on the map now, by the
    names they have there (stage 339).

    A row records what a tool put on the map, and nothing told it when the user or ``map_action``
    removed or renamed a layer. A removed layer was reported as still there, with the advice not to
    add it again. A client that sends no map state gets the rows as they were recorded.
    """
    page = _STATE.get()
    names = {l["id"]: l["label"] + ("" if l["visible"] else " (hidden)") for l in page or []}
    out: List[Dict[str, Any]] = []
    newer: set = set()
    for row in reversed(rows):
        row = dict(row)
        ids = row.pop("map_layer_ids", None)
        # A row recorded before the ids were is known to be off the map only when the map is empty.
        if page is not None and row.get("map_layer") and (ids is not None or not page):
            there = [i for i in ids or () if i in names]
            # Drawing a source again replaces its layer, so the newest row that drew it names it.
            now = [names[i] for i in there if i not in newer]
            row["map_layer"] = now[:per_row] + ([f"+{len(now) - per_row} more"]
                                                if len(now) > per_row else [])
            newer.update(there)
            if not there:
                row["off_the_map"] = True
        out.append(row)
    return out[::-1]


# --- resolving names ------------------------------------------------------------------------

def _listing(layers: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    # Top of the map first, as a person reads a layer list.
    return [{"id": l["id"], "label": l["label"], "kind": l["kind"], "visible": l["visible"],
             **({"group": l["group"]} if l.get("group") else {})}
            for l in reversed(layers)]


def _group_members(ref: str, layers: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The layers in the group named ``ref`` (any case), or none. Asked only when no layer's own
    id or name matches, so a layer is never shadowed by a group of the same name."""
    low = str(ref or "").strip().lower()
    return [l for l in layers if low and str(l.get("group") or "").lower() == low]


def _color(text: Any) -> Optional[List[int]]:
    raw = str(text or "").strip().lower()
    if raw in COLORS:
        return [*COLORS[raw], 255]
    m = re.fullmatch(r"#?([0-9a-f]{6})", raw)
    if m:
        h = m.group(1)
        return [int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), 255]
    return None


class _Unresolved(ValueError):
    pass


def _resolve(ref: str, layers: List[Dict[str, Any]]) -> Dict[str, Any]:
    text = str(ref or "").strip()
    if not text:
        raise _Unresolved("a layer name is empty")
    for layer in layers:
        if layer["id"] == text:
            return layer
    low = text.lower()
    exact = [l for l in layers if l["label"].lower() == low]
    if len(exact) == 1:
        return exact[0]
    partial = exact or [l for l in layers if low in l["label"].lower()]
    if len(partial) == 1:
        return partial[0]
    if not partial:
        raise _Unresolved(f"no layer on the map is named {text!r}")
    raise _Unresolved(f"{text!r} matches {len(partial)} layers: "
                      + "; ".join(f"{l['label']} (id {l['id']})" for l in partial[:8]))


# --- the tool -------------------------------------------------------------------------------

DESCRIPTION = (
    "Change what the user's map shows, for layers already on it: action='list' returns them "
    "(top first) with their ids, labels and visibility; 'show', 'hide', 'remove', 'zoom_to', "
    "'bring_to_front' and 'send_to_back' take `layers` (ids or labels); 'show_only' shows the "
    "named layers and hides every other; 'rename' takes one layer and `label`; 'opacity' takes "
    "`layers` and `value` from 0 to 1; 'group' puts `layers` in a group named `label`, and a "
    "group's name then stands for its layers in any action; 'ungroup' takes them out; 'color' "
    "gives vector `layers` one colour, `color` a name (red, blue, ...) or #rrggbb. Use it when "
    "the user asks to show, hide, remove, reorder, rename, group, recolour or focus layers. It "
    "draws nothing new: add_map_layer and add_raster_layer "
    "put a result on the map. Removing a layer takes it off the map only; its file stays "
    "downloadable.")


def apply(action: str, layers: Optional[List[str]] = None, value: Optional[float] = None,
          label: Optional[str] = None, color: Optional[str] = None) -> Dict[str, Any]:
    """Validate one action against the map's state, update the state, and return the result."""
    current = _STATE.get()
    if current is None:
        return {"ok": False, "error": "this conversation has no map attached"}
    action = str(action or "").strip().lower()
    if action not in ACTIONS:
        return {"ok": False, "error": f"unknown action {action!r}", "actions": list(ACTIONS)}
    if action == "list":
        out: Dict[str, Any] = {"ok": True, "layers": _listing(current),
                               "note": "Top of the map first." if current else "The map has no layers."}
        done = _DONE.get() or []
        if done:
            out["changed_by_you_this_turn"] = list(done)
            out["note"] += (" This is the map after your changes above; it was not in this state "
                            "when the turn began.")
        return out
    if not current:
        return {"ok": False, "error": "the map has no layers to change"}
    refs = [str(r) for r in (layers or []) if str(r or "").strip()]
    if not refs:
        return {"ok": False, "error": f"'{action}' needs `layers`: ids or labels",
                "layers_on_map": _listing(current)}
    try:
        targets = []
        for ref in refs:
            try:
                found = [_resolve(ref, current)]
            except _Unresolved:
                found = _group_members(ref, current)
                if not found:
                    raise
            for layer in found:
                if layer not in targets:
                    targets.append(layer)
    except _Unresolved as exc:
        return {"ok": False, "error": str(exc), "layers_on_map": _listing(current)}

    ids = [t["id"] for t in targets]
    event: Dict[str, Any] = {"action": action, "ids": ids}
    if action == "show":
        for t in targets:
            t["visible"] = True
    elif action == "hide":
        for t in targets:
            t["visible"] = False
    elif action == "show_only":
        for l in current:
            l["visible"] = l["id"] in ids
    elif action == "remove":
        current[:] = [l for l in current if l["id"] not in ids]
    elif action == "rename":
        new = " ".join(str(label or "").split())[:MAX_LABEL]
        if len(targets) != 1 or not new:
            return {"ok": False, "error": "'rename' takes exactly one layer and a non-empty `label`"}
        targets[0]["label"] = new
        event["label"] = new
    elif action == "opacity":
        try:
            v = float(value)
        except (TypeError, ValueError):
            return {"ok": False, "error": "'opacity' needs `value` between 0 and 1"}
        if not 0 <= v <= 1:
            return {"ok": False, "error": "'opacity' needs `value` between 0 and 1", "value": v}
        event["value"] = round(v, 3)
    elif action == "group":
        name = " ".join(str(label or "").split())[:MAX_LABEL]
        if not name:
            return {"ok": False, "error": "'group' needs `label`, the group's name, and `layers`"}
        for t in targets:
            t["group"] = name
        event["label"] = name
    elif action == "ungroup":
        for t in targets:
            t.pop("group", None)
    elif action == "color":
        rgba = _color(color if color is not None else label)
        if rgba is None:
            return {"ok": False, "error": "'color' needs `color`: a name or #rrggbb",
                    "colors": sorted(COLORS)}
        rasters = [t["label"] for t in targets if t.get("kind") == "raster"]
        if rasters:
            return {"ok": False, "error": "an image layer keeps its own colours: " + ", ".join(rasters)
                    + ". Its opacity can change ('opacity')."}
        event["color"] = rgba
    elif action in ("bring_to_front", "send_to_back"):
        moved = [l for l in current if l["id"] in ids]
        rest = [l for l in current if l["id"] not in ids]
        current[:] = rest + moved if action == "bring_to_front" else moved + rest
    labels = [t["label"] for t in targets]
    done = _DONE.get()
    if done is None:
        done = []
        _DONE.set(done)
    done.append(f"{action} {', '.join(labels)}" + (f" -> {event['label']}" if "label" in event else "")
                + (f" ({event['value']})" if "value" in event else "")
                + (f" ({color})" if "color" in event else ""))
    return {"ok": True, "map_action": event, "applied_to": labels,
            "layers_now": _listing(current)}


def make_map_control_tools() -> List[Any]:
    from langchain_core.tools import StructuredTool

    from agent_runtime.tool_args import accept_null_defaults

    def map_action(action: str, layers: Optional[List[str]] = None,
                   value: Optional[float] = None, label: Optional[str] = None,
                   color: Optional[str] = None) -> str:
        return json.dumps(apply(action, layers, value, label, color), ensure_ascii=True)

    return [StructuredTool.from_function(func=accept_null_defaults(map_action), name="map_action",
                                         description=DESCRIPTION)]


def event_from_output(output: Any) -> Optional[Dict[str, Any]]:
    """The ``map_action`` object in a tool's result, for the stream to send as an event."""
    content = getattr(output, "content", output)
    if isinstance(content, (bytes, bytearray)):
        content = content.decode("utf-8", "replace")
    if isinstance(content, str):
        text = content.strip()
        if '"map_action"' not in text:
            return None
        try:
            content = json.loads(text)
        except ValueError:
            match = re.search(r"\{.*\}", text, re.S)
            if not match:
                return None
            try:
                content = json.loads(match.group(0))
            except ValueError:
                return None
    if not isinstance(content, Mapping) or not content.get("ok"):
        return None
    event = content.get("map_action")
    return dict(event) if isinstance(event, Mapping) and event.get("action") in ACTIONS else None


__all__ = ["ACTIONS", "apply", "event_from_output", "make_map_control_tools", "note_delivered",
           "offered", "on_page", "requested", "reset_state", "set_state", "state"]
