from __future__ import annotations

import csv
import io
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from .file_store import (create_output_file, current_session, find_files, managed_path_record,
                         require_stored_file, resolve_file_id, storage_root)
from agent_runtime.tool_args import accept_null_defaults

DEFAULT_MAX_CHARS = 12000
DEFAULT_MAX_ROWS = 20


def _read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def _truncate(text: str, max_chars: int) -> str:
    max_chars = max(256, int(max_chars or DEFAULT_MAX_CHARS))
    if len(text) <= max_chars:
        return text
    return f"{text[:max_chars]}\n\n[truncated {len(text) - max_chars} characters]"


def _csv_preview(text: str, max_rows: int) -> Dict[str, Any]:
    reader = csv.reader(io.StringIO(text))
    rows: List[List[str]] = []
    for idx, row in enumerate(reader):
        if idx >= max(1, int(max_rows or DEFAULT_MAX_ROWS)):
            break
        rows.append([str(item) for item in row])
    header = rows[0] if rows else []
    return {"format": "csv", "header": header, "rows": rows}


def _json_preview(text: str) -> Dict[str, Any]:
    parsed = json.loads(text)
    if isinstance(parsed, dict):
        keys = list(parsed.keys())[:50]
        preview = {key: parsed[key] for key in keys[:10]}
        return {"format": "json", "top_level_type": "object", "keys": keys, "preview": preview}
    if isinstance(parsed, list):
        preview = parsed[:5]
        return {"format": "json", "top_level_type": "array", "length": len(parsed), "preview": preview}
    return {"format": "json", "top_level_type": type(parsed).__name__, "preview": parsed}


# The SEARCH peer retrieves outside evidence. It also holds these file tools (they are part of
# the shared toolset), and on 2026-10-15 (Chicago demo, SKATER step) it was routed in after the
# analysis had already delivered the map, and spent 3 min 16 s reading 45 of the conversation's
# own files one by one: the scripts, CSVs and layers the analysis had just written, some twice,
# its prompt growing from 8k to 56k tokens, until "2 consecutive steps added nothing" ended it.
# None of it could improve the answer: those results are already in the turn's record.
# In the search peer, a file the conversation PRODUCED is refused, a user's upload may be read,
# and at most SEARCH_READ_BUDGET distinct files per run, each once.
SEARCH_READ_BUDGET = int(os.getenv("AGENT_SEARCH_FILE_READS", "3") or 3)
_SEARCH_READS: Dict[str, List[str]] = {}


def _search_read_refusal(record: Dict[str, Any]) -> Optional[str]:
    try:
        from agent_runtime import turn_log

        if turn_log.active_peer() != "search":
            return None
        log = turn_log.active()
        # A run id ("search#2") repeats in every turn; the log id makes it this turn's.
        run = f"{getattr(log, 'id', '')}:{turn_log.active_run() or 'search'}"
    except Exception:  # noqa: BLE001 - outside a turn there is nothing to limit
        return None
    if str(record.get("kind") or "") == "output":
        return ("not read: this file was produced by this conversation's own analysis, and its "
                "results are already in the turn's record. The search step retrieves OUTSIDE "
                "evidence (the knowledge base, catalogs, the web).")
    key = str(record["file_id"])
    seen = _SEARCH_READS.setdefault(run, [])
    if key in seen:
        return "not read again: this file was already read in this search step."
    if len(seen) >= SEARCH_READ_BUDGET:
        return (f"not read: the search step reads at most {SEARCH_READ_BUDGET} files. "
                "Answer from what you have, or say what is missing.")
    seen.append(key)
    if len(_SEARCH_READS) > 256:
        _SEARCH_READS.pop(next(iter(_SEARCH_READS)))
    return None


def read_text_file_tool(path: str, max_chars: int = DEFAULT_MAX_CHARS) -> str:
    resolved, record = require_stored_file(path)
    refusal = _search_read_refusal(record)
    if refusal:
        return json.dumps({"ok": False, "file_id": record["file_id"], "filename": record["filename"], "error": refusal})

    text = _read_text(resolved)
    payload = {
        "file_id": record["file_id"],
        "filename": record["filename"],
        "path": str(resolved),
        "size_bytes": resolved.stat().st_size,
        "content": _truncate(text, max_chars),
        "download_url": record.get("download_url"),
    }
    return json.dumps(payload, ensure_ascii=True, default=str)


