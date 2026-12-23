"""Sandboxed code execution for the agents (container-per-run).

Lets the code / analysis agents **run and debug** code in an isolated sandbox.
The default backend launches a **fresh, hardened container per run**:

  docker run --rm --network none --read-only --cap-drop ALL
    --security-opt no-new-privileges --memory … --cpus … --pids-limit …
    --tmpfs /tmp --user <host-uid> -v <workdir>:/work:rw <image> python /work/script.py

i.e. no network, read-only root filesystem, dropped capabilities, no privilege
escalation, CPU/memory/pid limits, a wall-clock timeout, and the *only* writable
location is a throwaway work dir whose files are persisted as output artifacts.

A ``local`` subprocess backend exists for development only — it is **NOT a
sandbox** (it runs on the host) and must be opted into explicitly.

Gated by ``AGENT_CODE_EXEC``, which defaults to ON. Treat all executed code as
untrusted.
"""

from __future__ import annotations

import hashlib
import json
import inspect
import logging
import contextlib
import contextvars
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Collection, Dict, List, Mapping, Optional, Set, Tuple

from agent_runtime.extraction_flag import extraction_enabled
# Children are started through fork_safe, never subprocess directly: on macOS a fork of this
# process after its first reprojection kills the child before exec (see fork_safe).
from agent_runtime import fork_safe
from agent_runtime import code_watch, turn_control

def _num_env(name: str, default: float) -> float:
    """A numeric env var that tolerates being present but blank.

    `.env` files and compose interpolation both produce ``KEY=`` for an unset optional value,
    and a bare ``int(os.getenv(...))`` on that raises at IMPORT time — which does not degrade
    the sandbox, it takes the whole process down before it serves a request.
    """
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except (TypeError, ValueError):
        return default


# NOTE the default is the SLIM image on purpose: a fresh checkout must be able to run code
# without first building anything. The pre-baked image is opt-in via the env var, and the
# probe below reports which one is actually in play — see _log_image_choice.
DEFAULT_IMAGE = os.getenv("AGENT_CODE_EXEC_IMAGE", "python:3.11-slim")
# 180 s by default, and never more than AGENT_CODE_EXEC_MAX_TIMEOUT whatever the model asks for.
# 60 s killed real work: production T16 (2026-10-17) lost three of six runs to it, each a
# correct program on 9,843 buildings that needed two to four minutes. A longer run is no
# longer a silent one: it sends a heartbeat, can be stopped, and is reviewed while it runs
# (code_watch), so the limit can be generous without leaving someone staring at a spinner.
DEFAULT_TIMEOUT = int(os.getenv("AGENT_CODE_EXEC_TIMEOUT", "180"))
MAX_TIMEOUT = max(1, int(os.getenv("AGENT_CODE_EXEC_MAX_TIMEOUT", "600")))
DEFAULT_INSTALL_TIMEOUT = int(os.getenv("AGENT_CODE_EXEC_INSTALL_TIMEOUT", "300"))
# Per-run sandbox budget. 512m was too small for the real work this agent is asked to do:
# a city-scale incident CSV (~130k rows) through pandas + geopandas, a KDE/hexbin heatmap, or
# a spatial join all exceed it and die as an OOM kill with no useful stderr. 4g is generous
# for that class of job while still bounding a runaway loop far below a real server's RAM —
# raise AGENT_CODE_EXEC_MEMORY on a big host (a 60 GB box can comfortably afford 8g-16g).
DEFAULT_MEMORY = os.getenv("AGENT_CODE_EXEC_MEMORY", "4g")
# The deps-install phase needs headroom of its own: building/installing the scientific stack
# (numpy/pandas/scipy/geopandas) was getting OOM-killed (exit 137) under the old exec limit.
DEFAULT_INSTALL_MEMORY = os.getenv("AGENT_CODE_EXEC_INSTALL_MEMORY", "2g")
# 1 CPU serializes pandas/geopandas work that is trivially parallel; 2 keeps a single run
# responsive without letting one job monopolize a shared host.
DEFAULT_CPUS = os.getenv("AGENT_CODE_EXEC_CPUS", "2.0")
DEFAULT_PIDS = os.getenv("AGENT_CODE_EXEC_PIDS", "256")
MAX_OUTPUT_CHARS = 20_000
MAX_ARTIFACTS = 20
# What one run may leave in its working directory, and what it may print (stage 393). The disk is
# everybody's, and what a run printed is read into the agent's memory.
MAX_WORK_MB = int(_num_env("AGENT_CODE_EXEC_DISK_MB", 4000))
MAX_PRINTED_MB = 50
# Above this, an output file is called out in the run result. Cost was invisible: a 37 MB CSV
# was converted into an 89 MB intermediate GeoJSON and then immediately downsampled, every
# turn, with nothing in the transcript hinting that it had happened.
LARGE_ARTIFACT_MB = float(os.getenv("AGENT_LARGE_ARTIFACT_MB", "25"))
MAX_DEPS = 50
# Deps install under this dir inside the work dir; added to PYTHONPATH for the run.
DEPS_DIRNAME = ".deps"
# pip's scratch space during install — kept on the host-backed work dir (real disk)
# rather than the small in-container tmpfs, so installing big wheels (numpy/matplotlib)
# doesn't run out of space.
PIPTMP_DIRNAME = ".piptmp"
# The install container has network, so pip takes ready-made packages only (stage 368). To build
# one from source it would run the package's own code there.
WHEELS_ONLY = "--only-binary=:all:"
#: ``ExecResult.error`` of a run whose packages could not be installed.
INSTALL_FAILED = "dependency install failed"

# A conversation's durable workspace is never reaped otherwise: one directory per thread,
# forever, including every one-off question. That was survivable while a workspace held a few
# output files; it is not once it also holds a site-packages tree.
WORKSPACE_TTL_HOURS = _num_env("AGENT_CODE_EXEC_WS_TTL_HOURS", 72.0)
# Above this, the conversation's dependency cache is dropped and rebuilt. A cache is an
# optimisation, so the safe failure is to lose it, never to fill the disk.
DEPS_CACHE_MAX_MB = int(_num_env("AGENT_CODE_EXEC_DEPS_CACHE_MB", 2048))
# How often the TTL sweep may actually walk the work root (see _sweep_workspaces).
SWEEP_INTERVAL_S = 600.0
_last_sweep = 0.0
# When set, per-run sandbox work dirs are created under this path instead of the
# system temp dir. This is REQUIRED for Docker-out-of-Docker (agent runs in a
# container, shelling out to the host daemon): the path must exist at the SAME
# absolute location on the host (a shared bind mount), so the `docker run -v <work>:/work`
# the agent issues resolves to a real host directory the daemon can mount.
WORK_ROOT_ENV = "AGENT_CODE_EXEC_WORK_ROOT"
# The extracted method library is mounted READ-ONLY so the agent can
# `from iguide_methods import ...` and compose validated units in Python instead of chaining
# tool calls. Read-only because the library is generated from ingested elements: a run must
# never be able to edit the thing later runs will trust.
METHOD_LIBRARY_DIRNAME = "method_library"
METHOD_LIBRARY_MOUNT = "/opt/iguide_methods"

# A conservative pip requirement spec: name[extras]version-specifiers. No flags,
# no whitespace, no shell/path characters — deps are passed as argv (never a shell).
_DEP_RE = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9._-]*(\[[A-Za-z0-9,._-]+\])?"
    r"([<>=!~]=?[A-Za-z0-9._*+!-]+(,[<>=!~]=?[A-Za-z0-9._*+!-]+)*)?$"
)


# Heavy frameworks that take minutes to install and are rarely needed for the
# geospatial/data tasks this sandbox serves. Rejected unless an explicit
# AGENT_CODE_EXEC_PIP_ALLOW opts them in — this stops an ungrounded request (e.g.
# "forecast with an LSTM") from burning the whole install budget before the agent
# can recover. Tune via AGENT_CODE_EXEC_PIP_DENY (comma-separated, replaces this set).
_DEFAULT_PIP_DENY = {
    "tensorflow", "tensorflow-gpu", "tensorflow-cpu", "torch", "torchvision",
    "torchaudio", "jax", "jaxlib", "transformers", "keras", "mxnet", "paddlepaddle",
}


def _pip_denylist() -> set:
    raw = os.getenv("AGENT_CODE_EXEC_PIP_DENY")
    if raw is None:
        return _DEFAULT_PIP_DENY
    return {x.strip().lower() for x in raw.split(",") if x.strip()}


def _sanitize_deps(dependencies: Optional[List[Any]]) -> Tuple[List[str], List[str]]:
    """Return (allowed, rejected) pip specs. Rejects flags/odd specs; honors an explicit
    allowlist (AGENT_CODE_EXEC_PIP_ALLOW), else a denylist of heavy frameworks."""
    if not dependencies:
        return [], []
    allow = {x.strip().lower() for x in (os.getenv("AGENT_CODE_EXEC_PIP_ALLOW") or "").split(",") if x.strip()}
    deny = _pip_denylist()
    allowed: List[str] = []
    rejected: List[str] = []
    for raw in dependencies:
        spec = str(raw).strip()
        if not spec or spec.startswith("-") or any(c.isspace() for c in spec) or not _DEP_RE.match(spec):
            rejected.append(spec)
            continue
        name = re.split(r"[<>=!~\[]", spec, maxsplit=1)[0].strip().lower()
        if allow:
            if name not in allow:
                rejected.append(spec)
                continue
        elif name in deny:
            rejected.append(spec)
            continue
        allowed.append(spec)
    return allowed[:MAX_DEPS], rejected


# The sandbox image ships no third-party packages, so code that imports pandas dies with
# ModuleNotFoundError unless `dependencies` was passed. Observed in every data task: the model
# omits it, burns a container run, reads the traceback, then retries the byte-identical code
# with dependencies set. Infer the obvious ones from the source instead of charging the user a
# failed run for a detail the code already states.
_IMPORT_TO_PIP = {
    "pandas": "pandas", "geopandas": "geopandas", "numpy": "numpy", "shapely": "shapely",
    "matplotlib": "matplotlib", "scipy": "scipy", "sklearn": "scikit-learn", "pyproj": "pyproj",
    "fiona": "fiona", "rasterio": "rasterio", "seaborn": "seaborn", "statsmodels": "statsmodels",
    "pyarrow": "pyarrow", "networkx": "networkx", "folium": "folium", "mapclassify": "mapclassify",
    "requests": "requests", "bs4": "beautifulsoup4", "PIL": "pillow", "openpyxl": "openpyxl",
    # Baked into sandbox/Dockerfile with a numpy 2.4 shim. Listed so the probe sees the baked
    # copy and a declared `pysheds` is not reinstalled (with numba and llvmlite) on every run.
    "pysheds": "pysheds",
}


def _infer_deps(code: str, declared: List[str]) -> List[str]:
    """pip names for third-party modules the code imports but nobody declared."""
    imported = set(re.findall(r"^[ \t]*(?:import|from)[ \t]+([A-Za-z_][\w.]*)", str(code or ""), re.M))
    tops = {name.split(".")[0] for name in imported}
    have = {re.split(r"[<>=!~\[]", d)[0].strip().lower() for d in declared}
    return [pip for mod, pip in _IMPORT_TO_PIP.items() if mod in tops and pip.lower() not in have]


# ---------------------------------------------------------------------------
# What the sandbox image already ships
# ---------------------------------------------------------------------------
# ``pip install --target /work/.deps`` installs UNCONDITIONALLY — it does not consult the
# image's own site-packages. So baking pandas into the sandbox image saves nothing on its own:
# the install phase still runs and still spends its budget. The executor closes that gap by
# asking the image what it can already import and dropping those from the install list.
#
# The set is PROBED rather than declared, because a declared list drifts: an image that stops
# shipping a package would then suppress an install the code needs, and the run would die on
# ModuleNotFoundError with nothing naming the cause. A probe that fails returns nothing, so the
# worst case is the install phase we already pay for today.
PREINSTALLED_ENV = "AGENT_CODE_EXEC_PREINSTALLED"
PROBE_TIMEOUT = int(_num_env("AGENT_CODE_EXEC_PROBE_TIMEOUT", 60))

_LOG = logging.getLogger(__name__)
_probe_cache: Dict[str, frozenset] = {}
_image_logged: set = set()
_probe_lock = threading.Lock()

# A REAL import, not importlib.util.find_spec. find_spec locates the module file without
# loading it, so it answers True for a package whose extension module cannot link — measured:
# fiona and rasterio in a slim-based image find fine and then die on
# `ImportError: libexpat.so.1`. Skipping the install on the strength of that turns a slow run
# into a broken one, which is precisely the drift this probe exists to prevent. Importing all
# twenty costs ~2.5 s, once per process.
# Reports {pip_name: version}. The VERSION matters as much as the presence: see
# _constraints_text — an install into --target re-resolves the whole closure, so without the
# image's own versions to pin against it silently replaces them.
_PROBE_SCRIPT = (
    "import importlib, json, sys\n"
    "try:\n"
    "    from importlib.metadata import version as _v\n"
    "except Exception:\n"
    "    _v = lambda n: ''\n"
    "out = {}\n"
    "for mod, pip in json.loads(sys.argv[1]).items():\n"
    "    try:\n"
    "        importlib.import_module(mod)\n"
    "    except Exception:\n"
    "        continue\n"
    "    try:\n"
    "        out[pip] = _v(pip)\n"
    "    except Exception:\n"
    "        out[pip] = ''\n"
    "print(json.dumps(out))\n"
)


def _constraints_text(versions: Dict[str, str]) -> str:
    """A pip constraints file pinning the image's own packages to the image's own versions.

    ``pip install --target`` sets ignore_installed=True, so it re-resolves the FULL transitive
    closure of whatever is asked for — including numpy and pandas that the image already has —
    and installs them into the cache. PYTHONPATH precedes site-packages, so those copies then
    win for the rest of the conversation: asking for one small package silently swaps the
    numpy underneath rasterio and geopandas, which were compiled against the image's. The
    model is told ``installed: []`` for numpy, so nothing in the transcript shows the swap.

    Constraints do not install anything; they only bound versions if pip pulls one in. A
    genuine conflict now fails loudly with pip naming it, which beats an ABI mismatch that
    surfaces as a segfault three tools later.
    """
    if (os.getenv("AGENT_CODE_EXEC_PIN_IMAGE", "1") or "").strip().lower() in {"0", "false", "no", "off"}:
        # The escape hatch is real: pinning every baked package also blocks a legitimate
        # request for a newer one. Turning it off restores the silent-swap behaviour, which
        # is the right trade only if you know the image's compiled packages tolerate it.
        return ""
    lines = [f"{name}=={ver}" for name, ver in sorted(versions.items()) if ver]
    return "\n".join(lines) + ("\n" if lines else "")


def _dep_name(spec: str) -> Optional[str]:
    """The bare pip name of *spec*, or None when it carries a version or extra constraint.

    A pinned spec (``geopandas==0.14``) must not be satisfied by whatever version the image
    happens to ship, so only unconstrained names are eligible to be skipped.
    """
    text = str(spec or "").strip()
    if not text or re.search(r"[<>=!~\[]", text):
        return None
    return text.lower()


def _preinstalled_override() -> Optional[frozenset]:
    """``AGENT_CODE_EXEC_PREINSTALLED`` as a set, or None when unset.

    Set it to a comma-separated list to skip the probe (a custom backend, or a test), or to
    the empty string to turn the optimisation off entirely.
    """
    raw = os.getenv(PREINSTALLED_ENV)
    if raw is None:
        return None
    return frozenset(x.strip().lower() for x in raw.split(",") if x.strip())


