"""The egress proxy's rules: levels, hosts, the per-run login, and the Squid configuration.

Standard library only. The same file runs in the agent or the code execution service (to start a
run with its proxy login, and to explain a refusal) and inside the egress image (to write Squid's
configuration and to answer Squid's helpers), so they cannot disagree.

**Levels** (``AGENT_CODE_EXEC_EGRESS``), after Claude.ai's egress levels:

==========  ===============================================================================
off         today's default: the run phase has ``--network none``, unchanged
packages    the package registries only (PyPI)
geodata     the registries plus ``public_data_tools.bridge_hosts()``: the hosts Stage 49's
            questions needed, which the code bridge already allows
all         every public host. Only where ``AGENT_CODE_EXEC_EGRESS_ALLOW_ALL=1``; otherwise it
            is refused and the run gets ``geodata``
==========  ===============================================================================

``AGENT_CODE_EXEC_EGRESS_HOSTS`` adds hosts to ``packages`` and ``geodata`` (comma-separated; an
entry starting with ``.`` also matches subdomains, as in ``public_data_tools``).

**At every level** each address the host resolves to must be public, by the rule
``public_data_tools.fetch`` applies (``public_address``): no loopback, Docker gateway, compose
service, LAN or metadata address, whatever the level and whatever the allowlist says.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import os
import re
from typing import Callable, Iterable, List, Optional, Sequence, Tuple

LEVEL_ENV = "AGENT_CODE_EXEC_EGRESS"
HOSTS_ENV = "AGENT_CODE_EXEC_EGRESS_HOSTS"
ALLOW_ALL_ENV = "AGENT_CODE_EXEC_EGRESS_ALLOW_ALL"
SECRET_ENV = "AGENT_CODE_EXEC_EGRESS_SECRET"
PROXY_ENV = "AGENT_CODE_EXEC_EGRESS_PROXY"        # host:port of the proxy, as runs reach it
NETWORK_ENV = "AGENT_CODE_EXEC_EGRESS_NETWORK"    # the internal docker network runs join

LEVELS = ("off", "packages", "geodata", "all")
DEFAULT_PROXY = "egress-proxy:3128"
DEFAULT_NETWORK = "iguide-codeexec"

#: pip's index and the host its wheels are served from.
PACKAGE_HOSTS: Tuple[str, ...] = ("pypi.org", "files.pythonhosted.org")

#: Per-run caps, the tool bridge's numbers (plan, "Per-user compute environment").
MAX_REQUESTS_ENV, DEFAULT_MAX_REQUESTS = "AGENT_CODE_EXEC_EGRESS_MAX_REQUESTS", 30
MAX_MB_ENV, DEFAULT_MAX_MB = "AGENT_CODE_EXEC_EGRESS_MAX_MB", 500
RATE_ENV, DEFAULT_RATE = "AGENT_CODE_EXEC_EGRESS_PER_MINUTE", 20

_TRUTHY = {"1", "true", "yes", "on"}


def _int_env(name: str, default: int) -> int:
    try:
        return max(1, int(os.getenv(name) or default))
    except ValueError:
        return default


def max_requests() -> int:
    return _int_env(MAX_REQUESTS_ENV, DEFAULT_MAX_REQUESTS)


def max_mb() -> int:
    return _int_env(MAX_MB_ENV, DEFAULT_MAX_MB)


def per_minute() -> int:
    return _int_env(RATE_ENV, DEFAULT_RATE)


def level(warn: Optional[Callable[[str], None]] = None) -> str:
    """The level in force. Unknown values and an unpermitted ``all`` fall back, with a warning."""
    raw = (os.getenv(LEVEL_ENV) or "").strip().lower()
    if raw in ("", "0", "false", "no", "none"):
        return "off"
    if raw not in LEVELS:
        if warn:
            warn(f"{LEVEL_ENV}={raw!r} is not one of {', '.join(LEVELS)}; egress stays off")
        return "off"
    if raw == "all" and (os.getenv(ALLOW_ALL_ENV) or "").strip().lower() not in _TRUTHY:
        if warn:
            warn(f"{LEVEL_ENV}=all REFUSED: this deployment does not set {ALLOW_ALL_ENV}=1; "
                 "runs get the geodata level")
        return "geodata"
    return raw


def extra_hosts() -> List[str]:
    return [h.strip().lower() for h in (os.getenv(HOSTS_ENV) or "").split(",") if h.strip()]


def hosts_for(lvl: str, bridge_hosts: Sequence[str], extra: Sequence[str] = ()) -> List[str]:
    """The allowlist of a level, or ``[]`` for ``off`` and ``all`` (which has no list)."""
    if lvl == "packages":
        hosts: Iterable[str] = (*PACKAGE_HOSTS, *extra)
    elif lvl == "geodata":
        hosts = (*PACKAGE_HOSTS, *bridge_hosts, *extra)
    else:
        return []
    return list(dict.fromkeys(h.strip().lower() for h in hosts if h.strip()))


def host_allowed(host: str, hosts: Sequence[str]) -> bool:
    host = (host or "").lower().rstrip(".")
    for entry in hosts:
        if entry.startswith("."):
            if host.endswith(entry) or host == entry[1:]:
                return True
        elif host == entry:
            return True
    return False


# --- the per-run login ---------------------------------------------------------------------------
#
# Each run reaches the proxy as user "r<run>.t<turn>" with a password derived from a secret the
# proxy and whoever starts runs share. The proxy's log therefore names the run and the turn of
# every request, and one run cannot pass itself off as another (it would need the secret, which
# never enters a container).

_ID = re.compile(r"[^A-Za-z0-9]")


def run_key(run_id: str) -> str:
    """A run id as the login and the log carry it."""
    return _ID.sub("", str(run_id or ""))[:32] or "unknown"


def run_user(run_id: str, turn_id: Optional[str]) -> str:
    run = run_key(run_id)
    turn = _ID.sub("", str(turn_id or ""))[:40] or "none"
    return f"r{run}.t{turn}"


def parse_user(user: str) -> Tuple[Optional[str], Optional[str]]:
    m = re.fullmatch(r"r([A-Za-z0-9]+)\.t([A-Za-z0-9]+)", user or "")
    if not m:
        return None, None
    return m.group(1), (None if m.group(2) == "none" else m.group(2))


def run_password(user: str, secret: str) -> str:
    return hmac.new(secret.encode("utf-8"), user.encode("utf-8"), hashlib.sha256).hexdigest()[:40]


def password_ok(user: str, password: str, secret: str) -> bool:
    if not secret or not user or not password:
        return False
    return hmac.compare_digest(run_password(user, secret), password)


def run_proxy_env(run_id: str, turn_id: Optional[str], secret: str,
                  proxy: str = DEFAULT_PROXY) -> dict:
    """The environment a run container gets: every common client honours these variables."""
    user = run_user(run_id, turn_id)
    url = f"http://{user}:{run_password(user, secret)}@{proxy}"
    return {"HTTP_PROXY": url, "HTTPS_PROXY": url, "http_proxy": url, "https_proxy": url,
            "ALL_PROXY": url, "NO_PROXY": "", "no_proxy": "", "PIP_PROXY": url}


# --- why a host was refused ------------------------------------------------------------------------

def explain(host: str, lvl: str, hosts: Sequence[str],
            public: Callable[[str], bool], resolve: Callable[[str], List[str]],
            cap: Optional[str] = None, reason: Optional[str] = None) -> str:
    """The sentence a run is given for a refused host: the host and the setting that would allow
    it, or that nothing would ("errors name the alternatives")."""
    host = (host or "").lower()
    if cap:
        return f"[egress] {host}: refused, {cap}"
    if reason == "nonpublic":
        return (f"[egress] {host}: refused, it resolves to a non-public address. No setting "
                "allows that: the egress proxy never connects to loopback, private, link-local "
                "or metadata addresses.")
    if reason == "does_not_resolve":
        return f"[egress] {host}: refused, the name does not resolve"
    try:
        ipaddress.ip_address(host.strip("[]"))
        literal = True
    except ValueError:
        literal = False
    if literal:
        return (f"[egress] {host}: refused, an IP address is not allowed through the egress "
                "proxy; use the service's host name")
    if lvl != "all" and not host_allowed(host, hosts):
        widen = ("AGENT_CODE_EXEC_EGRESS=geodata allows the public geodata hosts"
                 if lvl == "packages" else
                 f"{ALLOW_ALL_ENV}=1 with {LEVEL_ENV}=all allows every public host")
        return (f"[egress] {host}: refused, not on the allowlist of egress level '{lvl}'. "
                f"{HOSTS_ENV}={host} would allow it; {widen}.")
    try:
        addresses = resolve(host)
    except Exception:  # noqa: BLE001
        addresses = []
    if not addresses:
        return f"[egress] {host}: refused, the name does not resolve"
    if not all(public(a) for a in addresses):
        return (f"[egress] {host}: refused, it resolves to a non-public address "
                f"({', '.join(addresses[:3])}). No setting allows that: the egress proxy never "
                "connects to loopback, private, link-local or metadata addresses.")
    return f"[egress] {host}: refused by the egress proxy"


# --- addresses Squid refuses itself ------------------------------------------------------------------
#
# Squid checks a destination against this list with ITS OWN DNS answer, the one it connects with,
# so a name that resolves differently for the helper and for Squid is still caught. The list is
# the special-purpose ranges `ipaddress` treats as not global, plus multicast; the test
# test_gateway_egress.py holds it to `public_address` on every range's edges and on a sweep.
NONPUBLIC_NETWORKS: Tuple[str, ...] = (
    "0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8", "169.254.0.0/16",
    "172.16.0.0/12", "192.0.0.0/24", "192.0.2.0/24", "192.88.99.0/24", "192.168.0.0/16",
    "198.18.0.0/15", "198.51.100.0/24", "203.0.113.0/24", "224.0.0.0/4", "240.0.0.0/4",
    "::/127", "::ffff:0:0/96", "64:ff9b:1::/48", "100::/64", "2001::/23", "2001:db8::/32",
    "2002::/16", "3fff::/20", "5f00::/16", "fc00::/7", "fe80::/10", "ff00::/8",
)


def squid_conf(*, lvl: str, hosts_file: str, nonpublic_file: str, cert: str, log: str,
               helpers: str, max_body_mb: int, port: int = 3128) -> str:
    """Squid's configuration for ``lvl``. TLS is spliced, never decrypted: the host is read from
    the CONNECT line and checked again against the SNI of the client's hello."""
    allow_hosts = (
        "acl allowed_hosts dstdomain -n \"%s\"\nacl allowed_sni ssl::server_name \"%s\"\n"
        % (hosts_file, hosts_file)) if lvl != "all" else (
        "acl allowed_hosts dstdomain -n .\nacl allowed_sni ssl::server_name .\n")
    return f"""# Written by gateway/egress (policy.squid_conf). Do not edit by hand.
http_port {port} ssl-bump tls-cert={cert} generate-host-certificates=off
visible_hostname egress-proxy
cache deny all
cache_mem 0 MB
dns_v4_first on
forwarded_for delete
via off
httpd_suppress_version_string on
pinger_enable off

auth_param basic program /usr/bin/python3 {helpers}/auth_helper.py
auth_param basic children 2 startup=1 idle=1
auth_param basic realm iguide-egress
auth_param basic credentialsttl 1 hour
acl run proxy_auth REQUIRED

external_acl_type caps ttl=0 negative_ttl=0 children-max=1 concurrency=0 %un %DST %>p /usr/bin/python3 {helpers}/caps_helper.py
acl within_caps external caps

{allow_hosts}acl nonpublic dst "{nonpublic_file}"
acl ip_literal dstdom_regex -n ^[0-9.]+$ ^\\[?[0-9a-fA-F:]+\\]?$
acl SSL_ports port 443
acl Safe_ports port 80 443
acl CONNECT method CONNECT
acl step1 at_step SslBump1

http_access deny !run
http_access deny !Safe_ports
http_access deny CONNECT !SSL_ports
http_access deny ip_literal
http_access deny !allowed_hosts
http_access deny !within_caps
http_access deny nonpublic
http_access allow run
http_access deny all

ssl_bump peek step1
ssl_bump splice allowed_sni
ssl_bump terminate all
on_unsupported_protocol respond all

reply_body_max_size {max_body_mb} MB
deny_info ERR_IGUIDE_EGRESS allowed_hosts
deny_info ERR_IGUIDE_EGRESS nonpublic
deny_info ERR_IGUIDE_EGRESS within_caps
deny_info ERR_IGUIDE_EGRESS ip_literal

logformat egress %ts.%03tu %un %>a %Ss/%03>Hs %<st %rm %ru %ssl::>sni %<a %ea
access_log stdio:{log} egress
cache_log /dev/stderr
logfile_rotate 0
pid_filename /tmp/squid.pid
coredump_dir /tmp
"""


def error_page() -> str:
    """Squid's body for a refusal it answers itself (a plain-HTTP request; for HTTPS a client sees
    only the status, and the run's result carries the explanation instead)."""
    return ("<html><body><p>The I-GUIDE egress proxy refused %H.</p><p>Only the hosts of the "
            f"deployment's egress level are allowed ({LEVEL_ENV}, {HOSTS_ENV}), and never a "
            "non-public address.</p></body></html>\n")
