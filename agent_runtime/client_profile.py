"""Which client a turn is for: the map UI, or a chat-only client such as the I-GUIDE platform.

The agent grew up beside the map UI. It delivers results as interactive map layers
(``add_map_layer``, ``add_raster_layer``, the ``map_layer`` event), retries a peer that answered a
map request without one, and appends "the layer is already on your interactive map" when an
answer says otherwise. The platform calls the same ``/agent/chat/stream`` server-to-server and
shows only the answer text and the sources: no map, and every ``map_layer`` event dropped. A
platform user was therefore told about layers they could not see, and turns spent steps
producing them.

A chat-only turn keeps everything else (search, analysis, code, files), and turns off what only
a map can use:

* the two map tools are not bound to any peer (``MAP_ONLY_TOOLS``);
* no ``map_layer`` event is emitted;
* the "map requested but not delivered" retry and the "already on your map" correction are
  skipped;
* the answer writer is told the reply is shown without a map, and an answer that still claims a
  map gets a marked correction.

Those five are about the map and read ``has_map()``, which is also false when the deployment left
the map plugin out (stage 138). What is about the platform as a client (which searches run, which
evidence it can draw) reads ``chat_only()``.

A turn is chat-only when any of these holds, checked per request:

* the request sets ``chatOnly: true`` (``chat_only``);
* it presents one of the keys in ``AGENT_CHAT_ONLY_KEYS`` (comma-separated) as its service key;
* it arrives from one of the addresses in ``AGENT_CHAT_ONLY_SOURCES`` (comma-separated). nginx
  sets ``X-Real-IP`` to the caller's address, and the API publishes its port on loopback only,
  so the header is nginx's. This is how the platform's backends become chat-only without a change
  on their side. A spoofed header can only make a turn chat-only, which removes capability and
  grants none.

The value is a ContextVar so every tool and check in the turn reads the same answer without
threading a flag through dozens of signatures. ``graph_runtime`` runs the graph under
``contextvars.copy_context()``, so the worker thread sees it.
"""
from __future__ import annotations

import os
from contextvars import ContextVar, Token
from typing import Iterable, Mapping, Optional

# Tools whose only output is a layer on the map. Everything else a map turn uses (overpass,
# admin_boundary, analysis tools) also writes a downloadable file, so it stays. Declared per tool
# (`map_only`, stage 204) and read as MAP_ONLY_TOOLS (module __getattr__ at the end).

# What a chat-only client (the platform) searches, and nothing else (user, 2026-10-16): the
# platform's frontend renders the agent's evidence as its own knowledge elements, so only sources
# that return them qualify: keyword, semantic and spatial search over the platform's OpenSearch
# index. OpenGeoData stays too; the platform receives it separately as `opengeodata_results`.
CHAT_ONLY_SEARCH_METHODS = ("keyword_search", "semantic_search", "spatial_search",
                            "opengeodata_search")

# Tools a chat-only client does not get. Neo4j graph and agent-KB hits do not fit the frontend's
# element format (Stage 71); web pages and OSM features are not knowledge elements either (they
# showed as "undefined" cards with no thumbnail). The tools are not offered, and the Neo4j and KB
# backends refuse during a chat-only turn too, because deterministic paths (the search sweep, the
# KB join, popularity and by-id lookups) call them without any tool. The web fallback and the
# sweep follow the search methods above.
# Declared per tool (`chat_only_blocked`, stage 204) and read as CHAT_ONLY_BLOCKED_TOOLS.

# The platform's own element types (rag_pipeline/search/neo4j_graph_tools resource labels). A
# chat-only response's evidence keeps only these, so every card the platform draws is one of its
# elements.
PLATFORM_ELEMENT_TYPES = frozenset({"notebook", "dataset", "publication", "oer", "documentation",
                                    "map", "code", "collection"})

_CHAT_ONLY: ContextVar[bool] = ContextVar("agent_chat_only", default=False)


def chat_only() -> bool:
    """True when the current turn is for a client with no map."""
    return bool(_CHAT_ONLY.get())


