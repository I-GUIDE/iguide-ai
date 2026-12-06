"""Tools whose service is not answering are left out of the turn (architecture stage 143;
plugin-system-plan.md, mount point 5).

Before this, the satellite-embedding tools were bound whether or not the rs-embed service
answered. Measured in stage 141 against a service that accepts a connection and never answers: one
turn called it five times, 120 s each, and took 687 s to say it was not answering.

At the start of a turn this plugin asks each service it knows how to check (only rs-embed today)
for its model list, with a short time limit, and leaves out the tools that declare that service
(``ToolFlags.service``) when it does not answer. Its prompt section says so, so the model can tell
the user the service is down instead of looking for a way around it. A tool that works without the
service (``fit_zone_model``, ``align_embedding_colors``) stays.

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
from typing import Any, Dict, Iterable, List, Optional, Tuple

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

SERVICE_NAMES = {"rs_embed": "satellite-embedding service (rs-embed)"}

_LOCK = threading.Lock()
_CACHE: Dict[str, Tuple[float, bool, str]] = {}


def _probe_rs_embed() -> Tuple[bool, str]:
    import requests

    from agent_runtime.rs_embed_tools import RS_EMBED_URL

    timeout = probe_timeout()
    try:
        resp = requests.get(f"{RS_EMBED_URL}/api/models", timeout=timeout)
    except requests.Timeout:
        return False, f"no answer within {timeout:g} s"
    except Exception as exc:  # noqa: BLE001 - refused, unresolvable, reset
        return False, f"could not be reached ({type(exc).__name__})"
    if resp.status_code >= 400:
        return False, f"answered HTTP {resp.status_code}"
    return True, ""


PROBES = {"rs_embed": _probe_rs_embed}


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
    with _LOCK:
        _CACHE[service] = (now + (UP_TTL_S if up else DOWN_TTL_S), up, why)
    if not up:
        logger.warning("%s is not answering (%s); its tools are left out of turns for %d s",
                       SERVICE_NAMES.get(service, service), why, int(DOWN_TTL_S))
    return up, why


def forget() -> None:
    with _LOCK:
        _CACHE.clear()


def restrict(ctx: Any, names: List[str]) -> List[str]:
    from agent_runtime import plugins

    registry = plugins.registry()
    by_service: Dict[str, List[str]] = {}
    for name in names:
        service = getattr(registry.flags(name), "service", "")
        if service:
            by_service.setdefault(service, []).append(name)
    drop: List[str] = []
    down: Dict[str, str] = {}
    for service, tools in by_service.items():
        up, why = status(service)
        if not up:
            drop.extend(tools)
            down[service] = why
    if down:
        ctx.handles["services_down"] = down
    return drop


def prompt_sections(ctx: Any) -> Optional[str]:
    down = ctx.handles.get("services_down") or {}
    if not down:
        return None
    lines = []
    for service, why in down.items():
        lines.append(f"The {SERVICE_NAMES.get(service, service)} did not answer when this turn "
                     f"started ({why}), so its tools are not offered in this turn. Results only "
                     "it produces (its embeddings, its model list, its predictions) cannot be had "
                     "now; a later turn checks the service again.")
    return "\n".join(lines)


PLUGIN = Plugin(
    id="unreachable_services", peers=BOTH, order=98,
    restrict=restrict, prompt_sections=prompt_sections,
    about="leaves a tool out of a turn while the outside service it needs is not answering, and "
          "says so to the model",
)