def inspect_file_for_analysis_tool(
    path: str,
    question: Optional[str] = None,
    max_chars: int = DEFAULT_MAX_CHARS,
    max_rows: int = DEFAULT_MAX_ROWS,
) -> str:
    resolved, record = require_stored_file(path)
    refusal = _search_read_refusal(record)
    if refusal:
        return json.dumps({"ok": False, "file_id": record["file_id"], "filename": record["filename"], "error": refusal})

    suffix = resolved.suffix.lower()
    text = _read_text(resolved)
    payload: Dict[str, Any] = {
        "file_id": record["file_id"],
        "path": str(resolved),
        "filename": record["filename"],
        "question": question or "",
        "size_bytes": resolved.stat().st_size,
        "download_url": record.get("download_url"),
    }

    try:
        if suffix == ".csv":
            payload["analysis_ready_content"] = _csv_preview(text, max_rows=max_rows)
        elif suffix == ".json":
            payload["analysis_ready_content"] = _json_preview(text)
        else:
            payload["analysis_ready_content"] = {"format": "text", "content": _truncate(text, max_chars)}
    except Exception:
        payload["analysis_ready_content"] = {"format": "text", "content": _truncate(text, max_chars)}

    return json.dumps(payload, ensure_ascii=True, default=str)


def write_text_file_tool(path: str, content: str, overwrite: bool = False) -> str:
    if path and not any(sep in str(path) for sep in ("/", "\\")) and not str(path).startswith("."):
        record = create_output_file(str(path), content or "", overwrite=overwrite)
        payload = {
            "file_id": record["file_id"],
            "filename": record["filename"],
            "path": record["path"],
            "size_bytes": record["size_bytes"],
            "download_url": record["download_url"],
            "overwritten": bool(overwrite),
        }
        return json.dumps(payload, ensure_ascii=True, default=str)

    # A path names what is stored already, and only an output of this conversation is replaced by it.
    record = managed_path_record(storage_root() / str(path or "").strip(), write=True)
    if record is None:
        raise ValueError(f"nothing is written at {path}. Save a file under a filename alone, without a folder; "
                         "write_workspace_file writes into the working directory and its folders")
    resolved = resolve_file_id(str(record["file_id"]))
    if not overwrite:
        raise ValueError(f"file already exists: {path}")
    resolved.write_text(content or "", encoding="utf-8")
    payload = {
        "file_id": record["file_id"],
        "filename": record["filename"],
        "path": str(resolved),
        "size_bytes": resolved.stat().st_size,
        "overwritten": True,
        "download_url": record.get("download_url"),
    }
    return json.dumps(payload, ensure_ascii=True, default=str)


def write_output_file_tool(filename: str, content: str, overwrite: bool = False) -> str:
    record = create_output_file(filename, content or "", overwrite=overwrite)
    payload = {
        "file_id": record["file_id"],
        "filename": record["filename"],
        "path": record["path"],
        "size_bytes": record["size_bytes"],
        "download_url": record["download_url"],
        "overwritten": bool(overwrite),
    }
    return json.dumps(payload, ensure_ascii=True, default=str)



# How many of this conversation's files to describe. Generous: the point of the tool is that the
# answer is COMPLETE, and a turn that produced twelve artifacts must not be told about ten.
_CONVERSATION_FILE_MAX = 200