def _drop_preinstalled(deps: List[str], have: frozenset) -> Tuple[List[str], List[str]]:
    """Split *deps* into (still to install, already in the image)."""
    if not have:
        return list(deps), []
    have_norm = {_normalize_dist(h) for h in have}
    kept: List[str] = []
    skipped: List[str] = []
    for spec in deps:
        name = _dep_name(spec)
        hit = bool(name) and _normalize_dist(name) in have_norm
        (skipped if hit else kept).append(spec)
    return kept, skipped


# A run phase WITH network, for measurement only. The comparison of 2026-10-09 (stage
# "Three ways to reach public data") needed the same peer with one difference, the run
# container's network, so this flag changes the run phase's `--network` and nothing else.
# Refused unless AGENT_MODE is explicitly `local` or `dev`: on any other mode, and with
# AGENT_MODE unset (which defaults to dev), the run stays `--network none` and a warning
# says why. A networked run reaches whatever its host reaches (the services beside it, the
# cloud metadata endpoint, the LAN), so it is never a deployment setting.
EXEC_NETWORK_ENV = "AGENT_CODE_EXEC_NETWORK"
_EXEC_NETWORK_MODES = ("local", "dev")


def exec_network() -> Optional[str]:
    """The docker network for the run phase, or None for ``--network none``.

    ``AGENT_CODE_EXEC_NETWORK``: unset/0/false/off/none = no network; 1/true/on = the default
    ``bridge``; any other value names a docker network.
    """
    raw = (os.getenv(EXEC_NETWORK_ENV) or "").strip()
    if raw.lower() in ("", "0", "false", "off", "no", "none"):
        return None
    mode = (os.getenv("AGENT_MODE") or "").strip().lower()
    if mode not in _EXEC_NETWORK_MODES:
        _LOG.warning("%s=%s REFUSED: AGENT_MODE must be set to one of %s (it is %r); the "
                       "sandbox run phase stays --network none", EXEC_NETWORK_ENV, raw,
                       "/".join(_EXEC_NETWORK_MODES), mode or "unset")
        return None
    if raw.lower() in ("1", "true", "on", "yes"):
        return "bridge"
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", raw):
        _LOG.warning("%s=%r is not a docker network name; the run stays --network none",
                       EXEC_NETWORK_ENV, raw)
        return None
    return raw


# --- egress through the gateway's proxy (G2) ----------------------------------------------------
#
# AGENT_CODE_EXEC_EGRESS (off by default) gives runs network the safe way: the container joins an
# INTERNAL docker network whose only other member is the egress proxy (gateway/egress), and is
# told to use it. It allows only the level's hosts, only on public addresses, within per-run caps,
# and logs each request with the run and turn. Unlike AGENT_CODE_EXEC_NETWORK (unchanged, and
# still refused outside local and dev mode) it is allowed in any mode, because the run cannot
# reach anything but the proxy. With it on, the install phase uses the same network and proxy
# instead of the default bridge. When both flags are set, egress wins.


def egress_level() -> str:
    """The egress level in force: off, packages, geodata or all (gateway/egress/policy.py)."""
    if not (os.getenv("AGENT_CODE_EXEC_EGRESS") or "").strip():
        return "off"                      # the default, decided without importing the gateway
    from gateway.egress import policy

    return policy.level(_LOG.warning)


def _egress_secret() -> str:
    from gateway.egress import policy

    return (os.getenv(policy.SECRET_ENV) or "").strip()


#: A user's tool plugin runs with only the hosts it declared and its user allows (stage 254).
#: Set around the plugin's run by ``sandboxed_plugins``; ``{"level": "off"}`` means no network.
_PLUGIN_RUN: "contextvars.ContextVar[Optional[Dict[str, Any]]]" = contextvars.ContextVar(
    "plugin_run_network", default=None)


@contextlib.contextmanager
def plugin_run_network(profile: Dict[str, Any]):
    """Runs started inside get ``profile`` as their network instead of the user's, and none at all
    in the run phase unless per-user profiles are on: only a profile the proxy reads per run can
    narrow a run to a plugin's hosts, so without one the run stays offline rather than get the
    deployment's wider list."""
    token = _PLUGIN_RUN.set(dict(profile))
    try:
        yield
    finally:
        _PLUGIN_RUN.reset(token)


def user_egress_profile() -> Optional[Dict[str, Any]]:
    """This turn's user's network (``compute_env.effective``), or None when runs do not carry one.

    Read from the caller's identity, so it must be called where the turn runs: the agent. The code
    execution service receives it in the run's request instead. Inside a plugin's run it is the
    plugin's narrowed profile (stage 254)."""
    if egress_level() == "off":
        return None
    narrowed = _PLUGIN_RUN.get()
    if narrowed is not None:
        return {"level": narrowed.get("level") or "off", "hosts": list(narrowed.get("hosts") or [])}
    try:
        from agent_runtime import compute_env

        eff = compute_env.effective()
        out = {"level": eff["level"], "hosts": list(eff.get("hosts") or [])}
        # Step 4 (stage 294): the user's keys, SEALED to the proxy, and GET only. Present only
        # where the proxy adds keys (compute_env.keys_enforced); a plugin's run never has them.
        if eff.get("keys"):
            out["keys"] = list(eff["keys"])
        if eff.get("get_only"):
            out["get_only"] = True
        return out
    except Exception:  # noqa: BLE001 - no profile: the deployment's level applies, as in G2
        _LOG.warning("could not read the user's compute environment", exc_info=True)
        return None


#: The container runtime for a code container that joins the egress network (plan step 5, stage
#: 299), e.g. ``runsc`` for gVisor. Unset, such a container uses Docker's default, as before.
EGRESS_RUNTIME_ENV = "AGENT_CODE_EXEC_EGRESS_RUNTIME"
_RUNTIME_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_RUNTIME_WARNED: List[bool] = []


def egress_runtime_args() -> List[str]:
    """``--runtime`` for a container with network (a run, a kernel, an install or a user's package
    build behind the egress proxy). Once a run has network, a container escape reaches the VM that
    holds the agent's secrets, so the plan puts these containers under a stronger runtime. A name
    that is not a runtime name raises, and ``egress_args`` then keeps the container offline rather
    than give it network under a runtime nobody chose. Docker itself refuses a runtime it does not
    have, and the run fails with Docker's message."""
    name = (os.getenv(EGRESS_RUNTIME_ENV) or "").strip()
    if not name:
        if not _RUNTIME_WARNED:
            _RUNTIME_WARNED.append(True)
            _LOG.warning("code runs have network through the egress proxy but %s is unset: they run "
                         "under Docker's default runtime, not gVisor", EGRESS_RUNTIME_ENV)
        return []
    if not _RUNTIME_NAME.fullmatch(name):
        raise ValueError(f"{EGRESS_RUNTIME_ENV}={name!r} is not a container runtime name")
    return ["--runtime", name]


