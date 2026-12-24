"""Opens the changed page in a browser and says what is there (architecture stage 350).

``admin_browser`` gives this file to a Python that has Playwright and Chromium, in a container without
a network. Nothing of ours is there, so it imports nothing of ours. It reads one JSON file, does what
that says, and prints one line of JSON.

The page is served as a deployment serves it: its files and ``/agent/...`` from one address, here a
loopback port. What it asks of the agent goes on to the changed agent's Unix socket. Without one a
message gets ``TURN``, a fixed answer, and anything else a 502, which is what a deployment's page gets
while its agent is down.
"""
import base64
import http.client
import http.server
import json
import mimetypes
import re
import socket
import sys
import threading
import time
from pathlib import Path

#: What a control can be. A person calls it by the name it has, and these are looked through in this order.
BOXES = ("textbox", "searchbox", "combobox")
CONTROLS = ("button", "tab", "link", "menuitem", "switch", "checkbox", "radio", "option", *BOXES, "slider")
FIND_MS, SETTLE_MS = 3000, 500
MARGIN = 24                                      # what a picture of one part shows around it

#: What the page is given to draw where no agent is: a tool's call, a layer of the map and its file, an
#: answer with what markdown has, sources. The events are shaped as in a turn recorded on 22 December 2026.
LAYER = {"file_id": "file_0123456789ab", "filename": "schools.geojson", "download_url": "/agent/files/file_0123456789ab/download"}
POINTS = {"type": "FeatureCollection", "features": [
    {"type": "Feature", "properties": {"name": name, "ward": ward}, "geometry": {"type": "Point", "coordinates": at}}
    for name, ward, at in (("Leal", 4, [-88.211, 40.113]), ("Yankee Ridge", 6, [-88.195, 40.089]))]}
ANSWER = "Two schools"
TURN = (
    ("turn", {"turn_id": "a-fixed-answer"}),
    ("node", {"message": "Working with its tools"}),
    ("agent_trace", {"type": "tool_call", "detail": {"name": "add_map_layer", "args": {"file_id": LAYER["file_id"], "name": "Schools"},
                                                     "phrase": "Adding schools.geojson to the map"}}),
    ("agent_trace", {"type": "tool_result", "detail": {"tool_name": "add_map_layer", "outcome": "2 features", "duration_s": 0.1,
                                                       "content": json.dumps({"ok": True, **LAYER, "feature_count": 2})}}),
    ("map_layer", {"kind": "map_layer", "id": "agent-schools", "source": "analysis", "label": "Schools", "render": "points",
                   "url": LAYER["download_url"], "style_by": None, "count": 2, "total": 2, "sampled": False, "tool": "add_map_layer"}),
    ("result", {"answer": f"## {ANSWER}\n\nBoth are **on the map**, and a list of them is `schools.geojson` [1].\n\n| School | Ward |\n"
                          "| --- | --- |\n| Leal | 4 |\n| Yankee Ridge | 6 |\n\n1. The [first](https://example.org/leal)\n2. The second\n",
                "message_id": "a-fixed-answer", "elements": [
                    {"doc_id": "schools", "element_type": "dataset", "title": "Schools of Urbana", "contents": "Where they are."},
                    {"url": "https://example.org/leal", "element_type": "web", "title": "Leal", "snippet": "A school."}]}),
)


class Agent(http.client.HTTPConnection):
    def __init__(self, path):
        super().__init__("agent", timeout=600)
        self.path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.path)


class Turns:
    """The turns the page has asked for and the ones that have ended: what ``send`` waits by."""
    asked = ended = 0


