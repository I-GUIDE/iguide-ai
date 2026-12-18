"""The `execute_code` tool — run/debug code in the sandbox (see code_execution.py)."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple
from agent_runtime.tool_args import accept_null_defaults
from agent_runtime.extraction_flag import extraction_enabled

# Bounds on how much gets auto-staged into a sandbox run (conversation files +
# explicitly requested files). Keeps a large session from blowing up disk/time on a shared
# deployment. A local experiment (AGENT_MODE=local) has no size cap unless one is set: the
# budget protects a server other people use, and on a laptop it only refused a 306 MB raster
# the user had chosen to analyse.
#
# The file count was 20 until stage 334. On 2026-12-18 a user uploaded the 50 USDA state profile
# PDFs (about 1 MB each) and the agent could only ever read the first 20: what fits the size
# budget easily should not be refused by the count. 50 is one upload of a typical per-state set.
DEFAULT_MAX_INPUT_FILES = 50
DEFAULT_MAX_INPUT_MB = 200


def _max_input_files() -> int:
    try:
        return max(1, int(os.getenv("AGENT_CODE_EXEC_MAX_INPUT_FILES", str(DEFAULT_MAX_INPUT_FILES))))
    except (TypeError, ValueError):
        return DEFAULT_MAX_INPUT_FILES


def _local_mode() -> bool:
    try:
        from agent_runtime import deployment_mode
        return deployment_mode.is_local()
    except Exception:  # noqa: BLE001 — an unreadable mode keeps the cap
        return False


def _max_input_bytes() -> Optional[int]:
    """Total bytes one run may stage, or None for no cap.

    An explicit AGENT_CODE_EXEC_MAX_INPUT_MB always wins. Unset, a deployment gets
    DEFAULT_MAX_INPUT_MB and a local experiment gets no cap."""
    raw = (os.getenv("AGENT_CODE_EXEC_MAX_INPUT_MB") or "").strip()
    if not raw:
        if _local_mode():
            return None
        raw = str(DEFAULT_MAX_INPUT_MB)
    try:
        mb = float(raw)
    except (TypeError, ValueError):
        mb = DEFAULT_MAX_INPUT_MB
    if mb != mb:            # nan: not a budget
        mb = DEFAULT_MAX_INPUT_MB
    if mb == float("inf"):  # "inf" says no cap; int() of it would raise mid-staging
        return None
    return int(max(1.0, mb) * 1024 * 1024)


def _resolve_input_file(ref: str) -> Tuple[Path, Optional[Dict[str, Any]]]:
    """Resolve an uploaded ``file_id`` (or an allowed local path) to a host path.

    Returns ``(host_path, record_or_None)``.  Raises ``ValueError`` if the
    reference cannot be resolved.
    """
    from agent_runtime.file_store import get_file_record, resolve_file_id

    ref = str(ref or "").strip()
    if not ref:
        raise ValueError("empty file reference")
    record = get_file_record(ref)
    if record:
        return resolve_file_id(ref), record
    # Fall back to an allowed local path (same policy as the file tools).
    from agent_runtime.langchain_file_tools import _resolve_allowed_path

    path, rec = _resolve_allowed_path(ref, must_exist=True)
    return path, rec


def _free_dest(filename: str, taken: Any) -> str:
    """A name in the work dir that nothing has claimed, derived from ``filename``.

    Reached only when every name a file could use is taken by another input. An ugly name the
    model can open beats a file it cannot reach at all.

    ``taken`` must include the names later inputs will legitimately own, not just the ones
    already handed out: searching only the latter let a derived name land on a filename a
    subsequent input actually has, and that input then lost its own name and became reachable
    by file_id alone — or, with no file_id, not at all.
    """
    base = str(filename or "input")
    head, dot, tail = base.rpartition(".")
    stem, suffix = (head, "." + tail) if dot and head else (base, "")
    n = 2
    while f"{stem}_{n}{suffix}" in taken:
        n += 1
    return f"{stem}_{n}{suffix}"


def _build_staging(refs: List[str], first: Sequence[str] = ()) -> Tuple[List[Dict[str, str]], List[Dict[str, Any]], List[Dict[str, str]], List[Dict[str, Any]]]:
    """Resolve file references into copy specs for the sandbox work dir.

    Each resolved file is staged under BOTH its file_id and its original filename.
    Dedupes by resolved host path and enforces file-count / total-size caps.

    ``first`` are the refs the run asked for (its ``input_files`` and the ids its code names).
    They claim the caps before the conversation's other files (stage 334). The order of
    ``refs`` still decides who owns a contested filename; ``first`` only decides who gets in.

    Returns ``(staging_specs, staged_info, errors, skipped)``.
    """
    staging: List[Dict[str, str]] = []
    staged_info: List[Dict[str, Any]] = []
    errors: List[Dict[str, str]] = []
    skipped: List[Dict[str, Any]] = []

    max_files = _max_input_files()
    max_bytes = _max_input_bytes()
    seen_sources: set[str] = set()
    total_bytes = 0

    # PASS 1 — resolve, dedupe by source, and apply the caps. Names are not handed out yet:
    # who owns a contested filename depends on the whole list, so it cannot be decided while
    # walking it.
    resolved: List[Dict[str, Any]] = []
    # The caps are applied to the requested refs first. Until stage 334 they were applied in
    # `refs` order, which puts the conversation's files first: with 51 attached, every run got
    # the same 20, and a run that listed the 21st in `input_files` was told it was skipped.
    wanted = {str(r) for r in first}
    position = {str(r): i for i, r in enumerate(refs)}
    for ref in sorted(refs, key=lambda r: (str(r) not in wanted, position[str(r)])):
        try:
            host_path, record = _resolve_input_file(ref)
        except Exception as exc:
            errors.append({"ref": str(ref), "error": str(exc)})
            continue
        src = str(host_path)
        if src in seen_sources:  # same file referenced by id and filename/path
            continue
        try:
            size = int((record or {}).get("size_bytes") or host_path.stat().st_size)
        except OSError:
            size = 0
        filename = (record or {}).get("filename") or host_path.name
        if len(resolved) >= max_files:
            skipped.append({"ref": str(ref), "filename": filename,
                            "reason": "max input files exceeded", "limit": max_files})
            continue
        if max_bytes is not None and total_bytes + size > max_bytes:
            skipped.append({"ref": str(ref), "filename": filename,
                            "reason": "max total input size exceeded",
                            "limit_bytes": max_bytes, "size_bytes": size})
            continue
        seen_sources.add(src)
        total_bytes += size
        resolved.append({"ref": str(ref), "src": src, "filename": filename,
                         "file_id": (record or {}).get("file_id")})
    resolved.sort(key=lambda e: position[e["ref"]])   # naming below runs in `refs` order

    # PASS 2 — allocate names.
    #
    # A file_id is unique by construction, so every input that has one keeps it. The human
    # FILENAME is what gets contested, and it goes to the LAST input that claims it.
    #
    # That direction is the fix. `refs` arrives oldest-first — the session's earlier files,
    # then this turn's uploads (get_session_files is documented as returning ids oldest
    # first) — so handing the plain name to the FIRST claimant gave it to a file from an
    # earlier turn. Upload a corrected data.csv, ask about it, and the peer opened the name it
    # was given in the question and read the previous turn's data instead: a wrong answer with
    # nothing on the surface to show for it. The reverse mistake — asking for an older file by
    # bare name after re-uploading a different one under that name — is both rarer and
    # ambiguous to a human reader too.
    filename_owner: Dict[str, int] = {}
    for i, entry in enumerate(resolved):
        if entry["filename"]:
            filename_owner[str(entry["filename"])] = i

    # Every name that will legitimately be owned, so a derived fallback cannot take one.
    taken: set[str] = {str(e["file_id"]) for e in resolved if e["file_id"]} | set(filename_owner)

    for i, entry in enumerate(resolved):
        names: List[str] = []
        if entry["file_id"]:
            names.append(str(entry["file_id"]))
        filename = str(entry["filename"] or "")
        if filename and filename_owner.get(filename) == i and filename not in names:
            names.append(filename)
        if not names:
            dest = _free_dest(filename or "input", taken)
            taken.add(dest)
            names.append(dest)
        for dest in names:
            staging.append({"source": entry["src"], "dest": dest})
        # `available_as` is what the model is told to open, so it must be the names this file
        # ACTUALLY has — not the ones it would have had if nothing else were staged.
        staged_info.append({"ref": entry["ref"], "file_id": entry["file_id"],
                            "filename": entry["filename"], "available_as": names})

    return staging, staged_info, errors, skipped


def _skipped_note(skipped: List[Dict[str, Any]], staged: int) -> str:
    """One sentence on what was left out of the run and how to choose, so a model that meets
    the cap reads the cause rather than probing the working directory to find it."""
    by_count = [s for s in skipped if s.get("reason") == "max input files exceeded"]
    by_size = [s for s in skipped if s.get("reason") == "max total input size exceeded"]
    parts = []
    if by_count:
        parts.append(f"{len(by_count)} file(s) were not copied into this run: a run gets at most "
                     f"{by_count[0].get('limit')} input files")
    if by_size:
        mb = int(by_size[0].get("limit_bytes") or 0) // (1024 * 1024)
        parts.append(f"{len(by_size)} file(s) were not copied in because the run's inputs may "
                     f"total at most {mb} MB")
    return ("; ".join(parts) + f". {staged} were copied. Files listed in input_files or named in "
            "the code are copied before the conversation's other files, so list the ones this "
            "run needs, and work through the rest in further runs.")


def _task_text() -> str:
    """The user's request and the plan, from the code peer's brief, without the data-source
    catalogue appended to it: that catalogue is the same every turn and full of distances
    ("within 1 km") that are not this task's parameters."""
    try:
        from agent_runtime import turn_log
        brief = turn_log.active_brief() or ""
    except Exception:  # noqa: BLE001
        return ""
    return brief.split("Data sources reachable here", 1)[0].strip()


