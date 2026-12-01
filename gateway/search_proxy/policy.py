"""What the agent may ask the search cluster for, through the search proxy (gateway G3d).

Read-only, and only the knowledge base. The agent's searches need exactly these requests
(``rag_pipeline/search/*.py``):

- ``GET|POST /<indices>/_search`` (keyword, semantic, spatial and agent-KB search, scroll included)
- ``GET /<index>/_doc/<id>`` (one KB block)
- ``HEAD /<index>`` and ``GET /<index>/_mapping`` (does the index exist, what are its fields)
- ``GET|POST|DELETE /_search/scroll`` (the next page of a search this proxy let through)
- ``GET|HEAD /`` (the client's ping)

Everything else is refused: any write, any cluster or index administration, and a search that
names no index (``/_search``, ``/_msearch``, ``/_mget``), because its body could name any.

**Indices.** Every index in the path must match ``AGENT_SEARCH_PROXY_INDICES`` (comma separated,
``*`` allowed at the end of a name). Unset, that is the platform's knowledge-base index
(``OPENSEARCH_INDEX``, read for the search tier) and the agent's own ``iguide_agent_*`` indices.
The conversation store's indices are refused whatever that list says: conversations are the
gateway front's to read, after its ownership check, never the agent's.
"""
from __future__ import annotations

import os
import re
from typing import List, Optional

INDICES_ENV = "AGENT_SEARCH_PROXY_INDICES"
_NAME = re.compile(r"[a-z0-9][a-z0-9._-]{0,254}")


def _conversation_indices() -> List[str]:
    return [os.getenv("OPENSEARCH_MEMORY_INDEX", "chat_memory"),
            os.getenv("OPENSEARCH_TRACE_INDEX", "chat_traces")]


def allowed_patterns() -> List[str]:
    raw = (os.getenv(INDICES_ENV) or "").strip()
    if raw:
        return [p.strip() for p in raw.split(",") if p.strip()]
    out = ["iguide_agent_*"]
    try:
        from rag_pipeline.search.utils import getenv

        kb = getenv("OPENSEARCH_INDEX", required=False, default="")
    except Exception:  # noqa: BLE001
        kb = os.getenv("OPENSEARCH_INDEX") or ""
    if kb:
        out.append(kb)
    return out


def _matches(name: str, pattern: str) -> bool:
    if pattern.endswith("*"):
        return bool(pattern[:-1]) and name.startswith(pattern[:-1])
    return name == pattern


def index_refusal(target: str) -> Optional[str]:
    """Why this ``index`` path segment is refused, or None. Every name in it must be a plain,
    listed index: a wildcard or ``_all`` in the REQUEST could reach an index that is not."""
    names = [n for n in target.split(",")]
    if not names or any(not n for n in names):
        return "the path names no index"
    patterns = allowed_patterns()
    for name in names:
        if not _NAME.fullmatch(name):
            return f"'{name}' is not a plain index name (no wildcards, no _all)"
        if any(name == c or name.startswith(c + "-") for c in _conversation_indices() if c):
            return f"'{name}' is the conversation store, which the agent does not read"
        if not any(_matches(name, p) for p in patterns):
            return f"'{name}' is not a knowledge-base index this proxy serves"
    return None


def refusal(method: str, path: str) -> Optional[str]:
    """Why the request is refused, or None when it may pass."""
    method = method.upper()
    parts = [p for p in path.split("/") if p]
    if not parts:
        return None if method in ("GET", "HEAD") else "only a read of / is allowed"
    if parts[0].startswith("_"):
        if parts[:2] == ["_search", "scroll"] and len(parts) <= 3 \
                and method in ("GET", "POST", "DELETE"):
            return None
        return (f"/{'/'.join(parts[:2])} is not served: a request must name its index, and "
                "cluster APIs are not the agent's")
    why = index_refusal(parts[0])
    if why:
        return why
    rest = parts[1:]
    if not rest:
        return None if method == "HEAD" else "only HEAD (does it exist) is allowed on an index"
    if rest == ["_search"] and method in ("GET", "POST"):
        return None
    if rest == ["_mapping"] and method == "GET":
        return None
    if len(rest) == 2 and rest[0] == "_doc" and method in ("GET", "HEAD"):
        return None
    return f"{method} /{parts[0]}/{'/'.join(rest)} is not a read this proxy serves"


def body_refusal(body: bytes) -> Optional[str]:
    """Why a search body is refused, or None. A query can read ANOTHER index from inside its
    body (a terms lookup, an indexed shape, a more-like-this document), which the path check does
    not see. So every ``index`` / ``_index`` named anywhere in the body must be allowed too."""
    if not body or not body.strip():
        return None
    import json

    try:
        data = json.loads(body)
    except ValueError:
        return "the body is not JSON"
    stack = [data]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            for key, value in node.items():
                if key in ("index", "_index") and isinstance(value, str):
                    why = index_refusal(value)
                    if why:
                        return f"the body reads another index: {why}"
                stack.append(value)
        elif isinstance(node, list):
            stack.extend(node)
    return None


__all__ = ["body_refusal", "INDICES_ENV", "allowed_patterns", "index_refusal", "refusal"]
