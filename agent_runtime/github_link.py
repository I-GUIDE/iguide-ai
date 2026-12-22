"""Each admin's own GitHub account for admin mode's pull requests (architecture stage 207).

Asked on 2026-12-04: "Can each admin use their own github credential to manage the assets and author
their pull requests?" Until now every pull request admin mode opened was pushed and opened with one
shared token (``AGENT_ADMIN_GITHUB_TOKEN``), so GitHub showed the same account as the author of every
change, whoever asked for it, and the token could do whatever its owner could.

With a GitHub App configured, an admin connects their own account once. The App's user-to-server
token acts as that person, and only where the App is installed and the person may act: the pull
request is theirs on GitHub, with the App named beside it, and an admin who cannot push to the
repository cannot open one through it either. The token lasts eight hours and is refreshed with a
refresh token that lasts six months, both kept encrypted at rest.

What holds it together:

- **Off unless configured.** ``AGENT_GITHUB_APP_CLIENT_ID``, ``AGENT_GITHUB_APP_CLIENT_SECRET`` and
  ``AGENT_GITHUB_LINK_KEY`` (a Fernet key) must all be set. Someone who owns the GitHub organization
  registers the App; nothing here can.
- **The token never reaches the sandbox, an argv, a log or a job record.** It is read for one push
  and one API call by the host (``admin_run.github_opener``), through ``_auth_env`` as before.
- **The return from GitHub is finished by the page, not by a redirect to the API.** GitHub sends the
  browser back to the page with ``code`` and ``state``; the page posts both with its own sign-in,
  and the state must name the same admin who started. A link that finished on a bare redirect would
  let one admin send another a sign-in URL and keep the second person's token under their own name.
- **The state is signed, not stored,** so it survives a restart and a second worker: owner, the
  return address and an expiry, under an HMAC keyed from the link key.
- **One refresh at a time per admin.** GitHub rotates the refresh token on every refresh, so two
  concurrent refreshes would leave one holding a dead token. A file lock on the record serialises
  them across workers.
- **Behind the gateway the accounts are the gateway's** (stage 359). It holds the App's secret and the link
  key, and sends an admin's account (``along``) with those of that admin's own requests that may need it. The
  agent keeps it in memory only (``take``): who they are, and a token that runs out within eight hours.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, Optional, Tuple
from urllib.parse import urlencode, urlsplit

logger = logging.getLogger(__name__)

CLIENT_ID_ENV = "AGENT_GITHUB_APP_CLIENT_ID"
CLIENT_SECRET_ENV = "AGENT_GITHUB_APP_CLIENT_SECRET"
KEY_ENV = "AGENT_GITHUB_LINK_KEY"
AUTHORIZE_URL = "https://github.com/login/oauth/authorize"
TOKEN_URL = "https://github.com/login/oauth/access_token"
API = "https://api.github.com"
STATE_SECONDS = 600
#: Refresh this long before the access token runs out, so a push started now does not outlive it.
REFRESH_MARGIN = 300


class GitHubLinkError(RuntimeError):
    pass


# --- configuration ----------------------------------------------------------------------------

def _env(name: str) -> str:
    return (os.getenv(name) or "").strip()


def unavailable_reason() -> str:
    """Why linking is off, or "" when it is configured."""
    missing = [n for n in (CLIENT_ID_ENV, CLIENT_SECRET_ENV, KEY_ENV) if not _env(n)]
    if missing:
        return ("Connecting a GitHub account needs a GitHub App registered for this deployment ("
                + ", ".join(missing) + " not set).")
    try:
        _fernet()
    except Exception:  # noqa: BLE001
        return f"{KEY_ENV} is not a valid key (a Fernet key: 32 bytes, url-safe base64)."
    return ""


def available() -> bool:
    return not unavailable_reason()


def _fernet():
    from cryptography.fernet import Fernet

    return Fernet(_env(KEY_ENV).encode())


def _state_key() -> bytes:
    return hmac.new(_env(KEY_ENV).encode(), b"github-link-state", hashlib.sha256).digest()


# --- the record ---------------------------------------------------------------------------------

def _dir() -> Path:
    from agent_runtime import file_store

    d = Path(file_store.storage_root()) / "github_links"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _path(owner: str) -> Path:
    return _dir() / (hashlib.sha256(str(owner).encode()).hexdigest()[:32] + ".json")


def _read(owner: str) -> Optional[Dict[str, Any]]:
    path = _path(owner)
    if not path.is_file():
        return None
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return record if record.get("owner") == str(owner) else None


def _write(owner: str, record: Dict[str, Any]) -> None:
    path = _path(owner)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(record), encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(path)


@contextmanager
def _locked(owner: str) -> Iterator[None]:
    import fcntl

    lock = _path(owner).with_suffix(".lock")
    with open(lock, "a+") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def _seal(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode()


def _open(value: str) -> str:
    from cryptography.fernet import InvalidToken

    try:
        return _fernet().decrypt(value.encode()).decode()
    except InvalidToken as exc:
        raise GitHubLinkError("it was kept under another key") from exc


# --- GitHub ---------------------------------------------------------------------------------------
# Module-level so a test replaces them; nothing else here talks to the network.

def _post(url: str, **kw):
    import requests

    return requests.post(url, timeout=20, **kw)


def _get(url: str, **kw):
    import requests

    return requests.get(url, timeout=20, **kw)


def _delete(url: str, **kw):
    import requests

    return requests.delete(url, timeout=20, **kw)


def _token_call(params: Dict[str, str]) -> Dict[str, Any]:
    resp = _post(TOKEN_URL, headers={"Accept": "application/json"},
                 data={"client_id": _env(CLIENT_ID_ENV), "client_secret": _env(CLIENT_SECRET_ENV),
                       **params})
    try:
        body = resp.json()
    except ValueError:
        body = {}
    if resp.status_code >= 300 or not body.get("access_token"):
        # GitHub answers a bad code with 200 and {"error": ...}; its words name no secret.
        what = body.get("error_description") or body.get("error") or f"HTTP {resp.status_code}"
        raise GitHubLinkError(f"GitHub did not issue a token: {what}")
    return body


def _sealed_tokens(body: Dict[str, Any], now: float) -> Dict[str, Any]:
    out = {"access": _seal(str(body["access_token"])),
           "access_expires": now + float(body.get("expires_in") or 28800)}
    if body.get("refresh_token"):
        out["refresh"] = _seal(str(body["refresh_token"]))
        out["refresh_expires"] = now + float(body.get("refresh_token_expires_in") or 15897600)
    return out


# --- linking ------------------------------------------------------------------------------------

def _check_return(redirect: str) -> str:
    redirect = str(redirect or "").strip()
    parts = urlsplit(redirect)
    if parts.scheme not in ("https", "http") or not parts.netloc or len(redirect) > 500:
        raise GitHubLinkError("the return address must be an http(s) URL")
    if parts.scheme == "http" and parts.hostname not in ("localhost", "127.0.0.1"):
        raise GitHubLinkError("the return address must be https outside localhost")
    return redirect


def _sign(payload: Dict[str, Any]) -> str:
    raw = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode()).decode()
    mac = hmac.new(_state_key(), raw.encode(), hashlib.sha256).hexdigest()
    return f"{raw}.{mac}"


def _unsign(state: str) -> Dict[str, Any]:
    raw, _, mac = str(state or "").partition(".")
    want = hmac.new(_state_key(), raw.encode(), hashlib.sha256).hexdigest()
    if not raw or not hmac.compare_digest(mac, want):
        raise GitHubLinkError("the sign-in could not be verified; start again")
    payload = json.loads(base64.urlsafe_b64decode(raw.encode()))
    if float(payload.get("exp") or 0) < time.time():
        raise GitHubLinkError("the sign-in took too long; start again")
    return payload


def start(owner: str, redirect: str) -> str:
    """The GitHub address that asks ``owner`` to connect their account and returns to ``redirect``."""
    reason = unavailable_reason()
    if reason:
        raise GitHubLinkError(reason)
    redirect = _check_return(redirect)
    state = _sign({"o": str(owner), "r": redirect, "exp": time.time() + STATE_SECONDS,
                   "n": secrets.token_hex(8)})
    return AUTHORIZE_URL + "?" + urlencode({"client_id": _env(CLIENT_ID_ENV), "redirect_uri": redirect,
                                            "state": state})


def finish(owner: str, code: str, state: str) -> Dict[str, Any]:
    """Exchange GitHub's ``code`` for ``owner``'s tokens and keep them; the status."""
    reason = unavailable_reason()
    if reason:
        raise GitHubLinkError(reason)
    payload = _unsign(state)
    if payload.get("o") != str(owner):
        # Started by another admin: the token would be kept under their name, not this person's.
        raise GitHubLinkError("this sign-in was started by someone else; start again from your own page")
    if not str(code or "").strip():
        raise GitHubLinkError("GitHub sent no code")
    now = time.time()
    body = _token_call({"code": str(code).strip(), "redirect_uri": payload["r"]})
    user = _get(f"{API}/user", headers={"Authorization": f"Bearer {body['access_token']}",
                                        "Accept": "application/vnd.github+json"})
    if user.status_code >= 300:
        raise GitHubLinkError(f"GitHub did not say whose account this is: HTTP {user.status_code}")
    info = user.json()
    record = {"owner": str(owner), "login": str(info.get("login") or ""), "github_id": int(info.get("id") or 0),
              "name": str(info.get("name") or ""), "linked_at": now, **_sealed_tokens(body, now)}
    with _locked(owner):
        _write(owner, record)
    logger.info("github_link: %s connected GitHub account %s", owner, record["login"])
    return status(owner)


def status(owner: str) -> Dict[str, Any]:
    """What the page shows. Never a token."""
    reason = unavailable_reason()
    record = _read(owner) if not reason else None
    out: Dict[str, Any] = {"available": not reason, "linked": bool(record)}
    if reason:
        out["reason"] = reason
    if record:
        out.update({"login": record.get("login"), "linkedAt": record.get("linked_at"),
                    "refreshExpires": record.get("refresh_expires")})
    return out


def identity(owner: str) -> Optional[Dict[str, str]]:
    """``{login, name, email}`` for ``owner``'s connected account (the email is GitHub's no-reply
    address for that account), or None."""
    record = _SENT.get(str(owner)) or (_read(owner) if available() else None)
    if not record or not record.get("login"):
        return None
    login, gid = record["login"], int(record.get("github_id") or 0)
    email = f"{gid}+{login}@users.noreply.github.com" if gid else f"{login}@users.noreply.github.com"
    return {"login": login, "name": record.get("name") or login, "email": email}


def token_for(owner: str) -> Optional[str]:
    """A live access token for ``owner``, refreshed if it is about to run out; None when they have
    not connected an account, or it can no longer be refreshed."""
    sent = _SENT.get(str(owner))
    token, until = (sent.get("token"), sent.get("until")) if sent else _live(owner) if available() else (None, 0)
    return token if token and float(until or 0) > time.time() else None


def _live(owner: str) -> Tuple[Optional[str], float]:
    """``owner``'s access token from the record, refreshed if it is about to run out, and until when it is good."""
    with _locked(owner):
        record, now = _read(owner) or {}, time.time()
        try:
            if float(record.get("access_expires") or 0) - REFRESH_MARGIN <= now:
                if not record.get("refresh") or float(record.get("refresh_expires") or 0) <= now:
                    return None, 0
                body = _token_call({"grant_type": "refresh_token", "refresh_token": _open(record["refresh"])})
                record.update(_sealed_tokens(body, now))
                _write(owner, record)
            return _open(record["access"]), float(record["access_expires"])
        except (GitHubLinkError, OSError) as exc:        # refused, no answer, or the link key was changed
            logger.warning("github_link: %s's GitHub account could not be used: %s", owner, exc)
            return None, 0