def serve(folder, agent):
    """The page's address. ``folder`` is what its build left (``admin_page_build.mjs``)."""
    page = json.loads((folder / "page.json").read_text(encoding="utf-8"))
    head = ('<link rel="stylesheet" href="/page.css"><script>Object.defineProperty(window, "__page_location", '
            '{ get: () => location, set: (to) => { location.href = to; } });</script>'
            '<script type="module" src="/page.js"></script>')
    parts = {"/": ("text/html; charset=utf-8", re.sub(r"</head>|$", lambda m: head + m.group(0), page["html"], count=1)),
             "/page.js": ("text/javascript; charset=utf-8", page["script"]),
             "/page.css": ("text/css; charset=utf-8", page["style"])}

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def _send(self, status, kind, body):
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.end_headers()
            self.wfile.write(body)

        def _agent(self, path):
            turn = path == "/agent/chat/stream"
            Turns.asked += turn
            try:
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                up = Agent(agent)
                try:
                    up.request(self.command, self.path, body or None,
                               {k: v for k, v in self.headers.items() if k.lower() not in ("host", "connection")})
                except (BrokenPipeError, ConnectionResetError):
                    pass        # it may refuse a file before it has read all of it, and its answer is there
                got = up.getresponse()
                self.send_response(got.status)
                for name, value in got.getheaders():
                    if name.lower() not in ("connection", "content-length", "transfer-encoding"):
                        self.send_header(name, value)
                self.end_headers()
                while data := got.read1(65536):
                    self.wfile.write(data)
            except (OSError, http.client.HTTPException):
                self._send(502, "text/plain", b"no agent answers here")
            finally:
                Turns.ended += turn

        def _nobody(self, path):
            if path == "/agent/chat/stream":
                Turns.asked += 1
                self._send(200, "text/event-stream",
                           "".join(f"event: {name}\ndata: {json.dumps(data)}\n\n" for name, data in TURN).encode())
                Turns.ended += 1
            elif path == LAYER["download_url"]:
                self._send(200, "application/geo+json", json.dumps(POINTS).encode())
            else:
                self._send(502, "text/plain", b"no agent answers here")

        def do_GET(self):
            path = self.path.partition("?")[0]
            if path.startswith("/agent/"):
                return self._agent(path) if agent else self._nobody(path)
            if path in parts:
                kind, text = parts[path]
                return self._send(200, kind, text.encode("utf-8"))
            file = (folder / path.lstrip("/")).resolve()
            if not file.is_relative_to(folder.resolve()) or not file.is_file():
                return self._send(404, "text/plain", b"not found")
            return self._send(200, mimetypes.guess_type(file.name)[0] or "application/octet-stream", file.read_bytes())

        do_POST = do_PUT = do_PATCH = do_DELETE = do_GET

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{server.server_port}/"


class Missing(Exception):
    pass


def shown(locator):
    """The first of what ``locator`` finds that a person can see, or None."""
    return next((one for one in locator.all()[:20] if one.is_visible()), None)


def find(page, words, boxes=False):
    """The control called ``words`` on the page, by its name or by what is written on it."""
    words, ways = words.strip("\u201c\u201d\"' "), []
    for exact in (True, False):
        ways += [page.get_by_role(role, name=words, exact=exact) for role in (BOXES if boxes else CONTROLS)]
        ways += [page.get_by_placeholder(words, exact=exact), page.get_by_label(words, exact=exact)]
        if not boxes:
            ways += [page.get_by_title(words, exact=exact), page.get_by_text(words, exact=exact)]
    end = time.monotonic() + FIND_MS / 1000
    while True:
        for way in ways:
            if one := shown(way):
                return one
        if time.monotonic() > end:
            break
        page.wait_for_timeout(200)
    named = page.evaluate("""(boxes) => [...document.querySelectorAll(boxes ? 'input, textarea, select'
      : 'button, a[href], [role=tab], [role=button], input, textarea, select, summary')]
      .filter((e) => e.checkVisibility() && e.type !== 'file')
      .map((e) => (e.getAttribute('aria-label') || e.placeholder || e.innerText || e.title || '').trim().split('\\n')[0].slice(0, 40))
      .filter(Boolean)""", boxes)
    raise Missing(f"nothing that shows is called \u201c{words}\u201d. There is: "
                  + (", ".join(f"\u201c{n}\u201d" for n in list(dict.fromkeys(named))[:40]) or "nothing to press"))


