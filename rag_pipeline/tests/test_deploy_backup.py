"""Stage 395: ``deploy/backup.py`` backs up the agent's file store and brings it back.

The part that runs in a container runs here as it is, on folders of the test. A stand-in takes the place of ``docker``.
"""
from __future__ import annotations

import errno
import importlib.util
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def backup(monkeypatch):
    spec = importlib.util.spec_from_file_location("deploy_backup", ROOT / "deploy" / "backup.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    clock = iter(range(10_000))
    monkeypatch.setattr(module.time, "gmtime", lambda: module.time.struct_time((2026, 12, 23, 0, 0, next(clock), 0, 0, 0)))
    return module


@pytest.fixture
def store(tmp_path):
    root = tmp_path / "store"
    for name, text in {"metadata/file_1.json": '{"id": 1}', "outputs/file_1.txt": "one", "uploads/file_2.csv": "a,b",
                       "conversation_log/c.jsonl": "first\n", "skills/defs/sk_1.json": "{}", "element_cache/x": "cache",
                       "pause.json": "{}", "replaced-2026-01-01T000000/outputs/old.txt": "old"}.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    (root / "skills").chmod(0o700)
    (root / "outputs" / "link").symlink_to("/etc/hostname")
    (tmp_path / "to").mkdir()
    return root


def _holds(folder: Path) -> dict:
    return {str(p.relative_to(folder)): p.read_text() for p in sorted(folder.rglob("*")) if p.is_file()}


KEPT = {"metadata/file_1.json": '{"id": 1}', "outputs/file_1.txt": "one", "uploads/file_2.csv": "a,b",
        "conversation_log/c.jsonl": "first\n", "skills/defs/sk_1.json": "{}"}


def test_a_backup_has_the_store_and_only_new_files_take_room(backup, store, tmp_path):
    said = backup.make(store, tmp_path / "to", 14)
    assert "5 files" in said
    first = backup._made(tmp_path / "to")[0]
    assert _holds(first / "files") == KEPT, "and no link is followed"
    assert first.stat().st_mode & 0o777 == 0o700 and (first / "files/skills").stat().st_mode & 0o777 == 0o700

    with open(store / "conversation_log/c.jsonl", "a") as log:
        log.write("second\n")
    (store / "uploads/file_2.csv").unlink()
    backup.make(store, tmp_path / "to", 14)
    second = backup._made(tmp_path / "to")[1]
    assert (second / "files/outputs/file_1.txt").samefile(first / "files/outputs/file_1.txt")
    assert (second / "files/conversation_log/c.jsonl").read_text() == "first\nsecond\n"
    assert not (second / "files/uploads").exists()
    assert _holds(first / "files") == KEPT, "the first backup is what it was"
    assert json.loads((second / "backup.json").read_text())["new_bytes"] == len("first\nsecond\n")


def test_a_disk_without_links_gets_copies(backup, store, tmp_path, monkeypatch):
    backup.make(store, tmp_path / "to", 14)

    def refuse(*_a, **_k):
        raise OSError(errno.EPERM, "Operation not permitted")

    monkeypatch.setattr(backup.os, "link", refuse)
    backup.make(store, tmp_path / "to", 14)
    assert _holds(backup._made(tmp_path / "to")[1] / "files") == KEPT


def test_every_record_in_a_backup_has_its_file(backup, store, tmp_path, monkeypatch):
    """A tool stores a file while the backup is made: first the file, then its record."""
    copy, stored = backup._copy, []

    def busy(source, target, seen):
        if not stored:
            stored.append(1)
            (store / "outputs/file_9.txt").write_text("nine")
            (store / "metadata/file_9.json").write_text("{}")
        copy(source, target, seen)

    monkeypatch.setattr(backup, "_copy", busy)
    backup.make(store, tmp_path / "to", 14)
    held = _holds(backup._made(tmp_path / "to")[0] / "files")
    assert "outputs/file_9.txt" in held
    order = [str(p.relative_to(store)) for p, _ in backup._files(store)]
    assert order.index("metadata/file_9.json") < order.index("outputs/file_9.txt")


def test_a_record_that_is_being_written_is_read_again(backup, store, tmp_path, monkeypatch):
    record = store / "metadata/file_1.json"
    record.write_text('{"id": ')
    monkeypatch.setattr(backup.time, "sleep", lambda _s: record.write_text('{"id": 1}'))
    backup.make(store, tmp_path / "to", 14)
    assert _holds(backup._made(tmp_path / "to")[0] / "files")["metadata/file_1.json"] == '{"id": 1}'


def test_a_change_during_the_copy_is_in_the_next_backup(backup, store, tmp_path, monkeypatch):
    real, log = shutil.copyfile, store / "conversation_log/c.jsonl"
    seen = log.stat()

    def then_changed(source, target):
        real(source, target)
        if source == log:
            log.write_text("FIRST\n")                          # as long as before
            os.utime(log, ns=(seen.st_atime_ns, seen.st_mtime_ns + 5_000_000))

    monkeypatch.setattr(backup.shutil, "copyfile", then_changed)
    backup.make(store, tmp_path / "to", 14)
    monkeypatch.setattr(backup.shutil, "copyfile", real)
    backup.make(store, tmp_path / "to", 14)
    assert _holds(backup._made(tmp_path / "to")[1] / "files")["conversation_log/c.jsonl"] == "FIRST\n"


def test_the_oldest_go_and_one_that_was_cut_off_does_not_count(backup, store, tmp_path):
    (tmp_path / "to/.making/files/outputs").mkdir(parents=True)
    (tmp_path / "to/.making/files/outputs/half.txt").write_text("ha")
    (tmp_path / "to/holiday").mkdir()                          # not ours
    for _ in range(4):
        said = backup.make(store, tmp_path / "to", 2)
    assert "1 older removed" in said
    assert [p.name for p in sorted((tmp_path / "to").iterdir())] == [*(p.name for p in backup._made(tmp_path / "to")), "holiday"]
    assert len(backup._made(tmp_path / "to")) == 2
    assert _holds(backup._made(tmp_path / "to")[0] / "files") == KEPT


def test_restoring_keeps_what_was_there(backup, store, tmp_path):
    backup.make(store, tmp_path / "to", 14)
    (store / "outputs/file_1.txt").write_text("spoilt")
    (store / "metadata/file_1.json").unlink()
    saved = backup._made(tmp_path / "to")[0]
    said = backup.restore(store, saved)
    aside = next(p for p in store.iterdir() if p.name.startswith("replaced-2026-12"))
    assert aside.name in said and (aside / "outputs/file_1.txt").read_text() == "spoilt"
    for name, text in KEPT.items():
        assert (store / name).read_text() == text
    assert (store / "skills").stat().st_mode & 0o777 == 0o700
    assert (store / "outputs/file_1.txt").stat().st_mtime_ns == (saved / "files/outputs/file_1.txt").stat().st_mtime_ns
    (store / "outputs/file_1.txt").write_text("changed later")
    assert _holds(saved / "files") == KEPT, "the store has copies, not the backup's own files"


@pytest.mark.parametrize("wrong", ["a file is missing", "no room"])
def test_a_backup_that_cannot_be_restored_changes_nothing(backup, store, tmp_path, monkeypatch, wrong):
    backup.make(store, tmp_path / "to", 14)
    saved, before = backup._made(tmp_path / "to")[0], _holds(store)
    if wrong == "no room":
        monkeypatch.setattr(backup.shutil, "disk_usage", lambda _p: shutil._ntuple_diskusage(10, 9, 1))
    else:
        (saved / "files/outputs/file_1.txt").unlink()
    with pytest.raises(SystemExit, match="Nothing was changed"):
        backup.restore(store, saved)
    assert _holds(store) == before


# --- the command ------------------------------------------------------------------------------------------------------

class Docker:
    def __init__(self, module, store, runs, fails=()):
        self.store, self.module, self.runs, self.fails, self.calls, self.restored = store, module, runs, fails, [], None

    def __call__(self, argv, **kwargs):
        assert argv[:2] == ["docker", "compose"] and Path(kwargs["cwd"]) == ROOT
        args, code, out = argv[2:], 0, ""
        self.calls.append(args[0])
        if args[0] == "ps":
            out = "\n".join(self.runs)
        elif args[0] == "config":
            store = {"volumes": [{"target": "/app/agent_chat_files"}, {"target": "/tmp/x"}]}
            out = json.dumps({"services": {"agent-api": store, "gateway": store, "agent-db": {"volumes": None}}})
        elif args[0] == "exec":
            assert args[1:3] == ["-T", "agent-db"]
            code = int("database" in self.fails)
            if "pg_dump" in args[-1]:
                kwargs["stdout"].write(b"the dump")
            else:
                self.restored = kwargs["stdin"].read()
        else:
            assert args[:4] == ["run", "--rm", "--no-deps", "-T"] and kwargs["stdin"].read() == Path(self.module.__file__).read_bytes()
            assert args[args.index("-v") + 1].endswith(":/backups") and args[args.index("agent-api") + 1:][:2] == ["-", "--inside"]
            with pytest.MonkeyPatch.context() as there:          # where the container has them
                there.setattr(self.module, "BACKUPS", args[args.index("-v") + 1].partition(":")[0])
                there.setattr(self.module, "STORE", str(self.store))
                code = self.module.inside(args[args.index("--inside") + 1:])
        return subprocess.CompletedProcess(argv, code, out)


@pytest.fixture
def run(backup, store, tmp_path, monkeypatch):
    def go(*args, runs=("agent-api", "agent-db"), fails=()):
        docker = Docker(backup, store, list(runs), fails)
        monkeypatch.setattr(backup.subprocess, "run", docker)
        return backup.main([str(tmp_path / "to"), *args]), docker
    return go


def test_the_command_makes_lists_and_restores(run, backup, tmp_path, capsys):
    assert run()[0] == 0
    name = backup._made(tmp_path / "to")[0].name
    assert (tmp_path / "to" / name / "agent-db.dump").read_bytes() == b"the dump"
    assert run("--list")[0] == 0
    assert f"{name}  5 files" in capsys.readouterr().out
    code, docker = run("--restore", name)
    assert code == 1 and "docker compose stop agent-api" in capsys.readouterr().out and "run" not in docker.calls
    assert run("--restore", name, runs=["agent-db", "embedding-server"])[0] == 0
    code, docker = run("--restore-database", name)
    assert code == 0 and docker.restored == b"the dump"


@pytest.mark.parametrize("args,runs,says", [
    (["--restore", "2020-01-01T000000"], ["agent-api"], "There is no backup"),
    (["--restore", ""], ["agent-api"], "There is no backup"),
])
def test_a_backup_that_is_not_there(run, capsys, args, runs, says):
    code, docker = run(*args, runs=runs)
    assert code == 1 and says in capsys.readouterr().out and docker.calls == []


def test_a_database_that_cannot_be_saved_makes_no_backup(run, backup, tmp_path, capsys):
    assert run(fails=["database"])[0] == 1
    assert "No backup was made" in capsys.readouterr().out and backup._made(tmp_path / "to") == []


def test_an_old_dump_is_not_taken_for_a_new_one(run, backup, tmp_path):
    (tmp_path / "to/.making").mkdir()
    (tmp_path / "to/.making/agent-db.dump").write_bytes(b"of a run that was cut off")
    assert run(runs=["agent-api"])[0] == 0
    assert not (backup._made(tmp_path / "to")[0] / "agent-db.dump").exists()


def test_a_full_disk_makes_no_backup_and_says_so(run, backup, tmp_path, monkeypatch, capsys):
    def full(*_a, **_k):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(backup.shutil, "copyfile", full)
    assert run()[0] == 1
    assert "No space left on device" in capsys.readouterr().out and backup._made(tmp_path / "to") == []
