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

**Keys** (step 4, stage 294): a user may save a key for one exact host (a Census API key, a
subscription key). It is sealed to the egress proxy the moment it arrives (``gateway.egress.keys``)
and only the sealed form is stored; nothing here can open it, and no view returns it. The proxy adds
it to the run's HTTPS requests to that host, so the key never enters the code's container. Saving a
key adds its host to the user's hosts. **GET only** (``get_only``) limits every request of the
user's runs to GET, HEAD and OPTIONS. Both reach a run only where the proxy adds keys
(``keys_enforced()``); the agent's model can neither add a key nor see one.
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
    empty = {"level": None, "hosts": [], "keys": [], "get_only": False, "packages": [],
             "setup": ""}
    if not uid:
        return dict(empty)
    try:
        data = json.loads(_path(uid).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return dict(empty)
    except (OSError, ValueError) as exc:
        logger.warning("compute_env: unreadable record, using the defaults: %s", exc)
        return dict(empty)
    level = data.get("level") if data.get("level") in LEVELS else None
    hosts = []
    for h in data.get("hosts") or []:
        try:
            hosts.append(check_host(h))  # a host blocked since it was added drops out here
        except EnvError:
            continue
    stored = []
    for raw in data.get("keys") or []:
        entry = _keys().clean_entry(raw)
        if entry is None:
            continue
        try:
            check_host(entry["host"])       # a host blocked since its key was saved drops out
        except EnvError:
            continue
        stored.append(entry)
    return {"level": level, "hosts": hosts[:MAX_HOSTS], "keys": stored[:_keys().MAX_KEYS],
            "get_only": data.get("get_only") is True,
            "packages": [str(x) for x in (data.get("packages") or [])
                         if isinstance(x, str)][:_packages().MAX_PACKAGES],
            "setup": str(data.get("setup") or "")[:_packages().MAX_SCRIPT_CHARS],
            "updated_at": data.get("updated_at")}


def save(user: Any, *, level: Any = "keep", hosts: Any = None, get_only: Any = None,
         keys: Optional[List[Dict[str, Any]]] = None, packages: Any = None,
         setup: Any = None) -> Dict[str, Any]:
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
    if get_only is not None:
        if not isinstance(get_only, bool):
            raise EnvError("getOnly must be true or false")
        record["get_only"] = get_only
    if keys is not None:                    # only add_key/remove_key pass this, already sealed
        record["keys"] = keys
    try:                                    # step 3 (stage 295): the user's packages and script
        if packages is not None:
            record["packages"] = _packages().check_packages(packages)
        if setup is not None:
            record["setup"] = _packages().check_script(setup)
    except _packages().PackagesError as exc:
        raise EnvError(str(exc)) from None
    from datetime import datetime, timezone

    record["updated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    path = _path(uid)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps({"level": record["level"], "hosts": record["hosts"],
                               "keys": record["keys"], "get_only": record["get_only"],
                               "packages": record["packages"], "setup": record["setup"],
                               "updated_at": record["updated_at"]}, indent=2), encoding="utf-8")
    os.replace(tmp, path)
    return record


def add_host(user: Any, host: Any) -> Dict[str, Any]:
    record = get(user)
    host = check_host(host)
    if host in record["hosts"]:
        return record
    return save(user, hosts=[*record["hosts"], host])


def _packages():
    from agent_runtime import user_packages

    return user_packages


def _keys():
    from gateway.egress import keys

    return keys


def keys_offered() -> bool:
    """Whether a key can be saved here: the agent holds the proxy's public key to seal it to."""
    try:
        return bool(_keys().public_key())
    except Exception:  # noqa: BLE001 - no cryptography, no keys
        return False


def keys_enforced() -> bool:
    """Whether saved keys and GET only reach runs: keys offered, and the proxy reads per-user
    profiles. The proxy adds a key only where it holds the private half; the agent cannot see that,
    so the panel says what the agent knows."""
    return keys_offered() and enforced()


def add_key(user: Any, host: Any, value: Any, *, header: Any = None, prefix: Any = None,
            param: Any = None) -> Dict[str, Any]:
    """Seal ``value`` to the proxy for ``host`` and store only the sealed form. Replaces a key
    already saved for that host, and adds the host to the user's hosts."""
    if not _uid(user):
        raise EnvError("sign in to keep a compute environment")
    k = _keys()
    host = check_host(host)
    if host.startswith("."):
        raise EnvError("a key is for one exact host, not a whole domain")
    try:
        clear = k.check_value(value)
        entry: Dict[str, Any] = {"host": host}
        if param:
            entry["param"] = str(param).strip()
        else:
            entry["header"] = str(header or "Authorization")
            entry["prefix"] = str(prefix or "")
        entry["sealed"] = k.seal(clear, host)
    except k.KeyError_ as exc:
        raise EnvError(str(exc)) from None
    del clear, value
    entry = k.clean_entry(entry)
    if entry is None:
        raise EnvError(f"the header must be one of {', '.join(k.KEY_HEADERS)}, the prefix one of "
                       f"{', '.join(p or '(none)' for p in k.PREFIXES)}, and a query parameter "
                       "letters, digits, '_', '.' or '-'")
    record = get(user)
    others = [e for e in record["keys"] if e["host"] != host]
    if len(others) >= k.MAX_KEYS:
        raise EnvError(f"at most {k.MAX_KEYS} keys")
    hosts = record["hosts"] if host in record["hosts"] else [*record["hosts"], host]
    return save(user, hosts=hosts, keys=[*others, entry])


