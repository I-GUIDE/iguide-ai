"""A scripted OpenAI-compatible model for the offline dsh-proof test.

It plays the failure the verifier exists for: asked for a map, it first CLAIMS one without
calling any tool. Once the verifier's observation arrives in the conversation, it calls
``add_map_layer``; after the tool result it answers. Every request is appended to ``requests``
so a test can assert what dsh actually sent.
"""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List

OBSERVATION_MARK = "has no add_map_layer record"


def _text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(str(b.get("text", "")) for b in content if isinstance(b, dict))
    return ""


def script(messages: List[Dict[str, Any]], tools: List[str]) -> Dict[str, Any]:
    told = any(OBSERVATION_MARK in _text(m.get("content")) for m in messages if m.get("role") == "user")
    tool_done = any(m.get("role") == "tool" for m in messages)
    if tool_done:
        return {"role": "assistant", "content": "The county outline is now a layer on your map."}
    if told and "add_map_layer" in tools:
        return {"role": "assistant", "content": None, "tool_calls": [{
            "index": 0, "id": "call_1", "type": "function",
            "function": {"name": "add_map_layer",
                         "arguments": json.dumps({"file_id": "file_0123456789ab", "render": "shapes"})}}]}
    return {"role": "assistant", "content": "Champaign County is now shown on the interactive map."}


class FakeModel:
    def __init__(self) -> None:
        self.requests: List[Dict[str, Any]] = []
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.requests.append(req)
                tools = [t["function"]["name"] for t in req.get("tools", [])]
                msg = script(req["messages"], tools)
                finish = "tool_calls" if msg.get("tool_calls") else "stop"
                base = {"id": "c1", "created": int(time.time()), "model": req["model"]}
                if req.get("stream"):
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.end_headers()
                    delta = {k: v for k, v in msg.items() if v is not None}
                    for chunk in ({**base, "object": "chat.completion.chunk",
                                   "choices": [{"index": 0, "delta": delta, "finish_reason": None}]},
                                  {**base, "object": "chat.completion.chunk",
                                   "choices": [{"index": 0, "delta": {}, "finish_reason": finish}],
                                   "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}):
                        self.wfile.write(b"data: " + json.dumps(chunk).encode() + b"\n\n")
                    self.wfile.write(b"data: [DONE]\n\n")
                    return
                body = json.dumps({**base, "object": "chat.completion",
                                   "choices": [{"index": 0, "message": msg, "finish_reason": finish}],
                                   "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
