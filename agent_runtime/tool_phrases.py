"""What a tool call is doing, in words, sent with the call (stage 322).

Every ``tool_call`` trace event carries ``phrase``: "Inspecting buildings.geojson", "Editing cell 3
of the notebook a.ipynb", "Searching OpenStreetMap for hotels in Waikiki". The client shows it as
the step's text. Until this stage the page built those words itself, from a table that had to
list every tool (``map-ui-prototype/src/toolPhrases.ts``), and it knew only the file names it had
seen. A plugin added later (the notebook) was missing from it, so its steps read
``Notebook read · "file_0edebcffbb03"`` (stage 321).

So the plugin that binds a tool describes it: ``Plugin.describe(tool, args, name)`` returns the
phrase, or None for a tool it does not know. ``name(file_id)`` gives a file's name as its owner
knows it, through ``get_file_record`` and its owner check, so another user's id reads as the bare
id, exactly as an id never minted does. A tool no plugin describes (an MCP tool, a user's sandboxed
tool, one of the host's own) gets ``generic``: its name in words and its most telling argument.

``phrase_for`` never raises and never takes long: it is called on the path that streams every
tool call, and a step that cannot be described is still a step.

The helpers below are what a describer composes with. Numbers a person reads count from 1, and a
tool's cell indexes count from 0 (stage 210.3); ``cells`` and ``cell`` do that conversion.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Callable, Dict, Iterable, Optional

logger = logging.getLogger(__name__)

Namer = Callable[[Any], str]

FILE_ID = re.compile(r"^file_[0-9a-f]{12}$")

# The argument most likely to say what an undescribed call is about, in order.
TELLING_ARGS = ("query", "feature", "place", "area", "path", "url", "name", "column", "model",
                "symbol", "command", "action")


# ---------------------------------------------------------------------------------- helpers


def text(value: Any, limit: int = 80) -> str:
    """A value as one short line: lists joined, objects as JSON, whitespace folded, clipped."""
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        s = ", ".join(str(v) for v in value)
    elif isinstance(value, dict):
        s = json.dumps(value, ensure_ascii=False, default=str)
    else:
        s = str(value)
    s = " ".join(s.split())
    return s if len(s) <= limit else s[: limit - 1] + "…"


def quote(value: Any, limit: int = 70) -> str:
    s = text(value, limit)
    return f"“{s}”" if s else ""


def join(*parts: Any) -> str:
    return " ".join(str(p) for p in parts if p not in (None, "")).strip()


def listing(value: Any, limit: int = 4) -> str:
    """``a, b, c and 2 more``; a dict item shows its ``name`` or ``place``."""
    items = list(value) if isinstance(value, (list, tuple)) else ([value] if value else [])
    shown = []
    for item in items[:limit]:
        if isinstance(item, dict):
            item = item.get("name") or item.get("place") or item
        shown.append(text(item, 40))
    more = len(items) - limit
    return ", ".join(shown) + (f" and {more} more" if more > 0 else "")


def number(value: Any) -> Optional[float]:
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        n = float(value)
    except (TypeError, ValueError):
        return None
    return n if n == n and n not in (float("inf"), float("-inf")) else None


def cell(index: Any) -> Optional[int]:
    """A tool's cell index (from 0) as a person counts it (from 1), or None."""
    n = number(index)
    return int(n) + 1 if n is not None else None


def cells(value: Any) -> str:
    """A ``cells`` argument ('3', '2-5', '0, 3'; indexes from 0) in words, from 1: "cell 4",
    "cells 3–6", "cells 1, 4". Empty for '' (all cells); anything else is shown as given."""
    s = text(value, 40)
    if not s:
        return ""
    span = re.fullmatch(r"(\d+)\s*[-–]\s*(\d+)", s)
    if span:
        return f"cells {int(span.group(1)) + 1}–{int(span.group(2)) + 1}"
    if re.fullmatch(r"\d+(\s*,\s*\d+)*", s):
        ns = [int(x) + 1 for x in s.split(",")]
        return f"cell {ns[0]}" if len(ns) == 1 else "cells " + ", ".join(str(n) for n in ns)
    return f"cells {s}"


def named(value: Any, name: Namer) -> str:
    """A path argument as a reader knows it: a minted file_id becomes its file's name."""
    s = text(value)
    return name(s) if FILE_ID.match(s) else s


