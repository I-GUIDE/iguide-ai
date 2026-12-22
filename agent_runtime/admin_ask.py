"""Who the engine can ask before it says it is done: the agent it changed, and the admin (architecture
stage 348).

**The changed agent.** A grade says a change breaks nothing. Whether it does what the admin asked shows
only in use, and until this stage that began with the admin's own try, after the run. ``try_change``
gives the engine the same: the agent, started from the files as they stand in the place a try runs in
(``admin_try``: no secret, empty stores, its calls through the door), and one message sent to it as the
chat page sends one. Back comes what a user would have had, and what a user does not see: the tools it
called, what each returned, and whether the plugin was there and was used. A tool whose tests pass and
which no model picks is not a feature. Where no change can be tried, the engine has no such tool.

**The admin.** They can speak while the engine works, and what they say comes to it with the next tool
result (``Admin.hear``). ``ask_admin`` is the other direction: one question, for what only they can
settle. It ends the round, as ``ask_user`` ends a turn, so nothing is held open while they think.
"""
from __future__ import annotations

import json
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

from agent_runtime import admin_try, ask_user, turn_control

ASK_S = 300                          # one message, from sending it to its answer
MAX_ASKS = 8                         # in a round of the engine
MAX_ATTACHED = 5
#: What a result keeps of a turn. Together they stay under what the loop sends a model of one result
#: (``code_loop.inline_chars``, 16,000 characters).
ANSWER_CHARS, RESULT_CHARS, ARGS_CHARS, MAX_CALLS = 3000, 600, 300, 12
MAX_QUESTION, MAX_OPTIONS, MAX_OPTION = 600, 4, 120

NOT_TRIED = (
    "Before the run ends: nothing has used the change as it now stands. try_change sends the changed "
    "agent a message a user would send and shows what it does with it. If that cannot show this change, "
    "say in your report how you know that it does what was asked.")
ADMIN_SAID = (
    "Before the run ends: while you were working, the admin said:\n{said}\n"
    "If the change does not take account of it yet, that is what is left to do. If it does, finish with your "
    "report.")


def _cut(text: Any, limit: int) -> str:
    text = text if isinstance(text, str) else json.dumps(text, ensure_ascii=False, default=str)
    return text if len(text) <= limit else f"{text[:limit]}[... {len(text) - limit:,} more characters]"


