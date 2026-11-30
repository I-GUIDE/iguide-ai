"""Which (provider, model) a call may use, and the request body the provider is sent.

The agent applies the same rules when it builds a client (``executor_factory.build_llm``). The
proxy applies them again because it is where the key is, so a client that skipped ``build_llm``
still meets them:

* **Lumen is offered in dev and local mode only** (``lumen_offered``): every call spends the
  coins of whoever created the key. The operator's own process default
  (``AGENT_LLM_PROVIDER=lumen`` with ``LUMEN_MODEL``) is allowed in any mode, as ``build_llm``
  allows it.
* **Demo mode pins the answering model** (``DEMO_MODEL_PROVIDER`` / ``DEMO_MODEL``). The process
  default stays allowed too: the agent's helpers (the decider, the audit, the code review) call
  ``build_default_llm`` whatever the request picked, in demo mode as in any other.
* **reasoning_effort** is sent to OpenAI only as ``resolve_effort`` allows it with tools bound,
  and never to Lumen, AnvilGPT or a vLLM server, exactly as ``build_llm`` sends it.

The rules are read from ``executor_factory`` rather than restated, so the two cannot drift.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Dict, Optional, Set, Tuple

# Restated from api/server.py, which owns the demo pin and which the gateway does not import (it
# is the agent's HTTP layer). test_model_proxy.py holds the two equal.
DEMO_PROVIDER_DEFAULT = "openai"
DEMO_MODEL_DEFAULT = "gpt-5.6-luna"


@dataclass(frozen=True)
class Verdict:
    allowed: bool
    code: str = ""
    message: str = ""


def demo_pin() -> Tuple[str, str]:
    return (str(os.getenv("DEMO_MODEL_PROVIDER") or DEMO_PROVIDER_DEFAULT).strip().lower(),
            str(os.getenv("DEMO_MODEL") or DEMO_MODEL_DEFAULT).strip())


def process_defaults() -> Set[Tuple[str, str]]:
    """The (provider, model) pairs the agent's own default builders can produce, read from the
    environment alone (no network): the process default, the Lumen failover's fallback, and the
    model ``provider='openai'`` gets when it names none."""
    from agent_runtime import executor_factory as ef

    out: Set[Tuple[str, str]] = set()
    chosen = (os.getenv("AGENT_LLM_PROVIDER") or "").strip().lower()
    if chosen == "anvilgpt":
        out.add(("anvilgpt", os.getenv("ANVILGPT_MODEL") or "qwen3.8:27b"))
    elif chosen == "lumen":
        out.add(("lumen", os.getenv("LUMEN_MODEL") or ef._LUMEN_DEFAULT_MODEL))
        try:
            from agent_runtime import lumen_failover

            fb = lumen_failover.fallback()
            out.add((fb["provider"].lower(), fb["model"]))
        except Exception:  # noqa: BLE001 - the fallback is an addition, never a requirement
            pass
    generic = (os.getenv("VLLM_MODEL") or os.getenv("OPENAI_CHAT_MODEL")
               or os.getenv("OPENAI_MODEL") or "Qwen/Qwen3.5-9B")
    out.add(("vllm" if os.getenv("VLLM_PROXY") else "openai", generic))
    out.add(("openai", os.getenv("OPENAI_CHAT_MODEL") or os.getenv("OPENAI_MODEL")
             or ef.DEFAULT_OPENAI_MODEL))
    return out


def check(provider: str, model: str) -> Verdict:
    """Whether ``model`` on ``provider`` may be called through this proxy now."""
    from agent_runtime import deployment_mode
    from agent_runtime.executor_factory import lumen_offered

    pair = (provider, model)
    defaults = process_defaults()
    if provider == "lumen" and not lumen_offered() and pair not in defaults:
        return Verdict(False, "model_not_allowed",
                       f"The model {model} on NCSA Lumen is offered in dev and local mode only: "
                       "its calls spend the Lumen coins of whoever created the key. Pick "
                       "another model.")
    try:
        demo = deployment_mode.is_demo()
    except Exception:  # noqa: BLE001 - an unknown mode is reported where it is read
        demo = False
    if demo and pair != demo_pin() and pair not in defaults:
        prov, pinned = demo_pin()
        return Verdict(False, "model_not_allowed",
                       f"This demo answers with {pinned} ({prov}) only; {model} is not offered "
                       "here.")
    return Verdict(True)


def prepare_body(provider: str, body: Dict[str, Any]) -> Tuple[Dict[str, Any], Optional[str]]:
    """The body to send upstream, and the reasoning_effort it carries (None when none is sent).

    A streamed call asks for the usage chunk, because the charge is computed from it."""
    from agent_runtime.executor_factory import resolve_effort

    out = dict(body)
    asked = out.pop("reasoning_effort", None)
    effort: Optional[str] = None
    if provider == "openai":
        effort = resolve_effort(str(out.get("model") or ""), asked if isinstance(asked, str)
                                else None)
        if effort:
            out["reasoning_effort"] = effort
    if out.get("stream"):
        opts = dict(out.get("stream_options") or {})
        opts["include_usage"] = True
        out["stream_options"] = opts
    return out, effort
