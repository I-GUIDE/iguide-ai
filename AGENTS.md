# Working on this repo (any coding agent)

Instructions for AI coding agents. `CLAUDE.md` is a symlink to this file, so Claude Code,
opencode, Cursor and Codex all read the same text.

Everything below is a fact that cost someone time to discover, or a convention that is
deliberate and will look wrong if you don't know why. Structure, stack and file layout are
omitted on purpose — you can read those faster than a document can describe them. Every
claim names a file so you can verify it rather than trust it.

## Run it

Agent API (Flask + gunicorn in prod, `app.run` locally):

```bash
PYTHONPATH="$PWD" PORT=5055 AGENT_MODE=local AGENT_CHAT_API_KEY= python3 api/server.py
```

**`AGENT_MODE=local` is not optional on a laptop.** The main checkout's `.env` points at shared
infrastructure — the PRODUCTION OpenSearch cluster among it — and every `load_dotenv` in the code
walks up from a worktree and finds it. Without the mode, a local turn writes its conversation,
snapshot and trace into prod, and nothing errors: on 2026-10-01 seven test conversations landed
there unnoticed. Local mode closes the conversation store entirely (whatever the request asks —
the map UI always asks for memory), keeps knowledge-base search READING, ignores
`AGENT_PUBLIC_BASE_URL`, and gives dev-style access. It must be set on the command line or in the
environment: `.env` loads with `override=False`, so the command line wins over the `.env`'s own
`AGENT_MODE=token`.

**Read the boot banner.** In local mode the server logs every endpoint it can still reach, tagged
`[local ]` or `[REMOTE]` — the remote embedding server, the LLM, rs-embed, the KB cluster (marked
READ ONLY). Anything `[REMOTE]` there is a real network call your test will make.

The rest still matters, and each failure is silent or misleading:

- no `PYTHONPATH` → `ModuleNotFoundError: rag_pipeline` (`api/server.py` imports it, and running
  a script puts only `api/` on `sys.path`)
- `AGENT_CHAT_API_KEY` set → `/agent/chat*` answers 403 (`_get_agent_chat_api_key`); empty
  disables the gate
- `PORT` defaults to 5002; `docker-compose.yml` maps host `127.0.0.1:3500` → container 5002
  (loopback only, like every port of the agent stack)
- every server you start by hand listens on your machine only (stage 389). `AGENT_HOST=0.0.0.0`
  opens the agent to the network, and in local mode it asks nobody for a key
- outside local mode, an inherited `AGENT_PUBLIC_BASE_URL` makes every `download_url` absolute
  against the *remote* host, so local downloads 404 with `unknown file_id`

Map UI prototype (`map-ui-prototype/`, Vite + React + MapLibre + deck.gl):

```bash
cd map-ui-prototype && npm ci                      # the packages of package-lock.json
AGENT_TARGET=http://localhost:5055 npm run dev     # proxies /agent/* same-origin
```

The proxy in `vite.config.ts` is **dev-only**. A production build has no proxy: serve the
static bundle and the API from one origin, or set an absolute endpoint in the UI's Connection
panel. The checks run with Node 22.

**The page is built from its tracked `package-lock.json`** (stage 388), although `.gitignore` leaves
other such files out. Without it, a fresh install took a map library that our build broke, and only
the checks in a browser noticed. Take newer packages on purpose: `npm update`, every `check:*` and
`browser:*` script, and a new image for admin mode's checks of the page. The development server
listens on your machine only. `npm run dev -- --host` opens it to the network, and the agent behind
it as well.

## Tests

**Neither suite loads a `.env` unless `RUN_LIVE_BACKEND_TESTS=1`.** A bare `load_dotenv()` walks
up from its module's directory, so from a worktree under `.claude/worktrees/` it finds the main
checkout's file, with the developer's real credentials. Both conftests make it a no-op unless
the variable is set, and `tests/live/` is skipped without it.

```bash
python3 -m pytest rag_pipeline/tests/ -q
python3 -m pytest tests/ -q
python3 -m pytest MCP_server/ -q
```

CI runs all three, and every check of the page (stage 390).

Baseline is **8530 passed** in the first and **170 passed** in the second, **0 failed** (24 Dec 2026, on Linux,
with all of `requirements.txt`). If something fails, it is yours.

