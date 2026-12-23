"""Reaching the platform's JupyterHub as each signed-in user (stage 193.7).

The I-GUIDE platform's hub signs users in with the platform's own JWT (CILogon, then the platform),
through a JWT authenticator: measured on jupyter.i-guide.io, ``/hub/login`` with no token
redirects to the platform's sign-in page, as ``jupyterhub-jwtauthenticator-v2`` does with
``auth_url``. In token mode each caller presents that same JWT (the ``jwt-access-token`` cookie on
``.i-guide.io``), so it can sign in to the hub AS the caller (``held``):

1. ``GET /hub/login`` with the caller's JWT in the cookie the hub reads; the hub answers with its
   own session cookies, or redirects to the platform's sign-in when it refuses the token;
2. ``GET /hub/api/user`` with that session says who the hub thinks this is;
3. ``POST /hub/api/users/<name>/tokens`` (with the session's ``_xsrf``) makes a hub token for that
   user's own server, for an hour.

The hub token is kept in this process only, per hub and per platform user. No secret is configured
for this: ``AGENT_PLATFORM_JUPYTER_AUTH=jwt`` with ``AGENT_PLATFORM_JUPYTER_URL``. The JWT is sent only
to that host, and never appears in a result, an error or a log line.

**Behind the gateway** (stage 362) the agent has no JWT to sign in with. The front signs in, with
``held``, and the agent asks it for the hub token (``gateway/hub_tokens.py``).

**Someone the hub does not let in** (``Refused``, stage 368) is a person without a hub: for ten minutes
that sign-in counts as none (``refused``), so they are not offered its tools, and their notebooks and
code run in the sandbox.
"""
from __future__ import annotations

import hashlib
import os
import threading
import time
from typing import Dict, Optional, Tuple
from urllib.parse import quote, urlsplit

from .hub import HubError

FRONT_ENV = "AGENT_GATEWAY_URL"          # where the agent reaches the gateway's front
FRONT_PATH = "/internal/hub-token"
TOKEN_SECONDS = 3600
#: A token with less than this left is renewed first. What begins with a token needs it to the end: a
#: run may take 30 minutes and then copies its files back, and a kernel is ended after 30 idle ones.
RENEW_BEFORE = 35 * 60
#: All that this plugin does on the hub: the user's own server, and what runs in it.
SCOPES = ["read:users!user", "servers!user", "access:servers!user"]
REFUSED_SECONDS = 600
_LOCK = threading.Lock()
_CACHE: Dict[str, Tuple[str, str, float]] = {}   # key -> (hub user, hub token, expires at)
#: The sign-in presented (its key: the platform's token or a ticket) -> (the hub's answer, until when).
_REFUSED: Dict[str, Tuple[str, float]] = {}


class Refused(HubError):
    """The hub does not let this person in. One that cannot be reached is a plain ``HubError``."""


def cookie_name() -> str:
    from agent_runtime import identity

    return (os.environ.get("AGENT_PLATFORM_JUPYTER_JWT_COOKIE") or identity.cookie_name()).strip()


def _key(url: str, user_id: str) -> str:
    return hashlib.sha256(f"{url}\n{user_id}".encode()).hexdigest()


def forget() -> None:
    """Drop every kept hub token and refusal (tests)."""
    with _LOCK:
        _CACHE.clear()
        _REFUSED.clear()


def presented(user) -> str:
    """What this caller can sign in at the hub with: the gateway's ticket, or their platform token."""
    return (user.ticket or user.credential) if user is not None else ""


def refused(url: str, sign_in: str, clock=time.time) -> Optional[str]:
    """What the hub answered, when it refused this very sign-in within the last ten minutes. A new
    platform token is a new sign-in, so it is tried at once."""
    with _LOCK:
        why, until = _REFUSED.get(_key(url, sign_in), ("", 0.0))
    return why if clock() < until else None


def _remember(url: str, sign_in: str, why: str, now: float) -> None:
    with _LOCK:
        for old in [k for k, (_, until) in _REFUSED.items() if until <= now]:
            del _REFUSED[old]
        _REFUSED[_key(url, sign_in)] = (why, now + REFUSED_SECONDS)


def for_caller(url: str, *, session_factory=None, clock=time.time) -> Optional[Tuple[str, str]]:
    """``(hub user name, hub API token)`` for the signed-in caller, or None when there is no
    caller or the caller came without a platform sign-in. Raises HubError when the hub refuses."""
    from agent_runtime import identity

    user = identity.current_user()
    if user is not None and user.ticket:
        return _from_the_gateway(url, user.ticket, clock())
    if user is None or not user.credential:
        return None
    return held(url, user.id, user.credential, session_factory=session_factory, clock=clock)


