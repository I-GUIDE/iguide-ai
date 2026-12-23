"""Tools whose service is not answering are left out of the turn (architecture stage 143;
plugin-system-plan.md, mount point 5).

Before this, the satellite-embedding tools were bound whether or not the rs-embed service
answered. Measured in stage 141 against a service that accepts a connection and never answers: one
turn called it five times, 120 s each, and took 687 s to say it was not answering.

At the start of a turn this plugin asks each service that the turn's tools declare
(``ToolFlags.service``) for something small, all of them at the same time and with a short time limit.
It leaves out the tools of one that does not answer. Its prompt section says so, so the model can tell
the user the service is down instead of looking for a way around it. A tool that works without the
service (``fit_zone_model``, ``align_embedding_colors``) stays, and so does one that asks another
service when the first does not answer (``overpass_search`` has six, ``web_search`` several).

Since stage 403 that is not only the embedding service. The knowledge base's search server, the
embedding server, the graph, the Census service and the elevation service are asked as well.

The answer is kept for a while, so a healthy service costs one request every few minutes and a dead
one a short wait once a minute. Once a turn, never per step: the list a turn starts with is the
list it keeps, and the provider's prompt cache with it.

It binds no tool, so there is nothing for a user to switch off.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Dict, List, Optional, Tuple

from agent_runtime.plugins.manifest import BOTH, Plugin

logger = logging.getLogger(__name__)

#: Seconds the probe waits unless AGENT_SERVICE_PROBE_TIMEOUT_S says otherwise. The model list
#: answers in well under a second when the service is up. Read at each probe, never at import
#: (stage 312: the gate refuses a package that reads the environment while it is imported).
PROBE_TIMEOUT_S = 3.0


def probe_timeout() -> float:
    try:
        return float(os.getenv("AGENT_SERVICE_PROBE_TIMEOUT_S", "") or PROBE_TIMEOUT_S)
    except ValueError:
        return PROBE_TIMEOUT_S
#: How long an answer is kept: an up service is asked again after five minutes, a down one after
#: one, so a recovered service is back within a minute.
UP_TTL_S, DOWN_TTL_S = 300.0, 60.0
#: Services of other people that anyone may use. They are asked more rarely, and one that is only slow
#: has to be slow twice: the tool itself waits longer than the probe does.
PUBLIC, PUBLIC_UP_TTL_S = frozenset({"census", "elevation"}), 1800.0

SERVICE_NAMES = {
    "rs_embed": "satellite-embedding service (rs-embed)",
    "search": "knowledge base's search server",
    "embedding": "embedding server (for search by meaning)",
    "graph": "knowledge graph",
    "census": "Census boundary service (TIGERweb)",
    "elevation": "USGS elevation service (3DEP)",
}
NOT_SET_UP = "is not set up in this deployment"
SLOW = "no answer within"

_LOCK = threading.Lock()
_CACHE: Dict[str, Tuple[float, bool, str]] = {}


def _asked(url: str, *, too_bad: int = 400) -> Tuple[bool, str]:
    import requests

    timeout = probe_timeout()
    try:
        resp = requests.get(url, timeout=timeout)
    except requests.Timeout:
        return False, f"{SLOW} {timeout:g} s"
    except Exception as exc:  # noqa: BLE001 - refused, unresolvable, reset
        return False, f"could not be reached ({type(exc).__name__})"
    if resp.status_code >= too_bad:
        return False, f"answered HTTP {resp.status_code}"
    return True, ""


def _probe_rs_embed() -> Tuple[bool, str]:
    from agent_runtime.rs_embed_tools import RS_EMBED_URL

    return _asked(f"{RS_EMBED_URL}/api/models")


def _probe_embedding() -> Tuple[bool, str]:
    url = (os.getenv("FLASK_EMBEDDING_URL") or "").rstrip("/")
    # Any answer but a failure of its own will do: only our own server is known to have /health.
    return _asked(f"{url}/health", too_bad=500) if url else (False, NOT_SET_UP)


def _probe_census() -> Tuple[bool, str]:
    from agent_runtime.admin_boundary_tools import TIGERWEB_URL

    return _asked(f"{TIGERWEB_URL}?f=json")


def _probe_elevation() -> Tuple[bool, str]:
    from agent_runtime.terrain_tools import _3DEP_URL

    return _asked(_3DEP_URL.rsplit("/", 1)[0] + "?f=json")


def _probe_search() -> Tuple[bool, str]:
    """Is the index there? Asked as the searches ask, so a wrong password counts as well."""
    from opensearchpy import OpenSearch

    from rag_pipeline.search.utils import getenv

    node, index = (getenv(name, required=False, default="") for name in ("OPENSEARCH_NODE", "OPENSEARCH_INDEX"))
    if not node or not index:
        return False, NOT_SET_UP
    user, password = (getenv(f"OPENSEARCH_{name}", required=False, default="") for name in ("USERNAME", "PASSWORD"))
    client = OpenSearch(hosts=[node], http_auth=(user, password) if user or password else None,
                        use_ssl=node.lower().startswith("https"), verify_certs=False, ssl_assert_hostname=False,
                        ssl_show_warn=False, timeout=probe_timeout(), max_retries=0)
    try:
        return (True, "") if client.indices.exists(index=index) else (False, "does not have the index")
    except Exception as exc:  # noqa: BLE001
        return False, _why(exc)
    finally:
        client.close()


def _probe_graph() -> Tuple[bool, str]:
    from neo4j import GraphDatabase

    from rag_pipeline.search.neo4j import neo4j_enabled
    from rag_pipeline.search.utils import getenv

    def one(*names: str) -> str:
        return next(filter(None, (getenv(n, required=False, default="") for n in names)), "")

    uri, user = one("NEO4J_CONNECTION_STRING", "NEO4J_URI"), one("NEO4J_USER", "NEO4J_USERNAME")
    if not neo4j_enabled() or not uri:
        return False, NOT_SET_UP
    limit = probe_timeout()
    try:
        with GraphDatabase.driver(uri, auth=(user, one("NEO4J_PASSWORD")), connection_timeout=limit,
                                  connection_acquisition_timeout=limit) as driver:
            driver.verify_connectivity()
        return True, ""
    except Exception as exc:  # noqa: BLE001
        return False, _why(exc)


def _why(exc: BaseException) -> str:
    """The kind of a failure. Its text may hold an address or a user's name."""
    kind = type(exc).__name__
    return f"{SLOW} {probe_timeout():g} s" if "Timeout" in kind else f"could not be reached ({kind})"


