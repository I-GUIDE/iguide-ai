"""Each user's compute environment: the network their code runs get, within the deployment's ceiling
(plugin-system-plan.md, "Per-user compute environment", step 2; architecture stage 124).

G2 gave code runs network the safe way, for the whole deployment: ``AGENT_CODE_EXEC_EGRESS`` picks a
level (off, packages, geodata, all), the run's only exit is the egress proxy, and every address must
be public. This module is the per-user half, after Claude Code's cloud environments:

- **A record per signed-in user:** a level, and hosts they added. The level can only be at or below
  the deployment's (the ceiling); asking for more is refused, not clipped silently.
- **Hosts are added by the user,** in the Tools tab, or **by the agent with the user's approval**:
  ``request_network_host`` always asks first (the stage-108 approval card, bound to that exact
  call), so text the model read cannot widen anyone's network. Removing a host needs no approval.
- **The deployment's blocklist** (``AGENT_CODE_EXEC_EGRESS_BLOCK``, comma-separated, ``.`` prefix
  for subdomains) refuses a host whatever the user wants.
- **Hosts are names, never addresses,** and the proxy still checks that every address a name
  resolves to is public. A user's list cannot reach the services beside the agent.

``effective(user)`` is the interface for the egress side (``code_execution.egress_args`` and the
proxy's policy, owned by the gateway track): the level in force for this user's runs and the hosts
added to it. The proxy applies it per run when the deployment turns that on
(``AGENT_CODE_EXEC_EGRESS_PROFILES``, Stage G2.1; ``enforced()`` reports it). Where it is off, the
record is kept and shown, and the panel and the tool say runs get the deployment's level.
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import logging
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

LEVELS = ("off", "packages", "geodata", "all")
LEVEL_WORDS = {
    "off": "no network: code runs offline (packages still install)",
    "packages": "package registries only",
    "geodata": "package registries and public geodata hosts",
    "all": "every public host",
}
BLOCK_ENV = "AGENT_CODE_EXEC_EGRESS_BLOCK"
MAX_HOSTS = 20
_HOST_RE = re.compile(r"^\.?(?=.{1,253}$)(?!-)[a-z0-9-]{1,63}(?<!-)(\.(?!-)[a-z0-9-]{1,63}(?<!-))+$")


class EnvError(ValueError):
    pass


def ceiling() -> str:
    """The deployment's level: the most any user may have."""
    from agent_runtime.code_execution import egress_level

    try:
        return egress_level()
    except Exception:  # noqa: BLE001 - a misread setting is no network, never more
        return "off"


def enforced() -> bool:
    """Whether the egress proxy applies a user's record to their runs. The gateway track sets
    ``policy.PER_USER`` when ``egress_args`` passes ``effective()`` on; until then the record is
    kept and shown, and runs get the deployment's level."""
    if ceiling() == "off":
        return False
    try:
        from gateway.egress import policy

        return bool(getattr(policy, "PER_USER", False))
    except Exception:  # noqa: BLE001
        return False


def _blocked() -> List[str]:
    return [h.strip().lower() for h in (os.getenv(BLOCK_ENV) or "").split(",") if h.strip()]


def _matches(host: str, entry: str) -> bool:
    bare = host.lstrip(".")
    if entry.startswith("."):
        return bare == entry[1:] or bare.endswith(entry)
    return bare == entry


def check_host(raw: Any) -> str:
    """A host as the record keeps it, or ``EnvError`` naming the problem."""
    host = str(raw or "").strip().lower().rstrip(".")
    if host.startswith(("http://", "https://")):
        raise EnvError(f"{raw!r}: give the host name only, e.g. data.example.org, not a URL")
    if "/" in host or ":" in host or "*" in host:
        raise EnvError(f"{raw!r} is not a host name (no scheme, path, port or wildcard; a leading "
                       "'.' covers subdomains)")
    try:
        ipaddress.ip_address(host.lstrip("."))
        is_address = True
    except ValueError:
        is_address = False
    if is_address:  # raised outside the try: EnvError is a ValueError and would be swallowed
        raise EnvError(f"{raw!r} is an address; a host is added by name, and the proxy checks the "
                       "addresses it resolves to")
    if not _HOST_RE.match(host):
        raise EnvError(f"{raw!r} is not a host name")
    if host.lstrip(".") in ("localhost",) or host.endswith((".local", ".internal", ".localhost")):
        raise EnvError(f"{raw!r} is a local name; only public hosts can be added")
    for entry in _blocked():
        if _matches(host, entry):
            raise EnvError(f"{host} is blocked by this deployment ({BLOCK_ENV})")
    return host


def _path(user_id: str) -> Path:
    from agent_runtime.file_store import storage_root

    directory = storage_root() / "compute_env"
    directory.mkdir(parents=True, exist_ok=True)
    return directory / f"{hashlib.sha256(user_id.encode('utf-8')).hexdigest()[:32]}.json"


def _uid(user: Any) -> Optional[str]:
    return getattr(user, "id", None) or (user if isinstance(user, str) else None)


