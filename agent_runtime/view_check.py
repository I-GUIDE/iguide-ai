"""The host opens a view headless before the user does (stage 208).

A view (stage 139) is a page the host does not run: create mode's test said so, and the first
person to open a draft view was the user it was written for. A page that threw on load, asked for a
capability it never declared, or tried to load a script from the internet reached them that way,
and the model that wrote it had no way to see it.

This opens the page in headless Chromium, in the frame and under the policy the user's page gives
it (``map-ui-prototype/src/plugins/views/bridge.ts``: ``VIEW_CSP``, the helper ``BOOTSTRAP``,
``sandbox="allow-scripts"``), and plays the host's side of the bridge with one sample file. It
selects an option in each list, clicks each button, and reports what happened: the page's own
errors, the requests the host refused and why, what it saved or staged, and what the policy
blocked. It answers like the page does but touches nothing: no file store, no composer.

Off unless ``AGENT_VIEW_CHECK_IMAGE`` names an image with Python, Playwright and Chromium
(``sandbox/viewcheck.Dockerfile``). The browser runs in a container with no network, a read-only
root and no capabilities, because the page is model-written text; ``local`` runs it in this
process's Python instead, in local mode only. The constants below are the page's, held equal to
bridge.ts by ``test_view_check.py``, which reads that file."""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

from agent_runtime import fork_safe

ENV = "AGENT_VIEW_CHECK_IMAGE"
TIMEOUT_ENV = "AGENT_VIEW_CHECK_TIMEOUT"
DEFAULT_TIMEOUT_S = 60
#: Controls clicked at most, in document order: a page with a hundred buttons is checked on the
#: first ones, and says so.
MAX_CONTROLS = 25

# --- the page's frame, as bridge.ts builds it ---------------------------------------------------

VIEW_CSP = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
            "img-src data: blob:; font-src data:; form-action 'none'; base-uri 'none'")
SANDBOX = "allow-scripts"
BOOTSTRAP = """<script>(() => {
  let n = 0; const waiting = new Map();
  addEventListener('message', (e) => {
    const d = e.data;
    if (!d || d.iguide !== 1 || !waiting.has(d.re)) return;
    const [resolve, reject] = waiting.get(d.re); waiting.delete(d.re);
    if (d.ok) resolve(d.result || {}); else reject(new Error(d.error || 'refused'));
  });
  window.iguide = { call: (type, params) => new Promise((resolve, reject) => {
    const req = ++n; waiting.set(req, [resolve, reject]);
    parent.postMessage({ iguide: 1, req, type, params: params || {} }, '*');
  }) };
  // The page's own uncaught errors, reported to the host (stage 154), with the line in the page
  // as its author wrote it: the lines this document adds before it are taken off.
  const report = (message, where) => parent.postMessage({ iguide: 1, req: 'e' + (++n), type: 'error',
    params: { message: String(message || 'an error').slice(0, 500), where: where || '' } }, '*');
  addEventListener('error', (e) => report(e.message || e.error,
    e.lineno ? 'line ' + Math.max(1, e.lineno - __OFFSET__) : ''));
  addEventListener('unhandledrejection', (e) => report((e.reason && e.reason.message) || e.reason, 'a promise'));
})();</script>"""
_PREFIX_RAW = (f'<!doctype html><meta http-equiv="Content-Security-Policy" content="{VIEW_CSP}">'
               f"{BOOTSTRAP}")
PREFIX_LINES = _PREFIX_RAW.count("\n")
SAVE_EXTENSIONS = ("csv", "tsv", "txt", "json", "geojson", "md")
MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_STAGE_CHARS = 4000

#: Exceptions that are a fault in the page even when it catches them. `Error` is not one: it is
#: what a refused request rejects with, and catching that is what the page should do.
PROGRAMMING_ERRORS = ("TypeError", "ReferenceError", "SyntaxError", "RangeError")

#: The one file the check offers a view that lists files.
SAMPLE = {"id": "file_000000000000", "name": "sample.csv",
          "text": "name,value,lat,lon\nUrbana,12,40.11,-88.21\nChampaign,7,40.12,-88.24\n"}


def view_document(html: str) -> str:
    """The view's page as the inner frame loads it (bridge.ts ``viewDocument``)."""
    return _PREFIX_RAW.replace("__OFFSET__", str(PREFIX_LINES)) + html


