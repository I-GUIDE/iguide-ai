"""Where each provider's calls really go, and with which key.

Read from the same variables ``executor_factory.build_llm`` reads when the proxy is off, so moving
a deployment onto the proxy moves its keys from the agent's environment to the gateway's and
changes nothing else:

=========  =====================================================  ==============================
provider   upstream base                                          key
=========  =====================================================  ==============================
openai     ``OPENAI_BASE_URL`` or https://api.openai.com/v1       ``OPENAI_KEY``/``OPENAI_API_KEY``
lumen      ``LUMEN_URL`` or Lumen's default                       ``LUMEN_API_KEY``
anvilgpt   ``ANVILGPT_URL`` (normalised to its ``/api`` base)     ``ANVILGPT_KEY``
vllm       ``VLLM_PROXY``                                         ``VLLM_API_KEY`` or ``OPENAI_KEY``
=========  =====================================================  ==============================
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Dict, Optional

OPENAI_DEFAULT_URL = "https://api.openai.com/v1"
LUMEN_DEFAULT_URL = "https://lumen.ncsa.illinois.edu/v1"
ANVILGPT_DEFAULT_URL = "https://anvilgpt.rcac.purdue.edu/api/chat/completions"


@dataclass(frozen=True)
class Upstream:
    provider: str
    base_url: Optional[str]
    key: Optional[str]
    key_env: str

    @property
    def configured(self) -> bool:
        return bool(self.base_url and self.key)


def _normalize(url: Optional[str]) -> Optional[str]:
    from agent_runtime.executor_factory import normalize_openai_base_url

    return normalize_openai_base_url(url)


def upstream(provider: str) -> Optional[Upstream]:
    """The upstream for ``provider``, or None for a provider the proxy does not front."""
    if provider == "openai":
        return Upstream("openai", _normalize(os.getenv("OPENAI_BASE_URL")) or OPENAI_DEFAULT_URL,
                        os.getenv("OPENAI_KEY") or os.getenv("OPENAI_API_KEY"), "OPENAI_KEY")
    if provider == "lumen":
        return Upstream("lumen", _normalize(os.getenv("LUMEN_URL") or LUMEN_DEFAULT_URL),
                        os.getenv("LUMEN_API_KEY"), "LUMEN_API_KEY")
    if provider == "anvilgpt":
        return Upstream("anvilgpt", _normalize(os.getenv("ANVILGPT_URL") or ANVILGPT_DEFAULT_URL),
                        os.getenv("ANVILGPT_KEY"), "ANVILGPT_KEY")
    if provider == "vllm":
        return Upstream("vllm", _normalize(os.getenv("VLLM_PROXY")),
                        os.getenv("VLLM_API_KEY") or os.getenv("OPENAI_KEY"), "VLLM_API_KEY")
    return None


def configured() -> Dict[str, bool]:
    """Which providers this proxy holds a key for. Names only, never a value."""
    from agent_runtime.model_proxy import PROVIDERS

    return {p: bool((upstream(p) or Upstream(p, None, None, "")).configured) for p in PROVIDERS}