def _earlier_code() -> List[str]:
    """The code of this turn's execute_code calls so far (the turn log records a call before it
    runs, so the current one is among them; it is the same code, so that changes nothing). A
    stated value one of them used is not asked of the runs after it (code_watch)."""
    try:
        from agent_runtime import turn_log
        log = turn_log.active()
        if log is None:
            return []
        out: List[str] = []
        for call in log.calls():
            args = call.get("args")
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except ValueError:
                    continue
            if call.get("tool") == "execute_code" and isinstance(args, dict) \
                    and isinstance(args.get("code"), str):
                out.append(args["code"])
        return out
    except Exception:  # noqa: BLE001 - a missing log only costs the earlier-run credit
        return []


def _run_watch(executor: Any, staging: List[Dict[str, str]], label: Optional[str],
               purpose: Optional[str] = None) -> Any:
    """A code_watch.RunWatch for this run, or None for an executor that cannot take one."""
    import inspect

    try:
        if "watch" not in inspect.signature(executor.execute).parameters:
            return None
        from agent_runtime import code_watch
    except (TypeError, ValueError, ImportError):
        return None
    inputs: List[Dict[str, Any]] = []
    seen: set = set()
    for spec in staging:
        src = str(spec.get("source") or "")
        if not src or src in seen:
            continue
        seen.add(src)
        try:
            size_mb = round(Path(src).stat().st_size / 1e6, 1)
        except OSError:
            size_mb = None
        inputs.append({"name": spec.get("dest"), "path": src, "size_mb": size_mb})
    # code and timeout are filled in by the executor, which knows the source it really runs
    # (an entrypoint's file) and the limit after the cap.
    return code_watch.RunWatch(code="", timeout=0, label=str(label or ""), brief=_task_text(),
                               earlier_code=_earlier_code(), inputs=inputs, purpose=_clean_purpose(purpose))


