"""Who the engine can ask before it says it is done: the agent it changed, the page it changed, and the
admin (architecture stages 348, 350 and 408).

**The changed agent.** A grade says a change breaks nothing. Whether it does what the admin asked shows
only in use, and until this stage that began with the admin's own try, after the run. ``try_change``
gives the engine the same: the agent, started from the files as they stand in the place a try runs in
(``admin_try``: no secret, empty stores, its calls through the door), and one message sent to it as the
chat page sends one. Back comes what a user would have had, and what a user does not see: the tools it
called, what each returned, and whether the plugin was there and was used. A tool whose tests pass and
which no model picks is not a feature. Where no change can be tried, the engine has no such tool.

**The changed page.** ``open_page`` opens the chat page as the files make it, in a browser with that agent
behind it (``admin_browser``), does what a person would, and says what is on the screen and what broke.
Where the change is to the page's own files, it opens the page as it was before as well, for the same steps.

**Its looks.** The engine's model reads text only, so a model that sees pictures (``look_at_image``) looks at
them for it and says what a person would notice (``Eyes``). The admin gets the pictures: beside what the engine
was doing, before and after with its report, and with a question about how something should look.

**The admin.** They can speak while the engine works, and what they say comes to it with the next tool
result (``Admin.hear``). ``ask_admin`` is the other direction: one question, for what only they can
settle. It ends the round, as ``ask_user`` ends a turn, so nothing is held open while they think.
"""
from __future__ import annotations

import base64
import json
import os
import shutil
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

from agent_runtime import admin_browser, admin_frontend, admin_run, admin_try, ask_user, turn_control
from agent_runtime.plugins.packages import look_at_image

ASK_S = 300                          # one message, from sending it to its answer
MAX_ASKS = 8                         # in a round of the engine
MAX_ATTACHED = 5
#: What a result keeps of a turn. Together they stay under what the loop sends a model of one result
#: (``code_loop.inline_chars``, 16,000 characters).
ANSWER_CHARS, RESULT_CHARS, ARGS_CHARS, MAX_CALLS = 3000, 600, 300, 12
MAX_OPENINGS, MAX_STEPS, SHOWN_CHARS = 12, 12, 8000
STEPS = ("send", "click", "type", "into", "press", "attach", "wait_for")
MAX_QUESTION, MAX_OPTIONS, MAX_OPTION = 600, 4, 120
MAX_LOOKS, MAX_PICTURES, LOOKS_CHARS = 12, 4, 2500

#: What the model that sees pictures is asked of the page.
LOOK = """These are screenshots of a web page for a developer who is changing it and cannot see them. {which}
What was asked of the developer, by the person who will judge it:
{asked}
{steps}In at most 150 words, say what somebody with an eye for design would notice: whether what was asked for shows and
looks as asked; what overlaps, is cut off, crowded, out of line, hard to read, or out of step with the rest of the
page. For each, say what it is and where. Say only what you can see. Where nothing is wrong, say that.
"""
BOTH = "The first is the page before the change, the second the same page after it. Judge the second."

NOT_TRIED = (
    "Before the run ends: nothing has used the change as it now stands. try_change sends the changed "
    "agent a message a user would send and shows what it does with it. If that cannot show this change, "
    "say in your report how you know that it does what was asked.")
NOT_OPENED = (
    "Before the run ends: nobody has opened the page as it now stands. open_page shows what is on the screen "
    "after the steps you give it, and what broke, and its pictures go to the admin with your report. If that cannot show this change, say in your report how you "
    "know that it does what was asked.")
ADMIN_SAID = (
    "Before the run ends: while you were working, the admin said:\n{said}\n"
    "If the change does not take account of it yet, that is what is left to do. If it does, finish with your "
    "report.")


