"""A reply that runs away is stopped, asked once more at the provider's default temperature, and
then ends the admin run as needing input (architecture stage 305).

The model is ChatOpenAI against a local server that streams what a script says, so the stream, the
callback, the closed connection and the request bodies are the real ones. The loop's words are the
ones stage 300 recorded from seeded run S1.
"""
from __future__ import annotations

import http.server
import json
import threading
import time
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage

from agent_runtime import admin_engine as ae
from agent_runtime import admin_gate
from agent_runtime import admin_run as ar
from agent_runtime import runaway_reply as rr
from rag_pipeline.tests.test_admin_engine import ScriptedModel, _call
from rag_pipeline.tests.test_admin_run import PKG, PKG_TESTS, PLUGIN, source  # noqa: F401

REPO = Path(__file__).resolve().parents[2]

#: Stage 300's record of S1's loop, the belief it repeated.
LOOP = ("Let me look at the end of the doc. The file ends at 26267. Let me look at the \"Adding to "
        "this document\" section. The search tool isn't matching in this file at all. ")


def _prose(chars: int) -> str:
    """Real prose that does not loop: this repository's own instructions."""
    text = (REPO / "AGENTS.md").read_text(encoding="utf-8")
    assert len(text) > chars
    return text[:chars]


def _stream(guard: rr.RunawayGuard, text: str, size: int = 40) -> None:
    for i in range(0, len(text), size):
        guard.on_llm_new_token(text[i:i + size])


def test_a_loop_is_stopped_early_and_prose_is_not_stopped():
    guard = rr.RunawayGuard()
    with pytest.raises(rr.RunawayReply) as stopped:
        _stream(guard, LOOP * 2000)
    assert stopped.value.reason == "repeats"
    assert stopped.value.chars < 12_000, "about 30 s at the 390 characters a second measured"
    assert "The search tool isn't matching" in stopped.value.excerpt
    _stream(rr.RunawayGuard(), _prose(70_000))          # 70,000 characters of prose: no stop


def test_a_reply_past_the_length_limit_is_stopped_whatever_it_says(monkeypatch):
    monkeypatch.setenv(rr.MAX_CHARS_ENV, "20000")
    guard = rr.RunawayGuard()
    with pytest.raises(rr.RunawayReply) as stopped:
        _stream(guard, _prose(30_000))
    assert stopped.value.reason == "length" and 20_000 < stopped.value.chars <= 20_040
    monkeypatch.setenv(rr.MAX_CHARS_ENV, "nonsense")
    assert rr.max_chars() == rr.DEFAULT_MAX_CHARS


def test_the_share_counts_only_what_came_before_the_window():
    words = [f"w{i}" for i in range(1000)]
    assert rr.repeated_share(words) == 0.0
    assert rr.repeated_share(words + words[:500]) == 1.0
    assert rr.repeated_share(words[:300]) == 0.0, "too short to judge"


# --- against a server that streams --------------------------------------------------------------

