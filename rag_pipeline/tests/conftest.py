"""Shared test setup. Two jobs, both about keeping the suite hermetic.

1. Pin the deployment-shaped environment before anything imports it (from prototype).

Four modules call a bare ``load_dotenv()`` (``memory_module``, ``search/semantic``,
``search/spatial``, ``api/server``). A bare call does not read "the repo's .env" — it walks
*upwards* from the calling module's directory until it finds one. From a git worktree under
``.claude/worktrees/<name>/`` that walk leaves the tree entirely and lands on the main
checkout's ``.env``: the developer's own file, whose contents track whatever was last deployed.

The failure that produced this file: those lines had grown to include
``AGENT_TOKEN_VERIFY=introspect``, ``AGENT_MODE=token`` and ``PLATFORM_TIER=dev`` while the
deployment was being switched over. Every test then ran with introspection ON, so identity
checks made real HTTPS calls to ``backend-dev.i-guide.io``, which answers 403 to an
unauthenticated caller. Thirty tests failed on assertions about their own locally-minted
tokens, and the suite went from two and a half minutes to **twenty-five**, all of it network.
Nothing in the repository had changed. The same checkout passed or failed depending on a file
outside it.

Two things happen here, at conftest import — before the test modules are imported and
therefore before any of those ``load_dotenv()`` calls run. The loader is replaced with a no-op,
so no ``.env`` is read from then on (the one ``rag_pipeline/__init__.py`` has already read is
taken back, below); and the deployment-shaped variables are given test values, so a process
that already inherited them from a shell does not carry them in either. A test that
wants different values still uses ``monkeypatch.setenv`` as usual.

2. Isolate generated state (from backend_swap's extraction work).

Extraction writes to two places under ``storage_root()`` — the generated method library and the
file-backed agent KB — and the agent's deterministic sweep reads BOTH. So any test that fakes the
other retrieval arms and asserts on the result set is really asserting "and nothing has been
ingested on this machine", which is not a property of the code.

This is not hypothetical. It has now happened twice, to five tests, from the same cause:

* ``test_sweep_adds_implied_methods`` and ``test_search_fn_unions_sweep_with_llm_harvest`` passed
  for months, then failed the moment a developer built the method library. That is what
  ``AGENT_METHOD_LIBRARY_DIR`` below is for.
* ``test_sweep_adds_implied_methods`` (again), ``test_direct_search_sweep_drops_unlisted`` and
  ``test_the_every_turn_sweep_still_never_touches_the_web`` failed the moment 45 documents landed
  in the local **KB store** — the half the first fix did not cover. Since indexing the corpus is
  the whole point of the extraction work, leaving it uncovered means the suite is scheduled to
  break on success.

Both halves are pointed at empty directories by default, so the suite depends only on the repo. A
test that WANTS either one opts in explicitly: monkeypatch
``agent_runtime.method_library.load_registry`` (see ``test_method_library_tools.py``), or set
``AGENT_METHOD_LIBRARY_DIR`` / ``AGENT_KB_STORE_DIR`` to a directory it populated itself (see
``test_fanout_order.py``).
"""
from __future__ import annotations

import os
from pathlib import Path

import dotenv
import pytest

# Neutralise the loader itself, not just its output.
#
# Pinning the variables was the first attempt and it is not enough. `test_demo_mode` calls
# `importlib.reload(api.server)`, which re-runs that module's `load_dotenv()` — and a test that
# had just `monkeypatch.delenv("AGENT_MODE")` leaves the name genuinely absent, so
# `override=False` no longer protects it and dotenv refills it with `AGENT_MODE=token` from the
# developer's file. Four demo-mode tests failed that way: they set `DEMO_MODE=true`, reloaded,
# and got `token` mode back.
#
# Any pinned value is defeated by delete-then-reload, so the loader goes instead. Tests declare
# their own environment; nothing outside the repository gets a say in what they assert.
#
# `RUN_LIVE_BACKEND_TESTS=1` opts back in. Three tests here are written to self-skip when the
# real services are unconfigured (`test_state_uniformity`, `test_spatial_routing_e2e`), and
# before this file they were running against OpenSearch and AnvilGPT for real — not because
# anyone chose that, but because the stray `.env` happened to configure them. That is worth
# keeping as a CHOICE: offline and deterministic by default, live when asked for, the same
# shape as `test_opengeodata_search`'s existing `RUN_REAL_OPEN_GEODATA_TEST=1`.
_LIVE = str(os.getenv("RUN_LIVE_BACKEND_TESTS") or "").strip().lower() in {"1", "true", "yes", "on"}

# One `.env` has been read before this line can run. `rag_pipeline/__init__.py` loads the repo
# root's `.env` by explicit path, and pytest imports that package in order to import this file,
# which lives inside it, so nothing done to the loader here comes early enough. A worktree has
# no file at that path; the main checkout does. Measured 2026-10-02 on a copy of the tree whose
# `.env` files had the main checkout's key names and sentinel values: 56 of those variables
# reached the tests, the three live tests above stopped skipping, six unit tests failed on
# assertions about values they had set themselves, and the run made 272 more network attempts
# than it does from a worktree, 206 of them to hosts the file names. So the load is taken back.
# A variable still holding the file's value came from the file, or from a shell that sourced
# it, and either way it is not a test's to rely on.
import rag_pipeline  # noqa: E402 - imported already, which is the problem described above

