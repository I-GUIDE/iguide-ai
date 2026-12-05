"""Squid URL rewrite helper: add the run's user's key to one decrypted request (step 4; stage 294).

Asked ``<URL> <user>`` (``url_rewrite_extras "%un"``) for each request inside a connection the proxy
decrypted, which it does only for a host the run's profile has a key for, or for a GET-only run.
Answers:

- ``OK rewrite-url="…"`` for a key sent as a query parameter;
- ``OK iguide_h<i>_="…"`` for a key sent as a header; Squid's configuration replaces the client's own
  header of that name with this note's value (``policy._key_lines``);
- ``ERR`` (no change) otherwise: no profile, no key for this exact host, plain HTTP, or a key that
  does not open with this proxy's private key.

The key is opened here and nowhere else; it is never written to a log (the access log strips query
strings, ``strip_query_terms on``, and records no request headers). The profile holds only its
sealed form, and the run never sees the profile.
"""
import os
import sys

sys.path.insert(0, "/opt/egress")
import keys  # noqa: E402
import policy  # noqa: E402

PROFILES = os.getenv(policy.PROFILES_ENV) or policy.CONTAINER_PROFILES


def _quote(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def answer(url: str, user: str) -> str:
    run, _turn = policy.parse_user(user)
    profile = policy.read_profile(PROFILES, run) if run else None
    add = keys.injection(url, (profile or {}).get("keys") or [])
    if not add:
        return "ERR"
    return "OK " + " ".join(f"{k}={_quote(v)}" for k, v in add.items())


for line in sys.stdin:
    parts = line.split()
    try:
        print(answer(parts[0] if parts else "", parts[1] if len(parts) > 1 else "-"), flush=True)
    except Exception:  # noqa: BLE001 - a crashing helper would stall Squid; change nothing instead
        print("ERR", flush=True)
