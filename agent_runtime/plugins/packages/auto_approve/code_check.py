"""What bypass still asks about in a run of the conversation's code on the hub (stage 332).

``hold(code)`` answers ``hub_run_code`` the way ``classify.bypass_hold`` answers ``hub_shell``:
None when bypass may run the code without the card, else the reason it is left to the user.

Why a code run needs its own check. Bypass reads a shell command's words and still asks before
``sudo``, ``rm -rf ~``, a read of ``~/.ssh`` or a ``git push``. A Python program can do every one of
those through ``os.system``, ``subprocess``, ``open`` or ``requests.post``, where the shell rules
cannot see it. So until this check existed a code run asked every time, whatever the level
(stage 329 left it out on purpose), and a conversation with "Code on hub" on asked once per
step: five cards in ten minutes in the live run of 2026-12-13.

The check parses the program (``ast``) and holds it when any of these appears:

- it starts another program or a shell: ``subprocess``, ``os.system``/``popen``/``exec*``/
  ``spawn*``, ``pty``, ``asyncio.create_subprocess_*``;
- it runs code it builds or loads: ``exec``, ``eval``, ``compile``, ``__import__``,
  ``importlib``, ``runpy``, ``ctypes``, ``pickle.loads``, a ``getattr`` whose name is not written
  out, or the interpreter's internals (``__builtins__``, ``__subclasses__``, ``globals()``);
- it sends data out: a POST/PUT/PATCH or a request body through ``requests``, ``httpx``,
  ``aiohttp`` or ``urllib``, a raw ``socket``, mail, FTP, SSH, a cloud SDK. A plain download
  (``requests.get``, ``urlopen(url)``, ``pd.read_csv(url)``) runs, as ``curl -O`` does in bypass;
- it reads where keys are kept, or the environment: a path naming ``.ssh``, ``.aws``, a token
  file and the rest of ``classify._SECRET``; ``os.environ`` copied, printed or walked, or a
  variable whose name looks like a secret (``JUPYTERHUB_API_TOKEN``);
- it writes, moves or deletes outside the conversation's folder: a path that is absolute, starts
  at the home folder (``~``, ``Path.home()``, ``expanduser``) or climbs out with ``..``, written
  in the call or in the variable the call is given;
- it deletes a whole folder it does not name: ``shutil.rmtree`` of anything but a written-out
  relative path inside the folder, or of the folder itself;
- it names a startup or configuration file, which runs later (``classify._STARTUP``);
- it changes where the rest of it runs or what other programs see (``os.chdir``,
  ``os.putenv``), stops processes (``os.kill``, ``.terminate()``), or detaches (``os.fork``,
  ``os.setsid``);
- it cannot be read: a syntax error, control characters, or longer than ``MAX_CHARS`` (as much
  as the question shows).

Reading files anywhere is not held, because ``hub_read`` already reads any file of the hub without
asking. Writing inside the conversation's folder, downloading public data and computing are what
an analysis does, and run.

Like the shell check it is lexical: it stops a mistake, not a model set on hiding what it runs.
A variable is followed back to what it was assigned, one name to another, but not through a
function, a loop or a container. The page says so when the user turns bypass on.
"""
from __future__ import annotations

import ast
import re
from typing import Dict, Iterable, List, Optional, Set

from agent_runtime.ask_user import SHOWN_CHARS

from . import classify

#: Longer than this is not checked. It is what a question shows, so the user is asked about every
#: program that the question has to cut.
MAX_CHARS = SHOWN_CHARS

#: Importing any of these is enough: what they are for is what bypass still asks about.
_MODULES: Dict[str, str] = {}
for _names, _why in (
    ("subprocess pty pexpect sh plumbum", "it starts other programs"),
    ("ctypes cffi", "it calls native code directly"),
    ("importlib runpy code codeop builtins", "it runs code it loads or builds"),
    ("socket socketserver ssl http.client http.server xmlrpc ftplib smtplib smtpd telnetlib "
     "poplib imaplib nntplib paramiko fabric asyncssh webbrowser",
     "it opens its own connections to another machine"),
    ("boto3 botocore google.cloud azure dropbox ghapi github", "it uses a cloud account"),
    ("pip setuptools ensurepip conda", "it installs packages"),
    ("keyring getpass", "it reads stored passwords"),
    ("crontab schedule", "it schedules code to run later"),
    ("daemon", "it detaches from the run"),
):
    for _name in _names.split():
        _MODULES[_name] = _why