def _model() -> Dict[str, str]:
    """The model admin mode works with, where the operator named one: the changed agent answers with it."""
    return {name: os.environ[variable].strip() for name, variable in
            (("provider", "AGENT_ADMIN_PROVIDER"), ("model", "AGENT_ADMIN_MODEL")) if (os.getenv(variable) or "").strip()}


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
        takes about 20 seconds. conversation: the one an earlier result names, to go on with it. attach:
        paths of files to send along, as a user attaches them: in the repository, or in attached/."""
        text = str(message or "").strip()
        if not text:
            return {"ok": False, "error": "message is empty: write what a user would"}
        if self.asked >= MAX_ASKS:
            return {"ok": False, "error": f"the changed agent was asked {MAX_ASKS} times in this round, which is "
                                          "the limit: go on with what its answers showed"}
        files = [self.repo.file(path) for path in (attach or [])[:MAX_ATTACHED]]
        trial = self.ready()
        if trial.state != "ready":
            return self.not_running(trial)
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

    @staticmethod
    def not_running(trial: admin_try.Try) -> Dict[str, Any]:
        return {"ok": False, "error": trial.error or "the changed agent did not start",
                "finding": "the agent does not run with this change", "log": trial.log[-3000:]}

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

    def start(self) -> admin_try.Try:
        """The agent as the files now make it, which may not answer yet."""
        now, trial = self._made_from(), self._trial
        if trial is not None and trial.going() and not trial.over.is_set() and trial.tree == now:
            return trial
        self.close()
        self._maps.clear()                       # its conversations were the last one's
        trial = self._trial = admin_try.Try(job=self.job.id, owner=self.job.owner, round=self.job.rounds, tree=now)
        self._thread = threading.Thread(target=admin_try._run, args=(trial, self._build),
                                        name=f"admin-ask-{self.job.id}", daemon=True)
        self._thread.start()
        return trial

    def ready(self) -> admin_try.Try:
        """The agent as the files now make it, answering, or in the state it ended in."""
        trial = self.start()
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
        body: Dict[str, Any] = {"userQuery": text, "threadId": thread, "agentDev": True,
                                "mapState": {"layers": on_map}, **_model()}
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


class Eyes:
    """What a model that sees pictures says of one (stage 408): of the page as it is opened, and of a picture
    that was kept or that the admin attached."""

    def __init__(self, repo: Any, job: Any) -> None:
        self.repo, self.job = repo, job
        self.looked = 0

    def of_the_page(self, pictures: List[bytes], steps: List[Dict[str, str]]) -> Dict[str, str]:
        asked = "\n".join([self.job.task, *self.job.messages[-2:]])
        said = f"To get there, this was done on it: {json.dumps(steps, ensure_ascii=False)}\n" if steps else ""
        return self._say(LOOK.format(which=BOTH if pictures[1:] else "", asked=_cut(asked, 2000), steps=said), pictures)

    def look_at(self, pictures: List[str], question: str) -> Dict[str, Any]:
        """Have a model that sees pictures answer a question about one or more of them (you read text only).
        pictures: names that open_page gave ("4.png"), or images the admin attached ("attached/sketch.png"), at
        most 4; it sees them in this order. question: what you want to know, as "What differs between the sketch
        and the page?" or "Is the ring centred on the button?". What it says of sizes in pixels is a guess:
        open_page measures them."""
        if self.looked >= MAX_LOOKS:
            return {"ok": False, "error": f"it looked {MAX_LOOKS} times in this round, which is the limit"}
        if not pictures or len(pictures) > MAX_PICTURES or not str(question or "").strip():
            return {"ok": False, "error": f"name 1 to {MAX_PICTURES} pictures and ask a question about them"}
        files = [admin_run.picture(self.job.id, self.job.owner, name) or self.repo.file(name) for name in pictures]
        self.looked += 1
        said = self._say(str(question), [file.read_bytes() for file in files])
        return {"ok": "looks" in said, **said, **({} if "looks" in said else {"error": said["not_looked_at"]})}

    @staticmethod
    def _say(question: str, pictures: List[bytes]) -> Dict[str, str]:
        try:
            said = look_at_image.ask(question, pictures).strip()
        except turn_control.TurnCancelled:
            raise
        except Exception as exc:  # noqa: BLE001 - the engine goes on with what it reads of the page
            return {"not_looked_at": f"the model that sees pictures did not answer: {exc}"[:400]}
        return {"looks": _cut(said, LOOKS_CHARS)} if said else {"not_looked_at": "the model that sees pictures said nothing"}


class ChangedPage:
    """The chat page that the engine's files make, opened in a browser with the changed agent behind it. It
    is built when it is first opened, and again once a file it is made from has changed. ``eyes`` look at it."""

    def __init__(self, repo: Any, job: Any, agent: ChangedAgent, eyes: Optional[Eyes] = None) -> None:
        self.repo, self.job, self.agent, self.eyes = repo, job, agent, eyes
        self.opened = 0
        self._seen: Dict[str, bool] = {}         # the pages that were opened, by what each was made from
        self._base: Optional[Path] = None        # the page as it was before the change, once it is built
        self._before: Dict[str, Dict[str, Any]] = {}             # and what it showed, by what was done on it
        self._folder: Optional[Path] = None      # the one that is built, and of what
        self._of = ""

    def open_page(self, steps: Optional[List[Dict[str, str]]] = None, part: str = "", phone: bool = False) -> Dict[str, Any]:
        """Open the chat page as your files make it, in a browser with the changed agent behind it, and read
        what is on the screen. steps: what to do first, in order, each one of {"send": "a message"} (waits for
        the answer), {"click": "the words on it"}, {"type": "text", "into": "the words on the box"},
        {"press": "Escape"}, {"attach": "a file's path, as in try_change"}, {"wait_for": "words"}. part: read one
        part of the page only, by its CSS selector or the words on it, with where it is and its size in pixels, and
        have the picture close to it; of several that a selector fits, the last ones. phone: open it at a phone's width. Each call opens the
        page anew. Returns the text and controls that show, the page's errors, and what is cut off at an edge;
        and as looks, where a model here can see pictures, what that model notices. picture names the picture that
        was kept, and before, where your change is to the page itself, the one of the page without it. The admin
        sees both."""
        steps = list(steps or [])
        for step in steps:
            wrong = [key for key in step if key not in STEPS]
            if wrong or not step or list(step) == ["into"]:
                return {"ok": False, "error": f"a step is one of {', '.join(k for k in STEPS if k != 'into')}, as in "
                                              f"{{\"click\": \"Tools\"}}; got {json.dumps(step, ensure_ascii=False)}"}
        if len(steps) > MAX_STEPS:
            return {"ok": False, "error": f"at most {MAX_STEPS} steps in one call"}
        if self.opened >= MAX_OPENINGS:
            return {"ok": False, "error": f"the page was opened {MAX_OPENINGS} times in this round, which is the "
                                          "limit: go on with what it showed"}
        told = [{**step, "attach": str(self.repo.file(step["attach"]))} if step.get("attach") else step for step in steps]
        self.agent.start()                       # it gets ready while the page is built
        try:
            page = self._built()
        except RuntimeError as exc:
            return {"ok": False, "error": "the page does not build", "finding": "the page does not build",
                    "said": str(exc)[-4000:]}
        trial = self.agent.ready()
        if trial.state != "ready":
            return self.agent.not_running(trial)
        self.opened += 1
        trial.used = time.time()
        saved = {"iguide-map-ui": json.dumps({"cfg": _model()})} if _model() else {}
        asked = {"steps": told, "part": part, "phone": phone, "saved": saved}
        before = self._page_before(trial, asked) if self._files() else {}
        seen = admin_browser.look(page, page.parent, agent=trial.socket(), **asked)
        trial.used = time.time()
        if seen.get("error"):
            return {"ok": False, "error": seen["error"]}
        self._seen[self._of] = True
        out = self._told(steps, seen, before)
        if out["ok"] and out.get("picture"):
            view = {"steps": steps, "part": part, "phone": phone}
            self.job.shown = [*(s for s in self.job.shown if s["view"] != view),
                              {"of": self._shows(), "view": view, "picture": out["picture"], "before": out.get("before", "")}]
        return out

    def _page_before(self, trial: admin_try.Try, asked: Dict[str, Any]) -> Dict[str, Any]:
        """The page without the change, after the same steps: its picture, and what could not be done on it.
        Looked at once for each view of it. What goes wrong here is no word on the change."""
        view = json.dumps(asked, sort_keys=True)
        if view not in self._before:
            try:
                if self._base is None:
                    folder = self._new_folder()
                    self._base = folder
                    admin_frontend.build_page(admin_frontend.export(self.repo.work, "HEAD", folder / "base"), folder)
                self._before[view] = admin_browser.look(self._base / "page", self._base, agent=trial.socket(), **asked)
            except RuntimeError as exc:
                self._before[view] = {"error": str(exc)}
            trial.used = time.time()
        return self._before[view]

    def _told(self, steps: List[Dict[str, str]], seen: Dict[str, Any], before: Dict[str, Any]) -> Dict[str, Any]:
        """What the engine is told of a look, and the pictures kept for the admin."""
        said = next((said for said in seen["steps"] if said), "") or seen.get("no_part", "")
        out: Dict[str, Any] = {"ok": not seen["errors"] and not said}
        if seen["errors"]:
            out.update(error=f"the page broke: {seen['errors'][0]['error']}", finding="the page broke", errors=seen["errors"][:5])
        elif said:
            out.update(error=said, finding="a step could not be done")
        if any(seen["steps"]):
            out["stopped_at"] = steps[len(seen["steps"]) - 1]
        out["shows"] = _cut(seen["shows"], SHOWN_CHARS)
        if len(seen["shows"]) > SHOWN_CHARS:
            out["note"] = "This is the beginning. Name a part of the page to read the rest."
        for name, given in (("at", "at"), ("cut_off_at_an_edge", "cut_off"), ("console", "printed"),
                            ("dialogs_accepted", "asked"), ("not_loaded_because_there_is_no_network_here", "not_loaded")):
            if seen.get(given):
                out[name] = seen[given][:8] if isinstance(seen[given], list) else seen[given]
        out["seconds"] = seen["seconds"]
        if seen.get("picture"):
            pictures = [base64.b64decode(one["picture"]) for one in (before, seen) if one.get("picture")]
            if self.eyes is not None:
                out.update(self.eyes.of_the_page(pictures, steps))
            if pictures[1:]:
                out["before"] = before.get("kept") or admin_run.keep_picture(self.job, pictures[0])
                before["kept"] = out["before"]
                missing = next((said for said in before["steps"] if said), "") or before.get("no_part")
                if missing:
                    out["not_there_before"] = missing
            out["picture"] = admin_run.keep_picture(self.job, pictures[-1])
        return out

    def shown(self) -> List[Dict[str, Any]]:
        """The pictures of the change as it now stands, the last of each view: they go with the report."""
        now = self._shows()
        return [{"picture": s["picture"], "before": s["before"], **s["view"]} for s in self.job.shown if s["of"] == now][-MAX_PICTURES:]

    def _shows(self) -> str:
        """What a picture of the page depends on: the page's files, and the agent's behind it."""
        return self.repo.fingerprint([*self._files(), *self.repo.running_changes()])

    def not_opened(self, _answer: str) -> Optional[str]:
        """The engine's end-of-run check: it changed the page, and nobody has opened what it is now."""
        if self.opened >= MAX_OPENINGS or not self._files() or self._made_from() in self._seen:
            return None
        return NOT_OPENED

    def close(self) -> None:
        self._clear()
        if self._base is not None:
            shutil.rmtree(self._base, ignore_errors=True)
            self._base = None

    def _clear(self) -> None:
        if self._folder is not None:
            shutil.rmtree(self._folder, ignore_errors=True)
            self._folder, self._of = None, ""

    def _new_folder(self) -> Path:
        folder = Path(tempfile.mkdtemp(prefix="admin-engine-page-", dir=str(self.repo.work_root)))
        os.chmod(folder, 0o755)                  # a container reads the page as another user
        return folder

    def _files(self) -> List[Dict[str, str]]:
        return [row for row in self.repo.working_changes() if admin_frontend.builds(row["path"])]

    def _made_from(self) -> str:
        return self.repo.fingerprint(self._files())

    def _built(self) -> Path:
        now = self._made_from()
        if self._folder is None or self._of != now:
            self._clear()
            self._folder = self._new_folder()
            try:
                admin_frontend.build_page(self.repo.work / admin_frontend.FRONTEND, self._folder)
            except BaseException:
                self._clear()
                raise
            self._of = now
        return self._folder / "page"