def _clean_purpose(purpose: Optional[str]) -> str:
    """The phrase that completes "Executing code to …", as the user will read it."""
    text = " ".join(str(purpose or "").split()).rstrip(".")
    if text.lower().startswith("to "):
        text = text[3:]
    return text[:120]


# The shape of every id the store mints (file_store: f"file_{uuid4().hex[:12]}"). Bounded on both
# sides so a longer identifier that merely contains one is not read as one.
_MINTED_FILE_ID = re.compile(r"(?<![A-Za-z0-9_])file_[0-9a-f]{12}(?![A-Za-z0-9_])")


def _file_ids_named_in(source: str) -> List[str]:
    """The file_ids the program names literally, first-seen order, each once.

    Every tool that makes a file (admin_boundary, overpass_search, add_map_layer, an upload)
    hands the model a file_id, and staging puts each input under that file_id as well as its
    filename. But it staged only what `input_files` listed, so a program that simply opened what
    it had been given, gpd.read_file("file_2272c8426ec9"), ran against an empty directory. In all
    three live turns of 2026-10-08 that was the first run: the model listed the directory, found
    nothing, and retried with `input_files`. Code that NAMES an id is asking for that file.

    Only minted ids are taken. Anything else the code mentions is a path or a filename, which a
    scan of program text cannot tell apart from a string it builds for some other purpose.
    """
    return list(dict.fromkeys(_MINTED_FILE_ID.findall(str(source or ""))))