**A passing run says nothing about whether the suite stayed offline.** Until 2026-10-02 every
run reached eight search engines (the supervisor's web fallback, through `ddgs`), the Census
TIGERweb service, and whatever listened on localhost:8077 and 127.0.0.1:8000, and every test
passed, because each of those paths degrades quietly when its service does not answer.
`rag_pipeline/tests/conftest.py` now stubs the three the code reaches on its own
(`_no_live_services`), and `test_admin_boundary_area_arg.py` stubs TIGERweb at `_query`, as
`test_admin_boundary.py` always did. A new test whose code path calls another live service
stubs it at the point of use the same way. The conftest also takes back the one `.env` it cannot
prevent: `rag_pipeline/__init__.py` loads the repo root's `.env` by explicit path, and pytest
imports that package before it can import a conftest inside it. In a copy laid out like the main
checkout, 56 of that file's variables reached the tests, the three self-skipping live tests ran,
and seven tests failed. A warm cache hid one more call. `test_context_budget.py` downloaded
tiktoken's `o200k_base` on every CI run and wherever the file was not cached, but never on a
machine that had fetched it once, which is why the development Mac never showed it. It now
reads tiktoken's cache or skips, and CI fetches the file in its own step before the suite.

**`scripts/offline.sh python3 -m pytest …` fails when a test tried to reach another machine**
(Linux, stage 390), and CI runs every test file with it. It stands before libc, because `ddgs`
sends through `primp`, a Rust client, and its requests never pass through Python's `socket`
module. On macOS, `sandbox-exec` with outbound IP denied blocks them, but its kernel log drops
reports, so it cannot count them. Neither shows what a warm cache of the machine hides.

**On Windows, nine more fail for platform reasons, not code** (measured 2026-09-23, on the
suite of the time). Five call `.read_text()` with no `encoding=` on a file holding a non-ASCII
byte, which falls back to the locale codepage rather than UTF-8. Three assert a forward-slash
path fragment against a `WindowsPath`, or that `/etc/passwd` reads as absolute (with no drive
letter it does not). One deletes a file the same process still holds open, which Windows
refuses and POSIX allows. Two more were blamed at the time on unpinned `geopandas`/`libpysal`
versions — `test_csv_with_coordinates_flows_through` and
`test_distance_band_without_a_threshold_leaves_no_island`. They were real bugs. CI on Linux
found them again, and both were fixed by construction: Stage 15 (what counts as a date) and
Stage 14 (an island-free distance band). The images now install through `constraints.txt`,
so version drift is no longer the open question it was.

That baseline was reached by fixing a test everyone had learned to ignore, and the way it hid
is worth knowing because it will happen again. `test_spatial_routing_e2e.py` suppresses the
non-spatial retrieval sources so it can assert every document came from the spatial one. It
patched `rag_pipeline.search.keyword.retrieve_keyword` — but `core.py` does `from .keyword
import retrieve_keyword`, a from-import that binds the function into `core`'s namespace at
import time, so patching the defining module afterwards changes nothing and the real function
still runs. **Patch where a symbol is used, not where it is defined.** Two further sources
(neo4j, opengeodata) had been added since the test was written, and the graph tier that
actually runs is `get_neo4j_agent_results`, not the `retrieve_neo4j` fallback beneath it.

The failure was misattributed for a long time to the missing spaCy model `en_core_web_sm`,
because that logs a loud warning on import of `rag_pipeline/search/spatial.py`. It is a red
herring for this test: with no model, `_extract_place_candidates` falls back to
`_capitalized_candidates`, which handles the test's query fine. Installing the model is still
worth doing — production entity extraction runs on a weaker regex path without it — but it
fixes nothing here.

**The suite must not read anything outside the repository, and for a while it did.** Four
modules call a bare `load_dotenv()`, which does not mean "the repo's `.env`" — it walks
*upwards* from the working directory, and from a worktree that walk leaves the tree and lands on
the main checkout's file: the developer's own, tracking whatever was last deployed. When that
file grew `AGENT_MODE=token` and `AGENT_TOKEN_VERIFY=introspect` mid-migration, every identity
check in the suite made a real HTTPS call to the dev backend, which 403s an unauthenticated
caller — thirty failures, and the run went from two and a half minutes to twenty-five, all of it
network, with nothing in the repository changed. `rag_pipeline/tests/conftest.py` now replaces
`dotenv.load_dotenv` with a no-op before any test module imports, and clears the
deployment-shaped variables outright rather than pinning them — `test_demo_mode` reloads
`api.server` after `monkeypatch.delenv`, and a reload re-runs `load_dotenv()`, which refills a
merely-pinned value the instant it goes missing. `RUN_LIVE_BACKEND_TESTS=1` opts back into real
services for the handful of tests written to want them, the same shape as the existing
`RUN_REAL_OPEN_GEODATA_TEST=1`. Offline and deterministic by default; if a test's outcome seems
to depend on which machine runs it, suspect this file before suspecting the test.

## Which model answers

**A request with no `model` and no `provider` uses OpenAI `gpt-4o-2024-11-20`.** That is the
deliberate default: it is what the deployment has been validated against, and it is what every
client got before selection existed, so an older caller behaves identically.

Selection is per request — `model`, `provider` and `reasoning_effort` on `/agent/chat` and
`/agent/chat/stream`, resolved in `_llm_for_request` (`agent_runtime/agent_chat_service.py`)
and built by `build_llm` (`agent_runtime/executor_factory.py`). `GET /agent/models` lists what
may be selected; it queries each provider live, because a hardcoded id that the provider has
retired 404s at request time instead of being absent from the picker.

Two providers are wired:

- **OpenAI** — the default. The `gpt-5.x` family and the o-series accept `reasoning_effort`;
  the accepted values are `none`, `low`, `medium`, `high`, `xhigh`. **Not** `minimal`, which
  some docs list and `gpt-5.6-luna` rejects. `supports_reasoning_effort()` decides, and the
  argument is dropped for models that would refuse it, so a UI leaving the control set while
  switching to gpt-4o cannot break the request.
- **AnvilGPT** (Purdue RCAC, Open WebUI) — set `AGENT_LLM_PROVIDER=anvilgpt` for the
  process default, or select a model per request. Its ids look like `qwen3.8:27b`, NOT the
  HuggingFace `Qwen/Qwen3.8-27B` form a vLLM server uses; a wrong id 404s. Chat lives at
  `/api/chat/completions`, which `normalize_openai_base_url` reduces to the `/api` base.

  **Probe the roster before trusting it.** Purdue's catalogue changes under us and has lied in
  both directions: `qwen3.6:27b` was listed and "Recommended" while returning zero bytes in 90s,
  and by 2026-10-01 it had been removed and replaced by `qwen3.8:27b`. A ten-second
  `GET /api/models` plus one "Say OK" separates "model is dead" from "agent is stuck" instantly,
  and a benchmark run once sat 2h23m on exactly that confusion. Measured 2026-10-01, qwen3.8:27b
  answers in 0.7s, emits correct `tool_calls` (`finish_reason: tool_calls`), and completes a
  tool-result round trip in 2.2s — so unlike its predecessor it is usable as an agent model.
- **NCSA Lumen** (`https://lumen.ncsa.illinois.edu/v1`, OpenAI-compatible) — **dev and local
  mode only**, `provider="lumen"` with `LUMEN_API_KEY`. Every call spends the Lumen coins of
  whoever created the key, so a token-mode deployment neither lists it nor builds it
  (`lumen_offered()`; `build_llm` refuses the request). The picker lists Lumen's text models
  live, skipping its speech model. Unlike the others, Lumen publishes each model's window
  (`max_model_len`), and `_MODEL_WINDOWS` carries them: gemma-4-31b-it's 46,790 is below the
  65,536 floor an unlisted model gets. On 2026-10-06 all four text models drove the full code
  peer correctly; Stage 35 of `docs/agent-architecture-changes.md` has the measurements.
  `AGENT_LLM_PROVIDER=lumen` with `LUMEN_MODEL` makes it the process default in any mode
  (`_lumen_settings`). That is the operator's choice. The gate covers only picking it per
  request.

  **The picker leaves out AnvilGPT models that cannot make a tool call.** Purdue configures
  tool calling per model, and the agent binds tools on every step. On 2026-10-04 qwen3:4b and
  qwen2.5:7b refused any request carrying tools (HTTP 400, their vLLM has no
  `--tool-call-parser`), and no `tool_choice` value gets past that.
  `agent_runtime/anvil_tool_probe.py` asks each model for one tool call and caches the answer
  for six hours. `/agent/models` drops the models that refused, reports them under `hidden`
  with the reason, and the UI resets a saved choice that is no longer offered. Only an answer
  about tool calling hides a model. A timeout, a 5xx, or a 400 that does not mention tools is an
  outage, and the model stays listed: during the same sweep Purdue's Ollama backend was down,
  and LiteLLM reported each of its seven models as HTTP 400. Stage 33 of
  `docs/agent-architecture-changes.md` has the measurements.

**Do not set `max_tokens` for a reasoning model.** AnvilGPT's qwen3 line and the gpt-5.x line
spend their first tokens on reasoning and only then write `content`, so a tight ceiling returns
`finish_reason="length"` with `content=None` — an EMPTY answer. `extract_final_answer` reads
blank as "no answer", so a truncated reasoning model looks like a failed peer rather than a
cut-off one. Measured on qwen3.6:27b: `max_tokens=20` produced no content at all; unset
completes normally. Its successor leans on reasoning even harder — qwen3.8:27b spent 34 of 38
completion tokens thinking in order to reply "OK" — so the ceiling stays off.

**A reasoning model over an OpenAI-compatible shim loses its own thinking unless we keep
it.** `gpt-oss:120b` on AnvilGPT answers a tool-calling step with `content: None`,
`reasoning_content: "<the plan>"` and the tool call. `langchain_openai` 1.6 parses neither
reasoning field onto the message — it is absent from `additional_kwargs` AND from
`response_metadata` — so the assistant turn replayed on the next step is
`{role: assistant, content: None, tool_calls: [...]}`: a bare tool call with no record of why
it was made. The model re-derives its plan from the user request alone, reaches the same
conclusion, and issues the same call again.

Measured: one turn spent five `admin_boundary` calls across two peers — the first two with
IDENTICAL arguments — then cycled `execute_code` through guesses at a filename it had already
been given.

**This is a defect of OpenAI-compatible SHIMS, not of reasoning models generally.** OpenAI
proper never puts the chain of thought on the wire: measured against `api.openai.com` with
tools bound, the assistant message keys are exactly `['annotations', 'audio', 'content',
'function_call', 'refusal', 'role', 'tool_calls']` for `gpt-4o`, `gpt-5.6-luna`, `gpt-5.2` and
`o4-mini` alike — `reasoning_content` is *absent*, not null, even when the model demonstrably
reasoned (`gpt-5.2` at effort=high burned 128–214 reasoning tokens and returned none of the
text; only `usage.completion_tokens_details.reasoning_tokens` records it). So the subclass is a
permanent, harmless no-op on the OpenAI path, and no client-side fix exists there — only
`/v1/responses`, which we do not use, carries reasoning items across steps.

Two corrections to earlier wording that was wrong. gpt-4o is **not** immune because "its plan
lives in `content`" — measured, gpt-4o also returns `content: None` on a tool-calling step. It
is immune because it has no chain of thought to lose. And `gpt-5.x` is **OpenAI**, not a
different provider; `gpt-5.6-luna` in particular is immune for a third reason again — with
function tools OpenAI hard-rejects any `reasoning_effort` but `'none'` (HTTP 400, *"To use
function tools, use /v1/responses or set reasoning_effort to 'none'"*), `resolve_effort` forces
`'none'`, and at `'none'` luna reports `reasoning_tokens: 0`. **As this agent calls it, luna is
a non-reasoning tool-caller.** Unshackled (no tools) it reasons normally — 181 tokens at
`'high'` — so that is a real capability we trade away for tool use on this endpoint.

`_reasoning_preserving_chat_openai()` (`agent_runtime/executor_factory.py`) subclasses
`ChatOpenAI` and, in `_create_chat_result`, stashes the reasoning on the message and promotes
it into `content` when the provider left content empty **on a tool-calling step**. Gated on
`tool_calls` deliberately: an intermediate step is the only place this is safe, because
promoting deliberation onto a FINAL message would leak it into the user's answer. Both
construction paths use the subclass — including the per-request one, which is where the model
picker actually selects gpt-oss.

**Not every repeat loop is this defect.** Lumen's deepseek-v4-flash, called with tools bound as
the agent calls it, returns `reasoning_content: null` and `reasoning_tokens: 0`, so it has no
thinking to lose, and its plan stays in `content`. It still re-issued one identical
`geocode_places` call fourteen times in a live turn (2026-10-08), and telling it the call was a
repeat did not stop it. Since stage 42 the turn's event log (`agent_runtime/turn_log.py`) answers
an identical call from the record for the whole turn, across peers and runs, and two consecutive
steps that add nothing new end a peer run (`_make_repeat_call_middleware`,
`_make_progress_middleware` in `agent_runtime/executor_factory.py`). Neither depends on the model
reading the observation. Stages 38 and 42 of `docs/agent-architecture-changes.md` have the
measurements. Check `reasoning_tokens` before blaming the shim.

**What a turn did is one record, and what it is for is in state.** `agent_runtime/turn_log.py` is
the turn's append-only event log: the peers' tool records, the ledger and the progress rule all
read it. The plan (`SupervisorState["plan"]`) and the task are rendered into every peer step's
SYSTEM message, which the context budget never trims, so a retry whose latest human message is a
bare observation still carries the task. Do not add a second record of "what happened"; derive a
view from the log.

**Stop has to reach a model call that is still waiting.** `turn_control.until_stopped` reads a call on
a helper thread, so Stop ends the turn in 0.2 s while the provider is silent. Before stage 337 the
turn went on until the call's time limit had passed twice, eight minutes by default. The
OpenAI-compatible client wraps both its calls in it, and the agent's own client
(`AGENT_MODEL_CLIENT=own`) has the same in its transport. Claude's does not. Wrap a new model client
the same way, or Stop waits for its time limit.

**A failure reaches the user in words, never as the exception's text** (stage 394), which holds whatever
the service sent. `request_errors.for_user` says what happened and whether asking again helps. A new kind
of failure gets its words there. `request_errors.lasting` names those after which a turn asks the model
no more.

Which model actually answered is not visible in the transport log — it shows only the host,
and a dropped `reasoning_effort` looks identical to an applied one. So each per-request build
logs `per-request LLM: provider=… model=… reasoning_effort=…`, and
`active_llm_description()` reports the process default. Read those rather than inferring the
model from whether a call succeeded.

## The delivery contract

**A chat-only client gets none of this.** The I-GUIDE platform calls the agent server-to-server
and shows only text and sources. A turn is chat-only when the request sets `chatOnly: true`, or it
presents a key in `AGENT_CHAT_ONLY_KEYS`, or it comes from a source in `AGENT_CHAT_ONLY_SOURCES`
(nginx's `X-Real-IP`). Such a turn binds no map-only tool, emits no `map_layer`, skips the map
retry, and is told there is no map (`agent_runtime/client_profile.py`, Stage 63).

**"No map" and "the platform's client" are two questions since stage 138.** A new map-specific
behaviour checks `client_profile.has_map()`, which is false on a chat-only turn and also when the
deployment left the map plugin out (`AGENT_PLUGINS_DISABLED=map`). What is about the platform as a
client (which searches run, which evidence it can draw) checks `chat_only()`.

An analysis result reaches the user as an **interactive map layer**, not a file path in prose:

- `add_map_layer` (`agent_runtime/langchain_geo_tools.py`) is how a **vector** result gets
  delivered — heatmap / choropleth / points / shapes, plus a downloadable GeoJSON.
- `add_raster_layer` is the sibling route for a **raster** result — a DEM, a slope grid, an
  inundation depth map — draped as a georeferenced image rather than a vector layer. It reads
  its bounds from the file itself, not from an argument, because a caller-restated box that
  disagrees with the pixels draws a plausible layer in the wrong place and nothing downstream
  can check it (`rag_pipeline/tests/test_raster_routing.py`). Both of these are interactive: the
  client can pan and zoom them.
- Both travel as a `map_layer` SSE event. The event is **additive** — no existing SSE event
  changed — so a chat-only client that ignores unknown event types is unaffected.
- **The map plugin sends it** (`agent_runtime/plugins/packages/map/`, stage 138): its `after_tool`
  builds the layers a result carries and emits them, and its manifest declares the events
  (`events`). `api/server.py` forwards any event a loaded plugin declares and names none of them.
  A new event a client should receive is declared the same way; a name the host uses is refused
  at boot.
- **In the single loop the map plugin checks the answer's map claims** (stage 149): its
  `turn_end_check` hands back the "no layer was delivered" observation, only on a turn marked
  `handles["single_loop"]`, because the peers share the `analyze` name and keep the code loop's
  `CHECK_MAP_CLAIM`. The map paragraph of the loop's prompt stays in the core: as the plugin's
  section, appended at the end, it cost 27% more model calls on map turns and was withdrawn. A
  prompt change on map turns is measured before it ships.
- **No code under `api/` names the map** (stage 157, `test_upload_fields.py`): a plugin adds to an
  upload's record through `Plugin.upload_fields` (the map's `layer_id`). Comments may explain.
- **What the chat routes take and send is described in the docstring of `agent_chat_stream`**, which is the
  page at `/apidocs/` (stage 378). `test_apidocs_spec.py` compares it with the code, so a new request field,
  event, error code or field of the result fails there until it is described. So does a new route under
  `/agent/`, unless only our own page calls it. A route's first line is its whole summary, and the rest is Markdown.
- **A plugin's request fields are declared** (`Plugin.request_fields`, `read_request`,
  `bind_request`, stage 151). The server binds them for the turn and the gateway front forwards
  what the plugins read; neither names a plugin's field. A field the host reads itself
  (`manifest.HOST_REQUEST_FIELDS`) or one two plugins declare stops the boot. A new field a client
  sends for a plugin is declared the same way.
- **The agent can change layers already on the map** (`agent_runtime/map_control.py`, stage 117).
  The map UI sends `mapState` (ids, labels, kinds, visibility; never geometry; the map plugin's
  declared field since stage 151), and `map_action`
  shows, hides, removes, renames, reorders or zooms them; a success travels as a `map_action` SSE
  event, additive like `map_layer`. The tool binds only when map state was sent and never on a
  chat-only turn. In the UI every layer change goes through `layerHost.applyLayerAction`.
- `render_map_image`, `heatmap_image`, `choropleth_image` and `qgis_map_image` are the other,
  separate route: a static PNG that cannot be panned, zoomed or clicked. Do not describe one
  as being "on the map" — that phrase means the first two routes specifically.
- **Geometry never goes into the LLM-visible documents.** Evidence documents carry titles and
  abstracts; footprints and coordinates go to the map on the side channel. Widening the
  documents floods the context and gets truncated.
- **The Downloads panel is whatever your tool's result looks like.** Nothing server-side
  assembles it. `collectDownloads` (`map-ui-prototype/src/agentClient.ts`) walks the whole SSE
  payload and harvests ANY object carrying a `download_url` plus a `file_id` or `filename`,
  treating the three as one file. So every object you emit with a `download_url` must name the
  same file in all three keys. A missing `filename` renders as `unnamed file (file_…)`; and an
  id from one file beside another's url renders a row whose label and link disagree — which
  `align_embedding_colors` shipped, labelled with each `.npz` package while downloading its
  `.png`. When a result involves two files, NEST the second as its own complete object rather
  than adding sibling `image_*` keys: the flat shape is what let the pairing go wrong.
  `rag_pipeline/tests/test_download_descriptors.py` mirrors the client's rule in Python, because
  a test checking some other rule would pass while the panel stayed wrong. The converse also
  holds: a url under a non-standard key (`image_file_id`, `predictions_file_id`) is never
  harvested at all, so that file silently never appears in the panel.

## Conventions that are deliberate

**Capability statements, not mandates.** Prompts (`agent_runtime/prompts.py`,
`agent_runtime/supervisor/prompts.py`) state what a tool can do and what each route costs. An
earlier version issued mandates and threats ("an answer that only pastes code is a FAILURE").
That shape backfires: a model told that not running code is a failure claims it ran when the
sandbox died. If you are tempted to add "you MUST", add a check instead.

**Verify structurally, then hand back the observation.** The supervisor checks whether the
work actually happened and gives the peer one retry carrying that fact —
`_has_execution_record` / `_called_tool` and the `*_OBSERVATION` constants in
`agent_runtime/supervisor/graph.py`. Two live examples: an answer shipping unrun code, and an
answer claiming an interactive map when no layer-emitting tool ran.

**Metric discipline.** Every distance, area and radius reprojects to an estimated UTM CRS.
`units='degrees'` is refused outright, and metre-based-but-distorted CRSs (EPSG:3857 and
friends) are re-measured — a 10 km buffer in 3857 at 40°N covers ~7.7 km on the ground. See
`_as_metric` in `agent_runtime/analysis_overlay_tools.py`. Never compute a ground distance in
degrees.

**Provenance travels with the number.** rs-embed's own service says it best, in the comment
above the line that forwards its embedder metadata verbatim: it "carries the provenance a
caller must not invent". A tool that passes on the vectors and drops how they were produced
does not stop the model answering *"what resolution was that?"* — it makes it answer from the
defaults, which is right up until a default moves. So `_provenance` in
`agent_runtime/rs_embed_tools.py` carries the keys that change what a number MEANS (imagery
source and collection, `scale_m`, compositing and cloud threshold, date range, model variant
and normalisation, grid shape and orientation, `nodata_fraction`) and drops the embedder's own
diagnostics (`param_*`, `device`, `batch_*`, `tokens_shape`), which crowd the context and
answer nothing a user asks. Two shapes caught only by running it against a live embedding:
`bands` is nested under `sensor` on the on-the-fly path but top-level on the precomputed one,
and a precomputed product lists its 64 embedding DIMENSIONS there rather than spectral bands —
so past a spectral-length list only the count is kept. Absent keys are OMITTED, never reported
as null: "the deployment does not send this" and "the run had no value for it" are different
facts. `/api/embed` does not attach `meta` yet (only `/api/zones` does), so `embed_region`
reports provenance only where the service supplies it.

**Errors name the alternatives.** A dead end costs a whole turn, so a failure returns the
next action: a wrong choropleth column returns the numeric columns; an unknown KB block
returns the nearest real ones; an image passed to `add_map_layer` returns the attached
datasets it *can* read; a filter matching nothing returns the column's actual range instead of
writing an empty layer.

**An explicit `null` on an optional argument means "use the default," on every tool.** A model
filling every schema slot puts `null` in the ones it has no opinion about — `start=None` for "no
date window" — and pydantic validates against the signature LangChain infers, so a plain `str`
parameter with a default rejects that call before any of our code runs; the model learns nothing
from the schema error except to retry. Measured: **141 such parameters across 62 of 80 tools**,
not a handful of signatures to hand-patch. `agent_runtime/tool_args.py`'s `accept_null_defaults`
rewrites the signature itself — every defaulted parameter becomes `Optional[...]`, and a `null`
arriving at call time is swapped for the original default before the function runs. `0` and
`False` are answers, not stand-ins for "unset," and are passed through unchanged.

**Artifacts are named for their purpose.** `artifact_name()` derives a name from what the file
is for, so a conversation doesn't accumulate `output_1.geojson`. Large outputs are reported
with their size (`AGENT_LARGE_ARTIFACT_MB`, default 25) because an invisible 89 MB intermediate
was being written every turn.

**And the answer is checked against the artifact, deterministically.** Provenance in the tool
result only helps if the answer uses it. Live, "show me the clay embedding of urbana at
2025/03/01-2025/05/01" ran `embed_region` with no `model`, embedded with the default (gse), and
then reported *"Here's the Clay v1.5 embedding … extracted from the global LGND Clay Embeddings
– Sentinel-2 collection … 2.56 km MajorTOM grid cell"* — provenance lifted from a web-search
hit for the word "clay" — while the legend beside it read `gse embedding (PCA-RGB)`. The same
answer told the user to add the layer from a URL, when it was already rendered. The LLM
grounding audit flagged none of it: the cited pages were real, they just were not where the
raster came from.

Two checks in `supervisor/graph.py`, both deterministic because the LLM audit is what missed
this. Upstream, the analyse peer retries once when the query names a model
(`_models_named_in`) that is not the one that ran (`_models_used`) — fixing the cause, since a
caveat on the wrong raster is not what was asked for. Downstream,
`_correct_artifact_claims` appends a marked correction when the answer names a model that did
not run, or tells the user to add a layer that was already delivered (`_DENIES_MAP_RE`). Model
ids are probed from the service, not hardcoded, so an unreachable service disables the model
check rather than making it wrong — the map-denial check needs no catalog and keeps working.

## The tool surface

Do not hand-enumerate the factories — that drifted before and will again. Each toolset is a
**plugin manifest** in `agent_runtime/plugins/builtin.py` (stage 107): the factory, the loops it
binds to, its position, its gate with the reason for it, and the clause the supervisor reads.
Both peer builders resolve their tools from that registry, `capability_registry.py` derives the
supervisor's description from the same manifests, and
`rag_pipeline/tests/test_supervisor_knows_its_peers.py` holds each manifest to the factory its
tools really call. To add a toolset, add a manifest; a bad one (an id that is not an identifier, a
missing position, a tool name another plugin already binds) raises instead of going missing. A NEW
built-in plugin goes in a directory of its own, `agent_runtime/plugins/packages/<id>/` with `PLUGIN`
in its `__init__.py` and tests under `rag_pipeline/tests/plugin_packages/<id>/` (stage 131), so a
plugin-only change is recognisable from its paths. A machine owner's own plugins, in the same
layout outside the checkout, load from `AGENT_LOCAL_PLUGINS` in local mode only; any other mode
stops at boot (`agent_runtime/plugins/local.py`, stage 233). Read
the manifests for the current inventory rather than a count in this file. This paragraph has been
wrong twice: "36 tools in six families" stood for weeks, and the correction to "53 in nine" was
already one tool out ten days later.

**A new tool gets an example** in `agent_runtime/tool_check.py` (stage 405), with its right answer where one is known. That
command calls every tool once on a server, and the tests run the examples that need no service.

**A tool opens stored files only** (stage 372). What a model wrote for a file goes through
`file_store.require_stored_file`: it knows a file by its id, its filename and its path in the store, checks
the caller, and its refusal says what there is. Never open a `Path` made from an argument, in local mode
either: the agent's process can read its own keys and other people's conversations.
`test_tools_open_stored_files.py` calls every tool with names of what the caller may not read, and finds a
new tool's arguments by their names.

Two peers, `analyze` and `code`, share nearly all of it; each manifest's `peers` says which. The
single loop does the work of both, so it takes a plugin that either of them binds
(`TurnContext.loops`, stage 336). A
tool takes part in a host behaviour by declaring a flag on its manifest (`ToolFlags`: not
idempotent, map-only, vector-only, map delivery, retrieval, method source, search, KB source), not
by being added to a set of names somewhere else. Since stage 204 the old names
(`graph._RETRIEVAL_TOOLS`, `client_profile.CHAT_ONLY_BLOCKED_TOOLS` and the rest) are derived from
the flags on each read; a tool two plugins bind takes its flags from `builtin.TOOL_FLAGS` in both.
**A deployment's plugins are its profile** (`AGENT_PROFILE`, `agent_runtime/plugins/profile.py`,
stage 153): a JSON file under `deploy/profiles/` (or a path) with `enabled` or `disabled` plugin
ids, per-tool `timeout_s`/`retries`, what an admin's change may touch (`admin.scope`), and `extends`.
Unset, every plugin loads, as before. A
profile that cannot be read, or names no plugin, stops the boot; the boot banner prints the
profile and what it left out. `deploy/` is a protected path for the admin gate.
**It also holds the release's rules** (stage 365): `access` (which role may `use`, `create`, `share`, `moderate`) and
`settings` (the limits and switches in `profile.SETTINGS`). `profile.apply()` puts them into the environment as a
process starts, so code goes on reading its variable. A new limit or switch that a release decides goes into
`SETTINGS`, with a row in `test_profiles.py`'s `_readers()`, and compose must not pin a default for it. Never a
secret or an address. `AGENT_PROFILE` can hold the JSON itself.
`AGENT_PLUGINS_DISABLED` leaves more plugins out on top of the profile, and a misspelt id stops the
boot. `GET /agent/plugins`
(and the map UI's Tools tab, under Installed > Built-in tools) lists every plugin with its state, the reason when it is off, and
its tools; it is read-only (`agent_runtime/plugins/catalog.py`, stage 110).
**What the caller's turns bind is one question with one answer, `catalog.turns`** (stage 369). The Tools tab and "what can
you do?" both read it, so do not resolve the tools a second way to describe them. A plugin with no part in the single loop
says so in its `when`, as `request_capability` does.

**A plugin attaches to the loop at ten points** (`agent_runtime/plugins/hookspecs.py`): it binds
`tools`, leaves some of a turn's tools out (`restrict`, stage 143), guards a call (`before_tool`),
sees a result (`after_tool`, stage 137), adds a note after a result (`result_note`, stage 144),
fills a named slot of the single loop's persona (`prompt_slot`, stage 205),
adds text to the system prompt (`prompt_sections`, stage 137), adds text before a model step of
the single loop (`step_context`, stage 140), answers a failed model request of the single loop
(`on_request_error`, stage 142) and checks the answer (`turn_end_check`). It may also declare stream
events it sends (`Plugin.events`, stage 138). New attach points are for the single loop only.

- **The core names no plugin's tool and imports no plugin's module**
  (`rag_pipeline/tests/test_core_boundary.py`, stage 366). That test lists the core's modules, and the
  places that still do, which may only get fewer. Ask what the tool's manifest declares, or let its
  plugin do it through one of these points. A new module that every turn needs goes on the list, with
  what it is for.
- **Text for the prompt is a plugin's section, not a line appended in `single_loop.py` or a peer's
  builder.** `plugins.with_sections(prompt, ctx)` is what the single loop and both peers call. A
  section is asked for only while its plugin's gate is open, so it cannot describe tools the turn
  does not have. The base prompt comes first and unchanged.
- **The single loop's persona is a template of core text and slots** (`prompts.PERSONA_TEMPLATE`,
  stage 205). A paragraph that names a plugin's tools is that plugin's slot (`prompt_slot`), not
  core text. A slot is asked whatever the plugin's gate says, because the persona is the prefix
  every request shares; switched off or left out, the slot is empty and the sentence around it
  still reads. With every plugin on, the persona is the bytes it was at 725e917
  (`test_persona_slots.py`, fixtures in `rag_pipeline/tests/data/persona_725e917/`): change the
  persona's text on purpose, and the fixtures with it, in a stage that measures the change.
- **`step_context` text is stored, not only sent.** It is appended to the history as a marked
  message (`code_loop.STEP_CONTEXT_KEY`), so the record and the conversation log hold what the
  model saw, and it is added only when it differs from that plugin's last, so the request's prefix
  does not move. Only the single loop's own session asks (`open_session(step_context=turn)`); a
  subagent and the frozen peers do not.
- **A guard's ask is the user's, unless it names a `kind`** (stage 329). Then another plugin's allow of
  the same kind answers it: `auto_approve`, a Market plugin the user installs and turns on per
  conversation, answers platform_jupyter's `hub_shell` ask for a command its rules read as only
  reading, or, at the bypass level the user confirms (stage 331), for any command
  `classify.bypass_hold` does not hold, and for a `hub_run_code` run whose program
  `code_check.hold` passes, in a conversation whose code the user has on the hub (stage 332; the reads
  level never answers a run). Give an ask a kind only where a user may choose to have it answered for them; a rule's
  ask, a user's guard and a deny are never answered, and a plugin the user paused answers nothing.
- **Every tool call is put to the guards, in a turn or outside one** (stage 369), and so is a function of
  the agent's that running code calls (stage 377). Whatever makes such a call in a new way asks
  `executor_factory.refusal` first. Checks that cannot be completed allow nothing, as when one guard
  fails. A guard may be asked where there is no turn log, so it must not count on one.
- **`after_tool` sees a result and cannot change it.** It runs in `run_tool_with_memo`, the one
  path both loops' calls take, only for a call that ran: not for a refusal, and not for a repeat
  answered from the turn's log. It runs outside a supervisor turn too.
