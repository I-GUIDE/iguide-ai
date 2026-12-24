"""What an admin attaches to a request (stage 358).

A file comes with the message it belongs to. It is kept in a folder of the run beside its record, and named at
the end of that message, so whoever reads the message knows of it: the engine, the page, the pull request.

The engine finds it under ``attached/``, beside the repository's own paths and no part of the change. ``text``
is how it reads one: as it is written, a document as its words, a table or a map layer as its columns and first
rows, a raster as its shape. To put one into the change is a step of its own (``RepoTools.copy_attached``),
because the pull request makes the file public. ``shared`` says which files of a change came from there.
"""
from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path
from typing import Any, Iterator, List, Sequence

MAX_FILES = 10                       # with one message
MAX_BYTES = 50_000_000               # of one run, together
SHOWN_ROWS, SHOWN_CELL = 5, 80       # what is shown of a table: its first rows, and of a cell its beginning


def folder(job_id: str) -> Path:
    from agent_runtime import admin_run

    return admin_run._jobs_dir() / f"{job_id}.attached"


def names(job_id: str) -> List[str]:
    return sorted(path.name for path in folder(job_id).glob("*"))


def check(files: Sequence[Any], job_id: str = "") -> None:
    """Refuse what cannot go along, before anything of the message is kept. A file is an upload as Flask
    hands it over."""
    from agent_runtime.admin_run import AdminRunError

    if len(files) > MAX_FILES:
        raise AdminRunError(f"at most {MAX_FILES} files can go along with one message")
    total = sum(path.stat().st_size for path in folder(job_id).glob("*")) if job_id else 0
    for file in files:
        total += file.seek(0, os.SEEK_END) or file.tell()
        file.seek(0)
    if total > MAX_BYTES:
        raise AdminRunError(f"the files of one change are at most {MAX_BYTES // 1_000_000} MB together; attach a "
                            "part of the data that shows what it is like")


def keep(job_id: str, message: str, files: Sequence[Any]) -> str:
    """Keep ``files`` with the run. The message, with their names at its end."""
    if not files:
        return message
    there, kept = folder(job_id), []
    there.mkdir(exist_ok=True)
    for file in files:
        given = Path(re.sub(r"[^\w.-]+", "_", Path(str(file.filename or "")).name).strip("._") or "file")
        stem, suffix = (part.encode()[:room].decode(errors="ignore") for part, room in ((given.stem, 200), (given.suffix, 20)))
        target, n = there / f"{stem}{suffix}", 1
        while target.exists():
            n += 1
            target = there / f"{stem}-{n}{suffix}"
        file.save(target)
        kept.append(f"{target.name} ({_size(target.stat().st_size)})")
    return f"{message}\n\nAttached: {', '.join(kept)}"


def _size(count: int) -> str:
    return f"{count} bytes" if count < 1000 else f"{count / 1000:.0f} KB" if count < 1_000_000 else \
        f"{count / 1_000_000:.1f} MB"


def shared(job_id: str, work: Path, paths: Sequence[str]) -> List[str]:
    """Which files of the change ``paths`` are what came with the messages, byte for byte."""
    theirs = {_digest(path): path.name for path in folder(job_id).glob("*")}
    ours = {path: _digest(work / path) for path in (paths if theirs else ()) if (work / path).is_file()}
    return [f"{path}: the file {theirs[digest]} that came with the request; whoever reads the repository can read it"
            for path, digest in ours.items() if digest in theirs]


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# --- reading one ---------------------------------------------------------------------------------

def text(path: Path) -> str:
    """What the file says, or of a data file what it holds. Raises ``ValueError`` when it is neither."""
    raw = path.read_bytes()
    if raw.startswith(b"%PDF") or path.suffix.lower() == ".docx":
        from extractors.publication_extractor import read_document

        words, why = read_document(str(path))
        if not words.strip():
            raise ValueError(f"{path.name} has no text to read: {why or 'it is empty'}")
        return words
    if b"\0" not in raw[:8192]:
        return raw.decode("utf-8-sig", errors="replace")
    for reader in (_sheets, _raster, _table, _layers):
        try:
            held = "\n\n".join(reader(path))
        except Exception:  # noqa: BLE001 - not a file of this kind, or a broken one
            continue
        if held:
            return held
    raise ValueError(f"{path.name} cannot be read here: it is neither text, a document, a table nor a map layer")


def _shown(what: str, frame: Any) -> str:
    kinds = ", ".join(f"{name} ({kind})" for name, kind in frame.dtypes.items())
    rows = frame.head(SHOWN_ROWS).astype(str).map(lambda cell: cell[:SHOWN_CELL])
    return f"{what}\ncolumns: {kinds}\nfirst rows:\n{rows.to_csv(index=False)}"


def _sheets(path: Path) -> Iterator[str]:
    import pandas as pd

    for name, frame in pd.read_excel(path, sheet_name=None).items():
        yield _shown(f"sheet {name}: {len(frame)} rows", frame)


def _raster(path: Path) -> Iterator[str]:
    import rasterio

    with rasterio.open(path) as raster:
        where = f"{raster.crs}, bounds {tuple(raster.bounds)}, no data {raster.nodata}" if raster.crs else \
            "with no place on the map. If it is a picture, look_at says what is on it, where you have that tool"
        yield f"raster: {raster.width} x {raster.height} pixels, {raster.count} band(s) of {raster.dtypes[0]}, {where}"


def _table(path: Path) -> Iterator[str]:
    import geopandas as gpd
    import pandas as pd

    try:
        frame: Any = gpd.read_parquet(path)
        yield _shown(f"map layer: {len(frame)} features, {frame.crs and frame.crs.to_string()}", frame)
    except ValueError:                       # a table without geometry
        frame = pd.read_parquet(path)
        yield _shown(f"table: {len(frame)} rows", frame)


def _layers(path: Path) -> Iterator[str]:
    import pyogrio

    for name, _kind in pyogrio.list_layers(path):
        info = pyogrio.read_info(path, layer=name)
        frame = pyogrio.read_dataframe(path, layer=name, max_features=SHOWN_ROWS)
        yield _shown(f"map layer {name}: {info['features']} features, {info['geometry_type']}, {info['crs']}", frame)