def _readable_ids(ids: List[str]) -> Tuple[List[str], List[Dict[str, str]]]:
    """Split ids the code names into those THIS caller may read and those it may not.

    Through ``get_file_record`` only, the lookup an explicit ``input_files`` id gets, with its
    owner check (Stage 30). Another user's id is refused the same way as one never minted. The
    path fallback ``_resolve_input_file`` has is deliberately not used here: a token found in
    program text is never read as a host path.
    """
    from agent_runtime.file_store import get_file_record

    readable: List[str] = []
    refused: List[Dict[str, str]] = []
    for fid in ids:
        if get_file_record(fid):
            readable.append(fid)
        else:
            refused.append({"ref": fid, "error": "named in the code, but no file you can read "
                                                 "has this file_id"})
    return readable, refused


def _record_reads(staged_info: List[Dict[str, Any]], code: str, entrypoint: Optional[str],
                  session_id: Optional[str]) -> None:
    """The run's reads, in its lineage (agent_runtime/lineage.py, stage 56): every staged input,
    and every file an earlier run left in the workspace that the program names. The second is
    what the Sources line lost: a run that reopened `ndvi_county_final.npy` from the workspace
    was given nothing, so the Planetary Computer scenes behind it were never reached (T08L,
    threeway-bridge-fix4)."""
    from agent_runtime import lineage

    g = lineage.active()
    if g is None or lineage.current_call() is None:
        return
    staged = set()
    for f in staged_info:
        if f.get("file_id"):
            staged.add(str(f["file_id"]))
            lineage.record_read(str(f["file_id"]), via="staged", filename=f.get("filename"))
    source = code or ""
    if entrypoint and session_id:
        from agent_runtime.code_execution import resolve_workspace_file

        source += "\n" + entrypoint
        try:
            source += "\n" + resolve_workspace_file(session_id, entrypoint).read_text(
                encoding="utf-8", errors="replace")
        except (OSError, ValueError):
            pass
    known = dict(g.workspace)
    if session_id:
        from agent_runtime.code_execution import session_workspace_listing
        from agent_runtime.file_store import find_files

        # Files an earlier process wrote: the newest output of that name in this conversation.
        for item in session_workspace_listing(session_id, limit=500):
            name = str(item.get("name") or "")
            if name in known or not lineage.workspace_reads(source, {name: ""}):
                continue
            hits = [r for r in find_files(name=name, kind="output", limit=5)
                    if r.get("filename") == name.rsplit("/", 1)[-1]]
            if hits:
                known[name] = str(hits[0]["file_id"])
    for name, fid in lineage.workspace_reads(source, known):
        if fid and fid not in staged:
            lineage.record_read(fid, via="workspace", filename=name)


def _record_outputs(payload: Dict[str, Any]) -> None:
    """A run's written files become the workspace a later run can name (see _record_reads)."""
    from agent_runtime import lineage

    g = lineage.active()
    if g is None or lineage.current_call() is None:
        return
    for art in payload.get("artifacts") or []:
        if (isinstance(art, dict) and art.get("file_id") and art.get("filename")
                and art.get("kind") != "source"):
            g.workspace[str(art["filename"])] = str(art["file_id"])


def _names_file(source: str, filename: str) -> bool:
    """Whether the program text names ``filename`` as a whole file name.

    Bounded so a longer name that merely contains it does not count: 'my_data.csv' and
    'data.csv.bak' do not name data.csv. A directory in front ('./data.csv', 'out/data.csv')
    still does, since the file may be what that path means, and staging it costs nothing if not.
    """
    if not filename:
        return False
    pattern = r"(?<![\w.\-])" + re.escape(filename) + r"(?![\w\-]|\.\w)"
    return re.search(pattern, source) is not None


