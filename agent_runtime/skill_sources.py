"""Fetching a skill from a GitHub repository (plugin-system-plan.md, "The plugin gallery" and
"Skills"; architecture stage 116).

A GitHub repository is a second way to edit and version a skill. The user names a repository, an
optional directory in it and an optional branch, tag or commit. The agent process (never the
sandbox) resolves that to one commit, downloads that commit's tarball, and reads the skill's
files out of it. The store then keeps the skill like any other, with the repository, directory
and commit as its source, so its installers stay pinned and a newer commit is only ever offered.

**Two requests to GitHub per fetch,** both HTTPS and both to GitHub's own hosts:
1. ``GET api.github.com/repos/<o>/<r>/commits/<ref>``, which gives the commit sha;
2. ``GET api.github.com/repos/<o>/<r>/tarball/<sha>``, which redirects to ``codeload.github.com``.

A third, ``GET /repos/<o>/<r>``, reads the repository's licence for the publishing rule. Every
redirect is checked against ``GITHUB_HOSTS`` before it is followed. The tarball is capped at
``AGENT_SKILLS_GITHUB_MAX_MB`` (50) while it downloads. Only regular files under the chosen
directory are read: links, devices and paths that leave the directory are skipped, and the
store's own path rules and limits apply after that.

Public repositories need no credential. GitHub allows an address 60 anonymous API requests an
hour, and a refusal for that reason says when it resets. A deployment may set
``AGENT_GITHUB_TOKEN`` to raise the limit. It is an operator's setting, read from the
environment and sent only to ``api.github.com``. Private repositories are not supported: GitHub
answers 404 for them, and the message says "not found or private".
"""
from __future__ import annotations

import io
import os
import re
import tarfile
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple
from urllib.parse import urlparse

API = "https://api.github.com"
GITHUB_HOSTS = {"api.github.com", "codeload.github.com", "github.com"}
_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")
_REF_RE = re.compile(r"^[A-Za-z0-9_./-]{1,200}$")
_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
TIMEOUT = 30
CACHE_SECONDS = 600


class SourceError(Exception):
    """A fetch that could not be done, with a message the user can act on."""

    status = 400


class NotFound(SourceError):
    status = 404


class Unavailable(SourceError):
    status = 502


def max_download_bytes() -> int:
    try:
        mb = int(os.getenv("AGENT_SKILLS_GITHUB_MAX_MB") or 50)
    except ValueError:
        mb = 50
    return max(1, mb) * 1024 * 1024


@dataclass
class RepoRef:
    owner: str
    repo: str
    path: str = ""
    ref: str = ""

    @property
    def full_name(self) -> str:
        return f"{self.owner}/{self.repo}"

    def web_url(self, commit: str = "") -> str:
        at = commit or self.ref or "HEAD"
        tail = f"/tree/{at}/{self.path}" if self.path else (f"/tree/{at}" if commit or self.ref else "")
        return f"https://github.com/{self.full_name}{tail}"


def parse_repo(url: str, *, path: str = "", ref: str = "") -> RepoRef:
    """Read ``owner/repo``, ``https://github.com/owner/repo`` or a ``…/tree/<ref>/<dir>`` URL.

    In a ``tree`` URL the first segment after ``tree`` is taken as the ref. A branch whose name
    contains a slash cannot be told apart from a directory there, so such a branch goes in
    ``ref`` instead. An explicit ``path`` or ``ref`` wins over one read from the URL."""
    text = str(url or "").strip()
    if not text:
        raise SourceError("give a GitHub repository, as owner/repo or its github.com address")
    if re.match(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", text):
        parts = text.split("/")
        url_ref, url_path = "", ""
    else:
        if not text.startswith(("http://", "https://")):
            text = "https://" + text
        parsed = urlparse(text)
        if parsed.scheme != "https" or (parsed.hostname or "").lower() not in ("github.com", "www.github.com"):
            raise SourceError("only https://github.com repositories can be fetched")
        segments = [s for s in parsed.path.split("/") if s]
        if len(segments) < 2:
            raise SourceError("the address does not name a repository (github.com/<owner>/<repo>)")
        parts = segments[:2]
        url_ref, url_path = "", ""
        if len(segments) >= 4 and segments[2] in ("tree", "blob"):
            url_ref = segments[3]
            rest = segments[4:]
            if segments[2] == "blob" and rest and rest[-1].lower() == "skill.md":
                rest = rest[:-1]   # a link to the SKILL.md itself means its directory
            url_path = "/".join(rest)
    owner, repo = parts[0], parts[1]
    if repo.endswith(".git"):
        repo = repo[:-4]
    if not (_NAME_RE.match(owner) and _NAME_RE.match(repo)):
        raise SourceError("that is not a valid owner/repo name")
    chosen_ref = str(ref or url_ref or "").strip()
    if chosen_ref and (not _REF_RE.match(chosen_ref) or ".." in chosen_ref):
        raise SourceError("that is not a valid branch, tag or commit")
    chosen_path = str(path if path not in (None, "") else url_path).strip().strip("/")
    if any(part in ("", ".", "..") for part in chosen_path.split("/")) and chosen_path:
        raise SourceError("the directory may not contain '.' or '..' segments")
    return RepoRef(owner, repo, chosen_path, chosen_ref)


# --- HTTP -----------------------------------------------------------------------------------

def _headers(host: str) -> Dict[str, str]:
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "iguide-agent-skill-fetch",
               "X-GitHub-Api-Version": "2022-11-28"}
    token = (os.getenv("AGENT_GITHUB_TOKEN") or "").strip()
    if token and host == "api.github.com":
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _rate_limited(response: Any) -> Optional[str]:
    if response.status_code not in (403, 429):
        return None
    if str(response.headers.get("x-ratelimit-remaining", "")) != "0" and response.status_code != 429:
        return None
    reset = response.headers.get("x-ratelimit-reset")
    when = ""
    try:
        when = time.strftime(" at %H:%M UTC", time.gmtime(int(reset)))
    except (TypeError, ValueError):
        pass
    return f"GitHub's limit for anonymous requests is reached; it resets{when}. Try again then."


