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


# The whole contract used to ride in every create-mode prompt, twice (in NOTE and again in
# plugin_draft_write's description): 1,900 characters each, most of it for cases a given request
# never meets (hooks, provenance, reproducing a reported result). Stage 132 keeps only what every
# draft needs here and moves the rest into a shipped skill, read on demand.
PACKAGE_SPEC = (
    "A tool plugin is a folder: plugin.json (name, description, license, and the tool's name, "
    "description and parameters), tool.py defining run(args: dict, files: dict) -> dict, "
    "tests.json, and files the tests use under tests/. A parameter of type file is a conversation "
    "file: its local path is in args[param] and files[param]. Output files go under out/ (a "
    "GeoJSON there reaches the map). It runs in the sandbox with no network. At least one test "
    "case needs an expected value you know is right: the host runs the cases and keeps the plugin "
    "only if they pass. A SUBAGENT (a helper with its own context that the main agent hands "
    "reading or searching to) is a different draft: one file, AGENT.md, with no code and no tests "
    "(plugin_draft_start(\"subagent\")). A VIEW is a panel of the plugin's own in the user's page "
    "(a table editor, a chart): one self-contained view.html and no tests "
    "(plugin_draft_start(\"view\")).")

GUIDE_SKILL = "writing-tool-plugins"
TEMPLATES = {"tool": "one tool that reads a file and writes an output",
             "guard": "a check that runs before named tools (allow, ask or deny)",
             "subagent": "a helper with its own context, one AGENT.md, no code",
             "view": "a panel in the user's page, one view.html",
             "skill": "steps that worked here, one SKILL.md, no code"}
GUIDE_TOPICS = {"manifest": "plugin.json's fields, limits and requirements",
                "tests": "writing cases, comparing values, and the grade",
                "debugging": "what a failing test means",
                "hooks": "a guard before a tool runs, or a check on the answer",
                "sources": "making a tool from this conversation, a repository or a paper",
                "subagents": "AGENT.md: a helper the main agent hands work to",
                "views": "a panel of the plugin's own, view.html",
                "skills": "SKILL.md: saving steps as a skill"}

NOTE = (
    "\nCREATE MODE IS ON: the user switched it on to have you write a tool plugin for them. First "
    "call plugin_gallery_search with a few words for what they want: if a tool that does it "
    "already exists, tell them which and that they can install it under Tools, and write a new "
    "one only if they still want it or none fits. Then call plugin_draft_start: it copies a "
    "working package that already passes the host's tests into the draft and returns the guide; "
    "change that package to the method asked for rather than writing one from nothing. To turn "
    "work from THIS conversation into a tool (\"make what you just did reusable\"), call "
    "plugin_draft_from_conversation; to wrap a method from a public GitHub repository, call "
    "plugin_source_repository with its address. plugin_guide(topic) has the details, one topic at "
    "a time: " + ", ".join(GUIDE_TOPICS) + ". Run the host's tests with plugin_draft_test; a "
    "failing result carries `next`, which says what that failure means. Patch one place with "
    "edit_workspace_file on plugin_draft/<path>. Submit with plugin_draft_submit: it stores a "
    "draft for the user to read and install, and it is not active until they install it. Ask the "
    "user (or state your assumption) when the method or a parameter is unclear. In your answer, "
    "say what the tool does, how it was verified (the host's grade and cases), and that it waits "
    "under Tools > Installed for the user to read and install; if the last test failed or nothing "
    "was submitted, say that and name the case that failed.\n" + PACKAGE_SPEC + "\n")


# --- the guide and the templates (stage 132) ------------------------------------------------
#
# One shipped skill, skills/writing-tool-plugins, holds the guide (SKILL.md), its references and
# two packages that pass the host's tests. Create mode reads it from disk with its own tools, so
# the guide is there whether or not the skills plugin is bound in this turn (a user can switch that
# plugin off, stage 125); outside create mode the same files are an ordinary skill.

def guide_root() -> Path:
    return Path(__file__).resolve().parent.parent / "skills" / GUIDE_SKILL


