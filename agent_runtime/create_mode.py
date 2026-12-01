"""Create mode: the agent writes a tool plugin for its user (plugin-system-plan.md, "Phase 2:
create mode"; architecture stage 122).

**Only the user enters it.** The request carries ``createMode: true``, set by a control the user
switched on; the model cannot enter it on its own, so text the agent merely read cannot cause a
persistent plugin to be written (plan, "The flow", step 1).

The agent drafts in the conversation's workspace, at ``plugin_draft/`` (the directory every code run
carries into ``/work``, so ``execute_code`` can try the draft too), with four tools:

- ``plugin_draft_write(path, content)``: write one file of the draft;
- ``plugin_draft_read(path)``: list the draft, or read one file;
- ``plugin_draft_test()``: the host's checks and its test run in the sandbox
  (``sandboxed_plugins``), with each case's result. The agent's account of its own tests is not
  evidence; this is;
- ``plugin_draft_submit()``: the same checks and tests again, then the draft is stored for its owner
  as a *draft*, not installed (``user_skills.create(install=False, draft=True)``).

The owner reads it in the Tools tab (the manifest, the code, the tests and what the host found)
and installs it, or deletes it. Installing is the approval (plan, step 5). A plugin is never active
because an agent wrote it.
"""
from __future__ import annotations

import json
import logging
from contextvars import ContextVar, Token
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

logger = logging.getLogger(__name__)

DRAFT_DIR = "plugin_draft"
MAX_FILE_BYTES = 256 * 1024
MAX_DRAFT_FILES = 40

_ON: ContextVar[bool] = ContextVar("agent_create_mode", default=False)


def requested(body: Optional[Mapping[str, Any]]) -> bool:
    if not isinstance(body, Mapping):
        return False
    value = body.get("createMode", body.get("create_mode"))
    return value is True or str(value).strip().lower() in ("1", "true", "yes", "on")


def set_on(on: bool) -> Token:
    return _ON.set(bool(on))


def reset(token: Optional[Token]) -> None:
    if token is None:
        return
    try:
        _ON.reset(token)
    except (ValueError, LookupError):
        pass


def on() -> bool:
    return _ON.get()


PACKAGE_SPEC = (
    "A tool plugin is a folder: plugin.json, tool.py, tests.json, and files the tests use under "
    "tests/. plugin.json = {\"name\": \"lowercase-hyphenated\", \"description\": \"…\", "
    "\"license\": \"MIT\", \"requirements\": [pip names, only if the sandbox lacks them], \"tool\": "
    "{\"name\": \"snake_case_tool_name\", \"description\": \"what it computes and when to use "
    "it\", \"parameters\": {\"param\": {\"type\": \"string|number|integer|boolean|file\", "
    "\"description\": \"…\", \"default\": optional}}}}. A file parameter is a conversation file id; "
    "the tool receives its local path, the same in args[param] and files[param]. tool.py defines "
    "run(args: dict, files: dict) -> dict, returns "
    "JSON-serialisable values, and writes any output files under out/ (a GeoJSON there reaches the "
    "map). It runs in the sandbox with no network. tests.json = [{\"name\": \"…\", \"args\": {…}, "
    "\"files\": {\"param\": \"tests/x.geojson\"}, \"expect\": {\"key\": value, \"other.key\": "
    "{\"approx\": 1.23, \"tol\": 0.01}}}]. At least one case needs an expected value you know is "
    "right (a worked example, a hand calculation, or a number the user gave): the host runs the "
    "cases and keeps the plugin only if they pass. Measure distances and areas in a metric (UTM) "
    "projection, never in degrees. Instead of (or beside) a tool, plugin.json may declare \"hooks\": "
    "{\"before_tool\": {\"tools\": [tool names]}} with before_tool(call) returning {\"decision\": "
    "\"allow|ask|deny\", \"reason\": …} for calls {\"name\", \"args\"} to those tools, and/or "
    "{\"answer_check\": {}} with answer_check(turn) returning a note or None for {\"answer\", "
    "\"task\", \"tool_calls\"}; a test case for a hook has \"hook\" and \"call\" or \"turn\". "
    "plugin.json may also carry \"provenance\": {\"from\": \"description|conversation|repository|"
    "paper\", \"note\": \"where the method and the expected values come from\", and where they "
    "apply \"repo\", \"commit\", \"path\", \"doi\"}; the user reads it before installing. A test "
    "case for a result the source repository itself reports (in its README, a notebook output, a "
    "test) may add \"reproduces\": {\"path\": \"file in the repository\", \"quote\": \"that "
    "file's exact words holding the number\"}: the host reads that file at provenance.commit, and "
    "a plugin whose case passes on a result its source reports is graded 1. To define a SUBAGENT "
    "instead of a tool (a helper with its own context that the main agent can hand reading or "
    "searching to), the draft is ONE file, AGENT.md: front matter with name (lowercase-hyphenated), "
    "description (when to use it), optional tools (comma-separated names of your tools it may use; "
    "omit for all) and max_steps, then the instructions it works by. It runs no code, so there are "
    "no tests.")