def list_conversation_files_tool(name: Optional[str] = None, limit: int = 50) -> str:
    """Every file THIS conversation has made or been given, newest first."""
    session = current_session()
    capped = max(1, min(int(limit or 50), _CONVERSATION_FILE_MAX))
    # include_unowned=False: records written before sessions existed belong to no conversation,
    # and answering "what have you saved for me" with the deployment's whole history would be
    # worse than answering with nothing.
    records = find_files(name, limit=capped + 1, include_unowned=False)
    files = [{
        "file_id": r.get("file_id"),
        "filename": r.get("filename"),
        "kind": r.get("kind"),
        "size_bytes": r.get("size_bytes"),
        "download_url": r.get("download_url"),
    } for r in records[:capped]]

    payload: Dict[str, Any] = {"ok": True, "count": len(files), "files": files}
    if len(records) > capped:
        payload["truncated"] = f"showing the {capped} newest; ask for more with a higher limit"
    if not session:
        # No conversation bound (a CLI run, or a request that never went through the API edge).
        # Saying "you have no files" would be a lie of a different kind, so name the reason.
        payload["scope_unknown"] = ("No conversation is bound to this request, so files cannot "
                                    "be attributed to it. This list is not authoritative.")
    elif not files:
        payload["note"] = ("Nothing has been saved in this conversation yet. Files from other "
                           "conversations are deliberately not listed.")
    else:
        payload["note"] = ("This is the complete list for this conversation. Quote these "
                           "filenames and links rather than any remembered from the transcript, "
                           "and do not describe a file as saved unless it appears here.")
    return json.dumps(payload, ensure_ascii=True, default=str)


def make_langchain_file_tools() -> List[Any]:
    try:
        from langchain_core.tools import StructuredTool
    except Exception as exc:  # pragma: no cover - optional dependency
        raise RuntimeError(
            "LangChain is not installed. Add `langchain-core` (or langchain) to dependencies."
        ) from exc

    return [
        StructuredTool.from_function(func=accept_null_defaults(read_text_file_tool),
            name="read_text_file",
            description=(
                "Read a stored text file (txt, md, py, csv, json, ...) and return its contents. "
                "`path` is its file_id or its filename, for an upload and for a file that a tool or "
                "a code run saved."
            ),
            metadata={"category": "io"},
        ),
        StructuredTool.from_function(func=accept_null_defaults(inspect_file_for_analysis_tool),
            name="inspect_file_for_analysis",
            description=(
                "Load a stored file, by its file_id or its filename, into an LLM-friendly JSON payload for interpretation. "
                "For CSV returns header and sample rows, for JSON returns structural preview, "
                "otherwise returns text content."
            ),
            metadata={"category": "io"},
        ),
        StructuredTool.from_function(func=accept_null_defaults(write_text_file_tool),
            name="write_text_file",
            description=(
                "Save text (a summary, a report, code, extracted notes) as a file, under a filename without a "
                "folder. With overwrite=true it replaces this conversation's file of that name."
            ),
            metadata={"category": "io"},
        ),
        StructuredTool.from_function(func=accept_null_defaults(write_output_file_tool),
            name="write_output_file",
            description=(
                "Write downloadable output for the user into managed agent storage using only a filename. "
                "Returns file_id and download_url for the generated file."
            ),
            metadata={"category": "io"},
        ),
        StructuredTool.from_function(func=accept_null_defaults(list_conversation_files_tool),
            name="list_conversation_files",
            description=(
                "List the files THIS conversation has produced or been given, newest first, with "
                "file_id, filename and download_url. USE IT whenever the user asks what files "
                "exist, what was saved, or for a link to something made earlier — the transcript "
                "is not a reliable record of that and earlier links may have been dropped from "
                "context. Optional `name` filters by filename substring."
            ),
            metadata={"category": "io"},
        ),
    ]


def make_conversation_file_tools() -> List[Any]:
    """Just the listing, for turns with no upload.

    The full file toolset is attached only when the user uploaded something, which is the wrong
    condition for this one tool: a turn creates files without any upload — a boundary, an
    embedding, a plot — and it is exactly then that "what did you save?" gets asked. Without it
    the analyse peer reached for `execute_code` and listed the sandbox working directory instead,
    inventing its own scratch script as one of the conversation's artifacts.
    """
    tools = make_langchain_file_tools()
    return [t for t in tools if str(getattr(t, "name", "")) == "list_conversation_files"]


__all__ = [
    "inspect_file_for_analysis_tool",
    "make_conversation_file_tools",
    "list_conversation_files_tool",
    "make_langchain_file_tools",
    "read_text_file_tool",
    "write_output_file_tool",
    "write_text_file_tool",
]
