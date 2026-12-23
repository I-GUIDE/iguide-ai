"""Put a platform dataset's bytes where the sandbox can read them — agent-side.

Extraction generates 44 dataset loaders shaped ``def load_x(staged_path)``, and until now nothing
could give them a ``staged_path``: the only staging that existed resolved a user-uploaded
``file_id``. So an entire element type was readable and not runnable — the agent could describe a
dataset's schema and could not open the file.

**Why this runs agent-side and not in the sandbox.** The sandbox runs ``--network none``, and that
is a security property rather than a limitation to work around. MinIO keys, the OpenSearch
credentials and the platform's private subnet all live in the agent process; putting a fetch
inside the container would mean putting credentials inside it too. So the fetch happens here, and
only the resulting BYTES land in the workspace that is bind-mounted at ``/work``. The container
gains a file and learns nothing about where it came from or how to get another.

**Provenance is the same mechanism, not an extra one.** Every staged file appends a line to
``inputs.jsonl`` in the workspace — origin, sha256, size, content type, fetch time. That file is
what makes a run re-executable: ``scripts/rerun_artifact.py`` can re-stage by recorded hash and
verify it got the same bytes.

The URL comes from a model, so ``_assert_fetchable`` is the load-bearing function in this module.
An agent that can be steered into fetching ``http://169.254.169.254/`` or ``http://10.0.147.52:7687``
is a credential-exfiltration path with extra steps.
"""

from __future__ import annotations

import json
import logging
import os
import re
import socket
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple
from urllib.parse import urljoin, urlparse

logger = logging.getLogger(__name__)

INPUTS_DIRNAME = "inputs"
MANIFEST_NAME = "inputs.jsonl"

# The container path the sandbox sees. The conversation's durable workspace is carried into /work
# at the start of every run, so a file written to <workspace>/inputs/x.csv is /work/inputs/x.csv
# inside — and that is the string a generated loader needs, not the host path.
CONTAINER_WORK = "/work"

#: Set ``AGENT_STAGING_ALLOW_PRIVATE=1`` to permit private-range hosts. Off by default, and it
#: should stay off anywhere the agent holds credentials.
_ALLOW_PRIVATE_ENV = "AGENT_STAGING_ALLOW_PRIVATE"

_SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")

#: A link to a dataset often goes through a DOI and one or two landing addresses first.
MAX_REDIRECTS = 10
#: Seconds for a whole download, inside the time limit that every tool call has.
DEADLINE_S = 240
#: What may be loaded from the platform's own object store, in MB: as much as somebody may attach.
MAX_OBJECT_MB = 500


class StagingError(RuntimeError):
    """A staging request that was refused or failed, with a machine-readable ``kind``."""

    def __init__(self, message: str, *, kind: str = "error"):
        super().__init__(message)
        self.kind = kind


def _allow_private() -> bool:
    return str(os.getenv(_ALLOW_PRIVATE_ENV, "")).strip().lower() in {"1", "true", "yes"}


def _addresses_for(host: str) -> List[str]:
    try:
        return sorted({info[4][0] for info in socket.getaddrinfo(host, None)})
    except OSError as exc:
        raise StagingError(f"could not resolve host {host!r}: {exc}", kind="unresolvable") from exc


def _assert_fetchable(url: str) -> str:
    """Refuse anything that is not a public http(s) resource. Returns the URL unchanged.

    The URL is chosen by a language model, and this process holds MinIO keys, OpenSearch
    credentials and a route into the platform's private subnet. Every rejection below is a real
    reachable target from here, not a hypothetical:

    * ``file://`` / ``gs://`` / other schemes — read the agent's own disk;
    * ``169.254.169.254`` — the cloud metadata service, which hands out instance credentials;
    * ``127.0.0.1`` / ``::1`` — the agent's own API, which is what this tool would be used to
      attack from the inside;
    * ``10.0.147.52:7687`` — the platform's Neo4j, on the private subnet this host can reach.

    Resolution happens BEFORE the fetch and every returned address must pass, because a hostname
    that resolves to a public address for one lookup and a private one for the next is the whole
    trick behind DNS rebinding. ``_open`` asks this for each address that it is sent on to.
    """
    parsed = urlparse(str(url or "").strip())
    if parsed.scheme not in ("http", "https"):
        raise StagingError(
            f"only http(s) URLs can be staged, not {parsed.scheme or 'a bare path'!r}",
            kind="scheme")
    if not parsed.hostname:
        raise StagingError("the URL has no host", kind="scheme")
    if _allow_private():
        return url

    addresses = _addresses_for(parsed.hostname)
    for address in addresses:
        _assert_address(parsed.hostname, address)
    hosts, own = _own_services()
    if parsed.hostname.lower().rstrip(".") in hosts or own.intersection(addresses):
        raise StagingError(f"refusing to stage from {parsed.hostname!r}: it is one of this deployment's own services",
                           kind="blocked")
    return url