NOTE = (
    "\nCREATE MODE IS ON: the user switched it on to have you write a tool plugin for them. First "
    "call plugin_gallery_search with a few words for what they want: if a tool that does it "
    "already exists, tell them which and that they can install it under Tools, and write a new "
    "one only if they still want it or none fits. To turn work from THIS conversation into a tool "
    "(\"make what you just did reusable\"), call plugin_draft_from_conversation: it returns the "
    "scripts that ran here and what each tool produced; wrap that code, and use those produced "
    "values as the tests' expected values, since the user has already seen them. To wrap a "
    "method from a public GitHub repository, call plugin_source_repository with its address: it "
    "returns the commit, the licence, and which functions can be called on their own. Draft it "
    "with plugin_draft_write, read it back with plugin_draft_read, run the host's tests with "
    "plugin_draft_test and fix what fails, then submit with plugin_draft_submit. Submitting stores "
    "it as a draft for the user to read and install; it is not active until they install it. Ask "
    "the user (or state your assumption) when the method or a parameter is unclear. In your answer, "
    "say what the tool does, how it was verified (the host's grade and cases), and that it waits "
    "under Tools > Installed for the user to read and install.\n" + PACKAGE_SPEC + "\n")


# --- the draft ------------------------------------------------------------------------------

def _draft_root(session: Optional[str]) -> Path:
    from agent_runtime.code_execution import session_workspace_dir

    workspace = session_workspace_dir(session) if session else None
    if workspace is None:
        raise ValueError("no code-execution workspace is available for this conversation")
    root = workspace / DRAFT_DIR
    root.mkdir(parents=True, exist_ok=True)
    return root


def _safe(root: Path, path: str) -> Path:
    from agent_runtime.user_skills import _clean_path

    clean = _clean_path(path)
    if clean is None:
        raise ValueError(f"{path!r} is not a path inside the draft (no hidden parts, no '..')")
    target = (root / clean).resolve()
    if root.resolve() not in target.parents:
        raise ValueError(f"{path!r} leaves the draft")
    return target


def draft_files(session: Optional[str]) -> Dict[str, bytes]:
    root = _draft_root(session)
    return {p.relative_to(root).as_posix(): p.read_bytes()
            for p in sorted(root.rglob("*")) if p.is_file()}


def _summary(report: Mapping[str, Any]) -> Dict[str, Any]:
    rows = []
    for r in report.get("results") or []:
        row = {"name": r.get("name"), "ok": bool(r.get("ok"))}
        if r.get("failed"):
            row["failed"] = r["failed"]
        if r.get("error"):
            row["error"] = str(r["error"])[-1200:]
        if r.get("called_with"):
            row["called_with"] = r["called_with"]   # what the tool was handed (stage 129)
        if "result" in r:
            row["result"] = r["result"]
        rows.append(row)
    out = {"ok": bool(report.get("ok")), "grade": report.get("grade"), "cases": rows}
    if report.get("error"):
        out["error"] = str(report["error"])[-1500:]
    if report.get("issues"):
        out["issues"] = report["issues"]
    return out


def _earlier_draft(user: Any, files: Mapping[str, bytes]) -> Optional[Dict[str, Any]]:
    """The owner's create-mode draft with this draft's name, while it is still a draft.

    Submitting again revises it: the re-grounding pass re-runs the loop, and a user asks for a fix
    in a later turn, and both should land on the same item. An item the owner installed, or one
    from elsewhere, is never replaced from here: an update would move the owner's own install to
    code an agent wrote, which is the approval this mode leaves to the user."""
    from agent_runtime import sandboxed_plugins, user_skills

    if user is None:
        return None
    name = (user_skills.check(files).get("name") or "").strip()
    if not name:
        return None
    try:
        mine = user_skills.list_for(user).get("mine") or []
    except user_skills.SkillStoreError:
        return None
    for item in mine:
        if (item.get("name") == name and item.get("draft")
                and (item.get("source") or {}).get("kind") == "create_mode"):
            return item
    return None