def _http_get(url: str, *, stream: bool = False, max_bytes: Optional[int] = None) -> Tuple[int, Dict[str, str], bytes]:
    """GET with every redirect checked against ``GITHUB_HOSTS``. Returns status, headers, body.
    Replaced in tests; the only function here that touches the network."""
    import requests

    for _hop in range(5):
        host = (urlparse(url).hostname or "").lower()
        if urlparse(url).scheme != "https" or host not in GITHUB_HOSTS:
            raise Unavailable(f"refused to follow a redirect to {host or url}")
        response = requests.get(url, headers=_headers(host), timeout=TIMEOUT,
                                allow_redirects=False, stream=stream)
        if response.status_code in (301, 302, 303, 307, 308) and response.headers.get("location"):
            url = response.headers["location"]
            response.close()
            continue
        limited = _rate_limited(response)
        if limited:
            raise Unavailable(limited)
        if not stream:
            return response.status_code, dict(response.headers), response.content
        cap = max_bytes or max_download_bytes()
        declared = response.headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > cap:
            response.close()
            raise SourceError(f"the repository's archive is larger than {cap // (1024 * 1024)} MB")
        buffer = io.BytesIO()
        for chunk in response.iter_content(chunk_size=1024 * 256):
            buffer.write(chunk)
            if buffer.tell() > cap:
                response.close()
                raise SourceError(f"the repository's archive is larger than {cap // (1024 * 1024)} MB")
        return response.status_code, dict(response.headers), buffer.getvalue()
    raise Unavailable("too many redirects from GitHub")


def _json(url: str) -> Any:
    import json

    status, _headers_, body = _http_get(url)
    if status == 404:
        raise NotFound("not found on GitHub, or the repository is private")
    if status == 422:
        raise NotFound("GitHub does not know that branch, tag or commit")
    if status >= 400:
        raise Unavailable(f"GitHub answered HTTP {status}")
    try:
        return json.loads(body.decode("utf-8"))
    except ValueError:
        raise Unavailable("GitHub's answer was not JSON") from None


# --- resolving and reading ------------------------------------------------------------------

def resolve_commit(repo: RepoRef) -> str:
    """The 40-hex commit the ref names now (the default branch when no ref is given)."""
    if repo.ref and _SHA_RE.match(repo.ref):
        return repo.ref
    data = _json(f"{API}/repos/{repo.full_name}/commits/{repo.ref or 'HEAD'}")
    sha = str((data or {}).get("sha") or "")
    if not _SHA_RE.match(sha):
        raise Unavailable("GitHub did not return a commit")
    return sha


def repo_license(repo: RepoRef) -> str:
    """The repository's licence as GitHub detects it (an SPDX id), or "" when it has none or
    GitHub could not tell (``NOASSERTION``)."""
    try:
        data = _json(f"{API}/repos/{repo.full_name}")
    except SourceError:
        return ""
    spdx = str(((data or {}).get("license") or {}).get("spdx_id") or "")
    return "" if spdx in ("", "NOASSERTION") else spdx


_CACHE: Dict[Tuple[str, str], Tuple[float, bytes]] = {}