def egress_args(run_id: str, turn_id: Optional[str], profile: Optional[Dict[str, Any]] = None,
                phase: str = "run") -> List[str]:
    """``docker run`` arguments that put a container behind the egress proxy, or [] when off.

    Refused (with a warning, the run keeps --network none) without the shared secret, which
    signs each run's login so the proxy's log names the run and turn.

    Per-user (``AGENT_CODE_EXEC_EGRESS_PROFILES``, step 2): the run's profile is its user's level
    and hosts. It comes from ``profile`` when given (the service), else from this turn's user. It is
    written where the proxy reads it and the run cannot. A user at ``off`` gets no network for the
    run phase, while the install phase still reaches the package registries (``compute_env``'s
    promise: "packages still install")."""
    if egress_level() == "off":
        return []
    from gateway.egress import policy

    # A plugin's run (stage 254): its own narrowed profile, set here or sent by the agent to the
    # service as ``plugin_run``. Offline unless it grants a host and the proxy reads profiles.
    narrowed = _PLUGIN_RUN.get() or (profile if isinstance(profile, dict) and profile.get("plugin_run")
                                     else None)
    if narrowed is not None:
        profile = {"level": narrowed.get("level") or "off", "hosts": list(narrowed.get("hosts") or [])}
        if phase == "run" and (profile["level"] == "off" or not policy.per_user_enabled()):
            return []
    secret = _egress_secret()
    if not secret:
        _LOG.warning("%s is on but %s is unset; the run stays --network none",
                     policy.LEVEL_ENV, policy.SECRET_ENV)
        return []
    decrypted = False
    if policy.per_user_enabled():
        prof = policy.clean_profile(profile) if profile is not None else None
        if prof is None:
            prof = policy.clean_profile(user_egress_profile() or {})
        if prof is not None:
            if prof["level"] == "off":
                if phase == "run":
                    return []
                prof = {"level": "packages", "hosts": []}
            if phase != "run":
                # The install phase (pip) is never decrypted: no keys, no GET-only.
                prof = {"level": prof["level"], "hosts": prof["hosts"]}
            decrypted = bool(prof.get("keys") or prof.get("get_only"))
            try:
                policy.write_profile(policy.profiles_dir() or "", run_id, prof)
            except OSError:
                # Without its profile the proxy would apply the deployment's list, which can be
                # wider than the user chose: refuse the network rather than widen it.
                _LOG.warning("egress profile for %s not written; the run stays offline", run_id,
                             exc_info=True)
                return []
    try:
        runtime = egress_runtime_args()
    except ValueError as exc:
        _LOG.warning("%s; the container stays offline", exc)
        return []
    args = ["--network", os.getenv(policy.NETWORK_ENV) or policy.DEFAULT_NETWORK, *runtime]
    env = policy.run_proxy_env(run_id, turn_id, secret,
                               os.getenv(policy.PROXY_ENV) or policy.DEFAULT_PROXY)
    for k, v in env.items():
        args += ["--env", f"{k}={v}"]
    if decrypted:
        args += _egress_ca_args()
    # A host behind a TLS-intercepting proxy of its own needs its CA inside the run as well.
    ca = (os.getenv("AGENT_CODE_EXEC_EXTRA_CA") or "").strip()
    if ca and os.path.isfile(ca):
        args += ["-v", f"{ca}:/etc/iguide-extra-ca.crt:ro"]
        for k in ("SSL_CERT_FILE", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE", "PIP_CERT"):
            args += ["--env", f"{k}=/etc/iguide-extra-ca.crt"]
    return args


def processor_args(cpus: str) -> List[str]:
    """A container's processors, and one calculation thread for each (stage 387). ``--cpus`` limits the time
    that a container gets. numpy and scikit-learn count the machine's processors instead and start a thread
    for each, and those spend that time waiting for one another. The last two let a thread that waits sleep."""
    return ["--cpus", cpus, "--env", f"OMP_NUM_THREADS={max(1, int(float(cpus)))}",
            "--env", "OMP_WAIT_POLICY=passive", "--env", "OPENBLAS_THREAD_TIMEOUT=4"]      # 4 is its least


def _user_deps_args(user_deps: Optional[Path], pythonpath: str) -> List[str]:
    """``PYTHONPATH`` for a run, with the user's package cache after everything else on it and
    mounted read-only (stage 295). Without one, exactly the variable it was."""
    if user_deps is None:
        return ["--env", f"PYTHONPATH={pythonpath}"]
    from agent_runtime.user_packages import MOUNT

    return ["--env", f"PYTHONPATH={pythonpath}:{MOUNT}", "-v", f"{user_deps}:{MOUNT}:ro",
            "--env", f"PATH={MOUNT}/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"]


#: Where a decrypted run finds the proxy's CA bundle, and the variables that point libraries at it.
EGRESS_CA_MOUNT = "/etc/iguide-egress-ca.pem"
_CA_VARS = ("SSL_CERT_FILE", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE", "PIP_CERT",
            "NODE_EXTRA_CA_CERTS")


def _egress_ca_args() -> List[str]:
    """Mount the egress proxy's CA bundle into a run whose HTTPS the proxy decrypts (step 4: the
    run carries keys or GET only). The proxy writes the bundle as the public roots plus its own CA
    (``gateway/egress/image/entrypoint.py``), so the hosts it only splices still verify. Without
    the file the run gets no bundle and a decrypted host fails its certificate check: closed,
    never a key sent somewhere unverified."""
    from gateway.egress import keys

    ca = (os.getenv(keys.CA_ENV) or "").strip()
    if not ca or not os.path.isfile(ca):
        _LOG.warning("%s is not a file; a run with keys or GET only will fail TLS to the hosts "
                     "the proxy decrypts", keys.CA_ENV)
        return []
    args = ["-v", f"{ca}:{EGRESS_CA_MOUNT}:ro"]
    for k in _CA_VARS:
        args += ["--env", f"{k}={EGRESS_CA_MOUNT}"]
    return args


def _current_turn_id() -> Optional[str]:
    try:
        handle = turn_control.current()
        return handle.id if handle is not None else None
    except Exception:  # noqa: BLE001
        return None


def egress_note(*run_ids: str) -> str:
    """The run's network record for its stderr: hosts reached, and each refusal with the
    setting that would allow it. Empty when egress is off or the log is not readable here."""
    if egress_level() == "off":
        return ""
    try:
        from gateway.egress import log as egress_log

        rows = [r for rid in run_ids if rid for r in egress_log.run_rows(rid)]
        return egress_log.note_for_run(rows)
    except Exception:  # noqa: BLE001 - the record must never cost the run its result
        _LOG.warning("egress log unreadable", exc_info=True)
        return ""


# Told to the model only while the run phase really has network: every prompt and tool
# description here says the sandbox has none, and a model told so never tries.
EXEC_NETWORK_NOTE = (
    "NETWORK (this deployment only): the code's RUN phase HAS outbound network. Code may "
    "download public data itself (requests, urllib, geopandas.read_file(url), pystac-client, "
    "rasterio on an https URL). This overrides any instruction elsewhere that says the "
    "sandbox has no network. Credentials are not available inside the sandbox. "
)


def _runs_have_egress() -> bool:
    """Whether this turn's runs get network through the egress proxy: the deployment's level, or,
    per user, this user's (a user at 'off' has none, and must not be told otherwise)."""
    if egress_level() == "off":
        return False
    from gateway.egress import policy

    if policy.per_user_enabled():
        prof = user_egress_profile()
        return not (prof and prof.get("level") == "off")
    return True


def sandbox_capability_note() -> str:
    """What the code can reach beyond its files, for the peers' prompts and execute_code."""
    from agent_runtime import tool_bridge

    note = EXEC_NETWORK_NOTE if (exec_network() or _runs_have_egress()) else ""
    if tool_bridge.enabled():
        note += tool_bridge.model_note()
    return note


def is_code_exec_enabled() -> bool:
    """Whether code execution is enabled. **On by default**; set ``AGENT_CODE_EXEC`` to a falsy
    value (0/false/no/off) to disable the sandboxed ``execute_code`` tool."""
    return (os.getenv("AGENT_CODE_EXEC", "1") or "").strip().lower() not in {"0", "false", "no", "off"}


def _clip(text: Any, limit: int = MAX_OUTPUT_CHARS) -> str:
    s = "" if text is None else str(text)
    return s if len(s) <= limit else (s[:limit] + f"\n…[truncated {len(s) - limit} chars]")


def _timed_out_output(exc: subprocess.TimeoutExpired) -> Tuple[str, str]:
    """(stdout, stderr) of a killed run, as text.

    ``TimeoutExpired`` carries the partial output as BYTES even when the run asked for
    ``text=True`` (documented: "always bytes when any output was captured"). Passed on as it
    was, the first ``"..." in stderr`` after the run raised ``TypeError: a bytes-like object is
    required, not 'str'`` out of execute_code, so a run that printed and then timed out failed
    the whole code peer instead of returning ``timed_out``. GIS harness T16, 2026-10-16: twice,
    each time a script that printed its CRS checks and then overlaid 9,843 buildings.
    """
    def text(out: Any) -> str:
        if out is None:
            return ""
        if isinstance(out, (bytes, bytearray)):
            return bytes(out).decode("utf-8", errors="replace")
        return str(out)
    return text(exc.stdout), text(exc.stderr)


@dataclass
class _RunInfo:
    """What one supervised run leaves beyond the (code, stdout, stderr, timed_out, error) tuple
    every backend's ``_run`` returns. Filled in by :func:`_supervise`."""
    watch: Optional["code_watch.RunWatch"] = None
    runtime: Optional[Path] = None          # the run's .iguide_rt directory (stack dumps)
    work: Optional[Path] = None              # its working directory, whose size has a limit
    script: str = "script.py"
    line_offset: int = 0                     # lines the invariant gate put before the code
    code_lines: int = 0
    interrupt: Optional["code_watch.Interrupt"] = None
    frames: List[Dict[str, Any]] = field(default_factory=list)
    ran_s: Optional[float] = None
    egress_runs: List[str] = field(default_factory=list)   # container names, for the egress log
    user_deps: Optional[Path] = None         # the user's package cache, mounted ro (stage 295)


def _prepare_runtime(work: Path) -> Optional[Path]:
    """Write the run's sitecustomize (stack dumps on SIGUSR1) into ``work/.iguide_rt``."""
    rt = work / code_watch.RUNTIME_DIRNAME
    try:
        rt.mkdir(exist_ok=True)
        (rt / "sitecustomize.py").write_text(code_watch.SITECUSTOMIZE, encoding="utf-8")
        stack = rt / code_watch.STACK_FILENAME
        stack.write_text("", encoding="utf-8")
        os.chmod(rt, 0o777)
        os.chmod(stack, 0o666)    # written by the container's user, which is not ours
    except OSError:
        return None
    return rt


def _read_tail(fh: Any, limit: int) -> str:
    """The last *limit* bytes a child has written to *fh*, read without moving its offset.

    The child shares the file description, so a seek here would move where its next write
    lands; ``pread`` reads at an offset and leaves the shared one alone."""
    try:
        fd = fh.fileno()
        size = os.fstat(fd).st_size
        start = max(0, size - limit)
        return os.pread(fd, size - start, start).decode("utf-8", errors="replace")
    except (OSError, ValueError):
        return ""


def _held(work: Optional[Path]) -> int:
    """How many bytes are in a folder that code writes to, the reserved ones in it included."""
    total = 0
    for at, _dirs, names in os.walk(work) if work is not None else ():
        for name in names:
            with contextlib.suppress(OSError):
                total += os.lstat(os.path.join(at, name)).st_size
    return total


def _too_much(work: Optional[Path], before: int, *printed: Any) -> Optional["code_watch.Interrupt"]:
    """Why a run may not go on, once it has printed or written too much. What was in its folder *before* is no
    reason, so that a run can still make room there."""
    if sum(os.fstat(out.fileno()).st_size for out in printed) > MAX_PRINTED_MB * 1_000_000:
        return code_watch.Interrupt("too_much", f"stopped: the code printed more than {MAX_PRINTED_MB} MB. "
                                                "Print a summary, and write data to a file")
    held = _held(work) if MAX_WORK_MB > 0 else 0
    if held > max(before + 1_000_000, MAX_WORK_MB * 1_000_000):       # a run always leaves its own record
        return code_watch.Interrupt("too_much", (
            f"stopped: the working directory holds {held // 1_000_000:,} MB, and may hold {MAX_WORK_MB:,} MB. None "
            "of the files of this run was kept. Write less, or delete what is no longer needed"))
    return None


def _supervise(argv: Any, *, timeout: int, info: _RunInfo,
               kill: Callable[[Any], None], signal_stack: Callable[[Any], None],
               grace: float = 0.0, cwd: Optional[Path] = None,
               env: Optional[Dict[str, str]] = None,
               popen: Optional[Callable[..., Any]] = None) -> Tuple[Optional[int], str, str, bool]:
    """Run *argv* and watch it: a Stop, the time limit, how much it writes, and the concurrent review.

    Replaces a single blocking ``run(timeout=...)``, which could do none of those things: the
    agent learned only "execution timed out", the browser saw nothing for a minute, and Stop
    left the container computing. Output goes to files rather than pipes so a live tail can be
    read for the review without draining the child's pipe.

    Returns ``(returncode, stdout, stderr, timed_out)``; ``info`` gets the interrupt, the stack
    frames sampled before a timeout kill, and the run's wall time.
    """
    def sample() -> List[Dict[str, Any]]:
        if info.runtime is None:
            return []
        stack_path = info.runtime / code_watch.STACK_FILENAME
        try:
            before = stack_path.stat().st_size
        except OSError:
            return []
        try:
            signal_stack(proc)
        except Exception:  # noqa: BLE001 - a missing sample is not a failure
            return []
        deadline = time.monotonic() + 1.5
        size = before
        while time.monotonic() < deadline:
            time.sleep(0.1)
            try:
                now = stack_path.stat().st_size
            except OSError:
                return []
            if now > before and now == size:    # grew, then stopped growing: complete
                break
            size = now
        try:
            with open(stack_path, "rb") as fh:
                fh.seek(before)
                text = fh.read().decode("utf-8", errors="replace")
        except OSError:
            return []
        return code_watch.parse_stack(text, script=info.script, line_offset=info.line_offset,
                                      code_lines=info.code_lines)

    with tempfile.TemporaryFile() as out_f, tempfile.TemporaryFile() as err_f:
        before = _held(info.work)
        started = looked = time.monotonic()
        # ``popen`` is the code execution service's client when there is one (gateway G2): a
        # remote run that behaves like a Popen and fills these same files as it goes.
        proc = (popen or fork_safe.popen)(argv, stdout=out_f, stderr=err_f, cwd=cwd, env=env)
        timed_out = False
        watch = info.watch
        if watch is not None:
            watch.start(code_watch.RunProbe(sample_stack=sample,
                                            stdout_tail=lambda: _read_tail(out_f, 4000)))
        returncode: Optional[int] = None
        try:
            while True:
                try:
                    returncode = proc.wait(timeout=0.25)
                    info.interrupt = _too_much(info.work, before, out_f, err_f)
                    break
                except subprocess.TimeoutExpired:
                    pass
                elapsed = time.monotonic() - started
                if turn_control.cancel_requested():
                    info.interrupt = code_watch.Interrupt("cancelled", turn_control.STOPPED)
                    break
                if time.monotonic() - looked >= 1:
                    info.interrupt = _too_much(info.work, before, out_f, err_f)
                    if info.interrupt is not None:
                        break
                    looked = time.monotonic()
                if elapsed >= timeout + grace:
                    timed_out = True
                    info.frames = sample()     # where it was, before it is gone
                    break
                if watch is not None:
                    info.interrupt = watch.tick(elapsed)
                    if info.interrupt is not None:
                        break
        finally:
            if returncode is None:
                try:
                    kill(proc)
                except Exception:  # noqa: BLE001
                    pass
                try:
                    returncode = proc.wait(timeout=20)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    returncode = proc.wait()
            if timed_out or info.interrupt is not None:
                returncode = None
            info.ran_s = round(time.monotonic() - started, 1)
        out_f.seek(0)
        err_f.seek(0)
        stdout, stderr = (f.read(MAX_PRINTED_MB * 1_000_000).decode("utf-8", errors="replace") for f in (out_f, err_f))
    if watch is not None:
        outcome = ("timed_out" if timed_out else info.interrupt.kind if info.interrupt
                   else "ok" if returncode == 0 else "failed")
        watch.finish(ran_s=info.ran_s or 0.0, outcome=outcome)
    return returncode, stdout, stderr, timed_out


def method_library_root() -> Optional[Path]:
    """Where the generated method library lives, built or not: the ONE answer for its reader and
    its writers.

    They used to disagree. The reader (below) honoured ``AGENT_METHOD_LIBRARY_DIR`` while both
    writers — ``extractors/emitters/library_emitter.py`` and ``scripts/build_method_library.py``
    — wrote to ``storage_root()/method_library`` regardless. Setting the variable, which
    Docker-out-of-Docker requires (docker-compose.extraction.yml), therefore built the library in
    one place and read it from another, empty one.
    """
    override = (os.getenv("AGENT_METHOD_LIBRARY_DIR") or "").strip()
    if override:
        return Path(override).expanduser()
    try:
        from agent_runtime.file_store import storage_root
        return Path(storage_root()) / METHOD_LIBRARY_DIRNAME
    except Exception:
        return None


def method_library_dir() -> Optional[Path]:
    """Path of the generated method library, or None when nothing is ingested yet.

    Under Docker-out-of-Docker this path is also the bind SOURCE of the sandbox's library mount,
    which the host's daemon resolves, so it must exist at the same absolute path on the host.
    """
    p = method_library_root()
    # "Ingested" means the package exists, not merely the directory. An empty directory used to
    # count, so it was mounted and put first on the sandbox PYTHONPATH with nothing in it.
    return p if (p is not None and (p / "iguide_methods").is_dir()) else None


def artifacts_enabled() -> bool:
    from agent_runtime.artifacts import artifacts_enabled as _enabled
    return _enabled()


def invariant_gate_enabled() -> bool:
    """Whether to append the in-sandbox invariant checks. **On whenever the extraction bundle is.**

    Unset, ``AGENT_INVARIANT_GATE`` follows ``AGENT_EXTRACTION`` (agent_runtime/extraction_flag.py),
    which is off by default, so a deployment that has not opted into the bundle runs exactly the
    code it ran before. Inside the bundle, on-by-default is deliberate: the failure it catches — a
    distance computed in a geographic CRS — produces a plausible number and no error, so a gate
    that has to be remembered protects nobody. An explicit value wins either way. The epilogue
    cannot fail a run (every check is guarded and the writer swallows OSError), so the cost of
    leaving it on is one JSON file.
    """
    raw = (os.getenv("AGENT_INVARIANT_GATE") or "").strip().lower()
    if not raw:
        # Unset: follow the extraction bundle (agent_runtime/extraction_flag.py), OFF by default,
        # so integrating it changes no deployed run until it is switched on.
        return extraction_enabled()
    return raw not in {"0", "false", "no", "off"}


def contracts_for_code(code: str) -> Dict[str, Any]:
    """Declared invariants for every library unit this code imports.

    Resolved AGENT-side from the registry, then injected into the run as a literal. The sandbox
    has no network and the library mount is optional, so a guard that tried to read the registry
    itself could silently fail to install — and a guard that does not install reads exactly like
    a contract that passed.
    """
    try:
        from agent_runtime.artifacts import library_units_used
        from agent_runtime.method_library import load_registry
    except Exception:
        return {}
    used = library_units_used(code or "")
    if not used:
        return {}
    registry = load_registry()
    if not registry:
        return {}
    out: Dict[str, Any] = {}
    for ref in used:
        module, symbol = ref.get("module"), ref.get("symbol")
        if not (module and symbol):
            continue
        # Match on the ELEMENT PACKAGE plus symbol, not on the exact `v_<sha>` module string.
        # Exact-string equality meant the element-package alias
        # (`from iguide_methods.ke_x import symbol`) resolved nothing, so importing a unit the
        # documented friendly way turned enforcement off silently.
        element_pkg = module.split(".")[1] if module.count(".") >= 1 else ""
        entry = next((v for v in registry.values()
                      if isinstance(v, dict) and v.get("module") == module
                      and v.get("library_symbol") == symbol), None)
        if entry is None and element_pkg:
            entry = next((v for v in registry.values()
                          if isinstance(v, dict) and not v.get("ambiguous")
                          and v.get("library_symbol") == symbol
                          and v.get("element_package") == element_pkg), None)
        invariants = [i for i in ((entry or {}).get("invariants") or []) if isinstance(i, dict)]
        if invariants:
            # Keyed and patched on the REGISTRY's module, which is the one that actually holds
            # the function object — the alias path resolves to the same unit.
            out[symbol] = {"module": (entry or {}).get("module") or module,
                           "symbol": symbol, "invariants": invariants}
    return out


def _note_printed_outputs(verification: Dict[str, Any], stdout: Any, work: Path) -> Dict[str, Any]:
    """Name the near-miss: ``print('IGUIDE_OUTPUTS =', {...})`` declares nothing.

    The gate reads the module-level VARIABLE, so a run that printed its numbers instead declared
    none, and none of them was checked. Seen in the map UI on 2026-10-01: ``declared_outputs.json``
    was ``{}`` on a run whose stdout carried the dict. Only the agent side sees stdout, so it is
    detected here and stated as a cannot_determine that says what to do. Never raises.
    """
    try:
        from agent_runtime.sandbox_verify import DECLARED_FILENAME, DECLARED_OUTPUTS, UNKNOWN

        if not verification or DECLARED_OUTPUTS not in str(stdout or ""):
            return verification
        path = work / DECLARED_FILENAME
        declared = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        if declared:
            return verification
        finding = {"check": "declared_outputs", "status": UNKNOWN, "target": DECLARED_OUTPUTS,
                   "message": (f"{DECLARED_OUTPUTS} was printed, not assigned: the gate reads a "
                               f"module-level variable, so none of the printed numbers was "
                               f"checked. Assign {DECLARED_OUTPUTS} = {{...}} at module scope.")}
        counts = dict(verification.get("counts") or {})
        counts[UNKNOWN] = counts.get(UNKNOWN, 0) + 1
        verdict = verification.get("verdict")
        return {**verification, "findings": [*(verification.get("findings") or []), finding],
                "counts": counts, "verdict": verdict if verdict == "fail" else UNKNOWN}
    except Exception:
        return verification


def _read_checks(work: Path, stdout: Any = None, *, code: Optional[str] = None) -> Dict[str, Any]:
    """Load the invariant gate's report, if it wrote one.

    Absent is not a failure: the gate may be disabled, or the run may have died before the
    epilogue. Absent and "checked, all fine" must stay distinguishable, so this returns {} for
    absent rather than a synthetic pass.

    *stdout* is the run's printed output. Its figures and the measuring calls' recorded values
    are typed here (agent_runtime/measured_outputs.py), so the unit and CRS checks run without
    the script declaring anything.

    *code* is the script that ran. What each figure IS is read from it (stage 54,
    agent_runtime/figure_kinds.py), and a check that needs a figure's kind or its reach applies
    only when the code says so: a degree measurement only compared with zero or only printed
    before a reprojected one, an empty column no line reads, a declared count that counted no
    frame's rows. What was set aside is listed in `kind_notes`.
    """
    from agent_runtime.sandbox_verify import CHECKS_FILENAME

    path = work / CHECKS_FILENAME
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    # Keep the payload small, but never at the cost of the evidence for the verdict. The cap
    # used to slice an unsorted list, so a report with 12 cannot_determine findings ahead of a
    # single `fail` shipped verdict="fail" with no fail finding — and the gate keyed on
    # findings, so nothing reacted.
    # Units are judged HERE, where a unit library is available, from the declarations the
    # sandbox reported as written (stage 43; agent_runtime/declared_outputs.py). The typed
    # values travel on the result as `outputs`: {name, value, unit, dimension, measured_in_crs}.
    outputs: List[Dict[str, Any]] = []
    try:
        from agent_runtime import figure_kinds

        data = figure_kinds.reclassify(data, code)
    except Exception:  # noqa: BLE001 - a refinement; the report stands without it
        pass
    try:
        from agent_runtime import declared_outputs

        extra, outputs = declared_outputs.evaluate(data, code=code)
        data = {**data, "findings": [*(data.get("findings") or []), *extra],
                **declared_outputs.merge_verdict(data, extra)}
    except Exception as exc:  # noqa: BLE001 - the unit check must never cost the run its report
        # Never silently: an image built without the unit library would otherwise pass a null
        # unit. Every declaration becomes an explicit unknown.
        if data.get("declared"):
            extra = [{"check": "declared_units", "status": "cannot_determine",
                      "target": str(d.get("name")),
                      "message": f"declared units were not checked: {type(exc).__name__}: {exc}"}
                     for d in data["declared"] if isinstance(d, dict)][:12]
            counts = dict(data.get("counts") or {})
            counts["cannot_determine"] = counts.get("cannot_determine", 0) + len(extra)
            data = {**data, "findings": [*(data.get("findings") or []), *extra],
                    "counts": counts,
                    "verdict": "fail" if counts.get("fail") else "cannot_determine"}
    # Undeclared: what the run printed with a unit, and what its measuring calls returned. Never
    # at the cost of the report: a failure here leaves the declared path's result as it was.
    try:
        from agent_runtime import declared_outputs, measured_outputs

        extra, captured = measured_outputs.evaluate(data, stdout)
        if extra or captured:
            data = {**data, "findings": [*(data.get("findings") or []), *extra],
                    **declared_outputs.merge_verdict(data, extra)}
            outputs = [*outputs, *captured][:max(len(outputs), measured_outputs.MAX_OUTPUTS)]
    except Exception:  # noqa: BLE001
        pass
    order = {"fail": 0, "cannot_determine": 1}
    findings = sorted((f for f in (data.get("findings") or [])
                       if isinstance(f, dict) and f.get("status") != "pass"),
                      key=lambda f: order.get(f.get("status"), 2))
    truncated = max(0, len(findings) - 12)
    return {"verdict": data.get("verdict"), "counts": data.get("counts") or {},
            "inspected": data.get("inspected") or [], "findings": findings[:12],
            **({"outputs": outputs} if outputs else {}),
            # The recorded values stay in checks.json: this dict is in the model's tool result.
            **({"metric_ops": [{k: v for k, v in o.items() if k != "values"}
                               for o in data["metric_ops"][:12] if isinstance(o, dict)]}
               if data.get("metric_ops") else {}),
            **({"findings_truncated": truncated} if truncated else {}),
            # The reference recomputations (plan step 4b), compact: no arrays, at most eight.
            **({"reference": [_compact_reference(r) for r in data["reference"][:8]
                              if isinstance(r, dict)]}
               if data.get("reference") else {}),
            **({"kind_notes": data["kind_notes"][:6]} if data.get("kind_notes") else {}),
            **({"error": data["error"]} if data.get("error") else {})}


def _compact_reference(r: Dict[str, Any]) -> Dict[str, Any]:
    keep = ("method", "status", "reason", "engine", "model", "pykrige_parameters", "target",
            "diagonal_max", "n", "transform", "star", "agent", "reference", "agent_z_max",
            "reference_z_max", "max_abs_z_diff", "counts", "cold_counts", "candidates",
            "coordinates")
    return {k: r[k] for k in keep if k in r}


def session_workspace_dir(session: Optional[str]) -> Optional[Path]:
    """The durable workspace for *session*, or None without a work root.

    Public so agent-side staging writes into the SAME directory the next run carries into /work:
    a file staged anywhere else would exist on the host and be missing in the container, which
    surfaces inside a sandbox with no network as a bare "file not found".
    """
    return _session_workspace(session)


@dataclass
class ExecResult:
    exit_code: Optional[int]
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False
    error: Optional[str] = None
    artifacts: List[Dict[str, Any]] = field(default_factory=list)
    backend: str = ""
    code: str = ""   # the executed source (also saved as a downloadable artifact)
    installed: List[str] = field(default_factory=list)  # pip deps installed before the run
    # Findings from the in-sandbox invariant gate. Empty dict = the gate did not run.
    verification: Dict[str, Any] = field(default_factory=dict)
    # Calls the code made through the tool bridge (agent_runtime/tool_bridge.py), in order.
    bridge_calls: List[Dict[str, Any]] = field(default_factory=list)
    # Why the run was stopped before it ended on its own: "review" (the concurrent code review
    # found a critical problem) or "cancelled" (the person stopped the turn). None otherwise.
    interrupted: Optional[str] = None
    # A timed-out run's last position: line, its source, the call stack, and the rule finding
    # that explains it (code_watch.stack_report).
    stuck_at: Optional[Dict[str, Any]] = None
    # The concurrent review's record (code_watch.RunWatch), and the pre-run rule findings.
    review: Optional[Dict[str, Any]] = None
    rule_findings: List[Dict[str, Any]] = field(default_factory=list)
    parameter_checks: List[Dict[str, Any]] = field(default_factory=list)
    ran_seconds: Optional[float] = None
    time_limit_s: Optional[int] = None
    # The code looked for a network that the sandbox does not have (``found_no_network``).
    no_network: bool = False

    @property
    def ok(self) -> bool:
        return self.error is None and not self.timed_out and self.exit_code == 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ok": self.ok,
            "exit_code": self.exit_code,
            "stdout": self.stdout,
            "stderr": self.stderr,
            "timed_out": self.timed_out,
            "error": self.error,
            "code": self.code,
            "installed": self.installed,
            "artifacts": self.artifacts,
            "backend": self.backend,
            # Surfaced INSIDE the tool result, not appended to the answer afterwards, so the
            # model can react in-loop: reproject and re-run rather than caveat a wrong number.
            "verification": self.verification,
            **({"bridge_calls": self.bridge_calls} if self.bridge_calls else {}),
            **({"interrupted": self.interrupted} if self.interrupted else {}),
            **({"stuck_at": self.stuck_at} if self.stuck_at else {}),
            **({"review": self.review} if self.review else {}),
            **({"performance_hints": self.rule_findings} if self.rule_findings else {}),
            **({"parameter_checks": self.parameter_checks} if self.parameter_checks else {}),
            **({"ran_seconds": self.ran_seconds} if self.ran_seconds is not None else {}),
            **({"time_limit_s": self.time_limit_s} if self.time_limit_s else {}),
            **({"no_network": True} if self.no_network else {}),
        }