def _assert_address(host: str, address: str) -> None:
    """Refuse an address that is not public, by the rule that every way out of the deployment has."""
    from agent_runtime.public_data_tools import public_address

    if not public_address(address):
        raise StagingError(
            f"refusing to stage from {host!r}: it resolves to {address}, which is "
            f"a private, loopback or link-local address. This agent can reach the platform's "
            f"internal services and its own API, so fetching one on request would be a "
            f"credential-exfiltration path. Set {_ALLOW_PRIVATE_ENV}=1 only in an environment "
            f"holding no credentials.", kind="blocked")


def _own_services() -> Tuple[Set[str], Set[str]]:
    """``(hosts, addresses)`` of what this deployment itself runs, some of it on public addresses. Not the object
    store: elements link to their files there, and without a key it gives only what is public."""
    from rag_pipeline.search.web_fetch import internal_targets

    hosts, addresses = internal_targets()
    store = str(os.getenv("MINIO_ENDPOINT") or "")
    if store:
        name = (urlparse(store if "//" in store else "//" + store).hostname or "").lower()
        try:
            behind = _addresses_for(name)
        except StagingError:
            behind = []
        return set(hosts) - {name}, set(addresses) - {name, *behind}
    return set(hosts), set(addresses)


def _open(url: str) -> Any:
    """The answer to a GET of ``url``. It follows redirects itself, because the next address has to pass the same
    check as the first, and looks where the connection really went (stage 401)."""
    from extractors.sources import SourceError
    from rag_pipeline.search import web_fetch

    session = web_fetch.fetch_session()
    session.headers.update({"User-Agent": "I-GUIDE-agent/1.0 (+https://platform.i-guide.io)"})
    try:
        for _ in range(MAX_REDIRECTS + 1):
            _assert_fetchable(url)
            answer = session.get(url, stream=True, allow_redirects=False, timeout=60)
            peer = web_fetch._peer_address(answer)
            if peer and not _allow_private():
                _assert_address(urlparse(url).hostname or "", peer)
            to = answer.headers.get("Location") if answer.status_code in (301, 302, 303, 307, 308) else None
            if not to:
                return answer
            answer.close()
            url = urljoin(url, to)
    except StagingError as exc:
        raise SourceError(str(exc), kind=exc.kind) from exc
    raise SourceError(f"the link leads through more than {MAX_REDIRECTS} other addresses", kind="network")


def _within_time() -> Callable[[], None]:
    """Called for each part of a download: ends it when the turn was stopped, or when it takes too long."""
    from agent_runtime import turn_control
    from extractors.sources import SourceError

    until = time.monotonic() + DEADLINE_S

    def look() -> None:
        turn_control.raise_if_cancelled()
        if time.monotonic() > until:
            raise SourceError(f"the download took longer than {DEADLINE_S} s", kind="too_slow")

    return look


def safe_filename(name: str, *, fallback: str = "input.bin") -> str:
    """A plain filename that cannot escape the inputs directory.

    Path separators, ``..`` and every other unexpected character are replaced rather than
    rejected, because the name usually comes from a URL and being strict here would fail on
    ordinary files for no safety gain. Containment is asserted again after joining.
    """
    base = os.path.basename(str(name or "").strip().split("?")[0].split("#")[0])
    cleaned = _SAFE_NAME.sub("_", base).strip("._") or fallback
    return cleaned[:120]


def _workspace(session_id: str) -> Path:
    """The conversation's durable workspace: what the next sandbox run carries into /work.

    Staging anywhere else would put the bytes on the host and nowhere in the container, which
    surfaces inside a sandbox with no network as a bare "file not found".
    """
    from agent_runtime.code_execution import session_workspace_dir

    path = session_workspace_dir(session_id)
    if path is None:
        raise StagingError("no code-execution workspace is available for this conversation "
                           "(no session id, or the work root is not writable)",
                           kind="no_workspace")
    return path


def inputs_dir(session_id: str) -> Path:
    path = _workspace(session_id) / INPUTS_DIRNAME
    path.mkdir(parents=True, exist_ok=True)
    return path


