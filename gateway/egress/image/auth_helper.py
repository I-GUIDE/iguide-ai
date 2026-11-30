"""Squid basic-auth helper: a run's login is valid when its password is the HMAC of its user name
under the shared secret (gateway/egress/policy.py, "the per-run login"). Standard library only."""
import sys
import urllib.parse

sys.path.insert(0, "/opt/egress")
import policy  # noqa: E402

with open("/etc/squid/iguide/secret", encoding="utf-8") as fh:
    SECRET = fh.read().strip()

for line in sys.stdin:
    parts = line.strip().split(" ", 1)
    if len(parts) != 2:
        print("ERR", flush=True)
        continue
    user, password = (urllib.parse.unquote(p) for p in parts)
    print("OK" if policy.password_ok(user, password, SECRET) else "ERR", flush=True)