def _conversation_files_named_in(source: str, taken: set, workspace: Optional[Path]
                                 ) -> List[Dict[str, Any]]:
    """Files of THIS conversation and THIS owner whose filename the program names, one record
    per name (the newest), skipping names the run will already have.

    The filename half of what ``_file_ids_named_in`` does for ids. A tool's answer names its
    file both ways, and code opens either: "Champaign_County.geojson" failed a first run just as
    "file_2272c8426ec9" did, in the 2026-10-08 replays and PR #85's. A filename is not unique the
    way an id is, so it is looked up only among this conversation's own files, through the
    store's scoped lookup (``find_files``, Stages 21/30) and then the owner compared exactly:
    never the legacy pool, never another conversation of the same user, never a raw path.

    Skipped, so the scan only fills a gap and never changes which file a name means:
    * a name already taken by a listed or attached input, whose own allocation stands;
    * a name the conversation's workspace already holds. A file there is one an earlier run
      WROTE (staged inputs are never copied back unchanged), and the program means that one.
    """
    from agent_runtime.file_store import current_owner, current_session, find_files, record_owner

    session = current_session()
    if not session or not source:
        return []
    owner = current_owner()
    chosen: Dict[str, Dict[str, Any]] = {}
    # Newest first, so the first record seen under a name is the one a lookup by that name finds.
    for record in find_files(session=session, include_unowned=False, limit=500):
        filename = str(record.get("filename") or "")
        if (not filename or filename in chosen or filename in taken
                or record.get("session") != session or record_owner(record) != owner):
            continue
        if workspace is not None and (workspace / filename).exists():
            continue
        if _names_file(source, filename):
            chosen[filename] = record
    return list(chosen.values())


# Appended to execute_code's description only while the extraction bundle is on
# (agent_runtime/extraction_flag.py): it describes the gate and the mounted library, and a
# model told about a library that is not mounted guesses at it.
_EXTRACTION_NOTE = (
    # Stated here because a peer that skips kb_method_search will otherwise GUESS the
    # package name: one run guessed `from method_library import ...` (the host
    # directory name) and failed with ModuleNotFoundError. The importable package is
    # `iguide_methods`, whatever the mount is called.
    # A declaration is the only way to range-check a number. It is no longer the only way a
    # number reaches the gate (agent_runtime/measured_outputs.py): with this note, deepseek
    # declared in 48 of 117 gate runs (stack-live-cases); without it, in 0 (every phase run).
    "VERIFICATION: a deterministic invariant gate inspects your live frames after the "
    "run (projected-CRS-before-measuring, entirely-null columns, join cardinality) and "
    "returns findings in `verification`. If it reports a failure, FIX AND RE-RUN — a "
    "failed gate means the reported numbers are not verified and the answer will say "
    "so. For any number your answer will quote, ASSIGN a module-level dict "
    "IGUIDE_OUTPUTS = {\"name\": {\"value\": 25000, \"unit\": \"metres\"}} "
    "(optional \"min\"/\"max\" get range-checked); the gate reads the variable, so "
    "printing it checks nothing, and a null unit blocks verification. "
    "The I-GUIDE METHOD LIBRARY is importable in the sandbox as the package "
    "`iguide_methods` — extracted, independently callable functions from platform "
    "elements, already present with NO install and NO network. Get an exact, "
    "version-pinned import line from `kb_method_search` / `get_method_contract` "
    "rather than guessing a module path, and still declare the method's own "
    "`dependencies` (e.g. geopandas), which are NOT preinstalled."
)