def _destination(session_id: str, filename: str) -> Path:
    directory = inputs_dir(session_id)
    target = (directory / safe_filename(filename)).resolve()
    if target.parent != directory.resolve():
        raise StagingError("the destination escapes the inputs directory", kind="unsafe_path")
    return target


def _free_name(session_id: str, name: str, origin: str) -> str:
    """``name``, or ``name-2`` where a file from somewhere else has that name. Many links end alike (every ArcGIS
    layer's in ``query``), and code that opened the first file would find the second one's data in it."""
    name = safe_filename(name)
    came_from = {row.get("filename"): row.get("origin") for row in staged_inputs(session_id) if isinstance(row, dict)}
    directory, (stem, ending) = inputs_dir(session_id), os.path.splitext(name)
    n = 1
    while (came_from[name] != origin if name in came_from else (directory / name).exists()):
        n += 1
        name = f"{stem}-{n}{ending}"
    return name


def _failed(exc: Any) -> StagingError:
    """A failed download in words, with the way on where there is one."""
    kind = getattr(exc, "kind", "error")
    more = " Ask the user to download the file and attach it here." if kind == "too_large" else ""
    return StagingError(f"{exc}.{more}" if more else str(exc), kind=kind)


def _container_path(session_id: str, target: Path) -> str:
    """Where the staged file appears INSIDE the sandbox."""
    return f"{CONTAINER_WORK}/{INPUTS_DIRNAME}/{target.name}"


def record_input(session_id: str, entry: Dict[str, Any]) -> None:
    """Append one provenance line to the session's ``inputs.jsonl``.

    Append-only and one JSON object per line, so a partially-written run still yields every input
    that completed — a re-run needs to know what it HAD, not only what a tidy final state says.
    """
    try:
        manifest = _workspace(session_id) / MANIFEST_NAME
        with open(manifest, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, default=str) + "\n")
    except (OSError, StagingError) as exc:                  # pragma: no cover - defensive
        logger.warning("could not record staged input for %s: %s", session_id, exc)


def staged_inputs(session_id: str) -> List[Dict[str, Any]]:
    """Everything staged into this session so far, oldest first."""
    try:
        manifest = _workspace(session_id) / MANIFEST_NAME
    except StagingError:
        return []
    if not manifest.is_file():
        return []
    out: List[Dict[str, Any]] = []
    for line in manifest.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def _staged_result(session_id: str, target: Path, source: Any, origin: str) -> Dict[str, Any]:
    entry = {
        "staged_path": _container_path(session_id, target),
        "host_path": str(target),
        "filename": target.name,
        "origin": origin,
        "bytes": getattr(source, "bytes", None),
        "sha256": getattr(source, "sha256", ""),
        "content_type": getattr(source, "content_type", ""),
        "fetched_at": getattr(source, "fetched_at", ""),
        "backend": getattr(source, "backend", ""),
    }
    record_input(session_id, entry)
    # Its lineage (stage 56): where it came from, and the name a run opens it by.
    from agent_runtime import lineage

    if str(origin).startswith("http"):
        lineage.record_source(url=str(origin))
    lineage.record_workspace_file(target.name, f"ws:{target.name}")
    return entry


def stage_url(url: str, session_id: str, *, filename: str = "") -> Dict[str, Any]:
    """Fetch a public http(s) URL into the session workspace. Returns the provenance entry."""
    from extractors.sources import SourceError, fetch_url

    _assert_fetchable(url)
    name = filename or _free_name(session_id, os.path.basename(urlparse(url).path) or "input.bin", url)
    target = _destination(session_id, name)
    try:
        source = fetch_url(url, target, element_id=session_id, open_url=_open, each=_within_time())
    except SourceError as exc:
        raise _failed(exc) from exc
    return _staged_result(session_id, Path(source.local_path), source, url)


def stage_object(bucket: str, key: str, session_id: str, *,
                 filename: str = "") -> Dict[str, Any]:
    """Fetch a MinIO/S3 object into the session workspace.

    The credentials used here stay in this process. Only the bytes cross into the container.
    """
    from extractors.sources import SourceError, fetch_object

    if not str(bucket or "").strip() or not str(key or "").strip():
        raise StagingError("both a bucket and a key are required", kind="bad_request")
    target = _destination(session_id, filename or _free_name(session_id, os.path.basename(key) or "object.bin",
                                                             f"{bucket}/{key}"))
    try:
        source = fetch_object(bucket, key, target, element_id=session_id, max_bytes=MAX_OBJECT_MB * 1_000_000)
    except SourceError as exc:
        raise _failed(exc) from exc
    return _staged_result(session_id, Path(source.local_path), source, f"{bucket}/{key}")


