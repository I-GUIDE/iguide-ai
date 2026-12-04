"""The map, as a plugin: what the host does with a tool's result when the client has a map
(plugin-system-plan.md, "A small core, and everything else a plugin", step 4; architecture
stage 138).

A tool result that carries a layer (``map_layer`` / ``map_layers``, or a geometry the delivery
boundary can build one from) is drawn on the client's map, and a ``map_action`` result changes
layers already there. Both used to be a block in the trace callback
(``streaming_trace.on_tool_end``), which named the map in the code every tool result passes. Here
it is this plugin's ``after_tool``, and the two stream events it sends are declared in its
manifest, so the server forwards them because a loaded plugin declares them and not by name.

With this plugin left out (``AGENT_PLUGINS_DISABLED=map``) no layer is sent and no ``map_action``
is applied, whatever the tools return. The map's tools are still their own plugins
(``map_delivery``, ``map_control``).

In the single loop it also checks that an answer claiming a layer on the map had one delivered
(its ``turn_end_check``, stage 149). The frozen peers keep their own copy, in the code loop. Stage
149 also moved the map's paragraph of the loop's prompt here, as a prompt section; measured, that
cost 27% more model calls on map turns, and it went back to the core's prompt.

It binds no tool, so there is nothing for a user to switch off.
"""
from __future__ import annotations

from typing import Any, Mapping

from agent_runtime.plugins.manifest import BOTH, Plugin

#: The stream events this plugin sends. Additive: a client that ignores them is unaffected.
MAP_LAYER, MAP_ACTION = "map_layer", "map_action"


def map_claim_check(turn: Mapping[str, Any], ctx: Any) -> Any:
    """An answer that says a layer is on the map when no layer was delivered this turn gets one
    observation back (the check the code loop ran in the single loop until stage 149, with its
    conditions): the turn has a map, the loop could deliver a layer, none was on screen from an
    earlier turn, and the run did not stop to ask for another capability."""
    from agent_runtime.client_profile import has_map
    from agent_runtime.supervisor import graph as g

    if not getattr(ctx, "handles", {}).get("single_loop") or not has_map():
        return None
    if turn.get("blocked") or turn.get("map_on_screen"):
        return None
    if not set(turn.get("tools_bound") or ()) & set(g._MAP_DELIVERY_TOOLS):
        return None
    if not g._affirms_map(str(turn.get("answer") or "")):
        return None
    if g._map_delivered_this_turn(turn):
        return None
    return g._MAP_NOT_DELIVERED_OBSERVATION


def display_slot(name: str, ctx: Any) -> Any:
    """The persona's display paragraph on a turn with a map: what a GeoJSON layer and a PNG each
    are to the user (stage 205). With no map the slot keeps its default, the text-only paragraph.
    The paragraph stays where it was in the persona: stage 149 moved it into this plugin's
    section, at the prompt's end, and that cost 27% more model calls on map turns (219 to 278)."""
    from agent_runtime.client_profile import has_map

    if name not in ("display", "display_tail") or not has_map():
        return None
    from agent_runtime.supervisor.prompts import PERSONA_SLOTS

    return PERSONA_SLOTS[name]


def read_request(body: Mapping[str, Any]) -> Mapping[str, Any]:
    """The map's state from a request body, cleaned (ids, labels, kinds, visibility; never
    geometry), as the field to forward. Nothing when the client sent no map state."""
    from agent_runtime import map_control

    layers = map_control.requested(body)
    return {} if layers is None else {"mapState": {"layers": layers}}


def bind_request(fields: Mapping[str, Any]) -> Any:
    """Bind the map's state for the turn, so ``map_action`` is offered and knows the layers."""
    from agent_runtime import map_control

    token = map_control.set_state(map_control.requested(fields))
    return lambda: map_control.reset_state(token)


def upload_fields(record: Mapping[str, Any]) -> Mapping[str, Any]:
    """The id the agent's layer of an uploaded file will carry (one layer per source file,
    ``map_layers.file_layer_id``). The map UI draws its own preview of an upload under it, so an
    agent layer of the same upload replaces the preview in place instead of drawing it twice.
    The upload route stamped it itself until stage 157."""
    from agent_runtime.map_layers import file_layer_id

    file_id = record.get("file_id")
    return {"layer_id": file_layer_id(file_id)} if file_id else {}


def deliver(call: Mapping[str, Any], result: Mapping[str, Any], ctx: Any) -> None:
    """Send the layers a tool result delivers, and the change a ``map_action`` result asks for.

    The result's text is whole here. The trace's own copy of it is cut for display and is not
    reliably parseable, which is why this never read that one.
    """
    from agent_runtime import map_control
    from agent_runtime.client_profile import chat_only
    from agent_runtime.map_layers import build_map_layers
    from agent_runtime.streaming_trace import emit_trace_event

    # A chat-only client draws nothing, so nothing is sent to it (client_profile).
    if chat_only():
        return
    content = result.get("content")
    tool = str(call.get("name") or "")
    for layer in build_map_layers(tool, content):
        # Which tool made it, for a user's layer rules to match on (stage 220). Additive.
        if tool and not layer.get("tool"):
            layer = {**layer, "tool": tool}
        # The layer joins what the agent is told is on the map, so a `map_action` later in this
        # turn can name it.
        map_control.note_delivered(layer)
        emit_trace_event(MAP_LAYER, layer)
    action = map_control.event_from_output(content)
    if action:
        emit_trace_event(MAP_ACTION, action)


PLUGIN = Plugin(
    id="map", peers=BOTH, order=96,
    after_tool=deliver,
    turn_end_check=map_claim_check,
    prompt_slot=display_slot,
    events=frozenset({MAP_LAYER, MAP_ACTION}),
    # The map UI sends the layers on screen; the server and the front name no field (stage 151).
    request_fields=frozenset({"mapState", "map_state"}),
    read_request=read_request, bind_request=bind_request,
    upload_fields=upload_fields,
    about="draws the layers tools produce on the user's map, and applies changes to layers "
          "already there",
    enabled_by="a client with a map (not a chat-only turn)",
)