_REPO_DOTENV = Path(rag_pipeline.__file__).resolve().parent.parent / ".env"
if not _LIVE and _REPO_DOTENV.is_file():
    for _key, _value in dotenv.dotenv_values(_REPO_DOTENV).items():
        if _value is not None and os.environ.get(_key) == _value:
            del os.environ[_key]

# `dotenv_values` goes too: `search/opengeodata.py` and `search/opengeodata_new.py` copy the LLM
# endpoint and key variables out of `rag_pipeline/.env` with it at import. That file is untracked
# and only the main checkout has it, so leaving it would refill the keys taken back above.
if not _LIVE:
    dotenv.load_dotenv = lambda *a, **k: False   # noqa: E731 - a deliberate no-op
    dotenv.find_dotenv = lambda *a, **k: ""      # noqa: E731
    dotenv.dotenv_values = lambda *a, **k: {}    # noqa: E731

# Nor does any test reach a live service, unless it stubs one in on purpose. The code under test
# calls these four on its own, deep inside paths the tests drive for other reasons, and each
# degrades quietly when it fails: so every test passed with the network blocked, and nothing
# ever failed while they were reaching the real thing. Measured 2026-10-02 from a worktree,
# blocking and logging every attempt so that nothing was reached:
#
#   * The supervisor's web fallback runs a real DuckDuckGo search whenever a stubbed search
#     leaves it no platform evidence, then fetches the top hit: 36 requests from 4 tests, to the
#     8 engines ddgs's "auto" backend fans out to (Bing, Google, Brave, Yahoo, Yandex, Mojeek,
#     Mullvad Leta, Wikipedia). ddgs talks through primp, a Rust client, so a probe on Python's
#     `socket` module does not see those requests at all; only the page fetch after them shows.
#   * `_known_embedding_models` asks RS_EMBED_URL/api/models (localhost:8077 by default) for the
#     catalogue behind `_correct_artifact_claims`, on every synthesized answer, and caches only
#     a success: 268 connection attempts from 63 tests in 8 files.
#   * A peer built with MCP tools first asks the remote MCP server at 127.0.0.1:8000 for its tool
#     list, and keeps the answer for 60 s, so which test pays for it depends on timing. On the
#     machine this was measured on, that port was a local rs-embed webapp.
#   * With Lumen as the default provider, building a model asks Lumen how many coins are left, at
#     most once a minute (stage 390).
#
# Each is replaced with what an unreachable service produces, at the seam the module's own tests
# use: an offline provider in `web._PROVIDERS` (test_web_search.py), an empty catalogue in
# `_EMBED_MODELS_CACHE` (test_artifact_claims.py), and a failed remote listing, which
# `_make_remote_mcp_tools` turns into its local-import fallback. A test that wants one of them
# answering patches over it as usual. `RUN_LIVE_BACKEND_TESTS=1` leaves this in place: the live
# tests above use none of the four. The imports are inside the fixture so that the lines above
# and below still run before anything imports the code under test.
#
# CI's `deployment-contract` job runs this directory with only pytest, pyyaml, python-dotenv and
# networkx installed, on purpose: it reads Dockerfiles and compose, not the agent. There the
# imports below fail on a missing THIRD-PARTY package (`requests`), and code that cannot be
# imported cannot reach a service either, so there is nothing to stub. A missing module of our
# own is a real breakage and still raises.
@pytest.fixture(autouse=True)
def _no_live_services(monkeypatch):
    try:
        from agent_runtime import langchain_mcp_tools, lumen_coins
        from agent_runtime.supervisor import graph
        from rag_pipeline.search import web
    except ModuleNotFoundError as exc:
        if (exc.name or "").split(".")[0] in {"agent_runtime", "rag_pipeline", "extractors", "api"}:
            raise
        return

    def _no_search_engine(query, **_kwargs):
        raise ConnectionError("rag_pipeline/tests reaches no search engine")

    async def _no_mcp_server(url):
        raise ConnectionError(f"rag_pipeline/tests reaches no MCP server ({url})")

    for name in list(web._PROVIDERS):     # duckduckgo and the keyless APIs (stage 273)
        monkeypatch.setitem(web._PROVIDERS, name, _no_search_engine)
    monkeypatch.setattr(graph, "_EMBED_MODELS_CACHE", frozenset())
    monkeypatch.setattr(lumen_coins, "_get", lambda path: None)
    # The unreachable_services plugin probes the services once a turn (stages 143 and 403). Answered "up"
    # here, with no request, so a turn binds the tools it always did; its own tests replace this.
    from agent_runtime.plugins.packages import unreachable_services

    unreachable_services.forget()
    for service in unreachable_services.PROBES:
        monkeypatch.setitem(unreachable_services.PROBES, service, lambda: (True, ""))
    monkeypatch.setattr(langchain_mcp_tools, "_remote_mcp_list_tools_async", _no_mcp_server)