def stage_element(element_id: str, session_id: str, *, metadata: Optional[Dict] = None,
                  filename: str = "") -> Dict[str, Any]:
    """Stage the file a PLATFORM ELEMENT points at, by its id.

    This is the one that closes the loop the rest of the extraction work opened: a dataset element
    surfaced by search carries a generated loader whose only parameter is a staged path, and this
    is what produces that path. The link field is resolved through ``sources.source_link``, which
    knows both of the platform's naming vocabularies — the graph's ``external_link`` and the REST
    API's type-suffixed ``external-link-publication`` and friends.
    """
    from extractors.sources import source_link

    record = metadata
    if record is None:
        record = _element_metadata(element_id)
    if not record:
        raise StagingError(f"no platform record found for element {element_id!r}",
                           kind="not_found")

    bucket = str(record.get("bucket") or "").strip()
    key = str(record.get("key") or "").strip()
    if bucket and key:
        return stage_object(bucket, key, session_id, filename=filename)

    url = source_link(record)
    if not url:
        raise StagingError(
            f"element {element_id!r} records no direct file link. It may be a portal pointer "
            f"rather than a deposited dataset, in which case there is no file to stage.",
            kind="no_source")
    return stage_url(url, session_id, filename=filename)


_FULL_ID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)
_SHORT_ID = re.compile(r"^[0-9a-f]{6,12}$", re.I)
_id_index: Dict[str, str] = {}


def _element_index() -> Dict[str, str]:
    """Map of 8-character id prefix -> full platform UUID, fetched once per process.

    Built lazily and only when a short id actually arrives, so the common path — a caller that
    already has the full id — costs nothing.
    """
    global _id_index
    if _id_index:
        return _id_index
    try:
        import requests

        from agent_runtime.platform_endpoints import backend_url

        # The SEARCH tier's backend: these ids came out of that tier's knowledge base.
        backend = backend_url()
        # `size`, not `limit`: `limit` is accepted and ignored, returning the default page of 10,
        # which would silently resolve only the first ten elements on the platform.
        resp = requests.get(f"{backend}/api/elements", params={"size": 2000}, timeout=60)
        if resp.status_code == 200:
            for element in (resp.json() or {}).get("elements") or []:
                full = str(element.get("id") or "")
                if full:
                    _id_index.setdefault(full[:8].lower(), full)
    except Exception:
        pass
    return _id_index


def resolve_element_id(element_id: str) -> str:
    """Accept the 8-character id the rest of this system uses, not only the full UUID.

    The short id is the canonical form everywhere in extraction — `doc_ids`, the method-library
    registry, the Postgres record and every `provenance.element_id` — because that is what the
    ingest pipeline stores. The REST endpoint takes only the full UUID, so `/api/elements/265e6957`
    404s and staging reported "no platform record found".

    That is not a cosmetic mismatch. The knowledge base emits, at the point of use, `FIRST call
    stage_element("265e6957") to obtain staged_path` — the id it holds is the short one — so the
    KB was steering the agent into a call that could never succeed. Measured: on a two-dataset
    proximity problem the agent spent 2h07m and 21 KB tool calls following that instruction and
    returned no answer, while the same agent with the KB ablated staged the files and answered
    correctly in 15 minutes.
    """
    candidate = (element_id or "").strip()
    if not candidate or _FULL_ID.match(candidate):
        return candidate
    if not _SHORT_ID.match(candidate):
        return candidate
    return _element_index().get(candidate[:8].lower(), candidate)


def _element_metadata(element_id: str) -> Dict[str, Any]:
    """The platform's record for an element, from the public REST API.

    Not the graph: ``platform_graph`` exposes ``elements(type)`` for listing and has no
    single-element getter, and the REST endpoint needs no credentials — which matters because this
    runs on every staging request, including in environments with no Neo4j tunnel.
    """
    try:
        import requests

        from agent_runtime.platform_endpoints import backend_url

        backend = backend_url()
        resp = requests.get(f"{backend}/api/elements/{resolve_element_id(element_id)}", timeout=30)
        if resp.status_code == 200 and isinstance(resp.json(), dict):
            return resp.json()
    except Exception:
        pass
    return {}


__all__ = ["stage_url", "stage_object", "stage_element", "staged_inputs", "record_input",
           "resolve_element_id",
           "inputs_dir", "safe_filename", "StagingError", "MANIFEST_NAME", "INPUTS_DIRNAME"]