class ChangedAgent:
    """The agent that the engine's files make: started when it is first asked something, and again once
    they have changed. ``close`` ends it."""

    def __init__(self, repo: Any, job: Any) -> None:
        self.repo, self.job = repo, job
        self.asked = 0
        self._answers: List[Dict[str, Any]] = list(job.tried)    # each with what the agent was made from (``of``)
        self._maps: Dict[str, List[Dict[str, Any]]] = {}         # what a page would have on its map, by conversation
        self._trial: Optional[admin_try.Try] = None
        self._thread: Optional[threading.Thread] = None

    def try_change(self, message: str, conversation: str = "", attach: Optional[List[str]] = None) -> Dict[str, Any]:
        """Start the agent from the files as they now stand and send it one message, as a user would from
        the chat page. Returns its answer, the tools it called with what each returned, and whether this
        change's plugin was loaded and used. After a change to its code the agent starts again, which
        takes a minute or so. conversation: the one an earlier result names, to go on with it. attach:
        paths of files in the repository to send along, as a user attaches them."""
        text = str(message or "").strip()
        if not text:
            return {"ok": False, "error": "message is empty: write what a user would"}
        if self.asked >= MAX_ASKS:
            return {"ok": False, "error": f"the changed agent was asked {MAX_ASKS} times in this round, which is "
                                          "the limit: go on with what its answers showed"}
        files = [self.repo.file(path) for path in (attach or [])[:MAX_ATTACHED]]
        trial = self._started()
        if trial.state != "ready":
            return {"ok": False, "error": trial.error or "the changed agent did not start",
                    "finding": "the agent does not run with this change", "log": trial.log[-3000:]}
        self.asked += 1
        thread = conversation if conversation in self._maps else f"asked-{uuid.uuid4().hex[:8]}"
        got = self._turn(trial, text, thread, files)
        out: Dict[str, Any] = {"ok": not got["error"]}
        if got["error"]:
            out.update(error=got["error"], finding="the changed agent did not answer",
                       log=admin_try.printed(trial)[-3000:])
        out.update(got["found"], answer=_cut(got["answer"], ANSWER_CHARS), calls=got["calls"][:MAX_CALLS])
        if len(got["calls"]) > MAX_CALLS:
            out["calls_left_out"] = len(got["calls"]) - MAX_CALLS
        if got["layers"]:
            out["map_layers"] = got["layers"]
        if got["question"]:
            out["asked_back"] = got["question"]
        out.update(seconds=got["seconds"], conversation=thread)
        if conversation and conversation != thread:
            out["note"] = "the conversation you named ended when the agent was started again; this is a new one"
        if out["ok"]:
            self._answers.append({"of": trial.tree, "message": text, "answer": _cut(got["answer"], 1500),
                                  "tools": [c["tool"] for c in got["calls"]], "seconds": got["seconds"]})
        return out

    def shown(self) -> List[Dict[str, Any]]:
        """What it was asked and what it answered, by the code as it is now: what was asked of an earlier
        version shows nothing of this one."""
        now = self._made_from()
        return [answer for answer in self._answers if answer["of"] == now]

    def not_tried(self, _answer: str) -> Optional[str]:
        """The engine's end-of-run check: nobody has used what the agent is about to be."""
        if self.asked >= MAX_ASKS or not self.repo.running_changes() or self.shown():
            return None
        return NOT_TRIED

    def close(self) -> None:
        if self._trial is not None:
            self._trial.over.set()

    # --- starting it and talking to it ----------------------------------------------------------
    def _made_from(self) -> str:
        return self.repo.fingerprint(self.repo.running_changes())

    def _build(self, dest: Path) -> List[str]:
        self.repo.copy_to(dest)
        return [row["path"] for row in self.repo.running_changes()]

    def _started(self) -> admin_try.Try:
        now, trial = self._made_from(), self._trial
        if trial is not None and trial.going() and not trial.over.is_set() and trial.tree == now:
            return trial
        self.close()
        self._maps.clear()                       # its conversations were the last one's
        trial = self._trial = admin_try.Try(job=self.job.id, owner=self.job.owner, round=self.job.rounds, tree=now)
        self._thread = threading.Thread(target=admin_try._run, args=(trial, self._build),
                                        name=f"admin-ask-{self.job.id}", daemon=True)
        self._thread.start()
        while trial.state in ("preparing", "starting"):
            turn_control.raise_if_cancelled()
            time.sleep(turn_control.POLL_S)
        if trial.state != "ready":
            self._thread.join(30)                # what it printed is read as it is cleared away
        return trial

    def _turn(self, trial: admin_try.Try, text: str, thread: str, files: List[Path]) -> Dict[str, Any]:
        """One message and all that came of it. A turn that takes too long ends with its agent."""
        got: Dict[str, Any] = {"answer": "", "calls": [], "layers": [], "question": None, "error": "", "found": {}}
        on_map = self._maps.setdefault(thread, [])
        body: Dict[str, Any] = {"userQuery": text, "threadId": thread, "agentDev": True, "mapState": {"layers": on_map}}
        # The model admin mode works with, where the operator named one.
        for name, variable in (("provider", "AGENT_ADMIN_PROVIDER"), ("model", "AGENT_ADMIN_MODEL")):
            if (os.getenv(variable) or "").strip():
                body[name] = os.environ[variable].strip()
        began = time.monotonic()
        try:
            with admin_try._client(trial, ASK_S) as client:
                if files:
                    sent = client.post("/agent/files/upload", data={"threadId": thread},
                                       files=[("files", (path.name, path.read_bytes())) for path in files])
                    sent.raise_for_status()
                    body["fileIds"] = [f["file_id"] for f in sent.json()["files"]]
                for name, data in turn_control.until_stopped(_events(client, body)):
                    trial.used = time.time()
                    _note(got, on_map, name, data)
                    if time.monotonic() - began > ASK_S:
                        raise TimeoutError(f"it had not answered after {ASK_S} seconds")
                got["found"] = self._plugins(client, {c["tool"] for c in got["calls"]})
        except Exception as exc:  # noqa: BLE001 - whatever the changed code did, it is what the engine asked about
            got["error"] = got["error"] or f"{type(exc).__name__}: {exc}"[:600]
            trial.over.set()                     # it may still be at work on it
            if self._thread is not None:
                self._thread.join(15)
        got["seconds"] = round(time.monotonic() - began, 1)
        return got

    def _plugins(self, client: Any, called: set) -> Dict[str, Any]:
        """The change's plugins as the changed agent has them: on, or why not, and which of their tools
        this turn used."""
        ids = self.repo.packages()
        if not ids:
            return {}
        rows = {row["id"]: row for row in client.get("/agent/plugins").json()["plugins"]}
        plugins: Dict[str, Any] = {}
        for name in ids:
            row = rows.get(name) or {"state": "not loaded"}
            plugins[name] = {"state": row["state"]}
            if row.get("note"):
                plugins[name]["needs"] = row["note"]
            if row.get("when"):
                plugins[name]["when"] = row["when"]
            if row.get("tools"):
                plugins[name].update(tools=row["tools"], used=[t for t in row["tools"] if t in called])
        unused = [name for name, row in plugins.items() if row.get("tools") and not row["used"]]
        return {"plugins": plugins, **({"unused": f"The agent answered without the tools of {', '.join(unused)}."}
                                       if unused else {})}


