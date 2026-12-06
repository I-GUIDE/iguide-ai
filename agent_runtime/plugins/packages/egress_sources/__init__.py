"""The answer names where networked code got its data (architecture stage 253;
plugin-system-plan.md, "Network access for code": "every URL a run fetched appears in the turn's
record, and the Sources line names it").

Stage 49 measured that code with network named the data it fetched in its Sources line 0 of 6
times, against 5 of 6 for the tool bridge, whose result carries the URL. With the egress proxy
(Stage G2) each run's result already carries the record: `execute_code` appends the proxy's log
for that run to its stderr, as ``[egress] reached through the proxy: <hosts>``. That line is in
the tool's result, so it is in the turn's log and the conversation's record. What was missing is
the answer using it.

This plugin reads those lines from the turn's results when the answer is written. When a run
reached a host that is not a package registry and the answer names none of the hosts it reached,
it hands back one observation listing them. It binds no tool and changes no result. Single loop
only: the peers are frozen, and their answer writer is a separate step.

A host counts as named when the answer holds it, or its last two labels ("arcgis.com" for
"services.arcgis.com"), since a source is usually cited by the site and not the API's host.
HTTPS hides the path from the proxy (no decryption, plan step 4), so the record is the host, not
the URL.

Off unless ``AGENT_EGRESS_SOURCES=1`` (stage 307, the user's decision of 2026-12-06). Since stage
304 the generated Sources line names what the code fetched, from the same note and with no model
call; on the server it named the service used in 4 of 4 fetching turns (stage 306). This check
only adds the hosts to the answer's body, at a model call per fetching turn, and its retry cost
three answers in five fires when it was measured (stage 303).
"""
from __future__ import annotations

import json
import os
from typing import Any, Iterable, List, Mapping, Optional

from agent_runtime.plugins.manifest import BOTH, Plugin

#: Off by default (stage 307): the Sources line names the fetched hosts without it.
FLAG = "AGENT_EGRESS_SOURCES"

#: One reading of the proxy's line, shared with the Sources line (stage 304).
from agent_runtime.source_catalog import (EGRESS_REACHED_RE as REACHED_RE,  # noqa: F401
                                          EGRESS_RUN_TOOLS as RUN_TOOLS, PACKAGE_HOSTS,
                                          egress_hosts)

#: Stage 303: the first wording ("name where it came from in its sources") read as a user's
#: complaint. On the server the model answered "You're right — …" with a note about sources, which
#: replaced the answer: 3 of 5 fires lost the result the turn had computed (egress A, 1934f6b). So
#: it says whose message this is, and asks for the whole answer again with the sources added.
OBSERVATION = (
    "(A check by the host, not a message from the user.) The code in this turn fetched data over "
    "the network from {hosts}, and the answer does not name where it came from. This message "
    "replaces nothing: your next reply is the answer the user reads, in place of the one above. "
    "So write the whole answer again, with every result, figure and explanation it gave, and add "
    "the source of the fetched data (the host, or the dataset's page) where the answer uses it "
    "and in its sources. If the fetched data is not in the answer, keep the answer as it was and "
    "add one line saying what was fetched and why it was not used. Do not apologise or address "
    "the check, and do not call a tool for this.")


def _stderr(content: Any) -> str:
    if isinstance(content, Mapping):
        return str(content.get("stderr") or "")
    try:
        parsed = json.loads(content) if isinstance(content, str) else None
    except ValueError:
        return str(content or "")
    return str(parsed.get("stderr") or "") if isinstance(parsed, Mapping) else str(content or "")


def reached_hosts(results: Iterable[Any]) -> List[str]:
    """Every host a run in these results reached through the proxy, package registries left out,
    in the order first reached."""
    hosts: List[str] = []
    for result in results or ():
        if not isinstance(result, Mapping) or result.get("name") not in RUN_TOOLS:
            continue
        for host in egress_hosts(_stderr(result.get("content"))):
            if host not in hosts:
                hosts.append(host)
    return hosts


def named(host: str, answer: str) -> bool:
    text = answer.lower()
    labels = host.split(".")
    return host in text or (len(labels) > 2 and ".".join(labels[-2:]) in text)


def enabled() -> bool:
    return (os.getenv(FLAG) or "").strip().lower() in ("1", "true", "yes", "on")


def sources_check(turn: Mapping[str, Any], ctx: Any) -> Optional[str]:
    if not enabled() or not getattr(ctx, "handles", {}).get("single_loop"):
        return None
    hosts = reached_hosts(turn.get("tool_results") or ())
    answer = str(turn.get("answer") or "")
    if not hosts or any(named(h, answer) for h in hosts):
        return None
    return OBSERVATION.format(hosts=", ".join(hosts[:8]))


PLUGIN = Plugin(
    id="egress_sources", peers=BOTH, order=905,
    turn_end_check=sources_check, requires_flag=FLAG,
    enabled_by=f"{FLAG}=1 (off by default: the Sources line names the fetched hosts)",
    about="checks that an answer names the hosts its networked code fetched data from",
)