def _tarball(repo: RepoRef, commit: str) -> bytes:
    """The commit's archive, cached for ten minutes so a preview and the import that follows it
    download once."""
    key = (repo.full_name.lower(), commit)
    now = time.monotonic()
    hit = _CACHE.get(key)
    if hit and now - hit[0] < CACHE_SECONDS:
        return hit[1]
    status, _h, body = _http_get(f"{API}/repos/{repo.full_name}/tarball/{commit}", stream=True)
    if status == 404:
        raise NotFound("not found on GitHub, or the repository is private")
    if status >= 400:
        raise Unavailable(f"GitHub answered HTTP {status} for the archive")
    for k in [k for k, (t, _b) in _CACHE.items() if now - t >= CACHE_SECONDS]:
        _CACHE.pop(k, None)
    _CACHE[key] = (now, body)
    return body


def _members(archive: bytes, prefix: str) -> Tuple[List[str], Dict[str, bytes]]:
    """``(every regular file's path, the contents of those under prefix)``. GitHub puts the files
    under one ``<owner>-<repo>-<sha>/`` folder, removed here.

    Only files under ``prefix`` are read, and the bytes read in all are capped at four times the
    download cap: a gzip archive inflates, and a small download can hold a very large tree."""
    from agent_runtime.user_skills import _clean_path

    names: List[str] = []
    out: Dict[str, bytes] = {}
    head = prefix.rstrip("/") + "/" if prefix else ""
    budget = max_download_bytes() * 4
    try:
        with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
            for member in tar:
                if not member.isreg():
                    continue
                raw = member.name.split("/", 1)[1] if "/" in member.name else ""
                # The directory the user named may itself be hidden (``.agents/skills`` is a
                # convention); the hidden-path rule applies inside it, as it does in a skill.
                if head and raw.startswith(head):
                    rel = _clean_path(raw[len(head):])
                    clean = head + rel if rel else None
                else:
                    clean = _clean_path(raw)
                if clean is None:
                    continue
                names.append(clean)
                if len(names) > 50000:
                    raise SourceError("the repository has more than 50,000 files; name the skill's directory")
                if head and not clean.startswith(head):
                    continue
                handle = tar.extractfile(member)
                if handle is None:
                    continue
                content = handle.read(budget + 1)
                budget -= len(content)
                if budget < 0:
                    raise SourceError("the files under that directory are too large to read; "
                                      "name the skill's own directory")
                out[clean] = content
    except tarfile.TarError:
        raise Unavailable("GitHub's archive could not be read") from None
    return names, out


#: Licence files a skill's own directory may hold (stage 257). anthropics/skills has no licence
#: at its top level and one per skill, so the repository's licence said nothing about any of them.
LICENSE_FILES = ("license", "license.txt", "license.md", "copying", "copying.txt")

_LICENSE_SIGNS = (
    ("Apache-2.0", ("apache license", "version 2.0")),
    ("MIT", ("permission is hereby granted, free of charge",)),
    ("BSD-3-Clause", ("redistribution and use in source and binary forms", "neither the name")),
    ("BSD-2-Clause", ("redistribution and use in source and binary forms",)),
    ("GPL-3.0", ("gnu general public license", "version 3")),
    ("CC-BY-4.0", ("creative commons attribution 4.0",)),
    ("CC0-1.0", ("cc0 1.0 universal",)),
)


#: Licences that let a copy be shared and listed (stage 257), by SPDX id, lower case. A
#: licence outside this set, or words that name none ("Complete terms in LICENSE.txt",
#: "Proprietary"), keep a fetched skill private to its owner.
OPEN_LICENSES = frozenset({
    "apache-2.0", "mit", "bsd-2-clause", "bsd-3-clause", "isc", "mpl-2.0", "gpl-2.0", "gpl-3.0",
    "lgpl-2.1", "lgpl-3.0", "agpl-3.0", "cc-by-4.0", "cc-by-sa-4.0", "cc0-1.0", "unlicense",
    "0bsd", "zlib", "bsl-1.0"})


def is_open_license(value: Any) -> bool:
    """Whether a licence string is one of ``OPEN_LICENSES`` (an ``-only``/``-or-later`` suffix
    allowed). GitHub's ``NOASSERTION`` (a licence file it could not identify) is not."""
    v = str(value or "").strip().lower()
    for suffix in ("-only", "-or-later"):
        if v.endswith(suffix):
            v = v[: -len(suffix)]
    return v in OPEN_LICENSES


def license_file(files: Mapping[str, bytes]) -> str:
    """The licence file at the top of a skill's directory, or "". A licence deeper in belongs to
    what it sits beside."""
    return next((n for n in sorted(files) if "/" not in n and n.lower() in LICENSE_FILES), "")


