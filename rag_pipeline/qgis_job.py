"""One call of a QGIS tool: its folder, the files that go in, and what comes out (architecture stage 370).

QGIS is more than map operations. Some of its algorithms run Python or make web requests, and its expressions
read the environment. It was a child of the agent's own process, with the agent's disk, network and settings.
Now a call gets a folder with copies of the files that it names, and works in a container that has this folder
and no network (``agent_runtime/admin_containers.py``, kind ``qgis``). What it leaves there becomes stored
files with ids, and the folder goes.

In local mode it is the developer's own QGIS, which no image of ours holds: a child of the agent still, with
the settings that QGIS reads and no others. ``AGENT_QGIS_IMAGE`` gives it a container there too.
"""
from __future__ import annotations

import filecmp
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import time
import zipfile
from contextlib import suppress
from pathlib import Path, PurePosixPath
from typing import Any, Dict, List, Mapping, Optional, Tuple

from agent_runtime import admin_containers, code_execution, deployment_mode, fork_safe, lineage
from agent_runtime.file_store import (MINTED_ID, conversation_files, create_output_file_from_path, get_file_record,
                                      managed_path_record, resolve_file_id, storage_root)

logger = logging.getLogger(__name__)

#: More files than this are one zip: an answer does not list them all.
MAX_FILES = code_execution.MAX_ARTIFACTS
_RESULT_BYTES = 10_000_000
_STALE_S = 24 * 3600
#: A container's own start, on top of the time that QGIS may take.
_START_S = 15

# Components of an (extracted) ESRI shapefile set — any one of these can reference the layer.
_SHAPE_PARTS = {".shp", ".shx", ".dbf", ".prj", ".cpg", ".qix", ".sbn", ".sbx", ".qpj", ".aih", ".ain"}
#: What GDAL, SQLite and QGIS keep beside a file for themselves.
_SIDE_FILES = (".aux.xml", ".qmd", "-journal", "-shm", "-wal")
#: What a child of the agent is given of its environment: what QGIS and its libraries read.
_QGIS_READS = re.compile(r"(?i)(PATH|HOME|LANG|SYSTEMROOT|WINDIR|COMSPEC|PATHEXT|USERPROFILE|APPDATA|LOCALAPPDATA|PROGRAMDATA|"
                         r"OSGEO4W_ROOT|PYTHON\w*|(QGIS|QT|PROJ|GDAL|OGR|CPL|LC|XDG|LD|DYLD)_\w+)")


def image_named() -> bool:
    return (os.getenv(admin_containers.IMAGES["qgis"]) or "").strip() not in ("", "local")


def contained() -> bool:
    """Whether QGIS works in a container here: always but in local mode, where an image has to be named for it."""
    return image_named() or not deployment_mode.is_local()


def start(operation: str, folder: Path, timeout: float, python: str) -> Tuple[int, str, str]:
    """``(returncode, stdout, stderr)`` of the worker, at work on ``folder``/spec.json."""
    if contained():
        return admin_containers.run("qgis", timeout, job=folder, operation=operation)
    env = {name: value for name, value in os.environ.items() if _QGIS_READS.fullmatch(name)}
    env.update(dict.fromkeys(("TMPDIR", "TEMP", "TMP"), str(folder / "tmp")))
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    # fork_safe, not subprocess: on macOS a fork after the server's first reprojection dies before exec.
    ran = fork_safe.run([python, str(admin_containers.QGIS_WORKER), operation, str(folder / "spec.json")],
                        cwd=str(folder / "out"), env=env, text=True, capture_output=True, timeout=timeout)
    return ran.returncode, ran.stdout, ran.stderr