def make_code_execution_tools(
    executor: Optional[Any] = None,
    default_input_file_ids: Optional[List[str]] = None,
    session_id: Optional[str] = None,
) -> List[Any]:
    """Build the `execute_code` StructuredTool (container-per-run sandbox).

    ``default_input_file_ids`` are the files attached to the current conversation;
    they are auto-staged into EVERY run so the model can read them without naming
    them, and are unioned (deduped) with any explicit ``input_files`` it passes.

    ``session_id`` makes the sandbox workspace PERSIST across calls within a turn, so a
    multi-step workflow can build state (step 2 reads what step 1 wrote). Without it every
    call gets a throwaway directory, which is what made multi-step analysis impossible.
    """
    from langchain_core.tools import StructuredTool

    from agent_runtime.code_execution import get_code_executor, sandbox_capability_note

    default_ids = [str(x).strip() for x in (default_input_file_ids or []) if str(x).strip()]

    def execute_code(
        code: str = "",
        language: str = "python",
        timeout_seconds: Optional[int] = None,
        dependencies: Optional[List[str]] = None,
        input_files: Optional[List[str]] = None,
        label: Optional[str] = None,
        entrypoint: Optional[str] = None,
        purpose: Optional[str] = None,
    ) -> str:
        ex = executor or get_code_executor()

        # Union: conversation-attached files (auto) first, then any explicitly
        # named files, order-preserving and deduped.
        explicit = [str(r).strip() for r in (input_files or []) if str(r).strip()]
        # …then every file_id the program itself names. An entrypoint run has no inline
        # source, so its file is what gets read; a file the workspace refuses names nothing.
        source = code or ""
        if entrypoint and not source.strip() and session_id:
            try:
                from agent_runtime.code_execution import resolve_workspace_file
                source = resolve_workspace_file(session_id, entrypoint).read_text(
                    encoding="utf-8", errors="replace")
            except (ValueError, OSError):
                source = ""
        listed = set(default_ids) | set(explicit)
        named, refused = _readable_ids(
            [fid for fid in _file_ids_named_in(source) if fid not in listed])
        refs = list(dict.fromkeys([*default_ids, *explicit, *named]))
        # An attached file the code names is asked for too, though it needs no lookup: the
        # agent typed the 21st file's id into its code on 2026-12-18 and it was still skipped.
        attached = set(default_ids)
        asked = [*explicit, *named,
                 *[fid for fid in _file_ids_named_in(source) if fid in attached]]
        staging, staged_info, input_errors, skipped = _build_staging(refs, first=asked)
        # …and every file of this conversation the program names by FILENAME, unless a name is
        # one the run already has. Looked up after the first allocation, so it can see which.
        taken = {str(n) for info in staged_info for n in info.get("available_as") or []}
        workspace = None
        if session_id:
            from agent_runtime.code_execution import session_workspace_dir
            workspace = session_workspace_dir(session_id)
        by_name = {str(r["file_id"]): r for r in _conversation_files_named_in(source, taken, workspace)}
        if by_name:
            refs = list(dict.fromkeys([*refs, *by_name]))
            staging, staged_info, input_errors, skipped = _build_staging(
                refs, first=[*asked, *by_name])
        for info in staged_info:
            if info.get("ref") in named or info.get("ref") in by_name:
                info["staged_because"] = "named in the code"
        input_errors = [*input_errors, *refused]
        try:
            _record_reads(staged_info, code, entrypoint, session_id)
        except Exception:  # noqa: BLE001 - provenance never costs the run
            pass

        # `label` only names the saved source, so pass it optionally: an executor
        # implementing the older signature (or a test double) still works.
        extra = {"label": label} if label else {}
        if session_id:
            extra["session"] = session_id   # durable workspace across runs in this conversation
        if entrypoint:
            extra["entrypoint"] = entrypoint  # run a file already in that workspace
        watch = _run_watch(ex, staging, label, purpose)
        if watch is not None:
            extra["watch"] = watch  # heartbeat, Stop, and the concurrent review (code_watch)
        result = ex.execute(
            code,
            language=language,
            timeout=timeout_seconds,
            dependencies=dependencies,
            input_files=staging,
            **extra,
        )
        payload = result.to_dict()
        try:
            _record_outputs(payload)
        except Exception:  # noqa: BLE001
            pass
        if staged_info:
            payload["input_files"] = staged_info
        if input_errors:
            payload["input_file_errors"] = input_errors
        if skipped:
            payload["input_files_skipped"] = skipped
            payload["input_files_note"] = _skipped_note(skipped, len(staged_info))
        if session_id:
            # Tell the model the workspace persists; otherwise it will not use it and will
            # keep re-deriving state it already computed.
            payload["workspace"] = {
                "persistent": True,
                "note": "Files you write persist for the rest of this conversation; a later "
                        "execute_code call can read them from the working directory.",
            }
        return json.dumps(payload, ensure_ascii=True, default=str)

    # ---------------------------------------------------------------- workspace edits
    # Without these, every fix is a whole new program: the model re-emits a 200-line script to
    # change line 40, through a full round trip carrying the peer's entire context. These make
    # the same fix a patch. They act on the conversation's durable working directory directly
    # (no container), so they are cheap and take effect on the next execute_code.
    #
    # The agent's general file tools cannot serve this purpose — they are rooted at the repo,
    # the file store and UPLOAD_FOLDER, and turn a bare filename into a managed store output,
    # so they would appear to edit the workspace while never touching it.

    def _workspace_error(exc: Exception) -> str:
        return json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=True)

    def _no_file(path: str) -> str:
        # Create mode keeps its draft in plugin_draft/ of this same directory. Asked for
        # "tool.py", say where the draft's copy is rather than only that it is not here (stage
        # 129: a live turn twice got the bare refusal and rewrote the whole 15 KB file instead).
        from agent_runtime.code_execution import resolve_workspace_file

        msg = f"no file {path!r} in the working directory"
        alt = f"plugin_draft/{str(path).removeprefix('./')}"
        try:
            if resolve_workspace_file(session_id, alt).is_file():
                msg += (f"; the plugin draft has it as {alt!r}: pass that path here, or use "
                        "plugin_draft_read and plugin_draft_write")
        except ValueError:
            pass
        return _workspace_error(ValueError(msg))

    def write_workspace_file(path: str, content: str) -> str:
        from agent_runtime.code_execution import resolve_workspace_file

        try:
            target = resolve_workspace_file(session_id, path)
        except ValueError as exc:
            return _workspace_error(exc)
        existed = target.is_file()
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content or "", encoding="utf-8")
        except OSError as exc:
            return _workspace_error(exc)
        text = content or ""
        return json.dumps({
            "ok": True, "path": path, "replaced": existed,
            "bytes": len(text.encode("utf-8")), "lines": text.count("\n") + (1 if text else 0),
        }, ensure_ascii=True)

    def read_workspace_file(path: str, offset: int = 1, limit: int = 400) -> str:
        from agent_runtime.code_execution import resolve_workspace_file

        try:
            target = resolve_workspace_file(session_id, path)
        except ValueError as exc:
            return _workspace_error(exc)
        if not target.is_file():
            return _no_file(path)
        try:
            lines = target.read_text(encoding="utf-8").splitlines()
        except UnicodeDecodeError:
            return _workspace_error(ValueError(
                f"{path!r} is not UTF-8 text, so it cannot be shown or patched as text; "
                "read it in code with execute_code instead"))
        except OSError as exc:
            return _workspace_error(exc)
        start = max(1, int(offset or 1))
        end = start + max(1, int(limit or 400))
        window = lines[start - 1:end - 1]
        return json.dumps({
            "ok": True, "path": path, "total_lines": len(lines),
            "from_line": start, "to_line": start + len(window) - 1,
            # Numbered so an edit can quote an exact line rather than approximate it.
            "content": "\n".join(f"{start + i}\t{ln}" for i, ln in enumerate(window)),
        }, ensure_ascii=True)

    def edit_workspace_file(path: str, old_text: str, new_text: str) -> str:
        from agent_runtime.code_execution import resolve_workspace_file

        try:
            target = resolve_workspace_file(session_id, path)
        except ValueError as exc:
            return _workspace_error(exc)
        if not target.is_file():
            return _no_file(path)
        try:
            # STRICT, and the whole file is written back below. With errors="replace" every
            # undecodable byte becomes U+FFFD before the replacement is applied, so editing
            # one line of a latin-1 CSV would silently corrupt every other line in it.
            text = target.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            return _workspace_error(ValueError(
                f"{path!r} is not UTF-8 text; editing it as text would corrupt the bytes that "
                "cannot be decoded. Rewrite it in code with execute_code instead"))
        except OSError as exc:
            return _workspace_error(exc)
        if not old_text:
            return _workspace_error(ValueError(
                "old_text is empty; to create or overwrite the file use write_workspace_file"))
        hits = text.count(old_text)
        # A silent partial match is the failure mode that matters here: replacing the wrong
        # one of three identical lines produces code that runs and is wrong. So say which.
        if hits == 0:
            return _workspace_error(ValueError(
                f"old_text does not appear in {path!r}; read_workspace_file first and copy the "
                "text exactly, including indentation"))
        if hits > 1:
            return _workspace_error(ValueError(
                f"old_text appears {hits} times in {path!r}; include enough surrounding lines "
                "to make it unique"))
        try:
            target.write_text(text.replace(old_text, new_text or ""), encoding="utf-8")
        except OSError as exc:
            return _workspace_error(exc)
        return json.dumps({"ok": True, "path": path, "replacements": 1}, ensure_ascii=True)

    tool = StructuredTool.from_function(func=accept_null_defaults(execute_code),
        name="execute_code",
        description=(
            "Execute code in an isolated, sandboxed container and return JSON with "
            "exit_code, stdout, stderr, timed_out, the executed `code`, `installed`, and "
            "`artifacts` (the source is saved as a downloadable .py named from `label`, plus "
            "any files the run wrote). Pass `dependencies` (a list of pip specs, e.g. "
            "[\"numpy\", \"pandas==2.2\"]) to install third-party packages before running — "
            "they are installed with network in a separate step, then the code runs with NO "
            "network. Files attached to this conversation are AUTOMATICALLY available in the "
            "working directory under both their file_id and their original filename (e.g. "
            "open('data.csv') or pd.read_csv('data.csv')). To read any OTHER file, add its "
            "file_id to `input_files` — an upload, or a file_id an earlier TOOL returned in "
            "this conversation (e.g. an embedding package's embedding_package.file_id, to "
            "cluster or difference its vectors). A file_id your code names literally (e.g. "
            "gpd.read_file(\"file_2272c8426ec9\")) is staged too, without listing it, and so "
            "is a file this conversation's tools made that your code opens by filename. "
            "Writing under an input's name keeps your output. "
            f"A run gets at most {_max_input_files()} input files; the ones in `input_files` or "
            "named in the code come first, so with more files than that, list the ones a run "
            "needs and take the rest in further runs. "
            "Use this to RUN and DEBUG code: run, read "
            "stdout/stderr, fix, re-run. Files you write persist in this conversation's working "
            "directory, so a later run can open what an earlier one produced and keep building "
            "on it (the container itself is fresh each time). `label` is a short slug for what this particular run "
            "does (e.g. \"csv_to_geojson\", \"rivers_buffer\") and becomes the saved source's "
            "filename — several runs in one conversation otherwise arrive as identically-named "
            "downloads; name the files your code writes for their contents too, for the same "
            "reason. To change one part of a program you already wrote, do NOT re-send the "
            "whole thing: write it to a named file with write_workspace_file, then run it with "
            "`entrypoint` (e.g. entrypoint=\"main.py\", no `code`), and fix it with "
            "edit_workspace_file between runs. "
            "`purpose`: a few words completing \"Executing code to …\" for the user (e.g. "
            "\"count buildings in the flood zone\"); give it every run. `timeout_seconds`: "
            "default 180, max 600. A reviewer reads the code while it runs; `interrupted: "
            "\"review\"` means it found a critical problem: apply its `fix` and re-run. Slow "
            "runs return `performance_hints`; `parameter_checks` names a stated value a run that "
            "applies distances or times never uses; a timeout's `stuck_at` names the line it was on. "
            + (_EXTRACTION_NOTE if extraction_enabled() else "")
            # Network in the run phase, or the tool bridge: said only while one is really on.
            + sandbox_capability_note()
        ),
    )
    tools = [tool]
    if session_id:
        # Only useful with a durable working directory to act on; without one they could
        # never do anything but explain that there is no workspace.
        tools += [
            StructuredTool.from_function(func=accept_null_defaults(write_workspace_file),
                name="write_workspace_file",
                description=(
                    "Create or overwrite a file in this conversation's working directory — the "
                    "same directory execute_code runs in. Use it to keep a program in a named "
                    "file (e.g. 'main.py', 'clean.py') instead of re-sending it every run: then "
                    "execute_code(entrypoint='main.py') runs it and edit_workspace_file changes "
                    "it in place. Also fine for data or config the code reads."
                ),
            ),
            StructuredTool.from_function(func=accept_null_defaults(read_workspace_file),
                name="read_workspace_file",
                description=(
                    "Read a file from this conversation's working directory, with line numbers. "
                    "Read before you edit: edit_workspace_file matches text exactly, so guessing "
                    "at what a line says wastes the call. `offset`/`limit` window a long file."
                ),
            ),
            StructuredTool.from_function(func=accept_null_defaults(edit_workspace_file),
                name="edit_workspace_file",
                description=(
                    "Replace an exact snippet in a file in this conversation's working directory "
                    "— the way to fix a few lines of a program without re-sending it. `old_text` "
                    "must appear EXACTLY ONCE, whitespace and indentation included; include "
                    "surrounding lines to make it unique. Then re-run with "
                    "execute_code(entrypoint=...)."
                ),
            ),
        ]
    return tools


__all__ = ["make_code_execution_tools"]