def guide_text(topic: str = "") -> str:
    """The guide's body (no topic), or one reference file. Raises ValueError naming the topics."""
    key = str(topic or "").strip().lower().removeprefix("references/").removesuffix(".md")
    if not key:
        from agent_runtime.skills import parse_frontmatter

        skill_file = guide_root() / "SKILL.md"
        return parse_frontmatter(skill_file.read_text("utf-8"), skill_file=skill_file)[1].strip()
    if key not in GUIDE_TOPICS:
        raise ValueError(f"no guide topic {topic!r}; the topics are: " + ", ".join(GUIDE_TOPICS))
    return (guide_root() / "references" / f"{key}.md").read_text("utf-8").strip()


def template_files(kind: str) -> Dict[str, bytes]:
    key = str(kind or "tool").strip().lower()
    if key not in TEMPLATES:
        raise ValueError(f"no template {kind!r}; the templates are: " + ", ".join(TEMPLATES))
    root = guide_root() / "templates" / key
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def _is_unchanged_template(files: Mapping[str, bytes]) -> Optional[str]:
    for kind in TEMPLATES:
        try:
            if dict(files) == template_files(kind):
                return kind
        except (OSError, ValueError):
            continue
    return None


# --- what to do about a failure (stage 132) -------------------------------------------------
#
# Every failing draft result carries `next`: one or two sentences, derived from the failure itself,
# saying what it means and what to do. Before this a failing case said "expected 3, got missing"
# and the model rewrote a 15 KB file five times against a cause it never saw (stage 129).

_LAST_FAILURE: Dict[str, Any] = {}
_MAX_TRACKED = 500


def _last_line(text: Any) -> str:
    lines = [ln.strip() for ln in str(text or "").strip().splitlines() if ln.strip()]
    return lines[-1][:300] if lines else ""


def _number(v: Any) -> Optional[float]:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _case_next(case: Mapping[str, Any]) -> str:
    name = case.get("name") or "the case"
    error = str(case.get("error") or "")
    if error:
        if "importing the plugin failed" in error:
            return (f"tool.py did not import ({_last_line(error)}). Fix the line the traceback "
                    "names; a module the sandbox lacks goes in plugin.json's requirements.")
        return (f"{name!r}: run raised {_last_line(error)}. Fix the line the traceback names, and "
                "return {\"error\": ...} for input the tool refuses instead of raising.")
    failed = case.get("failed") or {}
    result = case.get("result")
    missing = [k for k, v in failed.items() if (v or {}).get("got") in (["__missing__"], ("__missing__",))]
    if isinstance(result, dict) and result.get("error") and "error" not in failed:
        return (f"{name!r}: the tool refused this input with {str(result['error'])[:200]!r}, so it "
                "returned none of the expected keys. Look at called_with: the tool was handed "
                "those args and files.")
    if missing and len(missing) == len(failed):
        keys = sorted(result) if isinstance(result, dict) else []
        return (f"{name!r}: the result has no {', '.join(missing[:4])}; it returned "
                f"{', '.join(keys[:8]) or 'no keys'}. If those values come from a file, check that "
                "run opens files[param] and that nothing returns before it does.")
    for key, row in failed.items():
        want, got = (row or {}).get("expected"), (row or {}).get("got")
        w, g = _number(want), _number(got)
        if w is not None and g is not None and abs(w - g) <= 1e-6 * max(1.0, abs(w)):
            return (f"{name!r}: {key} is {got}, a rounding distance from the expected {want}. "
                    "Compare a computed float with {\"approx\": value, \"tol\": tolerance}.")
    key = next(iter(failed), "")
    row = failed.get(key) or {}
    return (f"{name!r}: {key} is {json.dumps(row.get('got'), default=str)[:160]}, expected "
            f"{json.dumps(row.get('expected'), default=str)[:160]}. Decide which of the two is "
            "wrong before changing either: an expected value has to be one you can justify "
            "without running the tool.")