# The host's side of the bridge, in the top page: what ViewPane does with ``decide``, answered
# from SAMPLE and recorded instead of acted on.
_HOST_JS = r"""
const R = window.__report = { requests: [], refused: [], errors: [], saved: [], staged: [], ready: false };
const granted = GRANTED, sample = SAMPLE, exts = EXTS;
const needs = { 'ready': null, 'error': null, 'files.list': 'files.read', 'files.read': 'files.read',
  'files.save': 'files.save', 'composer.stage': 'composer.stage' };
addEventListener('message', (e) => {
  const m = e.data, frame = document.getElementById('v').contentWindow;
  if (e.source !== frame || !m || m.iguide !== 1 || typeof m.type !== 'string') return;
  const ok = (result) => frame.postMessage({ iguide: 1, re: m.req, ok: true, result }, '*');
  const no = (error) => { R.refused.push({ type: m.type.slice(0, 40), error }); frame.postMessage({ iguide: 1, re: m.req, ok: false, error }, '*'); };
  const p = (m.params && typeof m.params === 'object') ? m.params : {};
  if (m.type !== 'error') R.requests.push(m.type.slice(0, 40));
  if (!Object.prototype.hasOwnProperty.call(needs, m.type)) return no(`unknown request "${m.type.slice(0, 40)}"`);
  const cap = needs[m.type];
  if (cap && !granted.includes(cap)) return no(`this view did not declare "${cap}", so it may not ${m.type}`);
  switch (m.type) {
    case 'ready': R.ready = true; return ok({ title: TITLE, capabilities: granted });
    case 'error': R.errors.push({ message: String(p.message || 'an error').slice(0, 300), where: String(p.where || '').slice(0, 40) }); return;
    case 'files.list': return ok({ files: [{ id: sample.id, name: sample.name, size: sample.text.length }] });
    case 'files.read':
      if (typeof p.id !== 'string' || !/^file_[0-9a-f]{12}$/.test(p.id)) return no('files.read needs the id of a file from files.list');
      if (p.id !== sample.id) return no('no such file');
      return ok({ name: sample.name, text: sample.text });
    case 'files.save': {
      const name = String(p.name ?? '').trim().replace(/[\\/\u0000-\u001f]+/g, '_').replace(/^\.+/, '').slice(0, 120);
      const ext = (/\.([A-Za-z0-9]+)$/.exec(name) || [])[1];
      if (!name || !ext || !exts.includes(ext.toLowerCase())) return no(`a saved file needs a name ending in ${exts.map((x) => '.' + x).join(', ')}`);
      if (typeof p.text !== 'string') return no('files.save needs text');
      if (new TextEncoder().encode(p.text).length > MAXB) return no('a saved file is at most 2 MB');
      R.saved.push({ name, chars: p.text.length }); return ok({ id: 'file_111111111111', name });
    }
    default:
      if (typeof p.text !== 'string' || !p.text.trim()) return no('composer.stage needs text');
      R.staged.push(p.text.slice(0, 200)); return ok({});
  }
});
"""


def harness(html: str, title: str, capabilities: List[str]) -> str:
    """The top page the browser opens: the host's side of the bridge, and the view in its frame."""
    def attr(s: str) -> str:
        return s.replace("&", "&amp;").replace('"', "&quot;")

    host = (_HOST_JS.replace("GRANTED", json.dumps(list(capabilities)))
            .replace("SAMPLE", json.dumps(SAMPLE)).replace("EXTS", json.dumps(list(SAVE_EXTENSIONS)))
            .replace("TITLE", json.dumps(title)).replace("MAXB", str(MAX_FILE_BYTES)))
    return ("<!doctype html><style>html,body{margin:0;height:100%}"
            "iframe{border:0;width:900px;height:700px;display:block}</style>"
            f"<script>{host}</script>"
            f'<iframe id="v" sandbox="{SANDBOX}" srcdoc="{attr(view_document(html))}"></iframe>')


# --- the browser side (runs in the container, or in this Python under `local`) ------------------

