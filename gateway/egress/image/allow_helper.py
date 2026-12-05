"""Squid external ACL helper, per-user mode: may THIS run reach this name? Standard library only.

``allow_helper.py host`` is asked ``<user> <CONNECT host>``; ``allow_helper.py sni`` is asked
``<user> <SNI of the client's hello>``. Both answer from the run's own allowlist: the profile its
starter wrote (``<profiles>/<run>.json``: its user's level and added hosts), capped at the
deployment's level, minus the deployment's blocklist (``policy.run_allowlist``,
``policy.host_permitted``). A run with no profile gets the deployment's list, as in G2.

Step 4 (stage 294) adds two modes, asked only where the proxy adds users' keys:
``allow_helper.py bump`` is asked ``<user> <SNI>`` and answers OK when the run's profile has a key
for that exact host or asks for GET only (the connection is then decrypted; any other is spliced);
``allow_helper.py method`` is asked ``<user> <method>`` and refuses anything but GET, HEAD, OPTIONS
(and the CONNECT that opens a tunnel) for a GET-only run.

The answer's ``log=`` reason reaches the access log (``%ea``), which is how the run is told why.
The address rule is not here: ``caps_helper.py`` and Squid's own ``nonpublic`` ACL apply it to every
request, whatever this helper says.
"""
import os
import sys

sys.path.insert(0, "/opt/egress")
import policy  # noqa: E402
import public_data_tools  # noqa: E402

MODE = sys.argv[1] if len(sys.argv) > 1 else "host"
PROFILES = os.getenv(policy.PROFILES_ENV) or policy.CONTAINER_PROFILES


def answer(user: str, name: str) -> str:
    run, _turn = policy.parse_user(user)
    profile = policy.read_profile(PROFILES, run) if run else None
    if MODE == "bump":
        host = name.strip("[]").lower().rstrip(".")
        keyed = any(e["host"] == host for e in (profile or {}).get("keys") or [])
        return "OK" if keyed or (profile or {}).get("get_only") else "ERR"
    if MODE == "method":
        if (profile or {}).get("get_only") and name.upper() not in policy.GET_ONLY_METHODS:
            return "ERR message=get_only log=get_only"
        return "OK"
    lvl, hosts = policy.run_allowlist(policy.level(), public_data_tools.bridge_hosts(),
                                      policy.extra_hosts(), profile)
    why = policy.host_permitted(name.strip("[]"), lvl, hosts)
    if why is None:
        return "OK"
    reason = f"{MODE}_{why}" if MODE == "sni" else why
    return f"ERR message={reason} log={reason}"


for line in sys.stdin:
    parts = line.split()
    try:
        print(answer(parts[0] if parts else "-", parts[1] if len(parts) > 1 else "-"), flush=True)
    except Exception:  # noqa: BLE001 - a crashing helper would stall Squid; refuse instead
        print("ERR message=helper_error log=helper_error", flush=True)