def _persist_artifacts(work: Path, exclude: set, no_room: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    """Persist files the run created in *work* to the agent file store. ``no_room`` collects what the store
    said of each one that its user has no room for."""
    from agent_runtime.file_store import StoreFull, create_output_file_from_path

    artifacts: List[Dict[str, Any]] = []
    for path in sorted(work.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(work)
        if str(rel) in exclude or (rel.parts and rel.parts[0] in {"__pycache__", DEPS_DIRNAME, PIPTMP_DIRNAME}):
            continue
        if len(artifacts) >= MAX_ARTIFACTS:
            break
        try:
            rec = create_output_file_from_path(path, filename=path.name)
            artifacts.append(
                {
                    "file_id": rec["file_id"],
                    "filename": rec["filename"],
                    "download_url": rec.get("download_url"),
                    "size_bytes": rec.get("size_bytes"),
                }
            )
        except StoreFull as exc:
            if no_room is not None:
                no_room.append(f"{rel}: {exc}")
        except Exception:
            continue
    return artifacts


# A container killed by a signal exits with a NEGATIVE code and usually writes nothing to
# stderr. Reported bare, that reads to the model as "it just failed", and it then invents a
# cause (observed: "failed due to dependency issues") and gives up instead of retrying. Naming
# the signal — and what usually causes it here — lets the agent choose a real next step.
_SIGNAL_DIAGNOSIS = {
    9: ("SIGKILL", "the sandbox hit its memory limit (or was killed). Reduce the data held in "
                   "memory — read in chunks, downsample, or write results incrementally."),
    11: ("SIGSEGV", "the sandbox process crashed. This is usually a native-library or memory "
                    "fault, not your logic; retry once, and if it repeats use smaller inputs or "
                    "avoid the heavy native dependency (a pure-stdlib or pandas-only version "
                    "often works)."),
    6: ("SIGABRT", "a native library aborted the process. Try a simpler approach or fewer "
                   "third-party dependencies."),
    15: ("SIGTERM", "the sandbox was terminated (time or resource limit)."),
}



def _size_report(artifacts: List[Dict[str, Any]]) -> Optional[str]:
    """Name the run's output sizes when they are big enough to matter."""
    sized = [(a.get("filename") or "?", int(a.get("size_bytes") or 0)) for a in artifacts]
    big = [(n, b) for n, b in sized if b >= LARGE_ARTIFACT_MB * 1024 * 1024]
    if not big:
        return None
    total_mb = sum(b for _, b in sized) / 1024 / 1024
    listed = ", ".join(f"{n} {b / 1024 / 1024:.1f} MB" for n, b in big)
    return (f"[large output: {listed}; {total_mb:.1f} MB written this run. If it is an intermediate, "
            f"the geo tools read the ORIGINAL upload directly (CSV/shapefile/GeoPackage/GeoParquet), "
            f"so converting first is usually avoidable; otherwise write only the columns you need.]")


def _diagnose_abnormal_exit(exit_code: Optional[int], stderr: str, error: Optional[str]) -> Optional[str]:
    """Explain a signal-killed run so the caller gets a cause, not a silent failure.

    Two conventions reach us: a negative code when the docker CLI itself is signalled, and
    128+N when the CONTAINER is signalled (docker's own convention — an OOM kill is 137).
    Both used to surface as a bare non-zero exit with empty stderr.
    """
    if error or not isinstance(exit_code, int) or exit_code == 0:
        return None
    if exit_code < 0:
        signo = -exit_code
    elif 128 < exit_code < 160:
        signo = exit_code - 128
    else:
        return None  # an ordinary non-zero exit: the traceback in stderr is the explanation
    name, hint = _SIGNAL_DIAGNOSIS.get(signo, (f"signal {signo}", "the sandbox terminated abnormally."))
    detail = f"code execution was killed by {name} (exit {exit_code}); {hint}"
    if not (stderr or "").strip():
        detail += " No stderr was produced, so nothing was written and no output files exist."
    return detail


# The top-level package only. `No module named 'iguide_methods.ke_x'` names a wrong element
# module, which the traceback already explains; it is not a missing library.
_LIBRARY_MISSING = "No module named 'iguide_methods'"
_library_warned: set = set()


def _diagnose_library_import(stderr: str, backend: str) -> Optional[str]:
    """Say WHY ``iguide_methods`` would not import, which the traceback cannot.

    Three causes raise the same ModuleNotFoundError and call for different responses. The one
    that matters is a library that is built but invisible to the sandbox. Under
    Docker-out-of-Docker the host's daemon resolves the bind source, and the default location
    (storage_root()/method_library) sits on a named volume the host does not have at that path,
    so the daemon creates an empty directory and mounts THAT. Meanwhile the agent side lists the
    methods, with import lines, and every one of them fails here.
    """
    if _LIBRARY_MISSING not in (stderr or ""):
        return None
    if not extraction_enabled():
        return "[`iguide_methods` does not exist in this deployment; write the function inline.]"
    lib = method_library_dir()
    if lib is None:
        return ("[no method library has been built in this deployment, so `iguide_methods` does "
                "not exist yet; write the function inline.]")
    if str(lib) not in _library_warned:
        _library_warned.add(str(lib))
        _LOG.warning(
            "method library at %s is built but a %s sandbox could not import it.%s", lib, backend,
            " Under Docker-out-of-Docker the daemon resolves that path on the HOST, so it must "
            "exist at the same absolute path there (docker-compose.extraction.yml); otherwise an "
            "empty directory is mounted." if backend == "docker" else "")
    return ("[the method library is built in this deployment but is not visible inside the "
            "sandbox: a mount problem on the server, logged for its operator. No library method "
            "can be imported until it is fixed; write the function inline.]")


# What a resolver, GDAL and a bare address say where there is no network. They read like an outage,
# so the next run asked another host, or the same one again.
_NO_NETWORK = re.compile(r"Temporary failure in name resolution|Name or service not known|"
                         r"Could not resolve host|\[Errno 101\] Network is unreachable|"
                         r"Failed to open dataset[^\n]*/vsicurl/")
_NO_WHEEL = re.compile(r"No matching distribution found for (\S+)")
NO_NETWORK = ("this code looked for the network, and the sandbox has none. Another host or library, or "
              "another try, meets the same.")


def found_no_network(output: str) -> bool:
    """Whether the ``output`` of sandboxed code shows that it looked for a network and there is none
    (stage 368). Where runs go through the proxy, ``egress_note`` names each refused host."""
    return bool(_NO_NETWORK.search(output or "")) and not exec_network() and not _runs_have_egress()


def went_without(result: Mapping[str, Any]) -> Optional[str]:
    """What a tool's result says its code needed and the sandbox could not give it, "network" or
    "package", for the plugins that have another way to it (``Plugin.result_note``)."""
    try:
        got = json.loads(result.get("content") or "")
    except (TypeError, ValueError):
        return None
    if not isinstance(got, dict):
        return None
    if got.get("no_network") is True:
        return "network"
    return "package" if INSTALL_FAILED in str(got.get("error") or "") else None


def _diagnose_install(stderr: str) -> Optional[str]:
    """Which of three things it was: pip ends with the same words for a name that does not exist, for a
    package that would have to be built, and for a registry that it could not reach."""
    missing = ", ".join(dict.fromkeys(_NO_WHEEL.findall(stderr or "")))
    if not missing:
        return None
    if "after connection broken by" in stderr:
        return (f"[{missing}: the package registry could not be reached from this server, so nothing was "
                "installed. The names may well be right.]")
    return (f"[{missing}: packages are installed here as ready-made wheels, and nothing is built from "
            "source. There is none of this name and version for this Python. Check the name, leave the "
            "version out, or do without it.]")


def _describe_code(code: str) -> Optional[str]:
    """A short slug for what a script does, read from the code itself.

    Several execute_code calls in one turn all produced ``executed_code.py``, so the
    download list showed the same name three or four times with no way to tell which run
    was which. Prefer the module docstring / first comment (what the author said it does),
    then the first function name; give up rather than invent something meaningless.
    """
    text = str(code or "")
    m = re.search(r'^\s*(?:"""|\'\'\')\s*(.+)', text) or re.search(r"^\s*#\s*(.+)", text, re.M)
    if not m:
        m = re.search(r"^\s*def\s+([A-Za-z_]\w*)", text, re.M)
    if not m:
        return None
    words = re.findall(r"[A-Za-z0-9]+", m.group(1).lower())[:5]
    slug = "_".join(words)[:48].strip("_")
    return slug or None


def _persist_source(code: str, *, label: Optional[str] = None,
                    filename: Optional[str] = None) -> List[Dict[str, Any]]:
    """Save the executed source as a downloadable output artifact.

    Named for what the script does (caller-supplied ``label``, else derived from the
    code) so repeated runs in one conversation are distinguishable.
    """
    from agent_runtime.file_store import create_output_file

    if not filename:
        stem = re.sub(r"[^A-Za-z0-9]+", "_", str(label or "")).strip("_").lower()[:48]
        stem = stem or _describe_code(code) or "executed_code"
        filename = f"{stem}.py"
    try:
        rec = create_output_file(filename, code or "")
        return [{
            "file_id": rec["file_id"],
            "filename": rec["filename"],
            "download_url": rec.get("download_url"),
            "size_bytes": rec.get("size_bytes"),
            "kind": "source",
        }]
    except Exception:
        return []


def _stage_inputs(work: Path,
                  input_files: Optional[List[Dict[str, str]]]
                  ) -> Tuple[List[str], List[Dict[str, str]], List[str]]:
    """Copy requested input files into *work* so the sandboxed code can read them.

    Each spec is ``{"source": <host_path>, "dest": <relative_name>}``.  ``dest`` must
    be a plain filename (no path separators / traversal) that stays inside *work* —
    *work* is the only writable mount, so files placed here appear at ``/work/<dest>``
    inside the container (the run's working directory).

    Returns ``(staged_dest_names, errors, shadowed)`` — ``shadowed`` being names where an
    upload landed on top of a file the conversation's workspace already had.
    """
    staged: List[str] = []
    errors: List[Dict[str, str]] = []
    shadowed: List[str] = []
    work_resolved = work.resolve()
    for spec in input_files or []:
        source = str((spec or {}).get("source") or "").strip()
        dest = str((spec or {}).get("dest") or "").strip()
        if not source or not dest:
            continue
        if "/" in dest or "\\" in dest or dest in {".", ".."}:
            errors.append({"dest": dest, "error": "invalid destination name"})
            continue
        target = (work / dest).resolve()
        if target.parent != work_resolved:
            errors.append({"dest": dest, "error": "destination escapes work dir"})
            continue
        src = Path(source).expanduser()
        if not src.is_file():
            errors.append({"source": source, "error": "source file not found"})
            continue
        try:
            # Uploads are staged AFTER the workspace is carried in, so an upload whose
            # filename matches a file the model wrote wins silently — it reads its own
            # edited file and gets the original upload. Staging still wins (the user's data
            # must be reachable under its own name), but the run is told.
            if target.exists():
                shadowed.append(dest)
            shutil.copyfile(src, target)
            staged.append(dest)
        except Exception as exc:  # pragma: no cover - defensive
            errors.append({"source": source, "dest": dest, "error": f"{type(exc).__name__}: {exc}"})
    return staged, errors, shadowed


def _rewritten_inputs(work: Path, input_files: Optional[List[Dict[str, str]]],
                      staged: List[str]) -> Dict[str, Path]:
    """The staged names the run WROTE: the file there now is not the input that was put there.

    Returns ``{name: source}``, the source being the input's own copy in the store.

    A staged name was left out of the outputs and out of the copy back to the workspace, so
    uploads were not re-persisted as outputs. That also dropped a run's output whenever it was
    written under an input's name: ``gdf.to_file('schools.geojson')`` over a staged
    schools.geojson succeeded, and the file existed nowhere afterwards. A name is an input only
    while it still holds the input's bytes. They are compared with the source, not by mtime:
    a bind mount can report whole seconds, so a same-size rewrite inside one second would pass
    as untouched. filecmp compares sizes first, so most rewrites cost a stat; and a run that
    re-saves identical bytes has not made a new file.
    """
    import filecmp

    sources = {str((s or {}).get("dest") or "").strip(): str((s or {}).get("source") or "").strip()
               for s in input_files or []}
    out: Dict[str, Path] = {}
    for name in staged:
        target = work / name
        if not target.is_file():
            continue  # deleted: nothing to keep
        source = Path(sources.get(name) or "")
        try:
            same = source.is_file() and filecmp.cmp(source, target, shallow=False)
        except OSError:
            same = False
        if not same:
            out[name] = source
    return out


def _work_root() -> Optional[str]:
    """Directory under which per-run work dirs are created (None = system temp).

    Set via ``AGENT_CODE_EXEC_WORK_ROOT`` for Docker-out-of-Docker so the work dir
    sits on a host-shared path the host daemon can bind-mount.
    """
    root = (os.getenv(WORK_ROOT_ENV) or "").strip()
    if not root:
        return None
    try:
        os.makedirs(root, exist_ok=True)
        return root
    except OSError:
        return None


def _session_workspace(session: Optional[str]) -> Optional[Path]:
    """The durable working directory for a conversation's code, or None.

    Each run gets a throwaway dir and an ``--rm`` container, so a follow-up run used to
    start from an empty directory: the file the previous step wrote was gone, and the only
    way to continue a piece of work was to re-upload it by file_id. The CONTAINER stays
    ephemeral (that is the sandbox), but the workspace persists per conversation, so
    "now add a heatmap of that GeoJSON" can build on what the last step produced.
    """
    key = str(session or "").strip()
    if not key:
        return None
    root = _work_root() or tempfile.gettempdir()
    # Slug PLUS a digest of the real key. The slug alone is many-to-one — it maps every
    # unsafe character to "_" and then truncates — so thread ids 'sess:42' and 'sess_42',
    # both raw client input, would land in one directory and share its files and its package
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", key)[:40]
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]
    try:
        path = Path(root) / f"agentws_{safe}_{digest}"
        _sweep_workspaces(Path(root))
        path.mkdir(parents=True, exist_ok=True)
        # Mark the workspace as used. A directory's mtime only moves when an entry is added
        # or removed, so a long conversation that keeps rewriting the same files would look
        # untouched to the sweep and be deleted underneath itself.
        os.utime(path, None)
        drop_links(path)
        return path
    except OSError:
        return None


def drop_links(folder: Path) -> None:
    """Remove the links under ``folder`` that lead out of it (stage 352).

    Sandboxed code writes these folders, and the host reads and writes them as itself: through such
    a link a file of the host's would be read into an answer, or written over. Below the package
    cache nothing is looked at: it is mounted, never read."""
    if not hasattr(os, "fwalk"):                         # Windows
        return
    root = os.path.realpath(folder)
    for at, dirs, files, fd in os.fwalk(root):
        for name in (*dirs, *files):
            path = os.path.join(at, name)
            if os.path.islink(path) and not os.path.realpath(path).startswith(root + os.sep):
                with contextlib.suppress(OSError):
                    os.unlink(name, dir_fd=fd)
        if at == root and DEPS_DIRNAME in dirs:
            dirs.remove(DEPS_DIRNAME)


def _open_in(folder: Path, rel: Path, flags: int) -> int:
    """``folder/rel``, opened from one folder to the next so that no link on the way is followed, not
    even one put there since the path was looked at: a live kernel writes in its folder at any time."""
    at = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in rel.parts[:-1]:
            if flags & os.O_CREAT:
                with contextlib.suppress(FileExistsError):
                    os.mkdir(part, dir_fd=at)
            at, above = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=at), at
            os.close(above)
        return os.open(rel.name, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o666, dir_fd=at)
    finally:
        os.close(at)