def next_step(out: Mapping[str, Any], session: Optional[str] = None) -> str:
    """The sentence a draft test's result carries. Also tracks, per conversation, whether this is
    the same failure as the run before: a repeat means the last change did not touch the cause."""
    if out.get("ok"):
        _LAST_FAILURE.pop(session or "", None)
        if out.get("grade") == 3:
            return ("Every case runs, but none checks a value, so this can be kept and not listed. "
                    "Add an expected value to a case, or submit it as it is.")
        return "Every case passes. Submit it with plugin_draft_submit."
    if out.get("stage") == "checks":
        errors = [i.get("message") for i in out.get("issues") or [] if i.get("level") == "error"]
        first = str(errors[0]) if errors else "see issues"
        topic = "tests" if "test" in first.lower() else ("hooks" if "hook" in first.lower() else "manifest")
        text = (f"Nothing ran: the package's shape is wrong ({first}). Fix "
                f"{'each of the ' + str(len(errors)) + ' issues' if len(errors) > 1 else 'it'}; "
                f"plugin_guide(\"{topic}\") lists the rules.")
        signature: Any = ("checks", tuple(errors))
    else:
        failing = [c for c in out.get("cases") or [] if not c.get("ok")]
        if not failing:
            text = (f"The run produced no result ({_last_line(out.get('error')) or 'no output'}): it "
                    "timed out, was killed, or a requirement did not install. Use a smaller test "
                    "file, or drop the requirement.")
            signature = ("norun", _last_line(out.get("error")))
        else:
            text = _case_next(failing[0])
            if len(failing) > 1:
                text += f" {len(failing) - 1} more case(s) also fail."
            signature = ("tests", tuple((c.get("name"), tuple(sorted(c.get("failed") or {})),
                                         _last_line(c.get("error"))) for c in failing))
    key = session or ""
    before = _LAST_FAILURE.get(key)
    count = before[1] + 1 if before and before[0] == signature else 1
    if key not in _LAST_FAILURE and len(_LAST_FAILURE) >= _MAX_TRACKED:
        _LAST_FAILURE.pop(next(iter(_LAST_FAILURE)))
    _LAST_FAILURE[key] = (signature, count)
    if count > 1:
        text += (f" This is the same failure {count} runs in a row: the last change did not touch "
                 "its cause. Before editing again, run the case yourself with execute_code as "
                 "plugin_guide(\"debugging\") shows, calling run with the args and files in "
                 "called_with.")
    return text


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


def _own_installed(user: Any, files: Mapping[str, bytes]) -> Optional[Dict[str, Any]]:
    """The user's own tool with this draft's name that they have installed, made in create mode.
    A fix to it is a new version they update to; anything else with that name is left alone."""
    from agent_runtime import user_skills

    if user is None:
        return None
    name = (user_skills.check(files).get("name") or "").strip()
    try:
        mine = user_skills.list_for(user).get("mine") or []
    except user_skills.SkillStoreError:
        return None
    uid = user_skills._uid(user)
    for item in mine:       # the store's own records, which do not say who installed what
        if (name and item.get("name") == name and not item.get("draft")
                and item.get("kind") == "plugin"
                and (item.get("source") or {}).get("kind") == "create_mode"
                and uid and user_skills._install_of(uid, item["id"])):
            return item
    return None


def own_tool_files(user: Any, name: str) -> Dict[str, bytes]:
    """The latest files of one of the user's own tools, by name, to carry on from in a draft."""
    from agent_runtime import user_skills

    wanted = str(name or "").strip()
    mine = (user_skills.list_for(user).get("mine") or []) if user is not None else []
    item = next((i for i in mine if i.get("name") == wanted and i.get("kind") == "plugin"), None)
    if item is None:
        raise ValueError(f"the user has no tool named {wanted!r}; theirs are: "
                         + (", ".join(sorted(i["name"] for i in mine if i.get("kind") == "plugin")) or "none"))
    return {f["path"]: user_skills.file_bytes(user, item["id"], f["path"]) for f in item.get("files") or []}


def _stamped_source(session: Optional[str], files: Mapping[str, bytes]) -> Dict[str, Any]:
    """The stored record's source, decided by the host. When create mode read a repository in this
    conversation, the plugin has to say which one it derives from, and the HOST's record of that
    fetch (commit, licence) is what is kept: the licence must travel with the code whatever the
    plugin's own manifest says."""
    from agent_runtime import plugin_sources, sandboxed_plugins

    source: Dict[str, Any] = {"kind": "create_mode"}
    fetched = plugin_sources.fetched_for(session)
    try:
        provenance = sandboxed_plugins.manifest_of(files).get("provenance") or {}
    except sandboxed_plugins.PluginPackageError:
        provenance = {}
    if not fetched:
        return _stamped_paper(session, provenance, source)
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


def _paper_doi_on() -> bool:
    from agent_runtime import paper_sources

    return paper_sources.doi_enabled()


