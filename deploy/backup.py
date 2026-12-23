#!/usr/bin/env python3
"""Back up what the agent keeps, and bring it back (stage 395).

    deploy/backup.py /media/backups/agent                                make a backup
    deploy/backup.py /media/backups/agent --list                         say which there are
    deploy/backup.py /media/backups/agent --restore 2026-12-23T210415    bring the files of one back
    deploy/backup.py /media/backups/agent --restore-database 2026-12-23T210415

A backup is a folder with everything in the agent's file store: users' files, their skills, tools and workflows, the
conversations' logs, the admin runs, who was let in, what was spent. A file that has not changed since the backup before is
a link to the copy there, so a backup takes the room and the time of what is new. The knowledge base's record is saved as
`agent-db.dump` where its database runs. The agent goes on working meanwhile.

Not in it: the conversations that the page lists, which are in the platform's OpenSearch; `.env`; and the code runs'
folders, which are deleted after 72 hours anyway.

Run it on the machine that the agent runs on. It needs Python 3 and Docker Compose, and reads the same .env as `docker
compose` does in this checkout. A backup holds what users wrote and uploaded: give it a disk that only the people who run
the server can read, and not the one that the agent's files are on.
"""
from __future__ import annotations

import argparse
import errno
import json
import os
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Sequence, Tuple

AGENT, DATABASE = "agent-api", "agent-db"
STORE, BACKUPS = "/app/agent_chat_files", "/backups"       # where the container has them
SAYS = "backup.json"        # written last: a folder without it is not a backup
MAKING, DUMP = ".making", "agent-db.dump"
#: Not worth keeping: what is fetched again when it is needed, and the mark of an update under way.
LEFT_OUT = {"element_cache", "pause.json"}
#: Copied after everything else. A file is there before its record is, so each record in a backup has its file.
LAST = ("outputs", "uploads")


# --- in the container, which has the store and the backups ------------------------------------------------------------

def _files(store: Path) -> Iterator[Tuple[Path, os.stat_result]]:
    """The store's files, with the time and size that each had when it was looked at. Links are left out."""
    tops = sorted((p for p in store.iterdir() if p.name not in LEFT_OUT and not p.name.startswith("replaced-")),
                  key=lambda p: (p.name in LAST, p.name))
    for top in tops:
        for folder, names, files in (os.walk(top) if top.is_dir() and not top.is_symlink() else [(str(store), [], [top.name])]):
            for name in files:
                path = Path(folder) / name
                try:
                    seen = path.lstat()
                except FileNotFoundError:           # deleted a moment ago
                    continue
                if stat.S_ISREG(seen.st_mode):
                    yield path, seen


def _folders(inside: Path, source: Path, target: Path) -> None:
    """Make the folders of a file in ``target`` with the owner and the rights that they have in ``source``."""
    for folder in reversed(inside.parents[:-1]):
        if not (target / folder).exists():
            (target / folder).mkdir()
            shutil.copystat(source / folder, target / folder)
            was = (source / folder).stat()
            os.chown(target / folder, was.st_uid, was.st_gid)


def _copy(source: Path, target: Path, seen: os.stat_result) -> None:
    for _ in range(3):
        shutil.copyfile(source, target)
        if source.suffix != ".json" or seen.st_size > 5_000_000:
            break
        try:
            json.loads(target.read_bytes())
            break
        except ValueError:                          # the agent may be in the middle of writing it
            time.sleep(0.05)
    shutil.copystat(source, target)
    os.chown(target, seen.st_uid, seen.st_gid)
    os.utime(target, ns=(seen.st_atime_ns, seen.st_mtime_ns))       # of before: a later change is copied next time


def _link(source: Path, target: Path) -> bool:
    try:
        os.link(source, target)
    except OSError as exc:
        if exc.errno not in (errno.EPERM, errno.EMLINK, errno.EOPNOTSUPP):
            raise
        return False                                # this disk has no links, or this file has too many
    return True


def _made(backups: Path) -> List[Path]:
    return sorted(p for p in backups.iterdir() if (p / SAYS).is_file()) if backups.is_dir() else []