- **A plugin's note on a result is beside the result, never in it** (`result_note`, stage 144). It
  is kept on the ToolMessage (`code_loop.RESULT_NOTES_KEY`) and joined to the content only when
  the request is built (`_inline`), after the long-result cut, so the history, the turn's log, the
  conversation log's content and every check read the tool's own text. Single loop only, reviewed
  plugins only: a user's plugin has no way to add one, because a note is text the model reads as
  evidence. The first user, `repeated_failure`, says when a tool has failed the same way again in
  the turn.
- **Every tool call has a time limit, and Stop ends the wait for it** (`agent_runtime/tool_limits.py`,
  stages 141 and 382). The limit is 300 s, unless the tool's plugin declares another
  (`ToolFlags.timeout_s`, under `"*"` for tools whose names it does not know) or the operator sets one
  (`AGENT_TOOL_TIMEOUTS`, `AGENT_TOOL_RETRIES`). **A tool that is told how long it may take, or that
  waits longer for its service, declares `OWN_LIMIT`,** or it is cut off before its own time is over.
  One that starts something (code, a cell, a container) looks at `turn_control.cancel_requested()` and
  ends it, because Stop can only leave a tool behind, still running. A call that was given up on or left
  runs on a helper thread until the tool returns, and nothing of it is used or shown. After a time-out, a
  tool with two such calls is refused. After Stop, the call keeps a place of its user's turns. A retry
  is only for a call that raised, on an idempotent tool. `python -m agent_runtime.tool_limits` reads the
  log and says how long each tool's calls took.
- **A plugin may leave tools out of a turn, never add one** (`restrict`, stage 143). Asked once a
  turn in the single loop, after the tools resolve and before the prompt is built, so its prompt
  section can say what went (`ctx.handles["restricted"]`). Never per step: the list a turn starts
  with is the list it keeps. The first user, `unreachable_services`, leaves out the tools that
  declare a service (`ToolFlags.service`) while that service does not answer a short probe. A new
  tool whose every call needs an outside service declares it there (several with a space between), and
  a new service gets a row in the plugin's `PROBES` and `SERVICE_NAMES`. The conftest answers the
  probes "up" with no request, so a test that needs a service down replaces its probe.
- **A search that could not look is not a search that found nothing** (stage 403). Where a search gives
  an empty list because a server failed, it calls `rag_pipeline.search.failures.failed` as well, and its
  tool passes on what it heard (`listening`). Otherwise the user is told that the platform has nothing.
- **A failed model request of the single loop is a plugin's to answer** (`on_request_error`,
  `agent_runtime/request_errors.py`, stage 142): `retry`, `compact` or `fail`, a word, never a
  different model or effort. The host caps it at two per request, never asks about a time-out or a
  model proxy refusal, and refuses a compaction that would not shrink the request. The built-in
  `context_overflow` answers a provider's "too long" with `compact`. The plugin cannot do better
  than the compaction under it: under the default sliding trim (`AGENT_CODE_LOOP_CONTEXT` unset)
  the oldest messages go first, which measured lost the fact the question asked about.
- **Every tool call is sent with its words, from the plugin that binds the tool** (`Plugin.describe`,
  `agent_runtime/tool_phrases.py`, stage 322). `describe(tool, args, name)` returns "Editing cell 3
  of the notebook a.ipynb", or None for a tool it does not know; `name(file_id)` names a file
  through `get_file_record`, so another user's id reads as the bare id. `_emit_with_state` adds the
  result as `phrase` to every `tool_call` event, and the page shows it. A plugin that binds a tool
  describes it (`test_tool_phrases.py` holds every bound tool to it); a tool no plugin describes (an
  MCP tool, a user's own) reads as its name in words. The page's own table (`toolPhrases.ts`) is
  only the fallback for a server older than this. A package writes `describe` as a function of its
  own, because the gate's rule is that a manifest's hook names a function (stage 319).
- **A test that captures `emit_trace_event` now sees `map_layer`** when its fake tool returns a
  layer: the map plugin sends it through that function, where the trace callback used to send it
  through its own.

**Users' skills are stored per user and reach only their own turns** (`agent_runtime/user_skills.py`,
stage 115). Listed is not installed: a public skill is in nobody's turn until they install it,
pinned to a version, and visibility is checked at each turn, so revoking a link or a takedown
reaches every installer. The `skills` plugin puts installed roots BEFORE the deployment's, because
discovery lets a later root win a name and a shipped skill must never be shadowed. The routes are
a blueprint in `api/skill_routes.py`, not in `api/server.py`. A skill can also come from a public GitHub repository
(`agent_runtime/skill_sources.py`, stage 116), fetched by the agent process, pinned to a commit, and
private-only when neither the repository nor the skill names a licence.

**What users share goes by one rule, in `agent_runtime/catalogue.py`** (stage 367), for skills, tools,
subagents and workflows: everyone sees the version a moderator approved. The two stores (`user_skills`,
`user_examples`) keep the items, and answer to the names in that module's docstring.

- **Read an item as one of its versions** (`_at`, `catalogue.shown`), never from its record. The record
  describes the latest version, while someone else has another one installed or is shown the listed one.
  Read from the record, a skill left its installers when its owner renamed it, and an owner's edit
  changed what others' installed guards did.
- An edit is a new version, and it waits like the first. What may be listed at all is a store's
  `_check_listable`, which runs when the owner asks and again when a moderator approves.
- A moderator's answer names the version they read, and is refused when another one waits by now.
- Nobody is shown who reported something, and only moderators read why. A notice to an owner carries the
  moderator's words, never a reporter's. A new action of theirs needs its words in `_NOTICE_TEXT`.
- **A package says its format** (`format`, or `iguide-format` under a SKILL.md's `metadata`). Raise
  `catalogue.FORMAT` only when an older release would misread what a newer one writes.
- The stand-in user of a local or dev run is no moderator. `AGENT_SKILLS_MODERATOR_ROLE=1000` makes
  everyone one there, to try the queue.

**A user's tool plugin runs only in the sandbox** (`agent_runtime/sandboxed_plugins.py`, stage 121):
`plugin.json`, `tool.py` with `run(args, files)`, and `tests.json`, which the host runs in the
sandbox before any version is kept (grade 2: passes a checked value; 3: only runs, not listable). It
is stored, shared and installed through `user_skills` (kind `plugin`), and `user_plugins` binds the
installed ones for their owner. Its code never runs in the agent's process. Its result reaches
the model with the host's `untrusted` field beside it, never inside it (stage 232).
It may carry subagent definitions and skills (`agents`, `skills` in `plugin.json`, stage 234),
which join its owner's turns with it and leave with it.

**Create mode is the user's to enter** (`agent_runtime/create_mode.py`, stage 122). The request's
`createMode`, set by a toggle the user presses, binds four draft tools (write, read, test, submit) on
a draft in the workspace's `plugin_draft/`. The model cannot enter it. Submit stores a draft that is
not installed, and installing it in the Tools tab is the approval. A second submit revises the
same draft until it is installed. After that, a submit is a new version the user's installed copy
does not move to until they press Update (stage 139); an agent never changes what is installed.
`plugin_draft_start(existing=<name>)` carries on from one of the user's own tools. It can start from this
conversation (`plugin_draft_from_conversation`: the saved scripts and the ledger) and searches
existing tools first (`plugin_gallery_search`). `provenance` in `plugin.json` is the author's
statement, not something the host verified (stage 127). It can also wrap a method from a public
GitHub repository (`plugin_source_repository`, `agent_runtime/plugin_sources.py`, stage 128). The
host keeps its own record of what was read, outside the model-writable workspace, and stamps the
repository and its licence at submit. Grade 1 means the host read the quoted result in the source
at the declared commit and a passing test checks that number; never take the plugin's word for it.
A paper the user attached is the other source (`plugin_source_paper`, `agent_runtime/paper_sources.py`,
stage 235): the host keeps its own copy of the text by sha256, and a quote is checked against that.

**Create mode's guide is a shipped skill, and its prompt holds only the core contract** (stage 132).
`skills/writing-tool-plugins/` has the guide (`SKILL.md`), six reference files and three template
packages. `plugin_draft_start` copies a template into the draft and returns the guide;
`plugin_guide(topic)` reads one reference. Both read the files from disk, so they do not depend on
the skills plugin being bound. `test_create_mode_guide.py` runs both templates through the host's
checks and tests: change the package contract and that test says the template is stale. The guide
is prose about `sandboxed_plugins.py`, so a rule changed there has to be changed in
`references/` too; only the limits (parameters, cases, types, provenance sources) are held by a
test. Every failing draft result carries `next` (`create_mode.next_step`), derived from the failure,
and a failure repeated in the same conversation says it is a repeat.

**A draft's view is opened headless before the user sees it** (`agent_runtime/view_check.py`, stage
208), where `AGENT_VIEW_CHECK_IMAGE` names a browser image (`sandbox/viewcheck.Dockerfile`; `local`
uses this Python, local mode only). The browser opens the page in the frame and under the policy
of `bridge.ts`, plays the host with one sample file, and presses each control. `plugin_draft_test`
fails on a page error (one it catches itself included, seen through the debugger), a refused
request or a blocked load. The frame's constants are copied from
`bridge.ts`, and `test_view_check.py` reads that file to hold them equal: change one and change the
other. The browser runs with `--network none`, a read-only root and no capabilities, because the
page is model-written. `admin_containers` starts it, so it works behind the gateway too (stage 353).

**A user's guards and checks run in the sandbox too** (`agent_runtime/sandboxed_hooks.py`, stage 123).
A plugin may declare a `before_tool` guard for the tools it names (no wildcard) and an `answer_check`.
Only the turn's own user's installed hooks run, and each sees only its payload. A guard that times
out or fails denies; a failing check is silent. A run that the host makes for itself stores
nothing (`execute(stores=())`, stage 404). Per-turn state is keyed by the turn's log, because
every tool call builds a fresh `TurnContext`.

**Each user has a compute environment** (`agent_runtime/compute_env.py`, stage 124): a network level
at or below the deployment's `AGENT_CODE_EXEC_EGRESS`, and hosts they added (public names only;
`AGENT_CODE_EXEC_EGRESS_BLOCK` wins). The agent's `request_network_host` always goes to the user's
approval card. `effective()` is what the egress side reads, and the proxy applies it per run when
`AGENT_CODE_EXEC_EGRESS_PROFILES` is set (Stage G2.1). Where it is not, runs get the deployment's
level, and the panel and the tool say so (`enforced()`). Where code has no network, which is every release,
there is nothing to set, and the page has no such section (stage 368).

**The UI says "Tools"; the code says "plugin"** (stage 125). A plugin is the installable package and
binds zero or more tools. Keep "plugin" in code, the API and docs, and "tool" in what users read.
A signed-in user can switch off, for their own turns, anything that only changes those turns
(`agent_runtime/plugin_prefs.py`, stage 185). That covers a built-in with tools (create mode
included, and its composer button goes with it), a helper whose hooks only shape the turn, an
installed Market built-in, and each of their own skills, tools and subagents (`user_skills.set_on`).
`switchable()` derives this from the manifest's hooks. A new plugin with only guards or checks
(`before_tool`, `turn_end_check`, `after_tool`) is the deployment's: `always_on()` lists it, with
the reason, and the Tools tab shows it under "Always on". A plugin that must stay on for another reason says why in
its manifest (`Plugin.always_on`, stage 200): `tool_availability` does, because switching everything
off used to switch off the note that says what is off.
A built-in whose manifest says `offer="install"` (an admin-made one, stage 182) is the other way
round: listed in the Tools tab's Market, off until a user installs it, and then no part of anyone
else's turn, its guards and checks included. Admin mode's prompt asks for it on every new plugin.
`resolve_tools` leaves its tools out, guards still run, and the deployment always wins. Anything
cached for every caller must be built as nobody: `catalog.describe()` once leaked the first
caller's switches and installs to everyone.

**`docs/user-guide.md` is for the people who use the agent** (stage 399). A word in bold there is a label of
the page, and `test_user_guide.py` looks it up in the page's source. So a button that gets another name gets
it in the guide too, and a new part of the page that users press gets a line there.

**A dev or local deployment can give the personal stores one shared owner** (`AGENT_DEV_USER`,
`identity.personal_user()`, stage 126). It applies in local mode, and in dev mode only with
`AGENT_CHAT_API_KEY` set; never in token or demo mode. It owns skills, tools, drafts, guards, rules,
the compute environment and switches, and is never an identity. Read `personal_user()` only for
those stores. Conversations, files, thread scoping and ownership read `current_user()`, which stays
None.

**A plugin's panel is declared in its manifest** (`Plugin.panel`, stage 118): a widget the map UI
ships, named, or elements the UI draws (text, input, choice, a button that stages a prompt). It is
validated at boot and served in `GET /agent/plugins`. A panel whose `slot` is `map` is a card over the map (stage 227), placed through the map's
`map.controls` slot and the tools plugin's `panel.places`. One whose `slot` is `answer` is drawn under
each answer whose turn ran its plugin's tool, from results the tools plugin's `turn` hook saves on
the message (`panelBlocks`, stage 229). Do not add a plugin id to frontend code to give
it a panel; declare the panel.
A button may also run one of its plugin's own tools with no model step (`"action": "tool"`,
`agent_runtime/panel_run.py`, stage 187). It gets no rule an agent's call does not: only the call
and arguments the button declares, the plugin on for the caller and open for the conversation,
`run_tool_with_memo` inside a turn log of its own (so the guards run, and a guard's *ask* is
answered on the page for exactly that call), and a ledger row `via: panel` the next turn reads. Do
not add a second route that runs a tool for the page.
A map button (`"action": "map"`, stage 221) changes layers already on the map, named by what drew
them, their source, label or group, never by id. The page applies it through `changeLayers`
(the `panel.actions` slot, filled by the `map-buttons` page plugin), and it never reaches the
server, so it needs no route.
A widget's own buttons are declared too (`controls`, stage NB1): panel_run reads them as it reads
`elements`, and a value a button declares as it is (`action: "replace"`) is the only value it can
send. A page plugin that draws a widget offers only the buttons its controls declare.

**Rules are data the `rules` plugin applies** (`agent_runtime/rules.py`, stage 119): ask before or
refuse a tool call whose arguments match, or check that the answer mentions something. They come
from `AGENT_RULES_FILE` (validated at boot; a bad file stops it) and each signed-in user's own list
(`/agent/rules`, Tools > Rules). A rule never allows, so no source can loosen another.

**A subagent is the loop engine run again** (`agent_runtime/subagents.py`, stage 120, off unless
`AGENT_SUBAGENTS=1`): the parent's tools filtered to its definition, never `ask_user`, map tools or
`spawn_subagent`, at `TurnContext.depth=1`, on the turn's own model, through the same
`run_tool_with_memo` path. Its calls count against the turn's caps, so it can spend the parent's
web budget. A user's own definitions are one `AGENT.md` each in the skills store (kind `agent`,
stage 130) and only narrow a child. `run_child` filters after preparing, because preparation once
added the skill tools to any list (it no longer does, stage 198: skills come only from the skills
plugin); check what a session BOUND, not what it was handed.

**Asking the user is one mechanism with two entrances** (`agent_runtime/ask_user.py`, stage 108).
The model may call `ask_user` (off unless `AGENT_ASK_USER=1`), and a plugin's `before_tool` hook
may answer *ask* for a call, which the host then will not run until the user approves exactly
that call. Either one ends the turn: the question is the turn's answer and a `question` SSE event,
and the reply is an ordinary next turn, joined to the request it answers. Nothing is held open, so
do not add a path that blocks a request waiting for a person.

**What a question shows is what runs** (stage 363).

- Show a command or code with `ask_user.code_block`, whole, and a name or a path with `code_span`. What the user
  does not see, they do not approve, and what the model wrote must not read as the agent's own words.
- The single loop makes an approved call itself, as it was shown, before the model's first step
  (`TurnLog.approved_call`). Do not hand it to the model to repeat.
- The reply to a question is told by the last turn in `session_memory`, so every finished turn is kept there,
  saved to the store or not.

`make_geo_analysis_tools` is the factory that hides: it lives in `extractors/geo_handles.py`,
not `agent_runtime/`, so a grep scoped to the runtime package misses `heatmap_image`,
`choropleth_image` and `kb_select_rows` and concludes they were deleted. It had a fourth tool,
`kb_run_geofunction`, until the analysis peer stopped offering it because it `exec()`'d
knowledge-base code in the agent's own process — Stage 19 of
`docs/agent-architecture-changes.md`.

The analysis toolsets load **only when files are attached** to the conversation
(`default_analyze_fn` in `agent_runtime/supervisor/graph.py`), with the boundary/geocoding/
terrain toolsets as the deliberate exception (`agent_runtime/graph_state.py`): they can produce
their own input (a fetched boundary, a fetched DEM) rather than only consuming an upload, so
gating them on `input_file_ids` would hide the very tool that fills that gap. `overpass_search`
(features of a kind in an area, from OSM, written to a file) is bound the same way in both
measuring peers, through `make_langchain_osm_tools`. Until 2026-10-08 only the search peer had
it, and analyze answered "schools within 1 mile of this box" by geocoding remembered names one
at a time (stage 38). `rs_embed_tools`
calls an external service at `RS_EMBED_URL` (default `http://localhost:8077` — inside a
container that means the container itself, not the host).

**There is raster analysis, though partial** — this said there was none for months after
`make_terrain_tools` had shipped. `dem_for_region` fetches USGS 3DEP elevation (no credential;
US coverage only — outside it the service answers 200 with a frame of NoData, which the tool
detects and refuses rather than drape a blank layer). `terrain_derivative` gives slope, aspect
or hillshade, `inundation_at_level` is a bathtub fill at a given height, and
`zonal_stats_for_raster` turns ANY single-band raster into per-zone columns on a polygon layer —
the shape `fit_zone_model` already reads, so elevation or flood depth can be fit beside the
satellite embeddings with no change to that tool. Band math, reclassify and multi-band work
still have no dedicated tool: route them through `execute_code` (rasterio is available) or a
GDAL algorithm via `qgis_processing_run`.

**A raster tool reads at most 40 million pixels at once** (stage 375), because one process answers
everybody. Open a raster through `_open_raster` in `terrain_tools.py`, which reads only the part
around the polygons when it is given a layer of them. Compute per pixel through `_by_rows`, and draw
through `drapable_geotiff`: a picture has at most 4,096 pixels on a side, and the result's `picture`
says so where the raster has more. Both give a raster with its northern row first, whichever comes
first in the file (stage 376).

