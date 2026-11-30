"""The agent's side of the model proxy (gateway G1): where its model calls go, and who they are for.

With ``AGENT_MODEL_PROXY_URL`` unset (the default) nothing here changes anything: every builder in
``executor_factory`` calls the provider directly with its own key, exactly as before.

With it set, each OpenAI-compatible client the agent builds points at the proxy instead of the
provider, at ``<proxy>/<provider>/v1``, and carries a placeholder key. The proxy
(``gateway/model_proxy``) holds the real keys, charges each call to its user's daily credit limit
as it passes, refuses calls after the turn's deadline, and records which model answered. So the
agent process needs no model key for OpenAI, Lumen or AnvilGPT. Anthropic still goes direct: its
API is not OpenAI-compatible, and G1 covers the three providers that are.

**Attribution is trusted, not proven, until G3.** The proxy learns whose call it is from two
headers this module adds (``X-Iguide-User``, ``X-Iguide-Turn``). Anything that can reach the
proxy can set them. The proxy is therefore reachable on the internal network only (loopback in
local mode, the compose network otherwise, never published), and can additionally require a
shared token (``AGENT_MODEL_PROXY_TOKEN``). G3 moves sign-in into the gateway, which then sets the
user itself and the headers stop being the agent's word.

``AGENT_MODEL_PROXY_URL=local`` starts the proxy inside this process on a loopback port, so a
laptop needs no second command and no compose. It is refused outside ``AGENT_MODE=local``: a
deployment runs the proxy as its own service, so that the keys can leave the agent's process.
"""
from __future__ import annotations

import json
import logging
import os
import threading
from typing import Any, Dict, Mapping, Optional
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

PROXY_ENV = "AGENT_MODEL_PROXY_URL"
TOKEN_ENV = "AGENT_MODEL_PROXY_TOKEN"
LOCAL = "local"

# The providers the proxy fronts, each at <proxy>/<name>/v1. "vllm" is the generic
# OpenAI-compatible default of build_default_llm (VLLM_PROXY / VLLM_API_KEY).
PROVIDERS = ("openai", "lumen", "anvilgpt", "vllm")

USER_HEADER = "X-Iguide-User"
TURN_HEADER = "X-Iguide-Turn"
TOKEN_HEADER = "X-Iguide-Proxy-Token"
# What a client sends in place of a provider key. Never a real credential: the proxy replaces it.
PLACEHOLDER_KEY = "sk-model-proxy-placeholder"
# The error type the proxy puts on every refusal it makes itself, as opposed to an error the
# provider returned, which it passes through unchanged.
REFUSAL_TYPE = "gateway_refusal"

_local_lock = threading.Lock()
_local_url: Optional[str] = None
_refused_logged = False


def _raw() -> str:
    return (os.getenv(PROXY_ENV) or "").strip()


def enabled() -> bool:
    """Whether model calls go through the proxy."""
    return proxy_url() is not None


def proxy_url() -> Optional[str]:
    """The proxy's base URL, or None for direct calls (the default)."""
    global _refused_logged
    raw = _raw()
    if raw.lower() in ("", "0", "false", "off", "no", "none"):
        return None
    if raw.lower() == LOCAL:
        mode = (os.getenv("AGENT_MODE") or "").strip().lower()
        if mode != "local":
            if not _refused_logged:
                _refused_logged = True
                logger.warning("%s=local REFUSED: an in-process proxy is for AGENT_MODE=local "
                               "only (it is %r). Model calls go direct.", PROXY_ENV,
                               mode or "unset")
            return None
        return _start_local()
    return raw.rstrip("/")


def _start_local() -> str:
    global _local_url
    with _local_lock:
        if _local_url is None:
            from gateway.model_proxy.server import start_in_thread

            _local_url = start_in_thread()
            logger.info("model proxy: in-process at %s (%s=local)", _local_url, PROXY_ENV)
        return _local_url


def route(provider: str) -> str:
    """The OpenAI-compatible base URL for ``provider`` on the proxy."""
    url = proxy_url()
    if url is None:
        raise RuntimeError(f"{PROXY_ENV} is not set")
    return f"{url}/{provider}/v1"


def endpoint(provider: str, key: Optional[str], base_url: Optional[str]) -> Dict[str, Any]:
    """``{"api_key", "base_url"}`` for a client of ``provider``: the proxy's when it is on, the
    caller's own (unchanged) when it is off."""
    if not enabled():
        return {"api_key": key, "base_url": base_url}
    return {"api_key": PLACEHOLDER_KEY, "base_url": route(provider)}


def provider_for_base(base_url: Optional[str]) -> Optional[str]:
    """Which provider a base URL on the proxy routes to, or None if it is not the proxy's."""
    url = proxy_url() if base_url else None
    if not url or not base_url:
        return None
    b, p = urlparse(str(base_url)), urlparse(url)
    if (b.scheme, b.netloc) != (p.scheme, p.netloc):
        return None
    rest = b.path[len(p.path.rstrip("/")):].strip("/").split("/")
    return rest[0] if rest and rest[0] in PROVIDERS else None