def _sweep_workspaces(root: Path, *, force: bool = False) -> None:
    """Drop conversation workspaces nobody has touched inside the TTL.

    Throttled because the caller is on the hot path: every execute_code and every workspace
    file tool resolves a workspace, and globbing the work root each time is pure waste on a
    deployment with a thousand conversations in it. A TTL measured in hours does not need a
    sweep measured in milliseconds.

    Failure here is never fatal: a full disk is a problem, but so is refusing to run code
    because a stale directory would not delete.
    """
    if WORKSPACE_TTL_HOURS <= 0:
        return
    import time

    global _last_sweep
    now = time.time()
    if not force and (now - _last_sweep) < SWEEP_INTERVAL_S:
        return
    _last_sweep = now
    cutoff = now - WORKSPACE_TTL_HOURS * 3600
    try:
        candidates = list(root.glob("agentws_*"))
    except OSError:
        return
    for path in candidates:
        try:
            if path.is_dir() and path.stat().st_mtime < cutoff:
                shutil.rmtree(path, ignore_errors=True)
        except OSError:
            continue


def _dir_size_mb(directory: Path) -> float:
    """Bytes under *directory*, in MB, counting as much as can be walked.

    rglob is a generator, so an OSError part-way through (an unreadable directory left by an
    OOM-killed install, ESTALE on a bind mount) used to abort the walk and report 0.0 — which
    reads as "well under the cap" and quietly disables it forever. os.walk skips what it
    cannot read and keeps going, so the total is a floor rather than a zero.
    """
    total = 0
    for base, _dirs, files in os.walk(str(directory), onerror=None):
        for name in files:
            try:
                total += os.stat(os.path.join(base, name)).st_size
            except OSError:
                continue
    return total / (1024 * 1024)


def workspace_deps_dir(session: Optional[str], *,
                       workspace: Optional[Path] = None) -> Optional[Path]:
    """The conversation's durable dependency cache, or None when it has no workspace.

    Packages installed by one run stay importable by the next. This is deliberately NOT part
    of the copy-in/copy-out that carries a workspace's files: a site-packages tree is tens of
    thousands of files, and copying it twice per run would cost more than the pip install it
    is meant to replace. It is bind-mounted into the container instead, so the bytes never
    move — which is also why `_copy_tree` can keep skipping ``.deps`` unchanged.
    """
    if workspace is None:
        workspace = _session_workspace(session)
    if workspace is None:
        return None
    cache = workspace / DEPS_DIRNAME
    try:
        cache.mkdir(parents=True, exist_ok=True)
    except OSError:
        return None
    return cache


def reset_deps_cache_if_oversized(cache: Path) -> bool:
    """Drop the cache when it outgrows its cap. Returns True when it was reset.

    Only worth checking before an install — the walk is not free, and that is the only moment
    the cache can grow.
    """
    if DEPS_CACHE_MAX_MB <= 0:
        return False
    if _dir_size_mb(cache) <= DEPS_CACHE_MAX_MB:
        return False
    # Rename aside, THEN delete. Another run of this conversation may have this directory
    # bind-mounted into a live container (the analysis peer and the code peer share the
    # ::codeexec session); rmtree in place pulls site-packages out from under a running
    # import, while a rename leaves that container holding the old directory unharmed.
    try:
        doomed = cache.with_name(f"{cache.name}.evict.{uuid.uuid4().hex[:8]}")
        cache.rename(doomed)
    except OSError:
        return False
    shutil.rmtree(doomed, ignore_errors=True)
    try:
        cache.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return True


def _evict_torn_cache(cache: Optional[Path], stderr: str = "") -> None:
    """Drop the cache after an install that did not finish.

    pip moves a package tree and its .dist-info into --target as separate steps, so a kill on
    the install timeout or an OOM leaves the cache half-written. Rebuilding a cache costs one
    install; carrying a torn one costs every later run in the conversation, silently. A pip that
    found no such package ended before it wrote anything, so what earlier runs installed stays.
    """
    if cache is None or not cache.is_dir() or _NO_WHEEL.search(stderr or ""):
        return
    try:
        doomed = cache.with_name(f"{cache.name}.torn.{uuid.uuid4().hex[:8]}")
        cache.rename(doomed)
    except OSError:
        return
    shutil.rmtree(doomed, ignore_errors=True)
    try:
        cache.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass


def _normalize_dist(name: str) -> str:
    """PEP 503 normalisation, so ``scikit_learn`` and ``scikit-learn`` compare equal."""
    return re.sub(r"[-_.]+", "-", str(name or "")).strip().lower()


def cached_dep_names(cache: Optional[Path]) -> frozenset:
    """Distribution names already installed in *cache*, from their ``.dist-info`` dirs."""
    if cache is None:
        return frozenset()
    names = set()
    try:
        for item in cache.iterdir():
            if not item.is_dir():
                continue
            for suffix in (".dist-info", ".egg-info"):
                if not item.name.endswith(suffix):
                    continue
                # RECORD is written at the END of an install, so its presence is the cheap
                # test that the package beside this metadata actually arrived. pip's --target
                # handling moves `numpy/` and `numpy-2.3.0.dist-info/` as SEPARATE entries,
                # across a bind-mount boundary (so a copy, not a rename) — an install killed
                # on the timeout or by the OOM killer leaves metadata with no package, and
                # trusting the name alone would suppress the reinstall forever.
                if not (item / "RECORD").is_file():
                    continue
                names.add(_normalize_dist(item.name[: -len(suffix)].rsplit("-", 1)[0]))
    except OSError:
        return frozenset()
    return frozenset(names)


def session_workspace_listing(session: Optional[str], *, limit: int = 25) -> List[Dict[str, Any]]:
    """What earlier runs in this conversation left behind: ``[{name, size_bytes}]``.

    A durable workspace is only useful if the model knows what is in it. Without this,
    a steer like "now do a heatmap of that" makes the peer rebuild the dataset it already
    has on disk — or claim it cannot, because nothing told it the file is there.
    """
    ws = _session_workspace(session)
    if ws is None:
        return []
    items: List[Dict[str, Any]] = []
    for p in sorted(ws.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(ws)
        if rel.parts and rel.parts[0] in {"__pycache__", DEPS_DIRNAME, PIPTMP_DIRNAME}:
            continue
        try:
            items.append({"name": str(rel), "size_bytes": p.stat().st_size})
        except OSError:
            continue
        if len(items) >= limit:
            break
    return items


# Directories inside a workspace that belong to the machinery, not to the conversation.
# Writing into .deps would let one run leave a shadowing module for the next one to import,
# which is the same durable-poisoning path the read-only cache mount closes.
RESERVED_DIRS = {DEPS_DIRNAME, PIPTMP_DIRNAME, "__pycache__"}


def resolve_workspace_file(session: Optional[str], path: str) -> Path:
    """A host path inside this conversation's workspace, or ValueError explaining why not.

    The peer edits files here between runs, so this is the boundary that keeps "patch line 40
    of main.py" from becoming "write anywhere the agent process can reach".
    """
    workspace = _session_workspace(session)
    if workspace is None:
        raise ValueError(
            "this conversation has no durable working directory, so there is no file to edit; "
            "pass the whole program to execute_code as `code` instead")
    raw = str(path or "").strip()
    if not raw:
        raise ValueError("no file named; pass a path relative to the working directory, e.g. 'main.py'")
    candidate = Path(raw)
    if candidate.is_absolute():
        raise ValueError(f"{raw!r} is an absolute path; use a path relative to the working directory")
    root = workspace.resolve()
    target = (root / candidate).resolve()
    if target != root and root not in target.parents:
        raise ValueError(f"{raw!r} points outside the working directory")
    rel = target.relative_to(root)
    # Compared case-INSENSITIVELY: Path.resolve() does not canonicalise case, so on a
    # case-insensitive filesystem (macOS, and a Windows bind mount) '.DEPS/numpy.py' resolves
    # with parts[0] == '.DEPS', slips an exact-match check, and lands in the cache anyway.
    if rel.parts and rel.parts[0].lower() in RESERVED_DIRS:
        raise ValueError(
            f"{rel.parts[0]!r} holds this conversation's installed packages and is not writable; "
            "put your code in a file at the top level, e.g. 'main.py'")
    return target


def _stat_map(directory: Path) -> Dict[str, Tuple[int, int]]:
    """(size, mtime_ns) per relative path — used to tell new/changed files from carried ones. Without
    the package cache: it is mounted, never carried, and can hold tens of thousands of files."""
    out: Dict[str, Tuple[int, int]] = {}
    for at, dirs, names in os.walk(directory):
        below = os.path.relpath(at, directory)
        if below == ".":
            dirs[:], names = [[n for n in found if n not in RESERVED_DIRS] for found in (dirs, names)]
        for name in names:
            with contextlib.suppress(OSError):
                st = os.stat(os.path.join(at, name))
                if stat.S_ISREG(st.st_mode):
                    out[name if below == "." else os.path.join(below, name)] = (st.st_size, st.st_mtime_ns)
    return out


def _copy_tree(src: Path, dst: Path, *, skip: Optional[Collection[str]] = None) -> Set[str]:
    """Copy the files of ``src`` into ``dst``, and name those that could not be copied. A link inside a
    folder stands for the file it names; one that leads out of it is no file of the folder's, on
    either side."""
    src, dst = src.resolve(), dst.resolve()
    failed: Set[str] = set()
    for rel in _stat_map(src):
        if skip and rel in skip:
            continue
        try:
            _copy_file(src, Path(os.path.realpath(src / rel)).relative_to(src),
                       dst, Path(os.path.realpath(dst / rel)).relative_to(dst))
        except (FileNotFoundError, ValueError):          # deleted since; a link out of the folder
            continue
        except OSError:
            failed.add(rel)
    return failed


def _copy_file(src: Path, source: Path, dst: Path, target: Path) -> None:
    if os.open not in os.supports_dir_fd:                # Windows
        (dst / target).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src / source, dst / target)
        return
    with os.fdopen(_open_in(src, source, os.O_RDONLY), "rb") as reading, \
            os.fdopen(_open_in(dst, target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC), "wb") as writing:
        shutil.copyfileobj(reading, writing, 1 << 20)
        writing.flush()
        was = os.fstat(reading.fileno())
        os.fchmod(writing.fileno(), was.st_mode & 0o7777)
        os.utime(writing.fileno(), ns=(was.st_atime_ns, was.st_mtime_ns))