def _from_the_gateway(url: str, ticket: str, now: float) -> Tuple[str, str]:
    """Asked for each call and kept nowhere here: the front keeps it."""
    import requests

    front = (os.environ.get(FRONT_ENV) or "").strip().rstrip("/")
    if not front:
        raise HubError(f"the gateway signs you in to the hub, and {FRONT_ENV} does not say where it is")
    try:
        with requests.Session() as session:
            session.trust_env = False      # the front is on the internal network; no proxy, no .netrc
            answer = session.post(
                front + FRONT_PATH, data=ticket, allow_redirects=False,
                headers={"X-Iguide-Gateway-Token": (os.environ.get("AGENT_GATEWAY_TOKEN") or "").strip()},
                timeout=(10, 130))         # a first sign-in is four requests to the hub, of 30 s at most
        got = answer.json() if answer.headers.get("Content-Type", "").startswith("application/json") else {}
    except (requests.RequestException, ValueError) as exc:
        raise HubError(f"the gateway, which signs you in to the hub, did not answer ({type(exc).__name__})") from None
    why = str(got.get("error") or f"the gateway made no hub sign-in (HTTP {answer.status_code})")
    if answer.status_code == 403:
        _remember(url, ticket, why, now)
        raise Refused(why)
    if answer.status_code != 200:
        raise HubError(why)
    return str(got["user"]), str(got["token"])


def held(url: str, user_id: str, credential: str, *, session_factory=None, clock=time.time) -> Tuple[str, str]:
    """``(hub user name, hub API token)`` for the platform user ``user_id``, whose JWT is ``credential``. The
    token kept for them, or a new one."""
    key, now = _key(url, user_id), clock()
    with _LOCK:
        hit = _CACHE.get(key)
    left = hit[2] - now if hit else 0
    if hit and left > RENEW_BEFORE:
        return hit[0], hit[1]
    try:
        name, token = _sign_in(url, credential, session_factory)
    except HubError as exc:
        if hit and left > 60:       # the JWT may have ended since; what it gave is still good
            return hit[0], hit[1]
        if isinstance(exc, Refused):
            _remember(url, credential, str(exc), now)
        raise
    with _LOCK:
        for old in [k for k, (_, _, until) in _CACHE.items() if until <= now]:
            del _CACHE[old]
        _CACHE[key] = (name, token, now + TOKEN_SECONDS)
    return name, token


def _sign_in(url: str, credential: str, session_factory) -> Tuple[str, str]:
    import requests

    session = session_factory() if session_factory else requests.Session()
    host = urlsplit(url).hostname
    try:
        r = session.get(f"{url}/hub/login", cookies={cookie_name(): credential},
                        allow_redirects=False, timeout=30)
        if r.status_code >= 500:       # it is down, or not set up for the platform's token
            raise HubError(f"the hub at {host} could not sign you in (HTTP {r.status_code})")
        if r.status_code not in (200, 302) or not any(c in session.cookies for c in
                                                       ("jupyterhub-session-id", "jupyterhub-hub-login")):
            where = r.headers.get("location") or f"HTTP {r.status_code}"
            raise Refused(f"the hub at {host} did not accept the platform sign-in (it answered {where}); "
                          "sign in to the platform again, or the hub is not set up for it")
        # A hub API call made with the login cookie must look like the hub's own page: it needs the
        # session's _xsrf and a same-origin Referer. The platform's hub (4.x) sets no _xsrf at
        # login, only on a page it serves, so /hub/home is loaded first (measured: without it,
        # /hub/api/user answers 403 "'_xsrf' argument missing from GET").
        if "_xsrf" not in session.cookies:
            session.get(f"{url}/hub/home", timeout=30)
        same_origin = {"Referer": f"{url}/hub/home", "X-XSRFToken": session.cookies.get("_xsrf") or ""}
        me = session.get(f"{url}/hub/api/user", headers=same_origin, timeout=30)
        if me.status_code != 200:
            raise HubError(f"the hub at {host} signed in but would not say who as (HTTP {me.status_code})")
        name = str(me.json().get("name") or "")
        # An hour, whatever is left of the JWT (stage 362). Bounded by it, a run that began near its end
        # lost the hub before its files were copied back.
        minted = session.post(f"{url}/hub/api/users/{quote(name)}/tokens",
                              json={"note": "I-GUIDE agent", "expires_in": TOKEN_SECONDS, "scopes": SCOPES},
                              headers=same_origin, timeout=30)
        if minted.status_code not in (200, 201):
            raise HubError(f"the hub at {host} did not issue a token for {name} (HTTP {minted.status_code})")
        return name, str(minted.json()["token"])
    except requests.RequestException as exc:
        raise HubError(f"the hub at {host} could not be reached to sign in ({type(exc).__name__})") from None
