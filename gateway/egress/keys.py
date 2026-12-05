"""Users' keys, added to their code's requests by the egress proxy (plugin-system-plan.md,
"Per-user compute environment", step 4; architecture stage 294).

A key a user saves for a host (a Census API key, a Planetary Computer subscription key) never enters
their code's container. The proxy decrypts that host's HTTPS traffic for that user's runs only, and
adds the key to each request: as a header (``Authorization: Bearer …``, ``X-Api-Key``, …) or as a
query parameter (``?key=…``, as the Census API takes it). Over plain HTTP a key is never added.

**Sealed at rest, opened only in the proxy.** The agent stores a key sealed to the proxy's public
key (``AGENT_CODE_EXEC_EGRESS_KEYS_PUBLIC``) the moment the user submits it, and never stores or logs
it in the clear. The run's profile carries the sealed form. Only the proxy holds the private key
(``AGENT_CODE_EXEC_EGRESS_KEYS_PRIVATE``) and opens it, per request, inside its helper. The seal is
X25519 with an ephemeral key, HKDF-SHA256, and AES-GCM, with the host as associated data, so a sealed
key copied to another host's entry does not open.

``python -m gateway.egress.keys`` prints a new key pair for a deployment: the public half for the
agent (and the code execution service), the private half for the proxy only.

**What it cannot stop.** A server that echoes a request's headers or URL back hands the key to the
code that made the request. A GET-only profile (``get_only``) narrows what such code can send on;
it does not hide the key from a server that reflects it.
"""
from __future__ import annotations

import base64
import os
import re
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

PUBLIC_ENV = "AGENT_CODE_EXEC_EGRESS_KEYS_PUBLIC"
PRIVATE_ENV = "AGENT_CODE_EXEC_EGRESS_KEYS_PRIVATE"
CA_ENV = "AGENT_CODE_EXEC_EGRESS_CA"          # the proxy's CA certificate (public), as runs trust it

#: The headers a key may be sent in. Squid adds a header named in its configuration, so the set is
#: fixed; each has its own note name (``iguide_h<index>_``) in ``policy.squid_conf``. The name ends
#: in an underscore because Squid 6 warns about any other helper annotation, and its warning prints
#: the annotation, key and all, to cache.log (measured, stage 294).
KEY_HEADERS: Tuple[str, ...] = ("Authorization", "X-Api-Key", "Ocp-Apim-Subscription-Key",
                                "X-Auth-Token")
PREFIXES: Tuple[str, ...] = ("", "Bearer", "Token", "Key", "ApiKey")
MAX_KEYS = 10
MAX_KEY_CHARS = 2048
_INFO = b"iguide-egress-key v1"
_PARAM = re.compile(r"^[A-Za-z0-9_.-]{1,40}$")
_VALUE = re.compile(r"^[\x21-\x7e]+$")       # printable ASCII, no spaces or control characters


class KeyError_(ValueError):
    pass


def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64d(text: str) -> bytes:
    text = str(text or "").strip()
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def new_pair() -> Tuple[str, str]:
    """``(public, private)``, each the raw 32 bytes in URL-safe base64."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

    private = X25519PrivateKey.generate()
    raw = serialization.Encoding.Raw
    return (_b64e(private.public_key().public_bytes(raw, serialization.PublicFormat.Raw)),
            _b64e(private.private_bytes(raw, serialization.PrivateFormat.Raw,
                                        serialization.NoEncryption())))


def public_key() -> Optional[str]:
    raw = (os.getenv(PUBLIC_ENV) or "").strip()
    return raw or None


def _derive(shared: bytes, salt: bytes) -> bytes:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF

    return HKDF(algorithm=hashes.SHA256(), length=32, salt=salt, info=_INFO).derive(shared)


def seal(value: str, host: str, public: Optional[str] = None) -> str:
    """The key sealed to the proxy, bound to ``host``. Raises ``KeyError_`` without a public key."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    public = public or public_key()
    if not public:
        raise KeyError_(f"this deployment does not add keys to code's requests ({PUBLIC_ENV} is unset)")
    recipient = X25519PublicKey.from_public_bytes(_b64d(public))
    ephemeral = X25519PrivateKey.generate()
    eph_pub = ephemeral.public_key().public_bytes(serialization.Encoding.Raw,
                                                  serialization.PublicFormat.Raw)
    key = _derive(ephemeral.exchange(recipient), eph_pub)
    nonce = os.urandom(12)
    sealed = AESGCM(key).encrypt(nonce, value.encode("utf-8"), host.encode("utf-8"))
    return _b64e(eph_pub + nonce + sealed)