def _host_user() -> Optional[str]:
    getuid = getattr(os, "getuid", None)
    getgid = getattr(os, "getgid", None)
    if callable(getuid) and callable(getgid):
        return f"{getuid()}:{getgid()}"
    return None


# ---------------------------------------------------------------------------
# Executors
# ---------------------------------------------------------------------------

class CodeExecutor:
    """Base: write code to a throwaway dir, run it, persist artifacts, clean up."""

    backend = "base"

    def _log_image_choice(self, names: frozenset) -> None:
        """Say once which sandbox image is in play, and what it costs.

        The pre-baked image shipped, was built, and was then inert in production for two days:
        the deployment still set the slim default, so every session re-installed the scientific
        stack into its own .deps tree (measured: 22 workspaces, 454 MB) while a 1.24 GB
        iguide-codeexec image sat unused on the same host. Nothing said so — the install phase
        succeeding looks identical to not needing one. This makes the choice legible.

        Takes the resolved probe result rather than reading ``_probe_cache``: called before the
        probe populates it, this warned that a correctly-baked image had no stack at all.
        """
        if self.image in _image_logged:
            return
        _image_logged.add(self.image)
        if names:
            _LOG.info("code sandbox image %s: %d packages pre-installed, no install phase "
                      "needed for them", self.image, len(names))
        else:
            _LOG.warning(
                "code sandbox image %s has no pre-installed scientific stack, so every session "
                "pays a pip install for pandas/geopandas/etc. Build the baked image and point "
                "AGENT_CODE_EXEC_IMAGE at it: docker build -t iguide-codeexec sandbox/",
                self.image)

    def preinstalled(self) -> frozenset:
        """pip names importable in this sandbox with no install phase.

        Empty by default: a backend that cannot verify what it ships must not be able to
        suppress an install, because the failure would surface as ModuleNotFoundError inside
        the user's code rather than as a sandbox problem.
        """
        override = _preinstalled_override()
        return override if override is not None else frozenset()

    def preinstalled_versions(self) -> Dict[str, str]:
        """{pip name: version} for what this sandbox ships. Empty means "not known"."""
        return {}

    def execute(self, code: str, *, language: str = "python", timeout: Optional[int] = None,
                env: Optional[Dict[str, str]] = None,
                dependencies: Optional[List[Any]] = None,
                input_files: Optional[List[Dict[str, str]]] = None,
                label: Optional[str] = None,
                session: Optional[str] = None,
                entrypoint: Optional[str] = None,
                watch: Optional["code_watch.RunWatch"] = None, bridged: bool = False,
                stores: Tuple[str, ...] = ("code", "files")) -> ExecResult:
        """``stores``: what of the run becomes a file of the user's, its program and what it wrote. A run
        that the host makes for itself, such as a guard's, stores nothing.

        ``bridged``: the code is the agent's own, so it may call the agent's capabilities where the
        tool bridge is on. Nobody else's code may: a package reaches what it declares (stage 254)."""
        if (language or "python").lower() != "python":
            return ExecResult(exit_code=None, error=f"unsupported language: {language}",
                              backend=self.backend, code=(code or ""))
        asked = int(timeout or DEFAULT_TIMEOUT)
        timeout = max(1, min(asked, MAX_TIMEOUT))
        clamp_note = (f"[time limit: {asked} s was asked for and the cap is {MAX_TIMEOUT} s, so "
                      f"this run had {timeout} s]" if asked > MAX_TIMEOUT else None)
        entrypoint = (str(entrypoint).strip() if entrypoint else "") or None
        if not (code or "").strip() and not entrypoint:
            return ExecResult(
                exit_code=None, backend=self.backend, code="",
                error=("nothing to run: pass `code` with the program to run, or `entrypoint` "
                       "naming a file already in the working directory"))
        if entrypoint and (code or "").strip():
            # Both would silently mean "run the file, ignore the code" — and the code would
            # still be saved as this run's source, so the transcript would show a program that
            # never ran next to output that came from a different one.
            return ExecResult(
                exit_code=None, backend=self.backend, code=(code or ""),
                error=("pass either `code` (run this program) or `entrypoint` (run a file "
                       "already in the working directory), not both. To run edited code, "
                       "write it with write_workspace_file first, then pass `entrypoint`."))

        workspace = _session_workspace(session)
        deps_cache = workspace_deps_dir(session, workspace=workspace)
        # Evict BEFORE deciding what to install, never after: the decision below drops every
        # package the cache already holds, so an eviction later in the run would delete
        # exactly the packages nothing is going to install any more.
        if deps_cache is not None:
            reset_deps_cache_if_oversized(deps_cache)

        # An entrypoint run has no inline source, so infer its imports from the file itself —
        # otherwise re-running a script would install nothing and die on ModuleNotFoundError.
        source_for_deps = code or ""
        if entrypoint:
            # Validated, and the failure is REPORTED rather than swallowed. This is the path
            # that actually runs: an unchecked `entrypoint` of '../x.py' or '/etc/x.py' is a
            # way out of the workspace, and inferring deps from a file we refused to resolve
            # would have run it anyway.
            try:
                resolved = resolve_workspace_file(session, entrypoint)
            except ValueError as exc:
                return ExecResult(exit_code=None, backend=self.backend, code="", error=str(exc))
            entrypoint = resolved.relative_to(workspace.resolve()).as_posix()
            try:
                source_for_deps = resolved.read_text(encoding="utf-8", errors="replace")
            except OSError:
                source_for_deps = ""

        deps, rejected = _sanitize_deps(dependencies)
        # Rules before the run (code_watch.precheck): instant, never blocking. They go back with
        # the result, to the concurrent review as leads, and to the stuck-line report.
        findings = code_watch.precheck(source_for_deps, brief=(watch.brief if watch else ""),
                                       earlier=(watch.earlier_code if watch else ()))
        info = _RunInfo(watch=watch, script=(entrypoint or "script.py"),
                        code_lines=len(source_for_deps.splitlines()))
        if watch is not None:
            watch.code, watch.timeout, watch.findings = source_for_deps, timeout, findings
        auto = _infer_deps(source_for_deps, deps)
        if auto:
            deps = [*deps, *auto]
        # Anything the image already ships is free; installing it again into /work/.deps would
        # shadow the baked copy with an identical one and charge the run for the privilege.
        have = self.preinstalled()
        deps, preinstalled = _drop_preinstalled(deps, have)
        auto = [a for a in auto if a not in preinstalled]
        # …and what an earlier run in this same conversation already installed.
        deps, cached = _drop_preinstalled(deps, cached_dep_names(deps_cache))
        auto = [a for a in auto if a not in cached]
        # …and what the user's own package cache holds (stage 295; Docker only).
        from agent_runtime import user_packages
        info.user_deps = user_packages.for_run(self)
        if info.user_deps is not None:
            deps, mine = _drop_preinstalled(deps, cached_dep_names(info.user_deps))
            auto = [a for a in auto if a not in mine]
        try:
            work = Path(tempfile.mkdtemp(prefix="agentexec_", dir=_work_root()))
        except OSError as exc:
            # A missing/unwritable work root (e.g. the AGENT_CODE_EXEC_WORK_ROOT bind mount not
            # present in this deployment) must surface as a TOOL error the agent can report —
            # never crash the whole turn/stream.
            return ExecResult(
                exit_code=None,
                error=(f"code-execution work dir unavailable: {exc}. "
                       f"Check {WORK_ROOT_ENV} and its bind mount in the deployment."),
                backend=self.backend, code=(code or ""),
            )
        try:
            # Continue this conversation's work: bring forward what earlier runs left.
            carried = {}
            if workspace:
                _copy_tree(workspace, work)
                carried = _stat_map(work)
            if entrypoint:
                # The file lives in the workspace and was just carried in; if it is not here,
                # say what IS, so the next call is a correction rather than another guess.
                target = work / entrypoint
                if not target.is_file():
                    present = sorted(
                        str(f.relative_to(work)) for f in work.rglob("*")
                        if f.is_file() and f.relative_to(work).parts[0] not in RESERVED_DIRS)
                    shutil.rmtree(work, ignore_errors=True)
                    return ExecResult(
                        exit_code=None, backend=self.backend, code="",
                        error=(f"no file {entrypoint!r} in the working directory. "
                               f"Files here: {present[:25] or 'none yet'}. "
                               "Write it first with write_workspace_file, or pass the program "
                               "inline as `code`."))
            else:
                # The invariant gate runs on the SAME interpreter, so it inspects the live frames
                # the code produced rather than its source text. Wrapped into the written
                # script but NOT into `code`, so the persisted source stays what the model wrote.
                # PROLOGUE first: it patches imported library units so the contract is enforced.
                script = code or ""
                if invariant_gate_enabled():
                    from agent_runtime.sandbox_verify import epilogue_source, prologue_source
                    prologue = prologue_source(contracts_for_code(code or ""))
                    # Stack frames report lines of the written file; the code starts after this.
                    info.line_offset = prologue.count("\n")
                    script = prologue + script + epilogue_source()
                (work / "script.py").write_text(script, encoding="utf-8")
            # Stage uploaded/input files into the work dir so the code can read them.
            staged, stage_errors, shadowed = _stage_inputs(work, input_files)
            try:
                os.chmod(work, 0o777)  # let a non-root container user write outputs
            except OSError:
                pass
            from agent_runtime.sandbox_verify import (CHECKS_FILENAME, DECLARED_FILENAME,
                                                      ENVIRONMENT_FILENAME)
            try:
                (work / CHECKS_FILENAME).unlink()
            except OSError:
                pass
            # The tool bridge, when on: a host thread answers the code's capability calls for
            # the length of this run (agent_runtime/tool_bridge.py). Passed only when present,
            # so an executor written against the older _run signature still works.
            bridge = None
            extra_run: Dict[str, Any] = {}
            from agent_runtime import tool_bridge
            if bridged and tool_bridge.enabled():
                broot = tool_bridge.bridge_root_for(work)
                bridge = tool_bridge.BridgeServer(
                    broot, container_root=(tool_bridge.CONTAINER_ROOT if self.backend == "docker"
                                           else str(broot)), session=session)
                bridge.start()
                extra_run["bridge_dir"] = broot
            # The supervision record, for a backend whose _run takes it (both real ones do; an
            # executor written against the older signature runs unwatched, as it always did).
            if "info" in inspect.signature(self._run).parameters:
                info.runtime, info.work = _prepare_runtime(work), work
                extra_run["info"] = info
            try:
                exit_code, stdout, stderr, timed_out, error = self._run(
                    work, timeout, deps, deps_cache=deps_cache, entrypoint=entrypoint, **extra_run)
            finally:
                if bridge is not None:
                    bridge.stop()
                    bridge.cleanup()
                if info.runtime is not None:
                    shutil.rmtree(info.runtime, ignore_errors=True)
                drop_links(work)                         # before the host reads what the run left
            # Performance hints go back only for a run that was slow; a fast run's result saying
            # "this construct is slow" invites rewriting code that was fine (code_watch).
            perf_hints, param_checks = code_watch.hints_for_result(
                findings, ran_s=info.ran_s, slow=bool(timed_out or info.interrupt))
            stuck = None
            if timed_out and info.frames:
                stuck = code_watch.stack_report(info.frames, source_for_deps, findings)
            notes: List[str] = []
            if clamp_note:
                notes.append(clamp_note)
            if timed_out and error == "execution timed out":
                error = f"execution timed out after {timeout} s"
                if stuck:
                    where = f"line {stuck['line']}: {stuck['source']}"
                    if stuck.get("inside"):
                        where += f" (inside {stuck['inside']})"
                    note = f"[timed out at {where}]"
                    if stuck.get("explained_by"):
                        hint = stuck["explained_by"]
                        note += f"\n[that is the {hint['rule'].replace('_', ' ')} the pre-run check flagged: " \
                                f"{hint['message']}. Fix: {hint['fix']}]"
                    notes.append(note)
            if info.interrupt is not None:
                if info.interrupt.kind == "review" and info.interrupt.review:
                    r = info.interrupt.review
                    error = (f"stopped after {info.ran_s} s by the code review: "
                             f"{r.get('problem', '')}")
                    notes.append(f"[code review, line {r.get('line')} ({r.get('category')}): "
                                 f"{r.get('problem', '')}\nFix: {r.get('fix', '')}\n"
                                 "Apply the fix and run again. Nothing this run computed is "
                                 "a result.]")
                else:
                    error = info.interrupt.message
            if notes:
                # FIRST, like the library note below: `_clip` keeps the head, and these are the
                # explanation of the run's outcome, not footnotes to it.
                stderr = ("\n".join(notes) + "\n" + str(stderr or "")).strip()
            # Output files the run produced, plus the executed source itself (downloadable).
            # Staged input files are excluded so uploads aren't re-persisted as outputs — but only
            # while they still hold the input: a run that wrote under an input's name made a file.
            rewritten = _rewritten_inputs(work, input_files, staged)
            inputs_kept = [name for name in staged if name not in rewritten]
            unchanged = {rel for rel, sig in _stat_map(work).items()
                         if carried.get(rel) == sig}  # carried in and untouched -> not an output
            source_artifacts = (_persist_source(code, label=label)
                                if "code" in stores and (code or "").strip() else [])
            # The gate's own record (environment.json, declared_outputs.json) is provenance, not a
            # result. It stays in the workspace and the run record, beside checks.json, but is not
            # offered as a download: the map UI listed both again after every run.
            no_room: List[str] = []
            kept = info.interrupt is None or info.interrupt.kind != "too_much"
            artifacts = [*source_artifacts, *([] if "files" not in stores else
                         _persist_artifacts(work, {"script.py", CHECKS_FILENAME, ENVIRONMENT_FILENAME,
                                                    DECLARED_FILENAME, *inputs_kept, *unchanged}, no_room))
                         ][:None if kept else len(source_artifacts)]
            if no_room:
                names = ", ".join(line.split(": ", 1)[0] for line in no_room)
                stderr = (f"[these files of the run have no download link and are in the working directory "
                          f"only: {names}. {no_room[0].split(': ', 1)[1]}]\n{stderr or ''}").strip()
            verification = _note_printed_outputs(_read_checks(work, stdout, code=code), stdout, work)
            # The reproducible record: run.py + manifest.json (image DIGEST, in-sandbox
            # environment, input hashes, library slice_shas) + inputs.jsonl. Written into the
            # run dir before it is carried back, so it lands in the durable workspace beside the
            # files it describes; guarded inside emit() so provenance can never fail an analysis.
            # This call existed (M2.8) and the 2026-08-27 merge dropped it without a test noticing.
            if artifacts_enabled():
                from agent_runtime import artifacts as _artifacts
                _artifacts.emit(code=(code or ""), work=work,
                                image=getattr(self, "image", ""), backend=self.backend,
                                dependencies=deps, staged=sorted(staged),
                                # A rewritten input is hashed from its source: the record says
                                # which bytes the run READ, not what it left behind.
                                input_sources=rewritten,
                                verification=verification)
            if workspace and kept:
                _copy_tree(work, workspace, skip={"script.py", CHECKS_FILENAME, *inputs_kept})
            if rejected:
                stderr = (str(stderr or "") + f"\n[ignored unsafe dependencies: {rejected}]").strip()
            if error == INSTALL_FAILED:
                deps = []                        # whatever was asked for, nothing was installed
            elif auto:
                stderr = (str(stderr or "")
                          + f"\n[installed imports you did not declare: {auto}]").strip()
            size_note = _size_report(artifacts)
            if size_note:
                stderr = (str(stderr or "") + "\n" + size_note).strip()
            if stage_errors:
                stderr = (str(stderr or "") + f"\n[input file staging errors: {stage_errors}]").strip()
            if shadowed:
                stderr = (str(stderr or "") + f"\n[an attached upload was used for {shadowed} "
                          "rather than the file of that name in the working directory; write "
                          "your version under a different name to read it back]").strip()
            # FIRST rather than appended like the notes above: `_clip` keeps the head, and these
            # notes are the explanation of the failure, not a footnote to it.
            offline, installing = False, None
            if self.backend == "docker":
                if error == INSTALL_FAILED:
                    installing = _diagnose_install(stderr)
                else:
                    offline = found_no_network(f"{stdout}\n{stderr}")
            causes = [n for n in (_diagnose_library_import(stderr, self.backend), installing,
                                  f"[{NO_NETWORK}]" if offline else None) if n]
            if causes:
                stderr = ("\n".join(causes) + "\n" + str(stderr or "")).strip()
            # Signal-killed runs carry no stderr; surface a cause so the agent can react.
            error = error or _diagnose_abnormal_exit(exit_code, stderr, error)
            return ExecResult(exit_code, _clip(stdout), _clip(stderr), timed_out, error,
                              artifacts, self.backend, code=(code or ""), installed=deps,
                              verification=verification,
                              bridge_calls=(bridge.calls if bridge is not None else []),
                              interrupted=(info.interrupt.kind if info.interrupt else None),
                              stuck_at=stuck,
                              review=(watch.review_record if watch is not None else None),
                              rule_findings=perf_hints, parameter_checks=param_checks,
                              ran_seconds=info.ran_s,
                              time_limit_s=timeout, no_network=offline)
        finally:
            shutil.rmtree(work, ignore_errors=True)

    def _run(self, work: Path, timeout: int,
             dependencies: Optional[List[str]] = None,
             deps_cache: Optional[Path] = None,
             entrypoint: Optional[str] = None,
             bridge_dir: Optional[Path] = None,
             info: Optional[_RunInfo] = None) -> Tuple[Optional[int], str, str, bool, Optional[str]]:
        raise NotImplementedError