RUNNER = r'''
import json, sys, time
from playwright.sync_api import sync_playwright

spec = json.load(open(sys.argv[1]))
out = {"opened": False, "caught": [], "page_errors": [], "console_errors": [], "blocked": [], "controls": 0,
       "controls_total": 0, "report": None, "error": None}
t0 = time.time()
try:
    with sync_playwright() as pw:
        browser = pw.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu"])
        page = browser.new_page(viewport={"width": 920, "height": 720})
        page.on("pageerror", lambda e: out["page_errors"].append(str(e)[:300]))
        def on_console(m):
            if m.type != "error":
                return
            text = m.text[:300]
            (out["blocked"] if "Content Security Policy" in text else out["console_errors"]).append(text)
        page.on("console", on_console)
        # An exception the page catches itself is invisible to `pageerror`: the case study's page
        # wrote to a missing element inside its own try/catch and showed the message in a status
        # line (docs/case-studies/csv-view-editor.md). The debugger sees it. Only a programming
        # error counts; a refused request is a plain Error and the page is right to catch it.
        caught = out["caught"] = []
        try:
            cdp = page.context.new_cdp_session(page)
            def on_paused(ev):
                try:
                    d = ev.get("data") or {}
                    # An uncaught one is reported by `pageerror` and the helper already.
                    if ev.get("reason") in ("exception", "promiseRejection") and \
                            not d.get("uncaught") and \
                            d.get("className") in spec.get("programming_errors", []):
                        frames = ev.get("callFrames") or [{}]
                        line = (frames[0].get("location") or {}).get("lineNumber")
                        caught.append({"message": str(d.get("description") or "").split("\n")[0][:300],
                                       "line": line})
                finally:
                    cdp.send("Debugger.resume")
            cdp.on("Debugger.paused", on_paused)
            cdp.send("Debugger.enable")
            cdp.send("Debugger.setPauseOnExceptions", {"state": "all"})
        except Exception as exc:
            out["debugger"] = f"{type(exc).__name__}: {exc}"[:200]
        page.set_content(open(spec["harness"]).read(), wait_until="load")
        frame = None
        for _ in range(50):
            frame = next((f for f in page.frames if f != page.main_frame), None)
            if frame is not None:
                break
            page.wait_for_timeout(100)
        if frame is not None:
            frame.wait_for_load_state("load")
            out["opened"] = True
            page.wait_for_timeout(spec.get("settle_ms", 600))
            # A list first (a page usually lists, then reads what is chosen), then the buttons.
            for sel in frame.query_selector_all("select"):
                values = [o.get_attribute("value") for o in sel.query_selector_all("option")]
                values = [v for v in values if v]
                if values and sel.is_enabled():
                    try:
                        sel.select_option(values[0], timeout=1000)
                        out["controls"] += 1
                        page.wait_for_timeout(300)
                    except Exception:
                        pass
            buttons = frame.query_selector_all("button, input[type=button], input[type=submit]")
            out["controls_total"] = len(buttons)
            for b in buttons[: spec.get("max_controls", 25)]:
                try:
                    if b.is_visible() and b.is_enabled():
                        b.click(timeout=1000)
                        out["controls"] += 1
                        page.wait_for_timeout(250)
                except Exception:
                    pass
            page.wait_for_timeout(400)
        out["report"] = page.evaluate("window.__report")
        browser.close()
except Exception as exc:
    out["error"] = f"{type(exc).__name__}: {exc}"[:500]
out["ms"] = int((time.time() - t0) * 1000)
print(json.dumps(out))
'''


def mode() -> Optional[str]:
    """``None`` (off), ``"local"`` or an image name."""
    image = (os.getenv(ENV) or "").strip()
    if not image:
        return None
    if image == "local":
        from agent_runtime import deployment_mode

        return "local" if deployment_mode.is_local() else None
    return image


def available() -> bool:
    return mode() is not None


def _timeout() -> int:
    try:
        return max(10, int(os.getenv(TIMEOUT_ENV) or DEFAULT_TIMEOUT_S))
    except ValueError:
        return DEFAULT_TIMEOUT_S


def _launch(workdir: Path, how: str) -> Dict[str, Any]:
    if how == "local":
        argv = [sys.executable, str(workdir / "run.py"), str(workdir / "spec.json")]
    else:
        argv = ["docker", "run", "--rm", "--network", "none", "--read-only",
                "--tmpfs", "/tmp:rw,size=256m", "--cap-drop", "ALL",
                "--security-opt", "no-new-privileges", "--pids-limit", "512", "--memory", "1g",
                "-e", "HOME=/tmp", "-v", f"{workdir}:/check:ro", how,
                "python", "/check/run.py", "/check/spec.json"]
    try:
        done = fork_safe.run(argv, capture_output=True, text=True, timeout=_timeout())
    except FileNotFoundError as exc:
        return {"error": f"could not start the browser: {exc}"}
    except Exception as exc:  # TimeoutExpired among them
        return {"error": f"the check did not finish: {type(exc).__name__}"}
    line = (done.stdout or "").strip().splitlines()[-1:] or [""]
    try:
        return json.loads(line[0])
    except ValueError:
        return {"error": f"the browser exited {done.returncode}: {(done.stderr or '')[-300:].strip()}"}