def _stamped_source(session: Optional[str], files: Mapping[str, bytes]) -> Dict[str, Any]:
    """The stored record's source, decided by the host. When create mode read a repository in this
    conversation, the plugin has to say which one it derives from, and the HOST's record of that
    fetch (commit, licence) is what is kept: the licence must travel with the code whatever the
    plugin's own manifest says."""
    from agent_runtime import plugin_sources, sandboxed_plugins

    source: Dict[str, Any] = {"kind": "create_mode"}
    fetched = plugin_sources.fetched_for(session)
    if not fetched:
        return source
    try:
        provenance = sandboxed_plugins.manifest_of(files).get("provenance") or {}
    except sandboxed_plugins.PluginPackageError:
        provenance = {}
    named = str(provenance.get("repo") or "").strip().lower() if isinstance(provenance, dict) else ""
    read = ", ".join(f"{r['repo']} at {r['commit'][:10]}" for r in fetched)
    match = next((r for r in fetched if r["repo"].lower() == named), None)
    if not isinstance(provenance, dict) or provenance.get("from") != "repository" or match is None:
        raise ValueError(f"this conversation read {read} in create mode. Say which repository the "
                         "plugin derives from in plugin.json: \"provenance\": {\"from\": "
                         "\"repository\", \"repo\": \"owner/name\", \"commit\": the full "
                         "commit}, so its licence is kept with the plugin.")
    declared = str(provenance.get("commit") or "")
    if declared and declared != match["commit"]:
        raise ValueError(f"provenance.commit is not the commit that was read ({match['commit']})")
    source.update(derived=True, repo=match["repo"], commit=match["commit"],
                  license=match.get("license") or "", url=match.get("url") or "")
    return source


MAX_RUNS_SHOWN = 8
MAX_CODE_CHARS = 6000
MAX_GALLERY_HITS = 8


def conversation_material(thread_id: Optional[str]) -> Dict[str, Any]:
    """What this conversation already did, for wrapping as a tool: the scripts ``execute_code`` ran
    (each run's source is saved as a conversation file) and the action ledger's lines (which tool
    ran with which arguments and what it produced). Both are this conversation's own records,
    read through the file store's and the ledger's own scoping."""
    from agent_runtime import session_memory
    from agent_runtime.file_store import find_files, resolve_file_id

    runs: List[Dict[str, Any]] = []
    try:
        for rec in find_files(suffix=".py", limit=MAX_RUNS_SHOWN, include_unowned=False):
            try:
                code = resolve_file_id(str(rec.get("file_id"))).read_text("utf-8", errors="replace")
            except Exception:  # noqa: BLE001 - one unreadable script must not hide the others
                continue
            runs.append({"file_id": rec.get("file_id"), "filename": rec.get("filename"),
                         "chars": len(code), "code": code[:MAX_CODE_CHARS],
                         **({"cut": True} if len(code) > MAX_CODE_CHARS else {})})
    except Exception:  # noqa: BLE001
        logger.warning("create mode: the conversation's scripts could not be listed", exc_info=True)
    produced: List[str] = []
    try:
        from agent_runtime.supervisor.graph import _ledger_lines

        produced = _ledger_lines(session_memory.get_session_actions(thread_id))
    except Exception:  # noqa: BLE001
        logger.warning("create mode: the conversation's ledger could not be read", exc_info=True)
    return {"scripts": runs, "produced": produced}


def gallery_search(user: Any, query: str) -> List[Dict[str, Any]]:
    """The caller's own tools and skills and the public ones, ranked by how many of the query's
    words their name, tool name and description hold."""
    import re as _re

    from agent_runtime import user_skills

    words = [w for w in _re.findall(r"[a-z0-9]+", str(query or "").lower()) if len(w) > 2]
    if not words:
        return []
    listing = user_skills.list_for(user)
    seen, hits = set(), []
    for where in ("mine", "installed", "market"):
        for rec in listing.get(where) or []:
            if rec.get("id") in seen:
                continue
            seen.add(rec.get("id"))
            text = " ".join(str(rec.get(k) or "") for k in ("name", "tool", "description")).lower()
            score = sum(1 for w in set(words) if w in text)
            if not score:
                continue
            row = user_skills.view(rec, user)
            hits.append((score, {
                "id": row["id"], "name": row["name"], "kind": row.get("kind"), "tool": row.get("tool"),
                "description": row["description"][:300], "by": "you" if row["mine"] else row["author"],
                "installed": row["installed"], "draft": bool(row.get("draft")),
                "verified_grade": (row.get("verification") or {}).get("grade")}))
    hits.sort(key=lambda h: (-h[0], h[1]["name"]))
    return [h for _, h in hits[:MAX_GALLERY_HITS]]