class DockerCodeExecutor(CodeExecutor):
    """Container-per-run sandbox (the production backend)."""

    backend = "docker"

    def __init__(self, *, image: str = DEFAULT_IMAGE, memory: str = DEFAULT_MEMORY,
                 cpus: str = DEFAULT_CPUS, pids: str = DEFAULT_PIDS,
                 install_memory: str = DEFAULT_INSTALL_MEMORY) -> None:
        self.image = image
        self.memory = memory
        self.cpus = cpus
        self.pids = pids
        self.install_memory = install_memory

    def preinstalled(self) -> frozenset:
        """Probe the image once per process (results cached per image tag)."""
        override = _preinstalled_override()
        if override is not None:
            return override
        with _probe_lock:
            cached = _probe_cache.get(self.image)
        if cached is not None:
            self._log_image_choice(frozenset(cached))
            return frozenset(cached)
        found = self._probe_versions()
        if found is None:
            # A FAILED probe is deliberately not cached. Caching it would serve the empty set
            # for the life of the process, so one slow first pull (the image not yet local on
            # a Docker-out-of-Docker host) would permanently disable the optimisation with
            # nothing in the logs saying why. An image that genuinely has nothing caches fine
            # — that is an empty frozenset, not None.
            return frozenset()
        with _probe_lock:
            _probe_cache[self.image] = found
        self._log_image_choice(frozenset(found))
        return frozenset(found)

    def preinstalled_versions(self) -> Dict[str, str]:
        """{pip name: version} for what the image ships, or {} when that is unknown."""
        if _preinstalled_override() is not None:
            return {}                      # an explicit list carries no versions to pin to
        self.preinstalled()                # populates the cache
        with _probe_lock:
            return dict(_probe_cache.get(self.image) or {})

    def _probe_versions(self) -> Optional[Dict[str, str]]:
        """Which auto-installable modules the image can already import, or None if unknown.

        Runs under the same no-network/read-only posture and the same resource limits as a
        real run, so the probe can neither widen the sandbox nor become the unbounded
        container that starves it. Returns None — distinct from "the image has nothing" — on
        every failure path, so the caller can decline to cache a failure.
        """
        name = f"agentexec_probe_{uuid.uuid4().hex[:12]}"
        argv = [
            "docker", "run", "--rm", "--init", "--name", name,
            "--network", "none", "--read-only", "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges",
            "--memory", self.memory, "--cpus", self.cpus, "--pids-limit", self.pids,
            "--tmpfs", "/tmp:rw,size=64m", "--env", "HOME=/tmp",
            self.image, "python", "-c", _PROBE_SCRIPT, json.dumps(_IMPORT_TO_PIP),
        ]
        try:
            proc = fork_safe.run(argv, capture_output=True, text=True, timeout=PROBE_TIMEOUT)
        except subprocess.TimeoutExpired:
            # --name exists for exactly this: without the kill the container keeps running
            # after we stop waiting for it. The kill is best-effort — a probe that cannot
            # clean up still has to return "unknown" rather than raise into the caller's run.
            try:
                fork_safe.run(["docker", "kill", name], capture_output=True, timeout=30)
            except Exception:
                pass
            return None
        except (FileNotFoundError, OSError):
            return None
        if proc.returncode != 0:
            return None
        lines = [ln for ln in (proc.stdout or "").splitlines() if ln.strip()]
        if not lines:
            return None
        try:
            found = json.loads(lines[-1])
        except ValueError:
            return None
        if not isinstance(found, dict):
            return None
        return {str(k).lower(): str(v or "") for k, v in found.items()}

    def build_argv(self, work: Path, name: str,
                   deps_cache: Optional[Path] = None,
                   entrypoint: Optional[str] = None,
                   bridge_dir: Optional[Path] = None,
                   runtime: bool = False,
                   turn: Optional[str] = None,
                   egress_profile: Optional[Dict[str, Any]] = None,
                   user_deps: Optional[Path] = None) -> List[str]:
        """Execution phase: NO network, read-only rootfs, deps importable via PYTHONPATH."""
        egress = egress_args(name, turn, egress_profile, phase="run")
        argv = [
            "docker", "run", "--rm", "--init", "--name", name,
            # No network during execution, unless the egress proxy is on (egress_args: an
            # internal network whose only exit is the proxy) or the local-only measurement flag
            # says otherwise (exec_network).
            *(egress or ["--network", exec_network() or "none"]),
            "--read-only",                  # read-only root fs
            "--cap-drop", "ALL",            # drop all capabilities
            "--security-opt", "no-new-privileges",
            "--memory", self.memory,
            *processor_args(self.cpus),
            "--pids-limit", self.pids,
            "--workdir", "/work",
            "--tmpfs", "/tmp:rw,size=64m,exec",
            "--env", "HOME=/tmp",
            "-v", f"{work}:/work:rw",       # only writable mount
        ]
        # The library mount is part of the extraction bundle: no mount while it is off.
        lib = method_library_dir() if extraction_enabled() else None
        pythonpath = f"/work/{DEPS_DIRNAME}"
        if lib:
            argv += ["-v", f"{lib}:{METHOD_LIBRARY_MOUNT}:ro"]
            pythonpath = f"{METHOD_LIBRARY_MOUNT}:{pythonpath}"
        if bridge_dir is not None:
            # Requests go out through `in`; answers, data and the client module come back
            # through `out`, which the container cannot write (agent_runtime/tool_bridge.py).
            from agent_runtime.tool_bridge import CONTAINER_ROOT
            argv += ["-v", f"{bridge_dir}/in:{CONTAINER_ROOT}/in:rw",
                     "-v", f"{bridge_dir}/out:{CONTAINER_ROOT}/out:ro",
                     "--env", f"IGUIDE_BRIDGE={CONTAINER_ROOT}"]
            pythonpath = f"{pythonpath}:{CONTAINER_ROOT}/out"
        if runtime:
            # First on the path so its sitecustomize is the one imported (code_watch).
            rt = f"/work/{code_watch.RUNTIME_DIRNAME}"
            pythonpath = f"{rt}:{pythonpath}"
            argv += ["--env", f"IGUIDE_STACK_FILE={rt}/{code_watch.STACK_FILENAME}"]
        argv += _user_deps_args(user_deps, pythonpath)
        if deps_cache is not None:
            # READ-ONLY on purpose. The cache outlives the run, so code that could write to it
            # could leave a poisoned `numpy.py` for the NEXT turn of the conversation to
            # import. Mounting it ro keeps a per-run sandbox escape from becoming a durable one.
            argv += ["-v", f"{deps_cache}:/work/{DEPS_DIRNAME}:ro"]
        user = _host_user()
        if user:
            argv += ["--user", user]
        argv += [self.image, "python", f"/work/{entrypoint or 'script.py'}"]
        return argv

    def build_kernel_argv(self, workspace: Path, name: str, source: str, cwd: str = "",
                          deps_cache: Optional[Path] = None, turn: Optional[str] = None,
                          egress_profile: Optional[Dict[str, Any]] = None,
                          user_deps: Optional[Path] = None) -> List[str]:
        """A live notebook kernel (stage 210): the run posture, held open with ``-i``.

        The same limits, read-only root, dropped capabilities and network as a run. The difference
        is that the kernel outlives a call: ``workspace`` is its own copy of the conversation's
        folder for as long as it lives (``live_kernels.KernelFolder``), and the container's stdin
        and stdout carry the kernel protocol (``agent_runtime/kernel_bridge.py``, passed as
        ``source``). The dependency cache stays read-only, as in a run."""
        egress = egress_args(name, turn, egress_profile, phase="run")
        argv = [
            "docker", "run", "-i", "--rm", "--init", "--name", name,
            *(egress or ["--network", exec_network() or "none"]),
            "--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--memory", self.memory, *processor_args(self.cpus), "--pids-limit", self.pids,
            "--workdir", "/work",
            "--tmpfs", "/tmp:rw,size=256m,exec",
            "--env", "HOME=/tmp",
            "--env", "JUPYTER_RUNTIME_DIR=/tmp/jupyter-runtime",
            "--env", "IPYTHONDIR=/tmp/ipython",
            # The image sets MPLBACKEND=Agg for runs, which would override the kernel's inline
            # backend: plt.show() drew nothing in the live kernel (seen in the browser, 210.2).
            "--env", "MPLBACKEND=module://matplotlib_inline.backend_inline",
            "-v", f"{workspace}:/work:rw",
        ]
        pythonpath = f"/work/{DEPS_DIRNAME}"
        lib = method_library_dir() if extraction_enabled() else None
        if lib:
            argv += ["-v", f"{lib}:{METHOD_LIBRARY_MOUNT}:ro"]
            pythonpath = f"{METHOD_LIBRARY_MOUNT}:{pythonpath}"
        argv += _user_deps_args(user_deps, pythonpath)
        if deps_cache is not None:
            argv += ["-v", f"{deps_cache}:/work/{DEPS_DIRNAME}:ro"]
        user = _host_user()
        if user:
            argv += ["--user", user]
        where = "/work/" + cwd.strip("/") if cwd.strip("/") else "/work"
        argv += [self.image, "python", "-c", source, where]
        return argv

    def build_install_argv(self, work: Path, deps: List[str], name: str,
                           deps_cache: Optional[Path] = None,
                           constraints: Optional[str] = None,
                           turn: Optional[str] = None,
                           egress_profile: Optional[Dict[str, Any]] = None) -> List[str]:
        """Install phase: network ON, pip install into the shared work dir (/work/.deps).

        With the egress proxy on, "network" is the internal network and the proxy, whose every
        level allows the package registries; with it off, the default bridge, as before.

        Nothing but pip runs in it (``WHEELS_ONLY``), and it sees no file of the conversation's:
        only the two folders it writes are mounted (``_prepare_install`` makes them)."""
        argv = [
            "docker", "run", "--rm", "--init", "--name", name,
            *egress_args(name, turn, egress_profile, phase="install"),
            "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges",
            "--memory", self.install_memory,   # larger budget than exec (avoids OOM)
            "--cpus", self.cpus,
            "--pids-limit", self.pids,
            "--workdir", "/work",
            "--tmpfs", "/tmp:rw,size=128m,exec",
            "--env", "HOME=/tmp",
            # pip scratch on the host-backed work dir (real disk), not the tmpfs.
            "--env", f"TMPDIR=/work/{PIPTMP_DIRNAME}",
            "-v", f"{work / PIPTMP_DIRNAME}:/work/{PIPTMP_DIRNAME}:rw",
            "-v", f"{deps_cache or work / DEPS_DIRNAME}:/work/{DEPS_DIRNAME}:rw",
        ]
        user = _host_user()
        if user:
            argv += ["--user", user]
        # --upgrade matters once the target can be pre-populated: pip leaves an existing copy
        # in a --target directory alone and only warns, so without it a cached package would
        # silently pin whatever version got there first and a pinned spec would never apply.
        argv += [self.image, "pip", "install", "--no-cache-dir", "--upgrade", WHEELS_ONLY,
                 "--target", f"/work/{DEPS_DIRNAME}"]
        if constraints:
            # Lives under .piptmp because that directory is already excluded from artifacts
            # and from the workspace copy-out — a constraints file is machinery, not output.
            argv += ["--constraint", f"/work/{PIPTMP_DIRNAME}/{constraints}"]
        argv += [*deps]
        return argv

    def _prepare_install(self, work: Path, deps_cache: Optional[Path]) -> Optional[str]:
        """Make the folders the install container writes, so that they are this user's and not
        root's, and put the image's own versions there as pip's constraints. The constraints
        file's name, or None without one."""
        piptmp = work / PIPTMP_DIRNAME
        for folder in (piptmp, deps_cache or work / DEPS_DIRNAME):
            folder.mkdir(parents=True, exist_ok=True)
        text = _constraints_text(self.preinstalled_versions())
        if not text:
            return None
        try:
            (piptmp / "image-constraints.txt").write_text(text, encoding="utf-8")
        except OSError:
            return None
        return "image-constraints.txt"

    def _run(self, work: Path, timeout: int, dependencies: Optional[List[str]] = None,
             deps_cache: Optional[Path] = None, entrypoint: Optional[str] = None,
             bridge_dir: Optional[Path] = None, info: Optional[_RunInfo] = None):
        info = info or _RunInfo()
        turn = _current_turn_id() if egress_level() != "off" else None
        rc, out, err, timed_out, error = self._run_phases(
            work, timeout, dependencies, deps_cache, entrypoint, bridge_dir, info, turn)
        note = self._egress_note(info)
        if note:
            err = (str(err or "") + "\n" + note).strip()
        return rc, out, err, timed_out, error

    def _egress_note(self, info: _RunInfo) -> str:
        return egress_note(*info.egress_runs)

    def _run_phases(self, work: Path, timeout: int, dependencies: Optional[List[str]],
                    deps_cache: Optional[Path], entrypoint: Optional[str],
                    bridge_dir: Optional[Path], info: _RunInfo, turn: Optional[str]):
        info.egress_runs = []
        # Phase 1 (deps): a separate container WITH network installs into /work/.deps.
        # Nothing to install is the common case once the image is baked and the cache is warm,
        # and then this phase — a whole container start — is skipped entirely.
        if dependencies:
            constraints_name = self._prepare_install(work, deps_cache)
            iname = f"agentexec_pip_{uuid.uuid4().hex[:12]}"
            info.egress_runs.append(iname)
            try:
                inst = fork_safe.run(
                    self.build_install_argv(work, dependencies, iname, deps_cache, constraints_name,
                                            **({"turn": turn} if turn else {})),
                    capture_output=True, text=True, timeout=DEFAULT_INSTALL_TIMEOUT + 5)
            except subprocess.TimeoutExpired as exc:
                fork_safe.run(["docker", "kill", iname], capture_output=True)
                _evict_torn_cache(deps_cache)
                return None, *_timed_out_output(exc), True, "dependency install timed out"
            except FileNotFoundError:
                return None, "", "", False, "docker executable not found"
            if inst.returncode != 0:
                _evict_torn_cache(deps_cache, inst.stderr)
                return None, inst.stdout, _clip(inst.stderr), False, INSTALL_FAILED
        # Phase 2 (exec): NO network.
        name = f"agentexec_{uuid.uuid4().hex[:12]}"
        info.egress_runs.append(name)
        argv = self.build_argv(work, name, deps_cache, entrypoint,
                               **({"bridge_dir": bridge_dir} if bridge_dir else {}),
                               **({"runtime": True} if info.runtime is not None else {}),
                               **({"turn": turn} if turn else {}),
                               **({"user_deps": info.user_deps} if info.user_deps else {}))
        try:
            # The container is named so it can be reached: SIGUSR1 asks it for its stack
            # (tini, from --init, forwards it to python), and kill ends it. Killing the docker
            # CLI alone would leave the container running.
            rc, out, err, timed_out = _supervise(
                argv, timeout=timeout, info=info, grace=5.0,
                kill=lambda _p: fork_safe.run(["docker", "kill", name], capture_output=True,
                                              timeout=30),
                signal_stack=lambda _p: fork_safe.run(
                    ["docker", "kill", "--signal", "USR1", name], capture_output=True, timeout=10))
            if timed_out:
                return None, out, err, True, "execution timed out"
            return rc, out, err, False, None
        except FileNotFoundError:
            return None, "", "", False, "docker executable not found"
        except Exception as exc:  # pragma: no cover - defensive
            return None, "", "", False, f"{type(exc).__name__}: {exc}"