def _verdict(raw: Mapping[str, Any]) -> Dict[str, Any]:
    rep = raw.get("report") or {}
    # A caught error's line is in the frame's document, which starts with the host's prefix.
    caught = [{"message": c.get("message") or "an error",
               "where": (f"line {max(1, int(c['line']) - PREFIX_LINES + 1)}, caught by the page"
                         if isinstance(c.get("line"), int) else "caught by the page")}
              for c in raw.get("caught") or []]
    errors = [*({"message": e, "where": ""} for e in raw.get("page_errors") or []),
              *(rep.get("errors") or []), *caught]
    # The page's own error is reported twice, by the browser ("nope is not defined") and by the
    # helper ("Uncaught ReferenceError: nope is not defined", with its line): keep one, the one
    # that says where. A refusal the page rethrows is listed under `refused` already.
    refused_text = {r.get("error") for r in rep.get("refused") or []}
    kept: Dict[str, Dict[str, Any]] = {}
    for e in errors:
        msg = str(e.get("message") or "")
        if msg in refused_text:
            continue
        key = re.sub(r"^(Uncaught\s+)?(\w*Error:\s*)?", "", msg)[:120]
        if key not in kept or (e.get("where") and not kept[key].get("where")):
            kept[key] = {"message": msg[:300], "where": str(e.get("where") or "")}
    unique = list(kept.values())
    out = {
        "checked": not raw.get("error") and bool(raw.get("opened")),
        "errors": unique[:10],
        "refused": (rep.get("refused") or [])[:10],
        "blocked": (raw.get("blocked") or [])[:5],
        "requests": sorted(set(rep.get("requests") or [])),
        "saved": rep.get("saved") or [], "staged": rep.get("staged") or [],
        "controls_used": raw.get("controls", 0), "ms": raw.get("ms"),
    }
    if (raw.get("controls_total") or 0) > MAX_CONTROLS:
        out["note"] = f"only the first {MAX_CONTROLS} of {raw['controls_total']} buttons were pressed"
    if raw.get("error"):
        out["error"] = raw["error"]
    # Not opened at all (no browser, a timeout) is not a verdict on the page.
    out["ok"] = not out["checked"] or not (out["errors"] or out["refused"] or out["blocked"])
    return out


def check(html: str, *, title: str, capabilities: List[str]) -> Dict[str, Any]:
    """Open one view page and say what happened. ``{"checked": False, ...}`` when it could not be
    opened at all (no browser, a timeout): that is not a verdict on the page."""
    how = mode()
    if how is None:
        return {"checked": False, "ok": True, "skipped": f"{ENV} is not set"}
    workdir = Path(tempfile.mkdtemp(prefix="viewcheck_"))
    try:
        (workdir / "harness.html").write_text(harness(html, title, capabilities), encoding="utf-8")
        (workdir / "run.py").write_text(RUNNER, encoding="utf-8")
        (workdir / "spec.json").write_text(json.dumps({
            "harness": str(workdir / "harness.html") if how == "local" else "/check/harness.html",
            "max_controls": MAX_CONTROLS, "programming_errors": list(PROGRAMMING_ERRORS)}),
            encoding="utf-8")
        os.chmod(workdir, 0o755)
        for f in workdir.iterdir():
            os.chmod(f, 0o644)
        return _verdict(_launch(workdir, how))
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def check_package(files: Mapping[str, bytes]) -> Optional[Dict[str, Any]]:
    """The check for a package's view, or None when it has none or the check is off."""
    if not available():
        return None
    from agent_runtime import sandboxed_plugins

    view = sandboxed_plugins.view_of(files)
    if not view:
        return None
    try:
        return check(view["html"], title=view["title"], capabilities=view["capabilities"])
    except Exception as exc:  # never costs the caller its own result
        logging.getLogger(__name__).warning("view check failed: %s", exc)
        return {"checked": False, "ok": True, "error": f"{type(exc).__name__}: {exc}"[:300]}


def next_step(result: Mapping[str, Any]) -> Optional[str]:
    """What to fix, from a failed check, or None."""
    if result.get("ok") or not result.get("checked"):
        return None
    if result.get("errors"):
        e = result["errors"][0]
        where = f" ({e['where']})" if e.get("where") else ""
        return (f"Opened headless, the view threw: {e['message']}{where}. Fix view.html and run "
                "plugin_draft_test again.")
    if result.get("refused"):
        r = result["refused"][0]
        return (f"Opened headless, the view asked for {r['type']} and the host refused: {r['error']}. "
                "Declare the capability in plugin.json or stop asking for it.")
    return (f"Opened headless, the view tried to load something the policy blocks "
            f"({result['blocked'][0][:160]}). A view is one self-contained page: inline it.")


__all__ = ["ENV", "available", "check", "check_package", "harness", "mode", "next_step",
           "view_document"]