def attribution_headers() -> Dict[str, str]:
    """The headers that tell the proxy whose call this is. Empty while the proxy is off.

    Read at CALL time, in the thread making the call, from the request's identity and the turn's
    handle (both context variables), so a client built once and reused across turns still
    attributes each call to the turn that made it."""
    if not enabled():
        return {}
    headers: Dict[str, str] = {}
    try:
        from agent_runtime import identity

        user = identity.current_user_id()
        if user:
            headers[USER_HEADER] = str(user)
    except Exception:  # noqa: BLE001 - attribution must never break a model call
        pass
    try:
        from agent_runtime import turn_control

        turn = turn_control.current()
        if turn is not None:
            headers[TURN_HEADER] = turn.id
    except Exception:  # noqa: BLE001
        pass
    token = (os.getenv(TOKEN_ENV) or "").strip()
    if token:
        headers[TOKEN_HEADER] = token
    return headers


_held: Dict[str, Any] = {"at": 0.0, "providers": None}
_HELD_TTL_S = 60.0


def held_providers() -> Dict[str, bool]:
    """Which providers the proxy holds a key for (``GET /v1/providers``), cached for a minute.
    Empty when the proxy is off or does not answer, so the picker lists them as unconfigured."""
    import time

    url = proxy_url()
    if url is None:
        return {}
    now = time.monotonic()
    if _held["providers"] is not None and now - _held["at"] < _HELD_TTL_S:
        return dict(_held["providers"])
    found: Dict[str, bool] = {}
    try:
        import requests

        r = requests.get(f"{url}/v1/providers", headers=attribution_headers(), timeout=3)
        if r.status_code == 200:
            found = {str(k): bool(v) for k, v in (r.json().get("providers") or {}).items()}
    except Exception as exc:  # noqa: BLE001 - an unreachable proxy lists nothing as configured
        logger.info("model proxy did not list its providers: %s", type(exc).__name__)
    _held.update(at=now, providers=found)
    return dict(found)


def catalogue_access(provider: str, key: Optional[str],
                     base_url: Optional[str]) -> Dict[str, Any]:
    """``{"configured", "base_url", "api_key", "headers"}`` for reading ``provider``'s model list:
    through the proxy when it is on (configured = the proxy holds its key), else direct."""
    if not enabled():
        return {"configured": bool(key), "base_url": base_url, "api_key": key or "",
                "headers": {"Authorization": f"Bearer {key}"} if key else {}}
    return {"configured": bool(held_providers().get(provider)), "base_url": route(provider),
            "api_key": PLACEHOLDER_KEY,
            "headers": {"Authorization": f"Bearer {PLACEHOLDER_KEY}", **attribution_headers()}}


def meters_calls() -> bool:
    """Whether the proxy charges the calls it carries, so the turn must not charge them again."""
    return enabled()


# --- refusals -------------------------------------------------------------------------------


def _refusal_base() -> type:
    from agent_runtime.llm_timeout import LLMCallTimeout

    return LLMCallTimeout


class ModelProxyRefusal(_refusal_base()):  # type: ignore[misc]
    """The proxy refused a model call: the user is over today's limit, the turn is past its
    deadline, or the model is not one this deployment allows.

    A subclass of ``LLMCallTimeout`` on purpose. The supervisor treats that class as fatal
    (``_is_fatal_peer_error``): every other peer calls the same model through the same proxy and
    would be refused the same way, so the turn should stop trying. ``str()`` is the proxy's own
    sentence, which is written for the user."""

    def __init__(self, message: str, *, code: Optional[str] = None,
                 status: Optional[int] = None) -> None:
        super().__init__(message)
        self.code = code
        self.status = status
        self.type = REFUSAL_TYPE


def refusal_from_body(status: Optional[int], body: Any) -> Optional[ModelProxyRefusal]:
    """A :class:`ModelProxyRefusal` when ``body`` is a refusal the proxy itself made, else None."""
    data = body
    if isinstance(body, (bytes, bytearray)):
        body = body.decode("utf-8", errors="replace")
    if isinstance(body, str):
        try:
            data = json.loads(body)
        except ValueError:
            return None
    if not isinstance(data, Mapping):
        return None
    err = data.get("error") if isinstance(data.get("error"), Mapping) else data
    if not isinstance(err, Mapping) or err.get("type") != REFUSAL_TYPE:
        return None
    return ModelProxyRefusal(str(err.get("message") or "the model proxy refused this call"),
                             code=str(err.get("code") or "") or None, status=status)


def refusal_from_exception(exc: BaseException) -> Optional[ModelProxyRefusal]:
    """The refusal inside an openai ``APIStatusError`` (or our own client's error), if any."""
    if isinstance(exc, ModelProxyRefusal):
        return exc
    if not enabled():
        return None
    status = getattr(exc, "status_code", None) or getattr(exc, "status", None)
    body = getattr(exc, "body", None)
    found = refusal_from_body(status, body) if body is not None else None
    if found is None:
        response = getattr(exc, "response", None)
        try:
            found = refusal_from_body(status, response.content) if response is not None else None
        except Exception:  # noqa: BLE001
            found = None
    return found


__all__ = ["PROXY_ENV", "TOKEN_ENV", "PROVIDERS", "USER_HEADER", "TURN_HEADER", "TOKEN_HEADER",
           "PLACEHOLDER_KEY", "REFUSAL_TYPE", "enabled", "proxy_url", "route", "endpoint",
           "provider_for_base", "attribution_headers", "meters_calls", "held_providers",
           "catalogue_access", "ModelProxyRefusal",
           "refusal_from_body", "refusal_from_exception"]
