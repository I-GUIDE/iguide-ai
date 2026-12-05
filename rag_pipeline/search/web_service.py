"""Web search and page reads made by the gateway's fetch proxy (architecture stage 290).

Off unless ``AGENT_WEB_SERVICE_URL`` names the proxy (``http://fetch-proxy:5059`` in compose). Then
``web.run_web_search`` asks it to run each provider (``POST /v1/web/search``) and
``web_fetch.fetch_and_extract`` asks it for each page (``POST /v1/web/fetch``). Everything else stays
here: the turn's budget, the URL allowlist the citations are checked against, dedupe and filtering,
extraction, the cache. The proxy applies web_fetch's own guard from ITS environment and records each
search and page read by user digest and turn, so the gateway holds the record of what a turn read on
the web, not the agent's account of it.

Attribution and the shared token are the fetch proxy's (``public_data_tools._ServiceSession``): the
model proxy's user and turn headers, and ``AGENT_PUBLIC_FETCH_SERVICE_TOKEN``.
"""
from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional, Tuple

from . import web_utils as WU

SERVICE_ENV = "AGENT_WEB_SERVICE_URL"
_ERROR_READ_BYTES = 8192


def service_url() -> Optional[str]:
    raw = (os.getenv(SERVICE_ENV) or "").strip().rstrip("/")
    return raw or None


def _post(url: str, **kwargs: Any) -> Any:
    import requests

    session = requests.Session()
    session.trust_env = False          # the proxy is reached directly, never through HTTP_PROXY
    return session.post(url, **kwargs)


def _headers() -> Dict[str, str]:
    from agent_runtime import public_data_tools as pdt

    return pdt._ServiceSession("")._headers()


class ServiceError(RuntimeError):
    """A failure the proxy reported. ``status`` is the provider's own HTTP status when it gave one,
    so the provider chain rests a provider the proxy saw refuse, as it would have here."""

    def __init__(self, message: str, status: Optional[int] = None):
        super().__init__(message)
        self.status = status


def _error_of(resp: Any) -> Tuple[str, Optional[int]]:
    try:
        body = json.loads(b"".join(resp.iter_content(_ERROR_READ_BYTES)))
        status = body.get("status")
        return str(body.get("error")), int(status) if isinstance(status, int) else None
    except Exception:  # noqa: BLE001
        return f"the fetch proxy refused it (HTTP {resp.status_code})", None
    finally:
        resp.close()


def search(provider: str, query: str, *, limit: int, recency_days: Optional[int]) -> List[WU.WebHit]:
    """One provider's results, run at the proxy. Raises ``ServiceError`` as the provider would."""
    base = service_url()
    resp = _post(f"{base}/v1/web/search", headers=_headers(), timeout=(5, WU.web_timeout() + 30),
                 json={"provider": provider, "query": query, "limit": limit, "recency_days": recency_days})
    if resp.status_code != 200:
        message, status = _error_of(resp)
        raise ServiceError(message, status)
    hits = []
    for row in (resp.json() or {}).get("hits") or []:
        if isinstance(row, dict) and row.get("url"):
            hits.append(WU.WebHit(url=str(row["url"]), title=str(row.get("title") or ""),
                                  snippet=str(row.get("snippet") or ""),
                                  provider=str(row.get("provider") or provider),
                                  published=row.get("published"), rank=int(row.get("rank") or 0)))
    return hits


def get_page(url: str) -> Tuple[Any, str]:
    """``web_fetch._http_get`` through the proxy: the final response after its redirects, and its
    URL. A refusal the proxy makes itself raises ``web_fetch.BlockedURL`` with its words."""
    from agent_runtime import public_data_tools as pdt

    from .web_fetch import BlockedURL

    resp = _post(f"{service_url()}/v1/web/fetch", json={"url": url}, headers=_headers(), stream=True,
                 timeout=(5, WU.web_timeout() + 30))
    if resp.headers.get(pdt.REFUSED_HEADER):
        status = resp.status_code
        message, _ = _error_of(resp)
        # 403 is the guard's refusal; anything else (a turn's cap, an unreachable host) is not a
        # blocked URL and reads as a failed fetch.
        raise BlockedURL(message) if status == 403 else ServiceError(message)
    return resp, str(resp.headers.get(pdt.FINAL_URL_HEADER) or url)


__all__ = ["SERVICE_ENV", "service_url", "search", "get_page", "ServiceError"]