def _stamped_paper(session: Optional[str], provenance: Any, source: Dict[str, Any]) -> Dict[str, Any]:
    """A plugin that says it derives from a paper names one this conversation read (stage 235), and
    the host's record of it is kept. A paper with its repository is not built: when a repository
    was read too, the repository's rule above applies."""
    from agent_runtime import paper_sources

    if not isinstance(provenance, dict) or provenance.get("from") != "paper" or not provenance.get("sha256"):
        return source
    sha = str(provenance["sha256"])
    read = paper_sources.read_for(session)
    match = next((r for r in read if r.get("sha256") == sha), None)
    if match is None:
        names = ", ".join(f"{r['filename']} ({r['sha256'][:12]})" for r in read) or "none"
        raise ValueError(f"provenance.sha256 {sha[:12]} is not a paper read in this conversation "
                         f"(read here: {names}). Read it with plugin_source_paper and use the sha256 "
                         "it gives.")
    keys = ("sha256", "filename", "doi") + tuple(k for k in ("url", "license") if match.get(k))
    source.update(derived=True, paper={k: match.get(k) or "" for k in keys})
    return source


def reproduction_hint(files: Mapping[str, bytes], session: Optional[str]) -> Optional[str]:
    """What a passing draft needs to claim the result its source reports, or None (stage 244).

    On the scratch server (create-lumen-2, 12 trials from a paper or a repository) every trial
    tested the source's own number and wrote the source's words into ``provenance.note``, and none
    wrote a ``reproduces`` claim, so none reached grade 1. The host knows which sources this
    conversation read, so it says where the claim goes, with their sha256 or commit filled in."""
    from agent_runtime import paper_sources, plugin_sources

    try:
        manifest = json.loads(files.get("plugin.json", b"{}") or b"{}")
        cases = json.loads(files.get("tests.json", b"[]") or b"[]")
    except ValueError:
        return None
    if not isinstance(manifest, dict) or not isinstance(cases, list):
        return None
    if any(isinstance(c, dict) and c.get("reproduces") for c in cases):
        return None
    provenance = manifest.get("provenance") if isinstance(manifest.get("provenance"), dict) else {}
    said = provenance.get("from")
    papers, repos = paper_sources.read_for(session), plugin_sources.fetched_for(session)
    if said not in ("paper", "repository") and not papers and not repos:
        return None
    parts = ["No case claims to reproduce a result the source reports, so the plugin is graded 2 and "
             "its card says the expected values are the author's own. If a case checks a number the "
             "source reports, add to that case \"reproduces\": {\"quote\": \"<the source's exact "
             "words holding the number>\"}; the number in the quote must be the case's expected value "
             "to the quote's own rounding."]
    if repos:
        r = repos[-1]
        parts.append(f"For the repository, the claim also names the file holding the quote "
                     f"(\"path\": \"README.md\", say), and plugin.json's provenance is "
                     f"{{\"from\": \"repository\", \"repo\": \"{r.get('repo')}\", "
                     f"\"commit\": \"{r.get('commit')}\"}}.")
    if papers:
        r = papers[-1]
        parts.append(f"For the paper ({r.get('filename')}), plugin.json's provenance is "
                     f"{{\"from\": \"paper\", \"sha256\": \"{r.get('sha256')}\"}}.")
    elif said == "paper":
        parts.append("The host has not read the paper in this conversation: call plugin_source_paper "
                     "with its file_id, and put the sha256 it returns in provenance.")
    parts.append("Then test and submit again. If the source reports no number you can test, leave "
                 "it and tell the user why.")
    return " ".join(parts)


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

    from agent_runtime import identity, sandboxed_plugins, user_skills, view_check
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
        if not files:
            return json.dumps({"ok": False, "stage": "checks", "error": "the draft is empty",
                               "next": "Call plugin_draft_start to copy a working template into the "
                                       "draft, then change it."})
        if not sandboxed_plugins.is_package(files) and any(p.lower() == "agent.md" for p in files):
            # A subagent definition (stage 130): data, checked and not run.
            found = user_skills.check(files)
            errors = [i["message"] for i in found["issues"] if i["level"] == "error"]
            return json.dumps({"ok": found["ok"], "stage": "checks", "kind": "subagent",
                               "issues": found["issues"],
                               "note": "A subagent definition runs no code, so there is nothing "
                                       "to test; these are the host's checks.",
                               "next": "The definition passes the host's checks. Submit it with "
                                       "plugin_draft_submit." if found["ok"] else
                                       f"Fix AGENT.md ({errors[0] if errors else 'see issues'}); "
                                       "plugin_guide(\"subagents\") lists the rules."}, default=str)
        if not sandboxed_plugins.is_package(files) and any(p.lower() == "skill.md" for p in files):
            # A skill (stage 250): a procedure, checked and not run.
            found = user_skills.check(files)
            errors = [i["message"] for i in found["issues"] if i["level"] == "error"]
            return json.dumps({"ok": found["ok"], "stage": "checks", "kind": "skill",
                               "issues": found["issues"],
                               "note": "A skill runs no code, so there is nothing to test; these "
                                       "are the host's checks.",
                               "next": "The skill passes the host's checks. Submit it with "
                                       "plugin_draft_submit." if found["ok"] else
                                       f"Fix SKILL.md ({errors[0] if errors else 'see issues'}); "
                                       "plugin_guide(\"skills\") lists the rules."}, default=str)
        checked = sandboxed_plugins.check(files)
        if not checked["ok"]:
            out = {"ok": False, "stage": "checks", "issues": checked["issues"]}
            return json.dumps({"ok": False, "stage": "checks", "next": next_step(out, session),
                               "issues": checked["issues"]}, default=str)
        # A view is opened headless where the deployment has a browser for it (stage 208).
        seen = view_check.check_package(files) if checked.get("view") else None
        if not checked.get("runs_code", True) and not checked.get("view") and checked.get("panel") \
                and not checked.get("layer_rules"):
            # Only a panel (stage 222): data the page draws, read whole by the host.
            return json.dumps({
                "ok": True, "stage": "checks", "kind": "panel", "panel": checked.get("panel"),
                "warnings": [i["message"] for i in checked["issues"] if i["level"] == "warning"],
                "note": "A panel is data the page draws under Tools > Installed; nothing runs. A "
                        "prompt button puts its text in the user's message box for them to send, "
                        "and a map button changes layers already on the map.",
                "next": "Check each button's text reads well with its fields filled in, then submit "
                        "it with plugin_draft_submit."}, default=str)
        if not checked.get("runs_code", True) and not checked.get("view"):
            # Only layer rules (stage 220), with or without a panel: data the host has just read.
            return json.dumps({
                "ok": True, "stage": "checks", "kind": "layer_rules",
                "layer_rules": checked.get("layer_rules"),
                **({"panel": checked["panel"]} if checked.get("panel") else {}),
                "warnings": [i["message"] for i in checked["issues"] if i["level"] == "warning"],
                "note": "Layer rules are data the map applies to each new layer; nothing runs, and "
                        "the host has read every value (layer_rules above is what the map will get).",
                "next": "Check each rule's `when` matches the layers the user means (the tool that "
                        "makes them, their source, or a part of their name), then submit it with "
                        "plugin_draft_submit."}, default=str)
        if not checked.get("runs_code", True):
            # Only a view (stage 139): no test and no grade.
            if seen and seen.get("checked"):
                fix = view_check.next_step(seen)
                return json.dumps({
                    "ok": bool(seen["ok"]), "stage": "view", "kind": "view",
                    "next": fix or "Opened headless with one sample file, every control pressed: "
                                   "no error, no refusal, nothing blocked. Submit it with "
                                   "plugin_draft_submit.",
                    "view_check": seen, "view": checked.get("view"),
                    "warnings": [i["message"] for i in checked["issues"] if i["level"] == "warning"]},
                    default=str)
            return json.dumps({
                "ok": True, "stage": "checks", "kind": "view", "view": checked.get("view"),
                "warnings": [i["message"] for i in checked["issues"] if i["level"] == "warning"],
                "note": "A view is a page the host does not run, so there is no test and no "
                        "grade. These are the host's checks on the manifest and the page.",
                **({"view_check": seen} if seen else {}),
                "next": "The view passes the host's checks. Read view.html once more for a "
                        "request it makes without declaring the capability, then submit it with "
                        "plugin_draft_submit and tell the user it has not been opened yet."},
                default=str)
        report = sandboxed_plugins.run_tests(files)
        out = _summary(report)
        out["stage"] = "tests"
        if checked["issues"]:
            out["warnings"] = [i["message"] for i in checked["issues"] if i["level"] == "warning"]
        # `next` goes FIRST, after the verdict. A case's result can be thousands of characters (a
        # whole generated document), and a sentence after five of those is a sentence not read.
        head = {"ok": out["ok"], "grade": out["grade"], "stage": "tests", "next": next_step(out, session)}
        hint = reproduction_hint(files, session) if out["ok"] else None
        if hint:
            head["next"] = f"Every case passes. {hint}"
        if seen and seen.get("checked"):
            out["view_check"] = seen
            if not seen["ok"]:
                head["ok"] = False
                if out["ok"]:
                    head["next"] = view_check.next_step(seen)
        return json.dumps({**head, **{k: v for k, v in out.items() if k not in head}},
                          ensure_ascii=True, default=str)

    def plugin_draft_submit() -> str:
        try:
            files = draft_files(session)
            unchanged = _is_unchanged_template(files)
            if unchanged or not files:
                return json.dumps({"ok": False, "error": "the draft is empty" if not files else
                                   f"the draft is still the unchanged {unchanged!r} template",
                                   "next": "Change it to the method the user asked for (its name, "
                                           "its tool, its tests), test it, then submit."
                                   if files else "Call plugin_draft_start first."})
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
            installed = None if earlier is not None else _own_installed(user, files)
            if earlier is not None:
                # A revision of a draft nobody has installed yet: a new version of the same item.
                record = user_skills.update(user, earlier["id"], files, source=source)
            elif installed is not None:
                # A fix to a tool the user already installed (stage 139): a new version of it,
                # which their installed copy does not move to until they press Update.
                if installed.get("version") == user_skills.content_version(files):
                    return json.dumps({"ok": True, "submitted": installed["id"], "name": installed["name"],
                                       "unchanged": True,
                                       "next": "This is the version already stored. Nothing changed."})
                record = user_skills.update(user, installed["id"], files, source=source,
                                            keep_own_install=True)
                return json.dumps({
                    "ok": True, "submitted": record["id"], "name": record["name"],
                    "new_version_of_installed": True,
                    "next": "Stored as a new version of the tool the user already installed. "
                            "Their installed copy is UNCHANGED until they press Update on its row "
                            "under Tools > Installed, where they can read the new version first. "
                            "Tell them that, and what you changed."}, default=str)
            else:
                record = user_skills.create(user, files, install=False, draft=True, source=source)
        except user_skills.SignInRequired:
            return json.dumps({"ok": False, "error": "the user is not signed in, so there is no one to "
                               "keep the plugin for; the draft stays in the workspace",
                               "next": "Tell the user the draft is kept in this conversation and "
                                       "that saving it needs them to sign in."})
        except user_skills.SkillStoreError as exc:
            return json.dumps({"ok": False, "error": str(exc),
                               "issues": getattr(exc, "issues", None),
                               "next": "Nothing was stored. Run plugin_draft_test, which shows each "
                                       "case and what to do about it, fix the draft, then submit "
                                       "again."}, default=str)
        except ValueError as exc:
            return json.dumps({"ok": False, "error": str(exc),
                               "next": "Nothing was stored. Fix what the error names in "
                                       "plugin.json, then submit again."})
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
        stored = ("It is stored as a draft and is NOT active. The user reads it under "
                  "Tools > Installed (marked draft) and installs it to use it.")
        hint = reproduction_hint(files, session) if v.get("grade") == 2 else None
        return json.dumps({"ok": True, "submitted": record["id"], "name": record["name"], **extra,
                           "tool": record.get("tool"), "grade": v.get("grade"), "cases": v.get("cases"),
                           "next": stored + (f" {hint} A second submit revises this draft." if hint else "")},
                          default=str)

    def plugin_draft_start(template: str = "tool", replace: bool = False, existing: str = "") -> str:
        try:
            # `existing` carries on from one of the user's own tools (to fix or extend it in a
            # conversation that did not write it); otherwise a shipped template.
            wanted = own_tool_files(identity.personal_user(), existing) if existing else template_files(template)
            root = _draft_root(session)
            in_draft = draft_files(session)
            if in_draft and not replace:
                return json.dumps({"ok": False, "error": "the draft already has files",
                                   "draft_files": sorted(in_draft),
                                   "next": "Carry on with that draft (plugin_draft_read lists and "
                                           "reads it), or pass replace=true to discard it and "
                                           "start from the template."})
            for path in in_draft:
                _safe(root, path).unlink(missing_ok=True)
            for path, data in wanted.items():
                target = _safe(root, path)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
            _LAST_FAILURE.pop(session or "", None)
            shown = {p: b.decode("utf-8", "replace") for p, b in wanted.items()
                     if p.endswith((".json", ".py", ".md", ".html"))}
            kind = str(template or "tool").strip().lower()
            if existing:
                return json.dumps({
                    "ok": True, "existing": existing, "draft_files": sorted(wanted), "files": shown,
                    "next": "These are the user's tool as it is stored. Change what was asked for "
                            "(edit_workspace_file on plugin_draft/<path> replaces one snippet), "
                            "keep its name, run plugin_draft_test, then plugin_draft_submit: it "
                            "is stored as a new version the user updates to."}, ensure_ascii=True)
            if kind == "view":
                return json.dumps({
                    "ok": True, "template": kind, "draft_files": sorted(wanted), "files": shown,
                    "guide": guide_text("views"),
                    "next": "Change plugin.json (the name, the description, the view's title and "
                            "capabilities) and view.html to the panel asked for. The host cannot "
                            "run a page, so read it through once for an element or a function it "
                            "uses and never defines, then plugin_draft_test and submit."},
                    ensure_ascii=True)
            if kind == "skill":
                return json.dumps({
                    "ok": True, "template": kind, "draft_files": sorted(wanted), "files": shown,
                    "guide": guide_text("skills"),
                    "next": "Call plugin_draft_from_conversation for the calls this conversation "
                            "made, then rewrite SKILL.md's name, description and steps as the ones "
                            "that worked here, check it with plugin_draft_test, and submit."},
                    ensure_ascii=True)
            if kind == "subagent":
                return json.dumps({
                    "ok": True, "template": kind, "draft_files": sorted(wanted), "files": shown,
                    "guide": guide_text("subagents"),
                    "next": "Change AGENT.md's name, description, tools and instructions to the "
                            "helper asked for, check it with plugin_draft_test, then submit."},
                    ensure_ascii=True)
            return json.dumps({
                "ok": True, "template": kind,
                "draft_files": sorted(wanted), "files": shown, "guide": guide_text(),
                "next": "This package passes the host's tests as it is. Change plugin.json (the "
                        "name, the description, the tool), tool.py and tests.json to the method "
                        "asked for, replace the files under tests/, then run plugin_draft_test."},
                ensure_ascii=True)
        except (OSError, ValueError) as exc:
            return json.dumps({"ok": False, "error": str(exc)})

    def plugin_guide(topic: str = "") -> str:
        try:
            return json.dumps({"ok": True, "topic": str(topic or "").strip() or "guide",
                               "text": guide_text(topic), "topics": GUIDE_TOPICS}, ensure_ascii=True)
        except (OSError, ValueError) as exc:
            return json.dumps({"ok": False, "error": str(exc), "topics": GUIDE_TOPICS})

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
                     "file you wrapped, from the repository's root}. If the repository reports a "
                     "result for this method, test it with \"reproduces\"."
                     + (f" This snapshot is the repository's {got['path']}/, so its README.md is "
                        f"{got['path']}/README.md from the root." if got.get("path") else "")
                     + (f" You named the file {got['named_file']}: the snapshot is its directory, and "
                        f"provenance's path is {got['named_file']}." if got.get("named_file") else "")),
        }, ensure_ascii=True, default=str)

    def plugin_source_paper(file_id: Optional[str] = None, doi: Optional[str] = None) -> str:
        from agent_runtime import paper_sources

        try:
            if file_id:
                got = paper_sources.read_for_draft(session or "", file_id)
            elif doi and paper_sources.doi_enabled():
                got = paper_sources.fetch_by_doi(session or "", doi)
            elif doi:
                raise paper_sources.SourceRefused(
                    "reading a paper by its DOI is off on this deployment; ask the user to attach "
                    "the paper and pass its file_id")
            else:
                raise paper_sources.SourceRefused("pass the attached paper's file_id"
                                                  + (", or its doi" if paper_sources.doi_enabled() else ""))
        except (paper_sources.SourceRefused, ValueError, OSError) as exc:
            return json.dumps({"ok": False, "error": str(exc)})
        return json.dumps({
            "ok": True, "notice": paper_sources.UNTRUSTED, **got,
            "provenance": {"from": "paper", "sha256": got["sha256"], "url": got.get("url") or "",
                           "doi": got["doi"]},
            "next": ("Read the text with read_workspace_file (text_path). A paper describes a method "
                     "and does not run: write tool.py yourself from it. Put the provenance above in "
                     "plugin.json (add a note naming the section you followed). If the paper reports "
                     "a number on data you can include as a test file, test it with \"reproduces\": "
                     "{\"quote\": the paper's own words holding the number}. If its data is not "
                     "available, the plugin cannot reach grade 1: say so to the user."),
        }, ensure_ascii=True, default=str)

    def plugin_source_paper_by_file(file_id: str) -> str:
        # The schema without ``doi`` while reading by DOI is off: a model shown the argument
        # would try it, and the create-mode schemas have a budget (stage 272).
        return plugin_source_paper(file_id=file_id)

    def make(fn: Any, desc: str, name: Optional[str] = None) -> Any:
        return StructuredTool.from_function(func=accept_null_defaults(fn), name=name or fn.__name__,
                                            description=desc)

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
        (make(plugin_source_paper, "Read an attached paper (PDF, HTML, text) by file_id, to "
              "implement its method as a tool. Or give its DOI instead: the host fetches the "
              "paper's legally open copy, and says so when there is none.")
         if _paper_doi_on() else
         make(plugin_source_paper_by_file, "Read an attached paper (PDF, HTML, text) by file_id, "
              "to implement its method as a tool.", name="plugin_source_paper")),
        make(plugin_draft_start, "Start the draft from a working package that already passes the "
             "host's tests, and get the guide. template: "
             + "; ".join(f"{k} ({v})" for k, v in TEMPLATES.items()) + ". replace=true discards "
             "a draft that is already there. To fix or extend a tool the user already has, pass "
             "existing=<its name> instead: the draft starts from its files."),
        make(plugin_guide, "Read the guide to writing a tool plugin (no topic), or one topic: "
             + "; ".join(f"{k} ({v})" for k, v in GUIDE_TOPICS.items()) + "."),
        make(plugin_draft_write, "Write one whole file of the plugin draft: plugin.json, tool.py, "
             "tests.json, or a file under tests/. To change part of a file, use "
             "edit_workspace_file on plugin_draft/<path> instead."),
        make(plugin_draft_read, "List the files of the plugin draft (no path), or read one file."),
        make(plugin_draft_test, "Run the host's checks and the draft's own test cases in the sandbox. "
             "Returns each case's result, what failed, and `next`: what that failure means."),
        make(plugin_draft_submit, "Submit the draft. The host checks and tests it again and stores it "
             "for the user as a draft, not installed; the user reads it and installs it."),
    ]


