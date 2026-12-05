"""A conda environment in the user's hub home, registered as a kernel (stage 193.10).

The hub's server is Linux, but the user is not root there: ``apt-get`` and ``sudo`` are refused,
and only the home folder survives a restart. conda-forge packages far more than Python (GDAL, R,
Node.js, compilers, …) and installs without root, so a user-level environment is how a hub user
gets non-Python software. ``hub_conda_kernel`` makes one, ``~/envs/<name>``, and registers it as a
kernel in the user's own kernelspecs (``~/.local/share/jupyter/kernels``), so it survives restarts,
shows in JupyterLab's launcher and in the pane's kernel dropdown (``hub_kernels``).

- It uses the hub's ``mamba``, ``micromamba`` or ``conda``, the first it finds. A hub with none
  gets micromamba, one static binary from conda-forge, in ``~/.local/bin``; the question says so.
- An environment that exists gets the packages added instead of being made again.
- Every package spec is checked against a strict pattern and quoted, so a name cannot carry a
  shell command. The run asks the user first, listing the packages and where they go.
"""
from __future__ import annotations

import re
import shlex
from typing import Any, Dict, List, Optional

import time
import uuid

from .hub import Hub, HubError, execute
from .hub_files import HubFilesError
from .hub_project import shell

TOOL = "hub_conda_kernel"
SECONDS = 1800
LANGUAGES = ("python", "r")
_NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}")
_SPEC = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.\-]*(?:\[[A-Za-z0-9_=.,\-]+\])?"
                   r"(?:(?:==|>=|<=|!=|~=|=|<|>)[A-Za-z0-9_.*+\-]+(?:,(?:==|>=|<=|!=|<|>)[A-Za-z0-9_.*+\-]+)*)?")
_PYTHON = re.compile(r"3\.\d{1,2}")


def plan(name: Any, packages: Any, language: Any = "python", python: Any = "3.12") -> Dict[str, Any]:
    """The checked request: the env's name, its packages (with the kernel's own), and how the
    kernel is registered. Raises HubFilesError naming what is wrong."""
    env = str(name or "").strip().lower()
    if not _NAME.fullmatch(env):
        raise HubFilesError("`name` is lowercase letters, digits, '-' and '_', at most 40, like 'geo'")
    lang = str(language or "python").strip().lower()
    if lang not in LANGUAGES:
        raise HubFilesError(f"`language` is one of {', '.join(LANGUAGES)}")
    raw = packages if isinstance(packages, list) else str(packages or "").replace(",", " ").split()
    specs = [str(p).strip() for p in raw if str(p).strip()]
    bad = [p for p in specs if not _SPEC.fullmatch(p)]
    if bad:
        raise HubFilesError(f"not a conda package spec: {', '.join(bad[:5])} (like 'gdal', 'numpy>=2', "
                            "'r-sf=1.0')")
    if len(specs) > 60:
        raise HubFilesError("at most 60 packages in one call")
    if lang == "python":
        version = str(python or "3.12").strip()
        if not _PYTHON.fullmatch(version):
            raise HubFilesError("`python` is a version like '3.12'")
        base = [f"python={version}", "ipykernel"]
    else:
        base = ["r-base", "r-irkernel"]
    names = {re.split(r"[=<>!~\[]", s, 1)[0].lower() for s in specs}
    all_specs = [b for b in base if re.split(r"[=<>!~]", b, 1)[0] not in names] + specs
    display = f"{'Python' if lang == 'python' else 'R'} ({env})"
    return {"name": env, "language": lang, "packages": specs, "install": all_specs, "display": display}