def has_map() -> bool:
    """True when this turn's client can be shown a layer: the turn is not chat-only, and a loaded
    plugin draws layers (the map plugin declares the ``map_layer`` event, stage 138).

    "Chat-only" is two things, and they come apart here. The platform's restrictions (which
    searches run, which evidence it can draw) belong to that client and stay on ``chat_only()``.
    Having no map is also true of a deployment that left the map plugin out
    (``AGENT_PLUGINS_DISABLED=map``): nothing draws a layer, so the map-only tools are not
    offered, the loop and the answer writer are told there is no map, and an answer that claims
    one is corrected. Everything about the MAP reads this; everything about the platform client
    reads ``chat_only()``.
    """
    if chat_only():
        return False
    from agent_runtime import plugins

    return "map_layer" in plugins.stream_events()


def graph_search_allowed() -> bool:
    """False during a chat-only turn: no Neo4j query runs (see CHAT_ONLY_BLOCKED_TOOLS)."""
    return not chat_only()


def search_agents_allowed() -> bool:
    """False during a chat-only turn: the LLM-written query agents in rag_pipeline/search/agents.py
    (Text2Cypher and the OpenSearch query agent) do not run. The platform gets the plain
    keyword, semantic and spatial searches over its index instead (user, 2026-10-16)."""
    return not chat_only()


def agent_kb_allowed() -> bool:
    """False during a chat-only turn: the agent KB is not searched, read or joined."""
    return not chat_only()


def chat_only_search_methods(methods):
    """The search methods a turn may use: unchanged for the map UI; for a chat-only turn, only
    CHAT_ONLY_SEARCH_METHODS (the requested ones among them, or all four if none remain)."""
    if not chat_only():
        return methods
    kept = [m for m in (methods or []) if m in CHAT_ONLY_SEARCH_METHODS]
    return kept or list(CHAT_ONLY_SEARCH_METHODS)


def _element_type(doc) -> str:
    src = doc.get("document") if isinstance(doc, dict) and isinstance(doc.get("document"), dict) else doc
    if not isinstance(src, dict):
        return ""
    return str(src.get("element_type") or src.get("resource-type") or "").strip().lower()


def platform_elements_only(docs):
    """The documents the platform can draw as its own knowledge elements (PLATFORM_ELEMENT_TYPES)."""
    return [d for d in (docs or []) if _element_type(d) in PLATFORM_ELEMENT_TYPES]


def set_chat_only(on: bool) -> Token:
    """Bind this request's profile. Returns a token for ``reset_chat_only``."""
    return _CHAT_ONLY.set(bool(on))


def reset_chat_only(token: Optional[Token]) -> None:
    if token is not None:
        try:
            _CHAT_ONLY.reset(token)
        except ValueError:  # reset from another context: nothing to undo there
            pass


def _listed(env_name: str) -> frozenset:
    return frozenset(v.strip() for v in (os.getenv(env_name) or "").split(",") if v.strip())


def _truthy(value) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def wants_chat_only(body: Optional[Mapping] = None, *, presented_key: str = "",
                    source_addresses: Iterable[str] = ()) -> bool:
    """Whether a request should run chat-only. See the module docstring for the three rules."""
    body = body or {}
    if _truthy(body.get("chatOnly", body.get("chat_only"))):
        return True
    if presented_key and presented_key in _listed("AGENT_CHAT_ONLY_KEYS"):
        return True
    sources = _listed("AGENT_CHAT_ONLY_SOURCES")
    if sources and any(str(a).strip() in sources for a in source_addresses if a):
        return True
    return False


# What the answer writer is told on a chat-only turn. A capability statement, not a mandate
# (AGENTS.md, "Capability statements, not mandates"); `supervisor.graph._correct_artifact_claims` checks the result.
CHAT_ONLY_NOTE = (
    "This reply is shown in a text-only chat: there is no map beside it, and no layer is drawn "
    "anywhere the user can see. Results reach the user as the answer text, the cited sources and "
    "the downloadable files linked in the answer. Describe a spatial result by what it contains "
    "and link its file; do not say it is on a map or tell the user to pan, zoom or click it."
)

