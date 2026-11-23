"""The gateway for the DeepSeek Harness (dsh) proof: what ``api/server.py`` would become.

It keeps everything dsh does not have: who the caller is, which conversation is theirs, and the
delivery contract (``map_layer`` events and the Downloads rule). dsh runs the loop, behind it,
reached only through the Python SDK; users never talk to dsh.

One turn:

1. The caller's conversation key is ``thread_scope.scoped(threadId)`` under the caller's identity,
   exactly as the chat service computes it today (S9.15). The dsh session id is a digest of that
   key, so two users sending the same ``threadId`` land in two dsh sessions.
2. The gateway binds that session id to the user and key on the tool server, with ITS token, and
   opens a turn there with the query (the verifier reads it).
3. It sends the query to dsh and reads the notification stream. A ``tool/result`` makes it read
   the tool server's record for that call and emit the call's ``map_layer`` descriptors and
   download objects, so layers reach the client as tools finish, as they do now.
4. The final answer, the layers, the downloads and the turn's metrics come back as one dict.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

HERE = Path(__file__).resolve().parent
PATCHES = (HERE / "dsh" / "lumen.cordis.yml", HERE / "dsh" / "slim.cordis.yml",
           HERE / "dsh" / "iguide.cordis.yml")

Emit = Callable[[str, Dict[str, Any]], None]


def analysis_persona_text() -> str:
    """The analyze peer's own system prompt, made true for a single loop.

    Two sentences of ``ANALYSIS_WORKFLOW_PROMPT`` describe the supervisor around the peer and are
    false in a single loop: there is no ``request_capability`` to call, and no later step writes
    the user's answer — the loop's last message IS the answer. Those two are rewritten; the rest
    is used verbatim, so a difference in behaviour is the loop's, not the prompt's. Both single
    loops in this proof (dsh, and python_loop.py) use exactly this text.
    """
    from agent_runtime.supervisor.graph import ANALYSIS_WORKFLOW_PROMPT

    text = ANALYSIS_WORKFLOW_PROMPT
    text = text.replace(
        "Report the concrete results/artifacts you produced; a separate step composes the final "
        "user-facing answer.",
        "Your final message is the answer the user reads: report the concrete results and "
        "artifacts you produced.")
    marker = " If you need evidence from the knowledge base, prior results, or another capability"
    if marker in text:
        head, tail = text.split(marker, 1)
        text = head + (tail.split("re-run you.", 1)[1] if "re-run you." in tail else "")
    return text


def analysis_persona_patch(directory: Path) -> Path:
    """A dsh patch layer whose persona is :func:`analysis_persona_text`."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "analysis-persona.cordis.yml"
    # JSON is YAML: the prompt's quotes, colons and backticks need no escaping rules of our own.
    path.write_text("- id: system-prompt\n  config:\n    personaPrefix: "
                    + json.dumps(analysis_persona_text()) + "\n")
    return path


def session_id_for(thread_key: str) -> str:
    """The dsh session id for one scoped conversation key. Stable, and opaque on purpose: a key
    can carry a user digest, and a session id appears in dsh's file names and logs."""
    return "ig-" + hashlib.sha256(thread_key.encode("utf-8")).hexdigest()[:32]


def harvest_downloads(obj: Any, out: Optional[Dict[str, Dict[str, Any]]] = None) -> Dict[str, Dict[str, Any]]:
    """Every object carrying a ``download_url`` plus a ``file_id`` or ``filename`` — the rule the
    map UI's ``collectDownloads`` applies to the whole payload (CLAUDE.md, delivery contract)."""
    out = {} if out is None else out
    if isinstance(obj, str):
        try:
            obj = json.loads(obj)
        except ValueError:
            return out
    if isinstance(obj, dict):
        if obj.get("download_url") and (obj.get("file_id") or obj.get("filename")):
            key = str(obj.get("file_id") or obj.get("download_url"))
            out.setdefault(key, {k: obj.get(k) for k in ("file_id", "filename", "download_url")})
        for v in obj.values():
            harvest_downloads(v, out)
    elif isinstance(obj, list):
        for v in obj:
            harvest_downloads(v, out)
    return out


