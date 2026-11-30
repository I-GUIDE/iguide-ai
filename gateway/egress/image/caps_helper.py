"""Squid external ACL helper: the checks Squid has no directive for. Standard library only.

Called with ``<user> <host> <client port>``; answers ``OK`` or ``ERR message=... log=...``. Squid
asks more than once about one HTTPS tunnel (on the CONNECT, and again once it has peeked at the
client's hello), so a request is counted once per client connection, keyed by its source port:

1. **Every address the host resolves to is public**, by ``public_data_tools.public_address``,
   the rule the agent's own fetch applies. (Squid also refuses its own answer against the
   non-public ranges, ``acl nonpublic``; this is the same rule in the agent's exact terms.)
2. **Requests per run** at most ``AGENT_CODE_EXEC_EGRESS_MAX_REQUESTS`` (30).
3. **Rate**: at most ``AGENT_CODE_EXEC_EGRESS_PER_MINUTE`` (20) requests in any minute of a run.
4. **Bytes per run** at most ``AGENT_CODE_EXEC_EGRESS_MAX_MB`` (500), summed from the access log.
   Squid writes a line when a connection ends, so this refuses the run's NEXT connection once the
   total is past the cap; it cannot cut a single HTTPS download short (TLS is not decrypted), and
   ``reply_body_max_size`` caps a plain-HTTP response.

One child (``children-max=1``) keeps every count in this process.
"""
import collections
import os
import socket
import sys
import time

sys.path.insert(0, "/opt/egress")
import policy  # noqa: E402
import public_data_tools  # noqa: E402

LOG = "/var/log/iguide-egress/access.log"
counts = collections.Counter()
seen_conns = collections.OrderedDict()   # (user, client port) already counted
recent = collections.defaultdict(collections.deque)
bytes_by_user = collections.Counter()
offset = 0


def _scan_log() -> None:
    global offset
    try:
        with open(LOG, "rb") as fh:
            fh.seek(offset)
            for raw in fh:
                fields = raw.decode("utf-8", "replace").split()
                if len(fields) >= 5 and fields[4].isdigit():
                    bytes_by_user[fields[1]] += int(fields[4])
            offset = fh.tell()
    except OSError:
        pass


def _err(reason: str) -> str:
    # message= is for Squid's error page (%o); log= is what the access log's %ea records, which
    # is how the run is later told why (gateway/egress/log.py).
    return f"ERR message={reason} log={reason}"


def _resolve(host: str):
    infos = socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
    return sorted({i[4][0] for i in infos})


def check(user: str, host: str, conn: str = "") -> str:
    try:
        addresses = _resolve(host)
    except OSError:
        return _err("does_not_resolve")
    if not addresses or not all(public_data_tools.public_address(a) for a in addresses):
        return _err("nonpublic")
    key = (user, conn)
    if conn and key in seen_conns:
        return "OK"                       # the same connection, asked about again
    now = time.monotonic()
    window = recent[user]
    while window and now - window[0] > 60:
        window.popleft()
    if counts[user] >= policy.max_requests():
        return _err("max_requests")
    if len(window) >= policy.per_minute():
        return _err("rate")
    _scan_log()
    if bytes_by_user[user] >= policy.max_mb() * 1024 * 1024:
        return _err("max_bytes")
    counts[user] += 1
    window.append(now)
    if conn:
        seen_conns[key] = now
        while len(seen_conns) > 50000:
            seen_conns.popitem(last=False)
    return "OK"


for line in sys.stdin:
    parts = line.split()
    if len(parts) < 2:
        print(_err("bad_input"), flush=True)
        continue
    try:
        print(check(parts[0], parts[1].strip("[]"), parts[2] if len(parts) > 2 else ""),
              flush=True)
    except Exception:  # noqa: BLE001 - a helper that crashes would stall Squid; refuse instead
        print(_err("helper_error"), flush=True)
