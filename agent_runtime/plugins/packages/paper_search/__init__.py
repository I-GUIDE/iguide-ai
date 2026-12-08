"""Find papers by title or topic, with their DOIs (architecture stage 275).

Create mode reads a paper by its DOI (stage 272), and a user usually knows a paper's title, not its
DOI. The web search returns pages, and a page about a paper is seldom the paper's record. This
plugin binds one tool, ``paper_search``, that asks a scholarly index for works matching a title or
topic and returns each one's DOI, year, authors, venue, citation count and whether an open copy is
known.

- **OpenAlex** (``api.openalex.org/works``) answers first. It needs no key, and measured on
  2026-12-05 it answered in 0.6 s with the three papers a hydrologist would name for "deep learning
  rainfall-runoff model ungauged basins".
- **Crossref** (``api.crossref.org/works``) answers when OpenAlex fails or finds nothing. It also
  needs no key; on the same query it took 2.6 s and ranked two versions of one preprint first.

The two indexes and the idea of asking them come from dsh-free-search's ``domain_engines.js``
(https://github.com/dddmuc/dsh-free-search, MIT). Requests carry a generic User-Agent and no
contact address: AGENTS.md keeps a user's details out of requests to outside services, and both
indexes answer an anonymous caller.

It is a Market built-in (``offer="install"``), so it is in nobody's turn until they install it in
the Tools tab. It is offered only where the deployment reads papers by DOI (``AGENT_PAPER_DOI=1``,
stage 272), the route it serves. A Market built-in whose gate is open puts a line in every turn's
prompt saying it can be installed, so with no gate this plugin would have changed the prompt of
every default turn; behind the flag, a deployment without it is unchanged.
"""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from agent_runtime.plugins.manifest import BOTH, Plugin

OPENALEX_URL = "https://api.openalex.org/works"
CROSSREF_URL = "https://api.crossref.org/works"
USER_AGENT = "iguide-agent paper_search"
TIMEOUT_S = 20
MAX_LIMIT = 10
ABSTRACT_CHARS = 300
_OPENALEX_FIELDS = ("id,doi,title,publication_year,authorships,primary_location,open_access,"
                    "cited_by_count,best_oa_location,abstract_inverted_index")


class IndexFailure(RuntimeError):
    """One index's failure, said in a line the model can read."""


def _get(url: str, params: Dict[str, Any]) -> Dict[str, Any]:
    import requests

    host = url.split("/")[2]
    try:
        resp = requests.get(url, params=params, timeout=TIMEOUT_S, headers={"User-Agent": USER_AGENT})
    except Exception as exc:  # noqa: BLE001 - a network failure is the next index's turn
        raise IndexFailure(f"{host} could not be reached ({type(exc).__name__})") from None
    if resp.status_code != 200:
        raise IndexFailure(f"{host} answered HTTP {resp.status_code}")
    try:
        return resp.json()
    except ValueError:
        raise IndexFailure(f"{host} did not answer JSON") from None


def bare_doi(value: Any) -> str:
    """``10.x/y`` from a DOI or a doi.org address; lower case, as DOIs compare."""
    text = str(value or "").strip()
    for prefix in ("https://doi.org/", "http://doi.org/", "https://dx.doi.org/", "doi:"):
        if text.lower().startswith(prefix):
            text = text[len(prefix):]
    return text.lower() if text.startswith("10.") else ""


def _authors(names: List[str]) -> str:
    names = [n for n in names if n]
    return ", ".join(names[:3]) + (" et al." if len(names) > 3 else "")


def _abstract(inverted: Optional[Dict[str, List[int]]]) -> str:
    """OpenAlex keeps an abstract as word -> positions; put the words back in order."""
    if not isinstance(inverted, dict):
        return ""
    at = {pos: word for word, positions in inverted.items() for pos in positions or []}
    text = " ".join(at[i] for i in sorted(at))
    return text[:ABSTRACT_CHARS] + ("…" if len(text) > ABSTRACT_CHARS else "")