# --- behind the gateway (stage 359) ---------------------------------------------------------------

#: What the gateway sent of each admin's account. In memory only, so a restart forgets it until their next request.
_SENT: Dict[str, Dict[str, Any]] = {}


def along(owner: str) -> Optional[Dict[str, Any]]:
    """The gateway's side: what goes with ``owner``'s request, their account and a live token for it. None when
    they have connected none."""
    record = _read(owner)
    if not record:
        return None
    token, until = _live(owner)
    return {**{k: record.get(k) for k in ("login", "name", "github_id")}, "token": token, "until": until}


def take(owner: str, account: Optional[Dict[str, Any]]) -> None:
    """The agent's side: keep what came with ``owner``'s request, or forget them when nothing is connected."""
    if account:
        _SENT[str(owner)] = dict(account)
    else:
        _SENT.pop(str(owner), None)


def unlink(owner: str) -> Dict[str, Any]:
    """Forget ``owner``'s account, and ask GitHub to revoke the token (best effort)."""
    with _locked(owner):
        record = _read(owner)
        if record and available():
            try:
                _delete(f"{API}/applications/{_env(CLIENT_ID_ENV)}/token",
                        auth=(_env(CLIENT_ID_ENV), _env(CLIENT_SECRET_ENV)),
                        json={"access_token": _open(record["access"])},
                        headers={"Accept": "application/vnd.github+json"})
            except Exception:  # noqa: BLE001 - forgetting it here does not depend on GitHub
                logger.warning("github_link: revoking %s's token failed", owner)
        _path(owner).unlink(missing_ok=True)
    return status(owner)


__all__ = ["CLIENT_ID_ENV", "CLIENT_SECRET_ENV", "KEY_ENV", "GitHubLinkError", "along", "available", "finish",
           "identity", "start", "status", "take", "token_for", "unavailable_reason", "unlink"]
