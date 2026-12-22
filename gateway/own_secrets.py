"""Start a gateway service with its own secrets and none of the others' (stage 338), and with the
deployment's limits (stage 365).

Compose gives the gateway's services the same files (``gateway.env``, and ``.env`` for most), so each
one held every secret in them. The egress proxy, which untrusted code connects to, held the key that
signs the platform's tokens; the fetch proxy, which reads any web page, held the token with which a
caller names any user to the agent. Compose cannot pass on part of a file, and a file per service is
six files to keep in step. So a service is started through this module::

    python -m gateway.own_secrets search-proxy python -m gateway.search_proxy --port 5058

It takes out of the environment every secret the service's row in ``READS`` does not name, prints
which (names, never values), and becomes the service. It ``exec``s rather than deleting the names in
place because ``/proc/<pid>/environ`` shows what a process was started with.

A variable is a secret by its name (``_SECRET``), so one that no row names reaches no service: a new
secret is missing where it is needed, which shows, rather than shared, which does not. Settings pass
through. What this cannot see is a password written inside a URL setting.

The limits are what the deployment's profile holds (``agent_runtime/plugins/profile.py``): a service that
kept its own would let through what the agent refuses, or the other way round.

Standard library only: the egress proxy's image carries this file by itself, and the profile's.
"""
from __future__ import annotations

import os
import re
import sys
from typing import Dict, List, Mapping, Optional, Set, Tuple

_SEARCH = ("OPENSEARCH_PASSWORD", "OPENSEARCH_PASSWORD_DEV", "OPENSEARCH_PASSWORD_PROD")

#: Each service (its compose name) and the secrets its code reads.
READS: Dict[str, Tuple[str, ...]] = {
    # The model providers' keys, and the token the agent presents.
    "model-proxy": ("OPENAI_KEY", "OPENAI_API_KEY", "LUMEN_API_KEY", "ANVILGPT_KEY", "VLLM_API_KEY",
                    "AGENT_MODEL_PROXY_TOKEN"),
    # The knowledge base's cluster.
    "search-proxy": _SEARCH,
    "fetch-proxy": ("AGENT_PUBLIC_FETCH_SERVICE_TOKEN",),
    # The front: sign-in, the key gates, the agent's internal route, the conversation store, admins'
    # GitHub accounts.
    "gateway": ("JWT_ACCESS_TOKEN_SECRET", "AGENT_CHAT_API_KEY", "AGENT_CHAT_ONLY_KEYS",
                "AGENT_GATEWAY_TOKEN", "AGENT_GITHUB_APP_CLIENT_SECRET", "AGENT_GITHUB_LINK_KEY") + _SEARCH,
    "code-exec": ("AGENT_CODE_EXEC_SERVICE_TOKEN", "AGENT_CODE_EXEC_EGRESS_SECRET"),
    # The secret that signs a run's login, and the half of users' keys that opens them.
    "egress-proxy": ("AGENT_CODE_EXEC_EGRESS_SECRET", "AGENT_CODE_EXEC_EGRESS_KEYS_PRIVATE"),
}

_SECRET = re.compile(r"(^|_)(KEYS?|TOKEN|SECRETS?|PASSWORDS?|PASSWD|CREDENTIALS?|DSN)(_|$)", re.I)

#: Named like a secret and holding none: the cookie's name, how a token is checked, a public key,
#: and the fingerprint the Python image sets.
SETTINGS = frozenset({"JWT_ACCESS_TOKEN_NAME", "AGENT_TOKEN_STRICT", "AGENT_TOKEN_VERIFY",
                      "AGENT_CODE_EXEC_EGRESS_KEYS_PUBLIC", "GPG_KEY"})


def _kept(service: str, env: Mapping[str, str]) -> Set[str]:
    names = set(READS[service]) | SETTINGS
    if service == "gateway":        # what it is told to hand each user's agent (agent_pool.py)
        names |= {n.strip() for n in (env.get("AGENT_POOL_ENV") or "").split(",")}
    return names


def own(service: str, env: Mapping[str, str]) -> Tuple[Dict[str, str], List[str]]:
    """``env`` as ``service`` should have it, and the names of the secrets taken out of it."""
    kept = _kept(service, env)
    out = sorted(name for name in env if _SECRET.search(name) and name not in kept)
    return {name: value for name, value in env.items() if name not in out}, out


def main(argv: Optional[List[str]] = None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) < 2 or argv[0] not in READS:
        sys.exit(f"usage: python -m gateway.own_secrets {{{','.join(READS)}}} command [argument ...]")
    env, out = own(argv[0], os.environ)
    held = [name for name in out if os.environ[name].strip()]
    if held:
        print(f"{argv[0]}: started without {', '.join(held)} (not among the secrets it reads, "
              "gateway/own_secrets.py)", file=sys.stderr, flush=True)
    from agent_runtime.plugins import profile

    try:
        chosen = profile.apply(env)
    except profile.PluginError as exc:
        sys.exit(f"{argv[0]}: {exc}")
    if chosen.environment():
        print(f"{argv[0]}: the {chosen.name} profile sets "
              f"{', '.join(f'{k}={v}' for k, v in chosen.environment().items())}", file=sys.stderr, flush=True)
    os.execvpe(argv[1], argv[1:], env)


if __name__ == "__main__":
    main()