def _chunk(delta, finish=None):
    return {"id": "x", "object": "chat.completion.chunk", "created": 1, "model": "m",
            "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}


class Lumen:
    """Answers each request with the next of ``script``: ``"loop"`` streams the loop until the
    client hangs up; a string streams that text; a ``(name, args)`` streams one tool call."""

    def __init__(self, script):
        self.script, self.bodies, self.hung_up = list(script), [], 0
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                body = json.loads(self.rfile.read(int(self.headers["content-length"])))
                outer.bodies.append(body)
                step = outer.script.pop(0)
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.end_headers()
                try:
                    if step == "loop":
                        for _ in range(100_000):
                            self._send(_chunk({"content": LOOP}))
                            time.sleep(0.0005)
                    elif isinstance(step, tuple):
                        name, args = step
                        self._send(_chunk({"tool_calls": [{"index": 0, "id": f"c{len(outer.bodies)}",
                                                           "type": "function", "function": {
                                                               "name": name, "arguments": json.dumps(args)}}]}))
                        self._send(_chunk({}, "tool_calls"))
                    else:
                        self._send(_chunk({"content": step}))
                        self._send(_chunk({}, "stop"))
                    self.wfile.write(b"data: [DONE]\n\n")
                except (BrokenPipeError, ConnectionResetError):
                    outer.hung_up += 1

            def _send(self, chunk):
                self.wfile.write(b"data: " + json.dumps(chunk).encode() + b"\n\n")
                self.wfile.flush()

            def log_message(self, *args):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def llm(self):
        from langchain_openai import ChatOpenAI

        return ChatOpenAI(model="deepseek-v4-flash", api_key="x", temperature=0.0, streaming=True,
                          base_url=f"http://127.0.0.1:{self.server.server_port}/v1", max_retries=0)

    def close(self):
        self.server.shutdown()


def test_a_runaway_is_asked_once_more_without_a_temperature_and_that_answer_is_used():
    lumen = Lumen(["loop", "Done."])
    events = []
    llm = rr.GuardedChatModel(lumen.llm(), on_event=lambda name, **data: events.append((name, data)))
    try:
        reply = llm.bind_tools([]).invoke("go")
    finally:
        lumen.close()
    assert reply.content == "Done."
    assert lumen.bodies[0]["temperature"] == 0.0
    assert "temperature" not in lumen.bodies[1], "the provider's default, not the same request at 0"
    assert [(n, d["attempt"], d["reason"]) for n, d in events] == [("runaway", 1, "repeats")]
    stopped = events[0][1]
    assert stopped["reply"].startswith(LOOP) and stopped["reply"].endswith(stopped["excerpt"]), (
        "stages 308 and 309: the stopped reply's opening and the end the guard judged")
    assert len(stopped["reply"]) < 6_000, "within what the event store keeps of a string"
    time.sleep(0.2)
    assert lumen.hung_up == 1, "the stopped stream's connection was closed"


def test_a_second_runaway_needs_input_and_no_plugin_is_asked_to_retry_it():
    from agent_runtime import request_errors

    lumen = Lumen(["loop", "loop"])
    try:
        with pytest.raises(rr.NeedsInput) as stuck:
            rr.GuardedChatModel(lumen.llm()).bind_tools([]).invoke("go")
    finally:
        lumen.close()
    assert len(lumen.bodies) == 2, "a third attempt is not made"
    assert stuck.value.first.reason == stuck.value.second.reason == "repeats"
    assert request_errors.fatal(stuck.value), "on_request_error is never asked about it"


def test_the_guard_can_be_switched_off(monkeypatch):
    monkeypatch.setenv(rr.ENABLED_ENV, "0")
    assert not rr.enabled()
    monkeypatch.delenv(rr.ENABLED_ENV)
    assert rr.enabled()


def test_an_admin_run_whose_engine_runs_away_twice_needs_input_and_a_follow_up_finishes_it(source):  # noqa: F811
    """S1's shape: work written, then a request that loops at temperature 0 and again when
    sampled. The run keeps what was written, ends as needing input, and a follow-up continues the
    same change to a pass."""
    init, test = f"{PKG}/doubler/__init__.py", f"{PKG_TESTS}/doubler/test_doubler.py"
    lumen = Lumen([("write_package_file", {"path": init, "content": PLUGIN[init]}), "loop", "loop"])

    def first(work, prompt):
        return ae.agent_engine(work, prompt, llm=lumen.llm(), runner=admin_gate.local_runner)

    try:
        job = ar.start("Add a doubler plugin", "admin-1", engine=first, dry_run=True, background=False)
    finally:
        lumen.close()
    assert job["state"] == "needs_input", job.get("error")
    assert job["error"].startswith("the engine's model kept repeating itself without calling a tool")
    assert "The search tool isn't matching in this file at all." in job["error"], "its last words"
    events = ar.events(job["id"], "admin-1")
    runaways = [e for e in events if e["kind"] == "runaway"]
    assert [e["attempt"] for e in runaways] == [1, 2]
    assert all(e["reply"].startswith(LOOP) for e in runaways), "the stopped reply's opening is kept"
    assert any(e["kind"] == "committed" and e.get("partial") for e in events), "what it wrote is kept"
    engine = next(e for e in events if e["kind"] == "engine")
    assert engine["ended"] == "needs_input" and engine["written"] == [init]

    steps = [("write_package_file", {"path": PKG_TESTS + "/doubler/__init__.py", "content": ""}),
             ("write_package_file", {"path": test, "content": PLUGIN[test]}),
             ("add_architecture_entry", {"text": "\n## A doubler plugin\n\nA doubler, because numbers needed doubling.\n"}),
             ("run_package_tests", {"package": "doubler"})]
    replies = [AIMessage(content="", tool_calls=[_call(n, a, i)]) for i, (n, a) in enumerate(steps)]
    replies.append(AIMessage(content="Added the test and the entry; 1 passed."))

    def second(work, prompt):
        assert (work / init).read_text() == PLUGIN[init], "the follow-up starts from what was kept"
        return ae.agent_engine(work, prompt, llm=ScriptedModel(messages=iter(replies)),
                               runner=admin_gate.local_runner)

    again = ar.follow_up(job["id"], "admin-1", "The doubler is written; add its test and the entry.",
                         engine=second, background=False)
    assert again["state"] == "graded" and again["verdict"] == "pass", again.get("error")


def test_an_event_keeps_a_short_reply_whole_and_a_long_one_by_its_two_ends():
    assert rr.recorded_reply("short") == "short"
    text = "A" * 3_000 + "B" * 10_000 + "C" * 4_000
    kept = rr.recorded_reply(text)
    assert kept.startswith("A" * rr.REPLY_HEAD) and kept.endswith("C" * rr.REPLY_TAIL)
    assert "[... 11,500 characters ...]" in kept and len(kept) < 6_000