SERVICE_ENV = "AGENT_CODE_EXEC_SERVICE_URL"
SERVICE_TOKEN_ENV = "AGENT_CODE_EXEC_SERVICE_TOKEN"


class _ServiceClient:
    """HTTP to the code execution service (gateway/code_exec)."""

    def __init__(self, url: str) -> None:
        self.url = url.rstrip("/")

    def _headers(self) -> Dict[str, str]:
        token = (os.getenv(SERVICE_TOKEN_ENV) or "").strip()
        return {"X-Iguide-Exec-Token": token} if token else {}

    def call(self, method: str, path: str, *, json_body: Optional[Dict[str, Any]] = None,
             params: Optional[Dict[str, Any]] = None, timeout: float = 30) -> Dict[str, Any]:
        import requests

        r = requests.request(method, f"{self.url}{path}", json=json_body, params=params,
                             headers=self._headers(), timeout=timeout)
        try:
            data = r.json()
        except ValueError:
            data = {}
        if r.status_code >= 400:
            raise RuntimeError(f"code execution service: {data.get('error') or r.status_code}")
        return data


class _RemoteRun:
    """A run on the service that behaves like the Popen ``_supervise`` expects: ``wait`` polls the
    service and appends the run's new output to the same files a local run writes, so the live
    tail, the stack sample and the final read all work unchanged."""

    START = "/v1/runs"

    def __init__(self, client: _ServiceClient, spec: Dict[str, Any], *, stdout: Any,
                 stderr: Any, **_ignored: Any) -> None:
        self._c, self._out, self._err = client, stdout, stderr
        self.id = client.call("POST", self.START, json_body=spec)["id"]
        self.returncode: Optional[int] = None
        self._oo = self._eo = 0

    def _poll(self) -> None:
        d = self._c.call("GET", f"/v1/runs/{self.id}", params={"out": self._oo, "err": self._eo})
        for key, fh in (("out", self._out), ("err", self._err)):
            text = d.get(key) or ""
            if text:
                fh.write(text.encode("utf-8"))
                fh.flush()
        self._oo += int(d.get("out_bytes") or 0)
        self._eo += int(d.get("err_bytes") or 0)
        if d.get("done"):
            self.returncode = d.get("returncode")
            if self.returncode is None:
                self.returncode = -1

    def poll(self) -> Optional[int]:
        if self.returncode is None:
            self._poll()
        return self.returncode

    def wait(self, timeout: Optional[float] = None) -> int:
        end = None if timeout is None else time.monotonic() + timeout
        while True:
            if self.poll() is not None:
                return self.returncode  # type: ignore[return-value]
            if end is not None and time.monotonic() >= end:
                raise subprocess.TimeoutExpired(f"remote run {self.id}", timeout)
            time.sleep(0.05 if end is None else max(0.0, min(0.2, end - time.monotonic())))

    def signal(self, sig: str) -> None:
        self._c.call("POST", f"/v1/runs/{self.id}/signal", json_body={"signal": sig})

    def kill(self) -> None:
        self.signal("KILL")


class ServiceCodeExecutor(DockerCodeExecutor):
    """The Docker sandbox, with its containers started by the code execution service (gateway G2)
    rather than by this process, which then needs no Docker socket. Selected by
    ``AGENT_CODE_EXEC_SERVICE_URL``.

    Only the two phases that need Docker move: everything ``execute`` does around them (the
    workspace, staging, the tool bridge, artifacts, the run record) stays here, so ``execute``'s
    arguments and result are unchanged. The work root must be the same path for both."""

    backend = "docker"

    def __init__(self, url: Optional[str] = None, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._client = _ServiceClient(url or os.getenv(SERVICE_ENV) or "")

    def _probe_versions(self) -> Optional[Dict[str, str]]:
        try:
            found = self._client.call("POST", "/v1/probe", timeout=PROBE_TIMEOUT + 10)
        except Exception:  # noqa: BLE001 - "unknown", like a failed local probe
            return None
        versions = found.get("versions")
        return {str(k).lower(): str(v or "") for k, v in versions.items()} \
            if isinstance(versions, dict) else None

    def _egress_note(self, info: _RunInfo) -> str:
        if egress_level() == "off" or not info.egress_runs:
            return ""
        try:
            return self._client.call("GET", "/v1/egress",
                                     params={"names": ",".join(info.egress_runs)},
                                     timeout=15).get("note") or ""
        except Exception:  # noqa: BLE001
            return ""

    def _run_phases(self, work: Path, timeout: int, dependencies: Optional[List[str]],
                    deps_cache: Optional[Path], entrypoint: Optional[str],
                    bridge_dir: Optional[Path], info: _RunInfo, turn: Optional[str]):
        info.egress_runs = []
        turn = _current_turn_id()
        common = {"work": str(work), "deps_cache": str(deps_cache) if deps_cache else None,
                  "turn": turn, "egress_profile": user_egress_profile(),
                  **({"plugin_run": True} if _PLUGIN_RUN.get() is not None else {})}
        if dependencies:
            constraints_name = self._prepare_install(work, deps_cache)
            try:
                inst = self._client.call("POST", "/v1/install",
                                         json_body={**common, "deps": list(dependencies),
                                                    "constraints": constraints_name},
                                         timeout=DEFAULT_INSTALL_TIMEOUT + 60)
            except Exception as exc:  # noqa: BLE001 - a tool error the agent can report
                return None, "", "", False, f"code execution service unavailable: {exc}"
            info.egress_runs.append(inst.get("name") or "")
            if inst.get("timed_out"):
                _evict_torn_cache(deps_cache)
                return (None, inst.get("stdout") or "", inst.get("stderr") or "", True,
                        "dependency install timed out")
            if inst.get("returncode") != 0:
                _evict_torn_cache(deps_cache, inst.get("stderr") or "")
                return None, inst.get("stdout") or "", _clip(inst.get("stderr")), False, INSTALL_FAILED
        spec = {**common, "entrypoint": entrypoint,
                "bridge_dir": str(bridge_dir) if bridge_dir else None,
                "runtime": info.runtime is not None}
        runs: List[_RemoteRun] = []

        def popen(argv: Any, **kwargs: Any) -> _RemoteRun:
            run = _RemoteRun(self._client, argv, **kwargs)
            runs.append(run)
            info.egress_runs.append(run.id)
            return run

        try:
            rc, out, err, timed_out = _supervise(
                spec, timeout=timeout, info=info, grace=5.0, popen=popen,
                kill=lambda p: p.kill(), signal_stack=lambda p: p.signal("USR1"))
        except Exception as exc:  # noqa: BLE001
            return None, "", "", False, f"code execution service unavailable: {exc}"
        finally:
            for run in runs:
                try:
                    self._client.call("DELETE", f"/v1/runs/{run.id}")
                except Exception:  # noqa: BLE001
                    pass
        if timed_out:
            return None, out, err, True, "execution timed out"
        return rc, out, err, False, None


class LocalSubprocessExecutor(CodeExecutor):
    """DEV ONLY — runs on the host, NOT a sandbox. Opt-in via AGENT_CODE_EXEC_BACKEND=local."""

    backend = "local-unsafe"

    def preinstalled(self) -> frozenset:
        """The host interpreter's own packages — no container to probe, so ask it directly."""
        override = _preinstalled_override()
        if override is not None:
            return override
        return frozenset(self.preinstalled_versions())

    def preinstalled_versions(self) -> Dict[str, str]:
        override = _preinstalled_override()
        if override is not None:
            return {}
        import importlib
        from importlib.metadata import version as _dist_version

        found: Dict[str, str] = {}
        for mod, pip in _IMPORT_TO_PIP.items():
            try:
                importlib.import_module(mod)     # a real import, for the reason above
            except Exception:
                continue
            try:
                found[pip.lower()] = _dist_version(pip)
            except Exception:
                found[pip.lower()] = ""
        return found

    def _run(self, work: Path, timeout: int, dependencies: Optional[List[str]] = None,
             deps_cache: Optional[Path] = None, entrypoint: Optional[str] = None,
             bridge_dir: Optional[Path] = None, info: Optional[_RunInfo] = None):
        info = info or _RunInfo()
        # No container to mount into, so the durable cache IS the target directory.
        deps_dir = deps_cache if deps_cache is not None else (work / DEPS_DIRNAME)
        if dependencies:
            try:
                inst = fork_safe.run(
                    [sys.executable or "python", "-m", "pip", "install", "--no-cache-dir",
                     "--upgrade", "--target", str(deps_dir), *dependencies],
                    capture_output=True, text=True, timeout=DEFAULT_INSTALL_TIMEOUT,
                )
            except subprocess.TimeoutExpired as exc:
                return None, *_timed_out_output(exc), True, "dependency install timed out"
            if inst.returncode != 0:
                return None, inst.stdout, _clip(inst.stderr), False, INSTALL_FAILED
        env = {"PATH": os.environ.get("PATH", ""), "HOME": str(work)}
        # Also when this run installed nothing: an earlier run in the conversation may have.
        paths = []
        lib = method_library_dir() if extraction_enabled() else None
        if lib:
            paths.append(str(lib))
        if dependencies or deps_cache is not None:
            paths.append(str(deps_dir))
        if bridge_dir is not None:
            env["IGUIDE_BRIDGE"] = str(bridge_dir)
            paths.append(str(Path(bridge_dir) / "out"))
        if info.runtime is not None:
            paths.insert(0, str(info.runtime))
            env["IGUIDE_STACK_FILE"] = str(info.runtime / code_watch.STACK_FILENAME)
        if paths:
            env["PYTHONPATH"] = os.pathsep.join(paths)
        try:
            rc, out, err, timed_out = _supervise(
                [sys.executable or "python", entrypoint or "script.py"],
                timeout=timeout, info=info, cwd=work, env=env,
                kill=lambda p: p.kill(),
                signal_stack=lambda p: p.send_signal(signal.SIGUSR1))
            if timed_out:
                return None, out, err, True, "execution timed out"
            return rc, out, err, False, None
        except Exception as exc:  # pragma: no cover - defensive
            return None, "", "", False, f"{type(exc).__name__}: {exc}"


class DisabledExecutor(CodeExecutor):
    """Returned when the requested backend is unavailable; never runs code."""

    backend = "disabled"

    def __init__(self, reason: str) -> None:
        self._reason = reason

    def _run(self, work: Path, timeout: int, dependencies: Optional[List[str]] = None,
             deps_cache: Optional[Path] = None, entrypoint: Optional[str] = None,
             bridge_dir: Optional[Path] = None):
        return None, "", "", False, self._reason


def _docker_available() -> bool:
    return shutil.which("docker") is not None


def get_code_executor() -> CodeExecutor:
    """Pick an executor from env.

    ``AGENT_CODE_EXEC_BACKEND``: ``docker`` (default) | ``local`` (UNSAFE, dev).
    Docker is *not* silently downgraded to local — if docker is unavailable a
    DisabledExecutor is returned so untrusted code is never run unsandboxed.
    """
    backend = (os.getenv("AGENT_CODE_EXEC_BACKEND") or "docker").strip().lower()
    if backend == "docker" and (os.getenv(SERVICE_ENV) or "").strip():
        # Gateway G2: containers are started by the code execution service, and this process
        # needs no Docker socket or CLI.
        return ServiceCodeExecutor()
    if backend == "local":
        return LocalSubprocessExecutor()
    if backend == "docker":
        if _docker_available():
            return DockerCodeExecutor()
        return DisabledExecutor(
            "docker backend unavailable (docker not found). Set AGENT_CODE_EXEC_BACKEND=local "
            "to run on the host for development (UNSAFE — not a sandbox)."
        )
    return DisabledExecutor(f"unknown AGENT_CODE_EXEC_BACKEND: {backend}")


__all__ = [
    "ExecResult",
    "CodeExecutor",
    "DockerCodeExecutor",
    "ServiceCodeExecutor",
    "LocalSubprocessExecutor",
    "DisabledExecutor",
    "get_code_executor",
    "is_code_exec_enabled",
]