# Identity and platform wiring. `local` verification in particular is what keeps the suite
# offline: `introspect` turns every identity check into a network round trip to whichever
# platform tier the developer last pointed at.
_TEST_ENV = {
    "AGENT_TOKEN_VERIFY": "local",
    "JWT_ACCESS_TOKEN_NAME": "jwt-access-token-dev",
    # The extraction bundle is OFF by default in every deployment (agent_runtime/extraction_flag.py)
    # and ON here, so the suite exercises it. What OFF means is pinned separately, with the flag
    # monkeypatched off, in test_extraction_flag.py.
    "AGENT_EXTRACTION": "1",
}

# Variables with no safe default: a test that needs one sets it. Cleared rather than pinned,
# because the meaningful default for "what mode is this deployment in" is *unset*.
_CLEARED = (
    "AGENT_MODE",
    "DEMO_MODE",
    "AGENT_TOKEN_STRICT",
    "AGENT_MIN_ROLE",
    "AGENT_CREATE_ROLE",
    "AGENT_SHARE_ROLE",
    "AGENT_SKILLS_MODERATOR_ROLE",
    "AGENT_CHAT_API_KEY",
    "AGENT_DEV_USER",   # the shared dev profile (stage 126): a dev .env must not give tests an owner
    # The deployment's plugin profile (stage 153): a dev shell's choice must not change which
    # plugins every test resolves.
    "AGENT_PROFILE",
    "AGENT_CONVERSATION_LOG",   # stage 135: a dev .env must not make every test write a log
    "PLATFORM_TIER",
    "PLATFORM_SIGNIN_URL",
    "PLATFORM_REFRESH_URL",
    "PLATFORM_CHECK_TOKENS_URL",
    # Which model client builds the chat models (stage 88). Several tests intercept the openai
    # SDK, which only the default client goes through: with AGENT_MODEL_CLIENT=own inherited from
    # a shell, those calls left the machine with the tests' fake keys. test_model_client.py sets
    # it where it means to.
    "AGENT_MODEL_CLIENT",
    # Which loop runs the code peer (stage 94). The suite's peer tests pin the create_agent
    # graph; test_code_loop.py sets it where it means to.
    "AGENT_CODE_LOOP",
    # The gateway's switches (G1, G2): each moves calls onto a service that is not running here.
    # test_model_proxy.py and test_gateway_egress.py set them where they mean to.
    "AGENT_MODEL_PROXY_URL",
    "AGENT_MODEL_PROXY_TOKEN",
    "AGENT_GATEWAY_TOKEN",
    "AGENT_GATEWAY_STORAGE",
    "AGENT_GATEWAY_CHECKS",
    "AGENT_GATEWAY_SIGNIN",
    "AGENT_GATEWAY_NO_SECRETS",
    "AGENT_SEARCH_PROXY_INDICES",
    "AGENT_CODE_RUNS_DIR",
    "AGENT_CODE_EXEC_SERVICE_URL",
    "AGENT_CODE_EXEC_EGRESS",
)

for _name in ([] if _LIVE else _CLEARED):
    os.environ.pop(_name, None)
    # Pinned to empty rather than left absent: `load_dotenv(override=False)` fills anything
    # unset, so popping alone would let the outer file put it straight back. Every reader in
    # this repo treats "" as unset (`os.getenv(...) or default`), which is why this is safe.
    os.environ[_name] = ""

if not _LIVE:
    os.environ.update(_TEST_ENV)




@pytest.fixture(autouse=True)
def _restore_warnings_warn(monkeypatch):
    """The invariant gate's prologue wraps ``warnings.warn`` to see geographic metric operations
    (sandbox_verify.install_operation_tracker). In the sandbox that lasts one process; a test
    that execs the prologue in-process must not hand the wrapper to every later test."""
    import warnings

    monkeypatch.setattr(warnings, "warn", warnings.warn)


@pytest.fixture(autouse=True)
def _isolate_generated_state(tmp_path_factory, monkeypatch):
    """Point the method library, the local agent KB and the Overpass cache at empty per-test
    directories, and let no test's notes on a tool stand for the next one's."""
    from agent_runtime import lineage

    # What the code bridge says about its hosts is registered for the whole process (stage 56).
    monkeypatch.setattr(lineage, "_TOOL_NOTES", {})
    monkeypatch.setenv("AGENT_METHOD_LIBRARY_DIR",
                       str(tmp_path_factory.mktemp("empty_method_library")))
    monkeypatch.setenv("AGENT_KB_STORE_DIR", str(tmp_path_factory.mktemp("empty_agent_kb")))
    # Stage 70: Overpass keeps every good answer and serves it when the mirrors fail. Shared
    # across tests, one test's answer would rescue another's simulated outage; in the home
    # cache, a test's fake answer would be served to the developer's real agent.
    monkeypatch.setenv("OVERPASS_CACHE_DIR", str(tmp_path_factory.mktemp("overpass_cache")))
    monkeypatch.delenv("OVERPASS_CACHE_TTL_S", raising=False)
    monkeypatch.delenv("OVERPASS_CACHE", raising=False)
    yield
