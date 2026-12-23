"""Each user's own packages and setup script, built once into a package cache their runs mount
(plugin-system-plan.md, "Per-user compute environment", step 3; architecture stage 295).

A conversation's code installs what it imports into that conversation's ``.deps``, which is
deleted after 72 hours idle (``code_execution``). A user who always needs the same packages paid
for them again in every conversation, and anything pip cannot install (a data file, a compiled
tool) had no place at all. Claude Code's cloud environments answer this with a setup script whose
result is cached. Here:

- **The record** (``compute_env``) holds ``packages`` (pip specs, the same rules a run's
  dependencies follow) and ``setup`` (a bash script).
- **The build** runs once, in the install phase's posture: package-manager network (the egress
  proxy's install level where it is on), a writable cache directory mounted at ``/iguide/userdeps``,
  the image's own versions as constraints. pip installs the packages with ``--target``, then the
  script runs with ``USER_DEPS`` naming the directory. Nothing else is writable that outlives it.
- **The cache** is keyed by a hash of the image, the constraints, the packages and the script, so a
  change to any of them builds a new one; a run never mounts a cache built from other inputs. It
  lives under the work root, beside the conversations' workspaces, and outlives them. A cache over
  the conversation cache's size cap (``AGENT_CODE_EXEC_DEPS_CACHE_MB``) is refused.
- **Runs mount it read-only** at ``/iguide/userdeps``, after the conversation's ``.deps`` on
  ``PYTHONPATH``, and its ``bin`` on ``PATH``. A package already in it is not installed again
  into ``.deps``. A run never waits for a build: until the cache is ready the run goes without it,
  and the result says so.

Only where code has a network (stage 368). The script fetches, and pip may build a package from its
source, so both run code of anybody's with a network. Where the sandbox is offline there is no cache, and
a user installs packages on their JupyterHub.

Docker only. Through the code execution service (``AGENT_CODE_EXEC_SERVICE_URL``) and the local
subprocess backend there is no user cache yet, and the panel says so.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

MOUNT = "/iguide/userdeps"
MAX_PACKAGES = 30
MAX_SCRIPT_CHARS = 8000
MARKER = ".iguide-built.json"
FAILURE = "last-failure.json"
_LOCKS: Dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


class PackagesError(ValueError):
    pass


def check_packages(raw: Any) -> List[str]:
    """The pip specs, by the rules a run's dependencies follow, or ``PackagesError`` naming the
    refused ones."""
    from agent_runtime.code_execution import _sanitize_deps

    if raw in (None, ""):
        return []
    if isinstance(raw, str):
        raw = [p for p in re.split(r"[\s,]+", raw) if p]
    if not isinstance(raw, list):
        raise PackagesError("packages must be a list of pip requirement specs")
    raw = [str(p).strip() for p in raw if str(p).strip()]
    if len(raw) > MAX_PACKAGES:
        raise PackagesError(f"at most {MAX_PACKAGES} packages")
    allowed, rejected = _sanitize_deps(raw)
    if rejected:
        raise PackagesError("not installable here: " + ", ".join(rejected[:10])
                            + " (a requirement spec such as rasterstats or xarray>=2024.1, "
                              "no flags, URLs or frameworks this deployment leaves out)")
    return list(dict.fromkeys(allowed))


def check_script(raw: Any) -> str:
    script = str(raw or "").replace("\r\n", "\n")
    if len(script) > MAX_SCRIPT_CHARS:
        raise PackagesError(f"a setup script is at most {MAX_SCRIPT_CHARS} characters")
    if "\x00" in script:
        raise PackagesError("a setup script is text")
    return (script.strip("\n") + "\n") if script.strip() else ""


def _uid(user: Any) -> Optional[str]:
    return getattr(user, "id", None) or (user if isinstance(user, str) else None)


def _spec(user: Any) -> Dict[str, Any]:
    from agent_runtime import compute_env

    record = compute_env.get(user)
    return {"packages": record.get("packages") or [], "setup": record.get("setup") or ""}


def _root() -> Path:
    from agent_runtime.code_execution import _work_root

    return Path(_work_root() or tempfile.gettempdir()) / "agentuserdeps"


def _user_dir(uid: str) -> Path:
    return _root() / hashlib.sha256(uid.encode("utf-8")).hexdigest()[:32]


def cache_key(spec: Dict[str, Any], image: str, constraints: str) -> str:
    blob = json.dumps({"image": image, "constraints": constraints,
                       "packages": spec["packages"], "setup": spec["setup"]}, sort_keys=True)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:24]


def executor() -> Any:
    """The executor runs use (``get_code_executor``), or None."""
    from agent_runtime import code_execution as ce

    try:
        return ce.get_code_executor()
    except Exception:  # noqa: BLE001
        return None


def unsupported(executor: Any) -> Optional[str]:
    """Why this deployment keeps no cache for a user, or None where it does."""
    from agent_runtime import code_execution as ce

    if ce.egress_level() == "off" and not ce.exec_network():
        return "this deployment gives code no network"
    # The Docker executor itself; not the service client (it builds no mounts here yet).
    if not isinstance(executor, ce.DockerCodeExecutor) or isinstance(executor, ce.ServiceCodeExecutor):
        return "this deployment's code backend does not mount a per-user cache yet"
    return None


def supported(executor: Any) -> bool:
    return unsupported(executor) is None


def _inputs(executor: Any, user: Any):
    from agent_runtime.code_execution import _constraints_text

    spec = _spec(user)
    if not spec["packages"] and not spec["setup"].strip():
        return spec, None, ""
    constraints = _constraints_text(executor.preinstalled_versions())
    return spec, cache_key(spec, executor.image, constraints), constraints


def ready(executor: Any, user: Any = None) -> Optional[Path]:
    """The user's built cache for these inputs, or None (nothing asked for, not built yet, or
    built from other inputs). Never raises."""
    try:
        if user is None:
            from agent_runtime import identity

            user = identity.personal_user()
        uid = _uid(user)
        if not uid or not supported(executor):
            return None
        _spec_, key, _c = _inputs(executor, user)
        if key is None:
            return None
        path = _user_dir(uid) / key
        return path if (path / MARKER).is_file() else None
    except Exception:  # noqa: BLE001 - the run goes on without it
        logger.warning("user package cache unreadable", exc_info=True)
        return None


def status(executor: Any, user: Any) -> Dict[str, Any]:
    """What the panel shows: ``state`` is none, ready, building, failed or stale (built from other
    inputs; a new build is due), with the build's log tail where there is one."""
    uid = _uid(user)
    if not uid:
        return {"state": "none"}
    why = unsupported(executor)
    if why:
        return {"state": "unsupported", "reason": why}
    spec, key, _c = _inputs(executor, user)
    if key is None:
        return {"state": "none"}
    base = _user_dir(uid)
    path = base / key
    if (path / MARKER).is_file():
        try:
            built = json.loads((path / MARKER).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            built = {}
        return {"state": "ready", "builtAt": built.get("built_at"), "sizeMb": built.get("size_mb"),
                "log": built.get("log", "")}
    if _lock(uid).locked():
        return {"state": "building"}
    try:
        failure = json.loads((base / FAILURE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        failure = {}
    if failure.get("key") == key:
        return {"state": "failed", "log": failure.get("log", ""), "at": failure.get("at")}
    return {"state": "stale" if base.is_dir() and any(base.iterdir()) else "due"}


def _lock(uid: str) -> threading.Lock:
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(uid, threading.Lock())


def _dir_mb(path: Path) -> float:
    total = 0
    for p in path.rglob("*"):
        try:
            if p.is_file() and not p.is_symlink():
                total += p.stat().st_size
        except OSError:
            continue
    return total / (1024 * 1024)


# stderr joins stdout here, so the log keeps its order and its tail is where the build stopped.
WRAPPER = """set -eu
exec 2>&1
cd /work
if [ -s /work/packages.txt ]; then
  pip install --no-cache-dir --upgrade --target "$USER_DEPS" ${CONSTRAINTS:+--constraint "$CONSTRAINTS"} -r /work/packages.txt
fi
if [ -s /work/setup.sh ]; then
  echo "--- setup script ---"
  bash -eu /work/setup.sh
fi
"""


def build_argv(executor: Any, work: Path, cache: Path, name: str) -> List[str]:
    """The build's container: the install phase's posture (``build_install_argv``) with the
    user's cache writable at ``MOUNT`` and the wrapper instead of a bare pip."""
    from agent_runtime import code_execution as ce

    argv = ["docker", "run", "--rm", "--init", "--name", name,
            *ce.egress_args(name, ce._current_turn_id(), None, phase="install"),
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--memory", executor.install_memory, "--cpus", executor.cpus,
            "--pids-limit", executor.pids, "--workdir", "/work",
            "--tmpfs", "/tmp:rw,size=128m,exec",
            "--env", "HOME=/tmp", "--env", "TMPDIR=/work/tmp",
            "--env", f"USER_DEPS={MOUNT}", "--env", f"PIP_TARGET={MOUNT}",
            "--env", "PIP_DISABLE_PIP_VERSION_CHECK=1", "--env", "PIP_ROOT_USER_ACTION=ignore",
            "--env", f"PYTHONPATH={MOUNT}", "--env", f"PATH={MOUNT}/bin:/usr/local/bin:/usr/bin:/bin",
            "-v", f"{work}:/work:rw", "-v", f"{cache}:{MOUNT}:rw"]
    if (work / "constraints.txt").is_file():
        argv += ["--env", "CONSTRAINTS=/work/constraints.txt"]
    user = ce._host_user()
    if user:
        argv += ["--user", user]
    return argv + [executor.image, "bash", "/work/wrapper.sh"]


def build(executor: Any, user: Any) -> Dict[str, Any]:
    """Build the user's cache for its current inputs, unless one is ready or building. Returns
    the status after. Safe to call from a thread; never raises."""
    uid = _uid(user)
    if not uid or not supported(executor):
        return status(executor, user)
    lock = _lock(uid)
    if not lock.acquire(blocking=False):
        return {"state": "building"}
    try:
        early = _build_locked(executor, user, uid)
    finally:
        lock.release()
    # Read after the lock is released, or a finished build would report itself as building.
    return early or status(executor, user)


def _build_locked(executor: Any, user: Any, uid: str) -> Optional[Dict[str, Any]]:
    """The build under the user's lock. None means "read the status"; never raises."""
    from agent_runtime import code_execution as ce
    from agent_runtime import fork_safe

    try:
        spec, key, constraints = _inputs(executor, user)
        if key is None:
            return {"state": "none"}
        base = _user_dir(uid)
        base.mkdir(parents=True, exist_ok=True)
        final = base / key
        if (final / MARKER).is_file():
            return None
        work = Path(tempfile.mkdtemp(prefix="agentuserbuild_", dir=str(_root())))
        cache = base / f".{key}.building.{uuid.uuid4().hex[:8]}"
        cache.mkdir()
        (work / "tmp").mkdir()
        (work / "packages.txt").write_text("\n".join(spec["packages"]) + "\n", encoding="utf-8")
        (work / "setup.sh").write_text(spec["setup"], encoding="utf-8")
        (work / "wrapper.sh").write_text(WRAPPER, encoding="utf-8")
        if constraints:
            (work / "constraints.txt").write_text(constraints, encoding="utf-8")
        for p in (work, work / "tmp", cache):
            os.chmod(p, 0o777)
        name = f"agentexec_userpip_{uuid.uuid4().hex[:12]}"
        started = time.time()
        try:
            proc = fork_safe.run(build_argv(executor, work, cache, name), capture_output=True,
                                 text=True, timeout=ce.DEFAULT_INSTALL_TIMEOUT * 2 + 5)
            ok, log = proc.returncode == 0, (proc.stdout or "") + (proc.stderr or "")
            if not ok:
                log += f"\n(the build exited with status {proc.returncode})"
        except Exception as exc:  # noqa: BLE001 - a timeout or a missing docker is a failed build
            fork_safe.run(["docker", "kill", name], capture_output=True)
            ok, log = False, f"{type(exc).__name__}: {exc}"
        log = log[-4000:]
        size = _dir_mb(cache) if ok else 0.0
        if ok and ce.DEPS_CACHE_MAX_MB > 0 and size > ce.DEPS_CACHE_MAX_MB:
            ok, log = False, (f"the built cache is {size:.0f} MB, over this deployment's "
                              f"{ce.DEPS_CACHE_MAX_MB} MB cap") + "\n" + log
        shutil.rmtree(work, ignore_errors=True)
        if not ok:
            shutil.rmtree(cache, ignore_errors=True)
            (base / FAILURE).write_text(json.dumps({"key": key, "log": log, "at": time.time()}),
                                        encoding="utf-8")
            logger.warning("user package build failed after %.0f s", time.time() - started)
            return None
        (cache / MARKER).write_text(json.dumps({"key": key, "built_at": time.time(),
                                                "size_mb": round(size, 1), "log": log[-1500:]}),
                                    encoding="utf-8")
        cache.rename(final)
        # Older builds go, renamed aside first: a live run may still have one mounted.
        for old in base.iterdir():
            if old.name not in (key, FAILURE) and not old.name.startswith(f".{key}."):
                doomed = base / f".gone.{uuid.uuid4().hex[:8]}"
                try:
                    old.rename(doomed)
                    shutil.rmtree(doomed, ignore_errors=True)
                except OSError:
                    pass
        logger.info("user package cache built in %.0f s (%.1f MB)", time.time() - started, size)
        return None
    except Exception:  # noqa: BLE001
        logger.warning("user package build failed", exc_info=True)
        return {"state": "failed", "log": "the build could not start; see the agent's log"}


def forget_failure(user: Any) -> None:
    """Clear the last failed build, so the next status is "due" and a build starts again."""
    uid = _uid(user)
    if uid:
        try:
            (_user_dir(uid) / FAILURE).unlink()
        except OSError:
            pass


def build_in_background(executor: Any, user: Any) -> None:
    """Start a build when one is due; returns at once. The caller's identity is carried, because
    the build's network is the user's install level."""
    if not supported(executor) or not _uid(user):
        return
    st = status(executor, user)
    if st["state"] not in ("due", "stale"):
        return
    import contextvars

    ctx = contextvars.copy_context()
    threading.Thread(target=ctx.run, args=(build, executor, user), daemon=True,
                     name="user-packages-build").start()


def for_run(executor: Any) -> Optional[Path]:
    """The cache a run of the current user mounts, or None. Starts a build when one is due (the
    run itself never waits for it)."""
    try:
        from agent_runtime import identity

        user = identity.personal_user()
        path = ready(executor, user)
        if path is None and user is not None:
            build_in_background(executor, user)
        return path
    except Exception:  # noqa: BLE001
        return None


def installed_names(path: Optional[Path]) -> frozenset:
    from agent_runtime.code_execution import cached_dep_names

    return cached_dep_names(path)


__all__ = ["MOUNT", "PackagesError", "build", "build_in_background", "cache_key", "check_packages",
           "check_script", "executor", "for_run", "forget_failure", "installed_names", "ready",
           "status", "supported", "unsupported"]