class Admin:
    """The admin of the run, as the engine hears and asks them. ``listen`` answers with what they have
    said since it was last called (``admin_run.listener``). ``job``: the run whose pictures they can be shown."""

    def __init__(self, listen: Callable[[], str], job: Any = None) -> None:
        self._listen, self._job = listen, job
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

    def ask_admin(self, question: str, options: Optional[List[str]] = None, notes: str = "",
                  pictures: Optional[List[Dict[str, str]]] = None) -> Dict[str, Any]:
        """Put one question to the admin, for something the change depends on that only they can settle.
        This ends the round: your files stay as they are, and the admin's answer starts the next round.
        options: 2 to 4 short answers to choose from, when the choices are known; the admin can also
        answer in their own words. notes: what you found out and where you stand. The next round begins
        with these notes and nothing else of this one. pictures: up to 4 that open_page kept, to look at while
        they decide, each as {"picture": "4.png", "shows": "the balance as a ring"}. Not for what the
        repository, the task or a usual default already settles."""
        text = " ".join(str(question or "").split())
        if not text or len(text) > MAX_QUESTION:
            return {"ok": False, "error": f"question is one question of at most {MAX_QUESTION} characters"}
        shown = [{"picture": str(p.get("picture") or ""), "shows": " ".join(str(p.get("shows") or "").split())[:MAX_OPTION]}
                 for p in pictures or []]
        gone = [p["picture"] for p in shown if self._job is None or not admin_run.picture(self._job.id, self._job.owner, p["picture"])]
        if gone or len(shown) > MAX_PICTURES:
            return {"ok": False, "error": f"no picture {', '.join(map(repr, gone))} was kept in this run: name them as open_page did"
                    if gone else f"at most {MAX_PICTURES} pictures"}
        labels = list(dict.fromkeys(" ".join(str(o or "").split())[:MAX_OPTION] for o in options or []))
        asked = {"question": text, "options": [{"label": o} for o in labels if o][:MAX_OPTIONS],
                 "notes": str(notes or "").strip(), **({"pictures": shown} if shown else {})}
        if not ask_user.set_pending(asked):
            return {"ok": False, "error": "a question is already waiting for the admin"}
        return {"ok": True, "asked": text, "note": "This round ends here. The admin's answer starts the next one."}


__all__ = ["Admin", "ChangedAgent", "ChangedPage", "Eyes"]
