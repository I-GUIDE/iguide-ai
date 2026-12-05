"""The store's checks as a command, for an author's own repository and CI (architecture stage 228;
plugin-system-plan.md, "The plugin gallery": "The validator ships as a command. An author runs the
manifest check and the tests in their repository's CI and sees the same result the server will
give").

    python -m agent_runtime.plugin_check PATH [PATH ...] [--no-tests] [--json]

Each PATH is a directory (or a .zip) holding one skill, subagent or tool plugin, in the layout the
store and a GitHub source read. The verdict is the server's, not a copy of it: the files are read
under the store's rules (hidden paths and ``__MACOSX`` left out, the same size limits), checked by
``user_skills.check`` and, for a plugin that runs code, tested by ``user_skills._verify``, which
runs ``tests.json`` in the sandbox and grades the result exactly as a submit does. So a message here
is the message the Tools tab would show.

Running the tests needs what the server's sandbox needs: Docker and the image in
``AGENT_CODE_EXEC_IMAGE``. ``--no-tests`` runs the static checks only, and says the tests were not
run rather than calling the package good. Exit status: 0 when every path passes, 1 when any fails,
2 for a path that cannot be read.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

from agent_runtime import user_skills


class Unreadable(Exception):
    """A path the command cannot read as a package."""


def read_package(path: Path) -> Dict[str, bytes]:
    """A directory's or a zip's files, keyed by their path inside the package, read under the same
    rules as an upload: hidden files and directories (``.git`` among them) are not part of it, and
    the store's limits apply while reading."""
    if path.is_file() and path.suffix.lower() == ".zip":
        with path.open("rb") as handle:
            try:
                return user_skills.files_from_zip(handle)
            except user_skills.SkillStoreError as exc:
                raise Unreadable(str(exc)) from None
    if not path.is_dir():
        raise Unreadable(f"{path}: not a directory or a .zip")
    out: Dict[str, bytes] = {}
    total = 0
    for item in sorted(path.rglob("*")):
        if not item.is_file() or item.is_symlink():
            continue
        name = user_skills._clean_path(item.relative_to(path).as_posix())
        if name is None:
            continue
        if len(out) >= user_skills.max_files() * 2:
            raise Unreadable(f"{path}: more than {user_skills.max_files()} files")
        content = item.read_bytes()
        total += len(content)
        if total > user_skills.max_bytes():
            raise Unreadable(f"{path}: larger than {user_skills.max_bytes() // (1024 * 1024)} MB")
        out[name] = content
    if not out:
        raise Unreadable(f"{path}: no files")
    return out


def check_package(files: Mapping[str, bytes], *, tests: bool = True) -> Dict[str, Any]:
    """The server's verdict on *files*: ``{ok, kind, name, issues, verification, tests}``.
    ``tests`` is ``"ran"``, ``"none"`` (nothing to run: a skill, a panel, layer rules), or
    ``"skipped"`` (``--no-tests``)."""
    checked = user_skills.check(files)
    issues: List[Dict[str, str]] = list(checked.get("issues") or [])
    out: Dict[str, Any] = {"ok": bool(checked["ok"]), "kind": checked.get("kind") or "skill",
                           "name": checked.get("name") or "", "issues": issues,
                           "verification": None, "tests": "none"}
    if not checked["ok"] or out["kind"] != "plugin":
        return out
    if not tests:
        out["tests"] = "skipped" if checked.get("runs_code", True) else "none"
        return out
    try:
        verification = user_skills._verify(checked, files)
    except user_skills.Invalid as exc:
        out["ok"] = False
        issues.append({"level": "error", "message": str(exc)})
        issues.extend(exc.issues or [])
        out["tests"] = "ran"
        return out
    out["verification"] = verification
    out["tests"] = "ran" if verification and verification.get("cases") else "none"
    return out


_GRADE_WORDS = {
    1: "grade 1: a test reproduces a result its source reports, read at the declared commit",
    2: "grade 2: its tests check values, so it can be listed",
    3: "grade 3: it runs, but no test checks a value, so it can be kept and used, not listed",
}


def render(path: str, result: Mapping[str, Any]) -> str:
    """The verdict as an author reads it in a CI log."""
    head = "ok" if result["ok"] else "FAILED"
    lines = [f"{head}  {path}  ({result['kind']} {result['name'] or '?'})"]
    for issue in result["issues"]:
        lines.append(f"  {issue.get('level', 'error')}: {issue.get('message', '')}")
    v: Optional[Mapping[str, Any]] = result.get("verification")
    if v:
        for case in v.get("cases") or []:
            lines.append(f"  test {'passed' if case.get('ok') else 'failed'}: {case.get('name')}")
        lines.append("  " + _GRADE_WORDS.get(v.get("grade"), f"grade {v.get('grade')}"))
        if v.get("data_only"):
            lines.append("  nothing runs: the host read every value in the checks")
        if v.get("reproduction_unchecked"):
            lines.append(f"  its claim to reproduce a result was not checked: {v['reproduction_unchecked']}")
    if result.get("tests") == "skipped":
        lines.append("  tests not run (--no-tests); the server runs them before it keeps a version")
    return "\n".join(lines)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m agent_runtime.plugin_check",
        description="Check skills, subagents and tool plugins as the agent's store does.")
    parser.add_argument("paths", nargs="+", help="a package directory or .zip; several may be given")
    parser.add_argument("--no-tests", action="store_true",
                        help="run the static checks only; a plugin's tests need Docker and the sandbox image")
    parser.add_argument("--json", action="store_true", help="print one JSON object per path")
    args = parser.parse_args(argv)
    status = 0
    for raw in args.paths:
        try:
            files = read_package(Path(raw))
        except (Unreadable, OSError) as exc:
            print(json.dumps({"path": raw, "ok": False, "error": str(exc)}) if args.json
                  else f"FAILED  {raw}\n  error: {exc}")
            status = max(status, 2)
            continue
        result = check_package(files, tests=not args.no_tests)
        print(json.dumps({"path": raw, **result}, default=str) if args.json else render(raw, result))
        if not result["ok"]:
            status = max(status, 1)
    return status


if __name__ == "__main__":
    sys.exit(main())