def where(args: Dict[str, Any], name: Namer) -> str:
    """``for <file>``, ``for the given area`` or ``around lat, lon``: the area a call is about."""
    if args.get("file_id"):
        return f"for {name(args['file_id'])}"
    if args.get("bbox"):
        return "for the given area"
    lat, lon = number(args.get("lat")), number(args.get("lon"))
    if lat is not None and lon is not None:
        return f"around {lat:.3f}, {lon:.3f}"
    return ""


def table(phrases: Dict[str, Callable[[Dict[str, Any], Namer], str]]) -> Callable[..., Optional[str]]:
    """A ``describe`` from a table of ``tool -> (args, name) -> phrase``. For a manifest in core
    code; a plugin package writes its ``describe`` as a function of its own (the gate's rule that
    a manifest's hook names a function, stage 319)."""
    def describe(tool: str, args: Dict[str, Any], name: Namer) -> Optional[str]:
        fn = phrases.get(tool)
        return fn(args, name) if fn else None
    describe.tools = frozenset(phrases)   # type: ignore[attr-defined] - read by the drift test
    return describe


# ---------------------------------------------------------------------------------- the funnel


def _file_namer() -> Namer:
    """``name(file_id)``: the file's name when THIS caller may read it, else the id as given.
    Through ``get_file_record`` only, with its owner check (Stage 30): a filename is information
    about a file, and another user's id must read exactly as one never minted. Asked at most once
    per id per call."""
    seen: Dict[str, str] = {}

    def name(value: Any) -> str:
        if isinstance(value, (list, tuple)):
            return listing([name(v) for v in value], 3)
        key = text(value, 60)
        if not key:
            return "a file"
        if key in seen:
            return seen[key]
        found = key
        if FILE_ID.match(key):
            try:
                from agent_runtime.file_store import get_file_record

                record = get_file_record(key) or {}
                found = str(record.get("filename") or "").strip() or key
            except Exception:  # noqa: BLE001 - a lookup must not cost the step its words
                found = key
        seen[key] = found
        return found

    return name


def generic(tool: str, args: Dict[str, Any], name: Namer) -> str:
    """A call no plugin describes: its name in words, and the one argument most likely to say
    what it is about (a file named like any file)."""
    words = re.sub(r"^mcp__\w+?__", "", str(tool or "tool"))
    words = re.sub(r"[_\-]+", " ", words).strip() or "tool"
    lead = words[0].upper() + words[1:]
    key = next((k for k in TELLING_ARGS if args.get(k) not in (None, "")), None)
    file_key = next((k for k in args if k.endswith("file_id") and args.get(k)), None)
    if key:
        value = text(args[key])
        obj = name(value) if FILE_ID.match(value) else quote(args[key])
    elif file_key:
        obj = name(args[file_key])
    else:
        obj = ""
    return join(lead, f"· {obj}" if obj else "")


# The host's own tools: bound by the loop, not by a plugin.
_HOST = table({
    "audit_answer_grounding": lambda a, f: "Checking the answer against the evidence",
    "rerank_evidence": lambda a, f: join("Ranking the evidence for", quote(a.get("query"))),
})


def _clean(phrase: Any) -> str:
    return " ".join(str(phrase).split())[:200] if phrase else ""


def phrase_for(tool: str, args: Any) -> str:
    """The words for one call. Never raises."""
    a = args if isinstance(args, dict) else {}
    if isinstance(args, str):
        try:
            parsed = json.loads(args)
            a = parsed if isinstance(parsed, dict) else {}
        except ValueError:
            a = {}
    name = _file_namer()
    try:
        from agent_runtime.plugins.host import registry

        said = registry().describe_call(str(tool or ""), a, name)
        if said:
            return _clean(said)
    except Exception:  # noqa: BLE001 - the registry's own failure is reported where it is built
        logger.debug("describe_call failed for %s", tool, exc_info=True)
    try:
        said = _HOST(str(tool or ""), a, name)
        if said:
            return _clean(said)
        return _clean(generic(str(tool or ""), a, name))
    except Exception:  # noqa: BLE001
        return _clean(str(tool or "tool"))


def described_tools(describers: Iterable[Callable[..., Any]]) -> frozenset:
    """The tool names a set of ``table`` describers answer for (tests)."""
    out: set = set()
    for d in describers:
        out |= set(getattr(d, "tools", ()) or ())
    return frozenset(out)