def skill_license(files: Mapping[str, bytes]) -> str:
    """The licence a skill's own licence file states, as an SPDX id, when its text is one of the
    common open licences; "" otherwise, also for a file the host cannot identify, which may say
    "all rights reserved"."""
    name = license_file(files)
    if not name:
        return ""
    text = " ".join(files[name][:20000].decode("utf-8", "replace").lower().split())
    for spdx, signs in _LICENSE_SIGNS:
        if all(s in text for s in signs):
            return spdx
    return ""


@dataclass
class Fetched:
    repo: RepoRef
    commit: str
    license: str
    files: Dict[str, bytes] = field(default_factory=dict)

    def source(self) -> Dict[str, Any]:
        return {"kind": "github", "repo": self.repo.full_name, "path": self.repo.path,
                "ref": self.repo.ref, "commit": self.commit, "license": self.license,
                "url": self.repo.web_url(self.commit)}


def _under(files: Dict[str, bytes], prefix: str) -> Dict[str, bytes]:
    if not prefix:
        return dict(files)
    head = prefix.rstrip("/") + "/"
    return {p[len(head):]: c for p, c in files.items() if p.startswith(head)}


def candidates(paths: Any, path: str) -> List[str]:
    """The skill directories at ``path``: ``path`` itself when it holds a ``SKILL.md``, else each
    directory below it that does (nearest first, at most 50)."""
    scoped = _under({p: b"" for p in paths}, path)
    # A skill has a SKILL.md; a sandboxed tool plugin has a plugin.json (stage 121), and may have
    # both, in which case it is one plugin.
    markers = ("skill.md", "plugin.json", "agent.md")   # agent.md: a subagent definition (stage 130)
    if any(p.lower() in markers for p in scoped):
        return [path]
    found = sorted({p.rsplit("/", 1)[0] for p in scoped
                    if "/" in p and p.rsplit("/", 1)[1].lower() in markers},
                   key=lambda d: (d.count("/"), d))
    base = path.rstrip("/") + "/" if path else ""
    return [base + d for d in found][:50]


def fetch_repository(repo: RepoRef) -> Tuple[str, str, List[str], Dict[str, bytes]]:
    """``(commit, licence, every path, the files under repo.path)`` at the resolved commit."""
    commit = resolve_commit(repo)
    names, files = _members(_tarball(repo, commit), repo.path)
    return commit, repo_license(repo), names, files


def fetch_skill(repo: RepoRef) -> Fetched:
    """The files of the one skill at ``repo.path``. A directory holding several skills is refused
    with their paths, so the caller can pick one."""
    commit, license_, names, files = fetch_repository(repo)
    found = candidates(names, repo.path)
    if not found:
        where = f"/{repo.path}" if repo.path else " at its top level"
        raise NotFound(f"no SKILL.md or plugin.json in {repo.full_name}{where} at {commit[:7]}")
    if found != [repo.path]:
        raise SourceError("that directory holds several skills; choose one: " + ", ".join(found[:20]))
    own = _under(files, repo.path)
    return Fetched(RepoRef(repo.owner, repo.repo, repo.path, repo.ref), commit,
                   skill_license(own) or license_, own)


Preview = Callable[[RepoRef], Dict[str, Any]]


def preview(repo: RepoRef) -> Dict[str, Any]:
    """What a fetch would bring, without storing anything: the commit, the licence, and each skill
    directory found at the path with the host's checks on it."""
    from agent_runtime.user_skills import check

    commit, license_, names, files = fetch_repository(repo)
    rows = []
    for directory in candidates(names, repo.path):
        own = _under(files, directory)
        result = check(own)
        rows.append({"path": directory, "name": result.get("name") or "",
                     "description": result.get("description") or "", "ok": result["ok"],
                     "issues": result["issues"],
                     # The skill's own licence file, else its front matter's words, else the
                     # repository's (stage 257): the first that says anything.
                     "license": skill_license(own) or result.get("license") or license_,
                     **({"license_file": license_file(own)} if license_file(own) else {}),
                     "shareable": is_open_license(skill_license(own) or license_)
                                  or is_open_license(result.get("license")),
                     "url": RepoRef(repo.owner, repo.repo, directory).web_url(commit)})
    return {"repo": repo.full_name, "ref": repo.ref, "path": repo.path, "commit": commit,
            "license": license_, "skills": rows}


__all__ = ["Fetched", "NotFound", "RepoRef", "SourceError", "Unavailable", "candidates",
           "fetch_repository", "fetch_skill", "parse_repo", "preview", "repo_license",
           "resolve_commit"]