#: Handed back when a turn's last submit was refused and none succeeded after it (stage 252).
UNSTORED_SUBMIT_OBSERVATION = (
    "The last plugin_draft_submit in this turn was refused, and no submit after it succeeded, so "
    "nothing is stored for the user: {error} A passing plugin_draft_test does not store anything. "
    "Fix what the refusal names and call plugin_draft_submit again, or say in the answer that "
    "nothing was stored and why.")


def unstored_submit(turn: Mapping[str, Any]) -> Optional[str]:
    """The create-mode plugin's ``turn_end_check`` (stage 252): an observation when the turn's
    last ``plugin_draft_submit`` was refused. On the server's run of stage 244, all nine trials
    whose submit was refused went on to a passing test, never submitted again, and answered that
    the tool was ready under Tools."""
    last = None
    for result in turn.get("tool_results") or []:
        if not isinstance(result, Mapping) or result.get("name") != "plugin_draft_submit":
            continue
        content = result.get("content")
        try:
            last = json.loads(content) if isinstance(content, str) else dict(content or {})
        except (TypeError, ValueError):
            last = {"ok": False, "error": str(content)[:300]}
    if not isinstance(last, Mapping) or last.get("ok") is not False:
        return None
    error = " ".join(str(last.get("error") or "the host refused it.").split())[:400]
    return UNSTORED_SUBMIT_OBSERVATION.format(error=error if error.endswith(".") else error + ".")


__all__ = ["DRAFT_DIR", "GUIDE_SKILL", "GUIDE_TOPICS", "NOTE", "PACKAGE_SPEC", "TEMPLATES",
           "conversation_material", "draft_files", "gallery_search", "guide_root", "guide_text",
           "make_create_tools", "next_step", "on", "requested", "reset", "set_on", "template_files",
           "UNSTORED_SUBMIT_OBSERVATION", "unstored_submit"]
