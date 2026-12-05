"""Reaching the platform's JupyterHub as each signed-in user (stage 193.7).

The I-GUIDE platform's hub signs users in with the platform's own JWT (CILogon, then the platform),
through a JWT authenticator: measured on jupyter.i-guide.io, ``/hub/login`` with no token
redirects to the platform's sign-in page, as ``jupyterhub-jwtauthenticator-v2`` does with
``auth_url``. The agent already receives that same JWT from each caller in token mode (the
``jwt-access-token`` cookie on ``.i-guide.io``), so it can sign in to the hub AS the caller:

1. ``GET /hub/login`` with the caller's JWT in the cookie the hub reads; the hub answers with its
   own session cookies, or redirects to the platform's sign-in when it refuses the token;
2. ``GET /hub/api/user`` with that session says who the hub thinks this is;
3. ``POST /hub/api/users/<name>/tokens`` (with the session's ``_xsrf``) mints an API token scoped
   to that user's own server, for at most an hour and never past the JWT's own expiry.

The hub token is kept in this process only, per hub and per platform user, until shortly before it
expires. No secret is configured for this: ``AGENT_PLATFORM_JUPYTER_AUTH=jwt`` with
``AGENT_PLATFORM_JUPYTER_URL``. The JWT is sent only to that host, and never appears in a result,
an error or a log line.
"""
from __future__ import annotations

import hashlib
import threading
import time
from typing import Dict, Optional, Tuple
from urllib.parse import quote, urlsplit

from .hub import HubError

TOKEN_SECONDS = 3600           # the most a minted hub token lives
RENEW_BEFORE = 120             # renewed this long before it would expire
_LOCK = threading.Lock()
_CACHE: Dict[str, Tuple[str, str, float]] = {}   # key -> (hub user, hub token, expires at)


def _expiry(jwt_token: str) -> Optional[float]:
    """The JWT's own ``exp``, read without verifying (the hub verifies; this only bounds the hub
    token's life)."""
    try:
        import jwt

        exp = jwt.decode(jwt_token, options={"verify_signature": False}).get("exp")
        return float(exp) if exp else None
    except Exception:  # noqa: BLE001 - an unreadable token is the hub's to refuse
        return None


def cookie_name() -> str:
    import os

    from agent_runtime import identity

    return (os.environ.get("AGENT_PLATFORM_JUPYTER_JWT_COOKIE") or identity.cookie_name()).strip()


def _key(url: str, user_id: str) -> str:
    return hashlib.sha256(f"{url}\n{user_id}".encode()).hexdigest()


def forget() -> None:
    """Drop every kept hub token (tests, and a hub that refused one)."""
    with _LOCK:
        _CACHE.clear()


def for_caller(url: str, *, session_factory=None, clock=time.time) -> Optional[Tuple[str, str]]:
    """``(hub user name, hub API token)`` for the signed-in caller, or None when there is no
    caller or the caller came without a platform token. Raises HubError when the hub refuses."""
    from agent_runtime import identity

    user = identity.current_user()
    credential = getattr(user, "credential", "") if user else ""
    if not credential:
        return None
    key = _key(url, user.id)
    now = clock()
    with _LOCK:
        hit = _CACHE.get(key)
    if hit and hit[2] - RENEW_BEFORE > now:
        return hit[0], hit[1]
    name, token, expires = _sign_in(url, credential, session_factory, now)
    with _LOCK:
        _CACHE[key] = (name, token, expires)
    return name, token


def _sign_in(url: str, credential: str, session_factory, now: float) -> Tuple[str, str, float]:
    import requests

    session = session_factory() if session_factory else requests.Session()
    host = urlsplit(url).hostname
    try:
        r = session.get(f"{url}/hub/login", cookies={cookie_name(): credential},
                        allow_redirects=False, timeout=30)
        if r.status_code not in (200, 302) or not any(c in session.cookies for c in
                                                       ("jupyterhub-session-id", "jupyterhub-hub-login")):
            where = r.headers.get("location") or f"HTTP {r.status_code}"
            raise HubError(f"the hub at {host} did not accept the platform sign-in (it answered {where}); "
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
        jwt_left = (_expiry(credential) or now + TOKEN_SECONDS) - now
        life = int(max(300, min(TOKEN_SECONDS, jwt_left)))
        minted = session.post(f"{url}/hub/api/users/{quote(name)}/tokens",
                              json={"note": "I-GUIDE agent", "expires_in": life},
                              headers=same_origin, timeout=30)
        if minted.status_code not in (200, 201):
            raise HubError(f"the hub at {host} did not issue a token for {name} (HTTP {minted.status_code})")
        return name, str(minted.json()["token"]), now + life
    except requests.RequestException as exc:
        raise HubError(f"the hub at {host} could not be reached to sign in ({type(exc).__name__})") from None