def get(user: Any) -> Dict[str, Any]:
    """The user's record: ``{level, hosts}``. ``level`` None means "the deployment's"."""
    uid = _uid(user)
    if not uid:
        return {"level": None, "hosts": []}
    try:
        data = json.loads(_path(uid).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"level": None, "hosts": []}
    except (OSError, ValueError) as exc:
        logger.warning("compute_env: unreadable record, using the defaults: %s", exc)
        return {"level": None, "hosts": []}
    level = data.get("level") if data.get("level") in LEVELS else None
    hosts = []
    for h in data.get("hosts") or []:
        try:
            hosts.append(check_host(h))  # a host blocked since it was added drops out here
        except EnvError:
            continue
    return {"level": level, "hosts": hosts[:MAX_HOSTS], "updated_at": data.get("updated_at")}


def save(user: Any, *, level: Any = "keep", hosts: Any = None) -> Dict[str, Any]:
    """Change the user's level and/or replace their hosts. A level above the ceiling is refused."""
    uid = _uid(user)
    if not uid:
        raise EnvError("sign in to keep a compute environment")
    record = get(user)
    if level != "keep":
        if level in (None, "", "default"):
            record["level"] = None
        elif level not in LEVELS:
            raise EnvError(f"level must be one of {', '.join(LEVELS)}")
        elif LEVELS.index(level) > LEVELS.index(ceiling()):
            raise EnvError(f"this deployment allows at most {ceiling()!r} ({LEVEL_WORDS[ceiling()]})")
        else:
            record["level"] = level
    if hosts is not None:
        if not isinstance(hosts, list):
            raise EnvError("hosts must be a list of host names")
        checked = list(dict.fromkeys(check_host(h) for h in hosts))
        if len(checked) > MAX_HOSTS:
            raise EnvError(f"at most {MAX_HOSTS} added hosts")
        record["hosts"] = checked
    from datetime import datetime, timezone

    record["updated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    path = _path(uid)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps({"level": record["level"], "hosts": record["hosts"],
                               "updated_at": record["updated_at"]}, indent=2), encoding="utf-8")
    os.replace(tmp, path)
    return record


def add_host(user: Any, host: Any) -> Dict[str, Any]:
    record = get(user)
    host = check_host(host)
    if host in record["hosts"]:
        return record
    return save(user, hosts=[*record["hosts"], host])


def effective(user: Any = None) -> Dict[str, Any]:
    """The network for this user's runs: ``{level, hosts}``. The level is the user's choice capped
    at the ceiling (a deployment lowered since the user chose wins). Added hosts count only at
    ``packages`` and ``geodata``: ``off`` has none and ``all`` needs none."""
    if user is None:
        from agent_runtime import identity

        user = identity.personal_user()
    top = ceiling()
    record = get(user)
    chosen = record["level"] or top
    level = chosen if LEVELS.index(chosen) <= LEVELS.index(top) else top
    hosts = record["hosts"] if level in ("packages", "geodata") else []
    return {"level": level, "hosts": hosts}


def view(user: Any) -> Dict[str, Any]:
    """What the settings panel shows."""
    top = ceiling()
    record = get(user)
    eff = effective(user)
    return {"level": record["level"], "hosts": record["hosts"], "effective": eff, "ceiling": top,
            "levels": [{"id": lv, "label": LEVEL_WORDS[lv]} for lv in LEVELS[:LEVELS.index(top) + 1]],
            "enforced": enforced(), "canEdit": bool(_uid(user)), "maxHosts": MAX_HOSTS,
            "updatedAt": record.get("updated_at")}


# --- the agent asks for a host ----------------------------------------------------------------

def make_tools() -> List[Any]:
    from langchain_core.tools import StructuredTool

    from agent_runtime import identity

    def request_network_host(host: str, reason: str) -> str:
        """Runs only after the user approved this exact call (the compute_env plugin always asks)."""
        try:
            record = add_host(identity.personal_user(), host)
        except EnvError as exc:
            return json.dumps({"ok": False, "error": str(exc)})
        eff = effective()
        # Measured live: with the fact in a trailing note, the answer said "your code runs can now
        # reach it" and then the caveat. Whether runs can reach it is a field of its own.
        reachable = enforced() and eff["level"] in ("packages", "geodata")
        note = ("Code runs from now on can reach it." if reachable
                else "Saved only. Code runs CANNOT reach it yet: this deployment is not set up "
                     "to apply per-user hosts to code runs. Fetch this host's data with "
                     "fetch_public_data or a tool for it, not from code.")
        return json.dumps({"ok": True, "saved_host": check_host(host),
                           "code_runs_can_reach_it_now": reachable, "note": note,
                           "hosts": record["hosts"], "level": eff["level"]})

    return [StructuredTool.from_function(
        func=request_network_host, name="request_network_host",
        description=("Ask the user to let their code runs reach one more public host, when code "
                     "needs data from a host its network refused (the run's stderr names the "
                     "refused host). The user sees an approval card with the host and your reason; "
                     "nothing is added unless they approve. Give the host name only (e.g. "
                     "data.example.org) and say what data it serves."))]


def approval(call: Dict[str, Any]) -> Optional[str]:
    """The question on the approval card for a ``request_network_host`` call."""
    args = call.get("args") or {}
    host = str(args.get("host") or "").strip()
    reason = str(args.get("reason") or "").strip()[:300]
    return (f"Let your code runs reach {host}? {reason}".strip()
            + " It is added to your compute environment (Tools > Compute environment), where you "
              "can remove it.")


__all__ = ["EnvError", "LEVELS", "add_host", "approval", "ceiling", "check_host", "effective",
           "enforced", "get", "make_tools", "save", "view"]