def remove_key(user: Any, host: Any) -> Dict[str, Any]:
    if not _uid(user):
        raise EnvError("sign in to keep a compute environment")
    host = str(host or "").strip().lower()
    record = get(user)
    return save(user, keys=[e for e in record["keys"] if e["host"] != host])


def _key_view(entry: Dict[str, Any]) -> Dict[str, Any]:
    """A saved key as the panel shows it: where it goes, never the key or its sealed form."""
    if entry.get("param"):
        return {"host": entry["host"], "param": entry["param"]}
    return {"host": entry["host"], "header": entry["header"], "prefix": entry["prefix"]}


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
    out: Dict[str, Any] = {"level": level, "hosts": hosts}
    if level != "off" and keys_enforced():
        if record["keys"]:
            out["keys"] = record["keys"]        # sealed: only the proxy opens them
        if record["get_only"]:
            out["get_only"] = True
    return out


def view(user: Any) -> Dict[str, Any]:
    """What the settings panel shows."""
    top = ceiling()
    record = get(user)
    eff = effective(user)
    applied = {"keys": len(eff.get("keys") or []), "getOnly": bool(eff.get("get_only"))}
    eff = {"level": eff["level"], "hosts": eff["hosts"]}     # never the sealed keys
    return {"level": record["level"], "hosts": record["hosts"], "effective": eff, "ceiling": top,
            "levels": [{"id": lv, "label": LEVEL_WORDS[lv]} for lv in LEVELS[:LEVELS.index(top) + 1]],
            "enforced": enforced(), "canEdit": bool(_uid(user)), "maxHosts": MAX_HOSTS,
            "updatedAt": record.get("updated_at"),
            "keys": [_key_view(e) for e in record["keys"]], "getOnly": record["get_only"],
            "keysOffered": keys_offered(), "keysEnforced": keys_enforced(), "applied": applied,
            "keyHeaders": list(_keys().KEY_HEADERS), "keyPrefixes": list(_keys().PREFIXES),
            "packages": record["packages"], "setup": record["setup"],
            "maxPackages": _packages().MAX_PACKAGES, "build": _build_status(user)}


def _build_status(user: Any) -> Dict[str, Any]:
    try:
        up = _packages()
        return up.status(up.executor(), user)
    except Exception:  # noqa: BLE001 - the panel still loads
        logger.warning("compute_env: package build status unreadable", exc_info=True)
        return {"state": "unknown"}


def keys_note(user: Any = None) -> str:
    """What the model is told when this user's runs carry keys or GET only, else "". It names the
    hosts and where each key goes, never a key. Without it a model asks the user for a key the
    proxy already adds, or writes one into code."""
    eff = effective(user)
    parts = []
    if eff.get("keys"):
        where = ", ".join(f"{e['host']} (query parameter {e['param']})" if e.get("param")
                          else f"{e['host']} ({e['header']} header)" for e in eff["keys"])
        parts.append("The user saved keys for some hosts. Code's HTTPS requests to "
                     f"{where} get the key added by the network proxy: the code sends the "
                     "request without one, and never sees, prints or asks for the key.")
    if eff.get("get_only"):
        parts.append("The user's code runs may only send GET, HEAD and OPTIONS requests; any other "
                     "method is refused by the network proxy.")
    pk = _ready_packages(user)
    if pk:
        parts.append("The user's own packages are installed for every code run: "
                     f"{', '.join(pk[:30])}. Import them; they need no install.")
    return ("COMPUTE ENVIRONMENT: " + " ".join(parts)) if parts else ""


def _ready_packages(user: Any = None) -> List[str]:
    """The user's packages when their cache is built (stage 295), else []."""
    try:
        up = _packages()
        if up.ready(up.executor(), user) is None:
            return []
        if user is None:
            from agent_runtime import identity

            user = identity.personal_user()
        return list(get(user)["packages"])
    except Exception:  # noqa: BLE001
        return []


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
    from agent_runtime.ask_user import code_span

    args = call.get("args") or {}
    reason = " ".join(str(args.get("reason") or "").split())[:300]
    said = f" The agent's reason: \"{reason}\"" if reason else ""
    return (f"Let your code runs reach {code_span(args.get('host'))}?{said}\n\n"
            "It is added to your compute environment (Tools > Compute environment), where you can "
            "remove it.")


__all__ = ["EnvError", "LEVELS", "add_host", "add_key", "approval", "ceiling", "check_host",
           "effective", "enforced", "get", "keys_enforced", "keys_offered", "make_tools",
           "remove_key", "save", "view"]