# Appended when a chat-only answer still talks about a map.
CHAT_ONLY_CORRECTION = (
    "There is no map in this view, so nothing above is displayed on one. Any spatial result is "
    "available through the download links in this answer."
)


# --------------------------------------------------------------------------- answer validation
#
# After the work is done, a turn checks its answer in two ways. The model's half is the grounding
# audit (an LLM pass over the answer and the turn's record), the claim check, the number scan,
# which asks a model which tool could produce a figure, and a re-grounding pass that sends the work
# back when a statement is unsupported. On Lumen deepseek that took 63% of the Chicago SKATER step
# (4 min 55 s of 7 min 48 s, 2026-10-15), most of it two audits and a second analysis run for one
# sentence. The rule-based half reads the turn's own record and calls no model: the claims about
# the map and the embedding model, runs that disagree, the reference recomputations and the code
# gate's findings.
#
# The switch turns off the model's half, for a client or a demo that wants the answer sooner. The
# rule-based half always runs (stage 344, the user's decision of 2026-12-22). The turn says what
# was skipped: its verdict carries one finding naming it, so it is never "verified".
#
# Per request, `validation: false` in the body (`validate: false` is accepted too); otherwise
# `AGENT_VALIDATION` (default on; 0/false/off/no turns it off for every turn).

VALIDATION_ENV = "AGENT_VALIDATION"
# A tool a peer may call to audit its own answer; it is not offered when validation is off.
VALIDATION_TOOLS = frozenset({"audit_answer_grounding"})

_VALIDATION: ContextVar[Optional[bool]] = ContextVar("agent_validation", default=None)


def validation_default() -> bool:
    raw = (os.getenv(VALIDATION_ENV) or "").strip().lower()
    return raw not in {"0", "false", "off", "no"}


def validation_enabled() -> bool:
    """Whether a model audits this turn's answer. The request's choice, else ``AGENT_VALIDATION``."""
    value = _VALIDATION.get()
    return validation_default() if value is None else bool(value)


def set_validation(on: Optional[bool]) -> Token:
    """Bind this request's choice (None = the server default). Returns a token for reset."""
    return _VALIDATION.set(None if on is None else bool(on))


def reset_validation(token: Optional[Token]) -> None:
    if token is not None:
        try:
            _VALIDATION.reset(token)
        except ValueError:
            pass


def requested_validation(body: Optional[Mapping] = None) -> Optional[bool]:
    """The request's `validation` / `validate` field as a bool, or None when it sets neither."""
    body = body or {}
    for key in ("validation", "validate"):
        if key in body and body[key] is not None:
            value = body[key]
            if isinstance(value, bool):
                return value
            text = str(value).strip().lower()
            if text in {"0", "false", "off", "no"}:
                return False
            if text in {"1", "true", "on", "yes"}:
                return True
    return None


VALIDATION_OFF_FINDING = ("not audited: answer validation is turned off for this turn, so only the "
                          "rule-based checks compared it with the turn's record")


__all__ = ["has_map", "MAP_ONLY_TOOLS", "CHAT_ONLY_BLOCKED_TOOLS", "CHAT_ONLY_SEARCH_METHODS",
           "PLATFORM_ELEMENT_TYPES", "chat_only_search_methods", "platform_elements_only",
           "graph_search_allowed", "search_agents_allowed",
           "agent_kb_allowed", "chat_only", "set_chat_only", "reset_chat_only", "wants_chat_only",
           "CHAT_ONLY_NOTE", "CHAT_ONLY_CORRECTION", "VALIDATION_ENV", "VALIDATION_TOOLS",
           "validation_enabled", "validation_default", "set_validation", "reset_validation",
           "requested_validation", "VALIDATION_OFF_FINDING"]


_FLAG_SETS = {"MAP_ONLY_TOOLS": "map_only", "CHAT_ONLY_BLOCKED_TOOLS": "chat_only_blocked"}


def __getattr__(name: str):
    """The two sets of names this module kept until stage 204, derived from the flags the loaded
    plugins declare, so a plugin's tool is held back from a chat-only turn by saying so."""
    if name in _FLAG_SETS:
        from agent_runtime import plugins

        return plugins.tools_flagged(_FLAG_SETS[name])
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