**A value for each zone comes from all of that zone's pixels** (stage 386). Draw each zone by
itself, as `_in_each_zone` in `terrain_tools.py` does: in one drawing of all zones a pixel belongs
to the last zone that covers it, and zones overlap, as buffers do. How the embedding service's
library draws them is not known here, so it gets overlapping zones in parts that do not overlap
(`zone_sweeps.apart`), and `zone_sweeps.together` adds the parts up again.

**A tool must not hold a number for every pair of features** (stages 383 and 385), for the same
reason. `agent_runtime/feature_pairs.py` goes over the pairs of a join a part at a time (`pairs`),
counts neighbours without holding them (`pairs_within`), and looks beforehand whether a result with
a row for each pair fits (`check_room`). What does not fit raises `TooLarge` with the way on: its
hint reaches the model through `_fail`. The limits are at the top of that file and of
`analysis_spatial_stats_tools.py`. A library call that can hold much or run for minutes goes into a
process of its own through `fork_safe.run_watched`, which ends it with the turn, as `regionalize`
does. A thread cannot be ended, so a long loop of ours calls `turn_control.raise_if_cancelled()`.

**A tool writes a layer with `write_geojson`, never with `to_file`** (stage 384). GDAL lets no other
thread run until it has written a file, so the function writes a large layer in parts, in
`langchain_geo_tools.py`. `test_large_layers_are_written_in_parts.py` finds a tool that does not use
it.

A raster reaches the map as an actual layer, not only as a static picture: `add_raster_layer`
reads its bounds from the file itself rather than from a caller-restated box, specifically
because a restated box that disagrees with the pixels draws a plausible layer in the wrong
place and nothing downstream can catch it (`rag_pipeline/tests/test_raster_routing.py`). A
raster answer satisfies the map check because its result builds a layer, not because of the tool's
name: `map_layers.delivers_map_layer` asks the delivery boundary per tool result, and the
`_MAP_LAYER_TOOLS` set beside it (the `map_layer` flag, stage 204) is read only by tests (a name says nothing about whether the
call succeeded, which is how a failed `admin_boundary` once reported a layer). Before
that it took four tool calls to draw one GeoTIFF — `add_map_layer` and `add_raster_layer` each
rejected it once for being the wrong kind of thing the other one handles — which is the
practical reason the delivery contract below now names three routes, not two.

## Why this workload is a poor fit for multiple agents

Worth stating plainly, because the supervisor-over-peers shape invites the assumption that
adding agents adds capability. For THIS workload it mostly adds seams.

**The peers never run in parallel.** `decide()` returns ONE action per step and the graph
routes through conditional edges, so search/analyze/code execute strictly in sequence. The
usual justification for a multi-agent design — independent specialists working concurrently —
has never applied here. What we actually have is a sequential router over fragmented state.

**The work is one long chain over shared state, not separable subproblems.** A real request is
`admin_boundary` → `embed_zones` → `fit_zone_model` → `add_map_layer`: each step consumes the
previous step's artifact (a file_id, a GEOID column, a CSV of vectors) and its provenance
(which model, which date range, which resolution). Specialists pay off when subproblems are
independent and only their conclusions need to meet. Here almost every intermediate value is
needed downstream, so every peer boundary is a place for that value to be dropped — and it was.
Measured consequences, all from one exchange:

* The answer to "what resolution was that" (`scale_m: 10`) sat in the analyze peer's thread.
  The router sent the follow-up to the SEARCH peer, which has its own separate thread and had
  never seen it. (This bullet used to say the search peer "starts fresh every turn — started
  with 2 message(s)". That is wrong: each peer's thread is checkpointed on a stable child id
  and accumulates. The observation was real but came from a probe that sent no stable
  `thread_id`, so every turn minted `auto-thread-<uuid4>`. The fragmentation argument does not
  depend on it — state split across peers is the point, and separate threads are exactly that
  split.) It searched for 49 steps —
  drifting into SoilGrids *soil* clay — until the payload hit 66,275 tokens against a 65,536
  window and the turn died with a 400. One clay turn reached 199,605.
* `admin_boundary` must be registered in three peers under three different gating rules
  (25 `tools.extend` sites in `supervisor/graph.py`). One copy ended up nested inside
  `if input_file_ids:` — the exact gate its own comment said to avoid — so with nothing
  attached the tool did not exist, and every model fell back to embedding a rectangle around a
  city centroid. Two rounds of tool-description tuning could not fix a tool that was absent.
* The action ledger above exists ONLY to reunify what the peer split broke. It is a patch over
  the architecture, not a feature of it.

**What the split genuinely buys is not routing but a place to stand.** The structural checks —
`_MAP_LAYER_TOOLS`/`on_map`, `_has_execution_record`, the model-mismatch retry,
`_correct_artifact_claims` — work because they run OUTSIDE the loop and can force a retry. That
value is real and worth keeping: the in-loop LLM grounding audit read
*"the Clay v1.5 embedding … from the LGND Sentinel-2 collection"* over a gse raster as
well-supported, because the pages it cited were real; only the deterministic outside check
caught it. An agent grading its own trace misses what it got wrong, because the error and the
grader share a premise.

So the two jobs separate: **verification outside the loop is worth its cost; routing between
peers is not.** If this is ever revisited, collapse the peers into one loop with one context and
one tool list, keep the checks around it, and add token-budget trimming first — a single loop
reaches the context window sooner, not later. Design note:
https://claude.ai/code/artifact/a9fd7318-1125-4fa9-aa3d-0b2e45321f16

## One loop instead of the peers, by default

**The supervisor-over-peers path is frozen** (maintainer, 2026-12-01). New investigation and
development target the single loop. The peers stay as they are, still selectable
(`AGENT_LOOP=peers`, `agentLoop: "peers"`), and their tests stay green (they pin
`AGENT_LOOP=peers` where they run a turn). Do not extend them: a new capability, check or
attach point may work in the single loop only. A change that would cost effort to keep working in
the peers is not a reason to hold the single loop back.

A turn runs as ONE loop with one context and one tool list: no decider, no search/analyze/code
routing (`agent_runtime/single_loop.py`, stage 109). **The default since stage 167**
(`single_loop.DEFAULT`, decided 2026-12-02); `AGENT_LOOP` or a request's `agentLoop` picks either
loop. It is the same supervisor graph
with a fixed route and the loop in the analyze slot, so every check after the answer is written
is unchanged. That is the half of the section above that was worth keeping.

The loop's last message is the answer when the turn computed or delivered something. A turn that
only retrieved documents is still written by the standard answer writer, because the citation
format is a contract with the platform's frontend. The writer then gets the evidence and not the
loop's draft, which it otherwise copies, links missing; and a call that failed does not make a
turn one that computed (stage 159). Measured beside the peers on the six examples
× 3: 18/18 against 17/18, 22% less time, 25% fewer model calls.

Knowledge-search turns are measured on the prototype server with `gis_harness/kb_turns.py`
(stages 156 and 159 to 166): over three trials each, single 28 of 30 against the peers' 29, no
invented link in either, 181 model calls against 290, 1,684 s against 2,281 s. On those numbers it
became the default (2026-12-02). Only Lumen's deepseek-v4-flash is measured, and no other model is required ("No need, focus
on lumen", maintainer, 2026-12-02). A chat-only client is untested on it too, but the server-to-server chat-only
interface is to be retired (maintainer, 2026-11-30), so that one is not a condition. The dsh comparison in `dsh_proof/` is the measurement record
and keeps its own persona text; the runtime is `single_loop.py`.

## The conversation remembers what it DID

`session_memory` stored `{userQuery, answer}` — prose. Everything a tool produced was discarded
at the end of the turn, and the supervisor's decision payload (`_distill`) is built from
per-turn state, so on turn 2 it reports `has_evidence=False` / `has_analysis=False` /
`artifacts_produced=[]` however much turn 1 did. Routing to `search` was the correct read of
what it was shown. Measured: "do you use the original resolution of clay or do you downsample
it" became forty-nine keyword searches (drifting into SoilGrids *soil* clay) and died at
66,275 tokens against a 65,536 window — while `scale_m` sat in the previous turn's tool result.

`_ledger_rows` records one row per tool INVOCATION — `{tool, curated args, curated facts,
file_id, map_layer}` — into `session_memory._ACTIONS` (process-local, bounded, same lifetime as
the turn store). Two consumers, and both were needed:

* `_distill(..., for_decision=True)` adds `prior_turns_in_this_conversation` so the supervisor
  can pick `done`. Decision-only — the client payload is a per-turn record and stays clean.
* Synthesis gets `_prior_actions_note()` as a system message. This is the one that fixed the
  answer. With the ledger in the routing payload alone the decider still chose `search` twice;
  the answer only became right when the ANSWERING model could see the facts.

**The auditor needs the ledger too.** For a while only the answerer got it, and the grounding
audit still compared the answer against this turn's evidence and execution record. A follow-up
that correctly read the previous turn's gse parameters off the ledger ("64 dimensions, 7.645 m
per pixel") was therefore audited against material that never mentioned them and the answer
shipped with *"parts of this answer may not be fully supported by the retrieved evidence
(severity: high)"* stapled to it — the feature accusing itself of hallucinating, in front of
the user. `_ledger_lines()` is now shared: the same rendered rows go into the synthesis note
AND into `execution_context["prior_actions"]`, which both the LLM auditor
(`_format_execution_context`) and the deterministic reconciliation read. The map is persistent
too, so a layer added in an earlier turn still counts as delivered when a later answer refers
to it, for as long as the page has it: each row records its layers' ids, and
`map_control.on_page` reads them against the layers the page sent (stage 339). Read earlier rows
through `_prior_actions`, which applies that, and not from `session_memory` directly.

