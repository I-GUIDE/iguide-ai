"""Which hub commands only read, and which writes would change what a later command runs
(stage 329).

``command(text)`` sorts a ``hub_shell`` command into one of three:

- ``READS``: every simple command in it is one this file knows only reads (``ls``, ``grep``,
  ``git log``, ``pip list`` ...), no redirection writes anywhere but ``/dev/null``, and no argument
  names a place where keys are kept. Auto approval runs these without asking.
- ``HOLD``: a part of it is known to delete, write, move, change permissions, use the network,
  install, start or stop processes, run code, or read where keys are kept. Always the user's.
- ``UNKNOWN``: anything this file cannot read with confidence (a program it does not know, a
  variable, a substitution, a subshell, a comment). The user's, unless the deployment configured
  an auditing model and it says the command only reads.

The rule is to under-approve: a command read wrongly as ``HOLD`` costs one question, one read
wrongly as ``READS`` runs something nobody approved. Every shape this parser is unsure of goes to
``UNKNOWN``. Quoted operators are split as if they were not quoted (``echo ";"``), which can only
make a command look less safe than it is.

``write_target(call)`` is the other half. A command auto approval runs is looked up on the user's
``PATH`` and reads their configuration (``~/.gitconfig``, a repository's ``.git/config``,
``site-packages``, ``~/.jupyter``), all of which ``hub_write`` can change without asking. Write
``~/.local/bin/ls`` and the next auto-approved ``ls`` runs it. So while auto approval is on, a
write to such a place is asked.
"""
from __future__ import annotations

import re
import shlex
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence

READS, HOLD, UNKNOWN = "reads", "hold", "unknown"

#: Longer than this is not read: the user reads it on the card instead.
MAX_CHARS = 2000


@dataclass(frozen=True)
class Verdict:
    kind: str
    why: str


# --- what each program is --------------------------------------------------------------------

#: Programs that only read, with no option this file has to look at.
_READ_ONLY = frozenset("""
    ls cat head tail wc stat file du df pwd echo printf which type whoami id groups date uname
    hostname nproc free uptime ps tree grep egrep fgrep zgrep rg find sort uniq cut tr column diff
    cmp comm basename dirname realpath readlink md5sum sha1sum sha256sum sha512sum cksum nl od
    hexdump xxd jq yq true false test [ seq tac rev fold fmt paste join expand unexpand strings
    zcat bzcat xzcat whereis numfmt lscpu lsblk locale getconf nvidia-smi cd pushd popd
""".split())

#: Programs that do something other than read, and the words for it.
_DANGER: Dict[str, str] = {}
for _names, _why in (
    ("rm rmdir unlink shred srm", "it deletes files"),
    ("mv cp dd tee truncate ln install rsync touch mkdir mktemp split csplit patch tar zip unzip "
     "gzip gunzip bzip2 bunzip2 xz unxz 7z sed perl-rename rename", "it can write, move or overwrite files"),
    ("chmod chown chgrp chattr setfacl umask", "it changes permissions"),
    ("curl wget ssh scp sftp nc ncat netcat telnet ftp socat rclone aws gsutil gcloud az "
     "huggingface-cli ping", "it uses the network"),
    ("sudo su doas pkexec", "it asks for other privileges"),
    ("kill pkill killall nohup crontab at batch systemctl service shutdown reboot screen tmux "
     "setsid disown watch timeout", "it starts, stops or schedules processes"),
    ("python python3 python2 ipython bash sh zsh dash ksh fish csh tcsh perl ruby node nodejs deno "
     "Rscript R julia php lua java go make cmake gcc g++ cc clang eval exec source . xargs env "
     "nice ionice time strace ltrace parallel awk gawk mawk nawk vim vi nano emacs less more man "
     "busybox command builtin", "it runs code or another program"),
    ("printenv set export declare typeset alias", "it can print environment variables, where keys are kept"),
    ("apt apt-get dpkg yum dnf brew npm npx yarn pnpm cargo gem", "it installs or removes packages"),
):
    for _name in _names.split():
        _DANGER[_name] = _why

#: Options that make a reading program do something else.
_BAD_OPTIONS: Dict[str, Sequence[str]] = {
    "find": ("-exec", "-execdir", "-ok", "-okdir", "-delete", "-fprint", "-fprint0", "-fprintf",
             "-fls"),
    "rg": ("--pre", "--pre-glob"),
    "sort": ("-o", "--output"),
    "tree": ("-o",),
    "xxd": ("-r", "-revert"),
    "yq": ("-i", "--inplace"),
    "date": ("-s", "--set"),
}
_FOLLOW = ("-f", "-F", "--follow", "--retry")

#: Read-only subcommands of the programs that also change things.
_GIT_READS = frozenset("status log diff show rev-parse ls-files ls-tree blame describe shortlog "
                       "grep cat-file count-objects check-ignore whatchanged".split())