def _said(backup: Path) -> Dict[str, int]:
    return json.loads((backup / SAYS).read_text("utf-8"))


def _size(n: float) -> str:
    return f"{n / 1e9:.1f} GB" if n >= 1e9 else f"{n / 1e6:.1f} MB"


def make(store: Path, backups: Path, keep: int) -> str:
    before = _made(backups)
    old = before[-1] / "files" if before else None
    new = backups / MAKING
    shutil.rmtree(new / "files", ignore_errors=True)        # of one that was cut off
    (new / "files").mkdir(parents=True)
    whose = backups.stat()
    os.chown(new, whose.st_uid, whose.st_gid)               # who runs this command can list the backups, and nobody else
    os.chmod(new, 0o700)
    count = total = fresh = 0
    for path, seen in _files(store):
        inside = path.relative_to(store)
        target = new / "files" / inside
        try:
            _folders(inside, store, new / "files")
        except FileNotFoundError:                           # deleted a moment ago, with its folder
            continue
        try:
            kept = (old / inside).lstat() if old else None
        except OSError:
            kept = None
        same = kept and (kept.st_size, kept.st_mtime_ns, kept.st_uid) == (seen.st_size, seen.st_mtime_ns, seen.st_uid)
        if not (same and _link(old / inside, target)):
            try:
                _copy(path, target, seen)
            except FileNotFoundError:                       # deleted a moment ago
                target.unlink(missing_ok=True)
                continue
            fresh += seen.st_size
        count, total = count + 1, total + seen.st_size
    os.sync()
    dump = new / DUMP
    (new / SAYS).write_text(json.dumps({"files": count, "bytes": total, "new_bytes": fresh,
                                        "database_bytes": dump.stat().st_size if dump.exists() else 0}), "utf-8")
    name = time.strftime("%Y-%m-%dT%H%M%S", time.gmtime())
    new.rename(backups / name)
    gone = _made(backups)[:-keep]
    for backup in gone:
        shutil.rmtree(backup)
    return (f"{name}: {count} files, {_size(total)}, of which {_size(fresh)} new."
            + (f" {len(gone)} older removed." if gone else ""))


def restore(store: Path, backup: Path) -> str:
    """What the store holds now is kept beside it, so that a mistake here costs nothing."""
    said, aside = _said(backup), store / time.strftime("replaced-%Y-%m-%dT%H%M%S", time.gmtime())
    files = [(path, path.lstat()) for path in (backup / "files").rglob("*") if path.is_file()]
    if len(files) != said["files"]:
        raise SystemExit(f"{backup.name} should have {said['files']} files and has {len(files)}. Nothing was changed.")
    room = shutil.disk_usage(store).free
    if room < said["bytes"] * 1.05:
        raise SystemExit(f"{backup.name} needs {_size(said['bytes'])}, and the store's disk has {_size(room)} left. Nothing was "
                         "changed.")
    aside.mkdir()
    for top in list(store.iterdir()):
        if not top.name.startswith("replaced-"):
            top.rename(aside / top.name)
    for path, seen in files:
        target = store / path.relative_to(backup / "files")
        _folders(target.relative_to(store), backup / "files", store)
        shutil.copy2(path, target)
        os.chown(target, seen.st_uid, seen.st_gid)
    return (f"{len(files)} files of {backup.name} are back. What was there before is in {aside.name}/ in the store; delete that "
            "folder when the agent works as it should.")


def inside(argv: Sequence[str]) -> int:
    what, given = argv[0], argv[1]
    store, backups = Path(STORE), Path(BACKUPS)
    try:
        if what == "make":
            print(make(store, backups, int(given)))
        else:
            print(restore(store, backups / given))
    except OSError as exc:
        print(f"{exc.strerror}: {exc.filename or ''}. " + ("No backup was made." if what == "make" else "Run this command "
              "again when that is solved: the files are not all back."))
        return 1
    return 0


# --- on the machine ---------------------------------------------------------------------------------------------------

