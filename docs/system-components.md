# The system's components, and why the gateway is separate from the agent

**Part 1 is what exists** on the branch `dsh`, checked against the tree on 2026-12-23 (stage 377 of
[agent-architecture-changes.md](agent-architecture-changes.md)). The deployment is behind it. The three extraction rows say what
was true on the VM on 2026-10-10.

**Part 2 is why the gateway was split from the agent.** It was written on 2026-10-03 as a proposal, and it has been built since. Read it
before you move anything across that boundary: its reasons and its traps still hold. A table at its start says where each piece is now.

---

## Part 1 — What the system is made of

| Layer | What it is |
| --- | --- |
| **Page** | `map-ui-prototype/` (React 18): a chat page with named slots (`src/shell/`), which page plugins fill (`src/plugins/`). The map is one of them (MapLibre 6.11 with deck.gl 9.4 drawn *interleaved*, react-map-gl 8), as are notebooks, Tools, Workflows and admin mode. The page reads a turn's events as they come, keeps a copy of each conversation in IndexedDB, and signs the user in. Analyses arrive as map layers, not as text to interpret. The Downloads panel is put together **in the page** from whatever the stream carries (`collectDownloads`), so a tool's result shape is its contract with that panel. |
| **Gateway** | `gateway/`: what stands between the page and the agent, each service behind a flag. The front signs the caller in, forwards the turn, answers for stored conversations and files, and corrects an answer that its own records contradict. Its proxies hold the credentials for models and knowledge search, and fetch from the web for the agent. A service starts the containers, so that the agent needs no Docker socket. Without the gateway the agent does all of this itself. [AGENTS.md](../AGENTS.md#the-gateway) has what to know about each. |
| **HTTP surface** | `api/server.py` and the route files beside it: chat, upload and download (an upload is stamped with the conversation that made it), conversations, traces, the model list, the page's settings, users' skills and tools, admin mode, and the internal route that the gateway's front calls. Who the caller is and what a request means are decided in `gateway/signin.py` and `gateway/request_contract.py`, which the agent imports. |
| **Agent runtime** | `agent_runtime/`. A turn is one loop with one context and one list of tools (`single_loop.py`, `code_loop.py`), the default since stage 167. It runs inside the supervisor's graph (`supervisor/graph.py`), whose checks look at the answer afterwards. The older search, analyze and code peers can still be selected (`AGENT_LOOP=peers`) and are frozen. Beside them: `executor_factory` (the model clients, and the one path of every tool call), `turn_log` (what a turn did), `conversation_log` (what a conversation needs to go on), `fork_safe` (starts child processes without forking the agent). |
| **Tools** | Plugins (`agent_runtime/plugins/`). A plugin's manifest says what it binds, when it is on, and what the host has to know about each of its tools. Built-in ones are in `builtin.py` and `packages/`. Ask `GET /agent/plugins` which there are and which are on, rather than trusting a count here. Users add skills, tools, subagents and workflows of their own. Others get one through a link that its owner gives them, or from the shared list once a moderator has approved it (stage 367). |
| **Sandbox** | Docker containers without a network, for everything whose code nobody has reviewed: a run of code, a notebook's kernel, a user's own tool, the checks of admin mode. QGIS has one too. Each works on copies: the conversation's folder is on the host, for 72 hours after its last use (`AGENT_CODE_EXEC_WS_TTL_HOURS`), and is never mounted in a container. Code that needs a network runs on its user's JupyterHub (stage 368). The agent's own children start through `fork_safe`: on macOS a long-lived agent cannot `fork()` once PROJ has read its database, and every child it started died of SIGSEGV before `exec`. |
| **Storage** | OpenSearch (`chat_memory`, `chat_traces`, the KB index), the file-store volume (files, conversation logs, users' skills and tools, turns' events, admin runs), code workspaces, browser IndexedDB, the agent's Postgres KB record (`agent-db`) and the method library directory. For operations, also the host journal and the watchdog's incident bundles. See [persistent-state.md](persistent-state.md). |
| **Extraction pipeline** | `extractors/` turns a knowledge element (notebook, code, dataset, publication) into searchable blocks, method units and specs, and into an importable method library. Its contract is [`extractors/EXTRACTOR_DESIGN.md`](../extractors/EXTRACTOR_DESIGN.md), and its history is DEVLOG M8.1–M8.71. There are two entry points, the `extractors.cli` command line and `metadata-extraction-server/minio_webhook.py`. The webhook accepts `POST /ingest` (form submissions) and `POST /webhook` (legacy MinIO events). Either way it writes the KB through the OpenSearch emitter and also writes the library files. The emitter writes to the local JSON store unless `AGENT_KB_BACKEND=opensearch`, in which case it writes to the `iguide_agent_*` indices. It never writes to Postgres. **Not deployed (2026-10-10):** the `metadata-extraction-server` container (compose profile `ingestion`, port 5001) exited seven weeks earlier. Its image was built on 2026-04-27, before the merge, and no one has started it since. So nothing new is extracted on the VM. If it is started, its port publishes on every interface, unlike the rest of the stack. The compose comment explains why and says to decide that before starting it. |
| **Agent KB** | What the agent searches for extracted content (`agent_kb_search`, `get_kb_block`, `kb_method_search`, `get_method_contract`). There are three backends: the local JSON store (the default), the `iguide_agent_*` indices on the prod OpenSearch cluster (`AGENT_KB_BACKEND=opensearch`), and Postgres (`AGENT_KB_DB=1`), which `agent_kb_search` checks first. **Running (2026-10-10):** `agent-db`, pgvector on pg17 under profile `extraction`, loopback port 5544, up since 2026-10-08. It serves `agent_kb_search` and the method tools from a static copy of 543 elements whose newest row dates from 2026-08-29, and nothing writes to it. `get_kb_block` read OpenSearch then, and follows the search's order since stage 51. See [persistent-state.md §6](persistent-state.md#6-the-agents-knowledge-base-record--postgres). |
| **Extraction bundle** | What `AGENT_EXTRACTION=1` exposes to the agent (`agent_runtime/extraction_flag.py`): the method-library tools, the staging tools (`stage_element`, `stage_url`, `list_staged_inputs`), the read-only library mount in the sandbox, the invariant gate, run artifacts, the sweep's method-library arm and per-turn KB join, and every prompt clause that mentions them. **On (2026-10-10):** `.env` names `docker-compose.extraction.yml` in `COMPOSE_FILE`, and that override sets the flag inside agent-api and mounts the library. The flag is not in `.env` itself, so read it inside the container (`docker compose exec agent-api env`), not from `.env`. |
| **External services** | LLM providers (OpenAI, AnvilGPT, NCSA Lumen, Anthropic), rs-embed (Earth Engine through a service account), the platform backend, the platform's JupyterHub, the platform Neo4j, Census TIGERweb (named boundaries), Nominatim (geocoding), OSM/Overpass, USGS 3DEP, public data hosts on an allowlist, and web search. |
| **Configuration** | `deployment_mode` — `dev`, `demo`, `token`, `local`. `local` adds one guarantee to `dev`: the process writes **nothing** to a shared store. It is unrelated to the map UI's *mock* mode, which also calls itself "local". `AGENT_PROFILE` — a release's rules in one file under `deploy/profiles/`: which plugins it has, who may do what, and its limits. `platform_endpoints` — `PLATFORM_TIER` owns every per-tier value in `_TIERS` (hosts, cluster, redirect id); `SEARCH_TIER` picks the knowledge base separately. `identity` — the platform's token, checked with its secret or by the platform's backend (`AGENT_TOKEN_VERIFY`). |
| **Build and CI** | Every image installs through `constraints.txt`, the deployed image's own `pip freeze`, so a rebuild reproduces what runs rather than that day's newest. `.github/workflows/verify.yml` runs on every pull request: all Python tests under those versions (Linux, Python 3.11), none of which may try to reach another machine, and the page's types, its checks and the page in a browser (Stage 390). |
| **Operations** | Containers log through compose's `journald` driver to the host journal, so a recreate no longer deletes the logs. `deploy/update.py` starts a new version once no turn is under way (Stage 380). `deploy/agent-watchdog.sh`, a systemd timer, restarts a container that has been unhealthy for ten minutes — after capturing an incident bundle, because the restart destroys the state that explains the failure. Health checks assert the status code. Every port the stack publishes binds `127.0.0.1` (Stage 31): nginx on the host reaches the gateway's front or agent-api, and the services reach each other by name inside the compose network. |

---

## Part 2 — Why the gateway is separate *(written 2026-10-03, built since)*

| Proposed below | Where it is now |
| --- | --- |
| 1. Identity and authorization | `gateway/signin.py`. The front signs the caller in and tells the agent who it is (stages G3a, G3d and G3e) |
| 2. Conversations and files | The front answers their routes, gives the agent a turn's history, and saves the turn (G3b). The search proxy holds the cluster's credentials (G3d) |
| 3. Traces | Saved by the front with the turn (G3b) |
| 4. Deadlines, budgets, limits | The model proxy ends a turn's model calls at a deadline and charges the day's credits (G1). Each model call (85) and each tool call (382) has a time limit in the agent, and only so many turns work at once (361) |
| 5. The request contract | `gateway/request_contract.py` (G3e). `gateway/model_proxy/policy.py` decides again which model a call may use |

Three things differ from the proposal. The agent does send one event more, `gateway_turn_record`: the front saves what is in it and does not
pass it on. The state that stays with the agent now includes the conversation's log in the file store (stage 135). And the model
proxy bounds only a turn's model calls, not the whole turn.

What follows is the proposal as it was written, so its "today" is October 2026.

### The observation it rests on

**`api/server.py` is already a middleware — it is simply fused into the agent's process.** Adding
a layer is mostly *extracting* one that exists, which is why the plan below is more subtraction
than construction.

### What moves, in order of value

**1. Identity and authorization.** The agent has no business knowing what a CILogon token is,
what `role <= 4` means, or how to introspect against a platform backend. Middleware terminates
auth and passes a resolved principal.

The strongest argument is not tidiness. The agent process today holds OpenSearch
`admin`/`all_access` **because it does its own persistence** — on a host that runs
LLM-generated code and mounts the Docker socket. Move persistence out and the agent needs no
datastore credential at all. Part of that is already demonstrated: `AGENT_MODE=local` runs a
whole turn with the memory store refusing to open a client, so an agent without a datastore
credential is a configuration the code already supports, not a hypothesis.

**2. Conversation and file persistence.** The agent needs chat *history* for context; it does not
need to own the record. `session_snapshot` — layers, `fileIds`, the drawn region — is a UI
artifact that lives in the agent's memory module for historical reasons only. Ownership,
retention, quotas and download serving are all policy.

**3. Trace capture.** The middleware already relays the SSE stream, so it can tee and persist it.
That removes `chat_traces` from the agent's concerns too.

**4. Deadlines, budgets, rate limits.** None of this exists today (re-checked 2026-10-03: the LLM
client is built with no request timeout, no turn deadline exists, and the only timeouts in
`executor_factory` bound the model-catalogue fetch), which is why a stalled model
once cost 2 h 23 m in a benchmark run: the socket stays healthy and keepalives keep flowing, so
nothing can tell a hang from progress. A middleware with a clock is the right home for a turn
deadline — better placed than the LLM client, because it bounds the whole turn rather than one
call.

**5. The request contract.** camelCase/snake_case coalescing, defaults, validation, and the model
*allow-list* — which models a caller may select, as distinct from which one the agent picks.

### What stays in the agent

Routing, tool selection, the supervisor loop, the grounding audit, prompt construction. If the
middleware begins deciding *which tool to call*, the agent has been split in half rather than
decoupled.

### Three kinds of state, and only two move

| | moves? | why |
| --- | --- | --- |
| **Conversation memory** — `chat_history` | **yes** | what was said; the agent consumes it, needn't own it |
| **Client view** — `session_snapshot` | **yes** | a UI artifact the agent never needed |
| **Execution state** — LangGraph checkpoints, `/work`, the dependency cache | **no** | what is on disk *now*; different lifetime, different owner |

That third row is the trap. `agentws_<slug>_<sha256(thread_id::codeexec)>` holds what the last
turn's code wrote. Move it out and *"now add a heatmap of that file you just made"* stops
working, and every turn pays a cold dependency install.

### The interaction, once memory is out

The supervisor is **already history-agnostic**: `run_supervisor` and `stream_agent_query_events`
take `chat_history` as a plain list. The fetching happens one layer up, in
`agent_chat_service` (`get_or_create_memory` → `_build_chat_history` → pass it in). Taking memory
out is therefore mostly *deleting* that fetch and accepting the list from the caller — the
internal contract already exists.

**Inbound**, a self-contained turn:

```
principal        resolved; the agent never sees a JWT
thread_id        opaque but STABLE — it hashes to the sandbox directory
chat_history[]   the recent window; the agent still trims to its own token budget
file_handles[]   already authorized; the full accumulated set, not a delta
capabilities     which tools and models this caller may use
deadline         the turn budget
```

**Outbound**, nothing new is required. The agent already emits a terminal `result` event carrying
the answer, plus `map_layer` and artifact events, on the stream the middleware is relaying
anyway. **Persistence reads the stream it is already carrying** — no callback, no write API, no
circular dependency.

### Push, not pull

History should be pushed in rather than fetched back by the agent. Pull would give the agent a
client and a credential *for the middleware*, recreating the coupling being removed — and that
coupling is exactly why the agent holds cluster-admin credentials today. Push keeps a turn a pure
function of its request: testable, replayable from a stored trace, and holding no datastore
credential.

The cost is payload size on long conversations. `recent_k` already truncates today, so the
middleware applies the same policy; an opt-in retrieval token can be added later if that is ever
not enough.

### Traps specific to this system

- **Do not buffer the stream.** Map-native delivery depends on layers arriving *during* the turn.
  A hop that buffers SSE turns a live map into a slideshow.
- **`thread_id` must be stable and unique per conversation.** It is not a label: it keys the
  sandbox workspace. Minting a fresh one per request silently gives every turn an empty `/work`.
- **`get_session_files(thread_id)` accumulates uploads across turns.** If the middleware owns
  files it must send the resolved *full* set each turn; leaving the accumulation in the agent as
  well creates two sources of truth that drift.