class Job:
    """``with Job() as job:`` place what the call names, run QGIS on it, and keep what it made."""

    def __init__(self) -> None:
        jobs = admin_containers.work_folder("qgis_jobs").resolve()
        for old in jobs.glob("qgis_*"):                        # left by an agent that was killed
            with suppress(OSError):
                if time.time() - old.stat().st_mtime > _STALE_S:
                    shutil.rmtree(old, ignore_errors=True)
        self.folder = jobs / f"qgis_{os.urandom(6).hex()}"
        self.out = self.folder / "out"
        #: Outputs that only point to this call's copies, so that nothing could open them later.
        self.pointers: List[str] = []
        self._ids: Dict[str, str] = {}                         # a path in the folder, and the file it stands for
        self._paths: Dict[str, str] = {}                       # a file's id, and what GDAL opens its copy by
        self._copies: Dict[Path, Tuple[Path, Tuple[int, int]]] = {}
        self._named: Optional[Dict[str, Dict[str, Any]]] = None

    def __enter__(self) -> "Job":
        for folder in (self.folder, self.folder / "in", self.out, self.folder / "tmp"):
            self.mkdir(folder)
        return self

    def __exit__(self, *exc: Any) -> None:
        shutil.rmtree(self.folder, ignore_errors=True)

    @staticmethod
    def mkdir(folder: Path) -> Path:
        folder.mkdir(parents=True, exist_ok=True)
        os.chmod(folder, 0o777)                                # the container's user is not always the agent's
        return folder

    # --- what goes in ---------------------------------------------------------------------------

    def place(self, value: Any) -> Any:
        """``value``, with each of the caller's files that it names copied in and the copy's path in its place.

        A file is named by its id anywhere in a text (``file_x|layername=roads``, ``NETCDF:file_x:depth``), or
        by its name in this conversation or its path in the store, alone or before a ``|``. Anything else is
        passed on as it was written: the container holds nothing by another path."""
        if isinstance(value, Mapping):
            return {key: self.place(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [self.place(item) for item in value]
        if not isinstance(value, str) or not value.strip():
            return value
        source, bar, layer = value.strip().partition("|")
        record = self._record(source.strip())
        if record is not None:
            return self._copy(record) + bar + layer

        def copied(match: "re.Match[str]") -> str:
            of = get_file_record(match[0])
            return self._copy(of) if of else match[0]

        return MINTED_ID.sub(copied, value).replace("/vsizip//vsizip/", "/vsizip/")

    def place_output(self, value: Any) -> Any:
        """An output's path, kept in the call's folder: a model may name one as a code run would."""
        if not isinstance(value, str) or "/" not in value or value.lower().startswith("ogr:"):
            return value
        path = PurePosixPath(value.strip())
        if path.is_absolute() or ".." in path.parts:
            path = PurePosixPath(path.name)
        self.mkdir(self.out / path.parent)
        return str(path)

    def _record(self, text: str) -> Optional[Dict[str, Any]]:
        record = get_file_record(text)
        if record is None and ("/" in text or os.path.isabs(text)):
            with suppress(OSError, ValueError):                # a stored file that is not the caller's
                record = managed_path_record(storage_root() / text)
        if record is None and "/" not in text and "." in text:
            if self._named is None:
                self._named = conversation_files()
            record = self._named.get(text)
        return record

    def _copy(self, record: Mapping[str, Any]) -> str:
        file_id = str(record["file_id"])
        if file_id not in self._paths:
            path = Path(resolve_file_id(file_id))
            name = re.sub(r"[^\w.\- ()]+", "_", Path(_orig_name(path, record)).name) or "file"
            folder = self.mkdir(self.folder / "in" / str(len(self._paths)))
            parts = _shapefile_parts(path, record) if Path(name).suffix.lower() in _SHAPE_PARTS else {}
            if ".shp" in parts:
                name = f"{Path(name).stem}.shp"
                for ending, part in parts.items():
                    self._put(part, (folder / name).with_suffix(ending))
            else:
                self._put(path, folder / name)
            self._ids[str(folder / name)] = file_id
            # GDAL reads a zipped shapefile in place.
            self._paths[file_id] = f"{'/vsizip/' if name.lower().endswith('.zip') else ''}{folder / name}"
            lineage.record_read(file_id, via="staged", filename=record.get("filename"))
        return self._paths[file_id]

    def _put(self, source: Path, copy: Path) -> None:
        # A copy and never a link: an algorithm that edits in place would change what is stored.
        shutil.copyfile(source, copy)
        os.chmod(copy, 0o666)
        self._copies[copy] = (source, _stamp(copy))

    # --- QGIS ------------------------------------------------------------------------------------

    def run(self, operation: str, spec: Mapping[str, Any], timeout: float, python: str) -> Dict[str, Any]:
        """What the worker answers. Where it could not, why: ``{"ok": False, "error": …}``."""
        result = self.folder / "result.json"
        result.unlink(missing_ok=True)
        asked = self.folder / "spec.json"
        asked.write_text(json.dumps({**spec, "out_dir": str(self.out), "result_path": str(result), "timeout_sec": timeout},
                                    default=str), encoding="utf-8")
        os.chmod(asked, 0o644)
        try:
            code, _, complaint = start(operation, self.folder, timeout + _START_S, python)
        except subprocess.TimeoutExpired:
            return late(timeout)
        except (admin_containers.NoContainer, OSError) as exc:
            return {"ok": False, "error": f"QGIS could not be started here: {exc}"}
        code_execution.drop_links(self.folder)
        with suppress(OSError, ValueError):
            if result.is_file() and result.stat().st_size <= _RESULT_BYTES:
                answer = json.loads(result.read_text(encoding="utf-8"))
                if isinstance(answer, dict):
                    where = answer.pop("traceback", None)          # in the worker, which is no one's but ours
                    if where:
                        logger.warning("QGIS %s failed: %s", operation, where)
                    return answer
        return {"ok": False, "returncode": code, "error": code_execution._diagnose_abnormal_exit(code, complaint, None)
                or complaint.strip()[-2000:] or "QGIS ended without an answer."}

    # --- what comes out --------------------------------------------------------------------------

    def keep(self, content_key: Optional[str] = None) -> List[Dict[str, Any]]:
        """What QGIS made, as stored files: all of ``out``, and each copy that it changed in place, whose
        original stays as it was. A shapefile is one zip, and so are more files than an answer can list."""
        made = [path for path in sorted(self.out.rglob("*")) if _is_made(path)]
        made += [path for path in sorted((self.folder / "in").rglob("*")) if _is_made(path) and self._changed(path)]
        self.pointers += [path.name for path in made if path.suffix.lower() == ".vrt"]
        groups: Dict[Path, List[Path]] = {}
        for path in made:
            shape = path.with_suffix(".shp")
            if path.suffix.lower() in _SHAPE_PARTS and shape.is_file():
                groups[shape] = [part for part in sorted(shape.parent.iterdir())
                                 if part.stem == shape.stem and part.suffix.lower() in _SHAPE_PARTS and _is_made(part)]
            elif path.suffix.lower() != ".vrt":
                groups[path] = [path]
        if len(groups) > MAX_FILES:
            every = [part for parts in groups.values() for part in parts]
            return [self._store(self._zip("outputs.zip", {part: part.relative_to(
                self.out if self.out in part.parents else self.folder / "in") for part in every}))]
        records = []
        for path, parts in groups.items():
            whole = self._zip(f"{path.stem}.zip", {part: Path(part.name) for part in parts}) if path.suffix.lower() == ".shp" else path
            records.append(self._store(whole, content_key))
            self._ids.update({str(part): records[-1]["file_id"] for part in parts})
        return records

    def _changed(self, path: Path) -> bool:
        if path not in self._copies:
            return True
        source, stamp = self._copies[path]
        return _stamp(path) != stamp and not filecmp.cmp(source, path, shallow=False)

    def _zip(self, name: str, parts: Mapping[Path, Path]) -> Path:
        there = Path(tempfile.mkdtemp(dir=self.folder)) / name
        with zipfile.ZipFile(there, "w", zipfile.ZIP_DEFLATED) as archive:
            for part, called in parts.items():
                archive.write(part, called)
        return there

    @staticmethod
    def _store(path: Path, content_key: Optional[str] = None) -> Dict[str, Any]:
        # A new file every time, never overwrite=True: an earlier answer's link keeps serving what it showed.
        record = create_output_file_from_path(path, filename=path.name, content_key=content_key)
        return {key: record.get(key) for key in ("file_id", "filename", "download_url", "size_bytes")}

    def told(self, value: Any) -> Any:
        """``value`` as its reader can use it: a stored file by its id, and nothing by a path of this folder."""
        if isinstance(value, Mapping):
            return {key: self.told(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [self.told(item) for item in value]
        if not isinstance(value, str) or not value:
            return value
        path, bar, layer = value.removeprefix("/vsizip/").partition("|")
        known = self._ids.get(path) or self._ids.get(str(self.out / path))
        return known + bar + layer if known else re.sub(rf"{re.escape(str(self.folder))}/?(in/\d+/|out/|tmp/)?", "", value)


def late(timeout: float) -> Dict[str, Any]:
    return {"ok": False, "timed_out": True, "error": f"QGIS was still at work after {timeout:g} s, and was stopped. "
                                                     "Give it fewer features or a smaller area, or a longer timeout_sec."}


def _stamp(path: Path) -> Tuple[int, int]:
    seen = path.stat()
    return seen.st_size, seen.st_mtime_ns


def _is_made(path: Path) -> bool:
    """A regular file, and not one that GDAL, SQLite or QGIS keeps beside another for itself."""
    return path.is_file() and not path.name.endswith(_SIDE_FILES)


def _orig_name(path: Path, record: Optional[Mapping[str, Any]]) -> str:
    """The original filename (uploads are stored on disk as ``<file_id>__<filename>``)."""
    if record and record.get("filename"):
        return str(record["filename"])
    name = path.name
    return name.split("__", 1)[1] if "__" in name else name


def _a_part_of(sibling: Path, record: Optional[Mapping[str, Any]]) -> bool:
    """Whether ``sibling`` may be read as another part of ``record``'s shapefile.

    Parts are found by NAME, and the scan below covers the whole directory, so it read every
    upload in the store: bob's parcels.shp was opened with alice's parcels.dbf. A part must be a
    stored file this caller may read, checked through its path as its id would be. It must also
    come from the named part's conversation or from none, which is what a name looked up in that
    conversation finds (Stage 21): a part uploaded with no thread id is still the user's part.
    """
    try:
        part = managed_path_record(sibling)
    except ValueError:
        return False
    return part is not None and part.get("session") in (None, (record or {}).get("session"))


def _shapefile_parts(part_path: Path, record: Mapping[str, Any]) -> Dict[str, Path]:
    """The stored parts of the shapefile that ``part_path`` is one of, by their endings.

    They are uploaded one by one and stored as ``uploads/<file_id>__<filename>``, so they do not lie next to
    each other under one name, which GDAL needs. Any one component names the layer."""
    name = _orig_name(part_path, record)
    members: Dict[str, Path] = {Path(name).suffix.lower(): part_path}
    with suppress(OSError):
        for sibling in part_path.parent.iterdir():
            on = Path(_orig_name(sibling, None))
            if on.stem == Path(name).stem and on.suffix.lower() in _SHAPE_PARTS and sibling.is_file() and _a_part_of(sibling, record):
                members.setdefault(on.suffix.lower(), sibling)
    return members


__all__ = ["Job", "MAX_FILES", "contained", "image_named", "late", "start"]