PROBES: Dict[str, Callable[[], Tuple[bool, str]]] = {
    "rs_embed": _probe_rs_embed, "search": _probe_search, "embedding": _probe_embedding,
    "graph": _probe_graph, "census": _probe_census, "elevation": _probe_elevation}


def status(service: str, *, now: Optional[float] = None) -> Tuple[bool, str]:
    """``(up, why not)`` for a service, from the cache while it is fresh. A service with no probe
    counts as up: this plugin removes only what it has seen fail."""
    probe = PROBES.get(service)
    if probe is None:
        return True, ""
    now = time.monotonic() if now is None else now
    with _LOCK:
        hit = _CACHE.get(service)
    if hit and now < hit[0]:
        return hit[1], hit[2]
    up, why = probe()
    kept = DOWN_TTL_S if not up else PUBLIC_UP_TTL_S if service in PUBLIC else UP_TTL_S
    if not up and service in PUBLIC and why.startswith(SLOW) and not (hit and hit[2]):
        up = True          # slow for the first time: asked again in a minute, and the tools stay until then
    with _LOCK:
        _CACHE[service] = (now + kept, up, why)
    if not up:
        logger.warning("%s: %s; its tools are left out of turns for %d s",
                       SERVICE_NAMES.get(service, service), why, int(DOWN_TTL_S))
    return up, why


def forget() -> None:
    with _LOCK:
        _CACHE.clear()


def restrict(ctx: Any, names: List[str]) -> List[str]:
    from agent_runtime import plugins

    registry = plugins.registry()
    needs = {name: registry.flags(name).service.split() for name in names}
    asked = sorted({service for services in needs.values() for service in services})
    if not asked:
        return []
    with ThreadPoolExecutor(len(asked)) as at_once:
        found = dict(zip(asked, at_once.map(status, asked)))
    down = {service: why for service, (up, why) in found.items() if not up}
    if down:
        ctx.handles["services_down"] = down
    return [name for name, services in needs.items() if any(s in down for s in services)]


def prompt_sections(ctx: Any) -> Optional[str]:
    down = ctx.handles.get("services_down") or {}
    if not down:
        return None
    named = {service: SERVICE_NAMES.get(service, service) for service in down}
    lines = [f"The {named[s]} {why}, so the tools that need it are not offered."
             for s, why in down.items() if why == NOT_SET_UP]
    silent = [f"the {named[s]} ({why})" for s, why in down.items() if why != NOT_SET_UP]
    if silent:
        lines.append(f"Did not answer when this turn started: {'; '.join(silent)}. The tools that need "
                     f"{'it' if len(silent) == 1 else 'them'} are not offered in this turn. What only such a "
                     "service can give cannot be had now, and that says nothing about what there is; a later "
                     "turn asks again.")
    return "\n".join(lines)


PLUGIN = Plugin(
    id="unreachable_services", peers=BOTH, order=98,
    restrict=restrict, prompt_sections=prompt_sections,
    about="leaves a tool out of a turn while the outside service it needs is not answering, and "
          "says so to the model",
)