def do(page, step, spec):
    """One step, as ``admin_browser.STEPS`` describes them."""
    if "send" in step:
        box = shown(page.locator("textarea"))
        if box is None:
            raise Missing("the page shows no box to write a message in")
        before = Turns.asked
        box.fill(step["send"])
        box.press("Enter")
        began = time.monotonic()
        while Turns.asked == before or Turns.ended < Turns.asked:
            if Turns.asked == before and time.monotonic() - began > 10:
                raise Missing("the page did not send it to the agent")
            if time.monotonic() - began > spec["turn_s"]:
                raise Missing(f"the agent had not answered after {spec['turn_s']} seconds")
            page.wait_for_timeout(200)
        page.wait_for_timeout(SETTLE_MS)
    if "attach" in step:
        page.locator("input[type=file]").first.set_input_files(step["attach"])
    if "click" in step:
        find(page, step["click"]).click(timeout=FIND_MS)
    if "type" in step:
        box = find(page, step["into"], boxes=True) if step.get("into") else shown(page.locator("textarea"))
        if box is None:
            raise Missing("the page shows no box to write in")
        if box.evaluate("(e) => e.tagName") == "SELECT":
            box.select_option(label=step["type"], timeout=FIND_MS)
        else:
            box.fill(step["type"], timeout=FIND_MS)
    if "press" in step:
        page.keyboard.press(step["press"])
    if "wait_for" in step:
        end = time.monotonic() + spec["wait_s"]
        while shown(page.get_by_text(step["wait_for"])) is None:
            if time.monotonic() > end:
                raise Missing(f"\u201c{step['wait_for']}\u201d did not come up in {spec['wait_s']} seconds")
            page.wait_for_timeout(200)


def tour(page, spec):
    """Ask something and see it answered, then open every section of the page and press every toggle. What
    breaks of that, the page reports."""
    do(page, {"send": "Which schools are there?"}, spec)
    page.wait_for_timeout(SETTLE_MS)
    if ANSWER not in page.evaluate("document.body.textContent"):
        raise Missing("it does not show the answer that it was given")
    for control in page.query_selector_all("[role=tab], button[aria-pressed=false]"):
        try:
            if control.is_visible():
                control.click(timeout=FIND_MS)
                page.wait_for_timeout(SETTLE_MS)
        except Exception:  # noqa: BLE001 - gone, or behind something that an earlier one opened
            pass


def read(page, part, out):
    """What is on the screen, as words. ``part`` is a CSS selector, or the words on what to read. Of
    several that it fits, the last are read: in a conversation those are the newest."""
    parts = [page.locator("body")]
    if part:
        try:
            parts = [one for one in page.locator(part).all()[-20:] if one.is_visible()][-5:]
        except Exception:  # noqa: BLE001 - not a selector
            parts = []
        parts = parts or [find(page, part)]
        out["at"] = [{side: round(size) for side, size in (one.bounding_box() or {}).items()} for one in parts]
    out["shows"] = "\n".join(one.aria_snapshot() for one in parts)


#: What a person cannot see for the edge of the window, or of a strip that scrolls sideways without
#: a scroll bar to say so.
CUT_OFF = """() => {
  const out = [];
  const edges = (e) => {
    for (let p = e.parentElement; p; p = p.parentElement) {
      const s = getComputedStyle(p);
      if (/auto|scroll/.test(s.overflowX) && p.scrollWidth > p.clientWidth)
        return s.scrollbarWidth === 'none' ? p.getBoundingClientRect() : null;
    }
    return { left: 0, right: innerWidth };
  };
  for (const e of document.querySelectorAll('button, a, input, textarea, select, img, p, h1, h2, h3, h4, li, label, td')) {
    const r = e.getBoundingClientRect();
    if (r.width < 2 || r.height < 2 || !e.checkVisibility({ opacityProperty: true, visibilityProperty: true })) continue;
    if (r.right <= 0 || (r.left >= innerWidth && !e.closest('[role=tablist]'))) continue;       // put away, as a closed drawer is
    const seen = edges(e);
    if (seen && (r.left < seen.left - 4 || r.right > seen.right + 4))
      out.push((e.innerText || e.getAttribute('aria-label') || e.title || e.tagName.toLowerCase()).trim().split('\\n')[0].slice(0, 60));
  }
  return [...new Set(out)].slice(0, 8);
}"""


def close_up(boxes, spec):
    """The window's area with ``boxes`` in it and a little around them, or None when none of it is in the window."""
    left, top = (max(0, min(b[side] for b in boxes) - MARGIN) for side in ("x", "y"))
    right, bottom = (min(spec[size], max(b[side] + b[size] for b in boxes) + MARGIN) for side, size in (("x", "width"), ("y", "height")))
    return {"x": left, "y": top, "width": right - left, "height": bottom - top} if right > left and bottom > top else None