def root() -> Path:
    return Path(__file__).resolve().parents[1]


def say(text: str) -> None:
    print(time.strftime("%H:%M:%S"), text, flush=True)


def compose(*args: str, **kwargs) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", "compose", *args], cwd=root(), **kwargs)


def in_container(to: Path, *args: str) -> bool:
    """Run this file in a new container of the agent's image, which has the store. The agent's own is left alone."""
    with open(__file__, "rb") as me:
        return compose("run", "--rm", "--no-deps", "-T", "--user", "0:0", "--entrypoint", "python", "-v", f"{to}:{BACKUPS}",
                       AGENT, "-", "--inside", *args, stdin=me).returncode == 0


def running() -> Optional[List[str]]:
    done = compose("ps", "--services", "--status", "running", capture_output=True, text=True)
    return done.stdout.split() if done.returncode == 0 else None


def users_of_the_store() -> List[str]:
    """The services that have the file store."""
    done = compose("config", "--format", "json", capture_output=True, text=True)
    services = json.loads(done.stdout)["services"] if done.returncode == 0 else {AGENT: {"volumes": [{"target": STORE}]}}
    return [name for name, about in services.items() if any(v.get("target") == STORE for v in about.get("volumes") or [])]


def dump(to: Path) -> bool:
    (to / MAKING).mkdir(mode=0o700, exist_ok=True)
    with open(to / MAKING / DUMP, "wb") as out:
        return compose("exec", "-T", DATABASE, "sh", "-c", 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc',
                       stdout=out).returncode == 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="deploy/backup.py", formatter_class=argparse.RawDescriptionHelpFormatter,
                                     description=__doc__)
    parser.add_argument("folder", type=Path, help="where the backups are")
    parser.add_argument("--keep", type=int, default=14, metavar="N", help="how many to keep (default: %(default)s)")
    does = parser.add_mutually_exclusive_group()
    does.add_argument("--list", action="store_true", help="say which backups there are")
    does.add_argument("--restore", metavar="NAME", help="bring the files of this backup back")
    does.add_argument("--restore-database", metavar="NAME", help="bring the knowledge base's record of this backup back")
    args = parser.parse_args(argv)
    to, name = args.folder.resolve(), args.restore if args.restore is not None else args.restore_database

    if args.list:
        for backup in _made(to):
            said = _said(backup)
            print(f"{backup.name}  {said['files']} files, {_size(said['bytes'])}"
                  + (f", database {_size(said['database_bytes'])}" if said["database_bytes"] else ""))
        return 0
    if args.keep < 1:
        parser.error("--keep must be at least 1")
    if name is not None and to / name not in _made(to):
        say(f"There is no backup {name} in {to}. See --list.")
        return 1
    up = running()
    if up is None:
        say("Docker Compose does not say what runs here (docker compose ps). Nothing was done.")
        return 1

    if args.restore is not None:
        still = [service for service in users_of_the_store() if service in up]
        if still:
            say(f"First stop what uses the files: docker compose stop {' '.join(still)}")
            return 1
        return 0 if in_container(to, "restore", name) else 1
    if args.restore_database is not None:
        if DATABASE not in up:
            say(f"{DATABASE} does not run here. Nothing was done.")
            return 1
        with open(to / name / DUMP, "rb") as saved:
            done = compose("exec", "-T", DATABASE, "sh", "-c", 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean '
                           "--if-exists --single-transaction", stdin=saved)
        say("The knowledge base's record is back." if done.returncode == 0 else "It could not be brought back, and is as it was.")
        return done.returncode

    if not to.is_dir():
        say(f"{to} is not there. Make it first, on a disk of its own.")
        return 1
    shutil.rmtree(to / MAKING, ignore_errors=True)
    if DATABASE in up and not dump(to):
        say(f"{DATABASE} could not be saved. No backup was made.")
        return 1
    return 0 if in_container(to, "make", str(args.keep)) else 1


if __name__ == "__main__":
    sys.exit(inside(sys.argv[2:]) if sys.argv[1:2] == ["--inside"] else main())
