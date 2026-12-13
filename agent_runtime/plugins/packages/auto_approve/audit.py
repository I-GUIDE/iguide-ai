"""A second model's read of a command the rules could not place (stage 329). Off unless the
deployment names a model in ``AGENT_AUTO_APPROVE_AUDIT_MODEL`` (and, when it is not the default
provider's, ``AGENT_AUTO_APPROVE_AUDIT_PROVIDER``).

It sees the command and the folder, nothing of the conversation: what steered the agent into the
command (a page it read, a file it opened) is not there to steer the judge too. It is asked only
about a command the rules left ``UNKNOWN``, and only its "reads only" can change anything. A rule
that holds a command is never put to it, and an answer it does not give clearly, in time, is a
no. An auditing model is the agent's kind of grader, and AGENTS.md's point stands: it misses what
shares its premise. That is why it decides only the middle the rules cannot.
"""
from __future__ import annotations

import concurrent.futures
import json
import logging
import os
import re
from typing import Any, Optional, Tuple

logger = logging.getLogger(__name__)

#: How long the judge has. A judge that does not answer is a no, and the user is asked.
SECONDS = 30
#: A command longer than this is the user's to read, not the judge's.
MAX_CHARS = 600

PROMPT = """You check one shell command before it runs on a user's JupyterHub server, as that \
user, in their home directory. Decide whether the command ONLY READS.

It only reads if, whatever the files contain, it cannot: create, change, move or delete any file \
or directory; change permissions; use the network; install or remove anything; start, stop or \
schedule a process; run code or another program (a shell, an interpreter, an editor, xargs, \
-exec); or print keys, tokens, passwords or environment variables.

If you are not sure, it does not only read.

Answer with one JSON object and nothing else: {"reads_only": true or false, "why": "<at most \
twelve words>"}"""


def configured() -> bool:
    return bool(os.environ.get("AGENT_AUTO_APPROVE_AUDIT_MODEL", "").strip())


def model_name() -> str:
    return os.environ.get("AGENT_AUTO_APPROVE_AUDIT_MODEL", "").strip()


def _ask(command: str, folder: str) -> str:
    from langchain_core.messages import HumanMessage, SystemMessage

    from agent_runtime.executor_factory import build_llm

    provider = os.environ.get("AGENT_AUTO_APPROVE_AUDIT_PROVIDER", "").strip() or None
    llm = build_llm(provider=provider, model=model_name())
    reply = llm.invoke([SystemMessage(content=PROMPT),
                        HumanMessage(content=json.dumps({"command": command, "folder": folder}))])
    content = getattr(reply, "content", reply)
    if isinstance(content, list):
        content = "".join(str(p.get("text", "")) if isinstance(p, dict) else str(p) for p in content)
    return str(content or "")


def _verdict(text: str) -> Tuple[bool, str]:
    found = re.search(r"\{.*\}", text, re.DOTALL)
    try:
        got = json.loads(found.group(0)) if found else None
    except ValueError:
        got = None
    if not isinstance(got, dict) or not isinstance(got.get("reads_only"), bool):
        return False, "the auditing model gave no clear answer"
    why = " ".join(str(got.get("why") or "").split())[:160]
    return got["reads_only"], why


def judge(command: str, folder: str) -> Optional[Tuple[bool, str]]:
    """``(reads_only, why)`` from the auditing model, or None when none is configured. Never
    raises: a failure is ``(False, why)``."""
    if not configured():
        return None
    if len(command) > MAX_CHARS:
        return False, f"it is longer than the {MAX_CHARS} characters the auditing model reads"
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="auto-approve-audit")
    try:
        import contextvars

        ctx = contextvars.copy_context()   # the model proxy reads the caller from context
        text = pool.submit(ctx.run, _ask, command, folder).result(timeout=SECONDS)
    except concurrent.futures.TimeoutError:
        return False, f"the auditing model did not answer in {SECONDS} s"
    except Exception as exc:  # noqa: BLE001 - a judge that fails says no
        logger.warning("auto_approve: the auditing model failed: %s", exc)
        return False, "the auditing model could not be asked"
    finally:
        pool.shutdown(wait=False)
    return _verdict(text)