_GIT_LISTING = {"branch": frozenset("-a -r -v -vv --list --show-current --all --remotes "
                                    "--merged --no-merged --contains --no-color --color".split()),
                "tag": frozenset("-l --list -n".split()),
                "remote": frozenset("-v --verbose get-url".split()),
                "config": frozenset("--get --get-all --list -l --get-regexp --show-origin "
                                    "--global --local --system".split()),
                "stash": frozenset("list show".split())}
_GIT_BAD = ("--output", "--ext-diff", "--exec", "--upload-pack", "--receive-pack")
_PIP_READS = frozenset("list show freeze check --version -V help".split())
_CONDA_READS = frozenset("list info --version -V".split())


# --- where keys are kept -----------------------------------------------------------------------

_SECRET = re.compile(
    r"(?:^|[/,{=:~])\.(?:ssh|aws|gnupg|kube|docker|netrc|git-credentials|pypirc|npmrc|azure|"
    r"config/gcloud|jupyter|ipython|bash_history|zsh_history|python_history)(?:[/},]|$)"
    r"|(?:^|[/,{=:~])\.env(?:[.},/]|$)"
    r"|id_(?:rsa|dsa|ecdsa|ed25519)"
    r"|token|secret|passw|credential|api[_-]?key|private[_-]?key|authorized_keys"
    r"|jupyter/runtime"
    r"|^/proc(?:/|$)|^/etc/(?:shadow|gshadow|sudoers)|^/var/run/secrets"
    r"|(?:^|/)\.[*?\[]",
    re.IGNORECASE)

#: Characters and sequences that mean the shell will do something this file does not follow.
_SHELL_MAGIC = (("`", "it substitutes another command's output"),
                ("$(", "it substitutes another command's output"),
                ("<(", "it substitutes another command's output"),
                (">(", "it substitutes another command's output"),
                ("<<", "it has a here-document"),
                ("$", "it expands variables"),
                ("#", "it has a comment"))

_SEPARATORS = frozenset({";", "&&", "||", "|", "&", "|&", ";;"})
_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")


def command(text: Any) -> Verdict:
    """The verdict for one ``hub_shell`` command."""
    cmd = str(text or "")
    if not cmd.strip():
        return Verdict(UNKNOWN, "the command is empty")
    if len(cmd) > MAX_CHARS:
        return Verdict(UNKNOWN, f"it is longer than {MAX_CHARS} characters")
    if any(ord(c) < 32 and c not in "\n\t" for c in cmd):
        return Verdict(UNKNOWN, "it has control characters")
    # A newline ends a command, as ";" does; shlex would read it as a space.
    lex = shlex.shlex(cmd.replace("\n", " ; "), posix=True, punctuation_chars=True)
    lex.whitespace_split = True
    try:
        tokens = list(lex)
    except ValueError:
        return Verdict(UNKNOWN, "its quotes do not close")
    segments: List[List[str]] = [[]]
    unknown: Optional[str] = None
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok in _SEPARATORS:
            segments.append([])
        elif tok.startswith(">") or tok in ("&>", "&>>"):
            target = tokens[i + 1] if i + 1 < len(tokens) else ""
            if not (target == "/dev/null" or (tok == ">&" and target.isdigit())):
                return Verdict(HOLD, f"it writes to {target or 'a file'} with {tok}")
            i += 1
        elif tok == "<":
            segments[-1].append(tokens[i + 1] if i + 1 < len(tokens) else "")
            i += 1
        elif tok and all(c in "();<>|&" for c in tok):
            unknown = unknown or f"it uses the shell's {tok}"
        else:
            segments[-1].append(tok)
        i += 1
    for arg in tokens:
        if _SECRET.search(arg):
            return Verdict(HOLD, f"it names {arg[:80]}, where keys or tokens are kept")
    verdicts = [_simple(argv) for argv in segments if argv]
    if not verdicts:
        return Verdict(UNKNOWN, "it runs nothing this check can name")
    for v in verdicts:
        if v.kind == HOLD:
            return v
    # Shell magic is looked at after the parts: a command with an `rm` in it is a HOLD for
    # that reason, whatever else it has.
    for seq, why in _SHELL_MAGIC:
        if seq in cmd:
            return Verdict(UNKNOWN, why)
    if unknown:
        return Verdict(UNKNOWN, unknown)
    for v in verdicts:
        if v.kind == UNKNOWN:
            return v
    return Verdict(READS, _reads_why(segments))


def _reads_why(segments: List[List[str]]) -> str:
    names = []
    for argv in segments:
        if argv:
            name = argv[0] if argv[0] not in ("git", "pip", "pip3", "conda", "mamba", "jupyter") \
                else " ".join(argv[:2])
            if name not in names:
                names.append(name)
    return "reads only (" + ", ".join(names[:6]) + ")"


