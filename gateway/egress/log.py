"""Reading the egress proxy's log: what each run fetched, and what it was refused.

One line per request, in Squid's ``egress`` format (``policy.squid_conf``)::

    <epoch.ms> <user> <client> <squid status>/<http code> <bytes> <method> <url> <sni> <server ip> <why>

``why`` is the caps helper's reason when it refused (``nonpublic``, ``does_not_resolve``,
``max_requests``, ``rate``, ``max_bytes``), else ``-``.

``user`` is the run's login, ``r<run>.t<turn>``. For HTTPS the URL is ``host:443``: TLS is spliced,
not decrypted, so the path is not visible (that is step 2 of the plan, decryption in the proxy).
For plain HTTP it is the full URL.
"""
from __future__ import annotations

import os
import time
from typing import Any, Dict, List, Optional

from gateway.egress import policy

LOG_ENV = "AGENT_CODE_EXEC_EGRESS_LOG"
DEFAULT_LOG = "/var/log/iguide-egress/access.log"


def log_path() -> str:
    return os.getenv(LOG_ENV) or DEFAULT_LOG


def parse(line: str) -> Optional[Dict[str, Any]]:
    f = line.split()
    if len(f) < 7:
        return None
    run, turn = policy.parse_user(f[1])
    squid_status, _, code = f[3].partition("/")
    url = f[6]
    host = url.split("://", 1)[-1].split("/", 1)[0].rsplit(":", 1)[0].strip("[]").lower()
    try:
        size = int(f[4])
    except ValueError:
        size = 0
    return {"at": float(f[0]) if f[0].replace(".", "", 1).isdigit() else None,
            "user": f[1], "run": run, "turn": turn, "status": squid_status,
            "code": int(code) if code.isdigit() else None, "bytes": size, "method": f[5],
            "url": url, "host": host, "sni": None if len(f) < 8 or f[7] == "-" else f[7],
            "server": None if len(f) < 9 or f[8] == "-" else f[8],
            "why": None if len(f) < 10 or f[9] == "-" else f[9].replace("message=", ""),
            "allowed": "DENIED" not in squid_status}


def read(*, run: Optional[str] = None, turn: Optional[str] = None,
         path: Optional[str] = None) -> List[Dict[str, Any]]:
    """The log's rows, of one run or one turn. A missing log reads as no rows."""
    out: List[Dict[str, Any]] = []
    try:
        with open(path or log_path(), encoding="utf-8", errors="replace") as fh:
            for line in fh:
                row = parse(line)
                if row is None or row["user"] == "-":
                    continue
                if run and row["run"] != policy.run_key(run):
                    continue
                if turn and row["turn"] != turn:
                    continue
                out.append(row)
    except OSError:
        return []
    return out


def run_rows(run: str, *, settle_s: float = 1.0, path: Optional[str] = None
             ) -> List[Dict[str, Any]]:
    """A finished run's rows. Squid writes a line when a connection closes, which can trail the
    container's exit by a moment, so wait up to ``settle_s`` for the count to stop growing."""
    rows = read(run=run, path=path)
    deadline = time.monotonic() + settle_s
    while time.monotonic() < deadline:
        time.sleep(0.2)
        again = read(run=run, path=path)
        if len(again) == len(rows):
            break
        rows = again
    return rows


def note_for_run(rows: List[Dict[str, Any]]) -> str:
    """What the run is told about its network use, appended to its stderr: every host it reached
    and, for each refused one, why and which setting would allow it."""
    if not rows:
        return ""
    from agent_runtime import public_data_tools

    ceiling = policy.level()
    per_user = policy.per_user_enabled()
    bridge, extra = public_data_tools.bridge_hosts(), policy.extra_hosts()

    def allowlist(row: Dict[str, Any]):
        """The run's own (level, hosts): its profile when runs carry one, else the deployment's."""
        profile = policy.read_profile(policy.profiles_dir(), row.get("run") or "") \
            if per_user else None
        return policy.run_allowlist(ceiling, bridge, extra, profile)

    def resolve(host: str) -> List[str]:
        try:
            return public_data_tools.resolve_public(host)
        except public_data_tools.Refused:
            import socket

            try:
                return sorted({i[4][0] for i in socket.getaddrinfo(host, 443)})
            except OSError:
                return []

    reached = sorted({r["host"] for r in rows if r["allowed"]})
    lines = []
    if reached:
        lines.append(f"[egress] reached through the proxy: {', '.join(reached)}")
    seen = set()
    for r in rows:
        if r["allowed"] or r["host"] in seen or r["code"] == 407:
            continue
        seen.add(r["host"])
        lvl, hosts = allowlist(r)
        cap = None
        why = r.get("why")
        caps = {"max_requests": f"this run reached its cap of {policy.max_requests()} requests",
                "rate": f"this run went over {policy.per_minute()} requests a minute",
                "max_bytes": f"this run reached its cap of {policy.max_mb()} MB"}
        if why in caps:
            cap = caps[why]
        elif why:
            pass                                    # the proxy said why; explain() words it
        elif lvl == "all" or policy.host_allowed(r["host"], hosts):
            try:
                addrs = resolve(r["host"])
            except Exception:  # noqa: BLE001
                addrs = []
            if addrs and all(public_data_tools.public_address(a) for a in addrs):
                cap = (f"this run reached its cap ({policy.max_requests()} requests, "
                       f"{policy.per_minute()} a minute, {policy.max_mb()} MB)")
        lines.append(policy.explain(r["host"], lvl, hosts, public_data_tools.public_address,
                                    resolve, cap=cap, reason=why, per_user=per_user,
                                    ceiling=ceiling, method=r.get("method")))
    return "\n".join(lines)