def open_sealed(sealed: str, host: str, private: Optional[str] = None) -> Optional[str]:
    """The key, or None when it does not open (another host, another deployment's key, damage)."""
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    private = private or (os.getenv(PRIVATE_ENV) or "").strip()
    if not private or not sealed:
        return None
    try:
        raw = _b64d(sealed)
        eph_pub, nonce, body = raw[:32], raw[32:44], raw[44:]
        mine = X25519PrivateKey.from_private_bytes(_b64d(private))
        key = _derive(mine.exchange(X25519PublicKey.from_public_bytes(eph_pub)), eph_pub)
        return AESGCM(key).decrypt(nonce, body, host.encode("utf-8")).decode("utf-8")
    except Exception:  # noqa: BLE001 - any failure is "does not open"
        return None


def check_value(value: Any) -> str:
    value = str(value or "").strip()
    if not value:
        raise KeyError_("the key is empty")
    if len(value) > MAX_KEY_CHARS:
        raise KeyError_(f"a key is at most {MAX_KEY_CHARS} characters")
    if not _VALUE.match(value):
        raise KeyError_("a key is printable ASCII with no spaces")
    return value


def clean_entry(raw: Any) -> Optional[Dict[str, Any]]:
    """A key entry as a profile or a record may hold it (sealed, never the value), or None.

    ``{host, header, prefix, sealed}`` sends it as a header; ``{host, param, sealed}`` as a query
    parameter. The host is one exact name: a key never goes to a whole domain."""
    if not isinstance(raw, dict):
        return None
    host = str(raw.get("host") or "").strip().lower()
    if not re.fullmatch(r"(?=.{1,253}$)(?!-)[a-z0-9-]{1,63}(?<!-)(\.(?!-)[a-z0-9-]{1,63}(?<!-))+",
                        host) or re.fullmatch(r"[0-9.]+", host):
        return None                              # a name, never an address
    sealed = str(raw.get("sealed") or "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{60,4096}", sealed):
        return None
    if raw.get("param"):
        param = str(raw["param"])
        return {"host": host, "param": param, "sealed": sealed} if _PARAM.match(param) else None
    header = str(raw.get("header") or "Authorization")
    prefix = str(raw.get("prefix") or "")
    if header not in KEY_HEADERS or prefix not in PREFIXES:
        return None
    return {"host": host, "header": header, "prefix": prefix, "sealed": sealed}


def clean_entries(raw: Any) -> Optional[List[Dict[str, Any]]]:
    if raw in (None, []):
        return []
    if not isinstance(raw, list) or len(raw) > MAX_KEYS:
        return None
    out = [clean_entry(e) for e in raw]
    if any(e is None for e in out) or len({e["host"] for e in out}) != len(out):
        return None
    return out


def entry_for(entries: List[Dict[str, Any]], host: str) -> Optional[Dict[str, Any]]:
    host = (host or "").lower().rstrip(".")
    return next((e for e in entries if e["host"] == host), None)


def injection(url: str, entries: List[Dict[str, Any]],
              private: Optional[str] = None) -> Dict[str, str]:
    """What the proxy adds to one decrypted request: ``{"rewrite-url": …}`` for a query
    parameter, ``{"iguide_h<i>_": value}`` for a header, or ``{}``. Only over HTTPS, only for the
    exact host the key was saved for, and only when the key opens."""
    parts = urlsplit(url or "")
    if parts.scheme != "https" or not parts.hostname:
        return {}
    entry = entry_for(entries, parts.hostname)
    if entry is None:
        return {}
    value = open_sealed(entry["sealed"], entry["host"], private)
    if not value:
        return {}
    if entry.get("param"):
        query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
                 if k != entry["param"]]
        query.append((entry["param"], value))
        return {"rewrite-url": urlunsplit(parts._replace(query=urlencode(query)))}
    index = KEY_HEADERS.index(entry["header"])
    return {f"iguide_h{index}_": f"{entry['prefix']} {value}".strip()}


def main() -> None:
    public, private = new_pair()
    print(f"{PUBLIC_ENV}={public}")
    print(f"{PRIVATE_ENV}={private}")
    print("# The public half goes to the agent and the code execution service; the private half "
          "to the egress proxy only. Losing the private half makes every saved key unreadable.")


if __name__ == "__main__":
    main()