def _simple(argv: List[str]) -> Verdict:
    if _ASSIGNMENT.match(argv[0]):
        return Verdict(UNKNOWN, "it sets an environment variable for the command")
    prog = argv[0]
    if "/" in prog:
        return Verdict(UNKNOWN, f"it runs {prog[:80]} by its path")
    args = argv[1:]
    if prog in _DANGER:
        return Verdict(HOLD, f"{_DANGER[prog]} ({prog})")
    if prog == "git":
        return _git(args)
    if prog in ("pip", "pip3"):
        sub = _first_word(args)
        return (Verdict(READS, "") if sub in _PIP_READS
                else Verdict(HOLD, f"it installs or removes packages (pip {sub or ''})".replace(" )", ")")))
    if prog in ("conda", "mamba", "micromamba"):
        sub = _first_word(args)
        if sub in _CONDA_READS or (sub == "env" and "list" in args):
            return Verdict(READS, "")
        return Verdict(HOLD, f"it installs, removes or changes environments ({prog} {sub or ''})".replace(" )", ")"))
    if prog == "jupyter":
        if args[:2] == ["kernelspec", "list"] or args[:1] in (["--version"], ["--paths"]):
            return Verdict(READS, "")
        return Verdict(UNKNOWN, "jupyter starts programs")
    if prog not in _READ_ONLY:
        return Verdict(UNKNOWN, f"this check does not know {prog[:60]}")
    for bad in _BAD_OPTIONS.get(prog, ()):
        if any(a == bad or a.startswith(bad + "=") for a in args):
            return Verdict(HOLD, f"{prog} {bad} can run commands, delete or write files")
    if prog in ("tail", "head") and any(a in _FOLLOW or a.startswith("--follow") for a in args):
        return Verdict(UNKNOWN, f"{prog} follows the file until it is stopped")
    if prog == "uniq" and len([a for a in args if not a.startswith("-")]) > 1:
        return Verdict(HOLD, "uniq writes its second file")
    if prog == "hostname" and any(not a.startswith("-") for a in args):
        return Verdict(HOLD, "hostname with a name sets it")
    return Verdict(READS, "")


def _first_word(args: Sequence[str]) -> str:
    return next((a for a in args if not a.startswith("-") or a in ("--version", "-V")), "")


def _git(args: List[str]) -> Verdict:
    if not args:
        return Verdict(READS, "")
    if args[0].startswith("-"):
        if args == ["--version"]:
            return Verdict(READS, "")
        return Verdict(UNKNOWN, "git options before the subcommand can change what it runs")
    sub, rest = args[0], args[1:]
    for bad in _GIT_BAD:
        if any(a == bad or a.startswith(bad + "=") for a in rest):
            return Verdict(HOLD, f"git {sub} {bad} writes files or runs a program")
    if sub in _GIT_READS:
        return Verdict(READS, "")
    listing = _GIT_LISTING.get(sub)
    if listing is not None:
        if sub == "stash":      # a bare `git stash` saves
            ok = rest[:1] in (["list"], ["show"])
        elif sub == "config":
            ok = bool(rest) and rest[0] in listing and (rest[0] != "--global" or rest[1:2] in (
                ["--get"], ["--list"], ["-l"], ["--get-all"], ["--get-regexp"]))
        else:
            ok = all(a in listing for a in rest if a.startswith("-")) and (
                not [a for a in rest if not a.startswith("-")] or sub == "remote" and rest[:1] == ["get-url"]
                or any(a in ("--list", "-l", "--contains", "--merged", "--no-merged") for a in rest))
        if ok:
            return Verdict(READS, "")
    return Verdict(HOLD, f"it changes the repository or uses the network (git {sub})")


# --- writes that change what a later command runs -------------------------------------------

_RUNS_LATER = re.compile(
    r"(?:^|/)(?:bin|sbin|\.git|\.jupyter|\.ipython|\.ssh|\.config|site-packages|dist-packages)(?:/|$)"
    r"|(?:^|/)\.(?:bashrc|bash_profile|bash_login|bash_logout|profile|zshrc|zprofile|zshenv|"
    r"gitconfig|jq|condarc|pythonrc|inputrc|npmrc|pypirc|netrc|git-credentials)$"
    r"|(?:^|/)(?:sitecustomize|usercustomize)\.py$|\.pth$",
    re.IGNORECASE)

#: Each hub write, and the argument that names where it writes.
_WRITES = {"hub_write": ("path",), "hub_edit": ("path",), "hub_save": ("to",),
           "hub_manage": ("to", "path")}


def write_target(call: Dict[str, Any]) -> Optional[str]:
    """The path a hub write puts a file at, when that path changes what a later command runs (a
    directory on ``PATH``, a startup or configuration file, a repository's ``.git``); else None."""
    name, args = call.get("name"), call.get("args") or {}
    keys = _WRITES.get(str(name))
    if not keys:
        return None
    if name == "hub_manage" and str(args.get("action") or "").lower() not in (
            "rename", "duplicate", "mkdir", "new_notebook"):
        return None
    for key in keys:
        path = str(args.get(key) or "").strip()
        if path and _RUNS_LATER.search(path.replace("\\", "/")):
            return path[:200]
    return None