def names(stack):
    """The page's own functions in ``stack``: a library's were shortened, to ``Tb$1`` and the like."""
    found = re.findall(r"^\s*at (?:async )?(?:new )?([\w$.]+) \(", stack or "", re.M)
    return ", ".join([n for n in found if re.fullmatch(r"[A-Za-z_]\w{3,}", n)][:4])


def main(spec):
    from playwright.sync_api import sync_playwright

    out = {"steps": [], "errors": [], "printed": [], "not_loaded": [], "asked": []}
    address = serve(Path(spec["page"]), spec.get("agent"))
    began = time.monotonic()
    with sync_playwright() as pw:
        browser = pw.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage",
                                           "--use-angle=swiftshader", "--enable-unsafe-swiftshader"])
        # A picture of one part has twice the pixels: what it is asked for is small.
        page = browser.new_page(viewport={"width": spec["width"], "height": spec["height"]}, device_scale_factor=2 if spec["part"] else 1)
        page.set_default_timeout(FIND_MS * 2)

        def words(text):
            """In one line, and without the address, which is another one each time."""
            return " ".join(text.replace(address, "/").split())[:500]

        def broke(error):
            row = {"error": words(f"{error.name}: {error.message}"), "in": names(error.stack)}
            if "ResizeObserver loop" not in error.message and row not in out["errors"]:
                out["errors"].append(row)

        def printed(message):
            text, where = words(message.text.split("\n    at ")[0]), names(message.text)
            text += f" (in {where})" if where else ""
            if message.type != "error" or text.startswith("Failed to load resource") or text in out["printed"] \
                    or any(host in text for host in out["not_loaded"]):
                return
            out["printed"].append(text)

        def outside(route):
            host = re.sub(r"^https?://([^/:]+).*", r"\1", route.request.url)
            if host not in out["not_loaded"]:
                out["not_loaded"].append(host)
            route.abort()

        def dialog(d):
            out["asked"].append(d.message[:300])
            d.accept()

        page.on("pageerror", broke)
        page.on("console", printed)
        page.on("dialog", dialog)
        page.context.route(re.compile(r"^https?://(?!127\.0\.0\.1[:/])"), outside)
        for name, value in (spec.get("saved") or {}).items():
            page.add_init_script(f"localStorage.getItem({json.dumps(name)}) ?? localStorage.setItem({json.dumps(name)}, {json.dumps(value)})")
        page.goto(address, wait_until="load", timeout=spec["wait_s"] * 1000)
        page.wait_for_timeout(1500)
        if spec["tour"]:
            try:
                tour(page, spec)
            except Missing as exc:
                out["steps"].append(str(exc))
        for step in spec["steps"]:
            out["steps"].append("")
            try:
                do(page, step, spec)
            except Missing as exc:
                out["steps"][-1] = str(exc)
            except Exception as exc:  # noqa: BLE001 - whatever the browser says of this step is its answer
                out["steps"][-1] = str(exc).strip().split("\n")[0][:300] or type(exc).__name__
            page.wait_for_timeout(SETTLE_MS)
            if out["steps"][-1]:
                break
        try:
            read(page, "" if any(out["steps"]) else spec["part"], out)
        except Missing as exc:
            out["no_part"] = str(exc)
        out["cut_off"] = page.evaluate(CUT_OFF)
        if out.get("shows") != "":                       # a picture of nothing says nothing
            boxes = [box for box in out.get("at", []) if box]
            part = close_up(boxes, spec) if boxes else None
            out["picture"] = base64.b64encode(page.screenshot(type="png", **({"clip": part} if part else {"scale": "css"}))).decode("ascii")
        browser.close()
    # An error that nothing caught is also printed, by the library that the page is written with.
    out["printed"] = [said for said in out["printed"] if not any(e["error"] in said for e in out["errors"])]
    out["seconds"] = round(time.monotonic() - began, 1)
    return out


if __name__ == "__main__":
    print(json.dumps(main(json.loads(Path(sys.argv[1]).read_text(encoding="utf-8")))))