def script(p: Dict[str, Any]) -> str:
    q = shlex.quote
    pkgs = " ".join(q(s) for s in p["install"])
    if p["language"] == "python":
        register = (f'"$P/bin/python" -m ipykernel install --user --name {q(p["name"])} '
                    f'--display-name {q(p["display"])}')
        check = '"$P/bin/python" --version'
    else:
        register = ('"$P/bin/R" --quiet --no-save -e '
                    + q(f'IRkernel::installspec(name="{p["name"]}", displayname="{p["display"]}", user=TRUE)'))
        check = '"$P/bin/R" --version | head -1'
    return "\n".join([
        "set -e",
        'C=""',
        'for c in mamba micromamba conda; do if command -v "$c" >/dev/null 2>&1; then C=$(command -v "$c"); break; fi; done',
        '[ -z "$C" ] && [ -x "$HOME/.local/bin/micromamba" ] && C="$HOME/.local/bin/micromamba"',
        'if [ -z "$C" ]; then',
        '  echo "no conda on this hub: fetching micromamba into ~/.local/bin"',
        '  case "$(uname -m)" in aarch64|arm64) A=linux-aarch64;; *) A=linux-64;; esac',
        '  mkdir -p "$HOME/.local/bin"',
        '  U="https://micro.mamba.pm/api/micromamba/$A/latest"',
        '  (curl -fsSL "$U" || python3 -c "import sys,urllib.request;'
        'sys.stdout.buffer.write(urllib.request.urlopen(sys.argv[1]).read())" "$U") '
        '| tar -xj -C "$HOME/.local" bin/micromamba',
        '  C="$HOME/.local/bin/micromamba"',
        'fi',
        'export MAMBA_ROOT_PREFIX="${MAMBA_ROOT_PREFIX:-$HOME/.micromamba}"',
        f'P="$HOME/envs/{p["name"]}"',
        'echo "using $C"',
        'if [ -d "$P/conda-meta" ]; then',
        f'  "$C" install -y -p "$P" -c conda-forge {pkgs}',
        'else',
        f'  "$C" create -y -p "$P" -c conda-forge {pkgs}',
        'fi',
        register,
        # Start the kernel inside the activated environment: conda sets PROJ_DATA, GDAL_DATA and the
        # like only on activation, and a kernelspec runs its program directly (measured: R's sf read
        # a shapefile with "PROJ: proj_identify: Open of …/share/proj failed" and no CRS).
        f'K="$HOME/.local/share/jupyter/kernels/{p["name"]}/kernel.json"',
        'python3 - "$K" "$C" "$P" <<\'PY\'',
        'import json, os, sys',
        'k, c, p = sys.argv[1:4]',
        'd = json.load(open(k))',
        'pre = [c, "run", "-p", p] + (["--no-capture-output"] if os.path.basename(c) == "conda" else [])',
        'if d["argv"][:3] != pre[:3]:',
        '    d["argv"] = pre + d["argv"]',
        'json.dump(d, open(k, "w"), indent=1)',
        'PY',
        check,
        'echo "environment: $P"',
    ])


def make(hub: Hub, name: Any, packages: Any, language: Any = "python", python: Any = "3.12") -> Dict[str, Any]:
    p = plan(name, packages, language, python)
    ran = shell(hub, script(p), "", SECONDS)
    out: Dict[str, Any] = {"ok": ran["ok"], "env": f"~/envs/{p['name']}", "kernel": p["name"],
                           "display_name": p["display"], "installed": p["install"],
                           "stdout": ran["stdout"][-4000:], "stderr": ran["stderr"][-4000:], "exit": ran["exit"]}
    if ran.get("timed_out"):
        out["timed_out"] = ran["timed_out"]
    if ran["ok"]:
        kernels = [k["name"] for k in hub.kernel_specs()]
        out["listed"] = p["name"] in kernels
        if out["listed"]:
            out["check"] = check_kernel(hub, p)
        # The installer's log is long and says nothing the check does not; its end is kept.
        out["stdout"] = ran["stdout"][-600:]
        check = out.get("check") or {}
        verified = (f"Checked: the new kernel started and ran ({check.get('output', '').strip().replace(chr(10), '; ')}). "
                    if check.get("ran") else "")
        out["note"] = (verified + f"{p['display']} is a kernel on the hub now: hub_kernels(path=<notebook>, "
                       f"name='{p['name']}') makes a notebook start it, and JupyterLab's launcher shows it. "
                       "It lives in the user's home, so it survives the server's restarts. A notebook "
                       "already running this kernel keeps its old start until its kernel is stopped "
                       "(a restart reuses it): choosing the kernel again in hub_kernels stops it."
                       + ("" if out["listed"] else " The server does not list it yet; a restart of the "
                                                   "user's server picks it up."))
    # What the model reads first: whether it worked, and what the check printed.
    return {**({"note": out.pop("note")} if "note" in out else {}), **out}