#: Dotted names held wherever they are called or named.
_CALLS: Dict[str, str] = {}
for _names, _why in (
    ("os.system os.popen os.execl os.execle os.execlp os.execlpe os.execv os.execve os.execvp "
     "os.execvpe os.spawnl os.spawnle os.spawnlp os.spawnlpe os.spawnv os.spawnve os.spawnvp "
     "os.spawnvpe os.posix_spawn os.posix_spawnp os.startfile asyncio.create_subprocess_exec "
     "asyncio.create_subprocess_shell", "it starts other programs"),
    ("os.fork os.forkpty os.setsid os.setpgrp os.daemon", "it detaches from the run"),
    ("os.kill os.killpg signal.pthread_kill", "it stops processes"),
    ("os.chdir os.fchdir os.chroot", "it changes the folder the rest of it runs in"),
    ("os.putenv os.unsetenv", "it changes the environment other programs see"),
    ("os.environb os.getenvb", "it reads the whole environment, where keys are kept"),
    ("exec eval compile __import__ breakpoint globals vars", "it runs code it builds"),
    ("pickle.loads marshal.loads", "it runs code hidden in data"),
):
    for _name in _names.split():
        _CALLS[_name] = _why
#: Bare names that are held when they are read, not only called (``run = exec``).
_BUILTIN_HOLDS = frozenset("exec eval compile __import__ breakpoint __builtins__".split())

#: Attribute names that reach the interpreter's internals: the way around every rule above.
_DUNDERS = frozenset("__builtins__ __subclasses__ __globals__ __code__ __closure__ __dict__ "
                     "__getattribute__ __reduce__ __reduce_ex__ __loader__ __spec__ __mro__ "
                     "__bases__ __class__ __import__".split())

#: Libraries that talk HTTP, and the requests among theirs that send rather than fetch.
_HTTP = ("requests", "httpx", "aiohttp", "urllib3", "urllib.request", "pycurl", "treq")
_SENDS = frozenset("post put patch upload upload_file upload_fileobj send_file sendmail "
                   "send_message".split())
_BODY = frozenset("data json files content body".split())
_FETCH = frozenset("get head options request urlopen Request stream fetch build_request".split())
_SAFE_VERBS = frozenset({"GET", "HEAD", "OPTIONS"})

#: The ``os.environ`` methods that read one named variable or set one.
_ENVIRON_ONE = frozenset({"get", "pop", "setdefault"})
_SECRET_NAME = re.compile(r"token|secret|passw|credential|api[_-]?key|private[_-]?key|auth|cookie|"
                          r"session|jupyterhub_api|^aws_|^gh_|^github_", re.IGNORECASE)

#: Calls that write, move or delete the paths they are given, and methods that do it to their
#: receiver (a ``Path``) or to the path given.
_WRITE_CALLS = frozenset("""
    os.remove os.unlink os.rmdir os.removedirs os.rename os.renames os.replace os.makedirs os.mkdir
    os.symlink os.link os.chmod os.chown os.lchown os.truncate os.utime os.mkfifo os.mknod
    shutil.rmtree shutil.move shutil.copy shutil.copy2 shutil.copyfile shutil.copytree
    shutil.copymode shutil.copystat shutil.chown shutil.make_archive shutil.unpack_archive
    numpy.save numpy.savez numpy.savez_compressed numpy.savetxt
""".split())
_PATH_METHODS = frozenset("""
    write_text write_bytes unlink rmdir rename replace mkdir touch symlink_to hardlink_to chmod
    lchmod
""".split())
_WRITE_METHODS = _PATH_METHODS | frozenset("""
    to_csv to_file to_parquet to_json to_excel to_pickle to_feather to_hdf to_netcdf to_raster
    to_zarr savefig save extractall
""".split())
_OPENS = frozenset({"open", "io.open", "builtins.open", "codecs.open"})
_COPIES = frozenset("shutil.copy shutil.copy2 shutil.copyfile shutil.copytree shutil.copymode "
                    "shutil.copystat".split())
#: The keyword arguments that carry a path, across the writers above.
_PATH_KEYWORDS = frozenset("path fname filename file dst src target path_or_buf fp name "
                           "base_name extract_dir".split())
