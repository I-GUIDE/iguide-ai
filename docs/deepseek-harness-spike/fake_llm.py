"""Scripted OpenAI-compatible endpoint: step 1 calls the admin_boundary MCP tool, step 2 answers."""
import json, sys, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
LOG = open(sys.argv[2], "a")

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        body = json.dumps({"object": "list", "data": [{"id": "fake-model", "object": "model"}]}).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        tools = [t["function"]["name"] for t in req.get("tools", [])]
        msgs = req["messages"]
        sys_chars = sum(len(m["content"]) if isinstance(m.get("content"), str) else len(json.dumps(m.get("content"))) for m in msgs if m["role"] in ("system", "developer"))
        LOG.write(json.dumps({"path": self.path, "stream": req.get("stream"), "n_tools": len(tools), "tools": tools,
                              "tools_json_chars": len(json.dumps(req.get("tools", []))), "system_chars": sys_chars,
                              "roles": [m["role"] for m in msgs]}) + "\n"); LOG.flush()
        tool_msgs = [m for m in msgs if m["role"] == "tool"]
        target = next((t for t in tools if "admin_boundary" in t), None)
        if not tool_msgs and target:
            delta = {"role": "assistant", "tool_calls": [{"index": 0, "id": "call_1", "type": "function",
                     "function": {"name": target, "arguments": json.dumps({"area": "Champaign", "level": "county", "state": "IL"})}}]}
            finish = "tool_calls"
        else:
            seen = tool_msgs[-1]["content"] if tool_msgs else "no tool"
            if not isinstance(seen, str): seen = json.dumps(seen)
            delta = {"role": "assistant", "content": "Champaign County is on the map. Tool said: " + seen[:200]}
            finish = "stop"
        if req.get("stream"):
            self.send_response(200); self.send_header("Content-Type", "text/event-stream"); self.end_headers()
            base = {"id": "c1", "object": "chat.completion.chunk", "created": int(time.time()), "model": req["model"]}
            for ch in ({**base, "choices": [{"index": 0, "delta": delta, "finish_reason": None}]},
                       {**base, "choices": [{"index": 0, "delta": {}, "finish_reason": finish}],
                        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}}):
                self.wfile.write(b"data: " + json.dumps(ch).encode() + b"\n\n")
            self.wfile.write(b"data: [DONE]\n\n")
        else:
            body = json.dumps({"id": "c1", "object": "chat.completion", "created": int(time.time()), "model": req["model"],
                "choices": [{"index": 0, "message": delta, "finish_reason": finish}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}}).encode()
            self.send_response(200); self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)

ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()
