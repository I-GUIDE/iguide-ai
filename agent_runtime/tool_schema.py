"""Tool parameter schemas as the model is shown them, trimmed to what a call needs.

LangChain renders a tool's Pydantic schema in full: ``Optional[X]`` as
``anyOf: [X, {type: null}]``, a ``title`` and a ``default`` on every property, ``$ref`` to shared
definitions. None of that changes what a model may send. Measured on the 75-tool analyze set
(stage 101): 19,215 characters of parameter schema trimmed, against 34,814 in full, about 4,000
tokens on every model call.

The subset kept (type, properties, required, items, enum, const, additionalProperties, and the
descriptions) is the one DeepSeek Harness validates, which is where this translation was first
written (``dsh_proof/tool_server.py``, stage 99). A call is still validated by the tool's own
Pydantic schema when it runs, and ``accept_null_defaults`` turns an explicit null back into the
default, so trimming changes what the model reads and nothing about what a tool accepts.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

_ANNOTATION_KEYS = {"description", "title", "examples"}


def trimmed_schema(node: Any, defs: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Rewrite a Pydantic JSON Schema into the trimmed subset (the one dsh accepts).

    ``Optional[X]`` arrives as ``anyOf: [X, {type: null}]``; it becomes ``X``, and the key stays
    out of ``required`` — which is what makes it optional to dsh, and ``accept_null_defaults``
    already turns an explicit null back into the default if a model sends one anyway. ``$ref``
    is inlined. ``default`` is dropped rather than translated, because a null default under a
    single non-null type is itself an invalid schema there.
    """
    if not isinstance(node, dict):
        return {}
    defs = defs if defs is not None else dict(node.get("$defs") or node.get("definitions") or {})
    if "$ref" in node:
        target = defs.get(str(node["$ref"]).rsplit("/", 1)[-1], {})
        merged = {**target, **{k: v for k, v in node.items() if k != "$ref"}}
        return trimmed_schema(merged, defs)
    for union in ("anyOf", "oneOf"):
        if union in node:
            options = [o for o in node[union] if not (isinstance(o, dict) and o.get("type") == "null")]
            base = {k: v for k, v in node.items() if k != union}
            if len(options) == 1:
                return trimmed_schema({**options[0], **base}, defs)
            # A genuine multi-type union (rare in our tools): keep the first concrete option.
            # dsh's oneOf requires EXACTLY one match, which "a string or a number" does not
            # satisfy reliably, so a lossless translation is not available.
            if options:
                return trimmed_schema({**options[0], **base}, defs)
    out: Dict[str, Any] = {}
    typ = node.get("type")
    if isinstance(typ, list):
        typ = next((t for t in typ if t != "null"), None)
    if typ:
        out["type"] = typ
    for key in _ANNOTATION_KEYS:
        if key in node and key != "title":
            out[key] = node[key]
    if "enum" in node:
        out["enum"] = [v for v in node["enum"] if v is not None]
    if "const" in node:
        out["const"] = node["const"]
    if "properties" in node:
        out["properties"] = {k: trimmed_schema(v, defs) for k, v in node["properties"].items()}
        req = [k for k in node.get("required") or [] if k in out["properties"]]
        if req:
            out["required"] = req
    if "items" in node:
        out["items"] = trimmed_schema(node["items"], defs)
    if "additionalProperties" in node and isinstance(node["additionalProperties"], bool):
        out["additionalProperties"] = node["additionalProperties"]
    return out


def trimmed_tool_payload(tools: List[Any]) -> List[Dict[str, Any]]:
    """OpenAI tool definitions for *tools*, with trimmed parameter schemas.

    Same names and descriptions as ``bind_tools`` would send; only the parameter schemas differ.
    """
    out = []
    for tool in tools:
        params = trimmed_schema(tool.args_schema.model_json_schema())
        params.pop("description", None)
        params["type"] = "object"
        out.append({"type": "function",
                    "function": {"name": tool.name, "description": tool.description or tool.name,
                                 "parameters": params}})
    return out