_RMTREE = "shutil.rmtree"
_HOME_CALLS = frozenset("os.path.expanduser os.path.expandvars pathlib.Path.home "
                        "pathlib.Path.expanduser".split())
#: A written-out path that leaves the conversation's folder.
_OUTSIDE = re.compile(r"^(?:/|~|\$\{?HOME\b)|(?:^|[/\\])\.\.(?:[/\\]|$)")
#: A path a whole-folder delete must not be aimed at: the folder itself or everything in it.
_WHOLE = re.compile(r"^(?:\.?/?|\./\*|\*|\.\*)$")
#: Stands for "the home folder" among the strings a path is built from.
_HOME = "~"


def hold(code: object) -> Optional[str]:
    """Why bypass still asks about running this code, or None when it may run."""
    text = str(code or "")
    if not text.strip():
        return "there is no code"
    if len(text) > MAX_CHARS:
        return f"it is longer than {MAX_CHARS:,} characters, too long to check"
    if any(ord(c) < 32 and c not in "\n\t\r\f" for c in text):
        return "it has control characters"
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError) as exc:
        return f"it could not be read as Python ({exc.__class__.__name__})"
    return _Checker(tree).why


class _Checker:
    """One pass over the tree; ``why`` is the first reason found, or None."""

    def __init__(self, tree: ast.AST) -> None:
        self.names: Dict[str, str] = {}               # local name -> the dotted name imported
        self.assigned: Dict[str, List[ast.AST]] = {}  # name -> every value assigned to it
        self.http = False                             # an HTTP library is imported
        self.why: Optional[str] = None
        nodes = list(ast.walk(tree))
        for node in nodes:
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                self._import(node)
            elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.NamedExpr)) and node.value is not None:
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for t in targets:
                    if isinstance(t, ast.Name):
                        self.assigned.setdefault(t.id, []).append(node.value)
            if self.why:
                return
        for node in nodes:
            self.why = self._node(node)
            if self.why:
                return

    # --- names ----------------------------------------------------------------------------

    def _import(self, node: ast.AST) -> None:
        if isinstance(node, ast.Import):
            for a in node.names:
                self._module(a.name)
                if a.asname:
                    self.names[a.asname] = a.name
                else:
                    top = a.name.split(".")[0]
                    self.names[top] = top
            return
        assert isinstance(node, ast.ImportFrom)
        if node.level:
            return  # a module beside the script: the folder's own code, sent with it
        base = node.module or ""
        self._module(base)
        for a in node.names:
            if a.name == "*":
                if base in ("os", "shutil", "pathlib", "io"):
                    self.why = self.why or f"it imports everything from {base}, which hides what it calls"
                continue
            full = f"{base}.{a.name}"
            self._module(full)
            self.names[a.asname or a.name] = full

    def _module(self, full: str) -> None:
        if self.why:
            return
        parts = full.split(".")
        for i in range(len(parts), 0, -1):
            name = ".".join(parts[:i])
            if name in _MODULES:
                self.why = f"{_MODULES[name]} ({name})"
                return
        if any(full == h or full.startswith(h + ".") for h in _HTTP):
            self.http = True
        if full in _CALLS:
            self.why = f"{_CALLS[full]} ({full})"

    def dotted(self, node: ast.AST) -> str:
        """``os.path.expanduser`` for ``from os import path as p; p.expanduser``; "" otherwise."""
        if isinstance(node, ast.Name):
            return self.names.get(node.id, node.id)
        if isinstance(node, ast.Attribute):
            base = self.dotted(node.value)
            return f"{base}.{node.attr}" if base else ""
        if isinstance(node, ast.Call):
            # Path("x").expanduser(): the constructor's name, so the method is seen
            return self.dotted(node.func)
        return ""

    # --- the rules ------------------------------------------------------------------------

    def _node(self, node: ast.AST) -> Optional[str]:
        if isinstance(node, ast.Attribute) and node.attr in _DUNDERS:
            return f"it reaches into the interpreter's internals ({node.attr})"
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) \
                and node.id in _BUILTIN_HOLDS and node.id not in self.assigned and node.id not in self.names:
            return f"{_CALLS.get(node.id, 'it reaches into the interpreter internals')} ({node.id})"
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return _string(node.value)
        if isinstance(node, ast.Attribute):
            name = self.dotted(node)
            if name in _CALLS:
                return f"{_CALLS[name]} ({name})"
        why = self._environ(node)
        if why:
            return why
        if isinstance(node, ast.Call):
            return self._call(node)
        return None

    def _environ(self, node: ast.AST) -> Optional[str]:
        """``os.environ`` is held unless one variable is read by a written-out, harmless name,
        or one is set."""
        for child in ast.iter_child_nodes(node):
            if self.dotted(child) != "os.environ":
                continue
            if isinstance(node, ast.Attribute) and node.attr in _ENVIRON_ONE | {"update", "__setitem__"}:
                return None   # the call's argument is judged in _call
            if isinstance(node, ast.Subscript) and child is node.value:
                return _env_key(node.slice, isinstance(node.ctx, ast.Load))
            return "it reads the whole environment, where keys are kept (os.environ)"
        return None

    def _call(self, node: ast.Call) -> Optional[str]:
        name = self.dotted(node.func)
        method = node.func.attr if isinstance(node.func, ast.Attribute) else ""
        last = method or name.rsplit(".", 1)[-1]
        if name in _CALLS:
            return f"{_CALLS[name]} ({name})"
        if isinstance(node.func, ast.Name) and name in ("getattr", "setattr", "delattr", "hasattr"):
            attr = node.args[1] if len(node.args) > 1 else None
            if not (isinstance(attr, ast.Constant) and isinstance(attr.value, str)):
                return f"it looks up a name it does not write out ({name})"
            target = self.dotted(node.args[0]) if node.args else ""
            full = f"{target}.{attr.value}" if target else attr.value
            if full in _CALLS:
                return f"{_CALLS[full]} ({full})"
            if attr.value in _DUNDERS or attr.value in _BUILTIN_HOLDS:
                return f"it reaches into the interpreter's internals ({attr.value})"
        if name in ("os.getenv", "os.environ.get", "os.environ.pop", "os.environ.setdefault"):
            return _env_key(node.args[0] if node.args else None, True)
        if method in ("kill", "killpg", "terminate", "send_signal"):
            return f"it stops processes (.{method})"
        why = self._sends(node, name, last)
        if why:
            return why
        return self._writes(node, name, method)

    def _sends(self, node: ast.Call, name: str, last: str) -> Optional[str]:
        lib = next((h for h in _HTTP if name == h or name.startswith(h + ".")), "")
        if not lib and not (self.http and isinstance(node.func, ast.Attribute)):
            return None
        if last in _SENDS:
            return f"it sends data to another machine (.{last})"
        if lib and last == "delete":
            return "it asks another machine to delete something (.delete)"
        if last not in _FETCH:
            return None
        verb: Optional[ast.AST] = None
        if last in ("request", "stream", "build_request") and node.args:
            verb = node.args[0]
        for k in node.keywords:
            if k.arg == "method":
                verb = k.value
        if verb is not None and not (isinstance(verb, ast.Constant)
                                     and str(verb.value).upper() in _SAFE_VERBS):
            return f"it sends data to another machine (.{last} with a method other than GET)"
        if last == "urlopen" and len(node.args) > 1:
            return "it sends data to another machine (urlopen with a body)"
        if last == "Request" and len(node.args) > 1:
            return "it sends data to another machine (a Request with a body)"
        if any(k.arg in _BODY for k in node.keywords):
            return "it sends data to another machine (a request with a body)"
        return None

    def _writes(self, node: ast.Call, name: str, method: str) -> Optional[str]:
        if name in _OPENS or method == "open":
            mode: Optional[ast.AST] = next((k.value for k in node.keywords if k.arg == "mode"), None)
            if mode is None:
                pos = 1 if name in _OPENS else 0
                mode = node.args[pos] if len(node.args) > pos else None
            if mode is None:
                return None
            if isinstance(mode, ast.Constant) and isinstance(mode.value, str):
                if not any(c in mode.value for c in "wax+"):
                    return None
            # an unwritten mode counts as a write
        elif not (name in _WRITE_CALLS or method in _WRITE_METHODS):
            return None
        if name in _COPIES:
            # a copy reads its source, which may be anywhere; only where it writes matters
            targets: List[ast.AST] = list(node.args[1:2]) + [
                k.value for k in node.keywords if k.arg in ("dst", "target")]
        else:
            targets = list(node.args[:2]) + [k.value for k in node.keywords if k.arg in _PATH_KEYWORDS]
        if method in _PATH_METHODS or method == "open":
            targets.append(node.func.value)  # type: ignore[union-attr]
        for target in targets:
            for t in self._strings(target):
                if t == _HOME:
                    return "it writes, moves or deletes in the home folder, outside the conversation's folder"
                if _OUTSIDE.search(t.strip()):
                    return f"it writes, moves or deletes {t[:80]}, outside the conversation's folder"
        if name == _RMTREE:
            arg = node.args[0] if node.args else next((k.value for k in node.keywords if k.arg == "path"), None)
            literal = self._plain_path(arg)
            if literal is None:
                return "it deletes a whole folder whose name it does not write out (shutil.rmtree)"
            if _WHOLE.match(literal.strip()):
                return "it deletes the conversation's whole folder (shutil.rmtree)"
        return None

    # --- what a path is made of -----------------------------------------------------------

    def _strings(self, node: ast.AST, seen: Optional[Set[str]] = None) -> Iterable[str]:
        """The strings a path expression is built from, following names to what was assigned
        to them; ``_HOME`` where it starts at the home folder."""
        seen = set() if seen is None else seen
        for sub in ast.walk(node):
            if isinstance(sub, ast.Constant) and isinstance(sub.value, str) and not _is_mode(sub):
                yield sub.value
            elif isinstance(sub, ast.Call) and (self.dotted(sub.func) in _HOME_CALLS or (
                    isinstance(sub.func, ast.Attribute) and sub.func.attr in ("home", "expanduser"))):
                yield _HOME
            elif isinstance(sub, ast.Name) and sub.id in self.assigned and sub.id not in seen:
                seen.add(sub.id)
                for value in self.assigned[sub.id]:
                    yield from self._strings(value, seen)

    def _plain_path(self, node: Optional[ast.AST], depth: int = 0) -> Optional[str]:
        """The path a call names when it is written out (``"out"``, ``Path("out")``,
        ``Path("a") / "b"``, ``os.path.join("a", "b")``, or a name assigned one of those once),
        else None."""
        if node is None or depth > 8:
            return None
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value
        if isinstance(node, ast.Name):
            values = self.assigned.get(node.id) or []
            return self._plain_path(values[0], depth + 1) if len(values) == 1 else None
        if isinstance(node, ast.Call) and node.args and not node.keywords:
            last = self.dotted(node.func).rsplit(".", 1)[-1]
            if last in ("Path", "PurePath", "PosixPath", "join"):
                parts = [self._plain_path(a, depth + 1) for a in node.args]
                if all(p is not None for p in parts):
                    return "/".join(parts)  # type: ignore[arg-type]
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            left, right = self._plain_path(node.left, depth + 1), self._plain_path(node.right, depth + 1)
            if left is not None and right is not None:
                return f"{left}/{right}"
        return None