CHECK_SECONDS = 120


def check_code(p: Dict[str, Any]) -> str:
    """What the new kernel runs to show it works: for R, each r-* package loaded by its library
    name (r-sf is sf) and its version printed; for Python, nothing more than an answer, since a conda name is not an import
    name (gdal is osgeo)."""
    if p["language"] == "r":
        libs = [re.split(r"[=<>!~\[]", s, 1)[0][2:] for s in p["packages"] if s.lower().startswith("r-")]
        libs = [lib for lib in libs if re.fullmatch(r"[A-Za-z0-9.]+", lib)]
        loads = "".join(f'suppressPackageStartupMessages(library({lib})); '
                        f'cat("{lib}", as.character(packageVersion("{lib}")), "\\n"); ' for lib in libs)
        return loads + 'cat(R.version.string, "\\n")'
    return "import sys; print(sys.version.split()[0])"


def check_kernel(hub: Hub, p: Dict[str, Any]) -> Dict[str, Any]:
    """Start the new kernel once in the home folder and run ``check_code``; then end it."""
    started = time.monotonic()
    try:
        session_id, kernel_id = hub.start_session(f".iguide-agent-check-{p['name']}.ipynb", p["name"])
    except HubError as exc:
        return {"started": False, "error": str(exc)}
    try:
        ws = hub.connect(kernel_id, session_id)
        try:
            got = execute(ws, check_code(p), uuid.uuid4().hex, CHECK_SECONDS)
        finally:
            try:
                ws.close()
            except Exception:  # noqa: BLE001
                pass
    except HubError as exc:
        return {"started": False, "error": str(exc)}
    finally:
        hub.end_session(session_id)
    text = "".join("".join(o.get("text") or []) if isinstance(o.get("text"), list) else str(o.get("text") or "")
                   for o in got.get("outputs") or []
                   if o.get("output_type") == "stream" and o.get("name", "stdout") == "stdout")
    errors = [f"{o.get('ename')}: {o.get('evalue')}" for o in got.get("outputs") or [] if o.get("output_type") == "error"]
    return {"started": True, "ran": not errors and got.get("status") == "ok" and not got.get("timed_out"),
            "output": text.strip()[-500:], **({"error": errors[0][:500]} if errors else {}),
            "seconds": round(time.monotonic() - started, 1)}


def question(call: Dict[str, Any]) -> Optional[str]:
    if call.get("name") != TOOL:
        return None
    args = call.get("args") or {}
    try:
        p = plan(args.get("name"), args.get("packages"), args.get("language"), args.get("python"))
    except HubFilesError:
        return None          # refused before it runs; nothing to ask
    return (f"Install a conda environment on your JupyterHub as ~/envs/{p['name']} and add it as the "
            f"kernel \"{p['display']}\"? It downloads from conda-forge into your home folder:\n\n"
            f"```\n{' '.join(p['install'])}\n```\n\nIf the hub has no conda, micromamba is put in "
            "~/.local/bin first.")


def tool_def(call_tool: Any) -> Any:
    from langchain_core.tools import StructuredTool

    from agent_runtime.tool_args import accept_null_defaults

    def hub_conda_kernel(name: str, packages: List[str], language: str = "python", python: str = "3.12") -> str:
        return call_tool(TOOL, name=name, packages=packages, language=language, python=python)

    return StructuredTool.from_function(
        func=accept_null_defaults(hub_conda_kernel), name=TOOL,
        description=("Make a conda environment in the user's JupyterHub home (~/envs/<name>) from "
                     "conda-forge and register it as a notebook kernel, for software pip cannot give "
                     "or that needs root (GDAL, PROJ, R and its packages, Node.js, compilers). "
                     "`packages`: conda specs ('gdal', 'r-sf', 'numpy>=2'); `language`: python (adds "
                     "ipykernel) or r (adds r-base, r-irkernel). An existing env gets the packages "
                     "added. Takes minutes; the user approves it. The result says whether the new kernel "
                     "started and ran (for R, with each r-* package loaded), so no further check is "
                     "needed. Then hub_kernels sets a notebook to it."))