def _events(client: Any, body: Dict[str, Any]) -> Iterator[Tuple[str, Dict[str, Any]]]:
    """One turn's events as the page gets them, and ``("", {})`` for each sign of life in between, so
    that whoever reads can look at the clock."""
    with client.stream("POST", "/agent/chat/stream", json=body) as answer:
        if answer.status_code != 200:
            raise RuntimeError(f"HTTP {answer.status_code}: {answer.read().decode('utf-8', 'replace')[:400]}")
        name, data = "", []
        for line in answer.iter_lines():
            if line.startswith("event:"):
                name = line[6:].strip()
            elif line.startswith("data:"):
                data.append(line[5:].lstrip())
            elif line.startswith(":"):
                yield "", {}
            elif not line and data:
                yield name, json.loads("\n".join(data))
                name, data = "", []


def _note(got: Dict[str, Any], on_map: List[Dict[str, Any]], name: str, data: Dict[str, Any]) -> None:
    """Keep of one event what says how the turn went."""
    kind, detail = data.get("type"), data.get("detail") if isinstance(data.get("detail"), dict) else {}
    if name in ("search", "analysis", "code") and kind in ("tool_call", "tool_result", "tool_error"):
        tool = str(detail.get("tool_name") or detail.get("name") or "")
        if kind == "tool_call":
            got["calls"].append({"tool": tool, "args": _cut(detail.get("args") or {}, ARGS_CHARS)})
            return
        call = next((c for c in got["calls"] if c["tool"] == tool and "result" not in c), None)
        if call is not None:
            call["ok"] = kind == "tool_result" and not str(detail.get("outcome") or "").startswith("failed")
            call["result"] = _cut(detail.get("content") or detail.get("message") or "", RESULT_CHARS)
    elif name == "map_layer":
        layer = {k: str(data.get(k) or "") for k in ("id", "label", "kind")}
        got["layers"].append(layer["label"] or layer["id"])
        on_map.append({**layer, "visible": True})
    elif name == "question":
        got["question"] = {"question": data.get("question"),
                           "options": [o.get("label") for o in data.get("options") or [] if isinstance(o, dict)]}
    elif name == "result":
        got["answer"] = str(data.get("answer") or "")
    elif name == "error":
        got["error"] = str(data.get("error") or "the turn failed")[:600]


class Admin:
    """The admin of the run, as the engine hears and asks them. ``listen`` answers with what they have
    said since it was last called (``admin_run.listener``)."""

    def __init__(self, listen: Callable[[], str]) -> None:
        self._listen = listen
        self._said: List[str] = []

    def hear(self) -> str:
        """What the admin has said since the last time. Once a question ends the round, what they say
        starts the next one."""
        said = "" if ask_user.pending() else self._listen()
        if said:
            self._said.append(said)
        return said

    def last_word(self, _answer: str) -> Optional[str]:
        """The engine's end-of-run check: all the admin said while it worked. A long run no longer sends
        its oldest results, and with them what the admin said beside one."""
        self.hear()
        return ADMIN_SAID.format(said="\n".join(f"- {s}" for s in self._said)) if self._said else None

    def ask_admin(self, question: str, options: Optional[List[str]] = None, notes: str = "") -> Dict[str, Any]:
        """Put one question to the admin, for something the change depends on that only they can settle.
        This ends the round: your files stay as they are, and the admin's answer starts the next round.
        options: 2 to 4 short answers to choose from, when the choices are known; the admin can also
        answer in their own words. notes: what you found out and where you stand. The next round begins
        with these notes and nothing else of this one. Not for what the repository, the task or a usual
        default already settles."""
        text = " ".join(str(question or "").split())
        if not text or len(text) > MAX_QUESTION:
            return {"ok": False, "error": f"question is one question of at most {MAX_QUESTION} characters"}
        labels = list(dict.fromkeys(" ".join(str(o or "").split())[:MAX_OPTION] for o in options or []))
        asked = {"question": text, "options": [{"label": o} for o in labels if o][:MAX_OPTIONS],
                 "notes": str(notes or "").strip()}
        if not ask_user.set_pending(asked):
            return {"ok": False, "error": "a question is already waiting for the admin"}
        return {"ok": True, "asked": text, "note": "This round ends here. The admin's answer starts the next one."}


__all__ = ["Admin", "ChangedAgent"]