@dataclass
class TurnResult:
    answer: str
    finish_reason: Optional[str]
    map_layers: List[Dict[str, Any]] = field(default_factory=list)
    downloads: List[Dict[str, Any]] = field(default_factory=list)
    tool_calls: List[Dict[str, Any]] = field(default_factory=list)
    steps: int = 0
    verify_steers: int = 0
    llm_requests: int = 0
    input_tokens: int = 0          # the whole prompt: dsh's inputTokens + cacheReadTokens
    output_tokens: int = 0
    seconds: float = 0.0
    session_id: str = ""
    records: List[Dict[str, Any]] = field(default_factory=list)   # full calls, with content
    error: Optional[str] = None    # why the turn ended with finish_reason "error", if it did


class DshGateway:
    def __init__(self, *, tool_server: str, gateway_token: str, runtime_token: str,
                 dsh_home: str, work_root: str, provider: str = "lumen",
                 model: str = "deepseek-v4-flash", extra_env: Optional[Dict[str, str]] = None,
                 patches=PATCHES, persona: Optional[str] = None) -> None:
        from deepseek_harness import DeepSeekHarness

        self.tool_server = tool_server.rstrip("/")
        self.model = model
        self._gateway_token = gateway_token
        self.work_root = Path(work_root)
        self.work_root.mkdir(parents=True, exist_ok=True)
        env = {"DSH_PROOF_TOOL_SERVER": self.tool_server, "DSH_PROOF_RUNTIME_TOKEN": runtime_token,
               # The real Lumen key is injected by the network proxy in this proof; the variable
               # only has to be non-empty for pi-ai to send a request.
               "LUMEN_API_KEY": os.environ.get("LUMEN_API_KEY") or "proxy-injected",
               **(extra_env or {})}
        # The runtime's own cwd is an empty directory, never the repository: dsh reads
        # AGENTS.md-style instructions from where it runs.
        if persona == "analysis":
            patches = (*patches, analysis_persona_patch(Path(dsh_home)))
        self.harness = DeepSeekHarness(dsh_home=dsh_home, cwd=str(self.work_root),
                                       runtime_cwd=str(self.work_root), provider=provider,
                                       model=model, patches=tuple(str(p) for p in patches),
                                       env=env, initialize_timeout_seconds=120)
        self._sessions: Dict[str, Any] = {}
        self._lock = threading.Lock()

    # -- tool server, as the gateway --------------------------------------------------------
    def _ts(self, path: str, body: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        req = urllib.request.Request(
            self.tool_server + path, method="POST" if body is not None else "GET",
            data=None if body is None else json.dumps(body).encode(),
            headers={"Authorization": f"Bearer {self._gateway_token}",
                     "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=60) as resp:
            return json.loads(resp.read())

    def _session(self, sid: str) -> Any:
        with self._lock:
            sess = self._sessions.get(sid)
            if sess is None:
                sess = self.harness.start_session(sid)
                workdir = self.work_root / sid
                workdir.mkdir(exist_ok=True)
                sess.set_working_directory(str(workdir))
                self._sessions[sid] = sess
            return sess

    def tool_docs(self) -> Dict[str, str]:
        """The tools dsh is offered and their one-line docs, in the shape the analyze peer
        reports them (``bound_tool_docs``), read once from the tool server's catalog."""
        if getattr(self, "_tool_docs", None) is None:
            catalog = self._ts("/tools").get("tools") or []
            self._tool_docs = {e["name"]: str(e.get("description") or "").strip().split("\n")[0][:200]
                               for e in catalog}
        return self._tool_docs

    # -- conversations ----------------------------------------------------------------------
    def _bind(self, thread_id: str, user: Optional[Any], chat_only: bool = False) -> str:
        from agent_runtime import identity, thread_scope

        token = identity.set_user(user)
        try:
            thread_key = thread_scope.scoped(thread_id) or thread_id
        finally:
            identity._USER.reset(token)  # noqa: SLF001 - the proof has no request scope to own it
        sid = session_id_for(thread_key)
        self._ts("/sessions", {"session_id": sid, "thread_key": thread_key,
                               "user_id": getattr(user, "id", None),
                               "role": getattr(user, "role", None), "chat_only": chat_only})
        return sid

    def upload(self, thread_id: str, filename: str, data: bytes, *, user: Optional[Any] = None) -> Dict[str, Any]:
        """``/agent/files/upload``: the file joins the caller's conversation and its toolset."""
        import base64

        sid = self._bind(thread_id, user)
        return self._ts(f"/sessions/{sid}/files", {
            "filename": filename, "data_b64": base64.b64encode(data).decode()})["file"]

    # -- one turn ---------------------------------------------------------------------------
    def turn(self, query: str, thread_id: str, *, user: Optional[Any] = None,
             chat_only: bool = False, emit: Optional[Emit] = None,
             emit_result: bool = True) -> TurnResult:
        """One dsh turn. ``emit_result=False`` when the caller composes and emits the final
        answer itself, as the checked path does (dsh_proof/checks.py)."""
        sid = self._bind(thread_id, user, chat_only)
        self._ts(f"/sessions/{sid}/turn", {"query": query})

        emit = emit or (lambda _e, _d: None)
        layers: List[Dict[str, Any]] = []
        downloads: Dict[str, Dict[str, Any]] = {}
        seen_calls = 0
        steps = 0
        steers = 0
        usage = {"requests": 0, "input": 0, "output": 0}
        turn_error: Dict[str, str] = {}

        def on_note(note: Any) -> None:
            nonlocal seen_calls, steps, steers
            event = (note.payload or {}).get("event") or {}
            kind = event.get("type")
            data = event.get("data") or {}
            if kind == "turn/end":
                reason = data.get("reason") or {}
                if reason.get("kind") == "error":
                    turn_error["message"] = str((reason.get("error") or {}).get("message") or "error")
            if kind == "step/start":
                steps += 1
            elif kind == "assistant/message":
                u = data.get("usage") or {}
                usage["requests"] += 1
                prompt = int(u.get("inputTokens") or 0) + int(u.get("cacheReadTokens") or 0)
                usage["input"] += prompt
                usage["output"] += int(u.get("outputTokens") or 0)
                emit("agent_trace", {"type": "llm_usage", "agent": "dsh", "label": "llm_usage",
                                     "detail": {"kind": "llm_usage", "model": self.model,
                                                "input_tokens": prompt,
                                                "output_tokens": int(u.get("outputTokens") or 0),
                                                "cached_input_tokens": int(u.get("cacheReadTokens") or 0)}})
            elif kind == "user/message" and ((data.get("source") or {}).get("kind")
                                             or (data.get("message") or {}).get("source", {}).get("kind")) == "iguide-verifier":
                steers += 1
                emit("status", {"status": "map not delivered; asking the model to add the layer"})
            elif kind == "tool/call":
                try:
                    args = json.loads(data.get("arguments") or "{}")
                except (TypeError, ValueError):
                    args = data.get("arguments")
                emit("analysis", {"type": "tool_call", "agent": "dsh",
                                  "detail": {"name": data.get("name"), "args": args}})
            elif kind == "tool/result":
                calls = self._ts(f"/sessions/{sid}/record").get("calls") or []
                for call in calls[seen_calls:]:
                    emit("analysis", {"type": "tool_result", "agent": "dsh",
                                      "detail": {"tool_name": call.get("name"),
                                                 "content": call.get("content")}})
                    for layer in call.get("map_layers") or []:
                        layers.append(layer)
                        emit("map_layer", layer)
                    for key, d in harvest_downloads(call.get("content")).items():
                        if key not in downloads:
                            downloads[key] = d
                            emit("file", d)
                seen_calls = len(calls)

        started = time.time()
        result = self._session(sid).run(query, on_notification=on_note)
        record = self._ts(f"/sessions/{sid}/record")
        out = TurnResult(
            answer=result.final_response, finish_reason=result.finish_reason,
            map_layers=layers, downloads=list(downloads.values()),
            tool_calls=[{"name": c["name"], "arguments": c["arguments"], "ok": c["ok"],
                         "seconds": c["seconds"]} for c in record.get("calls") or []],
            steps=steps, verify_steers=max(steers, int(record.get("verify_retries") or 0)),
            llm_requests=usage["requests"], input_tokens=usage["input"], output_tokens=usage["output"],
            seconds=round(time.time() - started, 1), session_id=sid,
            records=list(record.get("calls") or []), error=turn_error.get("message"))
        if emit_result:
            emit("result", {"answer": out.answer, "threadId": thread_id,
                            "downloads": out.downloads,
                            "routeTrace": {"route": "dsh", "supervisor_actions": ["dsh"],
                                           "audit_severity": None,
                                           "verify_steers": out.verify_steers}})
        return out

    def close(self) -> None:
        self.harness.close()