def make_create_tools(session: Optional[str], thread_id: Optional[str] = None) -> List[Any]:
    from langchain_core.tools import StructuredTool

    from agent_runtime import identity, sandboxed_plugins, user_skills
    from agent_runtime.tool_args import accept_null_defaults

    def plugin_draft_write(path: str, content: str) -> str:
        try:
            root = _draft_root(session)
            target = _safe(root, path)
            data = str(content or "").encode("utf-8")
            if len(data) > MAX_FILE_BYTES:
                return json.dumps({"ok": False, "error": f"a draft file is at most {MAX_FILE_BYTES // 1024} KB"})
            if not target.exists() and len(draft_files(session)) >= MAX_DRAFT_FILES:
                return json.dumps({"ok": False, "error": f"a draft has at most {MAX_DRAFT_FILES} files"})
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            return json.dumps({"ok": True, "wrote": target.relative_to(root).as_posix(), "bytes": len(data),
                               "draft_files": sorted(draft_files(session))})
        except ValueError as exc:
            return json.dumps({"ok": False, "error": str(exc)})

    def plugin_draft_read(path: str = "") -> str:
        try:
            files = draft_files(session)
            if not path:
                return json.dumps({"ok": True, "files": {p: len(b) for p, b in files.items()}})
            target = _safe(_draft_root(session), path)
            if not target.is_file():
                return json.dumps({"ok": False, "error": f"no {path!r} in the draft", "files": sorted(files)})
            return json.dumps({"ok": True, "path": path, "content": target.read_text("utf-8", errors="replace")})
        except ValueError as exc:
            return json.dumps({"ok": False, "error": str(exc)})

    def plugin_draft_test() -> str:
        try:
            files = draft_files(session)
        except ValueError as exc:
            return json.dumps({"ok": False, "error": str(exc)})
        if not sandboxed_plugins.is_package(files) and any(p.lower() == "agent.md" for p in files):
            # A subagent definition (stage 130): data, checked and not run.
            found = user_skills.check(files)
            return json.dumps({"ok": found["ok"], "stage": "checks", "kind": "subagent",
                               "issues": found["issues"],
                               "note": "A subagent definition runs no code, so there is nothing "
                                       "to test; these are the host's checks."}, default=str)
        checked = sandboxed_plugins.check(files)
        if not checked["ok"]:
            return json.dumps({"ok": False, "stage": "checks", "issues": checked["issues"]}, default=str)
        report = sandboxed_plugins.run_tests(files)
        out = _summary(report)
        out["stage"] = "tests"
        if checked["issues"]:
            out["warnings"] = [i["message"] for i in checked["issues"] if i["level"] == "warning"]
        return json.dumps(out, ensure_ascii=True, default=str)

    def plugin_draft_submit() -> str:
        try:
            files = draft_files(session)
            user = identity.personal_user()
            earlier = _earlier_draft(user, files)
            if earlier is not None and earlier.get("version") == user_skills.content_version(files):
                v = earlier.get("verification") or {}
                return json.dumps({"ok": True, "submitted": earlier["id"], "name": earlier["name"],
                                   "unchanged": True, "grade": v.get("grade"),
                                   "next": "This exact draft was already submitted and waits under "
                                           "Tools > Installed for the user to read and install."},
                                  default=str)
            source = _stamped_source(session, files)
            if earlier is not None:
                # A revision of a draft nobody has installed yet: a new version of the same item.
                record = user_skills.update(user, earlier["id"], files, source=source)
            else:
                record = user_skills.create(user, files, install=False, draft=True, source=source)
        except user_skills.SignInRequired:
            return json.dumps({"ok": False, "error": "the user is not signed in, so there is no one to "
                               "keep the plugin for; the draft stays in the workspace"})
        except user_skills.SkillStoreError as exc:
            return json.dumps({"ok": False, "error": str(exc),
                               "issues": getattr(exc, "issues", None)}, default=str)
        except ValueError as exc:
            return json.dumps({"ok": False, "error": str(exc)})
        v = record.get("verification") or {}
        extra: Dict[str, Any] = {}
        if v.get("reproduces"):
            extra["reproduces"] = v["reproduces"]["claims"]
        if v.get("reproduction_unchecked"):
            extra["reproduction_unchecked"] = v["reproduction_unchecked"]
        src = record.get("source") or {}
        if src.get("derived") and not src.get("license"):
            extra["sharing"] = (f"{src.get('repo')} has no licence, so this can be kept and used "
                                "privately but not shared or listed. Tell the user.")
        return json.dumps({"ok": True, "submitted": record["id"], "name": record["name"], **extra,
                           "tool": record.get("tool"), "grade": v.get("grade"), "cases": v.get("cases"),
                           "next": "It is stored as a draft and is NOT active. The user reads it under "
                                   "Tools > Installed (marked draft) and installs it to use it."},
                          default=str)

    def plugin_gallery_search(query: str) -> str:
        hits = gallery_search(identity.personal_user(), query)
        return json.dumps({"ok": True, "matches": hits,
                           "note": ("Installing is the user's own step, under Tools: you cannot "
                                    "install one for them." if hits else
                                    "Nothing the user has or that is public matches these words.")},
                          default=str)

    def plugin_draft_from_conversation() -> str:
        material = conversation_material(thread_id)
        if not material["scripts"] and not material["produced"]:
            return json.dumps({"ok": False, "error": "this conversation has no code run and no tool "
                               "result to build from yet; ask the user what the tool should do"})
        return json.dumps({"ok": True, **material,
                           "next": "Wrap the script as tool.py's run(args, files), turning what was "
                                   "fixed in it into parameters. Take the tests' expected values "
                                   "from `produced`, and set provenance.from to \"conversation\"."},
                          ensure_ascii=True, default=str)

    def plugin_source_repository(url: str, path: str = "", ref: str = "") -> str:
        from agent_runtime import plugin_sources, skill_sources

        try:
            got = plugin_sources.fetch_for_draft(session or "", url, path=path, ref=ref)
        except (skill_sources.SourceError, plugin_sources.SourceRefused, ValueError) as exc:
            return json.dumps({"ok": False, "error": str(exc)})
        licence = got["license"]
        return json.dumps({
            "ok": True, "notice": plugin_sources.UNTRUSTED, **got,
            "license_note": (f"Licensed {licence}: say so in plugin.json's license." if licence else
                             "The repository has NO licence: a plugin made from it can be kept and "
                             "used privately but not shared. Leave plugin.json's license empty "
                             "(\"\"), since you cannot grant one, and tell the user."),
            "next": ("Read files with read_workspace_file (paths as listed); a code run can import "
                     f"them from /work/{got['snapshot']}. Copy the code you wrap INTO tool.py: the "
                     "plugin has to be self-contained. Set provenance to {\"from\": \"repository\", "
                     f"\"repo\": \"{got['repo']}\", \"commit\": \"{got['commit']}\", \"path\": the "
                     "file you wrapped}. If the repository reports a result for this method, test "
                     "it with \"reproduces\"."),
        }, ensure_ascii=True, default=str)

    def make(fn: Any, desc: str) -> Any:
        return StructuredTool.from_function(func=accept_null_defaults(fn), name=fn.__name__, description=desc)

    return [
        make(plugin_gallery_search, "Search the tools and skills the user already has, and the "
             "public ones, by a few words. Call it before writing a new tool."),
        make(plugin_draft_from_conversation, "What this conversation already did, to turn into a "
             "tool: the scripts that ran here (with their code) and what each tool produced."),
        make(plugin_source_repository, "Read a public GitHub repository to wrap one of its methods "
             "as a tool: give its address (owner/repo or a github.com URL), and optionally a "
             "directory and a branch, tag or commit. Returns the pinned commit, the licence, its "
             "files (copied into the workspace to read) and which functions can be called on "
             "their own."),
        make(plugin_draft_write, "Write one file of the tool plugin you are drafting (create mode). "
             + PACKAGE_SPEC),
        make(plugin_draft_read, "List the files of the plugin draft (no path), or read one file."),
        make(plugin_draft_test, "Run the host's checks and the draft's own test cases in the sandbox. "
             "Returns each case's result and what failed; fix and run again until every case passes."),
        make(plugin_draft_submit, "Submit the draft. The host checks and tests it again and stores it "
             "for the user as a draft, not installed; the user reads it and installs it."),
    ]


__all__ = ["DRAFT_DIR", "NOTE", "PACKAGE_SPEC", "conversation_material", "draft_files",
           "gallery_search", "make_create_tools", "on", "requested", "reset", "set_on"]
