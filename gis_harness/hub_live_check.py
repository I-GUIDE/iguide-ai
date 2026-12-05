"""Run the hub tools against a real JupyterHub, as the user, in a folder removed afterwards (stage 281).

The user asked (2026-12-05) that changes are tested on the platform's own JupyterHub
(jupyter.i-guide.io) as well as in the sandbox and the local hub. This driver signs in through
``platform_jupyter``'s JWT path exactly as a turn does (``settings()`` with the caller's platform
token), and then calls the tools' own functions, timing each:

1. sign in (``/hub/login`` with the token, ``/hub/api/user``, a minted hub token);
2. ``hub_write`` two files, a module and a script that imports it, into ``agent-check-<hex>``;
3. ``hub_edit`` one line, with its restore point;
4. ``hub_read`` the edited file back;
5. ``hub_shell`` running the script (it prints 42);
6. ``hub_kernels``: the server's kernels, and whether ``--kernel`` is among them;
7. that kernel started by name for a notebook in the folder, one statement run, session ended;
8. ``hub_run_code``: code that writes a file, which must come back into the working directory.

Everything it makes on the hub is removed at the end, whatever failed: the check folder, and the
run's folder under ``iguide-agent/`` (that folder too, if this run made it). The last step says
whether anything was left. Nothing is installed.

The platform access token is read from ``IGUIDE_ACCESS_TOKEN`` and is never printed or written; it
lasts an hour, so ask the user for a fresh one each time.

    IGUIDE_ACCESS_TOKEN=... python -m gis_harness.hub_live_check \\
        --hub https://jupyter.i-guide.io --cookie jwt-access-token-prod --out runs/hub_live/check.json
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
import tempfile
import time
from typing import Any, Callable, Dict, List, Optional

MODULE = "def answer():\n    return 41\n"
SCRIPT = "from helper import answer\nprint(answer())\n"
RUN_CODE = ("import platform\nopen('hub_check_out.txt', 'w').write(platform.node() + '\\n')\n"
            "print('wrote hub_check_out.txt')\n")


class Steps:
    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self.rows: List[Dict[str, Any]] = []
        self.clock = clock

    def run(self, name: str, fn: Callable[[], Any], check: Callable[[Any], Optional[str]] = lambda r: None) -> Any:
        start = self.clock()
        row: Dict[str, Any] = {"step": name}
        try:
            got = fn()
            problem = check(got)
            row["ok"] = problem is None
            if problem:
                row["problem"] = problem
            return got
        except Exception as exc:  # noqa: BLE001 - each failure is a row, and the cleanup still runs
            row.update(ok=False, problem=f"{type(exc).__name__}: {exc}"[:400])
            return None
        finally:
            row["seconds"] = round(self.clock() - start, 2)
            self.rows.append(row)


def _scrub(text: str, secret: str) -> str:
    return text.replace(secret, "<token>") if secret else text


def check_hub(token: str, *, kernel: str = "geoai", hub_factory: Any = None, steps: Optional[Steps] = None) -> Dict[str, Any]:
    from agent_runtime import identity
    from agent_runtime.plugins.packages import platform_jupyter as pj
    from agent_runtime.plugins.packages.platform_jupyter import hub as hubmod
    from agent_runtime.plugins.packages.platform_jupyter import hub_project, hub_run
    from agent_runtime.plugins.packages.platform_jupyter.hub_kernel import FOLDER

    steps = steps or Steps()
    folder = f"agent-check-{secrets.token_hex(4)}"
    session = f"hubcheck-{secrets.token_hex(4)}"
    reset = identity.set_user(identity.User(id="hub-live-check", role=4, credential=token))
    hub = None
    agent_folder_existed = True
    run_folder = ""
    report: Dict[str, Any] = {}
    try:
        got = steps.run("sign in", pj.settings, lambda s: None if s else "no hub settings (URL or auth unset)")
        if not got:
            return {"steps": steps.rows}
        url, user, hub_token = got
        hub = (hub_factory or hubmod.Hub)(url, user, hub_token)
        steps.run("server ready", hub.ensure_server)
        try:
            agent_folder_existed = hub.exists(FOLDER)
        except Exception:  # noqa: BLE001 - unknown: never remove a folder this run may not have made
            agent_folder_existed = True
        steps.run("hub_write", lambda: [hub_project.write(hub, f"{folder}/helper.py", MODULE),
                                        hub_project.write(hub, f"{folder}/main.py", SCRIPT)],
                  lambda r: None if all(x.get("ok") for x in r) else str(r)[:300])
        steps.run("hub_edit", lambda: hub_project.edit(hub, f"{folder}/helper.py", "return 41", "return 42", False),
                  lambda r: None if r.get("ok") else str(r)[:300])
        steps.run("hub_read", lambda: hub_project.read(hub, f"{folder}/helper.py"),
                  lambda r: None if "return 42" in json.dumps(r) else "the edit is not in the file")
        steps.run("hub_shell", lambda: hub_project.shell(hub, "python3 main.py", folder, 60),
                  lambda r: None if r.get("ok") and r.get("stdout", "").strip() == "42" else str(r)[:300])
        specs = steps.run("hub_kernels", lambda: hub_project.kernels(hub, session),
                          lambda r: None if any(s["name"] == kernel for s in r.get("kernels", []))
                          else f"no kernel {kernel!r}")

        def start_kernel():
            sid, kid = hub.start_session(f"{folder}/check.ipynb", kernel)
            try:
                channel = hub.connect(kid, sid)
                try:
                    return hubmod.execute(channel, "print(6 * 7)", sid, 120)
                finally:
                    channel.close()
            finally:
                hub.end_session(sid)

        steps.run(f"kernel {kernel}", start_kernel,
                  lambda r: None if "42" in json.dumps(r.get("outputs", [])) else str(r)[:300])

        def run_code():
            from agent_runtime.code_execution import session_workspace_dir

            nonlocal run_folder
            run_folder = hub_run.folder_for(session_workspace_dir(session))
            return hub_run.run_code(hub, session, RUN_CODE, 120)

        steps.run("hub_run_code", run_code,
                  lambda r: None if r.get("ok") and any(o.get("path") == "hub_check_out.txt" and o.get("file_id")
                                                        for o in r.get("outputs", [])) else str(r)[:300])
        report["kernels"] = len((specs or {}).get("kernels", []))
    finally:
        if hub is not None:
            def clean():
                left = []
                targets = [folder] + ([run_folder] if run_folder else []) + ([] if agent_folder_existed else [FOLDER])
                hub_project.shell(hub, "rm -rf " + " ".join(f"'{t}'" for t in targets), "", 60)
                for t in targets:
                    if hub.exists(t):
                        left.append(t)
                return left

            steps.run("clean up", clean, lambda left: f"left on the hub: {left}" if left else None)
        identity.reset_user(reset)
    report["steps"] = steps.rows
    report["ok"] = all(r["ok"] for r in steps.rows)
    return report


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m gis_harness.hub_live_check", description=__doc__.split("\n")[0])
    ap.add_argument("--hub", default="https://jupyter.i-guide.io")
    ap.add_argument("--cookie", default="jwt-access-token-prod", help="the cookie the hub reads the platform token from")
    ap.add_argument("--kernel", default="geoai")
    ap.add_argument("--out")
    args = ap.parse_args(argv)
    token = (os.environ.get("IGUIDE_ACCESS_TOKEN") or "").strip()
    if not token:
        print("IGUIDE_ACCESS_TOKEN is required (the user's platform access token; it lasts an hour)", file=sys.stderr)
        return 2
    os.environ.update(AGENT_PLATFORM_JUPYTER_URL=args.hub.rstrip("/"), AGENT_PLATFORM_JUPYTER_AUTH="jwt",
                      AGENT_PLATFORM_JUPYTER_JWT_COOKIE=args.cookie)
    os.environ.setdefault("AGENT_FILE_STORAGE_ROOT", tempfile.mkdtemp(prefix="hubcheck-files-"))
    os.environ.setdefault("AGENT_CODE_EXEC_WORK_ROOT", tempfile.mkdtemp(prefix="hubcheck-work-"))
    report = check_hub(token, kernel=args.kernel)
    text = _scrub(json.dumps(report, indent=1), token)
    if args.out:
        os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(text)
    print(text)
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