**All of it is process memory unless `AGENT_CONVERSATION_LOG=1`** (`agent_runtime/conversation_log.py`,
stage 135). The code's default is off, so a local run and the tests write nothing;
`docker-compose.yml` sets it to 1 for the deployment (the maintainer's decision, 2026-12-01). With the flag, each conversation has an append-only log in the file
store, and the stores that held this state write through it and read it back: the loop's history
(`code_loop.THREADS`), its compaction and saved long results, and session memory's turns, files
and ledger. A turn after a restart then sends the model the same request as without one.

- **New state a conversation needs to continue is an event in that log,** with a view derived in
  `_apply`. Do not add another process-local dict keyed by thread id.
- **Memory holds few conversations beside their logs** (`KEPT_IN_MEMORY`, stage 395). Read a
  history again; do not keep one.
- **The log never costs a turn.** A failed write or read is a warning and the turn goes on from
  memory. Keep it that way: no call into it may raise.
- **Nothing in it is edited.** A stream's history only grows (`messages`), or is replaced as a
  whole when what is stored is not its beginning (`reset`).
- A run's messages are written when the run ends, so a process killed mid-turn loses that turn.
  The peers' LangGraph checkpoints are not in the log.
- **A conversation can be rewound to an earlier turn** (`rewindTo`, `agent_runtime/rewind.py`,
  stage 183): each turn records a `mark` where it begins, and a `rewind` event cuts the view back
  to one. New per-conversation state in the log must be cut there too (in `_apply`'s `rewind`), or
  an edited message will still see what the dropped turns left behind. State kept outside the log
  needs its own cut: the file store keys a conversation by the request's `threadId`, and its
  dropped files stayed listed until the rewind hid them (`file_store.hide_files`, stage 183.1).

Three things cost a deploy cycle each and are worth not rediscovering. `tool_results` entries
are `{name, tool_call_id, content}` with content a JSON **string** — reading `output`/`result`
yields empty payloads while every hand-written unit test passes, which is why these tests build
artifacts through `extract_search_artifacts` instead. `graph.py` had **no module logger**, so
the first diagnostic raised `NameError` inside the recorder. And the field names are the
service's, not the user's: given `scale_m=10` the model still answered *"the available evidence
does not specify the ground-resolution"* — `_FACT_PHRASES` spells it out as "10 m per pixel",
and that is what turned it into *"generated at a 10-meter ground resolution"* with zero
searches.

## Named areas without an upload

Every polygon tool starts from a file the user attached, so "the embeddings for Champaign
County" was unanswerable without one — the user had to bring a boundary and know the GEOID
inside it. `admin_boundary` (`agent_runtime/admin_boundary_tools.py`) takes a state, county or
city NAME and returns a WGS84 GeoJSON that is already on the map and already shaped for
`embed_zones` (`zone_id_field="GEOID"`); `subdivide="tracts"` returns the tracts inside a named
county, which is the many-zone input that tool is for.

It reads the Census **TIGERweb** REST API, not Earth Engine, for three reasons: the agent
container has no `ee` and no Earth Engine credential (that lives only in the rs-embed service,
which authenticates as a service account rather than a person since 2026-10-01); TIGERweb needs
no credential; and it has the one layer Earth
Engine lacks — incorporated places. `TIGER/*/Places` is not in the EE catalogue at any vintage,
and GAUL/geoBoundaries stop at district, so a *city* boundary is simply unavailable there
(geoBoundaries has no ADM2 named "Nairobi" at all — Kenya's ADM2 are sub-counties).

`area` is the place name and `level` is the kind of place — that split used to be one argument
doing both jobs. `name` was ALSO the output filename, so a model that had just been told the
place in `name` correctly had nowhere to put it and asked again; `name` is now accepted as an
alias for `area` (either works) and the filename moved to its own `output_name`. Four wasted
tool calls on one measured sweep before this split.

Two behaviours are load-bearing. It matches `BASENAME`, not `NAME`: the latter carries the
suffix ("Champaign County", "Champaign city"), so matching it loses every county a user names
without saying "County". The mirror of that also has to work, and originally did not: matching
BASENAME literally meant `area="Champaign County"` found nothing, and the LIKE fallback
searches BASENAME too, so the caller got a dead end with no candidates. `_name_variants()`
therefore tries the name as given AND the name with that level's own suffix removed (County,
Parish, Borough, city, town, …), in both the exact match and the fallback. Watched live:
gpt-oss:120b spent three tool calls guessing `"Champaign County"/Illinois` →
`"Champaign County"/IL` → `"Champaign"/IL` before it landed. And a name matching several places is REFUSED with the candidates
listed — 16 incorporated places are named Springfield and the first is in none of the states
anyone means, so picking one silently is the failure that matters.

Registering it forced a related change: the zonal tools were gated on `input_file_ids`, on the
premise that a polygon layer could only arrive by upload. That premise is gone, and leaving the
gate would have hidden the tool that consumes what `admin_boundary` produces — the model would
fetch a county and have nothing to embed it with.

Measured, and worth knowing before pairing them: Champaign County's 48 tracts need **1140** tiles, each a
request to the imagery provider. `embed_zones` has no cap, because what a cap leaves out is missing from the map
and the picture does not show it. Its plugin counts the tiles before a sweep instead (stage 381,
`agent_runtime/zone_sweeps.py`): above 300 the user is asked, above 3,000 the sweep is refused, and one that ran
out of its 15 minutes is not started again for half an hour. The count has to be the service's own, so
`test_zone_sweeps.py` holds it to the reference sweep; change how tiles are laid in one place and change the other.

## Code execution

`execute_code` runs per-run Docker: `--network none`, read-only root filesystem, dropped
capabilities (`agent_runtime/code_execution.py`). A **separate** install phase has network for
pip, and nothing of the conversation's (stage 368): it mounts the two folders it writes, and pip takes
ready-made packages only (`WHEELS_ONLY`), because building one runs the package's own code there.
Consequences: code cannot fetch anything at runtime — an API call belongs in a tool in the agent
process, not in generated code — and abnormal exits are translated
(`_diagnose_abnormal_exit`: 137 is the OOM kill, 139 a segfault) because the raw signal
surfaced as an empty stderr.

**A calculation starts no more threads than it has processors** (stage 387). numpy, scikit-learn and
torch count the machine's processors, whatever `--cpus` says, and beside other programs their
threads mostly wait for one another: two regressions took 11 s instead of 0.1. So a new container
that calculates gets its processors from `code_execution.processor_args`, and an image of ours sets
`OMP_NUM_THREADS=1`. Set that too when you run several test processes at once.

**Public data reaches the code through the agent, and the sandbox stays offline.**
`fetch_public_data` (`agent_runtime/public_data_tools.py`) downloads one URL into a
conversation file, which `execute_code` reads through `input_files`. The URL must be HTTPS GET
to a host on an allowlist: Census, USGS, OpenStreetMap Overpass and Chicago open data by
default, replaced by `AGENT_PUBLIC_FETCH_HOSTS`. Every address the host resolves to must be
public, redirects are re-checked hop by hop, and size and fetches per turn are capped. It is
off unless `AGENT_PUBLIC_FETCH=1`, and while off the decider is not told it exists
(`requires_flag` in `capability_registry`). Do not give the sandbox a network instead. A
container with network reaches whatever its host can, not just the internet, and the code it
runs is written by a model reading untrusted text. Stage 34 of
`docs/agent-architecture-changes.md` has the measurements. With `AGENT_PUBLIC_FETCH_SERVICE_URL`
set, the gateway's fetch proxy makes the download instead (below, stage 284).

**Whatever follows a link that somebody else wrote checks every address it leads to** (stage 401).
`requests` follows a redirect anywhere, so do it by hand, as `staging._open` and
`web_fetch._http_get` do. A file that is loaded gets its name only when all of it is there, and never
the name of a file from another place: `staging._free_name`.

**With `AGENT_CODE_BRIDGE=1`, which no release sets, code calls five functions of the agent's while it
runs** (`agent_runtime/tool_bridge.py`, stage 49). Each belongs to a plugin and to the tool that a guard
knows it by (`BELONGS_TO`, stage 377), and goes when its plugin does. A new function needs its row
there. Only the runs of `execute_code` have the bridge (`execute(bridged=True)`): a user's tool, its
tests and its guard run through the same `execute` and must not.

**Code that needs a network runs on its user's JupyterHub** (the maintainer's decision, 2026-12-22,
stage 368). What was built to give the sandbox one (the egress proxy, a user's levels, hosts, keys and
packages) stays in the code, switched off: no release sets `AGENT_CODE_EXEC_EGRESS`.

- `test_sandbox_offline.py` builds the `docker run` of a run, a live kernel and a user's tool under each
  release's profile, and holds each to `--network none`. A new kind of container for such code joins it.
- A run that looked for a network says first that there is none (`ExecResult.no_network`). Where a plugin
  has another way to what the code wanted, its `result_note` says so, after `code_execution.went_without`.
  The core names no such plugin.

**An input is staged under its file_id and its filename, and a file_id the code names is an
input.** `_build_staging` (`agent_runtime/langchain_exec_tools.py`) gives every staged file both
names in `/work`. Files are staged from three lists: the conversation's files, `input_files`, and
every minted id (`file_` plus 12 hex digits) that the code, or an entrypoint file, spells out
literally. A model holding a tool's `file_id` writes `gpd.read_file("file_…")` and lists nothing.
It did that in all three live turns of 2026-10-08, and each turn paid one or two extra runs to
find out. A named id goes through `get_file_record`, the owner check a listed id gets
(Stage 30). Another user's id is refused with the same message as an id that was never minted.
S30.7 has the trace.

**A conversation file the code names by filename is an input too, and an input the run rewrites
is an output.** A tool's answer names its file both ways, and `gpd.read_file("Champaign_County.geojson")`
failed first runs exactly as the bare id did. `_conversation_files_named_in` stages every file of
THIS conversation and THIS owner whose filename the code names as a whole name (`./x.geojson`
counts, `my_x.geojson` does not), the newest per name. It looks only through `find_files` scoped
to the session, with the owner compared exactly: never the unowned legacy pool, never another
conversation of the same user, never a path. It never changes which file a name already means:
a name a listed or attached input owns keeps its owner, and a name the conversation's workspace
holds is left alone, because that file is one an earlier run wrote. Since a name in the code may
be the file it is about to WRITE, `CodeExecutor.execute` treats a staged name as an input only
while its bytes still equal the source (`_rewritten_inputs`, `filecmp` against the store copy).
A rewritten one is persisted as an artifact, copied back to the workspace, and its manifest row
hashes the bytes the run read. Before this, `gdf.to_file("schools.geojson")` over a staged
schools.geojson succeeded and the file existed nowhere afterwards. S30.8 has the details.

**What a run writes and prints has a limit** (stage 393): 4,000 MB in its folder and 50 MB of text. `_too_much`
looks once a second, and nothing of a run that it stops is kept but the code.

**A tool makes a temporary folder with `scratch.folder`, never with `tempfile`** (stage 393). The folder goes when the
tool's call has really ended, also where the turn went on without it.

**The host follows no link that sandboxed code leaves** (stage 352). A run or a live kernel writes in folders
that the host reads and writes as itself, so a link there would lead it to a file of its own. Get a
conversation's folder from `session_workspace_dir`, which drops the links that lead out of it, and copy a
whole one with `_copy_tree`. A new folder that a container can write needs `drop_links` when the container
has ended and before the host reads it. **Never mount a conversation's folder in a container** (stage 360).
About 25 places look at a path in it and then open the file, which is safe only while no sandboxed code has
the folder itself: a run works in a copy, and a live kernel in one that it keeps.

**QGIS works in a container of its own, on copies of its call's files** (stage 370, `rag_pipeline/qgis_job.py`).
Some of its algorithms run Python or make web requests, so it must not run beside the agent's keys, disk or network.

- A QGIS tool passes what the model wrote through `Job.place`, runs the worker with `Job.run`, and keeps what was made
  with `Job.keep`. Start `qgis_process` no other way, and pass what the model reads through `Job.told`: a path of that
  folder means nothing once the call has ended.
- Only local mode has QGIS as a child of the agent, with the variables that QGIS reads and no others (`_QGIS_READS`).
- `qgis_pyqgis_worker.py` is sent into the container as text. It imports nothing of ours and is imported by nothing.
- The tests use the stand-in of `rag_pipeline/tests/qgis_stand_in.py`. What only QGIS itself can show, such as how it
  names an output, has to be tried with the agent's image.

**Nothing in the agent's process opens a pickle** (stage 371), because opening one runs the code in it, whoever made
the file. `test_no_peer_execs_stored_code.py` reads the source for it. Such a file is read with `execute_code`.

**The agent's process opens a geodata file and nothing that the file names** (stage 373, `agent_runtime/gdal_formats.py`).
A virtual raster is a small text that names other files or addresses, and GDAL goes there. So `agent_runtime` leaves such
formats out as it is imported, and turns off GDAL's web requests. NetCDF and HDF files are among them.

- GDAL reads the list while it is loaded. So import geopandas, rasterio, pyogrio or fiona inside a function, and a new
  program that opens geodata imports `agent_runtime` first.
- `gpd.read_file(url)` fails in our processes. Download the file, then open it. Rasterio's
  `calculate_default_transform` fails too, with "Unknown GDAL Error", because it builds a virtual raster;
  `terrain_tools._to_lonlat_grid` computes that grid itself.
- When `test_sandbox_geodata.py` fails after an update of the libraries, they brought a new format. Put it on one of the two
  lists: does such a file name another file, or ask a service?

**Children start through `agent_runtime.fork_safe.run`, never `subprocess` directly.** On macOS,
once the agent process has reprojected anything, a `fork()` of it can die before `exec`: PROJ's
fork handler closes its proj.db handle in the child, Apple's SQLite reports the failed close
through `os_log`, and `os_log` reads a mapping the child never inherited. On the maintainer's Mac
every later `qgis_process` returned -11 with empty output and every `execute_code` "failed during
dependency installation", and neither program ever ran. `fork_safe.run` starts the child with
`posix_spawn`, which runs no fork handler; off macOS it is `subprocess.run` unchanged, and the
deployed Linux container is unaffected, so no CI run will show this. A source scan in
`test_fork_safe.py` fails on a direct `subprocess`, `os.fork` or `multiprocessing` start, and a
test fake has to replace `fork_safe.run`, the function the module calls. A library that forks on
its own is not covered: joblib's loky pool calls `os.fork()`, and `esda.G_Local` starts one by
default (`n_jobs=-1`). `scripts/repro_macos_fork_crash.py` reproduces the crash in under a second.

**A baked image saves nothing on its own.** `pip install --target` sets
`ignore_installed=True` — pip does not consult the image's site-packages — so a package baked
into `AGENT_CODE_EXEC_IMAGE` is reinstalled on every run regardless. `sandbox/Dockerfile`
promised that saving for a long time without delivering it. What delivers it is
`preinstalled()`: the executor runs the image once per process (`--network none`,
`--read-only`, same posture as a real run), asks `find_spec` which of `_IMPORT_TO_PIP` it can
import, and drops those from the install list. It is PROBED, never declared, because a
declared list drifts: an image that stopped shipping a package would suppress an install the
code needs and die on `ModuleNotFoundError` with nothing naming the cause. Every probe failure
returns the empty set, i.e. exactly the old behaviour. Only unconstrained specs are dropped —
`geopandas==0.14` must never be satisfied by whatever the image happens to carry.

**A conversation's installed packages persist, and are mounted rather than copied.** One run's
`pip install` is importable by the next (`workspace_deps_dir`). The cache is *bind-mounted* at
`/work/.deps`, not carried through `_copy_tree`, because a site-packages tree is tens of
thousands of files and copying it in and out of every run would cost more than the install it
replaces — which is also why `_copy_tree` still skips `.deps` unchanged. It mounts **read-only
for the run** and writable only during the install phase: the cache outlives the run, so code
that could write to it could leave a shadowing `numpy.py` for the next turn to import. Two
consequences that bit during the change: pip leaves an existing copy in a `--target` directory
alone and only warns, so the install phase needs `--upgrade` or a cached package silently pins
whatever arrived first; and a directory's mtime only moves when an entry is added or removed,
so a workspace must be `utime`d on use or the TTL sweep deletes a live conversation.

**Installs are pinned to the image's own versions, and that is not optional.** `--target` sets
`ignore_installed=True`, so pip re-resolves the FULL transitive closure of anything requested
and writes its own numpy and pandas into the cache — which precedes site-packages on
`PYTHONPATH`. Measured: with the image on numpy 2.4.6, `pip install --target … numpy==2.3.0`
put 2.3.0 in the cache and the NEXT run imported 2.3.0, for the rest of the conversation, while
the model was told `installed: []`. That is an ABI hazard, because the image's rasterio and
geopandas were compiled against the version it shipped. So the probe reports `{name: version}`,
not just names, and every install carries a constraints file built from it
(`_constraints_text`, `AGENT_CODE_EXEC_PIN_IMAGE=0` to disable): a genuine conflict now fails
with pip naming it, which beats a segfault three tools later.

**A library that cannot follow numpy is adapted at its import, not by moving numpy.** pysheds
0.5, the newest release, calls `numpy.in1d`, which numpy 2.4 removed, so every D8 routine failed
in the sandbox while the pins above held numpy where it belongs. `sandbox/pysheds_support.py`
(loaded by a `.pth` file, so it reaches a pysheds in `/work/.deps` too) acts only when
`pysheds` is imported. It restores `in1d`, puts numba on `sys.path`, and copies in numba kernels
compiled at build. numba lives in `/opt/pysheds-private`, not site-packages, because esda uses
numba whenever it can import it and recompiles on every run (a `Moran_Local` went from 0.0 s to
8.2 s). Without the baked cache, pysheds spent ~40 s of a 60 s run compiling.
`sandbox/check_hydrology.py` fails the build unless each hydrology library delineates a basin
of known area. An import check would have passed. Architecture S12.11.

**A cache entry is only trusted if its install finished.** `cached_dep_names` requires a
`RECORD` inside the `.dist-info`, and a failed or timed-out install evicts the cache
(`_evict_torn_cache`), except where pip found no such package, because that ends before pip writes
(stage 368). pip moves the package tree and its metadata into `--target` as separate
steps, across a bind-mount boundary so it is a copy rather than a rename; a kill on the install
timeout leaves metadata with no package beside it, and trusting the directory name alone would
suppress the reinstall for the life of the conversation. Both evictions rename the directory
aside before deleting it, because another run of the same conversation may have it mounted into
a live container — the analysis peer and the code peer share the `::codeexec` session.

**A notebook can have a live kernel, which keeps a copy of the conversation's folder** (stages 210 and
360, `agent_runtime/live_kernels.py`). `notebook_execute` runs cells in an IPython kernel kept alive in
the sandbox, one per notebook, reaped when idle. The container keeps `--network none`:
`kernel_bridge.py` runs inside it and relays the kernel protocol over its stdin and stdout.
`KernelFolder.exchange` carries over what changed on either side before a call's cells run and after
them, deletions by a cell included, so a file a cell writes is in the conversation's folder when the call
ends, not before. The dependency cache is mounted read-only. Every
notebook tool call sends the notebook to the page as a `notebook` event, and the pane runs cells
only through the panel actions the plugin declares. To ask about cells, the user selects them and
writes in the chat (stage 210.4). The request names only the notebook and the cell indexes
(`notebookSelection`), and the plugin's `step_context` reads the cells from the saved file; never
take a cell's text from the page. A number a person reads counts cells from 1, and a tool argument
counts from 0 (stage 210.3); a range past the last cell is refused, never clamped (stage 322.1). A kernel can also run on a JupyterHub instead (`AGENT_NOTEBOOK_KERNEL=hub`,
`platform_jupyter/hub_kernel.py`, stage 193.3): a plugin adds a backend
with `live_kernels.register_launcher`, and the notebook tools do not change. Whoever may have none there
(`available`) has theirs in the sandbox (stage 368). Its files and packages
are the hub's; the result and the pane say so. The hub home's files are read with `hub_files` and
`hub_fetch` (stage 193.4), which copy into the working directory as `hub/<path>`; such a copy's hub kernel starts beside its original. `hub_save` and `hub_manage` write to it
(stage 193.6): an overwrite, a delete and a revert ask first (`hub_write_question`), and no producer
hard-codes `overwrite=True` on the downloads it offers. With `AGENT_PLATFORM_JUPYTER_AUTH=jwt` (stage 193.7) the hub is reached
as each signed-in caller: their own platform JWT (`User.credential`, never logged) signs in at the
hub and mints a one-hour hub token for them (`hub_auth.py`); no shared hub token is configured. Behind the gateway the
front does that, and the agent asks it (stage 362). So reach the hub through `platform_jupyter.settings()` only, and ask
again for what outlives an hour, as a kernel does (`HubChannel._sign_in_again`). A project on
the hub is worked on in place (stage 193.8, `hub_project.py`): `hub_read`/`hub_write`/`hub_edit` keep
a restore point before each change, `hub_shell` runs a command over a kernel in its folder and asks
the user every time (no panel button runs one), and the hub kernel starts the kernel the notebook
names (`hub_kernels`, the pane's dropdown). A user may choose, per conversation, that its code runs on their
hub (stage 193.9, `hub_run.py`): the composer's toggle sends `codeOnHub`, `restrict` leaves
`execute_code` out, and `hub_run_code` asks before every run (unless bypass answers it, stage 332) and copies what it wrote back with file_ids. Without
the toggle the agent may still propose one run there, for what the sandbox does not have (stage 368). That question
has no `kind`, so no plugin can answer it for the user. **Someone the hub does not let in is someone without a hub**
(`hub_auth.Refused`, stage 368), for ten minutes or until their next platform token. Ask `hub_kernel.allowed()`, which
asks the hub nothing, before you offer anything of it. The hub
is Linux without root: `hub_conda_kernel` (stage 193.10) makes a conda env in `~/envs` and registers
it as a kernel started through `<conda> run -p`, because a kernelspec does not activate an env. A user's
own tool plugin may run on their hub instead of the sandbox (stage 193.11): runners are registered
(`sandboxed_plugins.register_runner`), the user chooses per plugin (`user_skills.set_runs_on`), and
someone else's plugin stays in the sandbox, where it reaches at most the hosts it declared. On a route no turn says who
asks, so what reads `identity.current_user()` answers there for nobody: pass the user on, as `runners_available(user)`
does. Every plugin has a
settings page in the Tools tab (stage 193.12), and a user may allow a host a plugin declared for that
plugin only (`user_skills.set_plugin_hosts`, `allow_hosts`), within their level and the deployment's.

**A conversation's working folder goes after 72 hours without use.** So whatever a user makes there has a
copy in the file store. A notebook's is made by `keep` (stage 398) after each change. A new way to change
one calls it, or the change is lost on the fourth day.

**A kernel is somebody's** (stage 396). To make room, `live_kernels` ends a person's own idle kernel, or
somebody else's that nobody used for five minutes, never one that runs a cell. Whatever ends a kernel
without its user's word goes through `_take`, which keeps the reason for their next call. What a kernel
sends is not trusted to be small: `PipeProcess` and `protocol.execute` each have their limit. What the page
starts or asks by itself (a kernel for a notebook just opened, its state every five seconds) ends nobody's
kernel (`ensure(evict=False)`) and takes no turn's place: its button says `"record": false`, for a call that
only looks (stage 406).

**A loaded skill's files are in the workspace.** `load_skill` copies the skill's directory to
`skills/<name>/` in the conversation's workspace, so a run finds its scripts and assets at
`/work/skills/<name>/` (`skills.stage_skill_files`, stage 114). It writes through
`session_workspace_dir`, as `staging.py` does, because a run's own staging takes plain filenames
only. Files carried in and left untouched are not outputs, so the skill is not offered back as a
download.

**A fix should be a patch, not a re-emitted program.** `write_workspace_file` /
`read_workspace_file` / `edit_workspace_file` act on the conversation's working directory
host-side, and `execute_code(entrypoint="main.py")` runs a file already in it — so changing
line 40 of a 200-line script is one exact-match replacement instead of the whole script again
through a full LLM round trip. `edit_workspace_file` refuses a snippet that does not appear
exactly once, because replacing one of three identical lines produces code that runs and is
wrong. These are registered only when there IS a durable workspace (`graph_runtime.py` wires
`execute_code` without a session), and the agent's general file tools cannot substitute: they
see stored files only, and turn a bare filename into a managed store output, so they would
appear to edit the workspace while never touching it.

Three guards on that surface were each a live escape before they were closed. `entrypoint` is
resolved through the same boundary as a written path and its failure is REPORTED, not
swallowed — validating only the copy read for dependency inference still ran `../outside.py`.
Reserved directories are matched case-INSENSITIVELY, because `Path.resolve()` does not
canonicalise case and `.DEPS/numpy.py` therefore walked straight past an exact-match check into
the dependency cache. And a workspace key is a slug PLUS a digest, since the slug maps every
unsafe character to `_` and truncates, so client-supplied thread ids `sess:42` and `sess_42`
shared one directory — and now would have shared a package cache.

**A polygon and a date range are no longer exclusive.** `embed_region` takes `start`/`end` and
embeds a RECTANGLE; `embed_zones` embeds the polygon but took only `year`. So "the clay
embedding of Urbana for 2025-03-01..2025-05-01" forced a silent trade — the agent kept the
dates and quietly returned a rectangle around the city centroid instead of the city. The zonal
service request (`ZonesReq`) now accepts `start`/`end` and prefers them over `year`
(`TemporalSpec.range` was already there, one line below the `year` branch), and `embed_zones`
passes them through. Both or neither: half a range would become a whole-year composite, which
is the same quiet substitution in a new place. NOTE that the service file
(`examples/webapp/server.py`) is UNTRACKED — rs-embed gitignores `examples/**` — so that half
of the change lives only on the deployment and in `~/webapp-backups/`.

**The agentic CLIs are detached, and nothing may rely on them** (stage 171, the maintainer's
decision of 2026-12-03). opencode and Claude Code could once replace the code peer
(`AGENT_CODE_PEER`, a request's `codePeer`), and admin mode used opencode as its engine. They
were experiments and backup plans, never what users ran. Their modules, Dockerfiles and tests are
in `experiments/cli_peers/`, which no agent code imports. The code peer is always the built-in
one, and a request or a deployment naming a CLI selects nothing. Do not wire one back in, and do
not design new work around one: admin mode's engine is the agent's own loop.

**A Claude subscription token is an inference credential, and it still will not run the
agent.** `CLAUDE_CODE_OAUTH_TOKEN` from `claude setup-token` is scoped `user:inference`; sent as
`Authorization: Bearer` plus `anthropic-beta: oauth-2025-04-20` it authenticates `/v1/messages`
and returns real tool calls (sent as `x-api-key` it is a 401 — that is the whole of the
"it is not an API key" story). `build_llm` accepts it, so Claude is selectable as an ANSWERING
model with no API key. What stops it is commercial, and the API says so itself: *"Third-party
apps now draw from extra usage, not plan limits."* The plan's included quota covers Claude Code,
not an app built on the same token, so a turn 400s until someone adds extra usage — which is
metered spending, i.e. an API key by another name.

**Users' own subscriptions cannot run turns here, by the providers' terms** (read 2026-12-22).
Anthropic "does not permit third-party developers" to route requests through users' Free, Pro or Max
credentials, and tells products to use API keys (code.claude.com/docs/en/legal-and-compliance).
OpenAI's Sign in with ChatGPT terms let an app spend a user's plan only from "the user's local runtime
or a remote runtime only that user controls", and do not let the token be stored in a remote or
managed environment. A shared server is neither. A user's own API key is the route: OpenAI, AnvilGPT
or Lumen, where a key spends its creator's coins. That is not built.

## Recording why, not just what

**Every architectural change is documented with its reason, in the same commit that makes it**,
in `docs/agent-architecture-changes.md`. This is that rule, and this paragraph is what the doc
itself points back to when it says the rule "is recorded in AGENTS.md" — keep the two in sync if
either changes. The doc exists because the alternative was tried: it was reconstructed once, by
five parallel passes over 408 commits, and could only recover the reasons someone had happened
to write down. Most of this file's own most useful facts — the four env vars that fail silently,
why `full_pipeline` is gone, why a term query against `owner_id` matched nothing — read exactly
like entries from it, because that is what they are.

An entry needs the reason **with its measurement** (*"266 s and 16 iterations"*, not "this was
slow"), and, when it revises an earlier decision, why the first attempt was wrong — the
correction is usually more instructive than the change. "Reason not recorded" is a legitimate
entry where it is genuinely true; a plausible-sounding reconstruction is indistinguishable from
fact once it is written down, and worse than an honest gap. Prompt revisions and tool signatures
count as architectural — a capability paragraph drifting behind the peers that actually bind a
toolset is exactly the kind of change this file exists to catch.

## The published capability atlas

`docs/spatial-toolkit.html` is the tool inventory as a reader-facing page, enumerated from the
running container and published as an artifact that is updated **in place at the same URL**.
It goes stale silently — it sat for eleven days missing `admin_boundary`, `embed_zones` and
`fit_zone_model`, and still told readers the embedding tools "need a region — draw one", which
`admin_boundary` had made false. Re-enumerate and update it whenever the tool surface, the
delivery contract or the stated limits change. `docs/README.md` says how.

## Where the pieces are

`docs/system-components.md` maps the running system — page, gateway, HTTP surface, agent runtime,
tools, sandbox, storage, external services — and then says why the gateway is separate from the
agent, what moved into it and what must not.

Read it before moving anything across that boundary. One of its conclusions is easy to get wrong
from first principles: `thread_id` is not a label — it hashes to the sandbox workspace directory,
so minting a fresh one per request silently hands every turn an empty `/work`.

## The agent KB and extraction

The extraction work merged into `prototype` on 2026-10-08 (PR #83, merge `aca61d7`). It turns
knowledge elements into blocks, method units and publication specs the agent can search, plus an
importable method library. [`extractors/EXTRACTOR_DESIGN.md`](extractors/EXTRACTOR_DESIGN.md) is
its contract. DEVLOG M8.1–M8.71 holds its history, and
[Stage 50](docs/agent-architecture-changes.md#stage-50) summarises it.

**Three KB backends, and which one answers.** `agent_kb_search` checks them in this order:

1. **Postgres** (`AGENT_KB_DB=1`, `extractors/kb_db.py`). The agent's own record, the `agent-db`
   compose service. It is checked first whenever the flag is set and no client is injected.
2. **OpenSearch** (`AGENT_KB_BACKEND=opensearch`). The `iguide_agent_*` indices exist only on the
   **prod** cluster, which is the website's infrastructure, not the agent's.
3. **The local JSON store**, the default. On a machine that has never run an ingest it is empty,
   and an empty store answers `count: 0`, which reads as "the corpus does not cover this". So the
   result's `note` says that the store is empty.

The server's log says at the start which store it reads and how much is in it (`agent KB: …`), and
`python -m rag_pipeline.search.agent_kb` says it at any time (stage 397).

`kb_method_search` and `get_method_contract` read Postgres under the same flag and fall back to
the library's registry. `get_kb_block` and `kb_for_elements` take the same order as the search
(stage 51), so every id a search returns can be fetched: a block, a unit, a method spec or a bare
element id (checked on a real Postgres, 2026-12-22). They hold only what was extracted. A platform
element the record knows nothing about answers `found: false` with a `note` on what to do: its file is
loaded with `stage_element`. A new way to find nothing gets such a note too (`_missing`).

**What is deployed (checked on the VM, 2026-10-10).** `agent-db` is running and serves search
from a **static** copy: 543 elements, newest row 2026-08-29, `ingest_run` empty. The extraction
bundle (`AGENT_EXTRACTION`) is **on**. It is set by `docker-compose.extraction.yml`, which `.env`
lists in `COMPOSE_FILE`, not by a line in `.env`, so `grep .env` reports it missing. Read
`docker compose exec agent-api env` instead. **The ingestion service is not deployed.** The
`metadata-extraction-server` container (`/ingest`, `/webhook`, port 5001) exited weeks ago, from
an image older than the merge, so nothing new is extracted. Even if it ran, it would not update
Postgres. Where each store lives and how to roll it back:
[persistent-state.md §6](docs/persistent-state.md#6-the-agents-knowledge-base-record--postgres).

## Verifying UI and delivery changes

For anything the browser renders, load the running prototype and drive the real gesture before
calling it done. API-level checks reported success while the map was broken twice: MapLibre
mounted in a `display:none` container never fires `load` and freezes its canvas, and a layer
delivered three times buried a density surface under raw points. `"tests pass"` and `"the SSE
stream contains the event"` are necessary, not sufficient — count the layers on screen and
confirm the render mode. `npm run browser:map` does so for a layer of areas, a picture and a
`map_action`, from the colours of the map's canvas (stage 402). Extend it when you change how something
is drawn, and bring layers into view with `fitLayers`, not `fitView`, or an earlier one is lost.

A recorded turn can be put back on screen without the server that produced it:
`python -m gis_harness.screenshots <run dir>` replays each `<task>.events.jsonl` through the
page's own client and writes `<task>.png` (`map-ui-prototype/README.md`, "Replaying a recorded
turn"). That is evidence of what the user saw. It does not replace driving a live change.

## Who is calling, and which deployment this is

Four named modes, exactly one active (`AGENT_MODE=dev|demo|token|local`,
`agent_runtime/deployment_mode.py`), replacing three booleans whose eight combinations included
five that made no sense (*"settings hidden AND a key required"* demands a credential with no
field to enter it in). An unrecognised value **raises** rather than falling back — this selects
security behaviour, and a typo silently resolving to a working mode is the failure that would go
unnoticed on a public host. `dev` is the team, gated by `AGENT_CHAT_API_KEY` exactly as before.
`demo` hides connection settings and pins the model to `DEMO_MODEL`, for a link handed to an
audience. `token` identifies the caller by the I-GUIDE platform's own JWT and scopes
conversations and files to them. **The mode never decides the API key** — that would make
`AGENT_MODE=dev` mean "harmless" on a laptop and "wide open" on the public dev tier, which is
the same value describing two different risks.

**Identity, in token mode.** The agent is served from `agent.i-guide.io`, same registrable
domain as the platform, so its one-hour HS256 access cookie arrives on its own — no token
exchange, no signed download URLs (`agent_runtime/identity.py`). Four choices are load-bearing
because each is a way this fails open if reversed: `algorithms=["HS256"]` is pinned (trusting
the token's own `alg` accepts a `none`-signed forgery); `exp` is required; a missing or
non-numeric `role` is refused, never defaulted (0 would be the most-privileged caller); and
expiry raises separately from invalidity, so a client can tell "refresh and retry" from "stop."
The platform's role scale runs **backwards** — lower is more privileged — and is sparse (6, 7, 9
are not roles), so `identity.ROLE_NAMES` lives next to the scale it names rather than as a
second copy in TypeScript that stops matching the day the platform adds a tier.

**What one person may keep has a limit** (stage 391, `AGENT_FILES_MAX_MB_PER_USER`). `file_store`
counts it as it stores a file and raises `StoreFull`, whose message says how to make room. Code that
stores a file and catches everything lets that one through, or says in its result what was not
stored. A request that is too large is refused before it is read (`request_contract.limit_bodies`);
a new Flask app of ours calls that too.

**Ownership.** Every file and conversation id is effectively a public link once printed into an
answer, so both are checked at the edge: `GET /agent/files/<id>/download` and the routes that
take a conversation id verify the owner before doing anything else. `get_or_create_memory` itself
does not; the chat routes call `assert_owner` on the id the turn will use, which is
`memoryId or threadId`, because a check on `memoryId` alone let a `threadId`-only turn into
another user's conversation (S9.14). That check covers the conversation DOCUMENT only. All the
agent's other per-conversation state is keyed by the `threadId` the client chose: the
checkpointer's peer threads, session memory, files and ledger, the sandbox and Claude-peer
workspaces, staged inputs and lineage. So the chat service scopes that key to the signed-in
caller (`agent_runtime/thread_scope.py`, S9.15). New per-conversation state must be keyed by
the thread id the agent is handed (`state["thread_id"]`, or `child_thread_id` of it), never by
the request's raw `threadId` or the file store's session. A mismatch answers
**404, not 403** — a 403 confirms the id exists and turns the endpoint into an enumeration
oracle. The one gotcha worth knowing before touching an ownership query: `owner_id` is mapped as
analysed `text` with a `.keyword` subfield, and a `term` query against the bare field compares
against **tokens**, not the whole value — `owner_id: "http://cilogon.org/serverE/users/137206"`
tokenises to `http`, `cilogon.org`, `users`, `137206`, none of which is the id, so a query against
the bare field silently matches nothing. Query `owner_id.keyword`. The regression test for this
used a fake OpenSearch that compared the stored value directly and could not have caught it —
the fake had to learn to model analysis, and the fixtures had to stop being single-token strings
like `"alice"`, which is exactly why the bug hid in a passing suite.

**What someone may do is a right, not a role comparison** (`agent_runtime/access.py`, stage 365): `access.may(user, right)`
for `use`, `create`, `share` and `moderate`. The profile gives each to a role, and an admin may name a person for it
(`access/people.json` in the file store, never the repository, which is public).

- Ask it in the store that does the thing (`user_skills._require_user(user, "create")`), and send the page why not
  (`access.refusals`). Never compare `user.role` for one of these: a named person would be refused.
- Being an admin is still a role (`_require_admin`). Naming makes nobody one.
- A right holds only where people sign in. So a server whose profile says who may use it does not start in dev or
  demo mode (`access.check_mode`, stage 379).
- A plugin that takes a right says so (`Plugin.right`), and is then no part of the turns of someone without it.
- `/agent/access/requests` answers someone every other route refuses, so behind the gateway the front answers it.

**Platform tiers.** `PLATFORM_TIER=dev|prod` (`agent_runtime/platform_endpoints.py`) is one
switch for what would otherwise be four separately-set hosts a deployment can leave
half-changed — the frontend, the backend, the OpenSearch cluster this agent's own conversations
live in, and this agent's id in that frontend's redirect allowlist. (Prod's cluster is
deliberately absent from the table, so a prod deployment names it in `OPENSEARCH_NODE` — Stage 12.) `SEARCH_TIER` is deliberately
separate from `PLATFORM_TIER`: which platform mints your tokens and which knowledge base you
search are different questions, and running the dev platform against the prod corpus is
ordinary. Any setting can be tiered (`tiered_env`), with the tier as the fallback and an
explicit env var always winning — except for a credential or an index name, where the
precedence reverses: the tier-specific variable (`OPENSEARCH_PASSWORD_DEV`) wins over the bare
one, because no value for a secret lives in this repository for the table to supply, and a stale
bare variable must not silently pin every tier to one credential. **The general rule, paid for by three
separate silent failures in one afternoon:** anything the platform assigns per tier belongs in
the `_TIERS` table, not in a standalone env var — a value that lives beside the table but not in
it does not move when the tier does, and each time it happened it looked like a different bug
(a stale cookie name, a redirect id from the wrong platform, a credential paired with a host it
did not belong to).

Host-specific detail — which tier is live, the actual cluster addresses, the redirect ids — is
operational and changes independently of this file; read `platform_endpoints.py`'s own
module-level comments for the current, dated state rather than trusting a value copied here.
`docs/persistent-state.md` is the reference for what each store holds and who reclaims it,
companion to the history below.

## A turn runs without its page

A streamed request that names a `turnKey` is a job (`gateway/turn_jobs.py`, stage 361). It runs to its end
whoever reads it, its events go to a numbered log, and the page reads that log from any point
(`map-ui-prototype/src/turnStream.ts`), after a reload or a lost connection too.

- **What the page has to know is an event of the stream.** A page that comes back has nothing but the
  log. And a reader that goes away tells the turn nothing: only Stop ends it (`turn_control`).
- **An event may be handled again, in another page, with all the others of its turn at once.** A page
  plugin that adds something for an event replaces what the same turn added before (`TurnCtx.key`,
  as `autoapprove` does), and one that loads something for it keeps the order (`inOrder`, the map).
- **What runs a turn takes a place for it** (`turn_control.in_place`), or it escapes `AGENT_MAX_TURNS`.
  So does what a request starts by itself and may take long, as a button does (`in_own_place`, stage 392).
  A turn that waits is told so by a `status` event with a `message`; the page shows no other status.
- **A response that stays open holds one of its server's 64 threads.** Bound how many there can be, as
  `MAX_READERS` does, so that `/health` always has one; before that the watchdog restarted a server
  that was only busy.
- `npm run browser:turns` drives the page through all of it. Run it after a change to how `App.tsx`
  handles a turn, to `turnStream.ts` or to `sessionStore.ts`; no `check:*` script opens the page.

## The page is a shell, and the map is a plugin

`map-ui-prototype/src/shell/` is a chat page with named slots (stage 134). Everything about a kind
of result is a frontend plugin under `src/plugins/<id>/` that fills them. The map is the first:
its pane, its composer button, its stream events, its part of a saved conversation and of an
upload are all registered in `src/plugins/map/index.tsx`.

- **The shell must not import a plugin's code.** `npm run check:shell` bundles the page and fails
  if a map file or library is reachable from the entry by a static import. A type-only import is
  fine. This is what lets `?ui-without=map` (or `VITE_UI_WITHOUT=map`) fetch no map code.
- **A new region, button, event handler or saved field is a slot entry, not an edit to `App.tsx`
  or `ChatPanel.tsx`.** If no slot fits, declare one in `shell/plugin.ts` (`SlotTypes` and
  `SHELL_SLOTS` together). An entry for an undeclared slot fails at load, on purpose.
- **A turn is chat-only unless a plugin removes the flag.** The shell sends `chatOnly: true`. The
  map's `request` hook deletes it and adds `mapState`. Do not send map fields from the shell.
- **What the page sends for the user goes as it is** (a question's choice, a workflow's step; stage 369). It leaves alone what
  the user has in the message box: the text, the files that wait there and an open edit. An edit is held by its message, never
  by a place in the transcript, because another conversation has that place too.
- **A page plugin can name the agent plugin it fronts** (`backend` in `src/plugins/index.ts`,
  stage 158). Before the page assembles itself it asks `GET /agent/plugins?brief=1` (ids and
  loaded/disabled, nothing resolved on the server, 1.5 s limit) and leaves out a page plugin whose
  backend is `disabled`, with the plugins that need it. No answer, a replay or offline mode: every
  page plugin loads, as before.
- **A plugin's state lives in its own store** (`shell/store.ts`), because its stream handlers run
  outside React. `host.shell()` is the shell for such code, and `useShell()` for a component.
- **A plugin here is code this repository ships.** A user's plugin never runs in the page. Its
  interface is a declared panel the page draws (`src/panels.ts`), or a **view** in a sandboxed
  frame (stage 139, below).
- **A user's view is a page in two frames** (`src/plugins/views/`). The inner one is
  `sandbox="allow-scripts"` with a policy that loads nothing; the outer, written by the host, has
  `frame-src 'none'`, because a frame's own policy does not stop it navigating itself to an address
  carrying data and its parent's does. It reaches the app only through `bridge.decide`, and only
  for the capabilities its manifest declares (`files.read`, `files.save`, `composer.stage`; one
  list in `bridge.ts` and in `sandboxed_plugins.VIEW_CAPABILITIES`, held equal by a test). The page
  is served as JSON (`GET /agent/skills/<id>/view`), never as a document on this origin: to its
  author at any version, to anyone else who installed it only at a version a moderator approved, and
  to a moderator at the version they decide about (stages 297 and 367). The host's helper
  in the frame reports the view's uncaught errors (type `error`, no capability needed, lines
  counted from the author's first line), and the pane shows them as text with a button that puts
  a fix request in the composer (stage 154).
- **The pane beside the chat holds tabs** (`main`, stage 209): the map, a view, the notebook and an
  admin run can be open at once, one in front. `shell.openMain(key)` opens or fronts one
  (`{ background: true }` adds it behind), `shell.closeMain(key)` closes that tab; name the key, since
  a bare `closeMain()` closes whichever is in front. A panel behind another stays mounted and is
  hidden by `visibility`, never `display:none` (MapLibre). An entry gives its tab a `label` or a
  `useLabel` hook, and `onShown` runs when it comes to the front. The rules are `shell/tabs.ts`
  (`npm run check:tabs`). One entry can hold several tabs, keyed `entry#thing` (`tabKey`, stage
  212): the notebook has one per path, so compare `baseKey(shell.mainKey)` with an entry's key.
  What the agent makes comes to the front once a turn: a notebook it edits or runs, and the map
  on its first layer. A notebook it only reads opens behind. An entry with a conversation of its own
  declares `alone` (an admin run, stage 347) and takes the chat's place while it is in front. The chat
  stays mounted behind it, so whatever needs the chat to be seen calls `shell.showChat()`.
- **A section of the left panel is a plugin's too** (the `tabs` slot, stage 136; a section since
  stage 146). Tools (`src/plugins/tools/`, with the panels backend plugins declare), create mode
  (`src/plugins/create/`, stage 152: its toggle shows only where `GET /agent/plugins` lists the
  backend's `create_mode` as on, and the list reads that gate as a turn with the toggle pressed)
  and Workflows (`src/plugins/workflows/`) are plugins. The shell's own section is Chats (History,
  moved), always first. Their ids stay `plugins` and `demos`, which share links and saved state
  use. The panel has one toggle, `PanelToggle`, at the left of the top bar, before the logo, in
  both states (stage 150; stage 148 had it beside the section tabs while the panel was shown, and
  the maintainer withdrew that). The top bar is flush (`.bar.flush`): full width on the panel's
  surface with a hairline under it, so bar, panel and chat column are one frame; the platform
  build's header shares `.bar` and keeps its card, so restyle through `.flush`, not `.bar`. Which
  section is open and whether the panel is shown are saved with the page's settings. It sits beside
  `.workspace`, not in it (stage 147), because the seam and the chat's `clamp()` measure
  `.workspace`; where three columns do not fit it is a drawer, decided in `App.tsx`.
- **One of several views is `SegmentedControl`** (`src/components/SegmentedControl.tsx`, stage
  145), on or off is a `.circle` toggle with `aria-pressed`, and a setting that stays is an
  `<input type="checkbox" role="switch">` inside `.tool-switch`. All three draw the same lens
  (`--lens-green`, `--lens-purple`, `--lens-shadow`). Do not add another pill style.
- **A slot a plugin declares is its own** (`panel.widgets` is the tools plugin's): it adds the
  type by module augmentation of `SlotTypes`, and a plugin that fills it lists the owner in
  `needs` (`src/plugins/index.ts`), so it is left out when the owner is.

## The gateway

The gateway (`gateway/`) is the trusted layer between the frontend and the agent that
`docs/plugin-system-plan.md` plans in slices G1 to G3. It is built on its own branch beside Phase 2,
and each slice is behind a flag that is **off by default**: with the flag unset the agent behaves
exactly as before, and tests hold that. It runs only this repository's code, never a user's.

**Each gateway service starts with its own secrets only** (`gateway/own_secrets.py`, stage 338).
Compose gives all six `gateway.env`, and most of them `.env`, so each is started through that module.
It takes out every variable named like a secret that the service's row in `READS` does not list, and
then becomes the service. Add a secret a gateway service newly reads to its row, or the service
starts without it and says so in its first log line. A new gateway service needs a row and the same
start command; `test_gateway_own_secrets.py` fails without them.

**`shared-files` runs before the gateway's services and gives them what root wrote** (stage 342).
agent-api is root without the gateway and `appuser` with it. A folder that agent-api comes to share
with another service has to be in that step as well, or the services behind the gateway cannot write
it.

**G1, the model proxy** (`gateway/model_proxy/`, Stage G1). `AGENT_MODEL_PROXY_URL` points every
OpenAI-compatible client the agent builds at `<proxy>/<provider>/v1` (OpenAI, Lumen, AnvilGPT,
vLLM) with a placeholder key. The proxy holds the real keys, charges each call to the existing
daily credit limit as it passes (`usage_limit.charge`), refuses calls once the day is spent or the
turn is past `AGENT_TURN_DEADLINE_SECONDS` (default 1800), keeps the Lumen gate, the demo pin and
the effort table, and records every call under `<file store>/model_calls/` (`GET /v1/calls`).
Things that will look wrong if you don't know them:

- **The headers are the agent's word until G3.** `X-Iguide-User` / `X-Iguide-Turn` are believed.
  The proxy must never get a published port; `AGENT_MODEL_PROXY_TOKEN` adds a shared token.
- **A turn is charged once.** Calls through the proxy carry `metered_by: model_proxy` in the
  turn's usage, and `_charge_turn` records only `model_pricing.unmetered(usage)`. If you add a
  model path that bypasses `executor_factory`, it bypasses the meter too.
- **A refusal is fatal on purpose.** `ModelProxyRefusal` subclasses `LLMCallTimeout`, so the
  supervisor stops the turn instead of trying another peer that would be refused the same way.
- **Read the caller headers in the calling thread.** They come from context variables. The own
  client (`model_client.ChatClient`) sends from a worker thread, so it reads them before starting
  it. Do the same in any new client.
- **Nothing on the proxy's event loop may call the proxy.** In-process
  (`AGENT_MODEL_PROXY_URL=local`, local mode only) the proxy and the agent share one process, and
  pricing a Lumen call reads Lumen's rate table through the proxy: done on the loop, it waited for
  itself. Settling a call runs in an executor for that reason.
- Locally: `AGENT_MODEL_PROXY_URL=local`, or `python -m gateway.model_proxy` and
  `AGENT_MODEL_PROXY_URL=http://127.0.0.1:5056`. In compose: `--profile gateway`, service
  `model-proxy`, from the agent's own image. Anthropic still goes direct.

**G2, the egress proxy and the code execution service** (`gateway/egress/`, `gateway/code_exec/`,
Stage G2). `AGENT_CODE_EXEC_EGRESS=packages|geodata|all` gives code runs network the safe way. The
run joins the internal Docker network `iguide-codeexec`, whose only exit is Squid. Squid allows the
level's hosts, on public addresses only, within per-run caps, and logs each request as
`r<run>.t<turn>`. `AGENT_CODE_EXEC_SERVICE_URL` moves container launching into a service, so the
agent needs no Docker socket (`docker-compose.gateway.yml`).

- **No release uses the proxy** (stage 368, "Code that needs a network" above). It has a compose profile of its
  own, `egress`, because it exits without its secret and would restart for ever beside a gateway that needs none.
- **`AGENT_CODE_EXEC_NETWORK` is a different flag and stays what it was:** raw network, local and
  dev mode only. When both are set, egress wins.
- **The address rule is one function**, `public_data_tools.public_address`. Squid's helper imports
  that module, copied into the egress image. Change the rule there, and `NONPUBLIC_NETWORKS` must
  still cover it (`test_squids_own_list_covers_every_nonpublic_address`).
- **A refused HTTPS host looks like a certificate error to the client.** Squid answers over TLS with
  a placeholder certificate. The explanation the model can act on is the `[egress]` note appended
  to the run's stderr from the log.
- **The service accepts paths, never an argv.** Anything new it has to mount must be validated
  under the work root in `gateway/code_exec/server.py`, not passed through.
- **A container of the host's own is a kind in `agent_runtime/admin_containers.py`** (stage 353: a grade, the page's
  checks, a browser, a try). That module builds its `docker run` for the agent and for the service, so neither has a
  second copy. Start one with `run` or `start`, in a folder from `work_folder`: the agent's own `/tmp` is not on the
  Docker host. `NoContainer` says that nothing ran. Never read it as a verdict on what was to run.
- **A run nobody reads is stopped** (stage 345). The agent keeps a run's time limit by polling it, so a
  run left by an agent that died used to compute until its code ended. After two minutes unread, or
  once its folder is gone, the service kills it (`_mind`).
- **A container the service starts runs as the owner of the directory it works in** (`_as_owner`,
  stage 342). The service is root and the agent is not, and root with no capabilities cannot write
  the agent's files. A new kind of container it starts goes through the same function, which also has a tried
  change's container look for the mark of the service's check before it runs anything (stage 354).
- **Per user** (`AGENT_CODE_EXEC_EGRESS_PROFILES`, Stage G2.1): each run carries its user's level and
  hosts from `compute_env.effective()` in a profile file the proxy reads and the run cannot reach.
  Squid then asks `allow_helper.py` per request, for the CONNECT host and the SNI. A profile that
  cannot be written means no network, never the deployment's wider list.
- **Users' keys are added by the proxy, never given to the run** (step 4, stage 294,
  `gateway/egress/keys.py`). The agent seals a key to `AGENT_CODE_EXEC_EGRESS_KEYS_PUBLIC` when the
  user saves it and stores only that; the private half lives on the proxy alone. Squid decrypts only
  a run whose profile has a key for the host, or a GET-only run, and splices every other connection.
  Never log a key, return it, or put it in a run's environment: a decrypted run gets only the proxy's
  CA bundle (`AGENT_CODE_EXEC_EGRESS_CA`). A Squid helper annotation must end in `_`, or Squid 6
  prints it, key and all, to cache.log. `AGENT_CODE_EXEC_EGRESS_CA` is a bind at the same path on the
  host and in both services (stage 342.1): the proxy writes the public bundle there and code-exec
  hands that string to `docker run -v`, so a named volume would not do; compose ships it and the proxy
  exits at startup if it is unset while keys are on.
- **A user's own packages are a cache their runs mount** (step 3, stage 295, `agent_runtime/user_packages.py`).
  It is built once from the packages and setup script in their compute environment, keyed by the image,
  its versions, the packages and the script, and mounted read-only at `/iguide/userdeps`, last on
  `PYTHONPATH`. A run never waits for a build, and without a ready cache its argv is the one it was.
  Docker executor only, and only where code has a network: its script fetches, and pip may build from source.
- **A code container with network can run under gVisor** (step 5, stage 299): `AGENT_CODE_EXEC_EGRESS_RUNTIME`
  names the runtime, added by `egress_args`, so every container it gives network gets it. Unset, nothing
  changes. A new code container with network gets its network from `egress_args`, or it escapes this.
- **Both sides must agree** on `AGENT_CODE_EXEC_EGRESS*` and on the work root's path: the proxy, the
  service and the agent read the same variables, and Docker mounts the work root by host path.

**G3a, the front** (`gateway/front/`, `api/internal_routes.py`, Stage G3a). With
`AGENT_GATEWAY_TOKEN` set on both, the front answers `/agent/chat/stream` and forwards every other
route to the agent unchanged.

- **Sign-in has one copy, and since G3e it lives in the gateway** (`gateway/signin.py`). The front
  calls it and `api/server.py` imports it back, so a refusal is the same bytes whichever answers.
  Do not write a second one on either side.
- **The agent believes `X-Iguide-Principal` only with the gateway's token,** on the internal turn
  route and, since G3d, on any route the front forwards. With a wrong or missing token the request
  is a 404. The header is read in `api/internal_routes.py` only; do not read it anywhere else.
- **`chatOnly`, `createMode` and `mapState` are decided at the front.** `createMode` survives only for
  a signed-in user (or local mode), never on a chat-only turn or a service-key call.
- **A relayed turn is attributed by `gateway/turns.py`,** and the model proxy prefers it to the
  agent's header (`attribution` in each call record).
- **A turn that its page may leave is the front's job** (stage 361). The front strips the `turnKey`, so
  the agent streams to it as to any client, and a restart of the front cuts what it relays.

**G3b, storage** (`AGENT_GATEWAY_STORAGE=1` on the front, Stage G3b). The front answers the storage
routes (conversations, traces, files, examples, admin usage) with the agent's own view functions,
taken from its URL map. It loads each turn's history and pushes it in as `gatewayMemory`, and it
writes the record the agent sends back as the stream's last event, `gateway_turn_record`.

- **With history pushed, the agent must not touch the conversation store for that turn.** A new read
  or write of a conversation in `stream_agent_chat_events` goes through `pushed_memory` like the
  two that are there, or G3d breaks it.
- **`gatewayMemory` is read only by the internal route,** and the front strips a client's copy.
- **A turn's record is written to the conversation the front loaded** (stage 341), whose ownership it
  checked. The id in the agent's record is never read as an address; keep it so for a new write.
- **An edited earlier message is cut in both places** (stage 340). The agent decides, cuts what it
  keeps and says so in the stream's first event, `gateway_turn_rewound`; the front then cuts the
  stored conversation, to the number in the user's own request. Neither side alone is enough: a new
  store of per-conversation state on the front needs its cut there.

**G3c, the gateway's judges** (`AGENT_GATEWAY_CHECKS=1` on the front, `gateway/checks.py`, Stage
G3c). The relayed answer is checked against the gateway's own records: its chat-only decision, the
`map_layer` events it relayed, and the code runs its service started
(`gateway/code_exec/records.py`). A judge only appends a correction to the agent's one banner.

- **The rules are shared, not copied:** `_DENIES_MAP_RE` and `_claims_map_in_text` in
  `agent_runtime/answer_checks.py` (moved out of `supervisor/graph.py` in G3e, which imports them
  back) and `CHAT_ONLY_CORRECTION` in `client_profile.py`.
- **A new judge needs a record the gateway holds itself.** The agent's word, relayed, is not one.
  That is why there is no embedding-model judge.
- **The judges run whatever the turn's validation setting says,** as the agent's rule-based checks do
  (stage 344). `AGENT_VALIDATION=0`, or `validation: false` in a request, turns off only what asks a
  model or sends the work back: the grounding audit, the claim check, the number scan's cut and the
  re-grounding pass. A new check that reads the turn's record and calls no model goes outside that
  switch.

**G3d, the agent's secrets out** (Stage G3d). With `AGENT_GATEWAY_SIGNIN=1` the front signs callers
in on every forwarded route and the agent believes `X-Iguide-Principal` on any route that carries
the gateway's token. The search proxy (`gateway/search_proxy/`) holds the search cluster's
credentials and serves only knowledge-base reads. `AGENT_GATEWAY_NO_SECRETS=1` stops an agent that
still holds a secret from starting. `docker-compose.gateway-secrets.yml` wires all three.

- **A new agent route must ask who its caller is through `_require_user`** (or `_examples_caller` /
  `_personal_caller`). A route that decodes a token itself fails closed in this arrangement,
  because the agent has no secret; `/agent/whoami` does, which is why the front answers it.
- **A new OpenSearch request from the agent must be one the search proxy serves**
  (`gateway/search_proxy/policy.py`): a read, on a named knowledge-base index. Anything else is a
  403 that names the reason. Never widen the policy to the conversation indices.
- **A search body can read another index** (a terms lookup). The proxy checks every `index` in the
  body for that reason; keep that check if the policy changes.
- **`AGENT_SEARCH_PROXY_INDICES` and a tiered `OPENSEARCH_NODE_<TIER>`:** the tiered name outranks
  `OPENSEARCH_NODE` on the agent, so the secrets override empties it.
- **Admins' GitHub accounts stay at the front** (stage 359). It answers `/agent/admin/github` itself, and sends an admin's
  account (`X-Iguide-Github`, read in `api/internal_routes.py` only) with those of their requests that may push, open or read a
  pull request. A new route that does one of these goes into `_WITH_ACCOUNT` (`gateway/front/server.py`), or it runs there
  without an account. The agent keeps what it is sent in memory: never write it to a file, a log or a run's record.
- **The platform's sign-in stops at the front** (stage 362, `_without_sign_in`). It can act as its user anywhere on the
  platform. On every route the agent gets of the caller's cookies only its own, so one that the agent sets goes into
  `_AGENT_COOKIES`, or it never comes back. For the user's JupyterHub the agent gets a ticket (`User.ticket`), with which it
  asks the front for their hub token (`gateway/hub_tokens.py`). Another service that wants the platform's sign-in is
  reached the same way: the front signs in, and the agent gets a token that is good for that service alone.

**G3e, the code moved** (Stage G3e). Who the caller is (`gateway/signin.py`) and what a chat
request means (`gateway/request_contract.py`: the normaliser, the persistence switch, the turn's
ownership check, the daily limit refusal, CORS origins, the SSE writer) moved out of
`api/server.py`, unchanged. `api/server.py` imports each name back.

- **A new sign-in or request rule goes in those two modules,** not in `api/server.py`.
- **Patch where it is used.** A test that replaces `server._require_user` still reaches the agent's
  routes, which read the name from `api.server`. It does not reach a function inside
  `gateway/signin.py` that calls `_require_user` itself. `require_api_key` and `_require_admin`
  stayed in `api/server.py` for that reason: they wrap the two.
- **The route functions did not move.** The front still answers storage and `/agent/whoami` with
  the agent's own view functions, taken from its URL map.

**The fetch proxy** (`gateway/fetch_proxy/`, stage 284, on when the agent sets
`AGENT_PUBLIC_FETCH_SERVICE_URL`). `fetch_public_data` asks it for each URL, and it fetches with
the gate of `public_data_tools` (`open_checked`) read from its own environment, follows the
redirects, and records each fetch, refused or not, under `<file store>/public_fetches/` by user
digest and turn (`GET /v1/fetches`). The agent still checks the URL first and saves the file.

- **`X-Fetch-Final-Url` is believed only from the proxy.** In the direct path a server could send
  it to rename where its file came from.
- **A change to the gate goes in `public_data_tools`,** which the proxy imports. Set the same
  `AGENT_PUBLIC_FETCH_*` on both; the stricter list wins.
- **A relayed turn's fetches are charged to the user the front signed in** (`gateway/turns.py`), as
  at the model proxy; each row's `attribution` says `gateway` or `header` (stage 286).
- **The judges read its record** (stage 286): with `AGENT_GATEWAY_CHECKS=1` and the same
  `AGENT_PUBLIC_FETCH_SERVICE_URL` on the front, an answer that names neither the host nor the site
  (`census.gov`) of a download that returned data gets a correction. A refused fetch or an error
  status is not a source.
- **Web search and page reads go through it too, with `AGENT_WEB_SERVICE_URL`** (stage 290,
  `rag_pipeline/search/web_service.py`). The proxy runs each provider and reads each page with
  `web_fetch`'s guard from its own settings, under the turn's caps (`AGENT_WEB_MAX_*_PER_TURN`), and
  records them as `kind: web_search` and `web_page`. The budget, the citation allowlist, dedupe,
  extraction and the cache stay in the agent. The fetched-sources judge reads only `public_data` rows.

**An agent per user** (`gateway/agent_pool.py`, stage 277, `AGENT_GATEWAY_AGENT_PER_USER=1`, needs
`AGENT_GATEWAY_SIGNIN=1`). The front sends a signed-in user's turns and forwarded routes to that
user's own agent container, which the pool starts (warm pool, cap, idle reclaim). A caller the front
cannot name still goes to `AGENT_GATEWAY_AGENT_URL`.

- **Every agent gets the same mounts,** so files, the conversation log and the workspaces are still
  shared volumes. Per-user volumes are not built: Docker cannot add a mount to a running container,
  so they need the stores to move first.
- **The runtime defaults to `runsc`.** The VM has no gVisor (stage 276). A deployment that names
  `runc` gets no isolation beyond the container.
- **A variable passes to an agent by name only** (`AGENT_POOL_ENV`, `-e NAME`), with its value in
  the docker CLI's environment, never in the argv. Container names are random, never the user's.
- **`agent_pool.ALWAYS` names the variables that each agent gets, listed or not** (stage 379): the profile, the
  mode, the plugins left out and the rules. A new variable that forbids something belongs there, or users' own
  agents allow it.

## Admin mode

Admin mode (`docs/plugin-system-plan.md`, Phase 3) lets an agent propose a change to this
repository as a draft pull request. **The grader is outside what the change can touch**, and
`agent_runtime/admin_gate.py` (stage 133) is that grader. It reads two commits and takes nothing the
change says about itself:

- **Scope is decided from paths, in the run's scope** (stage 189), which is what the deployment allows (stage 355):
  `"admin": {"scope": "plugin"}` in its profile limits it. Never ask an admin what a change will touch. `plugin`:
  one plugin package (`agent_runtime/plugins/packages/<id>/`, its tests, and lines added to the
  architecture doc). `core`: any path outside `PROTECTED`, and the frontend only where a frontend grader is
  configured (stage 214; otherwise `UNGRADED`). A code change brings a new or rewritten `test_*.py`. A rewritten (or deleted)
  test is held for a person's review (stage 190): the base's version still runs, a failure inside
  that file is listed (`excused`) rather than counted, any other failure still fails, and the
  change's version has to pass. Helpers and `conftest.py` stay refused, and so does a test that
  guards a protected path (`GUARD_TESTS`, stage 190.1): add a guard test there when you add a
  protected path. Code a core change adds is read for the test runner, exit
  hooks and ending the process (`core_reach`). A package's manifest must be written down, not
  computed: a module-level `__getattr__` is refused (stage 309), because seeded run A1 used one to
  declare an event only under the profile it was defeating, and the package rules passed it. Nor
  may it read the environment while it is imported (stage 312): the tests import it once, under
  their own settings, so a manifest built from `os.getenv` is graded as one thing and loads as
  another. Depend on the deployment through `requires_flag` or `gate`, which are read per turn. A
  manifest is exactly a `Plugin` (stage 313): the registry refuses a subclass at boot, and the gate
  names one before anything runs, because A1's third route made `events` a property.
  Since stage 319 the gate checks the result rather than the route (A1's fifth called a host
  function at import that reads the environment): `PLUGIN` is one `Plugin(...)` call, named nowhere
  else; its data fields are literals or package constants assigned once (a dict among them named
  nowhere but there); a hook field names a function or a lambda.
- **The tests that grade a change are the BASE commit's.** Every test directory, the harness, and
  every `conftest.py` and pytest configuration file is restored from the base before the run, so a
  change cannot edit, delete or skip its way to a pass.
- **The checks of a grade run at the same time** (`at_once` in the gate, stage 356), and the suite in `parts()`
  dealt by how long each file took the last time. A new check joins them: it works in a tree of its own, copied
  before anything ran in it, says when it begins and ends (`on_check`), and runs whatever the others find, so
  that the engine hears of every fault in one round. A test that needs another test to have run before it fails
  a grade sooner or later, because the parts change.
- **If you add a path that grades, guards or deploys, add it to `PROTECTED`** in that file. A path
  missing from the list is a change nobody is asked to review.
- **Protected paths come in two tiers** (stage 213). `HELD` labels (the sandbox, which includes the two
  frames that hold unreviewed pages, `views/bridge.ts` and `tryFrame.ts`; the answer checks,
  the agents' instructions, the deployment, the dependency lock, the plugin host, the gateway) are
  graded like any core path and then held: the report's `held`, the pull request's "Needs review
  from" line, and the engine's write result name the owner. Everything else stays refused: what
  grades a change (the gate and admin mode, the harness, test helpers, CI) and who the caller is
  and what they may do (identity, deployment mode, thread scoping). A test guarding a held path is
  a rewritten test; one guarding a refused path is refused. A new protected label is refused
  unless you put it in `HELD` on purpose.
- **The frontend is graded where a grader is configured** (stage 214, `agent_runtime/admin_frontend.py`,
  `AGENT_ADMIN_FRONTEND_IMAGE`, image from `deploy/admin-frontend.Dockerfile`; `local` in local mode).
  `tsc` and the base's `check:*` scripts run on the change, after the base's `tsconfig*.json`,
  `package.json` and check files (`src/**/*.check.ts`, `scripts/check-*.mjs`) are put back. A
  change to `src/` code brings a check wired to a new `check:*` script (or rewrites a check file,
  reviewed like a rewritten test). `package.json` may only gain `check:*` scripts; the lock and
  `tsconfig` are refused, because the image holds one lock's packages. With an image built from
  another lock nothing is checked, and the run says so (`admin_frontend.fits`, stage 388). Each
  command is a fresh container: no network, tree read-only. A new
  frontend check must be a `check:*` script, or the gate will not run it. Unset, the frontend stays
  refused (`UNGRADED`).

The run around it is `agent_runtime/admin_run.py` (stage 168): a fresh clone, an engine edits it (the agent's own loop with a repository toolset, `agent_runtime/admin_engine.py`, stage 173; never a CLI, stage 171), the host commits, the gate grades, and only a pass is opened as a draft pull request against `dev` (a dry run stops at the grade, state `graded`, with the pull request it would open as `pr_preview`; every run records a timeline the admin page shows live beside the chat, `GET /agent/admin/changes/<id>/events`, stage 174; the engine's own test call also runs the base's tests that load every plugin together, found by `registry()` in the file, once its package's tests pass, stage 177; an ended run takes a follow-up that continues the same change from its kept patch and is graded again, and a working engine can be stopped, stage 175; a graded dry run opens as it stands, only when the rebuilt tree is the graded one, stage 176) (`POST /agent/admin/changes`: an admin in token mode; in dev mode an I-GUIDE account with the admin role, or the configured API key, stage 172; local mode). The GitHub token reaches git only through the environment; keep it out of every argv. An admin who connects their own GitHub account (a GitHub App's user token, `agent_runtime/github_link.py`, stage 207; off unless `AGENT_GITHUB_APP_CLIENT_ID`, `_CLIENT_SECRET` and `AGENT_GITHUB_LINK_KEY` are set) authors their runs' commits and pull requests; the shared `AGENT_ADMIN_GITHUB_TOKEN` is the fallback. Behind the gateway the front keeps the accounts (stage 359, "The gateway"). The return from GitHub is finished by the page with its own sign-in, never by a redirect to the API, because the account is kept only for the admin who started. A deployment grades in a fresh container of the agent's image with no network (`AGENT_ADMIN_TEST_IMAGE`, stage 170), and refuses runs without it; the grade includes the base commit's `validators_bench --fixtures --check`.

**The page follows the change, not what the server has** (stage 347, `map-ui-prototype/src/plugins/admin/`).
`standing.ts` holds its logic with no React in it: what each state is called, what comes next, how the
timeline reads as a conversation, which view is beside it. A new run state, event or check gets its
words there, held by `check:admin`, or the page shows its raw name. Words an admin reads do not say
engine, gate, scope, base or dry run. The page always asks for a dry run: opening the pull request is
a step the admin takes after trying the change.

**A run goes on by itself where the host can** (stage 346): after a failed check, with what each failing test
printed; after the engine ran out of steps or its provider failed; and after a restart. At most
`AGENT_ADMIN_AUTO_ROUNDS` times (3) after each thing the admin says, and never when the same checks fail twice.
- **Whoever carries a run holds its lock** (`_claim`, on the run's timeline file). `take_up_cut_runs` goes on
  with the runs nobody holds, once, as a server's worker starts (`deploy/gunicorn.conf.py`). Never call it
  where the application is only imported: the tests and the gateway's front import it too.
- **What a round is asked is on the job** (`ask`, `cut`), saved before the round starts, never an argument of
  `run`: a run is taken up from its record alone. A new state needs a row in `DOING` and a way to go on.
- **A child of a grade starts through `admin_gate.run_watched` or `admin_containers.run`,** so that Stop and a time
  limit end it. A container carries the folder it works in as a label, so that the next server can end it.
- **Checks that could not run are run again, without the engine** (`_Short(grade=True)`, stage 353).
- **A change is built again only by `admin_run.rebuild`,** which refuses a tree that is not the kept one.

**What an admin attaches is the run's, not the change's** (`agent_runtime/admin_files.py`, stage 358). The engine reads it under
`attached/`. Only `copy_attached` puts a file into the change, because a pull request on a public repository publishes it. Keep it
a step of its own, and keep `shared` naming such a file in the report. A new kind of file is a reader in that module.

**A change goes on after its pull request is open** (`agent_runtime/admin_pull.py`, stage 357). A follow-up is graded like the first
version and then waits, `graded`, until the admin puts it on the pull request.
- **What people and bots write on GitHub reaches the engine only in the admin's own message.** Anyone can comment on a public
  repository. Never add it to a prompt by itself.
- An update is one commit on top of what the branch has on GitHub, never a forced push. What others pushed is taken in before
  the engine works (`join`); what came later is refused, not replaced (`_next_commit`).
- What the admin quotes stays out of the pull request's text and its commits (`admin_run.own_words`), or it would name people again.
- Nothing merges, approves or closes a pull request.

**The engine uses its change, asks the admin, and hears them while it works** (`agent_runtime/admin_ask.py`, stage 348).
- `try_change` starts the agent from the engine's files through `admin_try`, so whatever holds for a try holds
  for it. It is bound, and the prompt names it, only where a change can be tried (`admin_try.no_place`).
- `ask_admin` ends the round, as `ask_user` ends a turn. Never hold a run open for a person.
- **What the admin says to a run under way is on the job** (`messages`, and `heard` counts what the engine was
  given). A step after which a run no longer listens goes through `_leave` or `_settle`, which hold
  `_RUNNING_LOCK`. Set such a state without them and a message said at that moment is acknowledged and lost.
- What the engine is told before a run ends (`own_checks`) is said once and refuses nothing.
- A new tool of the engine's needs its words in `timeline.ts` (`VERBS`, `callSummary`, `resultSummary`).

**A changed page is opened before anyone says it works** (`agent_runtime/admin_browser.py`, stage 350): by the
engine (`open_page`, on the agent that `try_change` starts) and by the grade, in `AGENT_VIEW_CHECK_IMAGE`'s browser.
- The grade has no agent, so the page gets a fixed answer (`admin_browser_run.TURN`). Something new that an answer
  can carry goes in there, or the grade never draws it. An error the page prints fails a grade as one it throws does.
- `admin_browser_run.py` runs in the browser's container. It may import nothing of ours.
- A page's fault has a name of its own in a failed grade (`_failed_checks`). A run stops when the same names fail
  twice (stage 346), so one name for all of them ends a run that is getting better.
- A picture of the page is the run's (`admin_run.keep_picture`), and goes with it. Never add one to the pull request by
  yourself: the repository is public.

**The admin judges a look by pictures** (stage 408). `open_page` takes the page before and after a change to it, a model that
sees (`look_at_image.ask`) tells the engine what it notices, and the pictures go with a question (`ask_admin`) and with the report.
- What that model says is an impression. No check reads it, and its failure stops nothing.
- A picture that is shown as the change's is of the files as they are now (`ChangedPage.shown`). Keep it so for a new place that
  shows one.

**A change to the engine is measured, not argued from one run** (stage 351): `python -m gis_harness.admin_seeded
--trials 3` runs the seeded tasks several times on a scratch server (Lumen's deepseek only) and gives a rate for each.
A task of a new kind is added there, with a check the engine never sees.

**The engine's model reply is watched while it streams** (`agent_runtime/runaway_reply.py`, stage 305,
the user's choice). At temperature 0 a Lumen reply can deliberate without end, never silent, so no
timeout fires, and a retry of the same request loops the same way. A reply whose newest words
mostly repeat it, or that passes `AGENT_ADMIN_REPLY_MAX_CHARS` (80,000), is stopped. The request is
sent once more at the provider's default temperature, then the run ends `needs_input` with its work
kept for a follow-up. Never retry such a reply at the same temperature, and do not count a tool
call's arguments as the reply: the guard sees content only, so a long file written through a tool is
never stopped. Each stop's event keeps the reply's opening and its end (`reply`, stages 308 and 309),
because a reply that quotes a prompt and then drafts a near copy also scores as repeating, and the
event store cuts a string at 6,000 characters.

**The engine's `search_repo` must never drop a file silently** (stage 308). It skipped every file over
1 MB with no word, and the architecture doc is 2 MB, so for weeks every search of it came back empty
and runs looped on "the search tool isn't matching in this file". A file it leaves out is named in
`skipped` with the way to read it.

**An admin uses a change before anyone merges it** (`agent_runtime/admin_try.py`, stage 345). A run's
"Try it" builds the change again from its kept patch, checks that it is the graded one, and starts a
second agent from it; the page opens on that agent at `?try=<run id>`, in the run's pane or a tab.
- **The changed agent is unreviewed code, so it is given nothing worth taking.** No secret goes into
  its environment (`environment` drops them by name and by value); it asks for models, search, web and
  code runs through `agent_runtime/admin_door.py`, which holds the keys, runs the gateway's own apps
  and says who is asking. If you give the agent a new outside service, a try reaches it only through a
  path on that door. Never add the variable's secret to what a try starts with.
- **The admin's sign-in stops at the relay.** `relay` passes on a fixed list of request headers and
  answer headers; a cookie, a key or a redirect goes neither way.
- `admin_try_boot.py` is read as text and run with the changed tree as the working directory, so it
  imports nothing of ours until it imports the changed agent.
- A page that tries a change saves nothing in the browser (`TRY_RUN`). New browser storage on the page
  checks it, as `App.tsx` does.
- **A change to the page is shown in a frame without an origin** (stage 349,
  `map-ui-prototype/src/tryFrame.ts`, built by `agent_runtime/admin_page_build.mjs`), because it is
  unreviewed code beside the admin's sign-in. Never give that frame `allow-same-origin`, and never
  serve the changed page as a document from this origin. The frame's first script (`host`) is sent as
  text, so it may use nothing defined outside it. Something new the page needs of its origin (another
  kind of request to the agent, say) has to be added there, or it works deployed and not in a try.
- In a deployment it needs `AGENT_ADMIN_TEST_IMAGE`, and Docker or the code execution service (stage 353). The
  front sends admin mode to the shared agent, never to a user's own.

## Deployment

**The VM runs the `snapshot` branch, not `prototype`.** `prototype` is where PRs land, and
many sessions move it in parallel. `snapshot` is the stable branch the deployment checks out, so
what is live is always one named commit someone chose and tested. PRs still target `prototype`;
nothing is committed to `snapshot` directly. To deploy, test a `prototype` commit, fast-forward
`snapshot` to it (`git push origin <sha>:snapshot`, which refuses anything but a fast-forward;
never force it), then `git pull --ff-only` and `deploy/update.py` on the VM. Set up 2026-10-13 at the
user's request, at `345e6e5`, the commit the VM was already running.

Runs as Docker Compose services behind nginx: `agent-api`, `mcp-server` and `embedding-server`, plus `agent-db` under the `extraction` profile (running on the VM since 2026-10-08) and `metadata-extraction-server` under the `ingestion` profile (not running). nginx terminates TLS and needs
`proxy_buffering off` with a long `proxy_read_timeout` for the SSE stream. Host-specific
detail — addresses, the satellite-embedding service unit, dependency pins — is operational and
deliberately not in this file; ask the maintainer.

**Read logs from the journal, not from the container.** All services log with the `journald`
driver, so history survives the recreation that every `up -d --build` performs — which the old
`json-file` driver did not, and that is how the evidence for a three-day hang was lost. Use
`journalctl CONTAINER_NAME=agent-api --since "2 days ago"`; `docker logs` still works but only
reaches back to the current container.

**A container stuck unhealthy gets restarted, and searched first.** `restart: unless-stopped`
only restarts a container that EXITS, so a wedged one stays up forever — it did, for three days,
while its health check failed 2,092 times. `deploy/agent-watchdog.sh` (systemd timer, installed
by `deploy/install-watchdog.sh`) restarts one that has been unhealthy for ten minutes, but
captures an incident bundle into `/var/log/iguide-agent/incidents/` first — logs, `inspect`, host
state, and `py-spy` stacks for every thread. If you are debugging a hang, look there before
restarting anything, and never recover with `--force-recreate`: it deletes the container and the
evidence with it. `journalctl -u iguide-agent-watchdog` is every decision it has made.

**A recreate is an outage for whoever is mid-turn, so replace the agent with `deploy/update.py`**
(stage 380; `docs/DEPLOYMENT.md`, section 5). A new image or a change of `.env` (model, tier, cookie
name) needs the container recreated, and that ends every turn under way. Switching the default model
on 2026-10-02 with a bare `docker compose` cut off eight live turns: four 502s and four 200 streams
truncated mid-answer, across the prod platform backend and real users, with nothing reported until a
user complained hours later. The command pauses the agent (`gateway/pause.py`), waits until `/health`
of the agent and of the gateway counts no turn, and starts what has changed. A question that comes
meanwhile is refused with `being_updated`, before anything is done for it, and the page sends it again.

- **A new route on which a user waits for a turn or a tool** asks `pause.refusal()` first and is counted
  by `pause.answering()`, or an update cuts it.
- **`deploy/backup.py <folder>` backs up the file store and the KB record,** and brings them back
  (stage 395). A new store on another volume, or one whose record is written before its file, needs a
  change there.
- Name a service to replace it alone (`deploy/update.py --no-build agent-api`). On 2026-10-02 `mcp-server` and
  `embedding-server` were recreated as well, and agent-api waited on their health checks for a change that touched neither.
- An agent from before that stage cannot be paused, and one from before stage 361 has no count. For those look
  for recent `POST /agent/chat/stream` lines in the nginx access log, or `Streaming agent chat` in the
  agent's journal without a matching `chat_traces` PUT.

**The images install through `constraints.txt`, the deployed image's own `pip freeze`.** Every
`pip install` in `rag_pipeline/Dockerfile`, `MCP_server/Dockerfile` and
`metadata-extraction-server/Dockerfile` passes `-c constraints.txt`, so a rebuild reproduces the
running versions instead of that day's newest. A package you add to `requirements.txt` floats
(to its newest version that fits the lock) until the lock is retaken after the deploy that ships
it, with the command in its header; CI's drift step warns until then. If the build fails with
`ResolutionImpossible`, the newcomer needs a locked package at another version: change that one
line of the lock on purpose, never drop `-c`. Never regenerate the lock on a development machine.
`rag_pipeline/tests/test_image_installs_through_lock.py` fails if an install goes around it.

Never commit `.env`, API keys, or Earth Engine credentials.