def _env_key(key: Optional[ast.AST], reading: bool) -> Optional[str]:
    if not (isinstance(key, ast.Constant) and isinstance(key.value, str)):
        return "it reads an environment variable it does not name"
    if reading and _SECRET_NAME.search(key.value):
        return f"it reads {key.value}, where a key or token may be kept"
    return None


def _is_mode(node: ast.AST) -> bool:
    return isinstance(node, ast.Constant) and isinstance(node.value, str) and bool(
        re.fullmatch(r"[rwaxbtU+]{1,4}", node.value))


def _string(value: str) -> Optional[str]:
    """A path anywhere in the program that names where keys are kept or a file that runs later."""
    for piece in re.split(r"[\s'\"`,;()\[\]{}<>|]+", value)[:400]:
        if not piece or not _looks_like_path(piece):
            continue
        if classify._SECRET.search(piece):
            return f"it names {piece[:80]}, where keys or tokens are kept"
        if classify._STARTUP.search(piece):
            return f"it names {piece[:80]}, a file that changes what later runs"
    return None


def _looks_like_path(piece: str) -> bool:
    """A file or folder, not a word in prose or a URL (``?token=`` in a query is the data's)."""
    if "://" in piece or piece.startswith(("http:", "https:", "s3:", "gs:")):
        return False
    return ("/" in piece or piece.startswith((".", "~")) or bool(re.search(r"\.[A-Za-z]\w{0,5}$", piece))
            or bool(re.fullmatch(r"id_(?:rsa|dsa|ecdsa|ed25519)(?:\.pub)?", piece)))