def search_openalex(query: str, limit: int) -> List[Dict[str, Any]]:
    data = _get(OPENALEX_URL, {"search": query, "per-page": limit, "select": _OPENALEX_FIELDS})
    out = []
    for work in data.get("results") or []:
        if not isinstance(work, dict) or not work.get("title"):
            continue
        oa = work.get("open_access") or {}
        best = work.get("best_oa_location") or {}
        venue = ((work.get("primary_location") or {}).get("source") or {}).get("display_name")
        paper = {"title": work["title"], "year": work.get("publication_year"),
                 "doi": bare_doi(work.get("doi")),
                 "authors": _authors([((a or {}).get("author") or {}).get("display_name")
                                      for a in work.get("authorships") or []]),
                 "venue": venue or "", "cited_by": work.get("cited_by_count"),
                 "open_access": bool(oa.get("is_oa")),
                 "open_copy": best.get("pdf_url") or oa.get("oa_url") or "",
                 "license": best.get("license") or "",
                 "abstract": _abstract(work.get("abstract_inverted_index"))}
        out.append({k: v for k, v in paper.items() if v not in ("", None)})
    return out


def search_crossref(query: str, limit: int) -> List[Dict[str, Any]]:
    data = _get(CROSSREF_URL, {"query.bibliographic": query, "rows": limit,
                               "select": "DOI,title,issued,author,container-title,is-referenced-by-count"})
    out = []
    for item in (data.get("message") or {}).get("items") or []:
        title = (item.get("title") or [""])[0] if isinstance(item, dict) else ""
        if not title:
            continue
        year = (((item.get("issued") or {}).get("date-parts") or [[None]])[0] or [None])[0]
        paper = {"title": title, "year": year, "doi": bare_doi(item.get("DOI")),
                 "authors": _authors([" ".join(p for p in (a.get("given"), a.get("family")) if p)
                                      for a in item.get("author") or [] if isinstance(a, dict)]),
                 "venue": (item.get("container-title") or [""])[0],
                 "cited_by": item.get("is-referenced-by-count")}
        out.append({k: v for k, v in paper.items() if v not in ("", None)})
    return out


INDEXES = (("openalex", search_openalex), ("crossref", search_crossref))


def paper_search(query: str, limit: int = 5) -> str:
    """Find papers by title or topic in OpenAlex, then Crossref; each with its DOI."""
    query = " ".join(str(query or "").split())
    if not query:
        return json.dumps({"ok": False, "error": "give a title, or words from one, or a topic"})
    limit = max(1, min(int(limit or 5), MAX_LIMIT))
    tried: List[str] = []
    for name, search in INDEXES:
        try:
            papers = search(query, limit)
        except IndexFailure as exc:
            tried.append(f"{name}: {exc}")
            continue
        if papers:
            out: Dict[str, Any] = {"ok": True, "index": name, "count": len(papers), "papers": papers}
            if tried:
                out["fallback"] = tried
            return json.dumps(out, ensure_ascii=False)
        tried.append(f"{name}: no works matched")
    return json.dumps({"ok": False, "error": "no paper found: " + "; ".join(tried)
                       + ". Try fewer or different words, or the exact title"})


def _tools(ctx: Any) -> List[Any]:
    from langchain_core.tools import StructuredTool

    from agent_runtime.tool_args import accept_null_defaults

    return [StructuredTool.from_function(
        func=accept_null_defaults(paper_search), name="paper_search",
        description="Find published papers by title or topic in OpenAlex (Crossref if it finds "
                    "none). Returns each paper's DOI, year, authors, venue, citation count, and "
                    "whether an open copy is known. limit: 1 to 10, default 5.",
    )]


def _when(ctx: Any) -> bool:
    from agent_runtime.paper_sources import doi_enabled

    return doi_enabled()



def _describe(tool, args, name):
    """Stage 322."""
    from agent_runtime import tool_phrases as phrases

    return phrases.join("Searching papers for", phrases.quote(args.get("query"))) if tool == "paper_search" else None


PLUGIN = Plugin(
    id="paper_search", peers=BOTH, order=101, tools=_tools, when=_when, offer="install", describe=_describe,
    about="finds published papers by title or topic in OpenAlex and Crossref, with their DOIs",
    enabled_by="the deployment reads papers by DOI (AGENT_PAPER_DOI=1)",
)
