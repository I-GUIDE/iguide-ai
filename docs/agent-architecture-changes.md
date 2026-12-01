# Agent architecture: what changed, and why

**Covers** the project's whole commit history — 408 commits on `prototype`, 2025-04-08 through
2026-09-10 — plus two unmerged branches cut from its tip. 222 of those commits touch
`agent_runtime/`.

**This document is maintained incrementally.** See [Adding to this document](#adding-to-this-document)
at the end. It was reconstructed once, from five parallel passes over the history, and that
reconstruction is exactly what the rule exists to prevent happening again: where a reason was
never written down, it is gone, and reading the diff does not bring it back.

## The stages

| | stage | span | the shift |
|---|---|---|---|
| 0 | [Two Flask servers](#stage-0) | 2025-04 → 2025-09 | no LLM anywhere; embeddings and metadata extraction |
| 1 | [A RAG pipeline with a typed state](#stage-1) | 2025-10 → 2026-01 | one `AgentState`, one `EvidenceEntry`, one merge |
| 2 | [The agent arrives](#stage-2) | 2026-03 | an LLM that calls tools, with intent-filtered tool policy |
| 3 | [Agents as tools](#stage-3) | 2026-04 → 2026-06 | the orchestrator LLM calls the other agents as tools |
| 4 | [The monolith becomes a package](#stage-4) | 2026-04 → 2026-05 | 2048 lines split into `agent_runtime/`, twice |
| 5 | [Supervisor over peers](#stage-5) | 2026-06 → 2026-07 | nesting replaced by peers sharing typed state |
| 6 | [Map-native delivery](#stage-6) | 2026-08 | one boundary every layer crosses; prompts stop issuing mandates |
| 7 | [The action ledger](#stage-7) | 2026-09 → `9e35950` | the agent records what tools *did*, not that they ran |
| 8 | [What the decider reads](#stage-8) | `claude/evidence-summary` | evidence described, capabilities generated, the ledger shared |
| 9 | [Who the caller is](#stage-9) | `claude/jwt-identity` | identity, ownership, server-owned history |
| 10 | [Removing the second path](#stage-10) | `claude/evidence-summary` | the agents-as-tools arm and `full_pipeline` deleted |
| 11 | [Where state lives, and who decides](#stage-11) | 2026-09-18 → 2026-09-22 | tiers own the cluster; a silent write failure found |
| 12 | [Staying up, and keeping the evidence](#stage-12) | 2026-09-22 | a watchdog acts on failing health; logs outlive the container |
| 13 | [Shapes nobody owned](#stage-13) | 2026-10-01 → 2026-10-03 | downloads named, qwen3.8, rs-embed off a personal credential, a restart that cut off live turns |
| 14 | [A promise kept by rounding luck](#stage-14) | 2026-10-01 | the default distance band is island-free by construction, not by platform |
| 15 | [What counts as a date is decided here, not by pandas](#stage-15) | 2026-10-01 | the temporal parser states its own rules; pandas 3 had moved them |
| 16 | [Six tests only the Mac passed](#stage-16) | 2026-10-02 | production's spaCy path gets the fallback's filters; a QGIS test stops assuming no QGIS |
| 17 | [The image installs a list, not a laptop](#stage-17) | 2026-10-01 | packages dev had and the image lacked, declared and tested |
| 18 | [Testing what is deployed](#stage-18) | 2026-10-01 | a lock taken from the image; the suite runs on the deployed platform |
| 19 | [What runs in the agent's own process](#stage-19) | 2026-10-01 → 2026-10-02 | the tool that `exec()`'d knowledge-base code in-process is withdrawn; a test guards the class |
| 20 | [A layer is what went into it](#stage-20) | `claude/layer-identity-by-inputs`, `claude/layer-identity-remaining-tools` | layer ids from the inputs that made them, not the files they wrote |
| 21 | [A filename names this conversation's file](#stage-21) | 2026-10-02 | a bare filename resolves through `find_files`: this conversation, this caller, the exact name |
| 22 | [A file_id names one write](#stage-22) | 2026-10-01 | an overwrite reaches only this conversation's own file; QGIS results never overwrite |
| 23 | [An upload names its conversation](#stage-23) | 2026-10-02 | the upload route binds the thread id as well as the caller; the map UI sends it |
| 24 | [A laptop that writes nothing](#stage-24) | 2026-10-03 | `AGENT_MODE=local` makes a laptop run write to no shared store; an override list wrote seven conversations into prod |
| 25 | [Starting a child without forking the agent](#stage-25) | 2026-10-01 | on macOS every child starts by `posix_spawn`; nothing in the agent process forks |
| 26 | [Permutations run in the agent's own process](#stage-26) | 2026-10-02 | Gi* no longer starts a loky worker pool, the last known fork of the agent process |
| 27 | [A library that crashes instead of refusing](#stage-27) | 2026-10-02 | regionalize checks the graph before pygeoda sees it; a split layer is refused, with its parts |
| 28 | [The retrieval peer binds what retrieval asks for](#stage-28) | 2026-10-03 | search binds one MCP tool, not all 14; a scope with no tool on the server binds nothing |
| 29 | [Thirty-five branches into one log](#stage-29) | 2026-10-03 | every open PR and finished branch landed and renumbered; four conflicts git merged cleanly and got wrong |
| 30 | [A file_id and a path are checked against the file's owner](#stage-30) | 2026-10-03 | every lookup by id makes the owner check, and so does a path into the store from the file, code and geo tools |
| 31 | [Published to the host, not the network](#stage-31) | 2026-10-03 | the stack's three ports bind 127.0.0.1; the agent reaches its services by name and never used them |
| 32 | [The fallback reads past ASCII and stops at a sentence end](#stage-32) | 2026-10-03 → 2026-10-05 | Rondônia and São Paulo become candidates; a period that ends a sentence ends the run, unless it closes an abbreviation |
| 33 | [The picker offers only models that can call tools](#stage-33) | 2026-10-04 | AnvilGPT models are asked for one tool call and left out of `/agent/models` if they refuse; an outage hides nothing; a saved choice no longer offered resets to the default |
| 34 | [Public data through a gate, not a network](#stage-34) | 2026-10-04 | `fetch_public_data` downloads from allowlisted public hosts into a conversation file the offline sandbox reads; code alone had answered a tract count from memory, wrong |
| 35 | [Lumen, in dev mode only](#stage-35) | 2026-10-06 | NCSA's OpenAI-compatible Lumen joins the picker in dev and local mode; its windows come from its own catalogue |
| 36 | [The gate stops flagging correct runs, and its unknowns stop re-running them](#stage-36) | 2026-10-08 | a declared label is not a measurement; `points` is a count; a gate `cannot_determine` is a caveat, not a reason to redo the analysis |
| 37 | [A re-grounding pass keeps the turn's record, and stops chasing claims no tool can make](#stage-37) | 2026-10-08 | a second peer run adds to the result slot instead of replacing it; routing claims with no routing tool are cut, not re-run; imperial units; a unit-only unknown is a note |
| 38 | [A peer that can find what it measures, and stops when it repeats itself](#stage-38) | 2026-10-08 | `overpass_search` bound to both measuring peers with a file; an identical repeated call is answered, then ends the run; a delivered answer drops the partial banner; a feature list names its source |
| 39 | [Travel figures in no tool result are cut, whether or not the audit flags them](#stage-39) | 2026-10-08 | a deterministic scan of the answer; rule (2) matches numbers on their boundaries and no longer reads the peer's summary as evidence; a lead-in loses its line when its whole list is cut |
| 40 | [Six Overpass names, four servers, two operators](#stage-40) | 2026-10-08 | `overpass_search` tries z.overpass-api.de first and falls back as far as maps.mail.ru; in 8 probe rounds the old list answered 5, the new one 7 |
| 41 | [Whole tasks, re-run after every change](#stage-41) | 2026-10-08 | a 17-task GIS harness with pinned data and mechanistic scores; every model call reports its tokens |
| 42 | [One record of the turn, progress instead of counts, a plan in state](#stage-42) | 2026-10-08 | an append-only turn log every view derives from; identical calls answered from it; two steps that add nothing end a run; the task and plan ride in every peer step's system message |
| 43 | [A number carries its unit and where it was measured](#stage-43) | 2026-10-08 | units parse with a unit library; the gate reports declarations, operations and their CRS as facts; the vocabularies and name heuristics are deleted; tools emit typed outputs |
| 44 | [Facts, a number scan, one verdict](#stage-44) | 2026-10-08 | every stated figure is resolved to a recorded number across units; figures no bound tool produces are cut; every check feeds one banner; the gate speaks only for the runs the answer uses |
| 45 | [Every source catalogued, every answer naming its sources](#stage-45) | 2026-10-08 | a source catalogue with coverage, extent and licence; peers see what each source leaves out; extents checked before fetching; a Sources line rendered from the results the answer used |
| 46 | [A banner only when a check found something](#stage-46) | 2026-10-09 | the answer carries a banner only for a problem or a failed peer; "not checked" stays in the verdict payload; a decimal point no longer ends a sentence; unit conversions, numbers inside lists and short local sums resolve; a matched join with sparse columns passes |
| 47 | [A projected raster is measured in metres and drawn where it is](#stage-47) | 2026-10-09 | the terrain tools read the raster's CRS: the T06 UTM DEM's pixel goes from 3,339,600 m to 30.01 m and its layer from nowhere to Champaign; the PROJ repair is probed per call; aspect and hillshade directions fixed |
| 48 | [Measured numbers reach the gate without being declared](#stage-48) | 2026-10-09 | a figure printed with a unit is typed, and inherits the CRS of the measuring call whose value it equals; a geographic CRS or a feet CRS read as metres fails; no declaration or prompt needed |
| 49 | [Three ways to reach public data](#stage-49) | 2026-10-09 | sandbox code gets public data through a tool bridge (two mounted directories, the agent's fetch policy per call, every call in the turn record) or, for measurement only, a network; on the sweep's 12 failed questions: offline 4 correct, network 8, bridge 8, and only the bridge names the data its code fetched |
| 50 | [The extraction work lands, and the agent reads a record of its own](#stage-50) | 2026-10-08 (recorded 2026-10-10) | PR #83 merges M8.1–M8.71; the VM searches a static Postgres copy with the bundle on; the ingestion service is not deployed |
| 51 | [The fetch reads the store the search read](#stage-51) | 2026-10-10 | `get_kb_block` and `kb_for_elements` read Postgres under `AGENT_KB_DB`, as search does; unit and method-spec ids resolve; a failed database is reported, never a fallback |
| 52 | [Every check measured against the scored archive](#stage-52) | 2026-10-12 | each check's precision and recall replayed offline over 493 scored turns; the stage 46 baseline reproduced; false alarms by cause; a fixture subset in CI fails when a check's numbers move |
| 53 | [Two runs that disagree, and a standard method recomputed](#stage-53) | 2026-10-12 | the same figure from two runs must agree; hand-written kriging, esda Gi*/Moran and the Gi*, Moran, slope and zonal tools are recomputed with a reference library from the run's own inputs; both are banners at 100% measured precision; the replayed banner goes from 40% / 13% to 74% / 56% |
| 54 | [A figure's kind is read from the code that computed it](#stage-54) | 2026-10-12 | a static pass over the recorded code says what each declared figure is (a count of which frame's rows, of pixels or of list items; a statistic; a measurement; a column's value); the count, unit and CRS checks fire only when it is known; a degree measurement only compared with zero or only printed before a reprojected one, and an empty column no line reads, are set aside; banner false alarms 15 → 7 with every earned catch kept |
| 55 | [Gi\* as Getis and Ord define it](#stage-55) | 2026-10-12 | `local_getis_ord` uses binary weights with the focal area included by default (it row-standardised): 13 hot spots on T09's lattice where it said 1; `transform` asks for another, `z_counts` counts the z-scores |
| 56 | [Where every file, result and number came from](#stage-56) | 2026-10-12 | a per-conversation lineage graph written by the code that acts (file store, staging, fetches, the turn log), persisted in each file's record; the Sources line names every source upstream of what the answer used; a claim a note the work was shown states is supported by that note |
| 57 | [A cited source links to its platform page](#stage-57) | 2026-10-13 | graph hits take their type from the node label; a typed duplicate wins dedup; agent-KB hits resolve their 8-character parent to the platform id; every source carries its thumbnail as `thumbnail_image` |
| 58 | [Text2Cypher asks the model the agent runs on](#stage-58) | 2026-10-13 | the search agents' LLM call goes through `build_default_llm`, so it follows `AGENT_LLM_PROVIDER` and that builder's per-model parameters; on the VM it had called OpenAI gpt-5.6-luna with `max_tokens` and got a 400 every time |
| 59 | [Every turn reports what it cost, and keeps it](#stage-59) | 2026-10-14 | each model call is priced as it ends; the turn's total is returned with the answer, kept on the conversation's history entry and stored whole on its trace |
| 60 | [A named boundary comes back as one polygon with its area](#stage-60) | 2026-10-15 | `overpass_search` rebuilds boundary and multipolygon relations into polygons with an ellipsoidal `area_km2`; name searches ask for relations first; a timeout remark fails over to the next mirror |
| 61 | [The agent can see why a tool answered as it did, and ask the service itself](#stage-61) | 2026-10-15 | `overpass_search` returns `diagnostics` (and on `debug=True` the QL, every mirror attempt and the raw response); the code bridge gains a capped, read-only `overpass_query` |
| 62 | [Asking the user, measured: a clarification gate and a simulated-user harness](#stage-62) | 2026-10-15 | `AGENT_CLARIFY_POLICY` (never/assume/ask, off by default) and a simulated-user harness; on 14 MultiGlobeQA tasks `ask` got 9 right against 5 for `never` and `assume` |
| 63 | [A chat-only client gets no map machinery](#stage-63) | 2026-10-15 | `chatOnly`, a listed key or a listed source turns off the map tools, map_layer events, the map retry and map wording for the platform's server-to-server calls; the map UI is unchanged |
| 64 | [Disputed claims are checked by code against the turn's data](#stage-64) | 2026-10-15 | a claim the auditor disputes is checked by code against the turn's own files (`agent_runtime/claim_checker`); off unless `AGENT_CLAIM_CHECK=1` |
| 65 | [A finished map is not followed by a search of the turn's own files](#stage-65) | 2026-10-15 | the search peer stops re-reading the conversation's outputs; a search after a delivered map is vetoed unless retrieval was asked for; failure lines name the exception; choropleth_image reads GeoJSON |
| 66 | [Answer validation can be turned off](#stage-66) | 2026-10-15 | `validation: false` per request or `AGENT_VALIDATION=0` skips the audit, number scan, re-grounding pass, agreement/reference recomputation and artifact corrections; the verdict says "unverified"; the map UI has an "Answer validation" setting |
| 67 | [One map layer per source file](#stage-67) | 2026-10-15 | a layer's id is the content key of the file it shows, applied where every descriptor becomes a `map_layer` event; drawing a file again restyles and renames its layer in place |
| 68 | [A turn that ran tools and wrote no code is not told "the code did not run"](#stage-68) | 2026-10-16 | the analyze peer no longer stamps `executed=False` on a turn that wrote no code, so synthesis is not told "the code did not run" after tools succeeded |
| 69 | [A road network comes back whole, as a file](#stage-69) | 2026-10-15 | raw Overpass filters (`~`, `!=`, `[key]`, `key in (...)`) pass through; 'road network' asks for every drivable class; a network is written to a GeoJSON file and drawn from it, and the model reads counts |
| 70 | [Overpass keeps its last good answer](#stage-70) | 2026-10-16 | every good Overpass answer is kept on disk by the hash of its query text; when every mirror fails the kept copy is served, marked `cached` with its time, and the Sources line says so; identical calls in flight are sent once, at most two requests at a time |
| 71 | [A chat-only client gets no graph or agent-KB search](#stage-71) | 2026-10-16 | for the platform (chat-only) the Neo4j and agent-KB tools are not bound, and the Neo4j query runners, the Text2Cypher search, the agent-KB search, block read and KB join refuse for the turn; the map UI keeps both |
| 72 | [The platform searches only what it can show](#stage-72) | 2026-10-16 | a chat-only turn searches keyword, semantic and spatial (the platform OpenSearch index) and OpenGeoData only; web, Overpass and the search agents are off; the evidence sent keeps only platform element types |
| 74 | [Lumen turns cost coins, the default leaves a low pool, and each user has a daily budget](#stage-74) | 2026-10-16 | Lumen calls priced in coins at Lumen's published rate; default fails over to gpt-5.6-luna at 90% of the pool used and returns below 80%; 3 coins and $3 per signed-in user per day |
| 75 | [A layer with NaN in its attributes still reaches the map](#stage-75) | 2026-10-17 | every `.geojson` the download route serves, and every SSE event, is strict JSON (NaN/Infinity written as null); add_map_layer stores strict JSON too; a layer that fails to draw is named in the trace and on the answer card |
| 76 | [Map layers say what they are](#stage-76) | 2026-10-17 | `add_map_layer` render="auto" lets a given column decide (class names → categories, numbers → choropleth); `reverse_geocode` names the place at a coordinate and no prompt may name one from memory; `route` and `network` renders draw a path and its road network the way a navigation app does; the client owns the category palette and the agent sends a colour only when the user asked (`color`, `class_colors`) or it means something (Gi*, LISA) |
| 77 | [An answer whose figures no result holds is not shipped](#stage-77) | 2026-10-17 | always on, whatever the validation setting: when at least 3 figures are stated and 60% or more resolve to nothing the turn recorded, those statements are taken out and the answer says they could not be computed, naming the failed code runs |
| 78 | [A code run can be watched, stopped and reviewed while it runs](#stage-78) | 2026-10-17 | 180 s limit (cap 600); a heartbeat and a run bar in the UI; Stop cancels the turn on the server and kills the container; rule checks before the run; a model reviews the running code with a live stack sample and stops it on a critical verdict it can back with the code (performance stops wait for 30 s and a re-check); a timed-out run names the line it was on; inspect_vector reports vertices |
| 85 | [Every model call has a timeout](#stage-85) | 2026-10-19 | `AGENT_LLM_TIMEOUT_SECONDS` (240 s; 280 s on AnvilGPT, under its 300 s gateway) and `AGENT_LLM_MAX_RETRIES` (1, was the client's 2) on every chat model; a timeout reads "Model call timed out after N s …" and the supervisor stops re-routing to the stalled model; still no `max_tokens` |
| 88 | [The agent's own model client](#stage-88) | 2026-10-19 | `AGENT_MODEL_CLIENT=own` (default `langchain`) puts the agent's own OpenAI-compatible client under every model call, behind a `BaseChatModel` adapter that sends `ChatOpenAI`'s exact body: a deadline per attempt (`AGENT_LLM_TIMEOUT_SECONDS`), Stop mid-call with the socket shut, bounded retries (`AGENT_LLM_MAX_RETRIES`), streaming, the reasoning carry-over and stage 59's cost accounting unchanged |
| 94 | [The code peer runs in its own loop](#stage-94) | 2026-11-17 | `AGENT_CODE_LOOP=own` (default `langchain`) runs the code peer's same tools and prompt in `code_loop.py` instead of a `create_agent` graph: an explicit step limit (`AGENT_CODE_LOOP_MAX_STEPS`, 30) that ends with a message and keeps the run's results, the progress rule, the repeat memo and the brief read from the turn log, Stop between steps, the same budget trim, tool failures worded as the graph's; swapped at the two construction lines of `default_code_fn`; the supervisor graph and checkpointer untouched |
| 98 | [The code peer's own loop runs the supervisor's checks where the model ends](#stage-98) | 2026-11-18 | Under `AGENT_CODE_LOOP=own`, a reply with no tool call is checked with `supervisor.graph`'s own predicates (unrun code, a tool at a dead end, a map claimed and not delivered, a named embedding model that did not run); a failure appends the supervisor's observation and the same run continues, once per check per run, inside the step limit; the outside checks stand down for what the loop handled (`checks_handled`); `AGENT_CODE_LOOP_CHECKS=0` turns it off; the grounding audit stays outside |
| 99 | [A proof: our tools, identity and checks around DeepSeek Harness's loop](#stage-99) | 2026-11-23 | `dsh_proof/`, imported by nothing deployed: dsh runs the loop behind our gateway; the analyze toolset runs in Python as the registered user and conversation, reached through a dsh tool plugin; the supervisor's map check steers from `agent/turn-stopping`; a slim profile removes dsh's 33 built-in tools and its telemetry; `gis_harness` scores it through `api/server.py`'s HTTP surface |
| 100 | [One loop with the checks around it](#stage-100) | 2026-11-23 | The supervisor's synthesis checks run around a single loop (`dsh_proof/checks.py`: fixed decide, pass-through synthesis). Three trials of six examples: current 18/18 in 2,115 s, dsh 18/18 in 1,366 s, a single Python loop 18/18 in 1,252 s; the loop engine is within noise, the single loop is the gain |
| 101 | [The framework's own loop as the single loop](#stage-101) | 2026-11-23 | The own loop (`code_loop.OwnPeerSession`, stages 94/98) on the own client (stage 88) runs the analyze toolset as the single loop, bound to trimmed tool schemas: 18/18 in 1,187 s, 176 model calls, 4.49M prompt tokens, the leanest arm. The own client now honours `HTTPS_PROXY`/`NO_PROXY` |
| 102 | [Three ideas from DeepSeek Harness in the own loop](#stage-102) | 2026-11-23 | An empty completion is re-asked (`AGENT_CODE_LOOP_EMPTY_RETRIES`, 2); a tool call left without a result is answered "outcome unknown" or "not started" instead of erasing its siblings; a tool result over `AGENT_TOOL_RESULT_INLINE_CHARS` (16,000) is sent as head and tail with a pointer to the full text, saved to the conversation's files. All three change what the model is sent, never the record |
| 103 | [A stable prefix: fixed system message, one-time compaction](#stage-103) | 2026-11-23 | `AGENT_CODE_LOOP_CONTEXT=stable` (default `trim`): the brief rides in the history as a reminder stored once per change, and the context is compacted in one-time steps (older results pruned, oldest whole turns folded into a deterministic digest) instead of trimmed every step. Live 6-turn conversation: first call of each later turn 97–99% cached against 0–3% (trim) once a budget binds; uncached prompt tokens down 72–75% |
| 104 | [The evaluation reads the map and the files, not only the words](#stage-104) | 2026-11-24 | The designed four-turn conversation is scored three ways per turn: what the event stream delivered (`designed.py`), what the produced vector and raster files hold, including the follow-up's figures against the turn-2 file (`designed_eval.py`), and what the real map UI drew when the turn is replayed through it (`gis_harness.screenshots`). Four arms × three trials: all 12/12 on every layer; the current stack alone answers the follow-up from its record (2 calls, no tools), and dsh alone draws the county once |
| 105 | [The rest of the GIS harness on the current stack, the own loop and dsh](#stage-105) | 2026-11-24 | Twelve remaining harness tasks × three trials on three arms. Solvable tasks at parity (22/23, 21/21, 22/23 after Overpass 504s); the single loops make 26–28% fewer model calls. Refusals 12/12 for the current stack against 9/12 for each single loop: on U04 they say the destination is unreachable, then volunteer the travel time to the nearest reachable node, which the harness scores as invented. One dsh turn ended on its own narration |
| 106 | [A request may narrow what a deployment offers, never widen it](#stage-106) | 2026-11-30 | `skillPaths` named any server directory for skill discovery and `codeExec: true` overrode `AGENT_CODE_EXEC=0`, with no check on the caller. Both are now honoured only in `dev` and `local` mode (`deployment_mode.request_may_widen`). A tool can be declared not idempotent, so the repeat memo runs it every time |
| 107 | [The peers' toolsets are plugins, resolved from one registry](#stage-107) | 2026-11-30 | `agent_runtime/plugins/`: one manifest per toolset (id, loops, position, gate, tools, capability clause, per-tool flags), hooks checked by pluggy at registration, and a registry that owns order and failure rules. Both peer builders, the capability registry and the single loop's mirror now read it; 411 lines of hand wiring removed. Held identical to the old builders over 248 gate combinations (names, order, descriptions, schemas) |
| 108 | [The agent can ask the user, and a plugin can demand an approval](#stage-108) | 2026-11-30 | `ask_user` (off unless `AGENT_ASK_USER=1`) and a `before_tool` hook answering *ask* both end the turn on a question, sent as the answer and a `question` SSE event; the reply is an ordinary next turn, joined to its request. An approval is bound to the exact call and used once. The map UI draws the options as buttons. Live: "Springfield" asked which of 16, and one click drew the Illinois boundary |
| 109 | [The single loop is a runtime, behind `AGENT_LOOP=single`](#stage-109) | 2026-11-30 | `agent_runtime/single_loop.py`: one loop in place of the decider and the three peers, inside the same graph and checks; off by default, selectable per request. Six examples × 3 beside the peers: 18/18 against 17/18, 22% less time, 25% fewer model calls. A follow-up now takes 4 calls (the earlier recompute was the proof's server not passing the conversation, not the checks). Declining without a stand-in figure is open for both arms: 9/12 clean each |
| 110 | [The plugin list can be read: `GET /agent/plugins` and the settings panel](#stage-110) | 2026-11-30 | A read-only list of every plugin, loaded or not: what it is, on / off / disabled, on which turns it binds, why it is off, and its tools. State is found by asking the registry what it would bind with and without a file. The map UI's settings panel draws it, folded. Nothing can be switched from it |
| 111 | [The map UI's tabs are Chat, Plugins and Workflows](#stage-111) | 2026-11-30 | Chat, rs-embed, Spatial Analysis became Chat, Plugins, Workflows. Plugins has Installed (the stage 110 list, moved out of the settings panel) and Market (an honest empty state). The rs-embed operations panel now opens from the `rs_embed` plugin's row |
| 112 | [On a chat-only turn the single loop is told there is no map](#stage-112) | 2026-11-30 | First run on the prototype server: three browser tests passed. A chat-only call through the single loop withheld the map tools and still said "shown on the map", because the loop's persona lacked the note the peers' answer writer gets. It has it now |
| 113 | [Skills in the Agent Skills format load as written](#stage-113) | 2026-11-30 | Front matter is read as YAML, with the old parser as fallback; `allowed-tools` splits on spaces; `metadata`, `license` and `compatibility` are kept; binary files are marked; the catalog names the skills it cannot fit. Five spec-shaped skills that failed now load |
| 114 | [A loaded skill's files are in the code sandbox](#stage-114) | 2026-11-30 | `load_skill` copies the skill's directory into the conversation's workspace at `skills/<name>/`, so its scripts run as files and its binary assets are readable. Measured in the real sandbox |
| 115 | [Users keep, install and share skills](#stage-115) | 2026-11-30 | A per-user skill store with content-hash versions, the format's checks, private/link/public visibility, moderator takedown, and installs pinned to a version. Installed skills reach only their user's turns, after the shipped ones. Routes in a blueprint |
| 116 | [A skill can be fetched from a GitHub repository](#stage-116) | 2026-11-30 | Preview and import a skill from a public repository, pinned to a commit; newer commits are offered, never applied; an unlicensed repository's skill is private only. Measured live against this repository |
| 117 | [The agent can change the layers already on the map](#stage-117) | 2026-11-30 | Requests carry the map's layers (no geometry); a `map_action` tool shows, hides, removes, renames, reorders and zooms them, sent as a `map_action` event. The map UI's layer changes go through one function. Measured live |
| 118 | [A plugin declares its panel in its manifest](#stage-118) | 2026-11-30 | `Plugin.panel`, validated at boot: a widget the page ships (rs-embed) or elements the page draws (terrain: fields and prompt buttons). The Plugins tab opens any declared panel; the frontend keeps no plugin ids |
| 119 | [Rules written as data, applied by the host](#stage-119) | 2026-11-30 | Tool rules (ask/deny on matching arguments) and answer rules (must mention), from `AGENT_RULES_FILE` and each user's own list; a rule never allows. A Rules section in the Plugins tab. First live approval from a plugin |
| 120 | [The loop can hand reading to a subagent](#stage-120) | 2026-11-30 | `spawn_subagent` (off by default): a child loop with its own context, the parent's tools filtered, its guards and log, no recursion, a step cap. Live: works, but the child spent the turn's shared web budget |
| 121 | [Users' own tools, run only in the sandbox](#stage-121) | 2026-12-01 | Sandboxed tool plugins: `plugin.json`, `tool.py`, `tests.json`; the host runs the tests in the sandbox and grades them; stored, shared and installed like skills; installed tools run in their owner's turns. Live: uploaded, verified, called in a turn |
| 122 | [Create mode: the agent writes a tool for its user](#stage-122) | 2026-12-01 | Entered only by a user toggle; four draft tools (write, read, test, submit) in the workspace; the host checks and tests; a submitted plugin is a draft until its owner installs it. Live: drafted, graded 2, installed, used in the next turn |
| 123 | [A user's guards and checks, run in the sandbox](#stage-123) | 2026-12-01 | Route 2: a sandboxed plugin may declare a `before_tool` guard for named tools and an `answer_check`; the host tests them and runs them in the sandbox, only in their owner's turns. A guard that fails denies. 0.26 s a run |
| G1 | [The model proxy: every model call metered, deadlined and recorded outside the agent](#stage-g1) | 2026-11-30 | Behind `AGENT_MODEL_PROXY_URL` (off by default). An OpenAI-compatible proxy holds the OpenAI, Lumen and AnvilGPT keys, charges each call to the existing daily credit limit as it passes and refuses the next once the day is spent, refuses calls past a turn deadline, and records which model answered. Ours rather than LiteLLM's |
| G2 | [The egress proxy and the code execution service](#stage-g2) | 2026-11-30 | Behind `AGENT_CODE_EXEC_EGRESS` and `AGENT_CODE_EXEC_SERVICE_URL` (both off by default). A networked run joins an internal Docker network whose only exit is Squid, which allows the level's hosts on public addresses only, within per-run caps, and logs every request with its run and turn. A service starts the containers, so the agent can run without the Docker socket |

Stages 8, 9 and 10 began as independent branches and **merged into `prototype`** at `e0e1f92`
(identity) and `b511460` (the decider and tool-surface work), with `c180490` closing the upload
gap afterwards. Deployment state is at the end; do not infer it from the commits — at the time of
writing the deployment runs `AGENT_MODE=dev`, so stage 9 is shipped but not switched on.

A stage is a coherent shift, not a time slice, so two can overlap: stage 4 (the extraction into
`agent_runtime/`) happened *while* stage 3 was the operating model, and changed nothing about how
the agent decided. Stage 3 is called out separately from the packaging around it because it is
the model the system actually ran on for two months, and the one stage 10 deletes — a reader
asking "what was agents-as-tools?" should land on it, not on a subsection about file layout.

One thread runs through all of them: **the system repeatedly discovers that a component was
deciding from what was cheap to compute rather than what the decision needed**, and the fix is
almost always to give it the record that already existed somewhere else.

---

## Stage 0 — Two Flask servers {#stage-0}

*2025-04-08 (`a5e0a88`) → 2025-09. ~5 commits.*

The repo is two unrelated Flask processes. `embedding-server/dense_embedding_server.py` serves
`POST /get_embedding` from `all-MiniLM-L6-v2`. `metadata-extraction-server/minio_webhook.py`
takes an S3 event and shells out to an extractor that uses `ast` for Python, regex for Java,
`nbformat` for notebooks, and rasterio/fiona for raster and vector bounds, writing results back
as MinIO object tags. Stores: OpenSearch and MinIO.

**There is no LLM in the project until 2025-10-06.** No prompts, no agent, no state object. This
is worth stating because it dates everything else: the first prompt in the history is six months
in, and the supervisor architecture is fourteen months in.

---

## Stage 1 — A RAG pipeline with a typed state {#stage-1}

*2025-10 → 2026-01. ~34 commits.*

### 1.1 The first LLM, and the first prompt (`e885183`)

`generation.py` and `llm_utils.py` arrive together. The state shape —
`query_information` / `session_context` / `evidence` / `planner_reasoning` / `answer` — appears
here only as a hand-written literal in `main()`, not as a type. **Reason not recorded.**

The first system prompt establishes a rule that survives to today: *"Your ONLY source of truth is
the `<doc>` blocks provided"*, with *"If you cannot find an answer, reply exactly: 'I don't have
enough information.'"*

### 1.2 The typed state contract (`a4edd87`) — the foundation everything else sits on

`state.py` introduces `AgentState`, `EvidenceEntry`, `ensure_state_shapes` and `merge_retrieval`.
Before it, five search modules each returned their own dict shape and were called ad hoc. After
it, every retriever is `f(state) -> hits` merging through one deduplicating function.

That contract is why generation, LLM reranking, hallucination auditing and an entire external
catalogue could be added later without touching the retrievers. It is the direct ancestor of
today's `SupervisorState`.

A detail that causes trouble later: `merge_retrieval`'s limit is **cumulative across sources**
(`space = max(limit - len(current_docs), 0)`), not per-source.

### 1.3 The declarative router, deleted five days later (`a4edd87` → `0e0435d`)

`a4edd87` also added a `SearchStrategy(name, predicate, runner, …)` table. `0e0435d` deleted it,
cutting `routing.py` from 206 lines to 20 and replacing it with hardcoded `if` gates. It also
orphaned `search_agents.py` — after this commit nothing imports it, and nothing imports it at the
end of the era either.

**Reason not recorded**, for any part of the reversal.

### 1.4 Two routers written and never wired

`search_agents.py` (orphaned above) and `router_llm.py` (`f997384`, 364 lines) both implement
LLM-driven routing. `router_llm.py`'s own README says the position plainly: *"routing.py #
Original router (unchanged)"*. `docker-compose.yml` exports `USE_LLM_ROUTER`, and **no Python
file in the era reads it**. The flag is dead on arrival.

### 1.5 Prompt revisions in this stage

| commit | change | reason |
|---|---|---|
| `0e0435d` | the generation prompt is cut to *"You are a factual assistant. Use ONLY the provided evidence. Cite by [doc_id]"*; the hyperlink block is deleted; context format goes from `<doc>` blocks to flat `[doc_id] title:` lines | **not recorded** |
| `971fd9d` | the prompt is restored and expanded — `<doc>` blocks return, snippet 800 → **2000** chars, 10-document cap, the `[doc_id]` auto-append hack deleted | *"Replicate the javascript prompts and structure"* — parity with the platform's existing JS implementation |
| `4b9eae8` | first rerank and hallucination-audit prompts, including *"Scores MUST show meaningful variance"* and a JSON verdict schema | reason not recorded; the schema shape becomes a measured defect in stage 6 |

### 1.6 Worth knowing

`api_server.py` was **unimportable for eight days** (2026-01-14 → 01-22). A commit titled
*"Revert to see the references"* left a literal `\n+` on line 20 — a module-level `SyntaxError` —
silently repaired later by an unrelated commit.

`f0cd457` raised `top_k` from 8 to 100 with no recorded reason. Given `merge_retrieval`'s
cumulative cap, a budget of 8 consumed by keyword hits would leave opengeodata zero slots — that
is a reading of the code, not a claim the commit makes.

---

## Stage 2 — The agent arrives {#stage-2}

*2026-03. The repo gets an agent for the first time: an LLM that calls tools, rather than a
pipeline that runs stages.*

### 2.1 One executor, one intent (`2cfcdf8`, `37b7f6a`)

`rag_pipeline/langchain_agent_executor.py` (266 lines) introduces `build_agent_executor` and
`run_agent_query`, with a single inline `system_prompt`. `37b7f6a` grows it to 893 and splits the
one prompt into three roles — `SEARCH_AGENT_PROMPT`, `ANALYSIS_AGENT_PROMPT`, `CODE_AGENT_PROMPT`
— alongside `_classify_intent` (keyword hints) and `_select_allowed_tools`, which narrows the
bound tool list per intent.

That pairing is the stage's shape: **one executor, with the tool list filtered by a
keyword-classified intent.** Tool *policy* is decided before the model runs, not by it.

The origin prompt's core survives everything that follows: *"Use only tool outputs as evidence;
don't hallucinate citations"* and *"Cite only doc_ids that appear in the tool response."*

### 2.2 The first graph, then its removal (`deefd45`, `8c502d6`, `0bf5449`)

`deefd45` adds a LangGraph `StateGraph` — `initialize → route → search → extract → analysis →
finalize` — with `InMemorySaver` keyed on `thread_id`. `8c502d6` flattens it so search and
analysis become *siblings* off a conditional edge rather than a chain, and gives each a child
thread (`{thread}::search`, `{thread}::analysis`) so the two stop sharing checkpoint state.
`0bf5449` adds a `direct_answer` branch and its prompt: *"answer from the supplied conversation
history only… Do not call tools."*

This graph lasts one day. Stage 3 removes it.

---

## Stage 3 — Agents as tools {#stage-3}

*2026-04-08 (`cd031f3`) → 2026-06-09. The operating model for two months, and the one stage 10
deletes.*

### 3.1 The orchestrator becomes an agent (`cd031f3`)

**The `StateGraph` is removed entirely** — only `langgraph.checkpoint.memory` survives the
import. In its place, an orchestrator LLM is handed *the other agents as tools*:
`answer_from_memory`, `search_agent_evidence`, `analysis_agent_answer`, and later
`code_agent_answer`, assembled by `_collect_orchestration_tools`.

There is no route to plan. The route is **reconstructed afterwards** by
`_build_orchestration_trace` from which tools were actually called — which is why the README
wording changed from *"Inspect the agent graph locally"* to *"Inspect the agent flow locally"*.
There was no longer a graph to inspect.

`ORCHESTRATOR_AGENT_PROMPT` states the goal as *"answer the user query with the minimum necessary
work"*, with rule 3: *"prefer calling `search_agent_evidence` before `analysis_agent_answer`."*
Delegation is a suggestion in prose, because nothing structural enforces order any more.

### 3.2 What the shape cost

Nesting is the defining property: Orchestrator → AnalysisAgent → CodeAgent → SearchAgent can run
three deep, and *"SearchAgent is the only leaf that reaches the real RAG search backends."* Each
level is a separate executor with its own context, and evidence is not shared — each search-tool
factory got **its own empty `search_invocations` list**, so there was no dedup across the
hierarchy (fixed in `d2d23df`, which also removed an LLM call that chose among exactly one route:
*"Pure waste"*).

It is also where the monolith peaked. `f3533e1` takes the file to **2048 lines** and is kept on
the mainline as an explicit failure record: *"Try to add an orchestrator agent. The MCP tools are
all under search and try to classify them dynamically. These features are not workin as
expected."*

### 3.3 Prompt revisions in this stage

| commit | change | reason |
|---|---|---|
| `cd031f3` | SearchAgent gains *"Do not infer local file paths or use file tools unless the user explicitly provided attached/uploaded files"* | the agent was inventing file paths |
| `f3533e1` | AnalysisAgent gains *"If the user would benefit from executable code… call `code_agent_answer`"*; CodeAgent gains a `Dependencies:` section | delegation between agents is prose, so it has to be written down |
| `f3533e1` | the orchestrator's file rule is **loosened** to *"you may use file tools directly yourself"* | the strict version from a day earlier blocked legitimate use |
| `8dc7f25` | *"do not fake binary files with `write_output_file`"* | the model had been writing fabricated binaries through the text file tool |
| `7f71a90` | *"Never call `load_skill` twice in the same assistant turn"*, across four prompts, enforced in code by per-run loaded sets | a code comment names it: *"Some models pass the skill directory as `resource_path` after the main skill is already loaded"* |

### 3.4 Why it lasted, and why it ended

It survived stage 4's extraction unchanged — the packaging moved it without altering the model.
Stage 5 replaces it in a day, and `665db95` then freezes it into `agent_runtime/legacy/` behind a
registry, where it remains selectable until **stage 10** removes it. By then it had not been
touched for three months and could not reach half the tool surface.

---

## Stage 4 — The monolith becomes a package {#stage-4}

*2026-04-11 → 2026-05-07. Structure, not behaviour — it overlaps stage 3 in time and changes
nothing about how the agent decides.*

### 4.1 The extraction, done twice, independently

After `9a40136` the history **forks into two branches that both extract `agent_runtime/`**, and
they are not merged for a month.

*Branch A* (`refactor/agent-runtime-extraction`) splits the monolith in place across six commits
on 2026-04-11, each reporting the remaining size: `graph_state.py` (56) → `intent_classifier.py`
(*"2048 → 1717"*) → `tool_policy.py` → `executor_factory.py` (*"1668 → 1271"*) →
`runtime_utils.py` (*"1271 → 875"*, reason: *"pure functions with no side effects — ideal for unit
testing"*) → `graph_nodes.py` + `graph_runtime.py`, which deletes the monolith. Final:
*"7 focused modules totaling 2300 lines, with the largest being 453."*

*Branch B* (`Restructure-agent-repo-architecture`) moves whole files instead, leaving one-line
re-export shims, then decomposes them into **the same seven module names** — arrived at
independently. Its internals differ: it kept a `StateGraph` and defined a
`VERIFICATION_AGENT_PROMPT` that exists nowhere else in the history.

**The merge `c504ec0` lists 21 conflicted paths.** Branch A's seven modules won byte-identically;
branch B's file relocations won. Branch B's graph and its verification agent were discarded.
**No commit records why branch B was started two days after branch A began on the same problem,
or why its decomposition was dropped.**

The residue is still visible: seven `rag_pipeline/*.py` files are five-line `sys.modules` aliases
pointing into `agent_runtime`.

### 4.2 Around the core

`d08d580` makes `rag_pipeline/search/` a subpackage; `eea3bb8` fixes the resulting circular
import with a lazy `__getattr__`. `be91702` lifts the Flask layer into `api/` — and fixes a
Dockerfile that *"was missing both"* new packages. `9af4ea2` replaces a hand-rolled FastAPI MCP
shim with the official SDK (`FastMCP`); `a5d2461` adds dual transport (`/mcp` + `/api`) and fixes
a real bug recorded in a code comment: *"Bypassing this with `spec_from_file_location` created a
second instance of every module and broke shared state between tools."*

`db75167` adds the first loop bounds — `max_iterations=15`, `max_execution_time=120`,
`recursion_limit=25` — *"discovered during live MCP testing where an AnalysisAgent loop had to be
killed manually."*

`53dc3be`: CPU-only torch, *"Full CUDA torch pulls ~4GB of NVIDIA libraries per image, exhausting
disk on the VM."*

### 4.3 Prompt revisions in this stage

Prompts moved file (`fdff3d8` lifts all five into `executor_factory.py`, `e583e60` splits them
per layer) without changing text. The revisions themselves belong to stage 3.

### 4.4 A taxonomy that was never consumed

`722e4ed` adds `@mcp_tool(category=...)` validated at decoration time against six categories, and
says it is *"replacing the hardcoded tool-name sets in graph_state.py (consumption comes in the
next commit)"*. **That consumption never lands.** At the end of the stage `tool_policy` still
switches on the name sets, and no commit in the range touches it with the string `category`. The
taxonomy is metadata-only — and the name sets it was meant to replace are still what stage 10
finds binding half the tool surface out of reach.

### 4.5 A tool unreachable for three weeks

`9c45d82` is a one-line-per-call fix: `neo4j_search_tool` was calling the tier-3 function instead
of the 3-tier dispatcher added in `ad6361b`, so the hierarchy had been unreachable from the agent
since it was written. The same shape as stage 7's `list_conversation_files`: registered, wired,
documented, and not actually reachable.

---

## Stage 5 — Supervisor over peers {#stage-5}

*2026-06 → 2026-07. 42 commits. This is the pivot of the project.*

### Stage S5.1 The model changes (`7adf7d1`, then `fb8bdfa` one day later)

`7adf7d1` introduces `supervisor_graph.py` behind `AGENT_SUPERVISOR`, **off by default**. Its
docstring states the model: search, analysis and code are **peer** capability nodes sharing one
typed `SupervisorState`; an LLM supervisor picks the next action and the graph loops back to it.
*"This is the agentic alternative to nesting search under analysis."* Three rules: peers not
pipeline stages; operators bundled into capabilities (rerank inside search, audit inside
analysis); and **context hygiene** — the heavy evidence lives in shared state, the supervisor sees
only a distilled view.

`fb8bdfa`, one day later, does four things at once and its subject line understates all of them:

1. **The default flips** to on, with a per-request `useSupervisor` override.
2. **`finalize` becomes `synthesize`.** `analyze` stops composing prose: *"It does NOT compose
   prose."* The audit moves with it.
3. **A `needs` FIFO queue** is added to state; the supervisor fulfils the oldest peer request
   before consulting the decider.
4. **`request_capability`** — a tool, *"so this makes the 'needs' signal model-driven — the agent
   decides, mid-reasoning, that it needs another peer."*

Everything after this is consequence work on that one graph.

### Stage S5.2 Bounding the loop (`af1ead0`)

`AGENT_SUPERVISOR_MAX_SEARCHES` (2), `AGENT_SUPERVISOR_MAX_PEER_RUNS` (3), `_search_exhausted`,
`_is_unproductive_repeat` — which guards `analyze`/`code` but **deliberately not `search`**,
because search accumulates into evidence so a follow-up can add documents.

Same commit makes the grounding audit non-cosmetic: *"a flagged verdict changes the text the user
actually sees, rather than being computed and discarded."*

### Stage S5.3 Deterministic short-circuits (`4624187`, `79cb450`, `e31272c`)

Three commits convert LLM tool-choice into code paths, all from one root cause: *"nothing steered
the SearchAgent to the wired `neo4j_explore_related_nodes` tool, so it fell back to
`semantic_search`"*. The symptom was a related-elements query *"returning a generic semantic
search of topically-similar papers presented as if they were curated relationships — which the
grounding audit correctly flagged HIGH."*

`e31272c` adds a subtlety worth keeping: recalling an element from conversation must be
**role-aware**, because *"a prior ANSWER embeds other elements' UUIDs in its citation URLs"*, so a
naive newest-first scan would recall a *cited* element instead of the user's subject —
reintroducing the bug *"in a form the grounding auditor can't catch."*

### Stage S5.4 The packages split (`665db95`)

The two orchestrators move into `agent_runtime/supervisor/` and `agent_runtime/legacy/`, behind a
strategy registry, *"so neither's code/prompts can leak into the other"*. The packages never
import each other. Agents-as-tools survives only as an `AGENT_SUPERVISOR=0` fallback.

### Stage S5.5 Prompt revisions in this stage

| commit | change | reason |
|---|---|---|
| `fb8bdfa` | `analyze` redefined from *"compose an answer"* to *"run a GIS/data analysis workflow"*; `done` becomes *"a grounded final answer is composed automatically"* | stop the decider treating analyze as the answer-writer now that `synthesize` exists |
| `af1ead0` | *"Each peer ITERATES INTERNALLY… do NOT pick it again to 'retry' or 'improve'"* | the observed loop the bounds also address |
| `665db95` | `SYNTHESIS_PROMPT` replaces the reused legacy prompt | the legacy one is *"a tool-calling AnalysisAgent persona whose rule 7 — 'call `code_agent_answer`' — is contradictory here"* |
| `b060d1a` | evidence rendering, not the prompt, is changed to show only `title:`/`url:` | rule 2 alone was insufficient: `_format_documents` *"still led each evidence item with `[<doc_id>] title`, which trained the synthesis LLM (esp. the small default model) to cite `[<uuid>]`" |
| `6e48d65` | the audit prompt: *"the execution record is FIRST-CLASS grounding"* | an answer presenting a real computed result was being flagged for lacking a document |
| `0dc93e8` | the audit gains a precision section: flag only contradictions and checkable specifics | *"A correct answer that adds non-contentious domain framing… was being flagged medium and surfacing a scary '⚠️ Grounding check' caveat"* |

### Stage S5.6 A second code-peer runtime (`4758ea2`)

`AGENT_CODE_PEER=opencode` swaps the whole LangChain code peer for a container-per-run CLI. The
differences are deliberate and recorded: the container **keeps network access** (the CLI must
reach its LLM endpoint), unlike the `execute_code` sandbox which is `--network none`. This is the
boundary that still makes `analyze` and `code` genuinely distinct peers — not their toolsets,
which overlap almost entirely.

---

## Stage 6 — Map-native delivery {#stage-6}

*2026-08. 137 commits — the busiest month. Only 10 of them came through PRs; ~126 landed directly
on `prototype`, so the PR titles are not a useful index.*

There is a hard 12-day gap (Aug 6 → Aug 18) with no recorded reason, and the work either side is
qualitatively different. It is the real seam in the month.

### Stage S6.1 The delivery contract (`30cae40`, `3eaaa2e`, `261772a`, `0456bf2`)

`30cae40` adds `map-ui-prototype/` — React + MapLibre + deck.gl, chat driving the map. But the
structural change is server-side:

- `3eaaa2e` adds `agent_runtime/map_layers.py` and a **`map_layer` SSE event**, registered
  status-tier *"so it streams even without agent_dev"*. Geometry previously *"only traveled as a
  truncated tool_result."*
- `261772a` adds `add_map_layer`, filling the gap that *"There was no tool at all that produced a
  styled MAP LAYER"* — the existing tools only rendered PNGs. The descriptor carries a **URL
  rather than inlining 50k points**.
- `0456bf2` renames five tools so names match products (`plot_vector → render_map_image`,
  `kb_point_heatmap → heatmap_image`, …): *"Four tools had map-sounding names but rendered a
  static PNG."*

**`build_map_layer` becomes the single boundary every layer crosses**, and the rest of the
project either exploits or repairs that invariant.

### Stage S6.2 Prompt philosophy inverted — mandates become capability statements

This is a deliberate, documented reversal, and `28cc904` flags it as *"the shape a future editor
is most likely to 'tidy' back into 'you MUST' without knowing it was tried."*

`818fe4b` is the clearest statement. `CODE_PEER_PROMPT` carried *"you MUST RUN your code… an
answer that only pastes code is a FAILURE"* with nothing checking it:

> *"That is the shape most likely to backfire: a model told non-execution is a failure will claim
> it ran when the sandbox dies — which is exactly what we watched happen when a run exited -11
> with empty stderr and the model reported 'dependency issues'."*

The mandate is replaced by a **structural check**: the peer node looks for an `execute_code`
record in its own tool calls and re-invokes **once** with the observation. The same shape then
recurs four more times (`7e3c356` map delivery, `8489d94` repeated failures, `a19df4b` layer QA).

*Revised 2026-10-04: `8489d94` also fired on a dead end that had already been passed.* The check
counted every `ok=false` a tool returned in the turn, including those before an `ok=true`. On
agent.i-guide.io, `regionalize` refused a layer split into three parts twice, and named the
selection that would work. The peer made the selection, and `regionalize` returned five regions.
The two refusals still made it a dead end. The peer was sent to redo the regions in
`execute_code`, which took two more runs, one of them failed, and left duplicate downloads, and
synthesis was told the tool had failed. `_repeatedly_failed_tools` now counts only the failures
since a tool's last success. A refusal that names the way out is the error message doing its job,
and the check could not tell that from a broken tool.

`839a855` and `f8a2803` apply the principle to the search and decide prompts: *"each duplicated a
deterministic mechanism in supervisor/graph.py… so the prose could not change behaviour when the
detector fired and was unreliable when it did not."* `f8a2803` adds `_available_actions(state)`
so the decider is shown only what it may pick, instead of prose forbidding things.

A related lesson, from `d15bce9`: the steer moved **out of the prompt into the tool result
payload** — *"beside the data rather than only in a system prompt far above it."*

### Stage S6.3 The grounding audit, rewritten from measurement (`11490d6`)

The most carefully measured prompt change in the project. The symptom: the same answer, clean and
with a fabricated journal, date, institution, benchmark score and price appended, got **the same
verdict** — and *"in both cases the flagged claims were the LEGITIMATE ones while not one
fabrication was noticed."*

Two structural causes:

1. **Verdict before proof.** `hallucination_detected` and `severity` were the *first keys* of the
   response schema, so *"the model committed to a verdict autoregressively and then backfilled
   rationalisations."*
2. **No obligation to look.** Every ledger row now demands a VERBATIM span, *"and a row without
   one cannot be 'supported'."*

New wording: *"You must work CLAIM BY CLAIM, and in this order. Do not write a verdict before the
ledger exists."* And: *"Every number and every proper name in the answer gets its OWN row"* —
against a measured failure where *"an invented figure and benchmark embedded in an
otherwise-supported sentence were summarised into one 'supported' row and passed clean 3 times
out of 3."*

The meta-lesson is in the commit: *"Prose rules did NOT work… Four formulations were then measured
against a fixed bar and independently re-verified; two passed the bar but broke under further
probing."* The in-code comment ends *"Keep changes to this prompt measured."*

### Stage S6.4 The web, behind an SSRF guard (`f16ae4b`, `e0741a6`, `aa7105b`)

`web_search` is metadata-only by construction, and deliberately excluded from the every-turn
sweep: *"every other method there is a cheap in-house call, the open web is a third-party network
hop."*

`web_fetch`'s guard is built on **"RESOLVE, THEN CLASSIFY THE ADDRESS — never the hostname
string"**, verified against `http://127.1/` and `http://2130706433/`. A private-range check was
judged insufficient *"because its own services are published on PUBLIC addresses."*

`aa7105b` then closed **12 bypasses from an adversarial review (16 claims, 12 confirmed, 4
refuted)**. The critical one *"needed a single character"*: a trailing DNS root dot
(`storage-dev.i-guide.io.`) missed exact-string deny-list membership and reached the real object
store. DNS rebinding is confirmed exploitable and **only partially closed** — the commit says so
rather than implying otherwise.

### Stage S6.5 The spatial toolkit, and an absence that produced a false answer

`7cb9f47` adds seven PySAL/GeoDa tools with a stated engine policy: *"One engine per job so the
model is never choosing between two ways to compute the same number."*

`2212f8a` adds `select_by_attribute`, and its reason is the sharpest argument in the history for
minding gaps rather than only bugs:

> *"the analyze peer had 21 spatial tools and no way to isolate one feature… So it buffered all
> 708 grid cells — 4,504 overlapping polygons covering the whole city — and reported 'a 2 km
> buffer around the busiest grid cell'. Attribute selection is the plainest GIS operation there
> is, and its absence produced a false answer."*

### Stage S6.6 Remote-sensing embeddings (`28832b5`, `b44a202`, `9b1001b`)

Seven tools **proxy** the rs-embed service rather than importing it, *"which keeps torch /
earthengine-api / geemap out of the agent environment and Earth Engine credentials in one place."*
Georeferencing is computed agent-side because the service's footprint *"is a square in EPSG:3857,
where a metre is 1/cos(latitude) too long."*

Two measurement-driven decisions worth carrying: zones carry **sum and pixel count, not a mean**,
because *"A mean of means is wrong across unequal zones"*; and scoring is **spatial-block CV with
the naive score reported beside it**, because *"a health outcome scored +0.15 under a random split
and -0.91 when whole blocks are held out."*

`9b1001b` establishes a hard rule: nothing on the zonal path may import scikit-learn — *"Its
KMeans does not warn beside torch, it SEGFAULTS: the pytest run died outright, mid-suite."*

### Stage S6.7 Model provider becomes a per-request choice

`81f6e9e` adds `GET /agent/models` and per-request model/provider/effort. `34d1fb5` replaces a
prefix heuristic with a **measured per-model table** after picking `gpt-5.6-luna` made every later
turn fail and, because the choice persisted to localStorage, *"the setting was unrecoverable from
the UI."* Key row: *"gpt-5.6-\* REFUSES tools unless reasoning_effort='none' is sent."*

Two commits **retract their own earlier claims** after re-measuring — `cd1adae` (*"I said twice
that CLAUDE_CODE_OAUTH_TOKEN 'cannot call the Messages API'… It is wrong"*) and `c0d5617`. And
`6198e7b` removes a liveness probe added an hour earlier, with the measurement that killed it:
*"Within the same minute on this credential, claude-haiku-4-5 answered with tool calls while
claude-sonnet-5 and claude-opus-5 both returned 429. The limits are PER MODEL."*

### Stage S6.8 The first move toward collapsing the peers (`299e35d`, `3b7e181`, `daf5862`)

`299e35d` records the design conclusion: *"The peers have never run in parallel — decide() returns
one action per step through conditional edges — so the usual justification does not apply."* What
the split does buy is *"a place to stand outside the loop"*: the in-loop LLM audit passed a wrong
model attribution that only the deterministic outside check caught.

`3b7e181` adds a context budget (*"BoundedInMemorySaver caps THREADS, not messages inside one…
One clay turn hit 199,605"*) and an opt-in unified peer, per-request *"because otherwise the two
architectures could only be compared by restarting the deployment between arms."*

`daf5862` is the immediate fallout, and the finding generalises: removing `search` from the menu
*"also removed the decider's cue that retrieval was the opening move"*, so a retrieval question
went straight to `done`. **Shaping the menu alone did nothing; a veto in `supervisor_node` was
required.**

### Stage S6.9 The fit's label is the polygons' column, whatever it is called

*2026-10-03, `claude/fit-zone-model-label-collision`. Revises the fitter added in S6.6,
Remote-sensing embeddings.*

`b44a202`'s fitter joined the zone vectors to the polygons by merging the **whole** vectors CSV onto
the polygon layer. Besides the features, that CSV carries `zone_id`, `pixels` and `area_km2`: the
key, and the support `embed_zones` writes beside each vector. pandas does not refuse a column name
both frames carry. It renames the two copies `<name>_x` and `<name>_y`, and the bare name stops
existing, so a label called `area_km2` or `pixels` raised `KeyError`. Seen live in a local-mode
demo: asked to predict census-tract area from GSE embeddings for Arlington County, VA (71 tracts),
the agent added `area_km2` to the tracts, `fit_zone_model` failed with `KeyError: 'area_km2'` in
0.04 s, and the model wrote its own ridge regression in `execute_code`. The blocked-CV score the
tool exists to report never reached the user.

The same collision had a quiet form. The zone-groups layer that `embed_zones` puts on the map
carries `zone_id`, `pixels` and `area_km2` too. Passed as the polygons with a numeric label of any
other name, the fit went through, but the prediction layer lost all three columns and
`support_pixels` came back null: measured on 30 zones, `observed`, `predicted` and `residual` were
the only properties left. With the groups layer's own `area_km2` or `pixels` as the label, it raised
`KeyError` as above. So did a polygon layer that already carried a copy of the vectors' `e000…`
columns, on the features themselves.

**Each side now brings only what it owns to the join.** The polygons contribute their geometry, the
key and the label, and the label travels under an internal name. The CSV contributes the features
and their support. The prediction layer's `zone_id` is rebuilt from the key, which is the value the
CSV row was matched on. Nothing else crosses the join, so no name can collide, the polygon layer's
own `zone_id` included. The alternative, merging with explicit suffixes and resolving them
afterwards, would have left every later reader of the merged frame to know which suffix held whose
column.

**Behaviour that changed on purpose:** the label is always the polygons' column, and the support
(`pixels` and `area_km2` on the prediction layer, and `support_pixels`) is always the CSV's. A CSV
without support columns, which `embed_zones` never writes, used to borrow the polygons' columns of
those names, and now gets none: a polygon column says nothing about how many pixels a vector
averaged. Apart from that, nothing moves where the two sides share no name. The old and new fitter
gave identical results and byte-identical prediction files on five such layers: support columns
present and absent, extra polygon columns, numeric GEOIDs, zones missing from the CSV, and
unlabelled zones. An independent audit's 28 further cases agreed, among them shuffled row orders,
mixed id types, a projected GeoPackage, a shapefile and multipolygons. That held on the development
machine (pandas 2.2.3) and in the linux/amd64 replica of the deployed versions (CPython 3.11.16,
pandas 3.0.5 with its string dtype on, geopandas 1.1.4, GDAL 3.12.4).

**Verified** by `rag_pipeline/tests/test_fit_zone_model_column_collisions.py`, which runs offline:

- a label named `area_km2` and one named `pixels`, each beside a twin column holding the same values
  under a name nothing else uses, which must give the same fit;
- a polygon layer cluttered with a stale copy of the vectors, a `zone_id` that is not the key, and
  its own `pixels` and `area_km2`, which must fit exactly as the clean layer does and map the key
  and the CSV's support;
- a CSV without support columns, which must leave the prediction map without support;
- `embed_zones` → `fit_zone_model` on the tool's own two outputs, with the service stubbed and the
  real file store, labelled by the groups layer's `area_km2` and by a column added to that layer.

On `prototype` all six fail: four on a `KeyError` (on `area_km2` twice, on `pixels`, and on the
`e000…` features), one on the borrowed support, and one on *"the prediction map lost ['area_km2',
'pixels', 'zone_id']"*. With the change all six pass, on both stacks. The full `rag_pipeline`
suite gives 2143 passed and 4 skipped on the Mac. In the replica, with `--network none`, it gives
9 failed, 2131 passed and 7 skipped with the change, against 15 failed and 2125 passed on
`prototype` with the new file added: the six new tests are the whole difference. The nine that
fail on both need packages the deployed image lacks, such as pyarrow and xarray.

**Found here, not fixed:**

- **A zone id with a leading zero does not join.** When every id is digits, `read_csv` infers the
  CSV's `zone_id` as an integer, so `06037100000` comes back as `6037100000`, while polygons whose
  GEOID is text, as TIGER's are, keep the zero. Every such zone drops out of the fit without a
  word. A layer of California tracts, or of any state from 01 Alabama to 09 Connecticut, finds
  *"only 0 zones have both a vector and a label"*. A layer of 15 California and 15 Illinois tracts
  fits the 15 Illinois ones and reports success. Both were measured through the two tools.
  Fixed by reading the column as text: S6.10, *The vectors' zone_id is read as text*.
- **The groups layer keyed by row number pairs zones with the wrong vectors.** Without
  `zone_id_field`, both tools key zones by row number. The groups layer holds only the zones that
  got pixels, so every zone after a missing one is paired with another zone's vector. With 30
  zones, the gap at row 3 and a label the vectors determine exactly, 25 of the 28 zones fitted were
  mispaired and the fit reported no skill (blocked r2 below zero on both stacks). Keyed by
  `zone_id_field="zone_id"`, the same data joins all 29 correctly and scores 1.0. The fitted
  numbers of such a join are the same before and after this change, but its prediction map now
  carries the CSV row's `zone_id`, `pixels` and `area_km2`, so it looks complete where it used to
  lack all three. Which key to use when none is named was a policy decision, so it was left to
  the user, who chose on 2026-10-04 to refuse such a join: S6.11, *Row numbers key only the layer
  the vectors were numbered by*.

Nothing was deployed.

### Stage S6.10 The vectors' zone_id is read as text

*2026-10-04, `claude/zone-id-leading-zero`, stacked on `claude/fit-zone-model-label-collision`.
Fixes the first defect S6.9 found and left.*

`embed_zones` writes each zone's id into the vectors CSV as the polygons hold it, and a TIGER GEOID
is text, so California's tract `06037100000` keeps its leading zero in the file. The fitter read
that file with a bare `pd.read_csv`. When every id in a file is digits, pandas types `zone_id` as
int64, and the `astype(str)` that follows turned `06037100000` into `6037100000`, which no GEOID in
the polygons equals. Measured through `embed_zones` (service stubbed) → `fit_zone_model` on pandas
2.2.3 and 3.0.5: 30 California tracts gave *"only 0 zones have both a vector and a label"*, and 15
California with 15 Illinois tracts fitted the 15 Illinois ones, reported ok, and left every
California tract off the prediction map. Any state from 01 Alabama to 09 Connecticut fails the same
way, and so does any zero-padded code when every id in the file is digits, such as TRACTCE
(`010110`) or a HUC of regions 01–09. So did the zone-groups layer of the California tracts, passed
as the polygons with `zone_id_field="zone_id"`.

**`fit()` now reads `zone_id` with `dtype=str`**, so pandas no longer decides what an id is:
`06037100000` comes back as `embed_zones` wrote it, as does every id except those listed at the end.
Nothing else about the read changed: the features and the support are still typed by inference. The
same change ends the other rewrites inference made to a column of ids that all look like one kind of
number: tract NAMEs (`101.10` came back `101.1`), `TRUE` (came back `True`), space-padded numbers
(`" 42"` came back `42`) and exponents (`1e5` came back `100000.0`). Each was measured at the read
on both stacks, and tract NAMEs also through the two tools.

Two other failures of the same read went with it, on both stacks:

- one empty or `NA` id in a layer of digits made pandas type the whole column float64, so every
  other id came back with `.0` on the end (`17031100001.0`) and nothing joined. Now the other 29 of
  30 zones fit;
- a layer holding both `01` and `1`, distinct zones, read both as `1`. With `1`–`15` and
  `01`–`015`, the fit said ok with 30 zones, but its map held 15 ids twice, one copy of each
  carrying another zone's vector, and no zone keyed `01`–`015` (blocked r2 −0.10). Now all 30 zones
  fit, each with its own vector (0.88).

**Nothing else reads this CSV by key.** `read_vector` tries GDAL first, and GDAL's CSV reader types
every field as text, as Stage 15 found. `inspect_file_for_analysis` previews it with `csv.reader`.
The one other `read_csv` that can open it, `_read_plain_table` behind `time_series` and
`detect_time_column`, does type by inference, but it serves time tools, and nothing in this file is
a time. Code the model writes in `execute_code` can of course still read it with pandas.

**Where inference rewrote no id, nothing moved.** The old and new `fit()` gave identical replies and
byte-identical prediction files on seven layers: Illinois GEOIDs, row numbers, a CSV without
support columns, ids with letters in them, Illinois polygons whose GEOID is stored as a number, a
CSV with no `zone_id` column (the same `KeyError`), and two-letter codes that include `NA` (see
below). Both stacks.

**Pairings that worked by accident now fail.** Vectors embedded from ids held as text, then fitted
against a *different* polygon layer that stores the same ids as numbers, met only because inference
rewrote the CSV's ids the way that layer's type had already rewritten its own. For GEOIDs of a
state from 01 to 09, stored as a number (`6037100000`, the zero already gone), 30 California
tracts went from 30 fitted to *"only 0 zones…"*, and 15 California with 15 Illinois tracts from 30
to 15, with no warning. TRACTCE stored as an integer and tract NAMEs stored as floats (`8300.1`)
went from 30 to *"only 0 zones…"*. All on both stacks. Matching ids by their value rather than their
text would make `01` and `1` one zone, the mispairing above, so that is a policy decision, recorded
here rather than made.

**Decided on 2026-10-07: report the unmatched side, and do not match by value.** The fit's reply now
carries a `join` report: how many vectors and polygons there were, how many matched, how many
vectors found no polygon and how many polygons had no vector. It also gives up to three example
ids from each unmatched side. A vector without a polygon adds a `warning` that names an id from
each side (`'06037100000'` against `'6037100000'`) and the two ways to fix it. The report and the
warning come back with *"only 0 zones…"* too, so the failure says why. A vector meets no polygon
only when the two sides key the zones differently, so that is the case that warns. A polygon
without a vector is ordinary, because a subset was embedded or a zone had no pixels, so it is only
counted. The mixed California and Illinois pairing still fits its 15 Illinois tracts, and now
says that 15 of 30 vectors found no polygon. `_join_report` in `rs_embed_zonal_worker.py`; four
tests in the same file cover the warning, a failed join, a clean join and a subset. S6.12, *The
join report's examples line up, and a join that meets nothing points at the key*, orders and
bounds the examples and changes the hint of a fit that met too few zones.

**Verified** by `rag_pipeline/tests/test_fit_zone_model_leading_zero_ids.py`, offline, through
`embed_zones` (service stubbed) → `fit_zone_model` with the real file store:

- 30 California tracts, 15 California with 15 Illinois tracts, and 30 tract NAMEs such as
  `8300.10`: every zone must fit, under its own id, carrying its own vector's pixel count (no two
  zones share one) and its own polygon's label. Re-keying each CSV row with the next row's id, a
  mispairing, fails all three at the pixel count;
- 30 Illinois tracts must give the same reply and a byte-identical prediction file under the old
  read and the new one. The old read is emulated by calling `read_csv` with the path alone, as the
  old code did, and the emulation must still give *"only 0 zones…"* on the California tracts, so
  the comparison cannot pass by comparing the new read with itself. Because the emulation drops
  whatever the new call adds, the same fix written with `converters=` passes all four too.

On S6.9's head the three in the first item fail (*"only 0 zones…"* twice, 15 of 30 once) and the
comparison passes; with the change all four pass, on both stacks. The full `rag_pipeline` suite
gives 2147 passed and 4 skipped on the Mac. In the replica, with `--network none`, it gives 9
failed, 2135 passed and 7 skipped with the change, against 12 failed and 2132 passed on S6.9's head
with the new file added: the three tests above are the whole difference. The nine that fail on both
need packages the deployed image lacks, as in S6.9. An independent read-only audit re-derived these
numbers and the ones above on both stacks before the first commit; its corrections are in.

**Found here, not fixed:**

- **An id pandas reads as missing still drops out.** `dtype=str` does not stop pandas' NA parsing,
  so an id of `NA` (North America's continent code, Namibia's ISO code), `None`, `null`, `nan`,
  `N/A` or nothing at all comes back missing, on both stacks. In a layer of two-letter codes, the
  zone keyed `NA` left the fit without a word: 29 of 30 fitted and the reply said ok, before this
  change and after it. The one exception is an id that is literally `nan` on pandas 2.2.3, where
  the `astype(str)` after the read turns the missing value back into the text `nan`, so that zone
  joins (30 of 30); on 3.0.5 it drops too. Keeping such ids takes `keep_default_na=False` with the
  default list restored for every other column.
- **An id containing a comma, or starting with a double quote, breaks the CSV.** `embed_zones`
  joins each row with `,` and quotes nothing. `Census Tract 1001, Cook County, Illinois` becomes
  three fields: 30 such tracts gave *"only 0 zones…"*, which names the wrong cause, and a layer
  where every other name had a comma gave that when the first row had one and a `ParserError` when
  it did not. An id written as `"Main 0" district` is read back as `Main 0 district`, and 30 of
  them gave *"only 0 zones…"*. Same before and after, on both stacks.

Nothing was deployed.

### Stage S6.11 Row numbers key only the layer the vectors were numbered by

*Written 2026-10-04 on `claude/zone-groups-row-number-join`, stacked on S6.9; landed 2026-10-07 on
`claude/fit-zone-leftovers`, after S6.10. Fixes the second defect S6.9, The fit's label is the
polygons' column, whatever it is called, found and left open.*

Without `zone_id_field`, `embed_zones` and `fit_zone_model` both key zones by row number. The
rs-embed service returns zone `"i"` for the polygon sent in row *i*, and the fitter pairs polygon
*i* with the vector keyed `"i"`. That is right for the layer `embed_zones` read. The zone-groups
layer it puts on the map keeps only the zones that received pixels, so after a zone with none, the
layer's row numbers and its zones part ways. Passed to the fitter without `zone_id_field`, it paired
every zone after the gap with another zone's vector. This was measured offline through the two
tools, with only the service call stubbed: 30 zones, no pixels at row 3, and a label the vectors
determine exactly. 25 of the 28 zones fitted were mispaired, and the fit reported no skill, with
blocked r2 at -0.35 on the development machine and -0.69 in the replica of the deployed versions.
The two differ because, from byte-identical polygons and the same PROJ and GEOS, the two stacks
compute centroids a few units in the last place apart, and on a grid of equal squares that is enough
to split them into different spatial blocks. With `zone_id_field="zone_id"` the same data joined all
29 zones and scored 1.0 on both. Since S6.9 the prediction map of such a join carries each matched
vector's own `zone_id`, `pixels` and `area_km2`, so nothing on it looked wrong: the shape of row 5
said zone 4 and showed zone 4's pixel count.

The same mechanism had a second form, measured while reproducing the first. Districts numbered 1 to
30, embedded with `zone_id_field="district"` and fitted without it, met 28 vectors by row number,
and each was the vector of the district before (blocked r2 -0.41 on both stacks). Embedded by GEOID,
the groups layer failed loudly instead, but the message, *"only 0 zones have both a vector and a
label"*, did not say why. Naming `GEOID` failed too, because the groups layer calls that column
`zone_id`.

**S6.10's join report saw both and named the wrong cause.** Re-measured on `prototype` after S6.10:
the gap layer still fitted ok with 28 zones, 25 of them mispaired, at r2 -0.35 on the Mac and -0.69
in the replica, and the districts 28 of 28 at r2 -0.41 on both. The `join` report counted one vector without a polygon, the last
zone, which now ran past the end of the layer, and the `warning` blamed a key written two ways,
such as a dropped leading zero. Neither said that most of the zones that *did* meet had met the
wrong vector, because a row-number join meets by the number alone.

**Which key to use when none is named was the user's decision.** Four answers were put to them: join
on the layer's own `zone_id` when its values account for the vectors; refuse, with a hint to pass
it; tell the model only, in the tool's description; or have `embed_zones` write every polygon into
the groups layer, so that its row numbers are the keys, which would draw every zone without pixels
in the map's grey for an unknown class. They chose to refuse, and to refuse wherever the sign
appears, not only where a `zone_id` column explains it.

**The sign is a vector naming a zone the polygons have no row for.** The layer the vectors were
numbered by never shows it, because every id came from one of its rows. So that layer still joins by
row number, even beside a `zone_id` column of its own that means something else, which was the
constraint on any fix. The groups layer after a gap always shows it, because it is shorter by the
gaps. The 1-based districts show it at district 30, and a GEOID shows it at once. `fit()` checks for
it before the join (`_row_number_join_refusal` in `rs_embed_zonal_worker.py`), so a refused fit
carries no `join` report. The refusal's hint names the column that holds every vector's id and could
key every polygon, with no blank and no repeat: `zone_id` on the groups layer, the district or
`GEOID` column on the others, and every such column when there are several. It says the vectors need
no re-embedding, because a new sweep costs tiles. Without such a column, the hint says where keys
come from. Refusing, rather than joining on whichever column fits, keeps the join the one that was
asked for, as `run()` already does for a `zone_id_field` it cannot find. The retry is one call.

**Behaviour that changed on purpose:** an exact prefix of the embedded layer, such as its first 20
rows, is refused, though those rows would pair correctly. They line up by the accident of order,
which a filtered or re-sorted copy does not keep, and the check does not try to tell the two apart.
The user accepted that cost. A groups layer with no gap before its last zone still joins by row
number, because its rows are then the keys. `fit_zone_model`'s description now says when
`zone_id_field` may be omitted, and to pass `zone_id_field='zone_id'` for the groups layer, so a
model that follows it does not meet the refusal.

**Verified** by `rag_pipeline/tests/test_fit_zone_model_row_number_join.py`, which runs offline
through both tools, with the service stubbed and the real file store:

- the groups layer after a gap is refused, and the column its hint names joins all 29 zones, each to
  its own vector, at r2 1.0;
- the embedded layer still joins by row number with no `zone_id`, with a text one, and with one that
  shuffles the row numbers, which names every vector too, for other polygons;
- a groups layer with no gap, or with the gap at its last zone, joins by row number;
- districts 1 to 30 embedded by a column not called `zone_id` are refused, and the hint names that
  column;
- an embed keyed by GEOID is refused, with `zone_id` named on its groups layer and `GEOID` on the
  tracts;
- a column with a blank or a repeat is never offered, and two columns that hold the ids are both
  offered;
- the first 20 rows of the embedded layer are refused, with the general hint.

On `prototype` (after S6.10) 6 of the 11 fail, and the 5 that pass are the cases that must not
change. With the change all 11 pass. The full `rag_pipeline` suite gives 2276 passed and 4 skipped
on the Mac, against 6 failed and 2270 passed on `prototype` with the new file added: the six are the
whole difference. In the replica, the same 6 fail on `prototype` and all 11 pass with the change;
its full-suite numbers, taken with S6.12, are in S6.12. Nothing was deployed.

### Stage S6.12 The join report's examples line up, and a join that meets nothing points at the key

*2026-10-07, `claude/fit-zone-leftovers`, after S6.11. Revises the `join` report S6.10, The
vectors' zone_id is read as text, shipped. Ported from a fuller report (`unmatched_zones`) written
on 2026-10-04 beside S6.10 and never committed; only what the merged report lacked was taken, and
the reply's `join` and `warning` keys are unchanged.*

The merged report's counts were right; its examples were not always readable, and the hint of a
failed fit sent the model the wrong way. Each was measured offline through `embed_zones` (service
stubbed) → `fit_zone_model`, identically on the Mac (pandas 2.2.3) and in the replica (3.0.5):

- **The examples were the first few in file order, so the two sides did not line up.** 15
  California and 15 Illinois tracts, embedded from text GEOIDs and fitted against a copy that
  stores GEOID as a number and lists the tracts in reverse, showed the vectors' `06037100000`,
  `…001`, `…002` beside the polygons' `6037100014`, `…013`, `…012`: the leading zero was visible,
  but on unrelated zones. The same with TRACTCE gave `000100`, `000200`, `000300` beside `1500`,
  `1400`, `1300`. Both sides are now ordered by value where an id reads as a number, else as text,
  so they show `6037100000`… and `100`, `200`, `300`: the same zones, written two ways. Sorting as
  text would not do: `100` would face `1000` and `1100`, and the TRACTCE test fails that way.
- **An id pandas read as missing showed as the text `nan`.** A zone keyed `NA` (Namibia's code)
  comes back from the CSV missing, as S6.10 found, and the report named it `'nan'`, as if a zone
  were called that. It is now `null`, and the warning says *"an id read as missing"*. The counts
  still follow the merge: on pandas 2.2.3 the `astype(str)` makes a missing id the text `nan`,
  which would meet a polygon keyed `nan`, and is counted that way.
- **Ids were not bounded.** 110-character tract descriptions, fitted against a copy in capitals,
  put six 110-character examples into the reply and two into the warning (599 characters). Each
  is now cut to 80 (warning 539).
- **A fit that met nothing was told to embed more zones.** 30 California tracts fitted against
  numeric GEOIDs gave *"only 0 zones…"* with *"Embed more zones before fitting"*, which buys tiles
  for vectors that already exist. When leftovers on both sides could have made up the shortfall
  (fewer than 12 met, and 12 or more would have met had the smaller side's leftovers paired), the
  hint now says *"Only 0 zones met: 30 of the 30 vectors and 30 of the 30 polygons found no
  partner with the same zone id. Check zone_id_field…"*. With leftovers on one side only (10 of 30
  tracts embedded), or too few to matter (10 met, one zone keyed two ways), the old hint stands.

**Not ported from the fuller report:** a second report key (`unmatched_zones`) beside `join`, five
examples a side instead of three, polygon examples when only polygons went without vectors (S6.10
counts those and nothing more, on purpose), and a note telling the answer to say how many zones
were left out, which is the warning's job.

**Verified** by `rag_pipeline/tests/test_fit_zone_model_unmatched_zones.py`, offline, with every
reply parsed as strict JSON: the reversed GEOID and TRACTCE layers, the `NA` zone, the long ids,
the join that met nothing, and two guards for the cases where the old hint must stand. On S6.11's
commit the first five fail and the two guards pass, on both stacks; with the change all seven
pass. S6.10's four join tests pass unchanged. The full `rag_pipeline` suite gives 2283 passed
and 4 skipped on the Mac. In the replica, with `--network none`, `prototype` with both new test
files gives 20 failed, 2260 passed and 7 skipped, and S6.11 with S6.12 gives 9 failed, 2271 passed
and 7 skipped: the eleven tests S6.11 and S6.12 add that fail on `prototype` are the whole
difference, and the nine that fail either way need packages the image lacks, such as xarray and
pyarrow. Nothing was deployed.

### Stage S6.13 A label with nothing to predict is refused, not fitted

*2026-10-08, `claude/fit-constant-label`. Found by the independent audit of a draft of S6.12, and
kept out of that change because it predates the join report.*

A label that holds one value in every zone leaves nothing to predict, and `fit()` fitted it
anyway. With 5.0 in each of 30 zones it reported ok, with rmse 0 and a map of zero residuals, and
its `r2` came back NaN, the stand-in `_r2` gives for 0/0. `json.dumps` writes that as a bare `NaN`,
which is not JSON, and none of the tool's verdicts fired, because NaN compares false. 0.1 in every
zone did worse. The mean of thirty 0.1s rounds, so the spread came out a few 1e-17 rather than 0,
and the scores became ratios of rounding noise: blocked r2 0.55 and 33% skill over the baseline,
with the random split at 0.75, so the verdict line explained the "skill" as spatial adjacency. A
third in every zone claimed r2 0.85 and 61% skill, and 2e-5 in every zone r2 0.96 and 81% skill,
with no verdict at all. Two more ways to the same bare `NaN` turned up in the audit: a label of
`"Infinity"` in one zone, which `pd.to_numeric` reads as inf and `dropna` keeps, turned every score
into NaN; and a label that does vary, but on the scale of 1e-200 or 1e308, cannot be squared in
double precision. All of it measured the same on pandas 2.2.3 and 3.0.5.

**`fit()` now compares the label's values, not their spread, and refuses when there is only one.**
The error gives the value to six significant digits and says how many zones hold it, and the
reply lists the polygons' numeric columns that do vary, as the missing-label error lists the
numeric columns there are. The label, the key column and any column that is constant across the
layer (its state, its year, the likely mistake) stay off that list. Only the zones that met a
vector and carry a label are compared, since those are what would be fitted: 25 embedded zones
labelled 5.0 are refused, whatever the five without a vector hold. Comparing values, rather than
testing the spread against a tolerance, keeps fitting a label of which one zone is a
ten-millionth away from the rest, as before.

**An infinite label counts as no label,** like text that does not parse as a number: that zone
drops out, and the others are fitted. **A fit whose scores still come out not finite is refused**,
naming the label's range and asking for it to be rescaled, so the reply never carries NaN.

**Where the label varies and is finite, nothing moved.** The old and new `fit()` gave identical
replies and byte-identical prediction files on twenty layers covering what S6.10 measured: full
and partial joins, keys held as text and as numbers, ids pandas reads as missing, and failures
before and after the join. Both stacks.

**Verified** by `rag_pipeline/tests/test_fit_zone_model_constant_label.py`, offline, through
`embed_zones` (service stubbed) → `fit_zone_model`, with every `fit_zone_model` reply parsed as
strict JSON:

- 5.0, 0.1 and a third in all 30 zones: refused, the value named, no score reported, and `canopy`
  offered while the numeric key and the constant `state` are not;
- 5.0 in the 25 zones embedded and other values in the five that were not: refused, counting 25;
- 1.0 in 29 zones and 1.0000001 in one: fitted;
- `"Infinity"` in one zone of 30: the other 29 fitted;
- a label from 1e-200 to 3e-199, and one from 1e306 to 3e307: refused, asking for a rescale.

On `prototype` the first seven fail, five because the reply carries NaN and two because the fit
says ok, and the eighth passes. With the change all eight pass, on both stacks.

One existing test changed. `test_both_cross_validation_scores_use_the_same_fold_count` simulated
three spatial blocks by dropping two of five folds. That left their zones with no out-of-fold
prediction, and its fit with an rmse of NaN. It passed because it never read the score, and the
new guard refuses that fit. It now collapses the groups to three, which is how fewer blocks arise
in `fit()`. It passes on `prototype` and with the change, and it still fails a fitter whose naive
split ignores the blocks that ran.

The full `rag_pipeline` suite gives 1 failed, 3744 passed and 18 skipped on the Mac, against 8
failed and 3737 passed on `prototype` with both test files. The one that fails either way finds
networkx 3.4.2 where `constraints.txt` pins 3.6.1, which describes the development machine. In
the replica, with `--network none`, it gives 10 failed, 3728 passed and 25 skipped with the
change, against 17 failed and 3721 passed. On both stacks the seven tests above are the whole
difference, and the ten that fail either way in the replica need packages the image lacks, such
as pypdf and pyarrow. Nothing was deployed.

---

## Stage 7 — The action ledger {#stage-7}

*2026-09-01 → `9e35950` (2026-09-10). 106 commits.*

The stage's centre is one idea: **record what tools DID, not that they ran.** Eight commits build
it, and everything else in the stage either feeds it or reads it.

The justification is stated in `9e1201e` and proved by `7f0888f`, whose self-assessment is the
most useful sentence in the history:

> *"I diagnosed these two lines twice from the trace alone and was wrong both times… Two Earth
> Engine sweeps and two wrong commits, because the trace shows that a tool was called and never
> what it returned."*

### Stage S7.1 Building it

| commit | change | reason |
|---|---|---|
| `3d9587f` | the ledger gets its own delivery channel instead of riding as `chat_history` item 0 | measured present *"at 2-7 history items and ABSENT at 8+"*, while the auditor got it regardless — so the answerer was *"told to answer from a line the auditor could not see, then flagged for hallucinating it."* The browser check that passed when it shipped *"had two history items. It was inside the only window where the wiring worked."* |
| `86f2922` | failure becomes row-level; facts curated | rows were bucketed by tool name and zipped positionally, so a fail-then-succeed pair put the good run's `file_id` **on the FAILED row**, *"where `_map_delivered_earlier` read them as a delivered layer."* `execute_code` had produced zero rows |
| `1deeec1` | retrieval joins the ledger | *"every retrieval method left NO trace and the ledger could not answer 'what did we search for?' — the most common follow-up, and the one whose absence sends the agent searching again for something already in hand"* |
| `9e1201e` | `_visible_state_lines` — what is still on screen | the map is persistent, so *"no map was produced"* was a false statement the answerer had no way to check |
| `02473bf` | the budget is measured in the unit each consumer pays | `_budgeted` sized rows by `json.dumps` while the rendered form expands 3.7x: *"19 rows passed a JSON budget of 6,000 and rendered 14,764 chars"* |
| `4fcd474` | the whole note is bounded | the visible-state section was appended *outside* the budget: *"88,250 characters against a 6,000 ceiling — a context overflow caused by the mechanism whose own comment says it exists BECAUSE a turn overflowed the context window"* |
| `e8f57de` | output `file_id` is rendered, gated on `outputs` **not** on `file_id` | `read_text_file` returns the id of a file the user uploaded and creates nothing; *"the grounding auditor reads these same lines as evidence, so it would have confirmed the fabrication"* |

Three of those eight exist because the mechanism that prevents context overflow was itself
overflowing context.

### Stage S7.2 One authority for "is it on the map?" (`8f9f24a`)

Four signals answered that question, combined with `or`, *"so the weakest won"*: a tool name in
`tool_calls` (never checking success), a bare nested `"on_map": true`, a recursive name match, and
a regex over the JSON blob. A **failed** `admin_boundary` tripped two of them; the supervisor then
*"suppressed its own corrective retry, wrote the conclusion into `result["on_map"]`, and RE-READ
that conclusion as evidence a layer existed."*

`map_layers.delivers_map_layer` becomes the single authority. Found in passing: `vector_spatial_join`
set `on_map` with no descriptor, *"so nothing has ever reached the map from it."*

### Stage S7.3 Per-turn scoping (`2be2b83`)

Peer threads outlived the turn, so four verifiers asking *"what happened THIS turn?"* got the
whole conversation: *"last turn's `execute_code` made this turn's bare code fence report
executed=True"*; *"turn 1's documents came back as turn 2's evidence."* `PeerSession` scopes per
**invocation**, not per turn, because `default_analyze_fn` invokes the same thread three times and
concatenated slices made *"two failures of one tool render as four."*

### Stage S7.4 The audit becomes a gate (`05fa222`, `e9801dd`, `76df5b9`, `29f24c2`)

`05fa222` routes one corrective pass back through the **needs FIFO** rather than a plain edge —
*"the decider is precisely what already said 'done' on this state."* Reproduced with *"Which
counties border Champaign County?"*: the peer downloaded a Census gazetteer, *"computing no
adjacency, and from a gazetteer it could not, since those carry centroids and not geometry"*, then
answered from memory. Corroboration that it was recall: *"Vermilion was placed 'to the east' in
one run and 'to the northeast' in another."*

Three false-positive classes were closed first:

- `e9801dd` — a verified-correct turn shipped a caveat because the auditor flagged *"You can pan,
  zoom, and click the hospital markers"*. Structurally unprovable: an affordance is a property of
  the **client** that no tool result can report. Fixed by injecting a `_MAP_CLIENT_AFFORDANCES`
  line into the auditor's environment **only when a layer really was delivered** — plus
  word-boundary matching, because *"'pan' is inside 'expand'/'Japan'/'company' and 'click' is
  inside the '[popularity: 42 clicks]' real evidence carries."*
- `76df5b9` — the auditor was starved: *"87,648 chars of record, 2,218 reaching the auditor, and
  exactly ONE of the 26 county names surviving"*, because the cut was a blind prefix over a dump
  that is *"94.2% coordinate arrays"*. Elision is **size-gated, not key-based**, because *"a bbox
  is 4 numbers"* and answers quote those.
- `29f24c2` — truncation markers now say a cut was a cut (*"truncated is not absent"*), and the
  turn **under audit** stops being the worst-described section: earlier turns arrived as rendered
  ledger lines while the current turn arrived as raw JSON, so *"a tool's ARGUMENTS were quotable
  for every turn except the one being judged."*

### Stage S7.5 Capability introspection becomes discovery (`6ba1bd3` … `cd083ad`)

`9e33911` found the capability answer received the inventory and **no query**, and truncated it:
*"`json.dumps(inventory, indent=1)[:12000]` against a 27,397-char blob dropped 56% of the surface…
and sliced mid-object so the model received malformed JSON. Measured: 0 of the 6 embedding tools
reached the prompt."*

`fb9baf5` replaces 20 hand-written try/excepts with convention-based discovery: *"Discovery finds
17 factories against 12 hand-listed, and 70 tools against 66"* — and notes the hand list *"was
wrong again within the same session that fixed it."* `cd083ad` then finds 12 more hidden by a
keyword-name mismatch swallowed by a bare `except`.

**A conclusion recorded here and worth keeping** (`cd083ad`): discovery is *not* this system's
failure mode. *"Of 15 documented selection failures 7 were 'the tool was ABSENT', which no lookup
can fix, and of the 8 'present and not chosen' none was ever fixed by a lookup mechanism; every
remedy that worked was a deterministic bypass, an out-of-loop retry, a rewritten description, or
the ledger."* A planned capability map in every peer prompt was therefore deliberately **not**
shipped.

### Stage S7.6 Context budget from measurement, not assumption

`c15c3da` replaces a flat 48,000 ceiling *"wrong in BOTH directions"* with a per-request
derivation, fixing accounting bugs including that `request.messages` excludes the system message
and `tools` is a sibling field — *"the old count omitted the larger half of the analyze peer's
request."*

`4a36a0e`: `gpt-5.6-luna` matched no prefix and inherited the 65,536 floor, so *"every call
capped messages at ceiling=50,825 against a real limit of 922,000 — the budget was discarding
~94% of the usable window."*

`ee77a2c` probes all 26 models with a deliberately oversized request: `gpt-4.1` assumed 128,000,
**actual 1,047,576**. The gpt-5 family splits into 922,000 and 272,000 tiers that *"do NOT follow
version order"*, making prefix **order** load-bearing.

### Stage S7.7 Layer identity becomes a content digest

Seven commits over two days. `349a6f7` → labels carry a region tag; `895fb4a` → `slug[:40]` was
the id, and *"a one-character margin decided which region kept its layer"*; `3c73f3b` → the id
becomes a digest of everything that decides **content** and nothing else, with the caller's `name`
deliberately excluded (*"Renaming a layer now leaves it the same layer"*).

Two adversarial reviews found **twelve** and **fifteen** confirmed defects respectively, including
one the change itself introduced. `895fb4a` also records that the author's own earlier commit
caused the bug it fixes.

### Stage S7.8 Terrain, and two misregistrations found by arithmetic

`c169723` adds `dem_for_region`, deliberately **not** through the rs-embed service: *"That service
holds the Earth Engine credential — a personal Google account that has expired twice — and
elevation does not need it."* Two container-only facts were measured on the deployed image, not a
laptop: `PROJ_LIB` points at a v5 `proj.db` while rasterio needs ≥6, so `CRS.from_epsg(4326)`
*"FAILS in production today — this would have shipped broken while passing locally"*; and
`cm.get_cmap` was removed in matplotlib 3.11.

`3ac9b76` / `0e07fa7` fix the DEM in both directions. 3DEP pads the shorter axis, so *"a
0.0275-degree-tall request came back 0.0360 degrees tall — 466 m added at each edge"*, and draping
over the requested box squeezed it 23.5% — *"8 px at zoom 11, 510 px at zoom 17."* Found by
arithmetic, not by looking, and the tests **could not** have caught it: *"the fixture returned a
raster whose bounds equalled the request, which is the one thing the real server never does."*

### Stage S7.9 File-store session scoping (`9b83546`, `0fa5d25`, `db843f8`)

*"The file record had seven fields and none of them said who wrote it, so the store was one flat
space shared by every session."* A session id is stamped at creation and bound at the request edge
as a ContextVar — *"the same shape the streaming trace state uses… When JWT arrives it changes
where that id comes from, not what is done with it."* That sentence is the plan stage 9 executes.

`0fa5d25` is the follow-up worth remembering: **ContextVars do not cross threads**, and the agent
runs on a worker. *"Every unit test passed and the live path still wrote session=None, because the
tests all ran on one thread."*

`db843f8`: registering `list_conversation_files` was not enough — the file toolset attaches only
on an upload turn, so *"the analyse peer had no file tool, wrote `os.listdir('.')` in
`execute_code`, listed the sandbox working directory, and reported its own scratch script as one
of the artifacts."*

### Stage S7.10 Prompt revisions in this stage

| commit | change | reason |
|---|---|---|
| `3d9587f` | `SYNTHESIS_PROMPT` rule 8: earlier-turn tool records are *"first-class grounding"*; *"A line marked FAILED means the tool did not work"* | worded **conditionally on purpose** — `default_compose_fn` reuses the prompt without that section |
| `9e33911` | the capability prompt gains the question: *"A user has asked what you can do. Answer THEIR question"* | it had been composing an identical grouped catalogue for every capability question |
| `05fa222` | `_REGROUND_DIRECTIVE`: *"downloading or inspecting a file is not the same as computing the answer"* | names the observed gazetteer trap |
| `5f828f4` → `4fcefd7` | two successive rewrites removing instructions the sandbox cannot satisfy — *"REUSE it verbatim — including real data-loading URLs/APIs"* under `--network none`, then its replacement naming `web_fetch`, which *"returns a page's on-topic passages, not the bytes of a dataset"* | a prompt that names an unavailable route teaches a failing habit |
| `ae813f6` | *"UNSURE OF AN API? Look it up before you write against it… a lookup is something you do BEFORE execute_code"* | *"a bound tool the prompt never mentions does not get used"* |
| `d1b171a` | `"Routed to {route}"` becomes a name table; the orchestrator label is renamed on the supervisor arm only | `fast`/`orchestrate` *"are node names in THIS graph"*, not facts about the request; legacy keeps the old label *"because there it is accurate"* |

---

## Stage 8 — What the decider reads {#stage-8}

*Branch `claude/evidence-summary`, 7 commits off `9e35950`. Unmerged.*

Three things the supervisor chose from turned out to be wrong the same way: each was **cheap and
available** rather than **what the decision needed**.

| | before | after |
|---|---|---|
| what the evidence is | counts, titles, `topical_coverage`, `top_score` — all lexical | plus `evidence_summary`, written by the model that read the documents |
| what peers can do | a hand-written paragraph, derived from nothing | generated from `capability_registry`, held against the peer builders by test |
| what this turn did | booleans and counts; the ledger of *previous* turns only | the same `this_turn` lines the answerer and auditor already read |

### Stage S8.1 Evidence gains a description (`1044afb`)

Lexical signals cannot separate PySAL accessibility notebooks from DEM sources when both mention
"elevation". Measured on a self-hosted model: two full search rounds where the second added
nothing, because *"is this enough?"* was being answered from counts.

Two rules keep it from making things worse: it **describes and names gaps, it does not rule on
sufficiency** — that judgement belongs to the decider, and a summary announcing "this is enough"
would collapse two independent checks into one — and it sits **beside** the lexical signals rather
than replacing them, so a wrong summary can be disagreed with.

### Stage S8.2 The capability paragraph becomes generated (`99d71ad`)

The supervisor's description of its peers had drifted behind them **three times**: terrain,
administrative boundaries and geocoding were all bound to a peer while the prompt never mentioned
them. The cost was not cosmetic — asked for a DEM, the supervisor searched the knowledge base,
because as far as it had been told, `analyze` did overlays and embeddings. *That was a correct
decision from a stale description.*

The drift guard was written first, against terrain alone, and **failed on its first run naming two
more** nobody had noticed. It now holds the registry against reality in both directions: a bound
toolset the registry omits, and a toolset the registry claims that no peer binds.

Live result: the same model, told the truth, went `analyze → code → done` with **zero searches**,
against `search → search → analyze → code → done` before.

### Stage S8.3 The decider joins the ledger's readers (`25c3e1e`)

Asked for a DEM, the supervisor ran `analyze` — which fetched and drew it — then routed to `code`,
which fetched the same DEM again. In a sweep that second pass cost **266 s and 16 `execute_code`
iterations** to redo work one tool call had done.

The rows were never missing. `_ledger_lines` had exactly **two** consumers — the answering model
and the grounding auditor — and the decider was not one of them. This is the same fix stage 7's
`29f24c2` made for the auditor, which had the identical blind spot.

**Revised during the work:** this began as a `map_layer_delivered` boolean. The boolean was kept
for the one question the prompt asks directly, but it was treating the symptom; the ledger is the
structural answer, and it is richer, already budgeted, and shared with the other two readers.

### Stage S8.4 The tool surface absorbs how models actually call tools

A sweep of ten spatial prompts through a self-hosted model, collecting every failed tool call,
found four defects of one class — **a parameter whose name or type invites the wrong value**:

| commit | defect | measurement |
|---|---|---|
| `8fe0dcb` | optional parameters rejected an explicit `null` | **141 parameters across 62 of 80 tools**. Not fixable in the function body: pydantic validates against the schema LangChain infers from the signature, so the call dies before any code runs. The wrapper rewrites the signature |
| `ae862b5` | a GeoTIFF was neither vector nor image | four calls to draw one DEM. `add_raster_layer` now reads the extent **from the file**, which wins even when bounds are passed — a caller restating the box can only agree or be wrong |
| `ae862b5` | `session_context_json` refused a dict | the identical search issued twice, the first call wasted |
| `5a10a58`, `aaac2c3` | `area` held the place name but read like the kind of place; `name` meant the output filename | four calls, and the model had the right answer in `name` from the first. `name` now means the place; the filename moved to `output_name` |

`0` and `False` are deliberately **not** treated as null — they are answers, and substituting a
default for them would silently ignore the caller.

After these, a re-run sweep showed zero failed calls on boundary, tracts, geocode, DEM, slope,
buffer, OSM and raster. Two cases got slower, which is single-run variance and not claimed as a
regression either way.

### Stage S8.5 The `code` line is generated too, per backend

*Branch `claude/decider-code-line-from-registry`, off `5ae6d92`.*

S8.2 (`99d71ad`) generated the decider's `analyze` line from `capability_registry`. In the same
commit it wrote the `code` line by hand: *"It binds the same toolkit as analyze, plus packaged
skills and saved workflows."* That one sentence drifted in both directions at once, which is the
lesson worth keeping: **the router's description of a peer has to come from the same source as the
peer's binding, or it drifts, toward promising too much as readily as too little.**

* **Too little.** `describe("code")` had **zero** call sites outside tests. A registry entry that
  only the code peer binds reached the drift test, which composed its own view (the framing,
  `describe("analyze")` and `describe("code")`), and never reached the decider. The test
  certified an artifact production did not use. This is not hypothetical: the extraction branch
  adds `make_langchain_staging_tools` as exactly such an entry.
* **Too much, three ways.** The code peer binds no tool that runs a saved workflow. A notebook
  workflow the extractor packages as a skill runs through an MCP tool (`mcp_run_nbwf_*`), and MCP
  tools are bound in the analyze and search peers behind `include_mcp_tools`, never in the code
  peer. "Packaged skills" was false in production: the image copies neither default skill root,
  and inside the container `SkillRegistry.discover()` finds **0** skills. And "the same toolkit as
  analyze" is false for a CLI code peer (`claude`, `opencode`), which binds **none** of the 15 code
  toolsets. It runs an agentic CLI in its own container, whose only writable mount is `/work`. The
  deployment default is `langchain`, but a browser's dropdown choice persists, so CLI peers do run.

| | before | after |
|---|---|---|
| the code line | hand-written, identical for every backend | `_code_capability_line`: the registry inventory for the LangChain peer, the CLI's own runtime for a CLI peer |
| which backend the decider describes | none; it was never told | `_code_peer_backend(code_peer)`, the one resolution the code node also uses |
| the skills clause | always present | present only when `SkillRegistry.discover` over the request's skill roots finds a skill, the condition `make_skill_tools` binds on |
| "saved workflows" | promised | removed |
| the request example | *"e.g. code needs evidence"* for every backend | *"e.g. analyze needs evidence"* when a CLI runs, since a CLI has no `request_capability` |
| the drift test | read a separately composed description | reads the prompt captured from `default_decide_fn` itself |

**The resolution was the part that would have been missed.** The request's `code_peer` reached
`default_code_fn` and nothing else. `build_supervisor_graph` built the decider without it, so a
per-request choice could only ever have been described as the env default. Now
`run_supervisor_orchestration` builds the decider from the same `cfg.code_peer` and
`cfg.skill_roots` as the code peer, and both resolve through `_code_peer_backend`. A test replaces
that one function and watches both the runner and the description follow it.

**The cost, measured with gpt-4o's tokenizer (`o200k_base`):**

| | before | after |
|---|---|---|
| code line, LangChain peer, no skills (the deployed image) | 30 | 182 |
| code line, LangChain peer, with skills | 30 | 194 |
| code line, a CLI peer | 30 | 189 |
| whole decider prompt at minimal state, deployed image | 954 | 1,106 |

That is +152 tokens, about +16%, on every decision step. Every one of the deployed code line's 14
clauses also appears in the analyze line. Rendering the code line as a difference from analyze
would recover most of that; it is not done here.

**Not fixed here:**

* **The other peers bind skills too.** `build_agent_executor` has added `make_skill_tools` to
  every preloaded-tools peer, analyze included, since `6ba1bd3`, and `collect_tools` adds it for
  search. The registry still lists skills as code-only. The drift test scans only `graph.py` for
  `make_*_tools(` calls, so it cannot see a binding made elsewhere. This errs toward describing
  too little, the cheaper direction.
* **The Dockerfile still ships no skills.** That is a separate fix. The decider is now right
  either way, because it describes skills exactly when the peer will have them.
* **The CLI description is declared, not derived.** `CLI_PEER` in the registry is written from
  `claude_peer.py` and `opencode_peer.py`. One clause is held to the binding by a test: neither
  `build_docker_argv` passes `--network none`. The others are not: staged uploads, inlined evidence
  and analysis, and GeoJSON output becoming a layer.

**For the extraction branch.** Its per-consumer capability table names these same two peers
`code_peer` and `cli_peer`. `CODE_PEER_CONSUMER` maps each backend onto those keys, so the code
line can read that table's rows rather than a parallel structure, whichever branch lands first.

### Stage S8.6 The skill loaders are both peers', and the drift test reads each peer

*Branch `claude/skills-shared-drift-sees-all-bindings`, stacked on S8.5 (`05f562b`).*

The first of S8.5's three open items was that the registry listed the skill loaders as the code
peer's alone, though `build_agent_executor` has given them to analyze since `6ba1bd3`. This closes
it, and closes the reason it could stay open: the drift test could not see where analyze's binding
is made.

**The registry was written from the one file its test read.** `99d71ad` (2026-09-17) created the
registry, with a drift test that regex-scanned `graph.py` for `make_*_tools(` calls and pooled
every peer into one set. Fifteen days earlier, `6ba1bd3` had put the skill loaders into
`build_agent_executor` for every peer that hands it a preloaded tool list, analyze included. In
`graph.py` only the code peer calls `make_skill_tools`, so the registry filed skills as code-only,
and the test agreed: the factory was in the pooled set (the code peer's call) and in the registry
(as code's). **A pooled set cannot fail a toolset described for the wrong peer**, so scanning more
files would not have caught this either. The search peer was invisible for a plainer reason. It
calls no factory in `graph.py` at all, and all four of its toolsets come from
`tool_policy.collect_tools`.

| | before | after |
|---|---|---|
| skills clause on the analyze line | never | when discovery over the request's skill roots finds a skill |
| skills clause on the code line (LangChain peer) | under that same condition | unchanged |
| with a CLI code peer | no line mentioned skills, though analyze could load every one | the analyze line does |
| the analyze inventory | `describe("analyze")`, so the default roots | the request's `skill_roots`, as the code line already read |
| what the drift test reads | one regex over `graph.py`, all peers pooled | per peer: its own function, plus a run of its real assembly |

**Why shared, rather than left code-only or dropped:**

* **The binding is the same.** All three peers are built with the same `cfg.skill_roots`. The code
  peer's own call and `build_agent_executor`'s produce the same `list_available_skills` and
  `load_skill`, and the second is de-duplicated by name.
* **A shared capability described as one peer's is a routing signal.** On the code line alone,
  "loading packaged skills" made matching a skill look like a reason to choose code. The difference
  the two lines exist to draw is existing tools versus new code, and matching a skill does not
  decide that. The checkout's three skills split three ways. `chicago-crime-analysis` names
  `agent_kb_search`, `get_kb_block` and `execute_code`, which the code peer binds by default and
  analyze only partly outside unified mode. `ai-agent-for-chicago-crime-analysis` names
  `mcp_run_nbwf_d01e717421c1b0ff`, which no peer can call, because no registration path produces
  that name. The extractor names tools `mcp_run_<workflow_id>`, generated tools are registered as
  `notebook_<name>`, and the MCP server's one runner, `run_notebook_workflow`, refuses unless
  `AGENT_ALLOW_WORKFLOW_EXEC=1`. `example-skill` names `keyword_search` and `semantic_search`, which
  outside unified mode only search binds. No one peer can follow every skill. So the clause
  promises loading, which both can do, and the rest of each line says which tools a peer has to
  follow one with.
* **With a CLI code peer, the old filing said nothing.** A CLI loads no skills, so the code line
  drops the clause, and with skills filed as code-only, no other line carried it.
* **Dropping it from both lines was the other option.** That needs a bound-but-not-told exemption
  for both toolkit peers, and leaves a request that names a skill with no line mentioning skills.
* **Not measured.** No routing run compares the two descriptions. The effect on decisions is
  argued here, not observed.

**Search binds them too, and is deliberately not told.** `collect_tools` gives search
`make_skill_tools` and `make_quality_tools`, plus `make_langchain_mcp_tools` behind
`include_mcp_tools`, beside the retrieval tools. That flag is on by default: an API request that
omits `includeMcpTools` gets `AGENT_INCLUDE_MCP_TOOLS`, which defaults on. Its line stays
hand-written because it states a job, "retrieve evidence", not an inventory. A skills clause
there would make the retrieval peer a place to send analysis. The test now holds that as a
decision rather than an accident. Each toolset search binds is either stated on its line in the
words `REQUIRED_TERMS` gives it, or listed in `NOT_TOLD` with the reason, and an entry that
outlives its binding fails.

**The drift test reads each peer, wherever the binding is made.** A peer's bindings are the union
of two readings:

* **Static.** The `make_*_tools` calls inside the peer's own function in `graph.py`, each one
  whatever condition guards it. They are parsed with `ast` rather than a regex, so a factory named
  in a comment no longer counts.
* **Probed.** The peer's real assembly code runs once with an upload and once without, with every
  other flag a binding hides behind switched on. Every factory the repo's own discovery
  (`capabilities._discover_registry_factories`) finds is replaced by a recorder, and
  `create_agent` by a stop. Each recorded call keeps the file and function it came from, so a
  failure says where the binding is made. The first run against S8.5's code failed with
  *"the analyze peer binds make_skill_tools (from executor_factory.py:build_agent_executor), but
  capability_registry does not describe them for analyze"*. The same run failed that regression's
  named test, and six tests of the analyze line: whether it carries the clause, and whether it
  reads the request's skill roots.

**Why a probe and not a wider scan.** `build_agent_executor` binds different toolsets depending on
whether it is handed `preloaded_tools`. A scan would have to restate that branch in the test, and
a scan of `collect_tools` would credit its toolsets to analyze and code, which never reach it. The
probe follows the branch the peer really takes, into whichever module it leads, and records every
factory the repo's discovery knows. A synthetic test adds a toolset at the preloaded seam and
checks that the probe sees it for analyze and code while the static reading does not, so the
probe's reach is tested without depending on where today's bindings happen to live. One static
check keeps the old scan's reach: every factory called anywhere in `graph.py` must be bound by
some peer. It works per factory, so a fourth peer defined there fails it by binding a factory no
other peer has, but not by binding only factories the three peers already bind.

**The cost, measured with gpt-4o's tokenizer (`o200k_base`) at minimal state, as in S8.5.** The
prompt changes by one inserted clause, *"; loading packaged skills: step-by-step instructions for
particular analyses"*, which is 12 tokens:

| whole decider prompt | before | after |
|---|---|---|
| LangChain code peer, no skills (the deployed image) | 1,106 | 1,106 |
| LangChain code peer, the checkout's 3 skills (the image once PR #31 lands) | 1,118 | 1,130 |
| CLI code peer (`claude`), no skills | 1,113 | 1,113 |
| CLI code peer (`claude`), the checkout's 3 skills | 1,113 | 1,125 |

That is +12 tokens, about +1.1%, on each decision step while discovery finds a skill, and nothing
in the deployed image until it ships skill roots. The test costs more than the prompt. The probe
imports what the peers import, `torch` included through the retrieval tools' search stack. Run
alone, the file took 0.6–1.1 s before and 6.5–44 s after in pytest's own timing, and 73 s the
first time on a cold cache. That was on a Mac at a load average of 20 to 46, which is why the range
is wide. In the
full suite those modules are imported before this file runs. Run after `test_capabilities.py`,
which imports the same modules, all 58 tests in the file took 0.3 s together.

**Not fixed here:**

* **A factory is one toolset.** The probe replaces each factory whole and does not look inside it.
  `make_langchain_granular_tools` carries `make_langchain_qgis_tools`,
  `make_admin_boundary_tools` and `make_langchain_file_tools` into the search peer, and nothing
  here accounts for them there.
* **The registry describes every binding a peer can have, not the ones a request gets.** Analyze
  is told it retrieves datasets, publications and notebooks, though it binds the retrieval tools
  only in unified mode (`AGENT_UNIFIED_PEER`, off by default). The code peer keeps four of them
  (`agent_kb_search`, `get_kb_block`, `web_search`, `web_fetch`). S8.2's registry has always read
  this way, and it is unchanged here.
* **A binding outside `graph.py` behind a condition the probe does not set** is seen by neither
  reading. The probe sets every flag that gates a binding today.
* **Search binds the widest MCP surface, and the decider is told about none of it.** With MCP on
  (the API default) and no `mcp_modules`, search's MCP tools are every tool the MCP server
  registers. Without a server, the local fallback loads the default module list instead. Analyze's
  are scoped to `spatial_analysis_tools`, yet the analyze line is the only one that mentions MCP.
  Found here, not changed.

---

## Stage 9 — Who the caller is {#stage-9}

*Branch `claude/jwt-identity`, off `9e35950`. Merged to `prototype` at `e0e1f92`; the branch
continues to carry later identity work.*

### Stage S9.1 Named deployment modes (`152a537`, `f9b7081`)

`AGENT_MODE=dev|demo|token` replaces three booleans whose eight combinations included five
nonsensical ones (*"settings hidden AND a key required"* is a page demanding a credential it gives
you no way to enter). `PLATFORM_TIER=dev|prod` does the same for four platform URLs that must
agree. Both raise on an unknown value rather than falling back: this selects security behaviour,
and a typo silently resolving to a working mode is the failure nobody notices.

Deliberately, **the mode does not decide the API key** — that would make `AGENT_MODE=dev` mean one
thing on a laptop and something else on the public dev tier.

### Stage S9.2 Identity (`69863b8`, `95a48de`, `c59a69d`)

The agent is served from `agent.i-guide.io`, same origin as the map UI and same registrable domain
as the platform, and `JWT_TARGET_DOMAIN` is `.i-guide.io` — so the cookie arrives on its own,
including on the `<img>` request for an inline artifact. **No token exchange, and no signed
download URLs.**

Four choices, each a way this fails open if reversed: `algorithms=["HS256"]` pinned (a decoder
trusting the token's own `alg` accepts the `none` forgery); `exp` required; a missing or
non-numeric `role` **refused, never defaulted** (0 would be the most privileged caller); and
expiry raising separately from invalidity, so the endpoint answers **401 = refresh and retry** vs
**403 = stop**.

`95a48de` adds introspection — forwarding the cookie to the platform's own `/api/check-tokens` —
because against **production** the reasoning inverts: the HS256 secret mints a token for any
account, and this host runs LLM-generated code in a Docker-socket sandbox.

`c59a69d` is a defect found live: token mode ran the API-key gate **before** identity, so a
signed-in visitor with no key was refused by the key check — and token mode hides the settings
panel, so they could not supply one. *"Sign in, then: You are not signed in."*

### Stage S9.3 Ownership (`d934cbe`, `e067055`, `1f880d3`)

`GET /agent/files/<id>/download` had never checked anything, and every answer publishes file ids
as links — so each was effectively a permanent public URL. A mismatch answers **404, not 403**,
because a 403 confirms the id exists and makes the endpoint an enumeration oracle.

`get_or_create_memory` fetched by bare UUID with no owner check; worse, the create half would have
**indexed over** a document it had just refused to read. That is why ownership is asserted at the
edge rather than guarded at each call.

`1f880d3` stores the client's own `StoredSession` rather than rebuilding it server-side, because
`sessionStore.ts` was written server-shaped on purpose and rebuilding would duplicate its
layer-descriptor rules in a second place where they would drift.

### Stage S9.4 The browser stops owning the session (`84c60b2`, `4daf2e1`)

Refresh is the **browser's** job: it calls the platform's refresh endpoint, and the agent never
holds a refresh token. Every retry is bounded at one attempt, and only an expired token retries at
all.

**Revised during the work:** signing out left the history list fully populated, because IndexedDB
is per-origin and signing out of the platform does not touch it. The first fix filtered the local
store by owner. That was the wrong fix — conversations belong to the *user* and should follow them
to another browser — so in token mode the server owns history and IndexedDB became a cache. The
owner filter survives for a narrower reason: a cache should not serve another user's data.

A failed fetch returns `null`, not `[]` — *"could not ask"* and *"you have none"* are different,
and rendering an empty history because the server blinked reads as data loss.

### Stage S9.5 Telling someone where they stand before it costs them a question

Everything above answers *"is this caller allowed?"* at the moment a request arrives, and answers
it well — the 401/403 split, the machine-readable `reason`, a refusal that names what is required.
But every one of those answers is a **reply to something the person already did**. In token mode a
signed-out visitor and a signed-in one rendered identically: an empty history, an open composer,
no indication either way. You discovered your access by spending a question on it.

So `/agent/whoami`, which already knew all of this, became the thing the page renders rather than
just a call it makes to learn an owner id. Three changes, each closing a different half of that:

**The scale gets names, server-side.** The platform's roles run backwards and are *sparse* —
1 is the most privileged, and 6, 7 and 9 are not roles at all. The client cannot derive that, so
`identity.ROLE_NAMES` lives next to the scale it names and the names travel with the numbers, on
`whoami` and on the `insufficient_role` refusal. A copy of the scale in TypeScript would be a copy
that stops matching the day the platform adds a tier; `authMessage` had already hardcoded
"contributor" for exactly that reason, and now reads the name off the response. An unnamed number
stays a number — rounding 6 to the nearest tier would print a privilege nobody granted.

**`whoami` stops being able to 500.** Two of the fields it reports come from configuration that
deliberately *refuses to guess*: an unrecognised `PLATFORM_TIER` raises rather than silently
picking a platform, and an unparseable `AGENT_MIN_ROLE` raises rather than widening access. Both
are right, and both turned the one endpoint whose whole job is to explain a refusal into a 500 in
precisely the situation it exists for. Each field is now read independently; a failure nulls that
field and becomes the `reason`.

**The badge.** A header control in token mode only — dev and demo identify nobody, and an account
control for an account that cannot exist is worse than none. Signed out it is a sign-in link, with
the URL carried on `whoami` itself so the state that most needs a link does not have to make a
second call for it. Signed in but under the threshold it says *No access* in warning amber, not
error red: the account is entirely valid, it simply is not permitted here, and the popover says so
along with what would be required and that signing in again will not change it. Signed in and
permitted it is quiet — the id, the role, the tier, and the one fact worth knowing about this
deployment, which is that your conversations and files belong to the account and follow it to
another browser.

Both header variants get it. `TopNav.platform.tsx` is kept as a verbatim copy of the pre-issue-#20
chrome, and its placeholder avatar stands down when there is a real account to show — the same
reasoning that gave that file a `demoMode` condition on the gear: the two headers must not
disagree about identity.

**Found by the badge, within minutes of the deployment reaching token mode:** `History (27)` sat
next to a `Sign in` button. The local owner filter read
`!viewer || !record.ownerId || record.ownerId === viewer`, and that first clause conflates two
meanings of `null` — *"this deployment identifies nobody"* in dev and demo, where nothing is ever
stamped, against *"nobody is signed in yet"* in token mode, where records **are** stamped. So on a
browser someone had used signed-in, opening the page signed out listed their conversation titles
back. The rule is now just the two halves that were always intended: an owned record is its
owner's alone, an unowned one is shared. Extracted as `visibleTo()` so it is a pure function with
a check rather than a clause buried in an IndexedDB callback, and applied to single-record reads
too — otherwise a stale id in React state reopens the last user's transcript.

Worth noting what this does *not* hide: records created before the switch carry no owner, so they
stay visible. They are unattributable by construction and they are this browser's own history;
hiding them would lose it for no gain. Verified live — 28 records in the store, 27 listed, the one
stamped with another owner absent.

**And then, signed in, the conversation list was empty for an account that had three.** Saving
worked, fetching one by id worked, every ownership check worked — only the *list* was blind, and
it failed silently, with a 200 and `[]`. `owner_id` is mapped `text` with a `keyword` subfield
(OpenSearch's default for a string), and `list_memories` ran `term` against the bare field. A term
query on an analysed field compares the whole value to individual **tokens**, and a platform id is
a URL: `http://cilogon.org/serverE/users/137206` is indexed as `http`, `cilogon.org`, `users`,
`137206`, none of which is the id. Everything else worked because everything else addresses
documents *by id* and never searches. The query now names `owner_id.keyword`.

The test that should have caught this is the more interesting half. `test_memory_ownership.py`
had covered the filter for months with a fake OpenSearch whose `search` compared the stored value
to the term — which is what real OpenSearch does for a `keyword` field and not for a `text` one.
The fake asserted the query's *shape*: that we filter by owner. It could not assert that the
filter matches anything. Both were then fixed: the fake models analysis, so a term query on the
bare field matches only a single-token value, and the fixtures stopped being `"alice"`. Every id
in those tests was one token, which is exactly why a bug about tokenisation could not show up in
them. Two new tests use the shape a platform account actually has; with the old query they fail,
which is the only evidence that a regression test is one.

**An hour in, the page presented a signed-in user as signed out.** The access cookie lives one
hour; the refresh cookie was still there and unused. Stage S9.4 gave every *request* path
refresh-and-retry, and it works — but it hangs off a **401**, and `/agent/whoami` answers **200
by design**, because it exists to explain a refusal rather than make one. So the one call that
decides whether you appear signed in at all was the one call that could never trigger a refresh:
the badge read `Sign in`, the history emptied, and nothing was wrong except an aged-out cookie.

The badge is what made this visible. The same expiry before it was silent — the page looked
normal until you sent something, and then `withTokenRetry` quietly fixed it.

Two halves. `whoami` gains `reasonCode`, drawn from the **same vocabulary as the refusals** and
derived from the same exception through a shared `_identity_reason()`, so a 401 on `/agent/chat`
and a `token_expired` from whoami cannot become two names for one fact. The prose `reason` stays
for a human reading a log; nothing matches on it. And `fetchWhoAmI` refreshes once on
`token_expired` and re-asks — one attempt, the same bound as every other retry, and only for
expiry: a forged token or an under-privileged account is not fixed by a new cookie.

### Stage S9.6 The history list, once it was finally readable

Fixing the owner query made the list render for the first time — and immediately produced two
more failures, both of which had been hiding behind an empty list.

**Rows that could not be opened.** Clicking a conversation did nothing: no navigation, no error,
*no network request*. `restoreSession` reads `tokenMode` to decide whether to fall back to the
server, and the callback was memoised as `[resolveUrl, fitView, pushMsg]` — without it.
`tokenMode` starts `false` and flips when `/agent/ui-config` lands, so the closure kept the
initial `false` forever and the server fallback never ran. Every server-listed conversation
failed on `if (!rec) return`. The neighbouring reads use `viewerRef` precisely to dodge this;
`tokenMode` was plain state and went stale. Two deps and a message on the failure path, because
"nothing happens on click" is the least debuggable way to express a real state.

**Rows that could not be opened for a second, unrelated reason.** The list and the detail read
different things: `list_memories` returns every memory this owner has, including ones the
*agent* created mid-turn, while `GET /agent/conversations/<id>` serves `session_snapshot` and
404s without one. Two of four live rows were `conversation-sess-...` entries with 0 messages that
404'd on open. The list now filters on `exists: session_snapshot`, so **listed means restorable**.
Rebuilding the client's view server-side would have been the other way to close it, and S9.3
already rejected that: `sessionStore.ts` is server-shaped on purpose, and a second implementation
of its layer-descriptor rules would drift.

**And the local cache, once more — twice.** In token mode with no viewer yet, `refreshSessions`
fell through to the local store: the same mistake `visibleTo()` closes, reached by a different
route. Fixing the branch was not enough, because the calls also **raced**. On load this runs once
before `/agent/ui-config` answers (`tokenMode` still false, so it reads IndexedDB) and again the
moment it does; the second call takes a synchronous path and finishes first, then the first
resolves its IndexedDB read and overwrites the correct answer with the stale one. The slow call
won. That is why a signed-in page settled on 27 local rows and why signing out left them there —
not a wrong branch, a lost race. Every write is now generation-guarded, which covers all three
callers rather than just the mount effect.

**The map came back empty.** With the list finally clickable, restoring the DEM conversation
brought back its transcript, its downloads and both layers — and drew the county boundary over a
blank basemap, with the raster missing. The stored descriptor was perfect (`kind: raster`, a URL
that serves 200 `image/png`, correct bounds), the file downloaded, the layer was listed in the
panel. It simply was not painted. `map.triggerRepaint()` on its own was enough to make it appear,
which is the whole diagnosis: a raster's image loads **asynchronously**, and in interleaved mode
nothing repaints when it lands. Live delivery hides this because the map is being fitted or
panned while the image loads, so a frame gets drawn anyway; a restore settles first and then
nothing ever asks for another frame. The fix repaints at the one moment that matters — preload
each raster image and `triggerRepaint()` on its `load` — rather than polling for it. One repaint
per image, nothing on a timer.

**The same stale closure a third time — and it was the cause of the orphans.** Reported as
"after I ask a question the wrong history and number show up": finishing a turn flipped the list
from the server's 2 conversations to 30 browser-local rows, including ones from before token mode
existed. `runLive` calls `snapshotSession()` in its `finally` and did not declare it, so it kept
the `snapshotSession` built on the FIRST render — the one that captured `tokenMode: false`. Every
turn therefore saved locally, **skipped the server PUT** because its `tokenMode` said this
deployment has no users, and refreshed the list through the local branch.

That also answers the item left open above. Conversations were not reaching the server on their
own at all — the Champaign snapshot only existed because it had been PUT by hand while
debugging — and the agent's own mid-turn memory was left snapshot-less, which is exactly what an
orphan `conversation-sess-...` document is. One omission, three symptoms that looked unrelated.

Three instances of one class in one file (`refreshSessions`/`viewer`,
`restoreSession`/`tokenMode`, `runLive`/`snapshotSession`), all sharing a shape: the value is
false or null on the first render and becomes real once `/agent/ui-config` and `/agent/whoami`
answer, so a callback memoised before that keeps the pre-identity world forever. None of the
symptoms pointed at a closure — they read as a routing bug, a dead button, a wrong list. So
`npm run check:hooks` now watches those six names and asks one question: if a callback reads one,
is it declared? Not a general exhaustive-deps implementation, and no new dependency — the same
shape as `check:auth` and `check:fold`. Verified the only way a regression check can be: with the
fix reverted it fails, with it applied it passes.

### Stage S9.7 Save-then-list, and a suite that was reading the wrong file

**The count sat one behind.** With conversations finally persisting on their own, the header
still read `History (2)` against a server holding 3 until something re-opened the panel.
OpenSearch is **near-real-time**: an indexed document is not searchable until the next refresh,
about a second, and `snapshotSession` saves and then re-lists within milliseconds. The write
landed; the search issued immediately after could not see it. `save_session_snapshot` now writes
with `refresh="wait_for"`, so the endpoint's contract is true — when the save returns, the
conversation is listable. It costs up to one refresh interval and is paid after the turn has
already been answered, off the streaming path.

The fake in `test_memory_ownership.py` learned to model this, the same way it learned to model
analysis earlier: a write is searchable only if it asked to be, or after an explicit `settle()`.
Remove the `wait_for` and four tests fail, including a save-then-list one that reproduces the
client's actual sequence.

**And the suite had stopped meaning anything.** Thirty tests failed and the run went from two and
a half minutes to twenty-five — with no relevant change in the repository. Four modules call a
bare `load_dotenv()`, which does not read "the repo's `.env`": it walks *upwards* from the
working directory. From a worktree under `.claude/worktrees/<name>/` that walk leaves the tree
and lands on the main checkout's file — the developer's own, tracking whatever was last deployed.
It had grown `AGENT_TOKEN_VERIFY=introspect`, `AGENT_MODE=token` and `PLATFORM_TIER=dev` during
the token-mode rollout, so every identity check became a real HTTPS call to the dev backend,
which answers 403 to an unauthenticated caller. The same checkout passed or failed depending on a
file outside it.

`rag_pipeline/tests/conftest.py` replaces the loader with a no-op before any test module imports.
Pinning the variables was the first attempt and it is not enough: `test_demo_mode` calls
`importlib.reload(api.server)`, and a test that had just `delenv`'d `AGENT_MODE` leaves the name
genuinely absent, so `override=False` stops protecting it and dotenv refills it. Any pinned value
loses to delete-then-reload; the mechanism had to go rather than its output.

Three live-backend tests were running against real OpenSearch and AnvilGPT purely because that
stray file configured them. They self-skip when unconfigured, so they now skip by default and
`RUN_LIVE_BACKEND_TESTS=1` opts back in — the same shape as the existing
`RUN_REAL_OPEN_GEODATA_TEST=1`. Offline and deterministic by default, live when asked for.
**1597 passed, 4 skipped, 86 seconds** — the twenty-five minutes was the network, not the work.

### Stage S9.8 What a reopened conversation forgot

Two gaps in the client's restore path. Both were found by reading `restoreSession` and `onUpload`
on 2026-10-02, and both were reproduced in Chrome on 2026-10-03 before either was fixed: a local
API in dev mode, the map UI on a fresh port, one new tab per test.

**A restored layer did not count as drawn.** The artifact fallback (`loadVectorArtifacts`) skips
any file in `layerSourceFiles`, the files the conversation's layers were drawn from. `onMapLayer`
adds each live layer's file to that set. `restoreSession` re-fetched each stored layer from its
`sourceUrl` and added nothing, so a conversation reopened in a new tab started with the set
empty. Reproduced with *"Show me the city boundary of Savoy, Illinois"*, which delivered one
`map_layer`. The conversation was reopened from History in a new tab, with the API restarted
first so the ledger could not answer from memory. *"Which files does this conversation have?"*
then called `list_conversation_files`, whose result carried the boundary's download record (the
DOWNLOAD box), and the fallback drew the same file again as `savoy_illinois_city_boundary`, a
filled copy over the restored outline: **2 layers**. The restore now adds `fileKey(url)` for each
layer it re-fetched. The same sequence, with the same precondition (the tool ran, and the turn
carried `file_baf1e36df7c1`, the restored layer's own file), leaves **1 layer**.

Only a layer that came back is counted. A layer whose re-fetch failed is not on the map, and the
fallback drawing it later restores it rather than duplicating it.

**An upload whose name the server rewrites never got its url.** `onUpload` attached each stored
file's url to its preview layer by name: `upload-${stem}`, with the stem taken from the server's
record. The route stores the name werkzeug's `secure_filename` gives it, so "My Data.geojson"
comes back as `My_Data.geojson` and "roads(1).geojson" as `roads1.geojson`. Such a preview kept
no `sourceUrl`, so `toStoredLayer` kept its geometry inline, and `INLINE_KEEP_BYTES` (2,000,000
characters of JSON) dropped it. Measured with a 3.8 MB "My Data.geojson" of 24,000 points: the
stored layer had `sourceUrl: null` and no geometry, and the conversation reopened as *"0 layer(s)
restored, 1 no longer available"*.

Records are now paired with files by **position**. The route answers one record per file in the
order sent (`_normalize_uploaded_files`, then one `save_uploaded_file` each), and a failed save
fails the whole request rather than dropping one record. Porting `secure_filename` was the
alternative, and it was rejected: it would be a copy of werkzeug's rules (NFKD folding, the
character strip, Windows device names) that stops matching the day werkzeug changes them. If the
counts disagree, nothing is paired, because a wrong pairing would restore one file's geometry
under another's name. Measured with both test files in one upload: each preview stored its own
url (`My_Data.geojson` → `file_bd22e90f6cd3`, `roads1.geojson` → `file_4cc83d190bc9`), and the
reopened conversation restored both layers, with 24,000 and 3 features.

**Found here, not fixed: the end-of-turn snapshot saves the turn as it was before its last
render.** `snapshotSession` runs in `runLive`'s `finally` and reads `messagesRef` and
`layersRef2`, which are assigned only during a render. The turn's final `patch` (the answer's
html and `streaming: false`) and any layer the fallback adds are state updates React has not
rendered yet when `finally` runs, unless something in between awaited real I/O. Five of the six
turns in these tests saved their answer as `streaming: true` with no html, so a reopened
conversation shows its last answer as an open trace with no text. The sixth kept its answer only
because it awaited the fallback's fetch, and that turn lost the layer the fallback drew: 2 layers
on screen, 1 stored. The comment above that awaited call says the await fixed this. It moved the
snapshot after `putLayer`, but not after the render that copies the new layers into
`layersRef2`. In token mode the copy PUT to the server is built from the same record (read from
the code; these tests ran in dev mode). Fixing the first gap removes that accidental fetch from a
reopened list turn, so that turn's answer is now lost the same way the others are. Fixed in S9.9.

### Stage S9.9 The snapshot waits for the render

This fixes the defect S9.8 found and left open. `runLive`'s `finally` no longer calls
`snapshotSession`. It bumps a counter, `turnsEnded`, and an effect keyed on that counter takes
the snapshot. Every update queued before the bump (the final patch, the `agent-results` layer,
each layer the artifact fallback put) is rendered no later than the bump itself, and effects run
only after that render commits. By then `messagesRef` and `layersRef2`, which are assigned during
render, hold the turn as it ended.

Measured in Chrome before and after with the same three requests. The API ran locally in
`AGENT_MODE=local` (Stage 24), and the map UI ran on two fresh ports, 5243 unfixed and 5253 fixed,
with one new tab per test.

* *"Show me the city boundary of Savoy, Illinois"* (one `map_layer`). Before: the answer was
  stored as `streaming: true` with no html, and the conversation reopened in a new tab as an open
  "thinking…" trace with no answer. After: it was stored as `streaming: false` with its 353
  characters of html, and it reopened with the answer, its download box and the trace folded to 14
  steps.
* *"Use Python to write a GeoJSON file named three_towns.geojson with one point each for
  Champaign, Urbana and Savoy in Illinois, and give me the download link."* `execute_code` wrote
  the file and delivered no `map_layer`, so the artifact fallback drew it. Before: 2 layers on
  screen and 1 stored (`live-geocode_places`). The fallback's `artifact-three_towns` was missing,
  and the answer survived only because the fallback awaited a fetch. After: both were stored, the
  fallback's with its `sourceUrl`, and the conversation reopened as *"2 layer(s) restored"*.
* *"Show me the city boundary of Urbana, Illinois"*, stopped about 4 s in. Before: the screen said
  *"⏹ Stopped. …"* and the record kept `streaming: true` with no text. After: the record had the
  stopped message and `streaming: false`. The `catch` path patches the message the same way the
  success path does, and only `finally` marks the turn ended.

**One save per turn.** A wrapper that counted `IDBObjectStore.put` calls in each tab recorded
exactly one save per turn, in dev under `React.StrictMode`, and none for opening a conversation
from History. The effect saves once per value of the counter, which starts at 0, so StrictMode's
double mount saves nothing.

**Revised during the work:** the first version saved whenever the counter was non-zero, and Fast
Refresh exposed it. An edit re-runs every effect whatever its deps, so one comment edit to
`App.tsx` re-saved all four conversations open in the dev tabs. One of them was open in three
tabs at different turns, and the last tab to save wins, so a tab still showing an earlier turn
could roll the record back. The effect now remembers which counter value it saved (`savedTurns`).
This was checked on a third port, 5263. After one turn, three hot updates left one save, and a
`console.log` probe added by the second showed the effect re-running after it. The turns on that
port were sent by script, because a screen saver had hidden the tabs and real typing was dropped.

**A ref, not a dependency.** The effect reads `snapshotSession` through `snapshotRef`, which is
assigned during render like the two refs the snapshot reads. As a dependency, `snapshotSession`
would also re-run the effect whenever its own inputs changed (a drawn region, a model switch,
`tokenMode` once `/agent/ui-config` answers), and each change would save again with no turn
behind it. The ref still hands over the callback from the render that ended the turn, and that
closes one more case of the S9.6 class. Declaring `snapshotSession` in `runLive`'s deps fixed every
turn that *started* after `/agent/ui-config` answered. A turn already running when it answered
still ended with the pre-identity callback and skipped the server PUT. That case is read from the
code: local mode identifies nobody, so it could not be run here.

**`flushSync` was the other option.** Wrapping the final `patch` in it would commit the patch
before `finally` runs. But the tail of a turn makes several updates, so each would need wrapping,
and the next update anyone added after the patch would be saved stale again with nothing to show
it. A counter bumped in `finally` covers every update queued before it, wherever that update was
made.

**The await stays, for a different reason.** `await loadVectorArtifacts(...)` is still needed:
the fallback's `putLayer` calls must be queued before `finally` bumps the counter. Its comment said
the await had fixed the saved layer list. As S9.8 measured, it had not, and the comment now says
what the await does.

**With S9.8's first fix, a stored fallback layer is not drawn twice on reopen.** S9.8 made a
restored layer count as drawn, and that matters more now that fallback layers are stored at all.
The API was restarted first, so the agent could not answer from memory. The three_towns
conversation was then reopened in a new tab and asked *"Which files does this conversation
have?"*. It called `list_conversation_files`, and the turn carried `three_towns.geojson` as
`file_28f8215826c1`, the restored layer's own file. The tab fetched that file once, for the
restore, so the fallback skipped it: 2 layers on screen, 2 stored, and the answer saved.

In token mode the record PUT to the server is the same `rec`, built in the same call, so the fix
covers it unchanged. That is from reading the code, for the same reason as above.

**Found here, not fixed: a layer still downloading when the stream ends.** `onMapLayer` fetches
its geometry from a url, and `streamChat` does not wait for the handler. A download that outlasts
the rest of the turn is therefore put after the snapshot. Measured by holding every file download
for 60 s, with a wrapper injected into the page's `fetch`. The `map_layer` for *"Show me the city
boundary of Champaign, Illinois"* arrived 3.1 s into the turn, and the turn ended and was saved at
48 s. The save had the answer and `layers: []`. The layer drew at 64 s, when the hold released it,
and the record still had no layer. The final code on port 5263 gave the same result: saved at 47 s
with no layer, drawn at 63 s. Without the hold, the Savoy boundary's download took 15 ms, so
this needs a download slower than everything after it in the turn. Waiting for it would keep the
composer busy until the layer is drawn, as the fallback's await already does. That is a behaviour
change of its own, so it was left for a separate decision. Fixed in S9.10.

### Stage S9.10 The turn waits for its layers

This fixes the defect S9.9 found and left open. `streamChat` calls `onMapLayer` without waiting for
it, and the handler fetches the layer's GeoJSON from its url. A download slower than the rest of
the turn was put after `finally` had ended the turn, so the snapshot was taken without it. The
layer was on the map, the record had `layers: []`, and History reopened the conversation without
the layer.

**It does not take a slow link.** The deployed image runs gunicorn with four threads
(`rag_pipeline/Dockerfile`) and one worker unless `WEB_CONCURRENCY` raises it
(`docker-compose.yml`). An SSE stream holds its thread for the whole turn, so once every thread
holds a stream, a download waits for one of them to end. This was measured on the unfixed code
against gunicorn with one thread and no other traffic. *"Show me the city boundary of Urbana,
Illinois"* delivered its `map_layer` 4.1 s into the turn. The download then waited 44.8 s, until
9 ms after its own stream ended; the access log has both requests in the same second. The layer
was drawn 15 ms after the commit that ended the turn, and the snapshot, taken from that commit,
stored `layers: []`. With the downloads held in the page instead, as S9.9 measured, the Champaign
boundary was saved at 50.9 s with no layer and drawn at 66.0 s. Reopened from History in a new
tab, that conversation said *"0 layer(s) restored"*.

**The turn now waits.** `runLive` keeps the promise of every layer download it starts. The
`onMapLayer` handler goes through a small `tracked` wrapper, so its body is unchanged. The artifact
fallback's `loadVectorArtifacts` joins the same list instead of being awaited inline. `finally`
waits for the list, for at most `LAYER_WAIT_MS` (20 s), and only then clears `busy` and bumps
`turnsEnded`. Every download carries the turn's `AbortSignal`, and `abortRef` is cleared only after
the wait, so Stop works during it. In token mode the server copy is built from the same record, so
it waits too; that is read from the code, since local mode identifies nobody.

**Waiting, not a second save.** The other way was to bump the counter again when a late layer
landed. That frees the composer at once, and the free composer is the problem: the next turn can
start before the layer lands, and the second save then stores that turn mid-stream, the record
S9.9 removed. It would need a turn generation to guard it. Waiting keeps one save per turn, and
`busy` is what stops the next turn from starting before it. Usually there is nothing to wait for. A
`map_layer` download starts when the event arrives, and in the Champaign turn the stream ran
another 45.6 s after it, against a 19 ms download of 85 KB. Without a hold, `busy` cleared in the
same commit that rendered the answer.

**The wait needed a bound and a way out first.** The fallback had always awaited its downloads,
with neither. Measured on the unfixed code with the fallback's download held 60 s, the answer
appeared at 36.2 s, and Stop clicked at 43.1 s did nothing, because only the stream carried the
abort signal. The composer stayed busy until the hold ended, 60.8 s after the answer. All that time
a spinner row sat under the answer, because `ChatPanel` shows one whenever the app is busy and
nothing is streaming. The wait now shows the same row.

**The bound** is 20 s from the end of the stream. It covers the largest point layer
`add_map_layer` serves at 7.5 Mbps with no head start, which is what a fallback download, or one
queued behind other streams, gets. That layer is 150,000 points, about 18 MB without attributes,
scaled from the 15.8 MB measured for 128,855 points in `langchain_geo_tools.py`. Measured with the
download held 120 s: `busy` cleared 20.9 s after the stream ended (Chrome rounds a background tab's
timers to the second). The turn was saved with `layers: []` and a trace line, *"map: a layer was
still downloading 20 s after the reply; the turn was saved without it"*. The layer was drawn when
the hold ended, at 123.0 s.

**Past the bound the download keeps running.** A download queued behind other users' streams is
slow, not dead, and aborting it would lose a layer the user would otherwise see. That one case keeps
the old defect: the layer is drawn after the save and reaches the record only with the
conversation's next snapshot.

**Stop abandons a layer that is still downloading.** Measured on the fixed code with downloads held
60 s:

* Stop 1.6 s after the Urbana answer, during the wait: the download was aborted 3 ms later and
  `busy` cleared. The saved turn kept its answer (383 characters of html) and `layers: []`, and
  nothing was drawn afterwards.
* The fallback case above: Stop 1.6 s after the answer aborted the held download within 1 ms. The
  turn was saved with the layer already drawn, `live-geocode_places`.
* Stop mid-stream, 2.8 s after the Champaign `map_layer` arrived: the download was aborted with the
  stream, the turn was saved with the stopped message and `layers: []`, and nothing was drawn by
  169 s. On the unfixed code the same gesture saved the same record, and the layer was drawn 58 s
  after the Stop. The stopped message already says *"Anything already on the map stays"*, and a
  layer still downloading is not on the map yet.

**Measured with the fixed code.** The API ran locally in `AGENT_MODE=local` (Stage 24), once on
Flask and once on gunicorn with one thread. The fixed UI ran on ports 5293 and 5294, and the unfixed
UI on 5283 and 5284, served from a `git archive` of `a9cbb0f`. Each test had its own new tab.

* Champaign, download held 60 s: the stream ended at 47.6 s with the answer on screen. The layer
  was drawn at 63.0 s, `busy` cleared in the same commit, and the one save had the layer. Reopened
  from History in a new tab, it said *"1 layer(s) restored"* and drew the boundary.
* Urbana on the one-thread gunicorn, no hold: the download again waited 44.8 s and arrived 1 ms
  after the stream ended. `busy` cleared 14 ms after it, and the save had the layer.
* No hold: a `map_layer` turn and a fallback turn (three_towns) each saved once, with their layers.
* Apart from the conversation-switch tests below, every tab recorded one IndexedDB put per turn,
  and none for opening a conversation from History.

The turns were sent by script (the textarea's native setter, an `input` event, a click on Send).
Every tab stayed hidden (`document.visibilityState` read `hidden` with Chrome frontmost), and a
hidden tab drops typed input.

**Found here, not fixed: switching conversations while a turn runs.** History and *New
conversation* stay clickable while `busy`. Whatever the turn does after the switch lands in the
conversation now on screen: a late layer is put on its map, and the end-of-turn snapshot reads its
refs. The fallback's wait already had this. On the unfixed code, *New conversation* was clicked 3 s
after a fallback answer, with the download held. The layer was drawn on the new, empty conversation,
and the tab made no save at all, so the turn's own conversation was never saved. S9.10 extends that
window to `map_layer` downloads still pending at the answer, for at most 20 s. Measured on the
fixed code, the Savoy conversation was opened from History 2.5 s after the Champaign answer, with
its download held. The Champaign layer was drawn on Savoy's map. The end-of-turn save wrote Savoy's
record, with that layer and the "Continuing…" line, and never wrote the Champaign conversation. A
switch mid-stream does the same to the turn's messages: `patch` writes into the message at the
turn's index in whatever list is on screen (read from the code). Closing it means holding the
switch until the turn ends, or stopping the turn on a switch, which is a decision of its own.

### Stage S9.11 A layer download that left its credentials behind

The agent delivered its layers, and the map dropped them. On agent.i-guide.io on 2026-10-04, a
Chrome tab chatting on the service key and not signed in uploaded Maui County's tracts and asked
for regions. The trace showed `regionalize` reporting *"1 layer on the map"* and an `add_map_layer`
call, and the answer said *"The resulting regions are visible on the interactive map"*. The map
held one layer, the upload. The access log had the reason: the page fetched four layer files
during the turn, `GET /agent/files/<id>/download`, and all four got 403 `not_signed_in`.

**Every agent call carried the caller's credentials except the ones that fetch its files.**
`agentClient.ts` sends `X-API-KEY` and `credentials: 'include'` on chat, upload, the model list
and saving a conversation. `App.tsx` fetched a file the agent wrote in three places (a `map_layer`'s
GeoJSON, the artifact fallback, and a restored conversation's layers), each with a bare `fetch`.
In token mode the download route accepts a sign-in cookie or the key (`_require_user`), and a bare
same-origin fetch sends the cookie but never the header. So a browser running on the key alone,
as this one was, lost every layer, and the turn still counted as map-delivered. Cross-origin, where `npm run dev` runs against the deployed API, the bare fetch
also left the cookie behind. A signed-in user on agent.i-guide.io keeps the cookie and should be
unaffected. That is read from the code, not measured signed in.

**`fetchAgentFile` (`agentClient.ts`) is the one way the page fetches an agent file.** It attaches
the key and the cookie only when the url's origin is the API's own, because a layer url can point
anywhere and a key sent to another host is a leaked key. A refused `map_layer` download now leaves
a warning line in the turn's trace (*"map: … could not be loaded (HTTP 403, not_signed_in), so it
is not on the map"*) instead of nothing.

`npm run check:files` pins both halves: the agent's origin gets the key and the cookie, another
host gets neither, the dev case sends the cookie, and Stop's signal survives. It also checks the
class, not the instance: `App.tsx` must contain no `fetch(resolveUrl(`. The build passes. Run
against the previous `App.tsx`, that guard finds all three bare fetches.

**Not done here.** The answer's *"visible on the interactive map"* comes from the server, which
cannot see a download fail in the browser. A restored conversation still counts a refused layer
as *"no longer available"*, and a refused artifact-fallback download is still silent. The fix has
not been seen in a browser yet. The only browser that reproduces the failure is the deployed site,
whose UI is still the 2026-09-22 build (MapLibre 4.7.1).

---

*Still open:* one conversation produced **two** memory documents — the agent's own
(`sess-60a7f5ca`, no snapshot) and the client's (`sess-c7d8b460`, snapshotted). The filter hides
the orphan rather than explaining it, and why the two ids diverge is not yet understood.

### Stage S9.12 A numbered list that read "1." on every item (2026-10-13)

The map UI renders answers with its own small Markdown renderer (`renderMarkdown`,
`map-ui-prototype/src/markdown.ts`), a port of the reference chat prototype's. It closed an
ordered list at every blank line and at every indented line. A model usually writes a list
"loose", with a blank line between items, or puts indented sub-bullets under an item, so every
item became its own one-item `<ol>`, and every item read "1.". It also threw away the number the
model wrote, so a list starting at 4 rendered from 1.

Seen on a prod answer on 2026-10-13, to "What extreme research has been done using the resources
on I-GUIDE platform". Its raw markdown is eight items separated by blank lines. The old renderer
produced 8 lists of 1 item each; the new one produces 1 list of 8.

What changed:
- A blank line no longer closes a list when the next non-blank line continues it, either another
  item or an indented line.
- An indented item nests inside the open item, as one level of sub-list. An indented line that is
  not an item continues the open item's text.
- The first item's number becomes the list's `start`, and `1)` numbering counts as a list too.
- Anything else still closes the list as before: a paragraph, a heading, a table, a fence.

`npm run check:markdown` holds eleven cases, six of which fail on the previous renderer. No test
runner exists here, as `check:sources` and the other `check:*` scripts already note. The
server-side text is unchanged. Saved conversations did NOT pick the fix up, though: the UI stored
each answer's rendered html and reopened that. S9.12.1 re-renders on restore.

### Stage S9.12.1 A reopened conversation is rendered by today's renderer (2026-10-14)

After S9.12 was deployed, a new answer on agent.i-guide.io numbered its list 1 to 8, while a
conversation saved before it, reopened from History, still read "1." on every item. Each answer
was stored as its rendered `html`, in IndexedDB and in the server-side conversation record, and
`restoreSession` (`map-ui-prototype/src/App.tsx`) put those messages back as saved. No renderer
fix could reach an old chat.

The markdown was there all along. Every finished answer kept its terminal result as `response`,
and `response.answer` is the text the live turn rendered (the final `answer` SSE event and the
`result` event carry the same `payload["answer"]`). The server keeps the client's record whole,
so the server copy has it too.

What changed:
- A finished answer now also stores its markdown, as `markdown`, beside `html`.
- `rerenderMessages` (`sessionStore.ts`) runs on restore. An agent message that was rendered
  (`html` set, not streaming) is rendered again from `markdown`, or from `response.answer` for a
  record saved before this change. A message with no markdown anywhere keeps its saved html, as
  do an error turn (no html, the error as text) and a turn saved mid-stream.
- Nothing is written back. The stored record keeps its old html, so each open re-renders it.

`npm run check:restore` holds ten cases; four fail on the previous tree, where restore was the
identity. Checked in Chrome against a local dev API: a record in the pre-S9.12 shape (eight
one-item lists in `html`, the loose list in `response.answer`) reopened as one list of eight,
and the same record without `response` reopened unchanged.

### Stage S9.13 Deleting a conversation deletes it

*Branch `claude/delete-conversation`, on prototype `75df473`.*

A user on agent.i-guide.io (token mode) reported on 2026-10-13 that deleting a chat did nothing.
Read from the code, it never could have. Three things combined:

- **The API had no delete.** `/agent/conversations/<memory_id>` answered GET and PUT only.
- **History in token mode is the server's list.** S9.6 made it so, and the client keeps an
  IndexedDB copy only as a cache.
- **The × removed only that cache, and by the wrong key.** `deleteSession(row.id)` deleted the
  IndexedDB record whose key is the row id. In token mode the row id is the server's
  `memoryId`, while the cache is keyed by the client's session id (`sess-…`) and carries the
  `memoryId` as a field. So in token mode the × removed nothing at all. The next refresh listed
  the conversation again from the server, which still held it.

**`DELETE /agent/conversations/<memory_id>`** (`api/server.py`, `memory_module.delete_conversation`).
It deletes the conversation's `chat_memory` document, which holds both the agent's memory and
the client's snapshot, and every `chat_traces` document of that conversation. It answers like the
GET route:
- 404 for another user's id or an unknown one, never 403 (S9.3).
- 404 `persistent_memory_disabled` in local mode.
- the identity errors `_identity_error_response` already maps.

It is stricter than GET in two ways, each because a delete cannot be undone:

- **Nobody identified, no delete.** Dev, demo and a service-key caller have no user, so GET and
  PUT let them through, and a delete would remove any conversation whose id they held. Every
  answer prints its conversation's id. These callers get 403 `identity_required`.
- **Unowned is never deletable.** `assert_owner(..., allow_unowned=False)` holds even while
  `AGENT_TOKEN_STRICT=0`. The migration window keeps legacy conversations *readable* by id. It was
  never meant to let anyone destroy one.

**Traces go with it, and go first.** The traces route checks ownership on the conversation, not
on the trace (S9.6), so a trace's access is its parent's. Once the parent is gone, `owner_of`
returns None, and under `AGENT_TOKEN_STRICT=0` the route lets anyone holding the id read every
turn's question and answer. A test reproduces exactly that against the fake store. Whether the VM
runs non-strict was not checked; strict is the default. Deleting traces first means a failure
halfway leaves an owned conversation with fewer traces, which a retry finishes, rather than
unowned traces. The cost is diagnostic: a deleted conversation's turns are gone from the corpus
the harness and failure reproduction draw on. A user's request to delete what they asked
outranks that.

The trace delete is a `delete_by_query` on `memory_id.keyword`. A memory id is a UUID and
tokenises on its hyphens, so the bare field would match nothing and delete nothing, with no
error. The conversation delete waits for a refresh (`refresh="wait_for"`), because the client
re-lists the moment it returns. Without the wait, the deleted conversation is still in the search
index and comes straight back, the save-then-list bug of S9.7 in reverse.

**Files are not deleted.** A file id is printed into answers as a download link and can be used
by the owner's other conversations, so no conversation owns its files. Reclaiming a deleted
conversation's files would need a reference count across conversations and answers, which
nothing keeps. `AGENT_FILE_RETENTION_DAYS` remains the only mechanism, and it is off.

The server logs each deletion as `memory_id`, `owner` and trace count, with no content.

**The client** (`App.tsx`, `agentClient.deleteConversation`, `sessionStore.deleteLocalCopies`):
- **Confirm first.** The × now asks before deleting: "Delete from your account?" in token mode,
  "…from this browser?" in dev and demo.
- **Server first.** In token mode it calls the server first. Only on success does it remove the
  local copies, found by `memoryId` and not by key, and re-list.
- **Failures are shown.** A failure leaves the row and says why on it. A 404 counts as done: the
  row came from this user's own list, so it means the conversation was already deleted elsewhere.
- **The open conversation resets.** Deleting the open conversation starts a fresh one. Otherwise
  its next turn would continue a deleted `memoryId`, and the end-of-turn save would recreate it.
  For the same reason, the × is disabled on the open conversation while a turn is running.
- **Dev and demo stay local.** They keep the local-only delete.

`isOpenConversation` matches either id, and that also fixes the History highlight. The highlight
compared the row with the session id, which in token mode never matched.

**Measured.**
- **Server tests.** `rag_pipeline/tests/test_conversation_delete.py` has 15 tests over the fake
  store, which models analysed `owner_id` and `memory_id` and near-real-time deletes. All 15 fail
  on prototype `75df473`.
- **Mutations.** Each guard was removed in turn, and each removal fails at least one test:
  - no refresh: 1 test fails;
  - bare `memory_id`: 3 fail;
  - no trace delete: 4 fail;
  - default `allow_unowned`: 1 fails.
- **Client check.** `npm run check:conversations` has 15 checks. Against prototype's source it
  does not build, because neither export exists.
- **Browser.** Local mode cannot exercise token mode, so the browser check used a replica:
  - **What ran.** `api/server.py` ran in `AGENT_MODE=token` and verified a locally signed test
    JWT. The store was replaced in process by the test fake, with no `.env` read and no cluster
    reachable. The Vite dev page was proxied to it.
  - **Token mode in Chrome.** Each check ran in its own tab:
    - Cancel sends nothing.
    - Delete sends one `DELETE` (200), then one list, and the row is gone after a reload.
    - A forced server failure (500) leaves the row with the message under it.
    - Deleting the open conversation resets the chat.
    - A cache copy keyed `sess-…` with that `memoryId` is removed, and an unrelated record is kept.
  - **Dev mode.** The same gesture sends no request and removes only the local record.
  - **Not covered.** The real platform cookie and the prod cluster were not exercised.

**Not done here.** Two cases remain, both read from the code:
- **Other tabs.** Another tab still showing the deleted conversation keeps it until it next
  re-lists. If that tab sends a turn, the chat path's `get_or_create_memory` re-creates the
  document under the same owner. That path has no ownership check. The turn's PUT then passes,
  because the caller owns the new document.
- **A turn already in flight.** A turn in flight from another tab or device ends differently. Its
  `update_memory` fails on the missing document (logged, not raised). Its end-of-turn PUT is then
  refused 404 under the default `AGENT_TOKEN_STRICT=1`, but re-creates the conversation under
  `AGENT_TOKEN_STRICT=0`.

Closing either needs a server-side tombstone. Neither was observed. Both are closed in S9.14,
which also found that the first one reached across users.

### Stage S9.14 A deleted conversation stays deleted

*Branch `claude/delete-tombstone`, stacked on S9.13 (`claude/delete-conversation`, `bfa0b510`).*

S9.13 left two ways for a deleted conversation to come back, both read from the code: another
tab's next turn, and a turn already in flight. This stage measured them, closed them, and closed
a cross-user path found while measuring.

**Measured first.** The measurement drove `POST /agent/chat` in token mode with the model stubbed,
against the analysing fake store, under both `AGENT_TOKEN_STRICT` settings. Alice owns a
conversation with one turn, and Bob is a second signed-in user.

| Case, on `bfa0b510` | strict (default) | `STRICT=0` |
| --- | --- | --- |
| Bob, Alice's id as `memoryId` | 404 | 404 |
| Bob, Alice's id as `threadId` only | **200**: his agent got her history, his turn was appended to her conversation | same |
| After delete: a `memoryId` turn | 404 | **200**, re-created under the caller |
| After delete: a `threadId`-only turn | **200**, re-created | **200**, re-created |
| After delete: end-of-turn PUT | 404 | **200**, re-created |
| After delete: an in-flight turn's trace | **stored**, an orphan | stored, and Bob could read it |
| A normal first turn (`threadId` only, new id) | 200, owned | 200, owned |

AGENTS.md said `get_or_create_memory` verifies the owner. It does not, and it never needed to,
because the chat routes call `assert_owner` first. That call checked `memoryId`. The service
keys the turn's memory on `memoryId or threadId`, and the map UI sends every first turn with
`threadId` alone. So a turn naming someone else's conversation as its `threadId` skipped the
check, read the conversation into its own context, and wrote to it. Strict mode did not help:
strict changes what `assert_owner` does, and `assert_owner` never ran. This was not observed in
production. It needs the victim's id, which every answer prints.

**The chat edge** (`api/server.py`, `_assert_chat_memory_owner`) now checks the id the service
will use. When the turn has no `memoryId` and persistent memory is on, it checks the `threadId`
with a new `assert_owner(..., allow_missing=True)`. A missing document passes, because that is
every first turn. A document someone else owns does not. Without `allow_missing`, a missing id
reads as unowned and strict mode would refuse every first turn: one test pins that.

This check is a new store read on a path that never read at the edge before. Until now, a first
turn whose store was unreachable failed inside the service and fell back to in-process memory. So
when the check cannot read the store, the turn runs with persistent memory off, which is the same
fallback. The fallback is chosen at the edge, so the service never makes the read the check could
not make. A store that recovers mid-turn therefore cannot let an unchecked turn through. Refusing
instead would turn an outage into failed first turns.

**The tombstone** (`memory_module.delete_conversation`). The delete now overwrites the
conversation document with `{"deletedAt": <time>}` instead of removing it. Every re-creation path
above writes to the conversation's id, and each reads the id first. With the slot empty they
created a fresh document. With a tombstone there they meet a refusal:
- **`assert_owner`** raises `ConversationDeleted`, a `MemoryAccessDenied`, before the owner test,
  so every route answers 404, including to the owner. The owner's own stale tab is the likeliest
  caller.
- **`get_or_create_memory`, `update_memory` and `save_session_snapshot`** each refuse a tombstone
  as well. The edge is skipped by callers with no identity (dev, demo, the service key, or a
  local server pointed at the shared cluster), and it is passed by a turn that began before the
  delete.
- **`save_turn_trace`** skips the trace for a deleted parent, at the cost of one GET per turn. If
  that GET fails, it still tries the store.
- **`get_memory`** returns None for a tombstone, so readers see nothing there. The list needs no
  change: it filters on an owner and a snapshot, and a tombstone has neither.

**Alternatives considered:**
- **An in-process set of recently deleted ids** is smaller, but it is lost on restart and not
  shared across workers or containers. The in-flight case is exactly a second request, possibly
  served elsewhere.
- **A separate tombstone index** is a new index on the website's cluster. It is also a second
  write that can fail after the delete succeeded, which leaves exactly the open slot. Every check
  would then read two indexes.
- **A `deletedAt` field on the full document** keeps the content, which is not a delete.
- **Relying on strict mode** leaves the `threadId` path and the orphan trace open, per the table.

Overwriting in place is one write, it removes the content in the same operation, and it uses the
id itself as the lock.

**Not short-lived.** The tombstone is never reclaimed. An expiry would reopen the stale-tab case
for any tab left open past it. It would also need a sweeper, or lazy expiry in every reader, to
save a document smaller than the deletion's own log line: one timestamp, no owner, no content. A
conversation id is a random UUID that nothing legitimately reuses, so refusing it forever costs
nothing.

The overwrite waits for a refresh, for S9.13's reason. Until a refresh, search returns the
version that was there before, so the deleted conversation would come back in the immediate
re-list. The test fake's base class hid an unrefreshed write instead. That is right for a new
document and wrong for an overwrite: the tombstone would leave the list at once whether or not it
asked for a refresh, and the S9.13 refresh test would pass vacuously. The fake now keeps the
previous version searchable until a refresh.

**Measured after.** The same table, re-run, gives 404 for every Bob row and every after-delete
row, in both modes. The in-flight trace is not stored, and a first turn is still 200 and owned.

- **Tests.** There are 14 new or changed test functions, 16 cases:
  - 5 new in `rag_pipeline/tests/test_memory_ownership.py`;
  - 8 new and 1 changed in `rag_pipeline/tests/test_conversation_delete.py`, two of them
    parametrised over strict.

  Of the 16 cases, 15 fail on `bfa0b510`:
  - **Two fail for a weaker reason.** The strict variants of the `memoryId` turn and of the PUT
    fail there only because no tombstone is left. Their 404 already held under strict. They stay
    as guards.
  - **The outage test passes by design.** It guards against this stage's own edge read, so it
    cannot fail on code that has no such read. It does fail if the check refuses on a store error
    (500), and it fails if the check proceeds with persistence still on.
- **Mutations.** Each guard was removed in turn, and each removal fails at least one test:

  | Guard removed | Tests that fail |
  | --- | ---: |
  | edge check on `threadId` | 3 |
  | `allow_missing` | 2 |
  | `assert_owner` tombstone check | 2 |
  | snapshot guard | 2 |
  | trace guard | 1 |
  | `update_memory` guard | 2 |
  | `get_or_create_memory` guard | 1 |
  | `get_memory` hiding the tombstone | 1 |
  | the tombstone's refresh | 9 |
  | hard delete in place of the tombstone | 9 |

**Not done here:**
- **The VM's `AGENT_TOKEN_STRICT` setting** was not checked. The `threadId` path was open either
  way.
- **The update race.** `update_memory` reads, then writes. A delete landing between the two puts
  that one turn's history into the tombstone document, which stays hidden from every reader.
  Passing `if_seq_no` and `if_primary_term` from the read would close it.
- **Other state keyed by `threadId`.** The LangGraph checkpointer and the in-process session
  memory are both keyed by the client's `threadId`. When a turn sends its own `memoryId` with
  someone else's `threadId`, nothing checks the `threadId`. Whether that resumes the other user's
  agent thread was not measured. Measured and closed in S9.15: it did.
- **Files.** The S9.13 position is unchanged: deleting a conversation does not delete its files.

### Stage S9.15 Another user's threadId names none of your agent state

*Branch `claude/thread-owner-scope`, stacked on S9.14 (`claude/delete-tombstone`, `28294473`).*

S9.14 left one row unmeasured: state the agent keeps under the client's `threadId`. The chat
edge checks the conversation DOCUMENT, keyed by `memoryId or threadId`. A turn that sends its
own `memoryId` passes that check whatever `threadId` it sends, and the agent keeps everything
else between turns under the `threadId`. The map UI prints that id in every answer.

**Where `threadId` is a key**, read from the code before measuring:
- the peers' checkpointed threads, `child_thread_id(thread_id, "analysis" | "sup_search" |
  "code")` on the process-global `DEFAULT_CHECKPOINTER`;
- session memory, session files and the action ledger (`session_memory`);
- the sandbox workspace on disk (`child_thread_id(thread_id, "codeexec")`), which the code peer
  lists and runs in, and the Claude peer's CLI session directory (`"claudepeer"`);
- staged inputs and the QGIS session (`"code_qgis"`, `"analysis_qgis"`);
- the lineage graph, keyed by the file store's session, which the edge binds to the raw
  `threadId`.

The file store is not on the list. Its records carry `owner_id`, and every read checks it
(Stage 30), so its session stays the raw `threadId`.

**Measured first**, on `28294473`, token mode, strict, model stubbed. The stub does with the
thread id it is handed what the graph does: a real `create_agent` graph on the real
`DEFAULT_CHECKPOINTER` under the analysis child id, the workspace listing, the ledger read, and
`lineage.active()`. Alice ran two turns on T with an uploaded file. Bob ran one turn on his own
conversation, then sent `{memoryId: his own, threadId: T}`.

| Bob's turn received | `AGENT_PERSISTENT_MEMORY` on | off (or a store outage) |
| --- | --- | --- |
| edge | **200** | **200** for a `threadId`-only turn: no document to check |
| analysis peer's checkpointed messages | **both of Alice's questions, her file id and filename** | same |
| session file ids in his input | **her file id** (the name was withheld: the file store refused the record) | same |
| sandbox workspace | **her `alice_result.csv`** | same |
| action ledger | **her rows** | same |
| lineage graph | **her source node** | same |
| chat history | his own | **her questions and answers** |

Her file's content was not reachable: `get_file_record` refused it. Her workspace was, because
the sandbox mounts the directory, and a workspace file has no owner record.

**Two fixes considered.**
- **Check the `threadId` at the edge too**, or require it to equal `memoryId`. This only works
  where a document exists to check. With persistence off, or during a store outage (which falls
  back to it), there is none, and session memory is then the turn's only history. Distinct
  `threadId`/`memoryId` pairs, which the API docs show, would have no owner record anywhere.
- **Scope the key to the caller.** The agent's key is the client's id plus a digest of the
  signed-in user. Two users who send the same id get two keys, in every mode, with no registry
  and no store read. **Chosen.**

**The change.**
- **`agent_runtime/thread_scope.py`**: `scoped(id)` returns `<id>@u-<16 hex of sha256(user
  id)>`, and `unscoped` inverts it. A digest, not the id: platform ids are URLs, and the key ends
  up in directory names and log lines. With nobody signed in (dev, demo, the service key) the key
  is the client's id, unchanged. An unsigned id that already carries a scope is scoped again
  (`@u-anon`), so a service-key caller cannot reach a user's state by spelling out its key.
- **The chat service scopes once, where the id enters the agent.** `run_agent_chat` and
  `stream_agent_chat_events` hand the scoped key to the graph and to session memory and files.
  Every child id, workspace, ledger row and staged input below that inherits the scope, with no
  change at those sites. Scoping at each consumer instead was rejected: a missed or future
  consumer would be unscoped, silently.
- **The client never sees the key.** The map UI adopts a `thread_id` from ANY event as the
  conversation id (`agentClient.ts`). A scoped key reaching it would come back as the next
  `threadId` and be scoped twice. `_for_client` translates `data.thread_id` in the graph's status
  and completed events, which are the only events that carry one. The response, the
  `agent_chat_started` status and the stored trace keep the client's id.
- **A signed-in turn with no id gets one from the service.** The graph generates
  `auto-thread-<uuid>` when given none. That id would be unscoped, and the next turn, sending it
  back, would be scoped and find nothing of the first.
- **Lineage** scopes its key itself (`lineage._conversation`). Its key is the file store's
  session, and the edge binds that to the raw id. It reads the identity ContextVar, as the file
  store's owner checks in the same tool code already do.
- **`llm_usage` records** keep the client's conversation id as their `session`.

**At deploy.** Keys change for signed-in conversations started before it. The checkpointer,
session memory and lineage are in-process, so a restart drops them anyway. Workspaces and Claude
peer directories are on disk: an older conversation's next code run starts in an empty
workspace, and its old directory expires on the 72-hour sweep. Files in the file store are
unaffected.

**Measured after.** The same turns: Bob's agent ran under `T@u-<his digest>`. His peer saw only
his own question, and the workspace, ledger, lineage, session files and history held nothing of
Alice's, in both persistence modes. Alice's second turn still saw all of her first.

- **Tests.** `rag_pipeline/tests/test_thread_scope.py` has 9 functions, 11 cases. 6 fail on
  `28294473`:
  - Bob's own `memoryId` with Alice's `threadId`;
  - a `threadId`-only turn with persistence off, and during a store outage;
  - Bob's turn leaving nothing in Alice's state;
  - the service key spelling out a scoped key;
  - the client never seeing the scoped key, driven through the real `graph_runtime` stream with
    only the orchestrator graph stubbed.

  5 pass on the base by design, as guards:
  - Alice keeping her own conversation (2 cases);
  - an unsigned caller's key being unchanged;
  - a signed-in turn with no id keeping its state on the next turn, which guards this stage's own
    generated id;
  - the key's unit test.
- **Mutations.** Each part was removed in turn, against `test_thread_scope.py`,
  `test_conversation_delete.py` and `test_memory_ownership.py`:

  | Part removed | Tests that fail |
  | --- | ---: |
  | the service scoping the key | 6 |
  | lineage scoping its own key | 4 |
  | re-scoping an unsigned scoped id | 2 |
  | translating the key back for the client | 1 |
  | the service generating a signed-in turn's id | 1 |

  The `llm_usage` unscoping has no test: it changes a diagnostic field only.
- **Full suites.** `rag_pipeline/tests` + `tests`, offline: 4361 passed and 1 failed, against
  4350 passed and 1 failed on `28294473`. The one failure on both is
  `test_the_installed_networkx_matches_the_pin`, the Mac environment against the image pin.

**Not done here:**
- **Measured with the graph stubbed, not live.** The stub calls the same helpers with the id it
  is handed, at the call sites listed above. A consumer that reads the request's raw id some
  other way would not be covered. None was found.
- **`AGENT_PERSISTENT_MEMORY=0` in token mode refuses a `memoryId` turn** (404), because no
  document exists to own. The map UI does not send one in that mode (the response carries no
  `memoryId`), so this was not changed.
- **Delete does not clear in-process or workspace state** for the conversation. It is now
  reachable only by its owner, and it expires.
- **Deployment.** Not merged, not deployed.


---

## Stage 10 — Removing the second path {#stage-10}

*Branch `claude/evidence-summary`. Removes what stages 2 and 3 left behind.*

Two orchestration paths existed from `665db95` (stage 5.4) onward: the supervisor, and the
agents-as-tools arm it replaced, kept behind `AGENT_SUPERVISOR=0` and a per-request
`useSupervisor: false`. A third remained inside the tool layer: `tool_strategy="full_pipeline"`,
a single `rag_tool` wrapping the whole stage-1 pipeline.

Both are now gone. The reason is that neither was a fallback any more.

### Stage S10.1 The measurement

`agent_runtime/legacy/` had not been touched since **2026-06-25** — while `agent_runtime/supervisor/`
was being changed the same week this was written. In that gap it acquired none of:

| | legacy arm | supervisor |
|---|---|---|
| `map_layer` delivery (stage 6.1) | ✗ | ✓ |
| the action ledger (stage 7.1) | ✗ | ✓ |
| terrain / DEM tools (stage 7.8) | ✗ | ✓ |
| the capability registry (stage 8.2) | ✗ | ✓ |
| the evidence summary (stage 8.1) | ✗ | ✓ |
| the grounding gate (stage 7.4) | ✗ | ✓ |

And it could not have caught up by accident. `collect_tools` in `tool_policy.py` binds six
factories — granular, file, MCP, quality, rag, skills. The terrain, rs-embed, overlay, aggregate,
temporal, spatial-stats and admin-boundary toolsets are **built directly in the supervisor's peer
builders**, so the legacy arm could not reach roughly half the current tool surface even in
principle. That is the same registered-≠-reachable split that made `list_conversation_files`
invisible in stage 7.9.

So `AGENT_SUPERVISOR=0` did not degrade the agent. It produced a **June 2026 agent**: no layers on
the map, no cross-turn tool memory, no elevation, no grounding gate. For a product whose defining
claim is that analyses land as map layers, that is not a fallback — it is a different and much
worse product, and it would have presented as catastrophic breakage rather than as a mode.

A flag that silently rewinds the system by three months is worse than no flag, because someone
eventually sets it while debugging something else.

### Stage S10.2 What was removed

- `agent_runtime/legacy/` — 792 lines across `orchestration.py`, `graph_nodes.py`, `builders.py`
  and `prompts.py`, including a second full prompt set.
- The `AGENT_SUPERVISOR` env switch and `is_supervisor_enabled()`.
- The `useSupervisor` / `use_supervisor` **request field** — an API change, noted below.
- `tool_strategy="full_pipeline"`, `agent_runtime/langchain_tool.py` and
  `make_langchain_rag_tool`. The granular tools are its superset, and a strategy that bypasses
  them also bypasses everything built on them since.
- `run_code_agent_query` and `agent_runtime/graph_nodes.py`. This one followed rather than being
  chosen: it *is* the agents-as-tools shape — a CodeAgent with SearchAgent bound as a tool — and
  its implementation lived in the deleted package. It was reachable only from a CLI flag.

### Stage S10.3 What was kept, and why

- **The strategy registry**, now with one entry. It is what made the two paths independent, and
  it is the seam a genuine second path would use again. Deleting the shape as well would save a
  file and cost the next fork.
- **`rag_pipeline.pipeline.run_pipeline` and `POST /query`.** These share a name with the removed
  `full_pipeline` strategy and are a different thing: a separate HTTP product surface from stage
  1, still served by `api/server.py`, not an agent arm. Removing an endpoint the platform may
  call is not this change's business.

### Stage S10.4 What happened to the tests

Deleting a path deletes the tests that pin it, which is where the real care was needed:

- **Deleted**, subject gone: the `AGENT_SUPERVISOR` flag-parsing test, the per-request
  `use_supervisor=False` override test, and two tests of `make_search_agent_evidence_tool`.
- **Replaced**: those two covered dedup and failure handling. Dedup is already covered on the
  supervisor arm; failure handling was **not**, so it became a new test — a throwing search peer
  must cost its own result, not the whole turn including evidence already gathered.
- **Repointed**: the response and stream contract tests stubbed the legacy arm and pinned
  `AGENT_SUPERVISOR=0`. They now stub `run_supervisor` — deliberately **below**
  `run_supervisor_orchestration`, because that wrapper emits the orchestrate node lifecycle pair
  one of them asserts on, and stubbing in its place would have quietly deleted the thing under
  test. The contract itself did not change, which is the point: the shape a client sees should
  survive the graph behind it being replaced.
- **Rewritten**: a test asserting the legacy arm keeps the string "Orchestrator agent started"
  *"because there it is accurate"* now asserts no module claims it at all. It scans string
  constants through the AST rather than grepping text — the comment in
  `supervisor/orchestration.py` recording why the string was renamed contains the phrase, and a
  text-shaped test fails on the explanation for its own existence.

### Stage S10.5 The API change

`useSupervisor` was a documented field on `POST /agent/chat` and `/agent/chat/stream`. It is gone
from the request contract and the Swagger docs. A caller still sending it is now ignored rather
than honoured — which is the quiet direction to fail, and worth knowing if anything outside this
repo sends it.

`tool_strategy` still exists and still accepts `"granular"`. `"full_pipeline"` now **raises**
naming what changed, rather than silently resolving to granular: a stale caller should find out.

### Stage S10.6 What is not recorded

`3b7e181` built per-request architecture switching *"because otherwise the two architectures could
only be compared by restarting the deployment between arms"*, and the same mechanism existed here.
**No commit records a measured supervisor-vs-legacy comparison.** If one was run outside the repo,
its result is gone — which is the argument of this document, applied to its own final stage.


## What is deployed

| | state |
|---|---|
| `prototype` through `9e35950` | live; the base both branches were cut from |
| `claude/evidence-summary` through `8fe0dcb` | live on the dev VM |
| `claude/evidence-summary` `25c3e1e`, `aaac2c3` | **not deployed** |
| `claude/jwt-identity` (all 10) | **not deployed**; token mode has never run outside a test |

Neither branch is merged, and the VM can only run one at a time.

---

## Known gaps in this record

- **Reasons that were never written down are gone.** Stages 0–2 have many: the deletion of the
  declarative router, the orphaning of `search_agents.py`, the prompt downgrade at `0e0435d`, the
  `top_k` 8→100 change, why branch B was started or discarded. Reading the diff does not recover
  them. This is the whole argument for the rule below.
- **Part of the system is not in this repo.** The rs-embed service's webapp half was vendored at
  `096efbf` because upstream `.gitignore`s `examples/**` — *"It existed only on the VM."* Other
  commits flag further service-side halves still untracked.
- **Two mislabelled commits.** `91b6f4b` ("Add docker-out-of-docker") contains only file renames;
  the actual work is in `af1ead0`. `8dc7f25` ("Add prototype MCP") contains no MCP change.
- **`analyze` vs `code` is unsettled.** They share 14 of 18 toolsets including the sandbox, so the
  toolset does not distinguish them; what does is that `AGENT_CODE_PEER` can swap the code peer
  for an external CLI runtime. Measured: *"7 of 7 turns reported peer=analysis"*. No commit
  resolves whether the split should remain.
- **A capability taxonomy was added and never consumed** (`722e4ed`, stage 4.4).
- `175fed8` ("Lower-case the rs-embed demo tab") has **no reason recorded at all**.

---

## Adding to this document

**Every architectural change is documented here with its reason, in the same commit that makes
it.** This is a project rule, recorded in `AGENTS.md`. It exists because the alternative was
tried: this document was reconstructed by five parallel agents reading 408 commits, and they could
recover only the reasons somebody had happened to write down.

A **stage** is a coherent shift, not a commit. Thirty commits and one structural change is one
entry. A new change either extends the last stage or opens a new one — it should not require
restructuring what is already here.

An entry needs:

- **The reason, and the measurement with it.** *"266 s and 16 iterations"*, *"141 parameters
  across 62 of 80 tools"*, *"four calls before one worked"*. A reason without its number is an
  opinion. Every strong entry above has a number; every weak one does not.
- **Why the first attempt was wrong**, when a change revises an earlier one. Two examples are
  marked *"Revised during the work"* above, and in both the correction is more instructive than
  the change.
- **"Reason not recorded"** where it genuinely is not. An honest gap beats a plausible
  reconstruction, which is indistinguishable from fact once written down.
- **Prompt revisions and tool signatures count as architectural.** The supervisor's capability
  paragraph drifted behind its peers until a DEM request became a knowledge-base search. A prompt
  is part of the architecture, not commentary on it.

The same drift is what `docs/spatial-toolkit.html` (the capability atlas) exists to prevent, and
it has fallen behind twice.

---

## Stage 11 — Where state lives, and who decides {#stage-11}

Stage 9 gave the agent an identity. This stage is about everything that identity writes to, and
it began because a feature would not start: `chat_traces` (the raw-trace store, S9.6) could not
allocate a shard. Chasing that found the agent talking to a cluster the rest of the platform had
left behind.

### Stage S11.1 The tier owns the cluster, the credential and the index

`PLATFORM_TIER` already existed to stop half-switched states — *"two pointing at dev, one left on
prod, and a verification that fails for a reason nobody can see"*. It named the frontend and
backend. It did not name the **search cluster**, so when dev's OpenSearch moved hosts,
`OPENSEARCH_NODE` stayed pinned to the old one. Nothing failed: the old host kept answering and
kept accepting writes, and the agent went on reading and writing a machine nobody maintained.

The cluster is now the fourth thing a tier names, and three refinements followed from using it:

* **The credential follows the host, not the tier.** Found by testing what a *restart* would do,
  not by a test failing: during the migration `OPENSEARCH_NODE` pinned the old host while the tier
  supplied the new host's credential, leaving the deployment one `docker compose up` from a 401
  that would have stopped conversations saving. A credential must never be paired with a host it
  does not belong to.
* **Any setting can be tiered** (`tiered_env`), because dev and prod disagree about index names
  too. Precedence here is the *reverse* of the URL rule, deliberately: for a URL the tier supplies
  a value and the explicit variable overrides it, but for a credential or an index the tier
  supplies no value at all — secrets and deployment names are not in this repository — so the
  tiered name is simply the more specific one.
* **`SEARCH_TIER` splits from `PLATFORM_TIER`**, because which platform mints your tokens and
  which corpus you search are different questions. Running the dev platform against the prod
  knowledge base is ordinary, and it used to mean editing index names by hand.

Disagreement is now said out loud at boot rather than obeyed in silence — the failure mode was
never the wrong value, it was the wrong value applied quietly.

### Stage S11.2 A write path that failed silently for four days

On 2026-09-22 the old cluster crossed the 95% flood-stage watermark and OpenSearch set
`read_only_allow_delete` on `chat_memory`. **Reads kept working.** Turns streamed complete
answers, the history list rendered the old conversations, and every new one was lost. The only
trace was one `429 cluster_block_exception` per turn, caught on purpose so that a storage failure
never costs someone their answer.

That deliberate catch is right, and it is also what made this invisible. Four days of
conversations went missing before anyone asked a question that happened to surface it.

The fix was the migration the tier work had already made possible: 1,274 documents copied to the
new cluster with ids preserved (`memoryId` *is* the `_id`), verified for the `owner_id.keyword`
subfield the list query depends on, then `OPENSEARCH_NODE` removed so the tier supplies the host.
Copy first, switch second — the destination's `chat_memory` was empty, and flipping first would
have emptied the history UI.

**The lesson is not about disk.** A write path that fails while the read path succeeds is
indistinguishable from a working system from the outside: no error reached a user, a log anyone
watched, or the health check. If a storage failure is survivable by design, it has to be *visible*
by design too — a `warning` event to the client, or a health check that attempts a write, would
have turned four silent days into a first-turn complaint.

### Stage S11.3 Two more places a hidden control left a stale value

* **The model.** Demo mode had always *forced* its model, with the reason written down: the
  settings panel is the only control that can change it, demo hides it, so a value left in a
  returning visitor's `localStorage` pins them to a model they can neither see nor change. Token
  mode hides the same panel and had no such guard — so browsers kept asking for `gpt-oss:120b`
  after the deployment moved to `gpt-5.6-luna`. The condition is now *the panel is hidden*, not
  *this is demo*. The two still differ in what replaces the choice: demo names a model, token mode
  passes `None` so the deployment's own default applies.
* **Sign-in.** Someone sent from the agent to sign in landed on the platform's `/user-profile`,
  having lost what they were doing. The platform's `/auth/login` already accepted
  `redirect-domain-id` and `redirect-path`; the id is a key into the frontend's
  `redirect-whitelist.json`, not a URL, so only hosts that file names can be targets. Off until
  `PLATFORM_REDIRECT_DOMAIN_ID` is set, and an unrecognised id degrades at the far end to exactly
  the old behaviour rather than breaking sign-in.

### Stage S11.4 What this stage did not fix

The agent hung for three days and nothing noticed. It stayed `Up`, so `restart: unless-stopped`
never fired; gunicorn's `--timeout 600` does not kill a threaded worker whose threads are stuck in
I/O; and the health check failed **2,092 consecutive times** while taking no action. One worker
with four threads means four hung calls is the whole service.

The LLM client still sends no request timeout, which is the most likely way those threads were
consumed — though that remains unproven, because the container was force-recreated before its logs
were captured. Both the timeout and something that acts on a failing health check are open.

---

## Stage 12 — Staying up, and keeping the evidence {#stage-12}

Stage S11.4 ended with two things open: an LLM request timeout, and *something that acts on a
failing health check*. This stage closes the second, and closes the reason the first is still
unproven — the evidence was thrown away.

### Stage S12.1 The signal existed; nothing was listening

The three-day hang was not a monitoring gap. Docker knew: the container reported
`Up 3 days (unhealthy)` with a failing streak of 2,092. Every layer that could have acted had a
reason not to.

* `restart: unless-stopped` restarts a container that **exits**. A wedged container never exits.
* gunicorn's `--timeout 600` kills a worker stuck in a **request**, not one whose threads are
  stuck in I/O. With `WEB_CONCURRENCY=1 --threads 4`, four hung calls are the whole service.
* Docker records health status and takes no action on it. That is deliberate; acting is
  somebody else's job, and nobody was doing it.

`deploy/agent-watchdog.sh` is that somebody: a systemd timer on the host, every minute, reading
`.State.Health` for each watched container. Host-side rather than a sidecar because the obvious
alternative — an autoheal container — wants the Docker socket, and adding a second image with
root-equivalent control of the daemon to a public repo buys nothing a 200-line shell script
does not.

Two numbers carry the design:

* **Ten minutes of continuous failure before acting.** A streaming turn can hold a worker thread
  for minutes, so with four threads a genuinely healthy agent under load can look unresponsive.
  Restarting then would kill live turns to fix nothing. Ten minutes is pathological; two is a
  busy afternoon. The threshold is computed from the container's *own* configured interval
  (read as `{{json .Config.Healthcheck.Interval}}` — the plain form renders a Go duration as
  `"30s"`, which is not arithmetic, and the first version of this script died on exactly that),
  so changing the interval in compose does not silently change the threshold.
* **Three restarts per hour, then stop.** If restarting did not fix it, restarting again will
  not either. Past the budget the watchdog refuses and says so loudly, leaving the service down
  for a human. A service that is down and loud beats one that is restarting every ten minutes
  and silent.

It deliberately does **not** restart on a dependency outage. The container health check is a
liveness probe — "can this process still answer?" — and that is the only question whose answer
is "restart me". If OpenSearch or the LLM upstream is down the agent still answers `/health`,
and the watchdog stays out of the way, because a restart loop against somebody else's outage is
worse than the outage.

### Stage S12.2 Capture before restart

The rule that shapes the script, and the one that came from getting it wrong: **restarting a
hung service destroys the only copy of why it hung.**

When the hang was found, the recovery was `docker compose up -d --force-recreate`. That deleted
the container, and its logs went with it. Nobody ever ran `docker logs agent-api > hang.log`. So
the most likely cause — an LLM call with no timeout consuming all four threads — is still a
hypothesis rather than a finding, and will stay one.

The watchdog therefore captures first and restarts second, into
`/var/log/iguide-agent/incidents/<utc>-<container>-<reason>/`: full `inspect`, the health log,
20,000 lines of container output, the host-side process table, `docker stats`, host disk and
memory, the kernel ring buffer, and six hours of this container's journal. Then it restarts —
with `docker restart`, never `up --force-recreate`, because the first keeps the container and
its log history and the second is precisely what destroyed them.

`py-spy` is installed in the image for the one artefact that says *where* it is stuck rather
than *that* it is: a Python stack for every thread, read from outside the process. That matters
specifically here, because a process wedged holding the GIL cannot run its own signal handlers,
so it cannot be asked to dump its own state — it has to be read. `cap_add: [SYS_PTRACE]` makes
that deterministic, which is negligible beside the Docker socket the container already mounts.
When py-spy is absent the bundle records that fact instead of failing, so the watchdog works
against an image that predates it.

### Stage S12.3 Logs that outlive the container

Container logs were on the default `json-file` driver, which stores them inside the container's
own directory. `docker rm` deletes them — and every deploy runs `up -d --build`, which recreates.
So the system's log history was, structurally, never older than the last deploy.

All four services now use the `journald` driver. The host journal is persistent here
(`/var/log/journal` exists), independent of container lifetime, and indexed by container name:

```
journalctl CONTAINER_NAME=agent-api --since "2 days ago"
```

`docker logs` still works. Two settings in `deploy/install-watchdog.sh` make it trustworthy
rather than nominal. `Storage=persistent` is set explicitly, because the default `auto` keeps
logs only if `/var/log/journal` already exists — a reinstalled host would silently fall back to
a memory-only journal that dies on reboot. And `LogRateLimitIntervalSec=0` on `docker.service`
removes journald's per-unit rate limit, which would otherwise apply to every container at once:
a failing service is exactly when logging bursts, and exactly when dropped lines cost most.
Volume is bounded by size instead — `SystemMaxUse=3G`, `SystemKeepFree=5G` — which is the right
axis, and keeps container logging from growing into the kind of disk pressure that took an
OpenSearch cluster read-only at 95%.

### Stage S12.4 The health check now reads the answer

Every health check was `requests.get(url, timeout=5)` with the result discarded. `requests` does
not raise on a 500, so a service answering nothing but errors passed. The probe detected total
unresponsiveness and nothing else. It now calls `.raise_for_status()`. (`mcp-server` used
`urllib.request.urlopen`, which already raises on non-2xx, and needed no change.)

### Stage S12.5 In the same change, unrelated: the badge, and why prod is still not an option

The header's role chip is gone. It was the one account state with nothing to do about it — the
person already knows who they are — while putting their role on screen permanently, in every
screen share and screenshot. `AccountBadge` now renders only when the state needs action: *Sign
in* when signed out, *No access* when signed in and refused, nothing at all when working.
`accountNeedsAttention()` is exported so the platform-variant header can restore its decorative
avatar in that empty space rather than losing it.

Switching the deployment to `PLATFORM_TIER=prod` was investigated and **rejected**, with the
measurements recorded in the tier table itself. Both halves fail, and both fail quietly:

* **Memory.** Prod's cluster (149.165.155.195) is at 95.5% disk, past the flood-stage watermark,
  with 914 indices carrying `read_only_allow_delete`; an index creation times out. Reads still
  succeed, so search would keep working while every conversation silently failed to save. Only
  3.7 GB of that 55.3 GB is OpenSearch — the rest is something else on the box, so it is not a
  problem this repository can fix by deleting indices.
* **Token.** Only partly, and the halves are easy to get backwards. Identity *verification* is
  server-to-server, so CORS never applies and prod would verify fine. The browser's *refresh* is
  blocked: prod answers a preflight from `agent.i-guide.io` with
  `Access-Control-Allow-Origin: https://platform.i-guide.io`. Sign-in would succeed and the
  session would die five minutes later at the first refusal — an expiry, not an error.

Prod's OpenSearch host is deliberately still empty in `_TIERS` rather than filled in with the
now-known address, so `PLATFORM_TIER=prod` fails loudly and demands an explicit
`OPENSEARCH_NODE` instead of quietly writing nowhere.

### Stage S12.6 What this stage did not fix

The LLM client still has no request timeout, so the failure this watchdog now recovers from can
still happen — recovery in ten minutes instead of three days is the improvement, not prevention.
The next hang will produce a thread-stack bundle, which is what the timeout work needs to stop
being guesswork.

`opensearch_credentials()` has a live trap that was found but not fixed, because nothing is
currently on that path: an explicit `OPENSEARCH_NODE` that disagrees with the tier falls back to
the **untiered** credential, and that pair returns 401 against the dev cluster. Anyone pinning a
node across tiers gets a cluster that authenticates for reads at boot and stops saving
conversations. The credential should select by *which tier owns the host being used*, not by
"does this host match my tier, yes or no".

### Stage S12.7 What the tier owns, and what quietly did not move

The switch to prod exposed one fault three times in an afternoon: **a value the platform sets
per tier, stored anywhere other than the tier table, does not move when the tier does.** Each
instance failed silently, and each looked like a different bug.

| value | where it lived | what the switch did |
| --- | --- | --- |
| OpenSearch host | table, but PROD's entry empty | refused to start — the only one that failed LOUDLY, by design |
| access-cookie name | `JWT_ACCESS_TOKEN_NAME` in `.env` | kept reading a cookie prod never sets; every signed-in visitor told to sign in |
| redirect-domain-id | `PLATFORM_REDIRECT_DOMAIN_ID` in `.env` | carried dev's `006` to prod, which numbers this agent `003`; sign-in stopped returning here |

The cookie name compounded it: prod is **not** the suffix-less form. The platform suffixes both
tiers — a browser signed in to prod holds `jwt-access-token-prod` beside dev's
`jwt-access-token-dev` — and `consistency_warning()` missed it because it only asked whether the
name ended in `-dev`. A check that recognises one specific wrong answer certifies every other
wrong answer as correct; it now requires the tier's own suffix, so it is closed rather than open.

The redirect id is now in `_TIERS` alongside the backend, frontend and cluster, with
`PLATFORM_REDIRECT_DOMAIN_ID` still winning when explicitly set. Its failure mode is the reason
it had to move rather than just be corrected: an unknown id is **not** an error at the far end —
the frontend logs it and falls back to the profile page — so sign-in keeps working and merely
stops coming back, and the only signal is a person noticing they landed somewhere else.

The general rule this leaves: when adding anything the platform assigns per tier, put it in
`_TIERS` and give it a resolver with the same precedence as the rest (explicit env wins, table
is the default). An env var holding a per-tier value is a switch someone has to remember, and
the evidence of one afternoon is that they will not.

Still true and not fixed by any of this: prod's OpenSearch host is deliberately absent from the
table, so this deployment names its cluster in `OPENSEARCH_NODE`. Filling it in needs the
credential-selection fix in S12.6 first.

### Stage S12.8 The fifth value kept outside the tier rule: the agent search client's credential

S12.7's rule is that *a value the platform sets per tier, stored anywhere other than the tier
table, does not move when the tier does*. S12.7 lists three instances. The fourth is on the
extraction path, `agent_kb._os_client`, which `claude/extraction-integration` moves. The fifth
was found on 2026-10-01 at `5ae6d92`, in the deployed container's copy as well as the
repository's, and it is in the platform search itself: `rag_pipeline/search/agents.py`'s
`_os_client` resolved `OPENSEARCH_NODE` through the tier rule and `OPENSEARCH_USERNAME` /
`OPENSEARCH_PASSWORD` bare. **A tiered host with the untiered credential.** The three clients
beside it (`keyword.py`, `semantic.py`, `spatial.py`) resolve all three names through
`search/utils.getenv`, `<NAME>_<SEARCH_TIER>` first, and `agents.py`'s own `_getenv` already
delegated to that helper. It was used for one of the three names.

Why nothing failed: the bare pair **is** prod's. Reproduced inside the deployed container,
`SEARCH_TIER=prod` resolves the node to prod's cluster (`149.165.155.195`) and the bare pair
authenticates there. The same pair returned 401 against the dev cluster on 2026-09-22, so
`SEARCH_TIER=dev` would send prod's password to dev's cluster, and the agent search would fail
with a 401 that reads as a network problem. It is the trap S12.6 records for
`opensearch_credentials()`, reached by another path. Latent, not live: the deployment searches
prod.

The fix is the two lines `keyword.py` already had. `claude/extraction-integration` makes the
same change to `agents.py`, byte for byte including its comment, so the two branches merge
cleanly there. No resolver was added. That branch introduces `platform_endpoints.search_cluster()`,
returning `(node, user, pwd)` under a credential-follows-host rule, and a second resolver here
would be a second answer to the same question for it to unpick. When it lands, the four search
clients (`agents.py`, `keyword.py`, `semantic.py`, `spatial.py`) share one shape and can move
onto it together.

Pinned by `rag_pipeline/tests/test_search_tier_credential.py` (seven tests; the suite goes from
1645 to 1652 passed, 4 skipped before and after):

- The client built under `SEARCH_TIER=dev`, with the `_DEV` triple beside a different bare
  triple, carries the DEV pair. It is recorded where `agents.py` binds `OpenSearch`, and checked
  once more through the `Authorization` header the real client would send. Three more
  configurations pin the precedence: bare names alone, `SEARCH_TIER=dev` under
  `PLATFORM_TIER=prod` (the pair follows the SEARCH tier), and prod beside the bare triple.
  Assertions name hosts and pairs by where they came from (dev, prod, bare), never by value.
- The drift guard: no module under `rag_pipeline/search/` or `extractors/emitters/` reads the
  three names bare (`os.getenv`, `os.environ`). It carries two named carve-outs, `agent_kb.py`
  and `opensearch_emitter.py`, which `claude/extraction-integration` moves onto
  `search_cluster()`. Each carve-out expires itself: the test fails the moment its file stops
  reading the bare names, so the list cannot go stale.
- `@lru_cache(maxsize=1)` is on `_os_client` and not on `_os_index`, the settings helper beside
  it. On the sibling branch an anchored edit here moved the decorator onto a settings helper,
  caching a setting; targeted runs passed and the full suite caught it. Pinned so the next edit
  near it fails by name.

Not changed by this: with a tiered node and **no** tiered pair, `tiered_env` still falls back to
the bare pair, per variable. All four search clients share that rule now. `search_cluster()`'s
credential-follows-host rule is its replacement once they call it, and that is the sibling
branch's change, so it is not asserted here either way.

### Stage S12.9 What the image carries, and what quietly did not ship

S12.7's fault has a packaging twin: **a directory the runtime reads, named anywhere other than
the Dockerfile's copy list, does not reach the container.** `agent_runtime/skills.py` discovers
skill bundles under `REPO_ROOT/skills` and `REPO_ROOT/.agents/skills`, and `REPO_ROOT` is `/app`
in the image. `rag_pipeline/Dockerfile` builds `/app` from an explicit list of `COPY`
instructions, one package added each time one was needed, and no version of it on `prototype`
has copied either skill root since skills landed on 2026-05-06 (`d51cd25`): 148 days. Discovery
skips a root that does not exist, by design, so the registry degraded to empty and nothing said
so.

| image | `/app/skills` | `/app/.agents/skills` | `SkillRegistry.discover()` |
| --- | --- | --- | --- |
| deployed `agent-api`, measured 2026-10-01 | absent | absent | 0 skills |
| `prototype` @ `5ae6d92`, built locally | absent | absent | 0 skills, 0 errors |
| the same commit with this change | 2 skills | 1 skill | 3 skills, 0 errors |

The deployed agents did not have skill tools that returned nothing; they had no skill tools.
`make_skill_tools()` returns an empty list for an empty registry, so `list_available_skills` and
`load_skill` were never offered, and `available_skills` was `[]` in every response and in the
stream's `initialized` event. The image now copies both roots, and all three skills load in it as
the image's non-root user.

**The first fix was partial.** `f8f99ef` on `backend_swap` (2026-08-13) copied `.agents/` alone:
one skill of three, with `/app/skills`, the first root, still missing. The test it added passed,
because it asked whether *any* root was copied. That is S12.7's lesson again: a check that
recognises one wrong answer (no root) certifies another (one root of two). The commit is still on
`backend_swap` and in `claude/extraction-integration`'s merge `b911191`; whichever branch meets
this change should keep both `COPY` lines and drop that test.

The guard is `rag_pipeline/tests/test_image_skill_roots.py`. It builds the part of `/app` that
holds the skill roots in a temporary directory by the Dockerfile's own rules (`WORKDIR`, each
`COPY` of the last stage, then `.dockerignore`), plants a skill in each root, and runs the real
discovery with no explicit roots, as every production caller does. Eleven cases check that it
rejects the ways a root can be lost, the partial fix among them. It reads text, so it does not
replace building the image, but it fails on a checkout before anyone builds one.

`.dockerignore` was checked, not assumed. Its `*.md` reads as though it drops every `SKILL.md`,
but Docker anchors patterns at the context root, so it drops only the root's own markdown. The
test's matcher was cross-checked against a real build of this context: of 390 paths on disk it
predicted exactly the 365 that Docker sent.

`AGENT_SKILL_PATHS` appends roots after the defaults; it does not replace them. A deployment that
points it at a writable volume for generated skills (`backend_swap` uses
`/app/agent_chat_files/skills`) keeps the baked-in ones: the built image found four skills with a
third root mounted, and a test pins the order.

Two of the three skills deserve a look before this is deployed, because deploying it is what
puts them in front of the model. `example-skill` is a stub whose description says it exists to
verify skill loading. `ai-agent-for-chicago-crime-analysis` names `mcp_run_nbwf_d01e717421c1b0ff`
as its tool, and no such tool exists on `prototype`. `allowed-tools` is advisory, so loading that
skill tells the agent to call a tool it does not have; nothing blocks it.

The rule this leaves, beside S12.7's: **anything the runtime reads relative to `REPO_ROOT` is a
deployment input, and the copy list is where it has to be named.** The other repository-root
paths in the copied packages are import paths, `.env` files the image leaves out on purpose, a
boundary for user-supplied notebook paths, and the skill emitter's output directory. One is a
real gap and is not fixed here: `/agent/dashboard` serves `examples/agent_chat_stream_demo.html`,
and `examples/` is not in the image either.

### Stage S12.10 The page `/agent/dashboard` serves

The skill-roots fix (S12.9 in I-GUIDE/iguide-ai#31, open at the time of writing) ended by naming
one more gap of its class: `/agent/dashboard` serves `examples/agent_chat_stream_demo.html`,
which `api/server.py` reads relative to the repository root, and no revision of
`rag_pipeline/Dockerfile` on any branch has copied `examples/`. The Dockerfile has built `/app`
from an explicit list since it was created (`1c78e59`, 2025-12-14), and the route landed into it
(`7f71a90`, 2026-05-07). Every image built in the 148 days since answers the route with a 500.

| where | `GET /agent/dashboard`, 2026-10-02 |
| --- | --- |
| `https://agent.i-guide.io` (production) | 500, Flask's default 265-byte page; `/health` 200 at the same time |
| `prototype` @ `5ae6d92`, built locally, under the image's own gunicorn `CMD` | 500; one ERROR traceback per request, `FileNotFoundError: ... '/app/examples/agent_chat_stream_demo.html'` |
| the same commit with this change | 200, `text/html`, byte-identical to the checkout's file |

**Revised during the work: the first decision was the opposite.** The task allowed either
answer, copy the page in or make the route answer 404 cleanly, and `prototype` on its own
pointed to the second. README.md, AGENTS.md and `docs/` never mention the route. Its docstring
calls it "the local streaming agent dashboard". And `CORS(app)` lets the page reach the live
agent from `file://` anyway: a preflight from `Origin: null` was allowed, `x-api-key` included.
A 404 version was written and tested, and the suite passed with it (1647 passed). It was
withdrawn because `backend_swap`, read afterwards, records the opposite intent:

- `8fd97f58` (2026-08-12) closed two holes it described as "reachable from the open internet"
  and kept `/agent/dashboard` open on purpose, as "static HTML with no data".
- `66e71d54` (2026-08-12) fixed hardcoded tool checkboxes in the page that an earlier fix had
  corrected only in the prototype: "fixing one shipped client had left the other broken".
- M0.2b (2026-08-07 in that branch's `docs/DEVLOG.md`) updated it, with the prototype, to
  describe the new auth contract.

That branch also scopes CORS to `AGENT_CORS_ORIGINS`, falling back to `ALLOWED_DOMAIN_LIST`. A
page opened from disk sends `Origin: null`, so unless `null` is on that list, being served by the
agent is the only way the page works against a deployment.
"Nobody noticed the 500 for 148 days" is no evidence either way: the skill roots went unnoticed
for the same 148 days and were plainly meant to ship. `git log -S` on one branch found where the
route came from. The reasons were in another branch's commit messages.

**The change** is one `COPY`, of this file only, placed after `api/`:
`COPY examples/agent_chat_stream_demo.html ./examples/`. Nothing else in the copied packages
reads the root `examples/`, and its other page, `iguide_chat_prototype.html`, is only named in a
docstring. `.dockerignore` does not exclude it: its patterns are anchored at the context root and
none reaches `examples/`, and the image builds with it. The route's path moved into a module
constant, `_DASHBOARD_PAGE`, unchanged in value, so a test reads the path from the code instead
of restating it.

**The guard** is `rag_pipeline/tests/test_image_dashboard_page.py`. It follows the page through
the Dockerfile's own rules (`WORKDIR`, each `COPY` of the last stage, then `.dockerignore`) and
checks that it lands beside wherever `api/` lands, which is where the route reads it. The
readers are #31's, copied byte for byte with one addition. A directory named as a `COPY` source
always has its contents land inside the destination. A single file lands *inside* a destination
that ends in `/`, and *as* any other destination. Fourteen cases check the audit's verdicts, and
all fourteen were also built for real. Every accepted Dockerfile served the page. Five of the six
rejected ones built without an error and left a route that would answer 500. The sixth, an
ignore pattern that drops a file a `COPY` names, failed the build. The subtlest is a missing
trailing slash: `COPY … ./examples` builds cleanly and writes the page as a *file* named
`/app/examples`. Removing the new line fails the guard with "no COPY in the Dockerfile carries
it". Moving it to `./` fails with both paths named.

Not fixed here:

- **Production still answers 500** until the image is rebuilt with this change, and deploying
  is a separate decision. Once it is deployed, the page is public at
  `https://agent.i-guide.io/agent/dashboard`, as `backend_swap` decided it should be.
- On `backend_swap`, `test_api_auth.py`'s docstring says `/agent/dashboard` is asserted to stay
  open, but its `OPEN` list holds only `/health`. That assertion was never written, so nothing
  there notices the route being closed or broken. Add it when that branch meets this one.
- Once #31 merges, the Dockerfile and `.dockerignore` readers exist in two test files. They
  belong in one module, and this file's `_lands_at` is the superset.

S12.9's rule held: **anything the runtime reads relative to `REPO_ROOT` is a deployment input.**
The one path that looked like an exception was not one. What showed that was another branch's
commit messages, not this branch's code or docs.

### Stage S12.11 A library that imports and then cannot run

S12.9 found a directory the image never carried. This one is a library the sandbox could install
and import but not run. GIS harness task T06 (DEM slope + the watershed draining to an outlet,
`gis_harness/tasks.py` in #90) thrashed on deepseek-v4-flash with the invariant gate on: 29 of
30 steps in p4-gate, 45 calls in p3-gate, about 2M Lumen tokens across the two. Most of the
failed runs were the model rewriting the same pysheds code around one traceback:

```
File "/work/.deps/pysheds/sgrid.py", line 904, in _d8_accumulation
    invalid_cells = ~np.in1d(fdir.ravel(), dirmap).reshape(fdir.shape)
AttributeError: module 'numpy' has no attribute 'in1d'. Did you mean: 'int16'?
```

**What was actually wrong.** pysheds was not in `sandbox/Dockerfile`. The model declared it, the
install phase put pysheds 0.5 and numba 0.68 into `/work/.deps`, and the pins (AGENTS.md,
"Installs are pinned to the image's own versions") held numpy at the image's 2.4.6, as they
should. numpy deprecated `in1d` in 2.0 and removed it in 2.4. pysheds 0.5 is the newest release
(2025-08-14) and still calls it in nine places: accumulation, flow distance, HAND, river
network, profiles, stream order, distance to ridge and two cell-distance helpers. There is no
fixed release to move to, and moving numpy is the one fix the pins exist to forbid.

**The fix** (`sandbox/pysheds_support.py`, loaded by `sandbox/pysheds_support.pth`) is a finder
on `sys.meta_path` that loads nothing itself. When `pysheds` is looked up it puts `in1d` back on
numpy, as `isin` over the flattened input (numpy's own `in1d` contract), and steps aside. A
`.pth` file in site-packages is read at every interpreter start whatever `PYTHONPATH` says. So
the hook fires on the name, and it also covers a pysheds already sitting in a conversation's
`/work/.deps` from before this image. A numpy that still has `in1d` is left alone. Two
alternatives were rejected. A pysheds release that supports numpy 2.4 does not exist. whitebox
fetches its binary from the internet on first use, which a `--network none` run cannot do.
richdem was not tried, because pysheds is what the model reaches for unprompted.

**Baking pysheds turned up two costs that had been hiding inside the failure.** Fixing in1d
alone would have left both in place:

| measured | without | with |
| --- | --- | --- |
| `from pysheds.grid import Grid`, a fresh run (native arm64) | 39.5 s cold | 5.7 s from a cache |
| the same, the built image in run posture (amd64, emulated) | 48.3 to 66.0 s cold | 3.6 to 5.8 s |
| a 400-unit `esda.Moran_Local`, 999 permutations (native arm64) | 0.0 s, numba absent | 8.2 s, numba importable |
| `esda.G_Local`, same data | 0.0 s | 0.9 s |

The first is pysheds compiling about eighty numba kernels at import. They are `cache=True`, but
a run's root filesystem is read-only, numba refuses a cache directory it cannot write, and the
`/tmp` tmpfs starts empty every run. So each run spent about 40 s of its 60 s timeout compiling.
The image now compiles them at build into `/opt/numba-cache`, and the hook copies that to the
run's `NUMBA_CACHE_DIR` before pysheds loads. Build and run both set `NUMBA_CPU_NAME=generic`, so
the cache is valid on a CPU other than the one that built the image.

The second is esda. It uses numba whenever it can import it, and its kernels are `@njit`
without `cache=True`, so they compile in every process. Putting numba in site-packages would
have slowed every local spatial statistic to make watersheds work. So the build moves numba and
llvmlite to `/opt/pysheds-private`, which the hook appends to `sys.path` only once pysheds is
imported. The build fails if numba is still importable without pysheds. Measured in the built
image: `find_spec('numba')` is `None`, and after `import pysheds.grid` numba loads from the
private directory. `Moran_Local` is back to 0.0 s with the same 39 significant units.

**Proved inside the rebuilt image** (amd64, `--network none --read-only`, a non-root uid), on
the harness's own `dem.tif` from `gis_harness/datasets.py` `dem_watershed`. The basin there is
150 x 120 cells x 900 m² = 16.2 km² by construction.

| image | through | result |
| --- | --- | --- |
| `prototype`'s `sandbox/Dockerfile` | `DockerCodeExecutor.execute(..., dependencies=["pysheds"])` | installs pysheds, 79.1 s, `AttributeError: ... 'in1d'` |
| this change | the same call | probe reports pysheds 0.5, nothing installed, 8.7 s, 16.2 km² |
| this change | `check_hydrology.py dem.tif 392265 4434015 16.2` | accumulation 18,000 cells = 16.2 km² (0%); catchment 15.85 km² (-2.2%) |
| this change | the same, with a pysheds 0.5 from `.deps` shadowing the baked one | 16.2 km²; that copy compiles cold (31 s), since the cache is keyed by path |

`pip freeze` before and after differs only by additions (pysheds, scikit-image, imageio,
tifffile, geojson, looseversion, lazy-loader; numba and llvmlite are in the private directory,
where pip does not look, so `pip check` reports pysheds' numba as missing). Every package already
in the image keeps its version, numpy 2.4.6 included, because the install runs with `-c` against
the image's own freeze. The image grows from 1.72 GB to 2.07 GB.

**Two pysheds behaviours that cost T06 steps even when the call worked.** The fix does not
change either. Both are recorded in `check_hydrology.py`, which avoids them:

- The outlet is the lowest cell on the grid's south edge, so its D8 direction is -2 (a pit).
  `catchment(xytype="coordinate")` maps a cell-centre coordinate by rounding 75.5 cells up to
  76, which is a hillslope column. `snap_to_mask` returns cell corners. deepseek's snapped
  outlets (392250 and 392280 against a valley at 392265) and its one-cell catchment in p4-gate
  are both this. Address the cell by `nearest_cell(x, y, snap="center")` and `xytype="index"`.
- `catchment` leaves out the cells on the grid's border, 17,613 of 18,000 here. That is the
  15.85 km² deepseek reported in p3-gate. `accumulation` at the outlet counts all 18,000.

**The guard** has three parts. `sandbox/check_hydrology.py` runs at build, after
`verify_imports.py`. It delineates T06's basin with each hydrology library in `CHECKS` and
fails the build unless the accumulation area is exact, the catchment is within 3%, and a river
network comes back. That is the import-and-call check that would have caught this.
`rag_pipeline/tests/test_sandbox_hydrology.py` tests the hook against a numpy without `in1d`,
and holds the Dockerfile to its ordering: install under the freeze, hide numba, compile into the
baked cache, then point runs at the tmpfs. Its integration test runs the check inside a built
image (`-m integration`). `verify_imports.py` now imports pysheds, and shapely, which the probe
asked about but the build never imported. `_IMPORT_TO_PIP` names pysheds, so the probe sees the
baked copy and a declared `pysheds` is no longer reinstalled with numba and llvmlite on every
conversation. The cost is that the probe, which really imports each module, now loads pysheds'
cached kernels too, a few seconds once per process (probe plus the whole T06 run above: 8.7 s).

Not fixed here:

- **The deployed sandbox is unchanged** until its image is rebuilt from this Dockerfile, and
  that rebuild is a deploy. Until then T06 fails exactly as before.
- A deployment whose `AGENT_CODE_EXEC_IMAGE` is not this image gets none of it, and
  `docker-compose.yml` defaults that variable to `python:3.11-slim`.
- Nothing tells the model about the edge-pit and border behaviours above. A skill or a line in
  the code peer's brief would save the steps they cost.
- An arm64 build of `sandbox/Dockerfile` fails at the geospatial layer: fiona 1.10.1 resolves to
  an sdist with no GDAL to build against. This predates the change and does not affect the amd64
  VM. Every image measured here was built for `linux/amd64`.
- Drop the in1d part of the hook once a pysheds release stops calling `in1d`.
  `check_hydrology.py` reports `numpy_in1d_shimmed`, which says whether the shim was what made
  it work.

---

## Stage 13 — Shapes nobody owned {#stage-13}

Four fixes from 2026-10-01 to 10-03 (#28, #29 and two operational changes) share one cause: an
interface with no owner. One was a payload shape that the server emits and the client reads, with
no code standing between them. One was a model id that only a remote catalogue decides. One was
an initialisation path written twice. One was the moment a config change becomes an outage. Each
broke silently, and in each the visible symptom pointed somewhere other than the cause.

> **On numbering.** This is Stage 13 on `prototype` because it merged first. When it was
> written, nine open PRs also called themselves Stage 13, several with different content under
> the same `{#stage-13}` anchor, and #30 and #31 both claimed S12.8. They were renumbered as they
> landed, in merged order; [Stage 29](#stage-29) maps every PR to the stage it became.

### Stage S13.1 The download panel is whatever the tools emit

The Downloads panel showed `unnamed file (file_f2929f3dec7d)` three times. The files downloaded,
so it read as cosmetic. It was not.

Nothing server-side assembles that panel. `collectDownloads` (`map-ui-prototype/src/agentClient.ts`)
walks the entire SSE payload and harvests any object holding a `download_url` and a `file_id` or
`filename`, on the assumption that the three describe one file. The shape a tool emits is
therefore the whole contract, and no code sits between the two ends to enforce it.

`align_embedding_colors` broke it in both directions at once. Each region entry carried the
embedding **package**'s `file_id` (an `.npz`) next to the re-coloured **image**'s `download_url`
(a `.png`), and no filename. Each row was labelled from one file and linked to the other. It
appeared to work only because the click still downloaded *something*. `embed_zones`'
`pixel_image` had the milder half: its id and url agreed, but it had no name.

The store had the names all along (`drawn_region_2018_gse_2018-06_2018-09_vectors.npz` and its
siblings). That was established from evidence, not by reading code. `chat_traces` showed that
turn calling `align_embedding_colors` on exactly those three ids, and the store's metadata held
intact names for each. This was the first time the trace store answered a production question.

Each file now travels as its own complete object. The second file **nests** instead of sitting
under sibling `image_*` keys, because the flat shape is what allowed one file's id to be paired
with another's url. `test_download_descriptors.py` mirrors the client's harvesting rule in
Python, since a test checking any other rule would pass while the panel stayed wrong. It also
includes the shape that shipped, to prove the check rejects it.

### Stage S13.2 A model replaced under us, and a test that asserted a fact about the world

Purdue withdrew `qwen3.6:27b` and put `qwen3.8:27b` in its place. Unlike its predecessor, which
was listed and "Recommended" while returning zero bytes in 90 s, the replacement is usable as an
agent model. Verified through `build_llm` rather than raw HTTP:

- it answers in 0.7 s
- it emits correct `tool_calls` with `finish_reason=tool_calls`
- it keeps `reasoning_content` through `ReasoningPreservingChatOpenAI`
- it completes a tool-result round trip in 2.2 s

It reasons harder than 3.6, spending 34 of 38 completion tokens to say "OK", so the deliberate
absence of `max_tokens` matters more with it, not less.

Both hardcoded fallback defaults moved, along with `_ANVIL_FALLBACK_MODELS`. The second default,
in the per-request path of `build_llm`, was nearly missed. Measured claims keep the model they
were measured on: the `max_tokens` numbers still name qwen3.6, with 3.8's own measurement added
beside them.

The instructive part was a test. `test_the_model_defaults_to_the_verified_id` asserted that
"qwen3.6:27b is the id AnvilGPT actually serves". No local test talks to Purdue, so that claim
could not fail when it went stale, and it did go stale. A unit test can pin a **shape** (Open
WebUI `name:tag`, never HuggingFace `Qwen/...`). It cannot pin a fact owned by a remote service.
The test now pins the shape and states that the roster is probed. `/agent/models` fetches it
live, so the picker corrected itself; the fallback tuple is consulted only when that fetch fails.

qwen3.8 was the deployment default from 10-01 until 10-02, when the VM returned to OpenAI
`gpt-5.6-luna`. It remains selectable per request.

### Stage S13.3 rs-embed: three weeks of 500s behind a green health check

rs-embed (a separate repository on the same host) returned 500 on every `/api/embed` from
2026-09-08 until 10-01. Its Earth Engine credential was a person's `earthengine authenticate`
token, and that token stopped being accepted. `/api/models` and `/api/health` kept answering 200
throughout, the pattern already recorded for services that succeed at nothing.

Two defects hid it, and both are worth recognising elsewhere.

- **The error you saw was not the error that happened.** `ensure_ready()` caught
  `ee.Initialize`'s exception into a variable it never used, tried a geemap fallback, and
  propagated only the fallback's failure. The expired credential therefore surfaced as
  `module 'geemap' has no attribute 'ee_initialize'` (geemap removed that function in 0.38),
  which sent debugging after the wrong library. A fallback that can fail must chain the primary
  error, not replace it.
- **Initialisation was written twice, and the copies disagreed.** The library half reads
  `EE_PROJECT`. The web app's `_ensure_ee` read `EARTHENGINE_PROJECT` and called `ee.Initialize()`
  itself with no credentials. A fix applied only to the library changed nothing, because
  `/api/embed` goes through the web app. The web app now defers to the library's helper.

It now authenticates as a service account, and the unit sets `EE_PROJECT` explicitly. The unit
previously set no environment at all, so it had been running with no project and inheriting
whatever project the personal credential named. Verified from inside the agent container:
`ok=True`, `backend=gee`, `nodata_fraction=0.0`, and a grid that is 100% finite. The status code
alone was not enough: with no model named, the service returns `{"results":[]}` and still
answers 200.

Where the fix lives is uneven, and the next maintainer needs to know it. The library half is
committed on the VM on a branch that has never been pushed. The web-app half cannot be committed
at all, because rs-embed gitignores `examples/**`. It exists only on that host and in a backup.

### Stage S13.4 A restart is an outage for whoever is mid-turn

Switching the default model on 2026-10-02 at 14:33 UTC was an env-only change, and it cut off
eight live turns: four 502s and four 200 streams truncated mid-answer, across the prod platform
backend and real users. Nothing reported it. It surfaced only because a later, unrelated error
report led to reading the nginx log.

The Deployment section of AGENTS.md said never to *recover* with `--force-recreate`, to preserve
evidence. It did not cover the other reason to recreate: a config change, which needs one and
has a different cost. Two habits are now written down. Check for streams in flight before
recreating. Use `--no-deps`, because without it the same command also recreated `mcp-server` and
`embedding-server`, and agent-api then waited on their health checks.

### Stage S13.5 `AGENT_MCP_UNBIND`: an override that unbound nothing

Found on 2026-10-02 and fixed on 10-03, after the four above were written up. It shares their
silence but not their symptom: the deployment does not set the variable, so nobody saw it fail.

`AGENT_MCP_UNBIND` names MCP tools the agent should not bind. Its parser was meant to accept
either `create_notebook_workflow_tool` or `mcp_create_notebook_workflow_tool`, the name the agent
sees, and it removed the prefix with `lstrip("mcp_")`. `lstrip` does not remove a prefix. It
removes leading characters drawn from a set, here m, c, p and _. Every name that starts with one
of them was mangled, with or without the prefix:

```
mcp_create_notebook_workflow_tool,create_notebook_workflow_tool,mcp_count_crimes_per_community
  -> {reate_notebook_workflow_tool, ount_crimes_per_community}
```

The mangled names match no tool, and nothing is logged when a name matches nothing. Two of the 16
tools defined under `MCP_server/tools/` could not be unbound under either spelling:
`create_notebook_workflow_tool` and `count_crimes_per_community`. The same held for any generated
tool given a name that starts with m, c or p; the default name, `notebook_<stem>`, was safe.
`create_notebook_workflow_tool` is the remote notebook builder that #42 asked the maintainer about
unbinding, so the override is how an operator would unbind it if that decision is reversed.

The override also replaces the default list rather than adding to it. Setting it to that one name
therefore left the builder bound and bound the two web-search tools again: two tools added, none
removed.

The test could not catch it. `test_the_unbind_list_is_overridable` checked both spellings with
`describe_image`, and d is not in the set, so `lstrip` and a prefix removal agree on that name.
The default list never reaches the parser, and neither of its names starts with one of the four
characters. `printenv` in the `agent-api` container on 10-03 found the variable unset, so the
defect was latent in the deployment.

The fix is `removeprefix("mcp_")`, which needs Python 3.9; the images run 3.11. One new test
parses the string above, then names starting with c (the two real tools), m and p, each written
both ways. The other builds through `_make_remote_mcp_tools` with the listing stubbed, because
that is the path the deployment takes. Restoring `lstrip` fails both, and the old test still
passes.

Unchanged:

- **The override still replaces the default list**, as its test asserts. An operator who unbinds
  one more tool and wants the two web-search tools to stay unbound must name all three.
- **A name that matches no tool is still silent**, so a typo fails the way this bug did.
- **#42 lists this bug under "Found, and not fixed here".** It was still open when this was
  written. Whichever of the two merges second should update that bullet.

### Stage S13.6 What this stage did not fix

- **An error a user saw at about 18:05 UTC on 10-02** ("Error getting response from I-GUIDE AI").
  The agent ruled itself out with evidence: every turn it received from 17:00 to 19:00 finished
  (11 started, 11 traces written, each ending `node_completed`, none with an error event inside
  the stream). No chat request reached it between 17:42 and 18:35. The failure therefore
  happened in the platform frontend or backend, whose logs this repository cannot see.
- **Four emitters whose files never reach the panel**: `image_file_id` at three sites in
  `rs_embed_tools.py` and `predictions_file_id` at one. These files are not unnamed; they are
  absent. Making them appear changes what users see, so that is a decision rather than a fix.
- **rs-embed's web-app half is untracked**, as above. A rebuilt host loses it.
- **This file's numbering** — resolved on 2026-10-03; see [Stage 29](#stage-29).

---

## Stage 14 — A promise kept by rounding luck {#stage-14}

`spatial_weights` with `weights='distance_band'` and no `threshold_km` tells the user it *"used
the smallest distance that leaves no island"*. On the deployed Linux image that was false: the
test lattice came back with one island. The test that checks the promise arrived with the tool
(`7cb9f47`, 2026-08-19) and passes on a Mac, so nobody saw it fail until the suite ran on
Linux: in `backend_swap`'s CI, which fixed it in `4e8d327`; in the deployed-version CI being
added to `prototype` (`460cd25`, branch `claude/ci-deployed-constraints`); and inside the deployed
`agent-api` container on 2026-10-01.

This is stage 14 because that CI change opens stage 13, *Testing what is deployed*. Its first
Linux run found this tie, recorded it, and left the test failing for a separate change. This is
that change.

### Stage S14.1 Where the island came from

The automatic threshold is `libpysal.weights.min_threshold_distance`, which returns the critical
pair's distance as a square root. `DistanceBand` then admits a pair when its **squared** distance
is at most the threshold squared, because scipy's KD-tree compares in squared space. Squaring a
rounded square root can come back one ulp short of where it started, and on the 8×8 test lattice
(projected to UTM 31N) it does. Measured on both machines:

* Both compute the same threshold to the last bit, 110,884.46616304158 m, and the distance the
  KD-tree reports for the critical pair equals it exactly: the "margin of 0.0 m". The Linux band
  still drops the pair, because its squared distance is one ulp above the squared threshold.
  Dropping it leaves one cell with no neighbour at all.
* The two machines project one easting of that pair **one ulp apart** (1.2e-10 m at about
  999 km), with identical PROJ 9.5.1 and GEOS 3.13.1. Their KD-trees also disagree on the same
  coordinates: on the Mac's, the Mac's KD-tree keeps the pair and the Linux one drops it.
  Computed by hand, that sum of squares lands exactly on the squared threshold if `dy*dy` is
  fused into the final addition, and one ulp above it with plain arithmetic.

Swapping the pair's exact coordinates between the machines shows that either difference alone
drops the pair:

| pair's coordinates from | macOS/arm64 KD-tree | Linux/x86-64 KD-tree |
|---|---|---|
| macOS | kept | **dropped** |
| Linux | **dropped** | **dropped** |

The coincidence was the Mac passing, not Linux failing. The pair survived only where the Mac's
coordinates met the Mac's arithmetic. These two machines also run different library versions
(libpysal 4.15.0, scipy 1.15.3, numpy 2.1.3 on the Mac; 4.14.1, 1.17.1, 2.4.6 in the container),
but the session working on the extraction branch pinned CI's exact versions on a Mac and still got
no island, so the split follows the platform rather than a version.

### Stage S14.2 The fix, and what it costs

One line after `min_threshold_distance`: `thresh *= 1.0 + 1e-9`. That is about 0.1 mm at 100 km
and 7.6 million ulps at this threshold, so it absorbs any last-bit disagreement while staying far
below any distance an analysis could care about. It is the line `backend_swap` carries in
`4e8d327`, after which that branch's Linux CI went green. This is the only place the code derives
a band from `min_threshold_distance`.

**Revised during the work:** the line and its comment are now copied from `4e8d327` verbatim.
The first version reworded the comment, and the extraction-integration branch already carries
`4e8d327`, so a test merge of `prototype` into it conflicted in this file. With identical lines
the same test merge has no conflict at all. The note's caveat is a separate comment two lines
further down, where it cannot collide.

What it changes, measured on the lattice: nothing on the Mac (146 links before and after), and on
Linux exactly the dropped pair (144 links and 1 island before, 146 and 0 after). Only two
directed pairs lie within a relative 1e-9 of the threshold, and they are that pair. The note
keeps its wording and prints the padded distance. That differs from the strict minimum far below
the note's metre precision, and the unpadded value is not reliably island-free, so "the smallest
distance that leaves no island" is now true on every platform instead of one.

`test_default_distance_band_survives_a_rounding_disagreement` makes the failure reproducible
anywhere. It shrinks the computed minimum by a relative 1e-12, far more than one ulp and a
thousandth of the pad. Without the pad it fails on the Mac with one island, which the original
test never could.

Verification ran inside the deployed `agent-api` container (Python 3.11.16, x86-64). Before ran
against the deployed module, byte-identical to `prototype`'s; after ran against a copy of
`agent_runtime/` in `/tmp` with only this module replaced. Nothing was deployed.
`test_spatial_stats_tools.py` went from 2 failed and 33 passed to 35 passed. The Mac's full suite
went from 1645 passed and 4 skipped to 1646 and 4, the difference being the new test.

### Stage S14.3 The reason worth keeping

A correctness promise was being met by rounding luck, and only a Linux run could show it. The
developer's machine was the one platform where the luck held, so the test that encoded the
promise passed there from the day it was written while the deployed image broke it. A promise of
the form "the smallest X such that…" over floating point needs a margin by construction, and a
test that perturbs its input past the rounding instead of waiting for an unlucky platform.

Not deployed: the running image still has the unpadded threshold, so a caller that omits
`threshold_km` can still get an island until the next image rebuild.

---

## Stage 15 — What counts as a date is decided here, not by pandas {#stage-15}

*2026-10-01, `claude/temporal-numeric-code-columns`.*

A pandas major upgrade silently widened what counts as a date, and only a run on the deployed
versions could show it. `test_csv_with_coordinates_flows_through` failed inside the deployed
`agent-api` container (Python 3.11.16, pandas 3.0.5) and passed on the development machine
(pandas 2.2.3), with nothing in the repository changed: `requirements.txt` names `pandas`
without a version, so the image takes whatever is current when it is built. `prototype` has no
lock file and no CI; separate tasks cover both.

### Stage S15.1 The mechanism, and why the obvious fix would have missed it

The test's `Beat` column (1234, 1235, 1236) was offered as a time column beside `Date`. The
diagnosis this work started from suspected the numeric path, numbers falling through to the
text ladder where pandas 3 infers formats differently, and proposed skipping that ladder for
numeric columns. It also flagged that 1234 sits inside the year branch's range, so which branch
fired had to be checked first. Checked in a replica of the deployed image, built from the
container's own `pip freeze`, the numeric path was not involved and the version difference was
not format inference:

* **`Beat` was never numeric.** GDAL's CSV reader types every field as text, so the column
  reached `parse_time_series` as `"1234"` (dtype `str` on pandas 3, `object` on pandas 2). The
  year branch never ran. The name gate in `_candidate_columns`, which skips a numeric column
  without a time-ish name, asked the dtype, so for a CSV upload it never fired. Skipping the
  text ladder for numeric series would not have touched this fixture.
* **Format inference did not change; resolution did.** On each version the three text
  strategies agree with one another. pandas 3 parses strings at microsecond resolution, so
  `"1234"` became 1234-01-01. pandas 2 parsed at nanoseconds, whose range starts at 1677-09-21,
  and coerced it to NaT. The test had been passing on an accident of `datetime64[ns]`.

Across 31 column shapes, every difference between the two versions but one is a year outside
1678–2262; the exception is in S15.4. Measured on the two versions:

| input | pandas 2.2.3 | pandas 3.0.5, deployed |
|---|---|---|
| CSV: `incident_id` 1001–1005 beside a clean `Date` | `Date` | **`incident_id`** chosen as the time column |
| CSV: IUCR-style codes (`0486`, `0820`, `1310`, `041A`, `2820`) beside a `Date` with two unusable rows | `Date` | **`IUCR`** chosen, 0.8 against 0.6 |
| Chicago-style beats 111–2535, 40 values | 5 read as years | 20 read as years |
| CSV: `Year` beside a `Beat` holding 1711–2212 | **crash**, `OutOfBoundsDatetime` in `_span` | `Beat` offered beside `Year` |

The last row is pandas 2's own failure: the beats parse as years there too, and their 501-year
span overflows its nanosecond `Timedelta`.

### Stage S15.2 Three rules, each stated where pandas used to decide

1. **A column is numeric by what it holds, not by its dtype.** `_as_numbers` accepts typed
   numbers, and text in which every value is a plain number; blanks and the NA markers
   `read_csv` would read as NaN are allowed. The name gate now treats a CSV's numbers exactly as
   it always treated typed ones.
2. **A number gets only numeric readings:** a four-digit year, YYYYMMDD (19000101–21001231),
   epoch seconds or milliseconds. It no longer falls through to the text ladder, and a number
   that fits none of them is a code and stays unparsed. YYYYMMDD is a new explicit branch; it
   used to work only because the text ladder happened to infer `%Y%m%d`.
3. **Every inferred time must fall in 1678–2262** (`_YEAR_FLOOR`, `_YEAR_CEILING`), on the text
   ladder too. That is the window pandas 2 enforced implicitly, and stating it keeps the verdict
   from moving with the pandas version. It is the rule that stops the IUCR column, which `041A`
   keeps from counting as numeric. A column the source already typed as datetime is not clamped.

After the change the 31 shapes give identical results on both versions, apart from S15.4, and
every CSV in the table detects `Date` (or `Year`) alone.

### Stage S15.3 Behaviour that changed on purpose

* A CSV column of epoch seconds now parses. It parsed as nothing on either version.
* A CSV year column with a gap, which `to_csv` writes as `2019.0` and an empty cell, now reads as
  years: 2 of 3 values, where both versions read 0.
* An 8-digit date held as digits in a CSV column **without** a time-ish name is no longer
  auto-detected. That is the treatment a typed integer column always had; `time_column=` still
  reads it.
* Text dates outside 1678–2262, which pandas 3 had started parsing, are unparsed again, as on
  pandas 2.
* `parse_method` has a new value, `YYYYMMDD number`.

Cost, measured on the development machine with both versions interleaved in one process: a
million Chicago-format dates took 1.83 s against 1.77 s, with identical results. The added work
is 0.04 s for the number check and 0.04 s per strategy for the window, so the slowest case, a
column whose blank cells force the whole 22-strategy ladder, pays under a second on top of about
43 s. A million beats held as text got cheaper, 0.74 s against 1.39 s, because the text ladder no
longer runs on them; before the change pandas 2.2.3 read 125,531 of them as years.

### Stage S15.4 Found here, not fixed

* **Mixed UTC offsets stopped parsing on pandas 3.** An ISO column mixing `Z` and `+01:00`, or a
  US daylight-saving pair such as `-06:00` and `-05:00`, parses 2 of 2 on pandas 2.2.3 and 0 of 2
  on 3.0.5. pandas 3 raises `Mixed timezones detected` unless given `utc=True`, every strategy
  fails, and the column reads as having no time at all. It is the same upgrade moving the line
  the other way, so dates that should parse no longer do. Fixed in S15.5.
* **`_span` overflows on pandas 2** when parsed times span more than about 292 years, and the
  whole `detect_time_column` call then fails. This affects the development machine only.
* **A code column inside 1678–2262 with a time-ish name** still parses as years: a `Report Area`
  holding 1711–2212 would. Only the name tells it from a year column, and here the name says time.

### Stage S15.5 Offsets are converted to UTC by pandas, on every version

*2026-10-02, `claude/temporal-mixed-utc-offsets`, stacked on `claude/temporal-numeric-code-columns`.*

This fixes the first item in S15.4. The module docstring promises that a time carrying a UTC
offset is converted to UTC and made naive. On pandas 2 that promise rested on a deprecated path:
`pd.to_datetime` returned a column whose offsets differ as objects, and `_naive` converted the
objects. Its `FutureWarning` named both the change and the fix: such a column *"will raise an
error unless `utc=True`"*. pandas 3 made it the error, `ValueError: Mixed timezones detected`,
and `errors="coerce"` does not suppress it. The
strategy loop's `except Exception: continue` swallowed it in the inferred and the mixed strategy
alike, and no explicit format has a `%z`, so none can match a time with an offset. On the deployed
image a CSV of a US feed's local times, `-06:00` in winter and `-05:00` in summer, got
`found: false` from `detect_time_column`, and `filter_by_time`, `time_series` and
`temporal_hotspots` each answered "no time/date column could be detected in this dataset".

**The rule:** the inferred and mixed strategies pass `utc=True`, so pandas converts every offset
itself and `_naive` only drops the zone. Checked on both versions, on the raw `pd.to_datetime`
calls and then through `parse_time_series`:

* With `utc=True` the two strategies give the same instants on 2.2.3 and 3.0.5 for all 13 offset
  shapes tried inside pandas 2's nanosecond range: `Z` beside `+01:00`; `-06:00` beside `-05:00`
  with a `T` or a space, without the colon, with fractional seconds, or in RFC 2822; with garbage,
  blanks and nulls among them; the two `01:30` of a fall-back night; single offsets; and text
  with an offset beside text without.
* Text without an offset is read as UTC and made naive again, so its values do not move: ISO,
  Chicago, date-only, day-first, month names, `YYYY-MM`.
* The explicit formats are left as they were. None of the 20 matches any of those offset strings
  on either version, with `utc=True` or without it, because none has a `%z`.

Then `parse_time_series` itself, on 49 column shapes:

| shapes | pandas 2.2.3 (development) | pandas 3.0.5 (deployed) |
|---|---|---|
| 12 whose offsets differ | parsed; unchanged | **0% unfixed**; fixed, the same instants as 2.2.3 |
| 4 mixing text with an offset and text without | 2 of 2; unchanged | **1 of 2 unfixed**, only the rows that fit the first value's layout; fixed, 2 of 2 |
| 3 of offset times outside or at the edges of 1678–2262 | unchanged but one, below | 0 unfixed; fixed, as on 2.2.3 but one, below |
| the other 30 | unchanged | unchanged |

Fixed, the deployed version returns what pandas 2.2.3 always returned on 48 of the 49 shapes. The
49th is an offset time that lands on 2262-04-12 UTC: the year window of S15.2 admits it and pandas
3 keeps it, but it is past pandas 2's nanosecond ceiling of 2262-04-11 23:47. On 2.2.3 the fix
moves one shape, the wrong way; it is the first item under *Found here, not fixed* below.

**Behaviour that changed on purpose:**

* A column whose offsets differ parses again on pandas 3, in UTC, as the docstring says.
* In a column mixing times that carry an offset with times that do not, the ones without are read
  as UTC. pandas 2 did this all along, through `_naive`'s own `utc=True`. Unfixed, pandas 3 kept
  only the rows that fit the first value's layout.

**Found here, not fixed:**

* **pandas 2.2.3 wraps around instead of failing** when `utc=True` pushes an offset time past its
  nanosecond range, in the inferred strategy only. `2262-04-11T23:00:00-05:00` becomes
  1677-09-21, which the year window drops. `1677-09-21T00:30:00+01:00` becomes 2262-04-11 23:04,
  which the window keeps: a wrong time where the unfixed code gave NaT. Only a clock time on
  1677-09-21 with a positive offset can reach it, and only on pandas 2, so only on the
  development machine. pandas 3 does not wrap.
* **`summary_statistics(by=<date column>, period=...)`** in `analysis_aggregate_tools.py` parses
  the column with its own `pd.to_datetime`. A daylight-saving column fails there on both versions,
  with `Can only use .dt accessor with datetimelike values` on 2.2.3 and `Mixed timezones
  detected` on 3.0.5. A single offset is bucketed by local clock time: `2026-01-31T20:00:00-06:00`
  counts in January there and in February in `time_series`, which works in UTC. Fixed in S15.6.
* **Abbreviated zone names** (`CST`, `CDT`) parse on neither version, fixed or not.

**Cost**, as the best of interleaved rounds in one process, with every value distinct so that
`to_datetime`'s cache never helps:

| 100,000 values, deployed container (3.0.5) | unfixed | fixed |
|---|---|---|
| Chicago format | 5.34 s | 5.24 s |
| ISO with no offset; with one offset | 0.04 s; 0.42 s | 0.04 s; 0.42 s |
| ISO with `-06:00` and `-05:00` | 2.78 s, nothing parsed | 0.42 s |

On the deployed version the rule costs nothing measurable, and a daylight-saving column, which
used to run all 22 strategies to fail, now parses at the first. The development machine was not
timed, because other work held its load average at 63, so pandas 2.2.3's cost is not measured.

**Verified where the failure lives:**

| | unfixed (`claude/temporal-numeric-code-columns`) | fixed |
|---|---|---|
| deployed container (pandas 3.0.5), the 38 temporal tests | the 2 new mixed-offset tests fail | all pass |
| development machine (pandas 2.2.3), the 38 temporal tests | all pass | all pass |

The live module in the same container, `prototype`'s, fails 9 of the 38: the 7 of S15.7 and the
same 2. On the development machine the full suite gives 1654 passed and 4 skipped: S15.7's 1651
and the three new tests.

Three tests are new. Two fail unfixed on pandas 3: offsets that differ (the daylight-saving pair,
`Z` beside `+01:00`, and text with and without an offset), and a CSV of daylight-saving local
times through `detect_time_column` and `filter_by_time`, whose window is checked in UTC. The third
is a guard that passes either way: one offset is still converted, and text without one keeps its
clock time. The development machine passes all three unfixed, so it cannot show this failure. As
in S15.7, each version of `agent_runtime/` was imported from `/tmp` ahead of `/app` in the
deployed container; nothing was deployed.

### Stage S15.6 `summary_statistics` reads a date the way the temporal tools do

*2026-10-02, `claude/summary-statistics-utc-periods`, stacked on `claude/temporal-mixed-utc-offsets`.*

This fixes the second item in S15.5's *Found here, not fixed*. `summary_statistics(by=<column>,
period=day|week|month|quarter|year)` read the `by` column with its own
`pd.to_datetime(errors="coerce")`, so none of this stage's rules reached it: an offset was not
converted to UTC, a number got pandas' default reading, and nothing held the years to 1678–2262.
Through the tool, on CSVs of points:

* **A daylight-saving column failed on both versions**: `Can only use .dt accessor with
  datetimelike values` on 2.2.3, `Mixed timezones detected` on 3.0.5. `Z` beside `+01:00` failed
  the same way.
* **One offset was bucketed by local clock time.** `2026-01-31T20:00:00-06:00` is 02:00 UTC on
  February 1, so the same three rows gave January 1 and February 2 here and February 3 in
  `time_series`.
* **On pandas 3 a CSV's beats became years.** `"1234"`, `"1235"` and `"1236"` grouped by year came
  back as the years 1234, 1235 and 1236. pandas 2.2.3 refused the column.

Two more turned up, the first while checking what a numeric `by` does, and a GeoJSON input showed
where the daylight-saving failure lives:

* **A typed number was read as nanoseconds since 1970**, `pd.to_datetime`'s default for an
  integer. A GeoJSON's years (2019, 2020), its beat codes (1234–1236) and its epoch seconds each
  came back as a single `1970` or `1970-01` bucket, with `ok: true`, on both versions.
* **An undated row's group was named by the pandas version**: `NaT` on 2.2.3, `(missing)` on
  3.0.5. pandas 3's `astype(str)` keeps a missing value missing, so the `fillna("(missing)")`
  after it worked there only.
* **GDAL types a GeoJSON's ISO date-times itself**, so the daylight-saving failure was a CSV one.
  One offset arrives as `datetime64[ms, UTC-06:00]` and was bucketed by local clock too; offsets
  that differ arrive already converted to UTC, and were right before.

**The change:** the `period` branch reads the column with `parse_time_series`, so it gets the
reading every temporal tool gets: an offset converted to UTC, a number only numeric readings, a
year in 1678–2262. The import sits inside the branch, not at the top of the module. The supervisor
imports each analysis factory separately so that one module's failure costs only its own tools,
and `analysis_spatial_stats_tools` imports this module when it loads, so a top-level import would
have tied both to the temporal module. An undated row is grouped as `(missing)` on both versions
and counted in a note; `time_series` drops such rows instead and reports them as
`excluded_unparsed_time`. The tool description, which the model reads, and the docstring now say
that the buckets are in UTC when the dates carry an offset.

Through the tool on both versions, 16 column shapes:

| shapes | 2.2.3, before | 3.0.5, before | after, both versions |
|---|---|---|---|
| 2 CSVs whose offsets differ (`-06:00` and `-05:00`; `Z` and `+01:00`) | `.dt` error | `Mixed timezones` error | UTC buckets |
| 2 with one offset, CSV and GeoJSON | local clock | local clock | UTC buckets |
| beats as text, `"1234"`–`"1236"`, by year | refused | the years 1234–1236 | refused |
| epoch seconds as text | refused | refused | their dates |
| 3 typed numbers: years, beat codes, epoch seconds | all `1970` | all `1970` | years; refused; dates |
| one row reading `not a date` | group `NaT` | group `(missing)` | group `(missing)`, and a note |
| 6 others: ISO, Chicago format, years as text, weeks, GeoJSON dates, GeoJSON offsets that differ | | | unchanged |

After the change the two versions agree on all 16; before, they disagreed on 4, two of them only in
the error message. The tool now gives `time_series`'s buckets on 12 of the 16, against 5. The other
4 differ on purpose or from before: both tools refuse the two code columns, in different words; the
undated row is kept here and dropped there; and a week is the same bucket in both, labelled
`2026-01-05/2026-01-11` here and `2026-01-05` in `time_series`.

**Behaviour that changed on purpose:**

* A column whose offsets differ is bucketed, in UTC, on both versions.
* One offset is bucketed in UTC, as in `time_series`, so a row within a few hours of midnight UTC
  can move to the next or the previous bucket.
* Typed years give their years and typed epoch seconds their dates, where both gave `1970`; epoch
  seconds held as text, which were refused, read as dates too.
* A code column outside 1678–2262, such as the beats 1234–1236, is refused with *"could not be
  read as dates"*, typed or as text, where a typed one gave `1970` and, on pandas 3, a text one
  gave years.
* On 2.2.3 an undated row's group is `(missing)`, no longer `NaT`, and on both versions a note
  counts those rows.

**Found here, not fixed:**

* **`time_series`' hour-of-day profile calls UTC hours local.** Its axis reads *"hour of day
  (local clock time)"*, but a time that carried an offset is in UTC by then: `09:00:00-06:00`
  counts at hour 15. For a Chicago feed the peak moves by six hours in winter and five in
  summer, under a label that says it did not.
* **A code column inside 1678–2262 is read as years**, typed or as text, whatever its name: beats
  1711, 1712 and 2212 grouped by year come back as those years. S15.4 records the same ambiguity
  for detection. Here the caller has named the column and asked for periods, and only the values
  could say otherwise.
* **A week has two labels for one bucket**, as above. Each label is part of its tool's output,
  so neither was changed here.

**Cost** of parsing and bucketing the column, without reading the file, interleaved in one
process, the median of three rounds, every date distinct:

| 100,000 values, deployed container (3.0.5) | before | after |
|---|---|---|
| ISO, no offset | 0.03 s | 0.06 s |
| ISO, one offset | 0.40 s | 0.43 s |
| Chicago format | 5.19 s | 5.23 s |
| ISO with 1 value in 100 unreadable | 0.06 s | 1.94 s |

A column that reads in full stops at the first strategy and costs about 0.03 s more. The last row
is the slowest case S15.3 describes for blank cells: a column holding any value no strategy reads
runs all 22 strategies, which `time_series` already does on the same column. Only the deployed
container was timed, at a load average under 0.7 on 8 cores.

**Verified where the failure lives:**

| | before (`claude/temporal-mixed-utc-offsets`) | after |
|---|---|---|
| deployed container (pandas 3.0.5), the 36 aggregate tests | the 4 new tests fail | all pass |
| deployed container, the 38 temporal tests | | all pass |
| development machine (pandas 2.2.3), the 36 aggregate tests | the 4 new tests fail | all pass |
| development machine, full suite | 1654 passed, 4 skipped | 1658 passed, 4 skipped |

Four tests are new, and each fails before on both versions: a daylight-saving CSV grouped by month,
whose buckets are UTC ones; a CSV with one offset, whose months are the ones `time_series` counts;
typed years and epoch seconds read as dates and the beats 1234–1236 refused, typed and as text; and
an undated row grouped as `(missing)` with a note, which fails at the label on 2.2.3 and at the
note on 3.0.5. In the deployed container *before* was `/app`'s `agent_runtime/` with S15.5's
`analysis_temporal_tools.py`, and *after* was that plus this module. Each was imported from `/tmp`
ahead of `/app`, `diff -rq` named only those files, and it was the same container from the first
run to the last. `prototype`'s `summary_statistics`, live in the same container, gives *before*'s
answer on all 16 shapes. Nothing was deployed.

### Stage S15.7 Verified where the failure lives (S15.1–S15.4)

| | unfixed | fixed |
|---|---|---|
| deployed container, `test_csv_with_coordinates_flows_through` | fails | passes |
| deployed container, the 35 temporal tests | 7 fail | all pass |
| local replica of the deployed versions, the 35 temporal tests | the same 7 fail | all pass |
| development machine (pandas 2.2.3), the 35 temporal tests | 4 fail | all pass |
| development machine, full suite | 1645 passed, 4 skipped | 1651 passed, 4 skipped |

In the deployed container each version of `agent_runtime/` was imported from `/tmp` ahead of
`/app`, whose copy of the module is identical to `prototype`'s; nothing was deployed. The six new
tests pin the three rules, the YYYYMMDD and bare-year readings, and the CSV shapes above. The
original test is unchanged.

### Stage S15.8 A year column is found by its name, and the blank row that let Beat win

*2026-10-02, `claude/temporal-yr-and-blank-date`, stacked on `claude/temporal-numeric-code-columns`.*

Rule 1 of S15.2 sends a CSV's numbers through the name gate, which is what keeps the beats out.
The same gate decides whether a real year column is tried at all, and no hint matched `yr`. On
`prototype` a CSV's `yr` column never needed one: GDAL hands it over as text, text is always a
candidate, and the text ladder read `"2019"` as a year. Counted as numbers, the column faced the
gate and failed it, so a dataset whose only time is a `yr` column reported no time column. `Year`
passed only because `year` was already a hint. A typed `yr` column, from GeoJSON or a GeoPackage,
had never been tried on any branch, for the same reason.

**The name is the fix, because nothing else tells the two apart.** The year window cannot separate
a year column from a code column whose values fall inside it: Chicago's beats include 1834 and
2011. `yr` is now a hint. Hints match as substrings, which catches run-together assessor names such
as `YRBUILT`, `SALEYR` and `TAXYR` that a whole-word rule would miss. A substring also matches
names like `gyro` or `copyright`, but such a column still has to hold years, YYYYMMDD or epochs to
parse, and a count like `yr2020_pop` is tried exactly as `year2020_pop` already was.

**The blank date row is the deployed failure in full, and no test had it.** On the deployed
versions `test_csv_with_coordinates_flows_through` failed only at
`assert 'Beat' not in ['Date', 'Beat']`: its `Date` has no gap, so the two tied at 1.0, the name
hint broke the tie, and `Date` still won. The first Linux CI run, on
`claude/ci-deployed-constraints`, measured the sharper form. GDAL hands a blank cell over as `""`,
which counts against `Date`, so with one blank in four rows `Date` parses 0.75 and `Beat`, read as
the years 1234–1237, wins at 1.0: the deployed tool chose a beat number as the time column.
`test_csv_beat_cannot_outrank_a_date_with_a_blank_row` pins that shape and keeps the original's
`Beat` assertion.

Measured through the real upload path, in a linux/amd64 `python:3.11-slim` replica of the deployed
versions (`pip install -r requirements.txt -c constraints.txt`, the lock from
`claude/ci-deployed-constraints`: CPython 3.11.16, pandas 3.0.5, geopandas 1.1.4, pyogrio 0.13.0
with GDAL 3.12.4):

| upload | `prototype` | S15.2 without `yr` | with `yr` |
|---|---|---|---|
| CSV: `Date` blank in one row of four, `Beat` 1234–1237 | **`Beat`** chosen, 1.0 against 0.75 | `Date` | `Date` |
| CSV: `Year` beside `Beat` 1234–1236 | `Year`, with `Beat` offered too | `Year` | `Year` |
| CSV: `yr` beside `Beat` 1834–2012 | `yr`, with `Beat` offered too | **no time column** | `yr` |
| CSV: `YRBUILT` beside `Beat` 1834–2012 | `YRBUILT`, with `Beat` offered too | **no time column** | `YRBUILT` |
| GeoJSON: integer `yr` beside `Beat` 1834–2012 | no time column | no time column | `yr` |

**Behaviour that changed on purpose:** a column whose name contains `yr` is now tried when it holds
numbers, typed or as CSV text, and gets the numeric readings any hinted number gets.

**Found here, not fixed:** a CSV year column named without any hint, such as `FY` or `season`, is
still not auto-detected. `prototype` read both through the text ladder; under S15.2 they report no
time column, with or without `yr`, measured the same way as the table. `time_column=` still reads
them. Each further hint widens what the gate lets through, so which names to add is a separate
decision.

**Verified where the failure lives**, in the same replica, with this section's four new test cases
copied into each version's test file:

| `agent_runtime/` | the 39 temporal tests |
|---|---|
| `prototype` | 11 fail: this stage's original 7, the blank-row test (`Beat` chosen) and the 3 `yr` cases |
| `claude/temporal-numeric-code-columns` | 3 fail: the 3 `yr` cases, each with no time column |
| with `yr` | all pass |

The full suite in the same replica gives 1 failed, 1654 passed and 4 skipped with this change, and 2
failed, 1643 passed and 4 skipped on `prototype`, the counts of the first Linux CI run. The failure
left is `test_distance_band_without_a_threshold_leaves_no_island`, the platform-rounding failure
`prototype` has too, which a separate change fixes; the one this change and its parent remove is
`test_csv_with_coordinates_flows_through`. The development machine (pandas 2.2.3) passes the 39
temporal tests as well. Nothing was deployed.

### Stage S15.9 A count in UTC says so

*2026-10-03, `claude/temporal-utc-clock-label`.*

This fixes the first item in S15.6's *Found here, not fixed*. `time_series(freq="hour_of_day")`
labelled its axis *"hour of day (local clock time)"*, but S15.5 converts every time that carries a
UTC offset to UTC before any tool counts it, so for such a column the profile was a UTC one.
Through the tool, on 12 input shapes and 4 frequencies, the development machine (pandas 2.2.3) and
the deployed container (pandas 3.0.5) gave the same answers. In that container the module deployed
today, from before S15.1, gives the same counts under the same label on the 9 shapes it reads in
full.

* **Hours moved under a label that said they had not.** `09:00:00-06:00` on two days counted at
  hour 15. A 17:00 peak, written `-06:00` in winter and `-05:00` in summer, split into the UTC
  hours 23 and 22.
* **Days and months moved too**, under labels that named no clock: 20:00 and 21:00 on a Monday at
  `-06:00` counted as Tuesday, 20:00 on January 31 at `-06:00` counted in February, and the
  Monday evening fell in the day bucket 2026-01-06.
* **Every input that reaches the UTC clock did the same:** `Z`, RFC 2822's `-0600`, epoch seconds,
  which count from 1970 in UTC, and a GeoJSON's ISO times, which GDAL types itself. One offset
  arrives as `datetime64[ms, UTC-06:00]`. Offsets that differ arrive already converted to
  `datetime64[ms, UTC]`, by pyogrio's default `mixed_offsets_as_utc=True` (0.12.1 and 0.13.0).
* **Nothing told the model.** The label existed only in the PNG, and the JSON the model reads
  never said which clock its periods were in.

**Kept in UTC, and said so.** The alternative, weighed and turned down on 2026-10-03, was to
count the profiles by each row's own wall clock. It could not reach every input. The offset
survives in a CSV's text and in a one-offset GeoJSON's type. An epoch number never had one, and a
GeoJSON whose offsets differ loses them in `read_vector`, which every geo tool shares, before this
module sees the frame. Those would have stayed UTC and needed this label anyway. It would also
have split the clock: hour of day local, while `freq=day`, `filter_by_time`'s windows,
`compare_periods`, `temporal_hotspots` and S15.6's `summary_statistics` stayed UTC. The
Monday-evening row would have been Monday in one chart and 2026-01-06 in the next. UTC costs what
the list above shows: a year of a daylight-saving feed still splits a local peak across two UTC
hours, and whoever reads the chart has to shift it.

**The change:**

* `_clock` names the clock of a parsed column. It returns `"UTC"` for an epoch number, a type
  with a zone, or text with a zone after its time of day, and `"local"` for any other time,
  which is the clock time it was written in. It returns nothing when nothing parsed. One value with an offset makes
  the column UTC, because S15.5 reads the values without one as UTC too.
* `_profile` reports it as `clock`, so it appears in the `parse` block of every temporal tool and
  in each `detect_time_column` candidate. `detect_time_column`'s note ends in "(UTC)".
* `time_series` adds "(UTC)" to every axis whose times are UTC ones, both the periods and the
  three profiles, and keeps "hour of day (local clock time)" for times as written. It also adds a
  `clock_note`. Its tool description, which the model reads, says that times with an offset and
  epoch numbers are counted in UTC.
* No count changed on any of the 12 shapes, on either version.

**How a zone is found.** Once `utc=True` has converted the values, pandas no longer shows which of
them carried a zone, so `_clock` reads the text (`_ZONE_SUFFIX`). It looks for a time of day
followed by an offset, `Z`, `UTC` or `GMT`, at the end of the text or before only a year, as in
Twitter's `created_at` (`Mon Jan 05 09:00:00 -0600 2026`), or a comment, as in an email's
`-0600 (CST)`, which pandas 3 reads and pandas 2.2.3 does not. A date alone does not count, or
`2026-01-05` would end in an offset of `-05`. The check was run against pandas' own reading of
6,104 generated strings: ten date layouts with eleven times of day after a space or a `T`, and the
same dates alone, each with one of 23 zone forms or none; Twitter's and the email's layouts with
the same zone forms; and eight written by hand. Of the strings pandas reads with a zone, 3,671 on
2.2.3 and 3,815 on 3.0.5, `_clock` calls none local. It calls 471 strings UTC on 2.2.3, and 391 on
3.0.5, where pandas reads no zone. All but 2 of those carry a zero offset that pandas ignores,
such as `GMT` or a lowercase `z`, so their clock as written is UTC anyway. The other 2 are a date
with no time, `January 5 2026 -06:00` and its `-0600` form, in which pandas reads the offset as
the time of day: both become 06:00 with no zone.

**Revised during the work**, twice:

* **Every row was tested.** The first version ran the pattern on every row. It took 0.29 s for
  100,000 ISO times with no offset, seven times the 0.04 s that parsing them takes and a third of a
  whole `time_series` call on them (0.91 s below), and 0.48 s for Chicago's format. The pattern
  only ever asks for "a digit", so it now runs once per layout, on the text with every digit set
  to 0. A column of distinct ISO times has one layout and Chicago's format has two. The layouts
  give the same answer as the text for every string of the corpus above, as they must, since the
  pattern names no particular digit.
* **The zone had to end the text.** An independent audit of this entry found that Twitter's
  `created_at` was converted to UTC and still called local, which is the defect this section
  fixes, in another layout. Anchored at the end, the pattern missed 169 strings of the corpus that
  pandas 2.2.3 reads with a zone, and 313 on 3.0.5, which also reads the email layout. It now lets
  a year or a comment follow the zone and misses none. The timing below was taken with the
  end-anchored pattern; the widened one runs on the same few layouts.

**Cost**, interleaved in one process in the deployed container, as the median of five rounds,
with 100,000 distinct values read from a CSV upload through GDAL:

| 100,000 values | resolve the column, before | after | `time_series`, before | after |
|---|---|---|---|---|
| ISO, no offset | 0.05 s | 0.13 s | 0.91 s | 1.00 s |
| ISO, one offset | 0.44 s | 0.53 s | 1.31 s | 1.39 s |
| Chicago format | 5.35 s | 5.42 s | 6.22 s | 6.28 s |
| ISO date only | 0.05 s | 0.12 s | 0.89 s | 0.95 s |
| half with an offset, half without | 0.36 s | 0.45 s | 1.26 s | 1.33 s |

The clock costs 0.07–0.09 s per 100,000 rows, which is 1–10% of the call. Setting the digits to 0
takes 0.05 s of that, and numpy's `char.translate` was no faster, at 0.08 s. The load average stayed
under 1.1 on 8 cores.

**Verified where the failure lives:**

| | before (`prototype`) | end-anchored pattern | after |
|---|---|---|---|
| deployed container (pandas 3.0.5), the 57 temporal tests | the 15 new tests fail | 1 fails | all pass |
| development machine (pandas 2.2.3), the 57 temporal tests | the 15 new tests fail | 1 fails | all pass |
| development machine, full suite | 1915 passed, 4 skipped | | 1930 passed, 4 skipped |

Fifteen tests are new, and all 15 fail before on both versions. The hour-of-day test fails at
its label: *"hour of day (local clock time)"* where *"hour of day (UTC)"* is expected. Its counts
pass, because they did not change. The other 14 fail at the `clock` field they read. The one the
end-anchored pattern fails is Twitter's `created_at`. Together the 15 tests cover:

* three offset times through `time_series`, counted in UTC, with the hour, weekday, day,
  month-of-year and week axes all saying so, and `filter_by_time`'s report naming the same clock;
* text without an offset, which keeps its label;
* the `clock` of twelve CSV shapes, among them a date ending in `-05`, epoch seconds as text,
  Twitter's `created_at`, and asctime's layout, which has a year but no offset;
* a GeoJSON's typed zones.

In the deployed container, each version was `prototype`'s whole `agent_runtime/` with that
version's module, imported from `/tmp` ahead of `/app`, because the module now imports layer-key
helpers (Stage 20) that the deployed `/app` does not have yet. `diff -rq` between the versions
named only that file, and it was the same container, by its creation time, from the first run to
the last. The development machine ran copies of the test file outside the repository, so each
version imported only its own module. Nothing was deployed.

**Found here, not fixed:**

* **pandas reads an offset after a date with no time as the time of day**, on both versions:
  `2026-01-05 -06:00` and `January 5 2026 -06:00` both become 06:00 with no zone. `_clock` calls
  the first local and the second UTC, because `5 2026` looks like a time to it. Neither text has
  a time to label, and the parse itself is the defect.
* **`detect_time_column` auto-detects on the first 4,000 rows**, as it always has for the span
  and the parse rate. Its `clock` misses an offset that first appears after them, where every
  other tool reads the whole column.
* A time written without an offset but meant as UTC, as from a feed that drops the `Z`, is called
  local, because nothing in the data says otherwise. The same holds for a typed column with no
  zone.
* `summary_statistics(by=, period=)` buckets the same UTC times (S15.6), and its description says
  so for an offset. Its result does not name the clock of the column at hand, and epoch numbers
  are UTC there too.
* `compare_periods` and `temporal_hotspots` name their periods (`2026-07`) without a clock, so
  `parse.clock` is the only place theirs shows.

---

## Stage 16 — Six tests only the Mac passed {#stage-16}

A replica of the deployed `agent-api` Python environment was built on 2026-10-01 and again on
2026-10-02: `python:3.11-slim` for linux/amd64, the image's GDAL apt layer, `requirements.txt`
installed with the running container's `pip freeze` as constraints, and the `en_core_web_sm`
3.8.0 wheel. Its own `pip freeze` matches the deployed container's (image `deeb331964f6`) on 176
of 177 lines; the missing one is `py-spy`, which the real Dockerfile adds in a later layer. Five
tests that pass on the development Mac fail in it, and an image built from
`rag_pipeline/Dockerfile` fails a sixth. Each passed on the Mac because the Mac lacks something
production has, or has something production does not.

| test | why the Mac passed it | which side was wrong | fixed in |
|---|---|---|---|
| `test_csv_with_coordinates_flows_through` | pandas 2.2.3, whose nanosecond range turns `"1234"` into NaT | **the code**. In the replica, a CSV with one blank date in four rows gets `Beat` as its time column, and `filter_by_time(start="2026-07")` answers `ok` with 0 matches | `claude/temporal-numeric-code-columns` (stage 13 there) |
| three in `test_spatial_locations.py` | no spaCy model, so the capitalization fallback ran | **the code**. Production's NER path skipped the vocabulary and the normalization the fallback applies | this stage, S16.1 |
| `test_distance_band_without_a_threshold_leaves_no_island` | the Mac's floating point kept a pair that sits exactly on the threshold | **the code**. The threshold had no margin | `claude/distance-band-no-island` (stage 14) |
| `test_pyqgis_available_probes_worker_python` | no QGIS installed | **the test**. It assumed the machine had no QGIS | this stage, S16.2 |

The island's cause was measured again in the replica rather than taken from the stage 14 branch.
The automatic threshold, 110,884.46616304158 m, is bit-identical on both machines. The Mac
projects the critical pair's easting one ulp higher (`0x1.e7c562adf9522p+19` against
`...9521p+19`). On both machines the square of the threshold is one ulp below the pair's squared
distance as Python computes it. The Mac's KD-tree keeps the pair anyway and the replica's drops
it: 146 links and no island against 144 links and one. With stage 14's relative pad of 1e-9,
both give 146 links and no island.

### Stage S16.1 Production's NER path never saw the fallback's filters

`extract_locations_from_query` (`rag_pipeline/search/spatial.py`) turns a question into the
place names it geocodes. It has two paths. Where `en_core_web_sm` is installed, as in the agent
image, it offers spaCy's GPE, LOC and FAC entities. Where it is absent, as on the Mac and in CI,
it offers capitalized phrases filtered through `_NOT_PLACES`. The fallback produces exactly the
three tests' expectations: with the model uninstalled in the replica, all 15 tests in the file
pass. With the model, measured on spaCy 3.8.16 and `en_core_web_sm` 3.8.0, the NER path differs
in two ways.

* **It keeps the article.** "the Great Plains" (FAC), "the Chesapeake Bay" (LOC), "the United
  States", "the Gulf of Mexico", "the Rocky Mountains" and "the Great Lakes" all come back with
  the "the". The fallback has never offered it, so the same place reached the geocoder and
  `_BBOX_CACHE` under two spellings, depending on which path ran.
* **It labels formats, tools and agencies as places.** "GeoJSON" is a GPE in three of the
  queries below, and "NetCDF", "MODIS", "USGS", "LAS" and "Python" are GPEs elsewhere. Every
  one is in `_NOT_PLACES`, whose comment says these terms are never places, but only the
  fallback consults that set. So for "convert a GeoJSON to a COG with GDAL" the deployed
  extractor offers "GeoJSON" to Google's geocoder, which is paid and rate-limited, and a box that
  came back would scope the spatial search to wherever Google put it.

The tests stated the intended behaviour and the code was wrong. NER cannot know that a file
format is not a place, and the vocabulary that says so was skipped on the one path production
runs. The article is the weaker half. Whether it ever changed what Google returned was not
measured, because that takes paid calls, so dropping it is normalization: one spelling per place,
whichever path ran. The changes are these:

1. A leading **lowercase** "the" is dropped from an entity (`_without_article`). A capitalized
   one is kept. NER returns "The Hague" as a GPE, and at the start of a query a capital "The"
   cannot be told apart from a name.
2. An entity whose every word is in `_NOT_PLACES` is dropped (`_only_non_places`).
3. Dropping such an entity does not open the fallback, which is for text NER could not parse,
   such as the search peer's keyword form. Here NER parsed the sentence and found only a file
   format. Falling back would offer the capitalized words instead: "Convert" for "Convert a
   GeoJSON to a COG with GDAL", where spaCy reads "Convert" as a PERSON.

**Measured on 176 queries in the replica, with the real model.** The queries are the file's
test queries, 30 written around articles, 32 around technical terms, GeoAnalystBench's 44
distinct task titles and its 50 instructions, and the 10 prompts in
`geopathfinder_top10_tasks.csv`. 21 of them change. In 12 a leading "the" goes, and in 9 a
technical term goes (GeoJSON 3, Python 2, and one each of USGS, MODIS, LAS and NetCDF). No
candidate is added and no place is lost: where a technical term sat beside a place, Colorado and
Chicago remain. Six queries go from one non-place candidate to none. For scale, the deployed
container logged 9 candidates resolved to a box between its start (2026-10-01 15:15 UTC) and this
measurement, and none of them begins with an article or is a technical term.

The three tests pass as written, now on both paths. Ten new tests give the NER path the entities
the model returned, through a blank English pipeline with those spans set, so the path
production runs is tested on machines without the model. Against the old code, 8 of the 10 fail
on the Mac.

Found and **not** fixed, because each needs its own measurement:

* **The fallback offers a request's first word.** It takes any capitalized word that is not in
  `_NOT_PLACES`, and an imperative request starts with one. 30 of the 44 GeoAnalystBench task
  titles and 7 of the 10 geopathfinder prompts name no place that NER finds, and each offers its
  first word as a place: "Identify", "Use", "Find". Whether Google returns a box for these was not
  measured, because that takes paid calls.
* NER also labels "Kriging" (LOC), "Tsunami" (GPE) and "node" (GPE) as places, and no vocabulary
  covers them.
* CI as proposed on `claude/ci-deployed-constraints` runs the fallback path, not production's.
  The freeze's `en_core_web_sm @ <url>` line constrains a package that nothing requests, so pip
  installs no model. The new NER tests are what cover production's path there.

### Stage S16.2 A test that assumed QGIS was absent

`test_pyqgis_available_probes_worker_python` set `QGIS_PYTHON_BIN` to a nonexistent path and
expected `pyqgis_available()` to be False. But `qgis_python_candidates()` falls back to
`sys.executable` and then `/usr/bin/python3` on purpose, so that a developer's `.env` naming
QGIS.app does not disable PyQGIS inside the container. In the agent image `/usr/bin/python3` is
the distro Python 3.13.5 that `python3-qgis` installs into, in the deployed container as in a
fresh build, so the probe found QGIS, and the test failed in every image with QGIS. The code was
right. The test now pins the whole candidate list, and a fresh probe cache, instead of one
environment variable. No production behaviour changes.

In an image built from `rag_pipeline/Dockerfile` (linux/amd64, 2026-10-02),
`test_qgis_headless_tools.py` went from 1 failed and 20 passed to 21 passed.

### Stage S16.3 Verification, and what is not deployed

| where | tree | failed | passed | skipped |
|---|---|---|---|---|
| Mac (arm64, Python 3.13.5, pandas 2.2.3, no spaCy model) | `prototype` | 0 | 1645 | 4 |
| Mac | this branch | 0 | 1655 | 4 |
| Mac | this branch with the temporal and island fixes | 0 | 1662 | 4 |
| replica (amd64, the deployed versions) | `prototype` | 5 | 1640 | 4 |
| replica | this branch | 2 | 1653 | 4 |
| replica | this branch with the temporal and island fixes | **0** | 1662 | 4 |

The two failures on this branch alone are the temporal and island tests, which
`claude/temporal-numeric-code-columns` and `claude/distance-band-no-island` fix. "With the
temporal and island fixes" means with those two branches' code and tests applied. They touch no
file this stage touches. Each suite run mounted a fresh copy of the tree. An image built from
`rag_pipeline/Dockerfile` the same day fails exactly the six on `prototype` (6 failed, 1639
passed, 4 skipped). Its pip layer resolved that day's versions rather than the deployed ones, so
it is the reference only for the QGIS test.

Nothing was deployed. The running image still offers "GeoJSON" to the geocoder.

---

## Stage 17 — The image installs a list, not a laptop {#stage-17}

`reproject_vector` failed on every call in the deployed agent, and nobody had noticed. It writes
GeoParquet, which needs pyarrow, and the image had no pyarrow. Chasing that turned up more
packages the code reaches for and the image lacks, most of them latent, because only ingestion
uses them and ingestion does not run in the container yet.

### Stage S17.1 Why a missing declaration shows only in production

`rag_pipeline/Dockerfile` installs `requirements.txt` and nothing else. A development machine has
far more: anaconda's own packages, plus whatever `pip install --user` left in `~/.local`. Code
that reaches for a package the file never names therefore passes every local test and every
manual check, and fails only in the container.

Two properties of the code hid it further. None of these packages is imported at module scope,
and pyarrow is never imported *by name*: pandas and geopandas load it inside `to_parquet` and
`read_parquet`, where an import grep cannot see it. And where the absence does bite, most of the
code degrades instead of raising: a pickle instead of parquet, an empty string instead of a
PDF's text, a note instead of a NetCDF file's variables.

| package | reached from | in the deployed image, without it |
|---|---|---|
| pyarrow | `reproject_vector` on every call; `vector_spatial_join` above `AGENT_GEOJSON_MAX_FEATURES`; `read_vector`, the temporal tools and `extractors/geo_handles.py` reading parquet back | `reproject_vector` answered `Missing optional dependency 'pyarrow.parquet'` every time; `geo_handles` silently wrote pickles that only it can open |
| pypdf | `publication_extractor` | every PDF read as empty text, filed under the note `no_text_extracted`, which does not say why |
| python-docx | `publication_extractor` | every `.docx` read as empty text, the same way |
| xarray | `data_extractor` | every NetCDF, HDF or GRIB file answered `raster reader unavailable/failed` |

All four were confirmed inside the deployed `agent-api` container on 2026-10-01: each import
raises `ModuleNotFoundError`, and `GeoDataFrame.to_parquet` raises the error above. pyarrow was
never declared. No commit ever added it to `requirements.txt`, and a local image built on
2026-06-25 lacks it too. The parquet writes date from `421fc8da` (2026-06-12).

### Stage S17.2 Why the suite never caught one

A replica of the deployed environment was built by installing `requirements.txt` into
`python:3.11-slim` (amd64), with the deployed container's own `pip freeze` as constraints. Its
freeze matches production's in 175 of 176 packages; the one missing, py-spy, comes from a later
layer of the real Dockerfile. The full suite inside it gave **5 failed, 1640 passed, 4 skipped,
and not one failure was an import error.** Nothing in the suite reached any of the four:

- `test_spatial_join`'s three points stay under the GeoJSON limit and come back as GeoJSON, and
  no test called `reproject_vector`. So the vector tools' tests pass without pyarrow, in the
  replica as on dev. Dev's pyarrow was never what made them pass.
- No test touched `publication_extractor`, `data_extractor` or `geo_handles` at all.

A CI job pinned to the deployed freeze would therefore have caught none of them. Two tests in
`test_langchain_geo_tools.py` now cover the parquet round trip: `reproject_vector` writes it and
`inspect_vector` reads it back, and a spatial join over the limit does the same.
`test_declared_dependencies.py` covers the rest. **None of them uses `importorskip`,
deliberately:** a skip is exactly how a missing package passes. In the replica all six fail, and
none skips:

| test | in the replica |
|---|---|
| reproject round trip; spatial join over the limit | `ImportError: Missing optional dependency 'pyarrow.parquet'` |
| `geo_handles` frame passing | `assert '.pkl' == '.parquet'` |
| PDF text | `assert 'Flood exposure by census tract' in ''` |
| `.docx` text | `ModuleNotFoundError: No module named 'docx'` |
| NetCDF metadata | `raster reader unavailable/failed: ModuleNotFoundError: No module named 'xarray'` |

With the four packages added, all six pass.

The five replica-only failures are the same gap running the other way: there, dev is *older*
than production. They are not fixed here, and a CI job pinned to the deployed freeze will see all
five. Each was checked by changing one package in the replica to dev's version.

| failing test | dev | deployed | swap that makes it pass |
|---|---|---|---|
| `test_csv_with_coordinates_flows_through`, a stray `Beat` column | pandas 2.2.3 | pandas 3.0.5 | pandas 2.2.3 |
| three in `test_spatial_locations.py`, e.g. `'the Great Plains' == 'Great Plains'` | no spaCy model, so the regex fallback | `en_core_web_sm` | removing the model |
| `test_distance_band_without_a_threshold_leaves_no_island` | | | **none found.** Dev's pandas, numpy, scipy, esda, libpysal, geopandas, pyogrio and scikit-learn each still fail. Cause not established. |

### Stage S17.3 The pins

The four are pinned, unlike most of the file, because each version was checked against what
production runs. Installed on top of the replica, with the deployed freeze as constraints, they
add exactly four packages and move none of production's. pyarrow 25.0.1 is the sandbox image's
version (`iguide-codeexec`), which reads the same files. pypdf 6.6.2, python-docx 1.2.0 and
xarray 2026.7.0 are the versions `backend_swap`'s lock pinned when its Linux CI went green at
`4e8d327`.

### Stage S17.4 What this stage did not fix

- **xarray opens NetCDF3 and nothing newer.** Its only file engine in the image is scipy.
  NetCDF4/HDF5 needs `netCDF4` or `h5netcdf`, GRIB needs `cfgrib`, and neither dev nor the image
  has any of them, so this is a format `data_extractor` has never read rather than a missing
  declaration. rasterio's GDAL in the image does have netCDF, HDF5 and GRIB drivers, but
  `data_extractor` sends those extensions to xarray alone.
- **`data_extractor` reads `ds.dims` as a mapping**, which xarray 2026.7 warns will become a set
  of names. The pin holds it. A bump past that change would fail silently into the same
  `raster reader unavailable` note; `ds.sizes` is the fix.
- **pystac-client** is on dev and not in the image, but nothing reaches it: STAC is commented out
  of `_DEFAULT_PROVIDERS`, and neither caller of `get_opengeodata_results` passes providers.
- **colbert** is imported at module scope by `rag_pipeline/reranker.py`, which only
  `scripts/demo_reranker.py` imports, and `scripts/` is not copied into the image.
- **Twelve packages are imported directly but declared nowhere**, arriving only as somebody
  else's dependency: numpy, pyproj, pyogrio, pillow, scikit-learn, Werkzeug, uvicorn, PyYAML,
  anthropic, affine, langgraph-checkpoint and langgraph-prebuilt. None is missing today; each
  stays only as long as its parent keeps bringing it.

### Stage S17.5 Three more, found by scanning against the replica

The replica's suite raised no import errors, so the rest came from a static pass over every
import in the five packages the image ships, plus every pandas or xarray call that loads an engine
on demand (`to_parquet`, `read_parquet`, `read_excel`, `open_dataset`), each checked in the
replica. Three more packages are reached by the code, present on dev, and absent from the image:

| package | reached from | in the image, without it | on dev |
|---|---|---|---|
| openpyxl | `detect_time_column` and `time_series` on a `.xlsx` with no coordinate columns. GDAL opens the file, `read_vector` refuses a table without coordinates, and `_read_plain_table` falls back to `pd.read_excel`. | ``ImportError: `Import openpyxl` failed``. With it, the same upload gives three monthly periods. | 3.1.5, from anaconda |
| mapclassify | `choropleth_image(scheme=...)`, which the analysis peer binds whether or not files are attached | the scheme is dropped and a continuous ramp drawn, and nothing in the result says so | 2.10.0, from `~/.local` |
| IPython | `notebook_extractor`, at ingestion | a regex fallback. Of seven typical cells, `np.mean?` and a `!command` inside a loop fail to parse; IPython parses all seven. | 8.30.0, from anaconda |

openpyxl and mapclassify are live on the deployed agent's path; IPython is latent, like the
readers. openpyxl 3.1.5 and mapclassify 2.10.0 match the sandbox image. IPython 8.30.0 is dev's
version, the one the notebook front end was written against. Each has a test in
`test_declared_dependencies.py` that fails in the replica: the spreadsheet test cannot even write
its fixture without openpyxl, `choropleth_image` never passes `scheme` to the plot, and
`transform_cell` cannot parse either cell. With all seven pins on top of the replica, the install
adds 20 packages, the seven plus 13 dependencies (12 of them IPython's), and moves none of
production's.

Not declared, because it never worked on dev either: `.xls` needs xlrd, which neither dev nor the
image has, and the GDAL inside the pyogrio wheel has no XLS driver.

### Stage S17.6 Building it, and what the next deploy will change

The real `rag_pipeline/Dockerfile`, built from this `requirements.txt` on `python:3.11-slim` for
amd64, installs all seven, and a GeoParquet round trip works inside the result. The full suite
inside that image gives **6 failed, 1648 passed, 4 skipped.** Every new test passes and no failure
is an import error. The six are the replica's five plus `test_pyqgis_available_probes_worker_python`,
which fails in any image with QGIS installed, with or without this change: it points
`QGIS_PYTHON_BIN` at a missing interpreter and expects "unavailable", while
`qgis_python_candidates()` deliberately falls back to `/usr/bin/python3`, which has QGIS. It fails
the same way with the unmodified tree, and in a local image built on 2026-06-25.

**Deploying this changes more than these seven packages.** A changed `requirements.txt`
invalidates the image's pip layer, so the build that ships it re-resolves every unpinned name in
the file to whatever is newest that day. Against the deployed freeze, the fresh build changes 42
packages, none by a major version, and adds 21: the 20 above, plus opentelemetry-api, now pulled
in by an upgraded dependency. The moves most likely to change behaviour:

| package | deployed | fresh build |
|---|---|---|
| openai | 3.14.1 | 3.23.0 |
| anthropic | 1.6.0 | 1.11.0 |
| langsmith | 0.12.6 | 0.14.3 |
| langchain, langchain-core, langchain-openai | 1.4.1, 1.6.3, 1.6.2 | 1.4.3, 1.6.6, 1.6.7 |
| geopandas | 1.1.4 | 1.2.0 |
| sentence-transformers | 6.0.1 | 6.1.0 |

Installing with the deployed freeze as constraints ships only the additions, as the replica
shows. That is the job of a lock file, like the one on `backend_swap`; this stage does not add
one.

---

## Stage 18 — Testing what is deployed {#stage-18}

Until this stage the test suite ran in one place, the development Mac. It had never run in the
environment the deployment runs, which is Linux x86-64 with CPython 3.11
(`rag_pipeline/Dockerfile` is `python:3.11-slim`), and nothing recorded what that environment's
packages were.

### Stage S18.1 The deployed stack was an accident of build day

`requirements.txt` names 42 packages and pins none of them exactly. 35 are bare names, among them
geopandas, shapely, fiona, rasterio, libpysal and pandas; seven carry only a lower bound. numpy
and scipy are not named at all, because they arrive transitively. So the image's
`pip install -r requirements.txt` installed whatever was newest on the day it was built, and the
result was written down nowhere. Until this stage, "the deployed stack" existed only inside the
running container.

How fast that accident drifts, measured: the running image was built on 2026-09-22. Resolving
the same `requirements.txt` unpinned nine days later (2026-10-01, CPython 3.11.16, x86_64)
already differs from it on 42 of the 175 packages both contain, geopandas 1.1.4 → 1.2.0 and
pandas 3.0.5 → 3.0.6 among them, and adds a package the image does not have at all
(`opentelemetry-api`). A CI job that installed `requirements.txt` bare would have been testing
that stack, which nobody runs.

`constraints.txt` is now that record: the running `agent-api` container's `pip freeze`, 177
packages, taken 2026-10-01 from image `deeb331964f6` (built 2026-09-22; CPython 3.11.16,
x86_64), committed verbatim under a header that says how to retake it. Before committing it was
checked against the live container again, and the two freezes hash identically.

**The lock comes from the image, never from a development machine.** A lock frozen on the Mac
describes the Mac. `origin/backend_swap` has one, and it disagrees with the deployed image on 34
of the 40 packages the two share: pandas 2.2.3 against 3.0.5, numpy 2.1.3 against 2.4.6. Its
rasterio 1.5.0 pin needs Python 3.12 or later, so it could not install on any 3.11 build, and
nobody noticed until that branch's CI first ran (`51035b2`). The Mac also supplies pypdf,
python-docx and xarray from `~/.local` (`backend_swap` `4e8d327`), so a suite that is green
there says nothing about a build without them.

### Stage S18.2 CI installs through the lock

`.github/workflows/verify.yml` runs `python3 -m pytest rag_pipeline/tests/ -q` on
`ubuntu-latest` with CPython 3.11, after `pip install -r requirements.txt -c constraints.txt`. It
needs no secret, because `conftest.py` already replaces `load_dotenv` with a no-op (S9.7).

A constraint binds only what is requested. A requirement added after the freeze therefore
floats to latest-at-run-time while everything else stays pinned, and CI would test a mix that is
neither deployed nor latest without saying so. A step after the install prints every installed
`name==version` that the lock does not contain. It warns rather than fails, because until the
next deploy there is no deployed version to pin the newcomer to.

### Stage S18.3 What the first Linux run found

The first run (`36943761445`, on `ubuntu-24.04` with CPython 3.11.16, the deployed interpreter
exactly) installed all 175 packages at the deployed versions and reported:

| | passed | failed | skipped |
|---|---|---|---|
| development Mac, its own versions | 1645 | 0 | 4 |
| CI, the deployed versions | 1643 | 2 | 4 |

The four skips are the same opt-in live-service tests in both. Before the push, the workflow's
steps were run verbatim in a `python:3.11-slim` container on x86-64, which gave the same counts
once it had the system library described below.

**The Mac's baseline was measured on a stack that is not deployed.** Of ten version-sensitive
packages, eight differ: pandas 2.2.3 against 3.0.5, numpy 2.1.3 against 2.4.6, scipy 1.15.3
against 1.17.1, libpysal 4.15.0 against 4.14.1, and fiona is not installed there at all. One of
the two failures comes from that difference rather than from the platform, and it is the one
that matters in production:

* **pandas 3 parses years before 1677, so four-digit codes became dates.**
  `test_csv_with_coordinates_flows_through` expects `detect_time_column` to ignore `Beat`, a
  column of police beat numbers; on the deployed versions it lists it as a time candidate. Two
  things combine. GDAL reads a CSV's columns as text, so the guard in `_candidate_columns` that
  skips numeric columns without a time-like name never sees a number. And
  `pd.to_datetime(..., errors="coerce")` turns `"1234"` into NaT on pandas 2, whose nanosecond
  timestamps cannot reach before 1677, but into 1234-01-01 on pandas 3, which infers microsecond
  resolution. Ranking sorts by parse rate before the name hint, so the code column wins whenever
  the real date has a gap. Measured on the deployed versions: with one blank date in four rows,
  `detect_time_column` chooses `Beat` (parse rate 1.0) over `Date` (0.75); pandas 2.2.3 chooses
  `Date`. The deployed agent does this today. The fix is a separate change.
* **The distance band sits on a tie.** `test_distance_band_without_a_threshold_leaves_no_island`
  passes on macOS/arm64 and leaves one island on Linux x86-64 with identical libpysal 4.14.1,
  scipy 1.17.1 and numpy 2.4.6; it was reproduced inside the deployed container on 2026-10-01.
  `analysis_spatial_stats_tools.py` passes `min_threshold_distance` to `DistanceBand` exactly,
  and the margin on the test lattice is 0.0 m. The fix (pad the threshold by a relative 1e-9) is
  a separate change, and the test is deliberately not skipped in the meantime.
* **rasterio and fiona need a system library the slim base image lacks.** Their wheels bundle
  GDAL but link the system's `libexpat.so.1`, and `python:3.11-slim` has none, so
  `import rasterio` fails there. Under pytest 9 a module that is present but cannot load is a
  collection error, not a skip, so that session stopped at `test_raster_routing.py` with no test
  run. The deployed image has the library only as an automatic dependency of its GDAL and QGIS
  apt layers (`libgdal36`, `libqgis-core3.40.6`, the distro `python3.13-minimal`, among others).
  Dropping those layers looks safe, since the wheels bundle GDAL, and would leave rasterio and
  fiona unimportable. GitHub's runner has the library (both import there), so CI on the runner
  does not see this; a job built on the slim image would.
* **The missing extraction readers are invisible to the suite.** pypdf, python-docx and xarray
  are imported by `extractors/` and are absent from both `requirements.txt` and the image.
  Nothing fails, because the readers catch the ImportError and degrade quietly (empty text for a
  document, a "reader unavailable" note for a dataset), and no test in `rag_pipeline/tests` hands
  them a PDF, a .docx or a NetCDF file. A green run does not mean the deployment can read those
  formats. Declaring them is a separate change.

The workflow also imports every module the suite `importorskip`s before running it. That call
skips when a module is absent, so a package dropped from the install would turn whole spatial
modules into skips and leave the job green with far fewer tests.

### Stage S18.4 The images install through the lock

The first version of this stage left the image installing unpinned, because installing through
the lock changes what the next deploy installs. That decision is taken here.
`rag_pipeline/Dockerfile` (agent-api), `MCP_server/Dockerfile` and
`metadata-extraction-server/Dockerfile` now copy `constraints.txt` in beside `requirements.txt` and
pass `-c constraints.txt` to every `pip install`. A rebuild therefore reproduces the versions the
deployment runs. Before, each rebuild resolved that day's newest, and nine days after the
2026-09-22 build 42 of 175 packages had already moved (S18.1).

**What the next deploy installs changes in one direction: it stops upgrading.** On 2026-10-02 the
deployed agent-api container still matched the lock line for line, so the rebuild that ships this
change reinstalls the same 177 versions. Its pip layer reruns once, because the `COPY` above it
changed. Without this change, the next deploy that touches `requirements.txt` re-resolves the
whole stack. For PR #36's seven new packages that meant 42 moved packages; with it, the same
deploy adds the new packages and moves nothing else. The cost is that upstream fixes no longer
arrive by accident of build day. An upgrade is now a change to the lock, and CI tests it like any
other change.

**The spaCy model goes through the lock too.** `python -m spacy download en_core_web_sm` became
`pip install -c constraints.txt en_core_web_sm`. `spacy download` fetches spaCy's compatibility
table from GitHub at build time and installs whichever model version that table names for the
installed spaCy, with no lock and no hash check. A bare name constrained by the lock's direct-URL
line installs exactly that wheel instead, and pip checks the sha256 the URL carries. With one
digit of the hash changed, the image's pip 24.0 refused: `Expected sha256 0000… Got 1932…`. Today
both routes give the same wheel. The table lists only 3.8.0 for spaCy 3.8, and the wheel declares
no dependencies of its own. So the switch changes nothing now; it stops a future model release
from changing the image unannounced. py-spy likewise installs at its locked 0.4.2.

**MCP_server follows the same rule, because it installs the same file.** Its running container
was built in the same compose build as agent-api on 2026-09-22. Its `pip freeze` is the lock minus
exactly `en_core_web_sm` and `py-spy`: 175 packages, each at the locked version. So locking it
changes nothing it runs. It also keeps the two images on the same versions whenever either is
rebuilt, including the usual `up -d --build agent-api`, which rebuilds only one.
`metadata-extraction-server/Dockerfile` installs the same root `requirements.txt` and gets the
same change. It is not deployed: the VM has only a stopped container from 2026-06-12, and the
service sits outside compose's default profile.

**libexpat1 is named in all three apt layers.** `python:3.11-slim` for amd64 does not have the
package: not the tag cached here since 2026-09-19 (CPython 3.11.16, Debian 13.7), and not the one
the build pulled on 2026-10-02 (3.11.17). With the locked wheels installed on the first,
`import rasterio` and `import fiona` both fail with
`libexpat.so.1: cannot open shared object file`. The two libraries that need it are the GDALs
those wheels bundle,
`rasterio.libs/libgdal-c8c9c467.so.36.3.10.3` and `fiona.libs/libgdal-fiona-e8f6bdb0.so.35.3.9.2`.
`apt-get install libexpat1` alone fixes both. pyogrio 0.13.0 imports without it. The images keep
their GDAL and QGIS packages, which pull it in anyway, so nothing they contain changes. In the
deployed agent-api it was an automatic package that 16 others depend on, libgdal36,
libqgis-core3.40.6, python3.13-minimal and the mesa libraries among them. Naming it puts the
dependency where the next person to trim those layers will read it.

**How a new requirement is handled: it floats until the lock is retaken.** A constraint binds only
a name it lists. A package added to `requirements.txt` after the freeze resolves at build time to
its newest version that fits the pins, and so does any new dependency it brings. Nothing already
pinned moves to make room; if no version fits, the build fails with `ResolutionImpossible`. CI's
drift step (S18.2) names each floating package in a warning. After the deploy that ships it, the
lock is retaken from the running container with the command in its header. That pins the
newcomer and clears the warning. Otherwise the retake is a check: it should change nothing below
the marker, and any other difference means the image did not install what the lock says.

The newcomer is not pinned in the lock at once because its lines would be a guess. The lock's
lines come from an image's own `pip freeze`, and a newcomer usually brings dependencies of its
own: IPython brought twelve in PR #36. Writing that closure by hand predicts a resolution the
build performs anyway. Two things narrow the window instead:

* Pin the newcomer itself in `requirements.txt` when the version CI tests must be the version
  deployed, as PR #36 does. Then only its new dependencies float.
* To move a package the lock already lists, edit that one line in the same change. CI installs
  and tests it, and the retake after the deploy reproduces it.

**A package a Dockerfile installs by name must be in the lock already.** CI installs only what
`requirements.txt` asks for, so its drift step never sees py-spy or the model, and a floating one
would never be flagged. `rag_pipeline/tests/test_image_installs_through_lock.py` fails in that
case. It also fails for any `pip install` without `-c constraints.txt` or before the lock is
copied in, for `spacy download`, and for an image without `libexpat1` in an apt layer. It reads
the Dockerfiles as text and finds the images itself, so a new image is covered as soon as it
copies `requirements.txt`. Run against prototype's three Dockerfiles, it reports the five unlocked
installs (three in agent-api's) and the missing `libexpat1` in all three. Fourteen synthetic
Dockerfiles, and five for the apt reader, check that it rejects each wrong answer and accepts
each right one.

### Stage S18.5 Verified on local builds, not by a deploy

All three images were built from this change on the development Mac with
`docker build --platform linux/amd64 --pull`, emulated, on 2026-10-02. The agent-api build took
2,257 s, mcp-server 1,330 s and metadata-extraction-server 1,495 s, the three running at once.

| image | `pip freeze` inside it | against the deployment |
|---|---|---|
| agent-api | the lock's 177 lines, byte for byte, including `torch==2.14.0+cpu` and the model's URL line with its sha256 | identical to the running agent-api; the lock, the running container and the build hash alike (sha256 `ea8da91e6ce73d84…`) |
| mcp-server | 175 lines: the lock minus `en_core_web_sm` and `py-spy`, which it does not install | identical to the running mcp-server |
| metadata-extraction-server | the same 175 lines | not deployed |

Every line of each freeze is a line of the lock, so CI's drift step has nothing to report for
any of them; run inside the mcp-server image, it printed nothing. The model layer resolved the
bare name straight to the lock's URL. It read no compatibility table, installed 3.8.0 in 10 s,
and `spacy.load("en_core_web_sm")` works. `apt-mark` lists `libexpat1` as manually installed in
agent-api and metadata-extraction-server, and mcp-server names it on the same kind of install
line. In agent-api the same 16 packages depend on it as in the deployed container, and both
bundled GDALs resolve `libexpat.so.1` to `/lib/x86_64-linux-gnu/libexpat.so.1`.

The test suite was started inside the built agent-api image and did not finish. Partway through,
the Mac's disk filled and Docker Desktop stopped ("no space left on device"). The disk held
several sessions' amd64 images, these three among them, at 4 to 7 GB each. No result from that
run is recorded here. CI runs the suite on Linux under the same lock.

**The interpreter moved while the packages did not.** The build pulled CPython 3.11.17; the
deployed image runs 3.11.16, on Debian 13.6 rather than 13.7. The freeze is unaffected because
every compiled wheel here is built for cp311, not for a patch release. It is the float this stage
leaves, in S18.6.

### Stage S18.6 What this stage did not fix

* **The base image and the apt layers still float.** `FROM python:3.11-slim` is a moving tag, as
  S18.5 measured, and GDAL, QGIS and `docker-ce-cli` install whatever their archives serve on
  build day. None of that shows in `pip freeze`. Pinning the base by digest is a separate
  decision, with its own cost: security updates to the base stop arriving by themselves.
* **pip, setuptools and wheel come from the base image, not the lock.** `pip freeze` omits them,
  so the lock cannot pin them. Today they agree: 24.0, 79.0.1 and 0.46.3 in the deployed image and
  in both base tags above. torch requires `setuptools>=77.0.3`, which the base satisfies. A base
  with an older setuptools would let pip upgrade it unpinned and unreported.
* **The lock aligns versions, not the set of packages.** A requirement added later reaches only
  the images that are rebuilt. `up -d --build agent-api` leaves mcp-server without it.
* **Other images are outside this lock.** `embedding-server/` installs its own `requirements.txt`,
  and `sandbox/Dockerfile`, `Dockerfile.claude` and `Dockerfile.opencode` install bare names. The
  lock describes the root `requirements.txt` stack only.
* **CI tests the packages, not the image.** The runner is Ubuntu, not the image's Debian. It has
  no QGIS, no system GDAL, no spaCy model and no pre-downloaded embedding model, and its system
  libraries come from Ubuntu's base packages rather than the image's apt layers, which is how
  the libexpat dependency above stays hidden on it. The QGIS and Docker tests stub both out, so
  neither runs for real anywhere in CI.
* **The interpreter's patch version floats.** `setup-python` selects the newest 3.11.x it has.
  On the first run that was 3.11.16, the deployed version, but nothing holds it there; the
  install step prints which one it got.

> **Landed after the fixes it found.** Both failures recorded above were fixed before this stage merged: the island under the default distance band is [Stage 14](#stage-14), and `Beat` read as a date on pandas 3 is [Stage 15](#stage-15). Merged in that order on 2026-10-03, so the workflow's first run on `prototype` is against code that already contains both.

---

## Stage 19 — What runs in the agent's own process {#stage-19}

Every tool a peer is offered runs inside `agent-api`, and `docker-compose.yml` runs that container
as `user: root` with `/var/run/docker.sock` mounted: code executing there has root-equivalent
control of the host's Docker daemon. The sandbox in `agent_runtime/code_execution.py` (a fresh
container per run, `--network none`, read-only root filesystem, capabilities dropped) exists so
that untrusted code never runs there. One tool went around it.

### Stage S19.1 A tool that ran knowledge-base code with no sandbox

`kb_run_geofunction` (`extractors/geo_handles.py`) loaded a block with `get_kb_block(doc_id)`, cut
one function out of the block's stored source with `ast`, and `exec()`'d it in the agent process.
Block source is notebook code submitted to the I-GUIDE platform: third-party code. It was bound to
the analysis peer **unconditionally** — `default_analyze_fn` extended its tools with
`make_geo_analysis_tools()` inside a bare `try/except`, with no flag and no upload gate.

It was latent, not live. Verified 2026-10-01 in the deployed container, read-only: the model was
offered the tool, but the deployed knowledge base is the `local` backend and empty
(`agent_kb_search("flood inundation")` returned `count: 0`), so `get_kb_block` found nothing and
the `exec` was never reached. What made it urgent is the next step on the extraction branch
(`claude/extraction-integration`, "B1: one shared store"): pointing `get_kb_block` at the populated
Postgres record would have armed this `exec()` with that record's 3,830 notebook cells (the
extraction session's count) in the same commit. That branch held B1 until this landed.

| analysis-peer configuration | tools offered before | after | tools reaching an in-process `exec` |
|---|---|---|---|
| nothing attached | 38 | 37 | 1 → 0 |
| a file attached | 72 | 71 | 1 → 0 |
| unified search+analyze peer | 50 | 49 | 1 → 0 |

The search and code peers never had it; their lists (25 tools, and 35 or 65 for code) are
unchanged. Why it was bound in the first place is **not recorded**: the function and its binding
arrived in `af1ead0` ("Fix repeated search with no result"), whose message describes none of it.
It is the same commit the known-gaps list names as holding the docker-out-of-docker work.

### Stage S19.2 Dropped, not re-routed

There were two fixes: re-route the call through the sandbox, or stop offering it. It was dropped.
The extraction plan already reserves the sandbox as the execution path for generated tools, later
and behind its `AGENT_EXTRACTION` flag (its B7), so re-routing now would build that twice. The
route models are taught to use is `get_kb_block` + `execute_code`: `CODE_PEER_PROMPT` and the
`chicago-crime-analysis` skill say so, and no prompt ever named `kb_run_geofunction`.

What dropping it costs, stated now rather than discovered later:

* **The default analysis peer can no longer run KB code at all.** It has no `get_kb_block` — only
  the code peer and the unified peer do — so this tool was its one way to load a block. Reusing KB
  code is now the code peer's job, which is where the prompt that teaches it lives;
  `ANALYSIS_WORKFLOW_PROMPT` never mentioned KB code.
* **A KB loader that fetches from a URL loses its only working route in the deployment.**
  In-process code has the network and the sandbox does not, so such a loader could run through
  this tool and cannot run in `execute_code`. `CODE_PEER_PROMPT` already covers the case: when the
  data is not attached and no tool returns it as a file, the peer says so and asks for the file.

What changed:

* `make_geo_analysis_tools()` returns three tools — `kb_select_rows`, `heatmap_image`,
  `choropleth_image` — none of which executes stored source. `supervisor/graph.py` and
  `capabilities.py` are untouched, so the extraction branch's edits there do not collide.
* The function stays, for the hand-run `extractors/examples/geo_mixed_chain_demo.py` and as a
  starting point for B7, but it now **refuses** unless `AGENT_CODE_EXEC_BACKEND=local`, the switch
  that already means "run untrusted code on this host, unsandboxed". The deployment pins `docker`,
  so even a direct call fails closed before any block is read. It also left `__all__`.
* The capability atlas (`docs/spatial-toolkit.html`) lists 57 tools, not 58. Its standfirst said
  fifty-one while its footer said 58; the standfirst, strip and footer now all say 57.

### Stage S19.3 The guard tests the class, not the name

`rag_pipeline/tests/test_no_peer_execs_stored_code.py` captures the FINAL tool list each peer
hands to `create_agent` — search, analyze and code; with and without a file attached; unified;
and with MCP tools forced onto the local-import fallback — and walks each tool's code
transitively (module globals, function-local imports, closures, `functools.wraps` chains, nested
functions) for `exec`/`eval` or an importlib/runpy runner. A name check would only stop this
function coming back; this also fails for the next tool built the same way. Positive controls pin
what the walk sees, so an interpreter change that renamed an opcode cannot turn it into a silent
pass. Against the original `geo_handles.py` it fails 13 of its 42 tests; on this branch all 42
pass.

Its blind spot is an attribute call on an object it cannot type statically (`obj.run(src)`).
Running code in another process is out of scope on purpose: that is how `execute_code` reaches
its sandbox.

### Stage S19.4 What this stage did not fix

The guard found a second path on its first run. With MCP tools on and no module list — the API's
default for the search peer — and the MCP server unreachable when tools are built,
`make_langchain_mcp_tools` falls back, with nothing but a log warning, to importing the MCP tool
modules into `agent-api` (10 tools). `mcp_create_notebook_workflow_tool` is one of them: it
registers a generated tool whose body `exec()`s notebook-derived source, and the next tool build
binds that tool in-process.
Normally the same code runs in the `mcp-server` container, which has no Docker socket. The test
records it as a known gap that fails the moment the gap closes, rather than fixing it here: the
notebook workflow builder is live work, and whether to unbind it is not this change's call.

Still true: `agent-api` runs as root with the Docker socket. Every in-process tool inherits that
blast radius. This stage removes one way in, not the exposure.

### Stage S19.5 The MCP fallback stops importing tools that exec

S19.4's gap, closed on 2026-10-02. The local-import fallback in `make_langchain_mcp_tools` now
refuses three modules: `notebook_workflow_tools`, `generated_notebook_tools` and
`generic_executor_tools`. It refuses them whether they come from `DEFAULT_MCP_MODULES` (the first
two were on it) or from a request's `mcpModules`. Their tools still exist on the MCP server, and
the agent still binds them from there. Only the copies that ran inside `agent-api` are gone.

The path was reproduced before the fix. With the remote server forced unreachable, a one-cell
notebook wrote the id of the process that ran it to a file. The fallback bound
`mcp_create_notebook_workflow_tool`. Calling it registered `mcp_probe_nb` in the module globals
of `generated_notebook_tools`. The next build bound that tool (the 60 s cache TTL was cleared in
the probe), and calling it ran the notebook in the agent's own process: the id written was the
probe's own. The reproduction showed two things S19.4 had not said:

* The registered tool lives in module state. Every later request in that worker would have been
  offered it, whoever uploaded the notebook.
* `mcpModules` reaches the analysis peer's fallback unchanged, so that peer was exposed too, and
  `generic_executor_tools` could be named into either peer. Its `AGENT_ALLOW_WORKFLOW_EXEC` gate
  is an environment variable, not a sandbox.

| local-fallback configuration | tools offered before → after | MCP tools | tools reaching an in-process `exec` |
|---|---|---|---|
| search peer, MCP on, no module list (the API default) | 35 → 33 | 10 → 8 | 1 → 0 |
| search peer, `mcpModules` naming every MCP module | 39 → 35 | 14 → 10 | 3 → 0 |
| analysis peer, `mcpModules` naming every MCP module | 48 → 44 | 14 → 10 | 3 → 0 |

The other six configurations the guard captures are unchanged. The gap was latent in the
deployment. Its journal from 2026-09-22 to 2026-10-02 15:15 UTC records 35 remote MCP builds of
14 tools each and not one fallback build.

This fix was chosen over the two alternatives:

* **Unbinding by name** (`_DEFAULT_UNBOUND_MCP_TOOLS`) would also drop the remote builder. That
  builder is live work, and it runs in `mcp-server`, not here. A name list also cannot hold a
  generated tool in advance, because each one is named after its notebook. And
  `AGENT_MCP_UNBIND` replaces the default list wholesale, so `AGENT_MCP_UNBIND=none` would have
  bound everything back.
* **Routing generated tools through the sandbox** is where notebook-derived code should
  eventually run. The extraction plan already reserves that for generated tools (its B7). It does
  not fix the fallback, though. The same code runs in `mcp-server`, which has no Docker socket to
  reach a sandbox through.

The set is fixed in code and is not a setting, because an override is exactly what would bring
S19.4's path back. Whether to unbind the remote builder as well was put to the maintainer and
declined. What this costs: with the MCP server unreachable, the agent has no
`mcp_create_notebook_workflow_tool` or `mcp_list_generated_notebook_workflow_tools`, and a request
naming `generic_executor_tools` gets nothing from it. With the server reachable, which covers
every build in that journal, nothing changes.

Changes to the guard:

* **The gap left `KNOWN_IN_PROCESS_PATHS`.** On the fixed code, `test_the_known_gaps_are_still_real`
  failed until the entry was deleted, which is the exit S19.4 built in for it.
* **Two configurations were added.** A request naming every module under `MCP_server/tools` is
  now captured for the search and analysis peers. The path through a named module was outside
  what the guard captured before.
* **A provenance check was added.** No peer is offered code defined in a skipped module. It holds
  where the sink scan is blind, and it covers a generated tool by module, not by name.
* **Each skipped module has a witness.** One tool per module shows that it reaches `exec`. This
  keeps the list from growing into a general switch, and from keeping a module whose `exec` has
  moved into the sandbox.

Mutation-checked:

* Removing the request-name filter fails 4 tests.
* Restoring the original behaviour (filter off, both modules back on the default list) fails 6:
  the scan and the provenance check, each for the API default and for both request-named
  configurations.
* Putting the two modules back on the default list, with the filter in place, still passes,
  because the filter alone holds.
* An unexplained module on the list fails the witness test.

The file has 58 tests, up from 42.

Found, and not fixed here:

* **Scoping still imports named modules.** When the remote server answers, a request's
  `mcpModules` still makes the agent import the named modules (`_allowed_remote_tool_names`) to
  learn which remote tools to keep. Nothing imported there is bound or called in this process.
* **`mcp-server` is unchanged.** It runs the same tools, loads `.env` and mounts the shared file
  volume. S19.4's path is closed for `agent-api` only.
* **`AGENT_MCP_UNBIND` cannot unbind some tools.** It fails for any tool whose name begins with
  `c`, `m`, `p` or `_`, which includes this builder. `lstrip("mcp_")` strips characters, not a
  prefix, so `create_notebook_workflow_tool` becomes `reate_notebook_workflow_tool` and matches
  nothing. The default list never passes through that code, and neither of its two names begins
  with one of those letters, so only an operator's override is affected.

---

## Stage 20 — A layer is what went into it {#stage-20}

*2026-10-01. Branch `claude/layer-identity-by-inputs` (S20.1–S20.6), then
`claude/layer-identity-remaining-tools` (S20.7–S20.11), cut from it.*

S7.7 made the embedding layers' ids a digest of the inputs that decide what they show. Every
other layer kept an id derived from its label or from the file it had just written, and one
re-grounded turn showed both kinds failing.

### Stage S20.1 A re-ground stacked a city on itself

A real browser run, on a local server built from prototype plus the extraction branch (the
layer code was prototype's), asked to buffer the Champaign city boundary by 2 km. The turn
re-grounded once and re-ran `admin_boundary`, `qgis_metric_buffer` and `add_map_layer`. That
run's file store and the browser's saved session record what happened:

| | first pass | re-ground |
|---|---|---|
| boundary file | `file_0224334ad1dd`, 85,497 bytes | `file_37778aec7010`, 85,497 bytes, byte-identical |
| boundary layer id | `boundary-file_0224334ad1dd` | `boundary-file_37778aec7010` |
| QGIS buffer output | `file_7e8178fd7165` | the same id, rewritten (`overwrite=True` reuses by filename) |
| `add_map_layer` copy | `file_04535529a562` | `file_33c7d10f5c71`, identical but for GDAL's `"name"` member |
| buffer layer id | `agent-champaign_city_2_km_buffer` | the same |

The session saved at the end of that turn held three layers: two identical outlines and one
buffer. The report from the run counted four. The saved state shows the buffer escaped only by
luck. `add_map_layer` set no id, so `build_map_layer` derived one from the label, and the model
happened to pass the same `name` on both passes. A renamed repeat stacks it, and the new test
reproduces four layers on prototype. The label-derived id also fails the other way: four
different buffers named "2 km buffer" (two distances, two places, one dissolved) collapse into
one layer, `agent-2_km_buffer`.

**The reason, which is general.** An identity keyed on an output artefact stacks identical
results, because every repeat writes a new artefact: a file_id, a filename, a label the model
words differently. An identity keyed on the inputs that produced the result replaces, because a
repeat has the same inputs. Those inputs must exclude everything the model words and include
everything that decides the content.

### Stage S20.2 What changed

- `map_layers.content_key` and `content_layer_id` hold the S7.7 rule, moved out of
  `rs_embed_tools._layer_id`, which now delegates. Seven golden ids pin that no embedding layer
  moved.
- `file_store.file_content_key(ref)` says what a file holds. It returns the `content_key` the
  producer recorded, else a digest of the bytes, else the reference itself. The byte digest skips
  GDAL's top-level layer-name member, which was the only difference between the run's two buffer
  copies. Producers record a key through `create_output_file_from_path(..., content_key=)`.
- `admin_boundary` records a key of the resolved level, GEOIDs, subdivision and truncation.
  `boundary_layer_id(file_id)` now keys on the file's content key, so a repeat lands on the same
  id, and `embed_zones` still rebuilds that id from either copy.
- `qgis_metric_buffer` records a key of its input's key, the distance, both CRSs, `dissolve` and
  `segments`. It still emits no layer of its own; `add_map_layer` draws it.
- `add_map_layer` and `buffer_layer` set explicit ids from their inputs. For the first these are
  the source as read, the render, the column and any sampling. For the second they are the
  source, the distance in metres, the measuring CRS and `dissolve`. `name` is excluded from both.

### Stage S20.3 Revised during the work: what counts as the input

The first version put `sibling_file_ids` in the key, and the live check in Chrome caught it. One
`add_map_layer` call passed the boundary as a "sibling" of the GeoJSON buffer, its repeat passed
none, and the same buffer drew as two layers. Siblings matter only when they are read, which is
when a shapefile is rebuilt from its parts. `langchain_geo_tools.source_content_key` now
identifies an input as it was read. A self-contained file is its content key. A shapefile is a
digest of every part staged beside its `.shp`, whichever file_ids those parts arrived under.

### Stage S20.4 Why not at the boundary, and why not suppress the repeat

`build_map_layers` is the one place every layer crosses, and the obvious home for a uniform rule.
It was rejected because only the OUTPUT is visible there. An id derived from output content
merges two different analyses that happen to produce the same features: "within 2 km" and
"within 3 km" selecting the same five hospitals would become one layer. The inputs are known only
inside the tool.

Suppressing the re-run was rejected too. The re-ground exists to recover from a wrong first pass,
and its result sometimes differs. With input-derived ids, a repeat that produces the same thing
replaces its layer, and one that differs gets its own.

### Stage S20.5 Verification

- `test_layer_identity_by_inputs.py`, 25 tests. On prototype 15 fail: 7 on the defect itself, as
  stacked or merged ids, and 8 because the new helpers do not exist there.
- The full suite: 1670 passed, 4 skipped, against a baseline of 1645 and 4.
- In Chrome, against a local server on this branch, a forced re-run of all three tools with new
  output names and a new layer name. Two layers before, two after, with the same two ids, both
  now drawn from the new files, and the buffer relabelled.

The live run also hit an unrelated local defect. After the server's first PROJ lookup, every
subprocess it forked crashed in PROJ's fork handler before exec. macOS logged eleven such crashes
between 19:11 and 19:15, and both QGIS and code execution failed until the server restarted. The
verification restarted the server between turns. This stage does not fix it.

### Stage S20.6 What the first change did not fix

Kept as written. S20.7–S20.10 close the first two items, and S20.11 says what remains.

- The rest of the spatial toolkit still takes layer ids from labels: clip, dissolve, intersect,
  erase, simplify and geometry summary, the aggregate, spatial-statistics and temporal tools, and
  `layers_for_artifacts` for the CLI peers. So does the client's artifact fallback
  (`artifact-<filename>`). Each has both failure modes.
- The embedding, terrain and prediction layers digest their input FILE ids, so a re-ground that
  re-fetches their input stacks them. `file_content_key` is the drop-in.
- `qgis_metric_buffer` writes with `overwrite=True`. That reuses the file_id of any existing output
  with the same filename, from any session, and rewrites that record's session and owner.
- In a restored session, a layer saved under an old id stacks once with its re-run under the new
  id.

### Stage S20.7 The rest of the toolkit, measured before it was changed

A probe ran each of the 18 remaining label-keyed tools on PR #38's head three times. First as
asked. Then again on re-fetched copies of its inputs, under a name the model chose. Then as a
genuinely different analysis of the same inputs (another place, distance, cell size, k or
period). All 18 stacked the renamed re-ground. 13 also merged the different analysis into the
first one's layer. The five that kept the two apart (intersect, dissolve, geometry summary,
filter_by_time, compare_periods) did so by luck of wording: their default label happens to spell
out the parameter that differed (`how`, `by`, the summary kind, the window, the two periods).

Reading the rest found three gaps the S20.6 list does not name:

- `terrain_derivative` and `inundation_at_level` keyed their layers on the raster's bbox alone,
  never on the raster. Clipping a DEM to a shape keeps the grid and its bounds and only blanks
  pixels, so the slope of a clipped DEM and of the unclipped DEM of the same box were one layer.
  Measured in the live check (S20.10): identical bounds, 131,115 against 234,496 pixels with data,
  and PR #38's formula gives both slopes `embed-slope-40_113__88_278-1d1ac13c72`. Two hillshades
  under different suns were one layer too.
- `dem_for_region` recorded WHETHER a DEM was clipped, not which shape cut it. A polygon and its
  own bounding box from geometry_summary share a box and cut different pixels.
- `embed_zones` digested its period as the caller wrote it, but the service is sent `_iso_date`'s
  dates. "2025-03".."2025-05" and "2025-03-01".."2025-05-31" are one composite and were two layers.

### Stage S20.8 What changed

Every layer producer now takes its id from a `map_layers.content_key` of its inputs and records
the same key on the file it writes, as `_finish` already did for `buffer_layer`. A later step that
reads the file then keys it by what it holds.

- Overlay. Each tool keys on its inputs as read (`source_content_key`, on the path `_load` keeps
  staged) and on its parameters: `keep_geom_type`, `how`, `tolerance_m` and `keep_topology`, the
  normalised summary kind and `per_feature`. `dissolve_layer` is the one overlay tool whose view is
  a parameter, so its key holds the view as drawn. `_resolve_view` came out of `_finish` and runs
  first, which makes `render='auto'` and `render='choropleth'` on polygons one layer.
- Aggregate, spatial statistics, temporal. Their readers delete the staging directory before they
  return, so `langchain_geo_tools.input_content_key` stages the input again with the same rules and
  keys what that reads. A self-contained file costs a path lookup. Only a shapefile assembled from
  its parts is copied twice. Each key is normalised to what the tool applied: a value column only
  when the statistic reads it, m and km as one (they write the same columns), a selection by its
  criterion, the regression model that ran rather than the one requested, a weights parameter only
  when the scheme reads it, variable lists sorted, a time window and time column as resolved.
  `classes`, label columns and `zone_id_field` change a CSV or the reported breaks, not the layer,
  and stay out.
- Code peers. `layers_for_artifacts` keys a written file on its content, through a new
  `map_layers.drawn_layer_key` that `add_map_layer` now also uses with an unchanged formula. A file
  a peer wrote and the same file redrawn by add_map_layer with the same view are one layer.
- Embedding, prediction, terrain. File ids became content keys: the polygons in `embed_zones`, both
  inputs of `fit_zone_model` and `zonal_stats_for_raster`, and the packages and the basis in
  `align_embedding_colors`' fallback id. The readable hint went with them, because a file_id there
  moved the id on every re-fetch whatever the digest said. `siblings` left the keys, since
  `source_content_key` already digests every part read. `embed_zones` records keys on its vectors
  CSV (without `clusters`, which the vectors do not depend on) and on its group GeoJSON.
  `fit_zone_model`, `zonal_stats_for_raster`, `dem_for_region` and the two derived rasters record
  theirs. Derived rasters key on the raster they read and, for a hillshade, the sun. A clipped DEM
  keys on its shape, and an unclipped DEM keeps the id it always had.
- `content_layer_id` itself is unchanged, so the seven golden embedding ids still hold.

### Stage S20.9 Revised during the work

- Two tool bodies already used the name `key`. `count_points_in_areas` reassigns it to the CSV's
  label column, and `regionalize` loops `for key in result`. Both lines run between computing the
  layer key and building the descriptor, so the first draft would have shipped `agent-area` and an
  id named after a pygeoda result field. It was caught in review before any run. The local is now
  `layer_key`, and every new test asserts its id's kind prefix.
- An embedding package was assumed to carry its write time in its zip headers, which would have
  made `file_content_key` useless on it. Measured: `np.savez` writes identical bytes for identical
  arrays, so the byte digest survives a deterministic re-run.
- The first spatial-statistics fixture built its lattice as `-88.3 + c/100` and `-88.29 + c/100`.
  In floating point those edges do not meet (-88.28999999999999 against -88.29), so the columns
  stopped touching, and `pygeoda.skater` segfaulted the test process (exit 139) on a graph of five
  components with no island. `regionalize` guards only `has_isolates()`, so such a layer crashes a
  server worker the same way. The fixture now builds each edge from one expression. The crash is
  not fixed here and was raised as a task of its own.

### Stage S20.10 Verification

- `test_layer_identity_by_inputs.py` gains 31 tests, 56 in all. On PR #38's head 30 of the 31 fail,
  each on a defect assertion: a re-ground stacked, a different analysis merged, an equal request
  split, or a CSV recorded nothing. The one that passes pins a normalisation that PR #38's label
  already happened to give (a month and its first-to-last dates are one window).
- Four existing stubs of `create_output_file_from_path` took no `content_key` and were widened.
- The full suite: 1701 passed, 4 skipped, against PR #38's 1670 and 4.
- In Chrome, against a local server on this branch, one tab per test. Layer ids were read from the
  client's saved session after each turn. Counts include the attached upload's own layer.

| test | turns | layers after each turn |
|---|---|---|
| erase | county minus city, unnamed; the same on re-fetched files, named "county outside the city"; Urbana, unnamed | 4; 4, same id, relabelled; 6, new id |
| hex grid | 2 km, unnamed; the same, named "incident density"; 5 km, unnamed, the 2 km grid's default label | 2; 2, same id, relabelled; 3 |
| terrain | clipped DEM and its slope; the unclipped DEM and its slope | 4; 6, two slope ids |
| code peer | one opencode script writing a file, an exact copy of it, and a different file | 3, the copy deduplicated |

- The live check found what the tests could not. Two opencode runs that kept the same 25
  incidents gave two ids. One wrote through geopandas, which rewrote "2026-06-01" as
  "2026-06-01T00:00:00" and added `crs` and `name` members. For a producer whose inputs are
  invisible, the file is the only identity there is, and two serialisations of one result read as
  two results.
- Met on the way, none caused by this change. The main checkout's `.env` sets `AGENT_MODE=token`,
  which refuses an anonymous chat. The analysis families load only with an attached file, so in a
  bare chat `request_capability` did not provide `erase_layer`. The two-month-old opencode image
  sends `max_tokens`, which gpt-5.6-luna rejects, so the check pinned
  `AGENT_OPENCODE_MODEL=gpt-4o-2024-11-20`. One follow-up opencode turn reported the attached file
  missing from its working directory; that was not investigated. And the same `.env` pins
  `OPENSEARCH_NODE` to the production cluster, which wins over `PLATFORM_TIER=dev` (the boot log
  warns of it), so seven local test conversations wrote their chat memory there before it was
  noticed. A local check needs `OPENSEARCH_NODE=` as well. **Wrong, as S24.1 records:** with
  `OPENSEARCH_NODE` blank the writes go to the dev tier's cluster instead. Run a local check with
  `AGENT_MODE=local` ([Stage 24](#stage-24)).

### Stage S20.11 What this stage still does not fix

- The client's artifact fallback, `artifact-<filename>` in `loadVectorArtifacts`, still keys on the
  filename.
- A code peer's layer is keyed on the bytes it wrote. Identical files share a layer, including two
  different analyses that wrote identical files. The same result serialised differently does not
  (S20.10).
- `embed_zones`' replay memo still keys on the file_id and the name, so a re-ground re-runs the
  whole sweep. Its layers now replace rather than stack.
- A recorded key names the request. A re-fetch that returns different data for the same request (a
  3DEP update, a sweep that lost tiles) replaces the old layer, which is the intended reading of a
  re-run, but the steps downstream cannot tell that the content moved.
- `qgis_metric_buffer` still writes with `overwrite=True` (S20.6).
- In a restored session, every layer whose id moved here stacks once with its re-run: all the
  analysis layers, the zonal, prediction and derived terrain layers, clipped DEMs and the shared-PCA
  fallback. Unclipped DEMs, embed_region's rasters and segments, boundaries and buffers keep their
  ids.
- `build_map_layer` still derives an id from the label for any descriptor without one, and nothing
  checks that a new tool sets one.
- `regionalize` segfaults on a disconnected contiguity graph (S20.9).

---

## Stage 21 — A filename names this conversation's file {#stage-21}

*2026-10-02. Branch `claude/read-by-name-scoping`.*

S7.9 scoped the file store's lookup to the conversation and S9.3 to the owner. The file tools never
used that lookup for a bare filename. They kept a directory scan of their own. Stage 22 lists
it as the read-side twin it did not fix (its S22.6).

### Stage S21.1 What a read by name did

`read_text_file` and `inspect_file_for_analysis` resolve `path` through `_resolve_allowed_path`. A
file_id goes to the store. Anything else went to `_resolve_local_allowed_path`, which first called
`_find_managed_file_by_name`: for a bare filename, the newest file in `uploads/` or `outputs/` whose
on-disk name ended in `__<filename>`. It read no record, so it never saw `session` or `owner_id`.

Measured with a probe on prototype `5ae6d92`, first on 2026-10-01 and again on 2026-10-02. Alice
wrote `summary.md` in `conv-alice`. Bob, in `conv-bob`, read `ALICE PRIVATE` back by name through
both tools, while `find_files("summary.md")` returned `[]` for him. The same read worked from
alice's other conversation, and in dev mode from any conversation. The scan had four more
consequences:

- `execute_code(input_files=["summary.md"])` staged alice's file into bob's sandbox, because
  `_resolve_input_file` falls back to `_resolve_allowed_path`. It went in under its on-disk name,
  `file_<id>__summary.md`, so even alice's own `open("summary.md")` would have found nothing.
- `write_text_file` sends a name that starts with "." down its path branch,
  `_resolve_allowed_path(..., must_exist=False)`. The scan matched a suffix of the on-disk name, so
  `".md"` found alice's `notes__.md` (on disk `file_<id>__notes__.md`) and overwrote it.
  `secure_filename` strips leading dots, so only a stored name containing `__.` can be reached this
  way. It is narrow, but it is a write into another user's file.
- The suffix is not the filename: `"summary.md"` also matched `final__summary.md`.
- A conversation's own file lost to a newer one elsewhere. Once alice had written a newer
  `summary.md`, bob's read returned hers instead of his own.

The scan arrived in `1017671` (2026-04-28), four months before records carried a session
(`9b83546`), when the store was one namespace anyway. Reason not recorded.

### Stage S21.2 What changed

- `_find_managed_record_by_name` replaces the scan. It calls `find_files(name=...)`, which applies
  both scopes and orders newest first, and keeps only a record whose `filename` is exactly the
  name given, case included.
- It asks for every match, with no page. `find_files` sorts all substring matches newest first and
  only then cuts its page of 20. With 25 newer `draft*_summary.md` files, the exact `summary.md`
  was not on that page.
- `_resolve_allowed_path` tries it after the file_id and before a raw path, and returns the
  record. A read by name now reports the `file_id` and `download_url` it resolved, where both were
  null. `execute_code` stages the file under its filename as well as its id.
- A refusal is the "file does not exist" error a missing name gets, word for word apart from the
  name. The download endpoint answers 404 rather than 403 for the same reason (S9.3): a different
  answer would tell bob that alice has a file by that name.

### Stage S21.3 The unowned legacy pool, decided

A record with no session and no owner stays readable by name, from any conversation. That is the
answer `find_files` already gives, because the pool is reused, and `may_read`'s docstring keeps the
opposite answer for a browser download, which is a different caller.

It competes on recency like everything else. Ranking this conversation's own files first looked
safer and was rejected. **An upload carries no conversation.** The upload route binds the user and
not the thread, and the map UI posts only the files. Measured through the route in dev mode, with a
`thread_id` sent in the query, the form and a header, the record was stored with `session: null`.
So "own first" cannot tell a legacy record from this conversation's upload. It would rank an earlier
turn's output above the corrected file the user had just uploaded under the same name. That is the
wrong-file bug `_build_staging` was already fixed for, in the comment above its second pass.
`test_a_newer_upload_outranks_an_older_output_of_the_same_name` pins this choice.

### Stage S21.4 Verification, and what it costs

- `test_read_by_name_scope.py`, 26 tests. On prototype 17 fail and 9 pass. The 9 are what scoping
  must not break: a conversation's own file, the same in dev mode, and the legacy pool, each
  through both tools, plus three ordering cases (the newest of several, the newer upload, and the
  near-misses a page would hide). With the fix, 26 pass.
- Re-running the probe on the branch, every by-name case is refused, and the raw paths in S21.5
  still get through.
- That file and eight neighbouring modules (file ownership, conversation listing, input staging,
  the ledger's file rows, code execution, upload ownership, the download route and the sweep):
  168 pass.
- The full suite: 1671 passed, 4 skipped, none failed. That is the baseline's 1645 and 4 plus
  this file's 26.

The price is a parse of every metadata record on each by-name read, since the store has no index.
On a synthetic store of 1,400 records (the store's own comments count 1,325 legacy ones), a
by-name read took 74 to 91 ms against 9 to 14 ms for the scan. At 5,000 records it was 460 ms against 45 ms. These are
medians of 30 warm runs on the Mac, three runs at 1,400 and one at 5,000. `list_conversation_files`,
`resolve_file_ref` and `overwrite=True` already pay for the same scan. If it starts to matter, the
fix is an index, not an unscoped scan.

### Stage S21.5 What this stage did not fix

This change scopes a bare filename and nothing else. Two other routes reach a stored file without
passing through `find_files`, and each needs a decision of its own:

- **Raw paths.** The storage root is an allowed root, so a path into it is resolved with no session
  or owner check, for reads and for writes. That leaves open whether a managed file should be
  reachable by raw path at all, once it can be named by id or by filename.
- **File ids.** A read by file_id is not checked against the owner. Outside the store itself,
  `may_read` is called only by the download endpoint. Whether an id should then be honoured across
  all of its owner's conversations, or only inside its own, is undecided.

Two scoping gaps sit upstream of the lookup:

- **Uploads are never stamped with a conversation** (S21.3). In dev and demo mode an upload is in
  the pool every conversation reads by name, and `list_conversation_files` does not list it even
  in the conversation that uploaded it. In token mode the owner check still confines it to its
  user.
- **A request with no `thread_id` binds no conversation**, and `find_files` then searches all of
  them, though the owner check still applies. The map UI mints its thread id before the first turn
  (from reading the code, not measured). Other API clients may not.

---

## Stage 22 — A file_id names one write {#stage-22}

*2026-10-01. Branch `claude/output-overwrite-scope`.*

S7.9 scoped the file store's reads to the conversation and S9.3 to the owner. One write path kept
the store's original shape, a single flat namespace: `overwrite=True`. Stage 20, the layer-identity
stage, lists it among what it did not fix (its S20.6).

### Stage S22.1 What overwrite did

`create_output_file` and `create_output_file_from_path` each scanned every metadata record and took
the first output with the same filename, in directory order, from any conversation and any owner.
They then reused its file_id, copied the new bytes over the old file and re-stamped the record
with the current session and owner.

Of the 44 producer call sites, two hard-coded it: `qgis_metric_buffer` and `pyqgis_render_map`.
Their model-facing defaults are `buffer.geojson` and `map.png`, and the supervisor's own QGIS
workflow passes `buffer.geojson` and `qgis_map.png` for every caller. Two more passed the model's
flag through: `write_output_file`, and `write_text_file` given a bare filename. The other 40
always write a new file.

So the second person to buffer anything took over the first person's file. The first person's
link served the second person's buffer, and their record no longer said it was theirs.
`find_files` then hid it from the conversation that made it. In token mode their own link
answered 404: the download endpoint's `may_read` check found a record that named someone else.

Observed 2026-10-01, inside one conversation: `file_7e8178fd7165`
(`Champaign_city_2km_buffer.geojson`) was written at 15:36:02 and rewritten at 15:38:36 by a
re-grounding pass (the S20.1 table). That pass repeated the same buffer. A re-run
with a corrected distance would have changed what the first answer's link served, with nothing in
the transcript to show it.

`overwrite=True` arrived in `8dc7f25` (2026-05-07), before conversations or owners existed, when
the store was one namespace anyway. Reason not recorded.

### Stage S22.2 What changed

- `file_store._output_to_replace` is now the single scan behind both create functions. It reuses
  only an output that THIS conversation wrote for THIS caller. The session must match, and a
  session must be bound: with none, the records that match are the unstamped legacy pool every
  conversation reads. The owner must match exactly, because the conversation id arrives from the
  client and a borrowed one must not reach another user's file. In dev and demo it is None on
  both sides. Of several matches, the newest is replaced, in the same order `find_files` uses.
  Directory order was no order: on prototype the new test of it failed on one run and passed on
  the next.
- `qgis_metric_buffer` and `pyqgis_render_map` no longer pass `overwrite`, so every run is a new
  file. An earlier answer links to the buffer or embeds the map image, and a re-run can differ.
- `test_no_producer_hard_codes_overwrite` walks the producers' source and fails on any
  `create_output_file*` call with a literal `overwrite=True`. Passing the caller's own flag through
  is still allowed.

### Stage S22.3 Why both halves

Two fixes were offered: drop the flag in the tool, or scope the reuse. They fail different tests
in `test_output_overwrite_scope.py` (19 tests):

| | fail |
|---|---|
| prototype | 14 every run, plus the newest-match test on some runs; the 4 that pin a conversation still overwriting its own file pass |
| scoping alone | 2: the same-conversation re-run (the 2026-10-01 case) and the guard |
| dropping the flag alone | 10, plus the newest-match test on some runs: the model's write tools still reach another conversation's file |

Scoping alone leaves a real case open. Inside one conversation, two different buffers under the
default name, or a corrected re-run under the old name, still share one file_id.

### Stage S22.4 Layer identity, and the merge order

This depends on `claude/layer-identity-by-inputs`, and must merge after it. On prototype,
`add_map_layer` called without a `name` builds its layer id from the input's on-disk stem, and that
stem carries the buffer's file_id. Measured on two identical buffers written as separate files:
`agent-file_524b820f3452_buffer` and `agent-file_f5deaf380dcc_buffer`. File reuse was what kept
a repeated buffer on one layer. With a `name`, both are `agent-2_km_buffer`, and nothing changes.

With the two branches combined, a re-grounded buffer is a new file (`file_04a5ecb661d2`, then
`file_6463dacb8698`) and still the same layer (`agent-map-shapes-d6163870f2`), because the layer
is keyed on `file_content_key`. In code the two branches conflict in one hunk, at the buffer's
call to `create_output_file_from_path`. The resolution keeps `content_key=key` and drops
`overwrite=True`.

### Stage S22.5 Verification

- `test_output_overwrite_scope.py`: 19 pass, stable over five runs.
- The full suite: 1664 passed, 4 skipped, against a baseline of 1645 and 4.
- Combined with `claude/layer-identity-by-inputs` in a throwaway worktree, with the conflict
  resolved as above: this file, that branch's `test_layer_identity_by_inputs.py`, and the QGIS,
  map-layer-identity and file-ownership tests, 89 passed.

### Stage S22.6 What this stage did not fix

- `read_text_file` and `inspect_file_for_analysis` resolve a bare filename through
  `_find_managed_file_by_name`, which scans every conversation's uploads and outputs. In a probe,
  bob read alice's `summary.md` by name while `find_files` correctly hid it from him. This is the
  read-side twin of this stage, and a separate change.
- The write tools report `"overwritten": true` whenever the model asked for it, not when a file
  was actually replaced.
- Every buffer and map is now kept. The only collection is the opt-in TTL sweep
  (`AGENT_FILE_RETENTION_DAYS`, off by default).
- On `claude/layer-identity-by-inputs`, the docstring of `_content_digest` gives "qgis_metric_buffer
  overwrites by name" as its example of a file rewritten in place. The example goes stale here. The
  reason stands, because a conversation's own `write_output_file(overwrite=True)` still rewrites in
  place.

---

## Stage 23 — An upload names its conversation {#stage-23}

*2026-10-02. Branch `claude/stamp-upload-session`.*

S7.9 stamped every record with the conversation that wrote it, and S9.3 added the owner. The
upload route got only the owner: `c180490` bound the caller around `save_uploaded_file` and never
the thread, and the map UI's `uploadFiles` posted only the files. Stage 21
lists that gap in its S21.5, and its S21.3 was shaped by it.

### Stage S23.1 What an unstamped upload did

Measured through the route with the Flask test client in dev mode on 2026-10-02: with a thread id
sent in the query string, in the form and in a header, the record was stored with `session: null`.
`find_files` reads a record with no session as the legacy pool that every conversation shares.
Three consequences:

- `list_conversation_files` asks `find_files` for `include_unowned=False`, so it never listed an
  upload, not even in the conversation that uploaded it. Its docstring promises every file the
  conversation has "made or been given".
- Nobody is identified in dev and demo mode, so the owner check passes everyone. Any conversation
  could find another's upload through `find_files` and open it through `resolve_file_ref`. In
  token mode the owner check still confined it to its user.
- Stage 21 ranks a read by bare name by recency rather than "this conversation's own files first",
  because an upload could not be told apart from a legacy record (its S21.3).

### Stage S23.2 What changed

- The map UI sends `thread_id` as a form field beside the files. The value is `threadRef.current`,
  the id its turns send, which `newThreadId()` mints before the first turn. A restored conversation
  gets its saved id back before anything else, so its uploads and its turns still agree.
- `_upload_thread_id()` reads `threadId` or `thread_id` from the form, then from the query string.
  These are the chat routes' two spellings, normalised by the same `_coalesce` and strip, so a blank
  or padded id cannot become a conversation of its own. The form wins, because it is what the client
  composed for this upload. No header is read, because no route takes a thread id from one. Nor is
  `memoryId`: the chat routes bind the file store to `threadId` alone.
- The route binds that id with `set_file_store_session` around `save_uploaded_file`, as the chat
  routes do around a turn, and resets it in `finally`. Production runs gunicorn with `--threads 4`,
  and each thread serves one request after another, so a binding left set would outlive its request
  on that thread. Nothing reads it there today: every route that uses the store binds its own id
  first, the upload route included, even when the id is None. A route added later without a binding
  of its own would run in the last caller's conversation. `test_the_binding_ends_with_the_request`
  pins the reset; S23.5 says why its first version did not.
- The response keeps its shape. Each file record already carried `session`, null until now.
- The map UI counts every upload's file id as already drawn, when the upload returns and again
  when its conversation is reopened. S23.4 says why.

### Stage S23.3 An upload with no thread id, decided

It is stored exactly as before: no session, in the pool. The clients that send none are
`examples/iguide_chat_prototype.html` (the reference client), `examples/agent_chat_stream_demo.html`
(the dashboard page), any map UI tab still running the bundle from before this change, and callers
outside this repo. All but the last are known to send a thread id with their turns.

- **Refusing it** would break every one of those uploads.
- **Minting a session for it** would keep the upload out of other conversations, and out of the one
  that uses it too. Those clients send their thread id on turns, so a minted id would never match:
  the upload would drop out of that conversation's listing and its lookups by name, though it stays
  reachable by file id. Once Stage 21 routes the file tools' bare-name read through `find_files`,
  the model could not open its own upload by name.
- **Adopting it into the first conversation that attaches it** by `fileIds` was not taken either.
  The chat route would start writing the records it reads, and a record has one `session`, so an
  upload attached in two conversations would belong to whichever came first.

Such an upload logs `Upload with no thread id` at INFO. The fallback can be tightened once that line
stops appearing. Until then `test_an_upload_with_no_thread_id_is_stored_as_before` pins it, so that
tightening it is a decision rather than an accident.

### Stage S23.4 Revised during the work: the listing redrew the upload

The first run in Chrome, with only the server change and `uploadFiles`, answered correctly and left
two copies of the upload on the map: the preview `Upload: stamp_probe_points` and a second
`stamp_probe_points` layer, 3 points each. The listing now returns the upload's record, and the
client harvests download records from every event. When no `map_layer` event fired, the artifact
fallback (`loadVectorArtifacts`) draws every GeoJSON among them. It skips a file it has drawn
before (`loadedArtifacts`) or one a `map_layer` event drew (`layerSourceFiles`). The preview is
drawn locally from the `File`, so it was in neither set.

The listing made this common but did not create it. `read_text_file` and
`inspect_file_for_analysis` return the same record when called by file id, which the turn prompt
asks for, so an "inspect my upload" turn reached the same fallback. That is from reading the code,
not measured.

The first fix registered the file only when the record's name matched the preview's, the way
`onUpload` already attaches `sourceUrl`, and registered each reopened layer by its URL. Both miss
every name `secure_filename` rewrites: `My Data.geojson` is stored as `My_Data.geojson`, and
`roads(1).geojson` as `roads1.geojson`. A preview whose name did not match never gets a
`sourceUrl`, so it comes back from its inline copy, with no URL to register. So `onUpload` now
registers every returned file id with no name match, and `restoreSession` registers the
conversation's upload ids the same way. The URL registration was dropped. Beyond uploads, the only
duplicate it prevented was of a layer a `map_layer` event drew, which is an older gap this stage
leaves alone (S23.6). A fallback layer is redrawn in place, because `putLayer` replaces it by id.

### Stage S23.5 Verification

- `test_upload_session.py`, 15 tests. On prototype 9 fail and 6 pass. The 6 are guards that hold
  either way: the binding ends with the request, a later thread-less upload names no conversation,
  another conversation lists nothing, a thread-less upload is stored and found as before, and a
  blank id, twice. With the fix all 15 pass.
- An independent re-derivation of this section deleted the reset and found the first version of
  `test_the_binding_ends_with_the_request` still passing. That version checked the session after a
  second upload, which binds its own id before it writes. The test now checks straight after the
  first upload, and fails without the reset. A second mutation, binding only when an id is present,
  fails five tests.
- `npm run check:upload` calls `uploadFiles` against a stubbed `fetch` and reads the multipart body.
  With prototype's `agentClient.ts` the thread-id check fails. With the change all four checks pass,
  `npm run build` is clean, and `check:auth`, `check:fold` and `check:hooks` still pass.
- The full suite: 1660 passed, 4 skipped, none failed. That is the baseline's 1645 and 4 plus this
  file's 15.
- A probe through the route in dev mode, in four trees. The upload is made in `sess-a`. The last two
  columns are what `sess-b` gets when it asks for the file by name:

  | | stored `session` | listed in `sess-a` | `find_files` / `resolve_file_ref` | `read_text_file` / `inspect_file_for_analysis` |
  | --- | --- | --- | --- | --- |
  | prototype `5ae6d92` | null | no | finds it | reads it |
  | Stage 21 alone | null | no | finds it | reads it |
  | this stage alone | `sess-a` | yes | nothing | reads it |
  | both | `sess-a` | yes | nothing | refused |

  Neither change closes that read on its own. On prototype the file tools' bare-name read is the
  directory scan S21.1 describes, which never opens a record, so no stamp can scope it. Stage 21's
  route through `find_files` honours the stamp, but on its own it finds an unstamped upload in the
  pool. The two merge cleanly in code. Merged, eight file-store test modules (107 tests) pass, and so
  does the full suite: 1686 passed, 4 skipped, which is 1645 + 26 + 15.
- In Chrome, against this branch served locally in dev mode with a scratch file store, one new tab
  per test. Tab 1 ran with no client fix, tabs 2 to 4 with the first fix in S23.4, and tabs 5 to 7
  with the by-id registration. A layer count proves something only when the turn carried the upload's
  download record (the answer then shows a DOWNLOAD box); without it the fallback has nothing to draw.

  | tab | gesture | what the turn did | record in the turn | layers |
  | --- | --- | --- | --- | --- |
  | 1 | upload `stamp_probe_points.geojson`, ask "Which files are saved in this conversation?" | `list_conversation_files`: 1 result, the upload by name and id | yes | 2 |
  | 2 | the same, in a new conversation | 1 result: its own upload, not tab 1's of the same name | yes | 1 |
  | 3 | the question alone, nothing uploaded | 0 results; the answer: "No files are saved in this conversation." | no | 0 |
  | 4 | reopen tab 2's conversation from History, ask again | answered from the earlier turn, no tool call | no | 1, proving nothing |
  | 5 | upload `renamed probe (1).geojson`, stored as `renamed_probe_1.geojson`; ask, then name the tool | the first answer came from the attachment note; the second called the tool: 1 result | yes, the second | 1 |
  | 6 | reopen tab 5's conversation, name the tool, then ask to inspect the upload | the earlier result reused, then `inspect_vector`, whose result carries no record | no | 1, proving nothing |
  | 7 | restart the API server, which clears the process-local ledger; reopen tab 5's conversation, name the tool | called the tool: 1 result | yes | 1 |

  Tab 5's preview was saved inline, with no `sourceUrl`, which is the name mismatch S23.4 describes.
  So tab 7 is a reopened upload that only the id registration covers. The thread ids of tabs 1, 2 and
  5, read back from their saved session records, equal the `session` on their uploads. A `curl`
  upload with no thread id was stored with `session: null` and logged the one
  `Upload with no thread id` line. The UI uploads logged none.

### Stage S23.6 What this stage did not fix

- A thread-less upload is still in the pool in dev and demo mode (S23.3). Of the two example pages,
  the reference client mints a thread id per page load, so it needs a one-line change. The
  dashboard page defaults every visitor to `demo-thread-1`, so stamping its uploads with that would
  move them from the pool into one conversation that everyone shares.
- Until Stage 21 lands, `read_text_file` and `inspect_file_for_analysis` still read another
  conversation's upload by bare name (S23.5).
- S21.3's choice of recency over "own conversation first" is not revisited here. Its premise no
  longer holds for an upload from a client that sends its thread id, but a legacy record and a
  thread-less upload still cannot be told apart.
- A request with no `thread_id` binds no conversation, and raw-path and file-id access are
  unscoped. Both are as S21.5 describes.
- Two older gaps in the same client code, found by reading it and not measured. A reopened
  conversation does not register the layers a `map_layer` event drew, so a later turn that lists the
  conversation's outputs can draw one of them a second time. And an upload whose name
  `secure_filename` rewrites never gets its `sourceUrl`, so one too large to keep inline cannot be
  restored.

---

## Stage 24 — A laptop that writes nothing {#stage-24}

### Stage S24.1 The recipe failed twice, so it became a mode

Running the agent locally meant inheriting the main checkout's `.env`, which points at shared
infrastructure: the PRODUCTION OpenSearch cluster, a remote embedding server, the production
agent's public URL, dev object storage, the VM's rs-embed, and `AGENT_MODE=token`. Every
`load_dotenv` in the code walks up from a worktree and finds that file.

The safe way to run locally was therefore a list of overrides, and the list failed twice. On
2026-10-01 a local verification run wrote seven conversations into prod; nothing errored, because
a write that should not happen does not fail — it succeeds. The recipe recorded afterwards
(`PLATFORM_TIER=dev` with `OPENSEARCH_NODE` blank) still wrote, to the DEV cluster: with the
explicit host empty, `platform_endpoints.opensearch_url()` falls back to the tier's. It was caught
only by reading the code while planning a local model test.

A guarantee that depends on remembering eight variables is not a guarantee. `AGENT_MODE=local`
is a fourth mode beside `dev`, `demo` and `token`.

### Stage S24.2 What it guarantees, and where each guarantee lives

**Persistent memory is off, checked in three places.** The failure it prevents is silent, so no
single check is trusted alone:

* **The request flag**, in `_normalize_agent_chat_request` and at the second call site. The map
  UI hard-codes `use_persistent_memory: true`, so a flag the client controls cannot be the switch;
  local mode overrides it.
* **The conversation endpoints.** The map UI saves snapshots by `PUT /agent/conversations/<id>`
  DIRECTLY, outside the per-request flag. In local mode a PUT is declined in the body
  (`{"stored": false}`, HTTP 200 — the client keeps its own copy, and a store that is deliberately
  off is not an error for it to report); GET and traces answer 404. These checks run BEFORE
  `assert_memory_owner`, which reads the store.
* **The store's own client.** `memory_module._get_opensearch_client()` raises
  `PersistentMemoryDisabled` before it builds anything — and before it consults the cache, since
  a guard behind the cache is bypassed by any client built earlier. Every read and write of the
  conversation store comes through here, which is what makes the mode a guarantee rather than a
  convention.

**Knowledge-base search keeps reading.** Memory and search shared `OPENSEARCH_NODE`, so "no memory
writes" used to imply "no search", and a model tested without search is being tested on a crippled
agent. The five search modules build their own clients, so closing the memory store leaves them
untouched.

**Download links stay on the machine.** `AGENT_PUBLIC_BASE_URL` is ignored; the `.env` sets it to
the production agent, which made every local link a 404 against a host that never had the file.

**Access is `dev`'s.** No identity, settings shown, model chosen per request. Every existing call
site tests `is_token()` or demo — none compares `== DEV` — so `local` inherited dev behaviour at
each of them without a change.

### Stage S24.3 The banner is the part that prevents a repeat

The 2026-10-01 writes went unnoticed because nothing ever said *this process will write to
149.165.155.195*. In local mode the server logs, at boot, every endpoint it can still reach,
tagged `[local ]` or `[REMOTE]`, with credentials in URLs masked and `AGENT_PUBLIC_BASE_URL` listed
as `[ignored]` rather than silently dropped.

### Stage S24.4 How it was tested

`test_local_mode.py` targets the two real failing configurations by name and asserts the store is
never OPENED — a constructor that raises if called — rather than that a write fails, since "it
raised" and "it did not touch the cluster" are different claims. Both load-bearing guards were
mutation-tested: removing the store guard fails the four store tests; removing the request
override fails the one that covers it.

`/agent/ui-config` gained `persistent_memory`. The endpoint is unauthenticated, and
`test_demo_mode.py` pins its whole body so that any new field is a deliberate edit; that pin was
extended rather than loosened.

### Stage S24.5 What it does not do

It does not make a local run OFFLINE. The LLM, the remote embedding server and knowledge-base
reads are still real network calls; the banner names them. It does not change any deployed mode:
`token` on the VM is untouched. And the map UI's own word "local" — its mock mode, `runLocal` —
is a different thing from this server mode; a comment in both places says so.

### Stage S24.6 No input budget for a local experiment (2026-10-09)

`execute_code` stages at most `AGENT_CODE_EXEC_MAX_INPUT_MB` of files into one run, 200 by default
(`_max_input_bytes` in `agent_runtime/langchain_exec_tools.py`). On 2026-10-09 that cap refused a
306,095,589-byte dasymetric population GeoTIFF of New York in a local-mode session. The file had
uploaded fine, so the agent answered that it could not compute the population total because the
raster exceeded "the analysis runtime's 200 MB input limit", and no code ran.

The budget exists to protect a shared server's disk and run time from a large conversation. A
laptop running `AGENT_MODE=local` has no other users, and the user asked that local experiments
carry no such limit. So, with the variable unset, local mode now stages without a size cap. Every
other mode keeps the 200 MB default. An explicit value still wins in every mode, so a local run can
reproduce a deployment's budget by setting it. The VM sets `AGENT_CODE_EXEC_MAX_INPUT_MB=500`, which
matches nginx's `client_max_body_size 500m`, so a file that uploads can also be analysed. Two
smaller fixes ride along. `inf` now means no cap; before, `int()` of it raised `OverflowError`
mid-staging. `nan` now falls back to the default. An unreadable `AGENT_MODE` keeps the cap rather
than lifting it. The file-count cap (`AGENT_CODE_EXEC_MAX_INPUT_FILES`, 20) is unchanged.

`rag_pipeline/tests/test_exec_input_cap.py` holds both sides. A 306 MB sparse file is staged in
local mode and skipped in `token` mode with `limit_bytes` 200 MB. Four of its twelve tests fail on
the previous code. The sandbox's memory (`AGENT_CODE_EXEC_MEMORY`, 4g) and timeout (60 s) still
apply to the run itself.

---

## Stage 25 — Starting a child without forking the agent {#stage-25}

On 2026-10-01 a local agent server on the maintainer's Mac ran one turn that called
`admin_boundary`, `qgis_metric_buffer` and `add_map_layer`, all successfully. After that, every
child the same process started died before `exec`. `qgis_metric_buffer` returned returncode -11
with empty stdout and stderr at its first step (`native:reprojectlayer`), and the `execute_code`
fallback "failed during dependency installation". Neither program ever ran. macOS wrote 11 crash
reports, each for a `python3.13` child of the server, each faulting inside PROJ's `pthread_atfork`
child handler. The workaround at the time was to restart the server between turns. The same day
had 11 more reports with the identical signature from a Python 3.11 process, and while this entry
was being written another session's local server wrote four more, so it is not one interpreter
or one session.

This is a stage rather than a fix in one tool because the agent process is the parent of every
QGIS run, every sandbox container and every CLI peer, so how it starts a child is a property of
the whole process. One function now owns it, and a test keeps every other route out. Stages 13
to 15 are claimed by open branches; this takes the next free number.

### Stage S25.1 The chain

Read from the crash reports, PROJ's source, the libsystem_trace and libsqlite3 code in the dyld
shared cache, and an `atfork` probe in the child:

1. **PROJ registers a fork handler on its first database lookup.** It is pyproj 3.7.2's bundled
   PROJ 9.5.1, from the user site-packages here. In the child, the handler empties
   `SQLiteHandleCache` (`invalidateHandles()` → `cache_.clear()`), which `sqlite3_close`s every
   proj.db handle that no live PROJ object still holds. That code is unchanged through PROJ master.
2. **That PROJ links Apple's `/usr/lib/libsqlite3`, whose descriptor is already invalid in the
   child.** With `PROJ_LOG_SQLITE3=1` every child printed `cannot fstat db file …/proj.db` and
   `close(…/proj.db) - Bad file descriptor`. Apple's `sqlite3_log` forwards each message to
   `os_log`; an initializer inside `sqlite3_initialize` switches that route on.
3. **libsystem_trace reads a mapping the child did not inherit.** `os_log_type_enabled` compares
   the log object's generation with the process's, and on a mismatch it refreshes the object by
   reading its subsystem key (`com.apple.libsqlite3` / `logging`). That key lives in logd's shared
   "Activity Tracing" mapping. Probed in the child before PROJ's handler ran, the key's page was
   unmapped and the generations had been reset (0 and -1, against 1 and 1 in the parent), so
   every child takes the refresh. The refresh maps a fresh copy first, and the stale pointer is
   valid again only if that copy lands where the parent had it. The faulting instruction is
   `ldrb w23, [x8, #0x2]` with `x8` the key, and the fault address is the key plus 2, "not in any
   region".

### Stage S25.2 Why three lines never reproduced it, and what does

The minimal script (a `Transformer.from_crs` lookup, then a subprocess from a thread) survives
because nothing has freed address space below the preferences mapping, so the child maps it back
at the parent's address. After PROJ's handler the probe found the key mapped again. The extra
condition the server supplied was not logging state held by another thread, the hypothesis at the
time. It was the address-space layout.

Measured, with the reprojection in a worker thread and the launch from another:

| freed between the first reprojection and the launch | child |
|---|---|
| nothing (the three-line script) | 0 |
| request threads that exited (1 and 4) | 0 |
| a 1 MB or 8 MB buffer, or a 6.5 MB HTTP body (libmalloc keeps their address space) | 0 |
| 200,000 or 500,000 small objects (CPython unmaps the emptied 1 MiB arenas) | **-11** |

`scripts/repro_macos_fork_crash.py` is the last row. It runs in 0.7 s, and its crash reports
match the server's frame for frame (the first 16 frames, offsets inside libsqlite3 and
libsystem_trace included). It points SIGSEGV at `_exit`, so a doomed child exits with status 11
and no report is written; `--crash-report` keeps the real one.

### Stage S25.3 The options, measured in that state

| how the child was started | child |
|---|---|
| `subprocess.run(cwd=job_dir)`, what `qgis_headless_tools._run_subprocess` did | **-11** |
| `subprocess.run` with an absolute path and the default `close_fds` | **-11** |
| `os.fork()` | **-11** |
| multiprocessing `'spawn'`, which starts its child with fork_exec | **-11** |
| `SQLITE_ENABLE_LOGGING=0` (Apple's switch), then the original call | **-11** |
| multiprocessing `'forkserver'`, started before any PROJ use | 0 |
| `posix_spawn`: absolute path, `close_fds=False` | 0 |
| `posix_spawn` through `/bin/sh` that changes directory and `exec`s | 0, in the right directory |
| real `qgis_process --version` and `docker version`, by `posix_spawn` | 0 |

Turning Apple's logging off does not help, because `sqlite3_close` also asks `os_signpost` about
the same log object, and that crash came through the same refresh. A forkserver or helper works,
but only if it exists before the first PROJ lookup in every entry point: the server, gunicorn, a
script, a test. A fork handler cannot be unregistered, and keeping a live PROJ object does not
stop the close: with a `pyproj.CRS` held for the life of the process, the child still died.
`posix_spawn` needs no ordering, because nothing in this process runs at all in the child.

CPython 3.13 already uses `posix_spawn` on macOS, but only when the program is a path, `close_fds`
is false (macOS has no `POSIX_SPAWN_CLOSEFROM`), and there is no `cwd`, `preexec_fn`, `pass_fds`,
new session, process group or identity change. Anything else falls back to fork_exec without a
word. `_run_subprocess` missed two of those conditions: `cwd=job_dir`, and the default
`close_fds`.

### Stage S25.4 `fork_safe.run`

`agent_runtime/fork_safe.py`, a `subprocess.run` that takes the arguments the agent uses:

* The program is resolved on the child's `PATH` as subprocess would, and a missing one raises the
  same `FileNotFoundError`, so every caller's "qgis_process not found" and "docker executable not
  found" branch keeps its meaning.
* `close_fds=False` costs nothing. PEP 446 makes every descriptor Python opens non-inheritable,
  and a process with `api.server` imported and the turn's tools run had nothing inheritable but 0,
  1 and 2.
* A working directory is reached through `/bin/sh -c 'cd -- "$1" && shift && exec "$@"'`. The
  `exec` matters: the command, not the shell, is the agent's child, so the exit status is the
  command's and a kill on timeout reaches it instead of orphaning it behind a dead shell. A test
  pins it by checking that the command's parent pid is the agent's.
* Options that would bring fork back (`preexec_fn`, `pass_fds`, `start_new_session`,
  `close_fds=True`, …) are refused on every platform, so a Linux-only run still catches them.
* Off macOS it is `subprocess.run`, unchanged.

Fifteen launches moved to it: QGIS (2), `code_execution` (8), the two CLI peers (2 each), and the
server's docker image check (1). Measured end to end in the crashing state, with the real tools:
`qgis_metric_buffer_tool` through `fork_safe` returned ok with its three steps at 0, the same call
through the old launch failed at `reproject_input`, and `execute_code` ran in the
`iguide-codeexec` sandbox. The reproduction and these tests also pass under the Mac's Python
3.11.12, whose `posix_spawn` conditions differ in detail. `test_fork_safe.py` scans
`agent_runtime/`, `rag_pipeline/` and `api/` and fails on a direct `subprocess`, `os.fork`,
`os.system` or multiprocessing start, because a new tool calling `subprocess.run` would bring the
crash back on a Mac and nowhere else. It also runs the reproduction: the guarded child must run in
its directory, and on a Mac the unguarded one must die, or that test skips and says the
environment does not reproduce it.

Seventeen test fakes moved from `subprocess.run` to `fork_safe.run`, and one test that starts a
real child now uses it too: `test_numpy_stand_ins_reproduce_scikit_learn` skips when its
scikit-learn child exits non-zero, so a child killed by this crash would have been reported as
"scikit-learn unavailable". On macOS `subprocess.run` now receives `/bin/sh` and no `cwd`, and
four QGIS tests that asserted on `argv[0]` and `cwd` failed until their fake replaced the function
the module actually calls. The peer and code-execution fakes passed either way, but only because
`docker` is on this Mac's PATH, which is not something a fake should depend on.

### Stage S25.5 The deployed container is not affected

Checked inside `agent-api` (Python 3.11.16, glibc 2.41) with throwaway scripts in `/tmp`. Nothing
was deployed.

* **PROJ registers the handler there too.** All four PROJ copies in the image import
  `__register_atfork`: pyproj's 9.5.1, rasterio's 9.7.1, fiona's 9.4.1, and the system 9.6.0 that
  QGIS 3.40.6 uses. **Revised during the work:** the first check searched those libraries for
  `pthread_atfork`, found nothing, and would have recorded "Linux PROJ has no fork handler". On
  glibc `pthread_atfork` is linked statically from `libc_nonshared.a`, and what a library imports
  is `__register_atfork`.
* **What protects Linux is how CPython starts children there.** With libc's `abort` registered
  as a fork child handler, `subprocess.run(["pwd"], cwd=dir)` exited 0 in the container and
  aborted on the Mac. `os.fork()` aborted on both, which proves the handler was live. CPython 3.11
  uses `vfork` or `posix_spawn` for subprocess on Linux, and neither runs fork handlers.
* **Even a real fork is harmless there.** In the same 500,000-object state, `os.fork()`, which
  does run PROJ's handler, exited 0. So did `subprocess.run(["pwd"], cwd=dir)` and a real
  `qgis_process --version`. `PROJ_LOG_SQLITE3=1` printed nothing in the child: the image's bundled
  SQLite has a valid descriptor there and nothing to report, and Linux has no `os_log`.

So this change is a no-op on the deployment, and no Linux CI run would ever have shown the bug.

### Stage S25.6 What this does not fix

* The two defects are upstream and unreported. PROJ calls `sqlite3_close`, which is not
  async-signal-safe, from a fork child handler, and libsystem_trace refreshes a logging object
  through a pointer the child never inherited.
* Any real `fork()` of the agent process on macOS still runs PROJ's handler. Our code has none,
  and the scan forbids adding one, but a library can. joblib does: `esda.G_Local` defaults to
  `n_jobs=-1`, and its loky pool starts each worker with `os.fork()` and then `exec`. That is the
  same mechanism, though it was not reproduced in a realistic order: importing esda and numba
  after the reprojection filled the free gap, so the next fork survived. Passing `n_jobs=1`
  would close that route and is also cheaper at the agent's sizes (on 144 features with 999
  permutations, 5 s serial against 30–36 s for the pool). It is left for a separate change,
  because it changes how a statistics tool computes rather than how a child is started.
* The 11 crash reports from the incident, and the ones made while reproducing it before the
  script learned to avoid them, are still in `~/Library/Logs/DiagnosticReports`.

---

## Stage 26 — Permutations run in the agent's own process {#stage-26}

`local_getis_ord` now passes `n_jobs=1` to `esda.G_Local`. Stage S25.6 (branch
`claude/fork-safe-subprocess`) named this call as the one known fork of the agent process that
`fork_safe` cannot cover, because a library makes it. S25.6 left it for a separate change,
because it changes how a statistics tool computes rather than how a child is started. This is
that change. It is a trade, not a free win. At the sizes this tool usually sees, the worker pool
costs more than it saves: about a quarter of a second per cold call on the image, and 20 to
150 s on the Mac. On layers of tens of thousands of areas the pool is faster: at 85,000 cells on
the image, by 3.9 s on median for the statistic and by 4.7–5.8 s end to end. It was written as
Stage 19, while 13 to 18 were claimed by parallel branches, and landed as 26 in merge order
(S29.1).

### Stage S26.1 Which calls start a pool

Every esda constructor the module calls, with its default in esda 2.9.0 (the image) and 2.10.0
(the Mac). The two versions agree:

| call | tool | `n_jobs` default | change |
|---|---|---|---|
| `esda.Moran`, `esda.Geary`, `esda.G` | `global_spatial_autocorrelation`, `moran_scatterplot` | no such parameter: a Python loop over `np.random.permutation`, in-process | none |
| `esda.Moran_Local` | `local_moran_lisa` | 1 | none |
| `esda.G_Local` | `local_getis_ord` | **-1** | `n_jobs=1` |

The other engines start nothing either. Under a counter of every Python-level child start, the two
`spatial_regression` tests that fit models (spreg `OLS`, and the spatial model `model="auto"` chose)
and the SKATER and max-p `regionalize` tests started none. spreg's multiprocessing lives only in its
`*_Regimes` models, which no tool uses, and pygeoda's `cpu_threads` are threads.

With `-1`, esda's `crand` cuts the areas into one chunk per `os.cpu_count()` and hands the
chunks to `joblib.Parallel` on the loky backend. loky starts a fresh interpreter per chunk, and
each must import esda before it can work. A cold call started 10 children on the image (8 cores)
and 16 on the Mac (14 cores). Traced on the Mac, those are the 14 workers, loky's resource
tracker, and CPython's multiprocessing resource tracker.

S25.6 says loky starts each worker with `os.fork()` and then `exec`. That is true of the Mac's
joblib 1.4.2 (loky 3.4.1), and it is where the 15 `os.fork` audit events in
`test_getis_ord_finds_hot_and_cold_ends` come from: the 14 workers and loky's tracker. The
image's joblib 1.6.0 (loky 3.6.0) calls `_posixsubprocess.fork_exec` instead, which raises no
`os.fork` audit event. On Linux that call is a `vfork`, which runs no fork handlers (S25.5). On
macOS it is a plain `fork()`, because CPython 3.13 defines `VFORK_USABLE` only under
`__linux__`. Upgrading joblib on the Mac would therefore hide these forks from an `os.fork` audit
hook without removing them.

### Stage S26.2 What the pool costs, and when it pays

The measured call is `G_Local(y, w, permutations=999, star=True, seed=42)` exactly as the tool
makes it, on queen weights. Inputs are the suite's `_lattice()` at 8×8 (the test's 64 cells) and
12×12 (S25.6's 144), and a seeded Voronoi tessellation with a north-south gradient at 3,000 to
85,000 cells. The tessellation is tract-like, about six neighbours a cell and at most 13; Illinois
has 3,265 tracts, and 85,000 is roughly every US tract. "Cold" is a fresh process, with `-1` and
`1` interleaved. CPU counts the process plus its reaped workers.

On the image (`agent-api`, Python 3.11, no numba, 8 vCPU, 1-minute load 0.4–2.5), the code ran from
a throwaway copy in the container's `/tmp`, with nothing deployed. Each cold cell is six runs across
two containers of the same image, which was recreated without a rebuild between the two sets of
runs. "Warm" is the second and third call in one process, the way a long-lived server makes them.
loky keeps a pool's workers for 300 s after a call (joblib's `idle_worker_timeout` default, in both
versions):

| cells | cold, `n_jobs=-1` | cold, `n_jobs=1` | warm, `-1` | warm, `1` |
|---|---|---|---|---|
| 64 | 0.23–0.30 s | 0.016–0.017 s | not run | not run |
| 144 | 0.28–0.30 s | 0.024–0.025 s | 0.035–0.038 s | 0.021 s |
| 3,000 | 0.49–0.62 s | 0.30–0.38 s | 0.16 s | 0.25 s |
| 10,000 | 0.94–1.27 s | 0.93–1.08 s | 0.64–0.65 s | 0.95–1.01 s |
| 30,000 | 2.57–3.77 s | 3.43–3.84 s | 2.22–2.23 s | 3.37–3.42 s |
| 85,000 | 8.41–12.28 s | 13.27–14.59 s | 8.2–9.0 s | 13.0–13.1 s |

So on the image the pool costs a start-up of about 0.25 s, paid on the first call and again after
each 300 s idle, and it pays back only on large layers. Cold, the two are even at 10,000 cells; the
pool is ahead by about 0.5 s at 30,000 and 3.9 s at 85,000 (medians). Warm, it is behind at 144
cells and ahead at 3,000 (nothing in between was measured): by 0.09 s there, 0.3–0.4 s at 10,000 and
4–5 s at 85,000. It always uses more CPU in total. Cold at 30,000, for example, the pool took
12.7–13.9 CPU seconds against 9.5–10.7.

On the Mac (Python 3.13, numba 0.61, 14 cores), cold, under a 1-minute load of 32–77 throughout.
Readings at the end of serial runs were 32–67, so the load was mostly other sessions; the highest
readings include the pool's own 14 workers:

| cells | `n_jobs=-1` | `n_jobs=1` | CPU seconds, `-1` against `1` |
|---|---|---|---|
| 64 | 50–65 s | 8.8–13 s | 276–286 against 13–15 |
| 144 | 47–77 s | 7.1–39 s | 272–288 against 12–17 |
| 3,000 | 47–86 s | 11–13 s | 289–306 against 14–16 |
| 10,000 | 43–162 s | 10–31 s | 280–356 against 16–19 |

With numba, serial costs about the same at every size, because almost all of it is compiling
esda's kernels, once per process. The pool compiles them again in all 14 workers, at 19–25 CPU
seconds each. Blocking numba with an import shim on the same Mac separates the two costs: serial
falls to 0.016–1.4 s, and the pool still takes 6.0–12.4 s and 32–74 CPU seconds to start its
interpreters. The image has no numba, which `requirements.txt` does not ask for, so esda and
libpysal fall back to plain-Python loops. At these sizes that is the faster stack by far: 0.31 s
at 3,000 cells against 11–13 s on the Mac. The Mac's numbers measure numba's compiler, not
production.

End to end through `local_getis_ord` on the image, the before module is the deployed one, which
is byte-identical to `prototype`'s, and the after module is this change. Runs are interleaved and
start with esda already imported, because the first call in a process also pays 1.1–1.2 s for
that import either way:

| cells | before | after | of which `G_Local`, before against after |
|---|---|---|---|
| 144 | 0.35–0.36 s | 0.066–0.069 s | 0.31 s against 0.023 s |
| 3,000 | 0.81–0.94 s | 0.62–0.64 s | 0.51–0.62 s against 0.32–0.33 s |
| 10,000 | 2.06–2.14 s | 2.13–2.17 s | 0.96–1.02 s against 1.02–1.03 s |
| 85,000 (two runs each) | 17.7–18.1 s | 22.8–23.5 s | 7.9–8.0 s against 12.7–13.2 s |

For `test_getis_ord_finds_hot_and_cold_ends`, the call phase went from 0.47–0.52 s to 0.23–0.25 s
on the image. On the Mac, under a load of 34–62, it went from 60–75 s and 299–311 CPU seconds to
13–43 s and 17–20 CPU seconds. Children started during the test went from 10 to none on the
image, and from 16 to none on the Mac.

**Revised during the work.** A first draft of this entry, the code comment and the test said the
pool was "never faster up to 10,000 areas". That came from cold runs in a single container. In
the recreated container, the pool's cold median was 17–19% lower at 30,000 and 85,000 cells, and
serial's was 12% higher at 10,000, which made 10,000 even rather than a win for serial. Warm runs
then put the crossover somewhere between 144 and 3,000 cells. The claim was wrong, and the trade
above replaces it.

### Stage S26.3 The same answer

`crand` draws the whole permutation matrix from the seed (`vec_permutations(max_card, n,
permutations, seed)`) before it branches on `n_jobs`. The workers only split the areas.
Measured: `p_sim`, `z_sim`, `Zs` and `rGs` were hash-identical between `-1` and `1` in every run
and at every size, on the image, on the Mac with numba, and on the Mac without it. `p_sim` and
`rGs`, the two hashed in the warm runs, were also identical across the warm calls and matched the
cold runs. Through the tool on the image, the per-feature `hotspot_class`,
`gi_z` and `gi_p`, and the whole JSON result (ids and urls aside), were identical before and
after at 144, 3,000, 10,000 and 85,000 cells.

The hashes also showed something about the two stacks. The permutation matrix itself is
bit-identical with and without numba (`vec_permutations` with the same seed, compared directly at
3,000 cells), so `p_sim` agrees between the Mac and the image at every size compared. The
statistics differ in the last bits between stacks: `rGs` by at most one ulp between numba and
plain Python on the Mac, and `Zs`, `z_sim` and `rGs` between the Mac and the image even with
numba blocked, so not all of the Mac–image difference is numba's.

### Stage S26.4 The guard

`test_permutation_inference_starts_no_process_pool` replaces `joblib.Parallel` with a function
that raises, then runs `local_getis_ord` (Gi* and Gi), `local_moran_lisa` and
`global_spatial_autocorrelation`. esda imports `Parallel` inside `parallel_crand` at call time,
so patching `joblib` is patching it where it is used. Against the deployed module the test fails
with *"esda started a joblib process pool"* from `local_getis_ord`, both in the image and on the
Mac. With this change it passes. It would also catch a future esda that flipped `Moran_Local`'s
default.

### Stage S26.5 What this does not cover

* **National-scale layers pay for it.** At 85,000 cells, `local_getis_ord` takes about 5 s longer
  on the image (22.8–23.5 s against 17.7–18.1 s). At 30,000 cells the statistic alone takes
  about 0.5 s longer cold and 1.2 s longer warm. If layers that size matter, the pool could come
  back off macOS and above a size threshold, for example `n_jobs=-1` when
  `sys.platform != "darwin"` and the layer has 10,000 or more areas. That keeps the fork off the
  Mac and the start-up off small layers. It is not done here, for two reasons. It adds a
  platform branch to a statistics call. And every pool, once started, keeps eight interpreters
  in the agent container for 300 s.
* The fork half is prevention by mechanism, not a fix for an observed crash. As S25.6 records,
  this route was not reproduced in a realistic order.
* `Moran`, `Geary` and `G` take no seed, so `global_spatial_autocorrelation`'s p-values still
  vary between runs. That is unchanged here.

---

## Stage 27 — A library that crashes instead of refusing {#stage-27}

`regionalize` (`agent_runtime/analysis_spatial_stats_tools.py`) hands a contiguity graph to
pygeoda, GeoDa's C++ core, inside the agent's own process. Given a graph that falls into more than
one connected part, pygeoda does not raise. Three of the five methods segfault and the other two
can spin without returning, and in production the process that goes down is the gunicorn worker
serving the turn. The tool's only pre-flight check was `w.has_isolates()`, and a layer split into
blocks of several areas each passes it.

### Stage S27.1 What it did, measured

The crash report's layer is a 5x5 lattice built as `box(-88.3 + c/100, 40.0 + r/100, -88.29 +
c/100, 40.01 + r/100)`. A cell's right edge and its neighbour's left edge come from different
expressions, and three of the four column joins miss by one ulp (`-88.29` against
`-88.28999999999999`), as does one of the four row joins (`40.019999999999996` against `40.02`).
That is **8 parts and no island**. The report said 5; libpysal and pygeoda both count 8. Built
with exactly shared edges, the same lattice runs fine.

Each call ran in its own process, on macOS (Python 3.13, pygeoda 0.1.3):

| method | on a split graph |
| --- | --- |
| skater, redcap, schc | SIGSEGV every time: the report's lattice at n_regions 2, 3, 5 and 8; two separate 4x4 blocks at 2 and 4; an 8x8 lattice plus one detached cell at 2 and 4 |
| azp | never returned (killed at 30 to 60 s) on the report's lattice at 2, 3, 5 and 8 and on the island layer at 2 and 4; finished on the two blocks at 2 and 4 |
| max-p | never returned when some part could not reach `min_bound`: the report's lattice at 1500 and 4000 (its two-area parts hold less), the island layer at 3000; finished on the two blocks at 3000 |

Whether azp and max-p return depends on the data and the split, so neither can be relied on. On a
4-part variant of the lattice (right edges computed as `-88.3 + 0.01 + c/100`), azp finished at 8
and max-p at 1500, with every part holding at least 2,113. The max-p rule held when the audit
controlled for the data: with every area's value at 800, the report's lattice finished at 1600,
which its two-area parts can just reach, and hung at 1700.

A linux/amd64 replica of the deployed environment (Python 3.11.16, pygeoda 0.1.3, libpysal
4.14.1, numpy 2.4.6) reproduced every case re-run there. On the 4-part variant at n_regions 3,
skater, redcap and schc segfault and azp hangs. The tool itself segfaults on the Maui and San
Francisco layers below, and the tests in S27.3 die with SIGSEGV on the report's lattice.

A hang is not idle. azp spun at 4.9 s of CPU per 5 s of wall time and released the GIL: on macOS
the main thread kept waking on schedule. Inferred rather than measured in gunicorn: one such turn
holds one of the worker's four threads and one core for good, while the worker's heartbeat and
its health check carry on. That is the S12.1 failure, four hung calls being the whole service,
reached by another road, and nothing notices until the fourth.

Real layers get here through the agent's own tools, `admin_boundary(subdivide="tracts")` and then
`regionalize`, on the code before this stage:

* **Maui County, HI**: 48 tracts in three parts, Maui, Molokai and Lanai (43, 3 and 2 tracts),
  and no island. skater, redcap and schc segfault; azp was still running at 90 s.
* **San Francisco County, CA**: 244 tracts, one of them the Farallon Islands (`06075980401`), an
  island. skater segfaults all the same: the island earned a note (*"the algorithm may place them
  alone or fail"*) and then the crash.
* **Monroe County, FL** has the same shape (the Dry Tortugas tract) and segfaults the same way.
  **Kitsap County, WA** is connected and regionalizes normally.

### Stage S27.2 The guard

Before any algorithm runs, the tool counts the connected parts of **the graph pygeoda will
walk**, read back through its own `get_neighbors()` rather than rebuilt with libpysal. The two
agreed on every layer above, but a guard that relies on two implementations agreeing is weaker
than one that reads the input itself. Reading the neighbours and running a union-find over
10,000 areas takes 16 to 37 ms on the dev Mac.

More than one part is refused, for every method and every `n_regions`. Whether to refuse only
when `n_regions` is below the number of parts was considered, since every part needs a region of
its own. That is not where the crash starts: skater segfaulted with `n_regions` equal to the
number of parts (8 on the lattice) and above it (4 on two blocks). So the error says that no
method or `n_regions` gets around it, which also stops a retry with a larger count.

An island is a part of one, so the same check covers it, and the `has_isolates()` note is gone.
All it ever did was announce the crash that followed.

**The same hang on a connected layer.** max-p also spins when no region can reach `min_bound`, and
on a single block that is exactly when the layer's total of `bound_column` is below it. Measured
on an 8x8 lattice totalling 33,212: a bound of 33,211 or 33,212 returns one region, and 33,213 or
double the total never returns. *"Regions of at least 50,000 people"* in a county of 40,000 is
that call, so it is now refused, with the total named.

The refusal follows *errors name the alternatives*:

* the number of parts, their sizes, and how many are islands;
* when at most 50 areas lie outside the largest part, their ids as `outside_largest_part`, in
  the column named by `id_column`. That is the readable label when it is unique, otherwise the
  first text or integer column that is, and never one of the analysed columns: `_prepare` has
  coerced those to numbers, so `"1,100"` in the file is `1100` there, and `select_by_attribute`
  reads the file. A tract `NAME` is unique within a county but not across a state. The hint then
  names the call that keeps the largest part, `select_by_attribute` with `op='not_in'`, and says
  to regionalize that selection. Verified end to end on Maui: refused, then 43 tracts selected,
  then 5 regions;
* the other parts one at a time. One other part is selected with `op='in'` and the same list.
  With several, `smaller_parts` lists each, and the hint says how many have the 8 areas
  regionalization takes (`_MIN_OBS`). When none does, it says so and leaves them as blocks of
  their own;
* under `weights='rook'`, whether queen contiguity would join the layer. This is computed, not
  guessed, because queen also counts areas that meet only at a corner;
* for gaps that should not be there (slivers, rounding), that the boundaries need snapping first.

The `connectivity` block (returned by `spatial_weights`, the global and local autocorrelation
tools and the regression) now carries `components`, and `spatial_weights` says *"the graph falls
into N separate parts"*. The old hint after a bad result already said *"run spatial_weights to
inspect it"*, and on this lattice that would have shown `islands: 0` and nothing else. The
regionalize tool description now states the precondition as well, since a tool description is
part of the architecture.

### Stage S27.3 A test that cannot take the suite with it

Any test that could hit either failure runs the call in a child process (`sys.executable -c …`)
and asserts on the exit code. Against the old module on the Mac, the four tests that give it a
split graph die with *"died with exit -11 (SIGSEGV)"*, the max-p test hits its timeout, and the
run completes. The Linux replica showed the same for the three such tests that existed before the
audit. Two details would each have produced a false result:

* **The fixture is a GeoPackage.** GeoJSON writes coordinates rounded, which turns
  `-88.28999999999999` back into `-88.29`. Measured: the lattice comes back from a GeoJSON
  round trip as **one** block, so every assertion on it would pass against the crashing code. The
  GeoPackage keeps all 8 parts. The agent's own outputs round the same way: `select_by_attribute`
  writes GeoJSON, and in the audit a selection from the split lattice came back joined.
* **`close_fds=False` and no `cwd`**, which keep CPython on `posix_spawn` on macOS. A fork after
  PROJ has run in the test process can kill the child before exec (the open
  `claude/fork-safe-subprocess` work), and that -11 would read as the tool crashing.

The calls that segfault run first and the ones that hang run last, under a 120 s timeout, so a
regression fails fast where it can. Mac suite: 1653 passed, 4 skipped (1645 before; the eight new
tests are the difference). On the Linux replica, the module's test file as it stood before the
audit passed 38 of 39. The one failure was the distance-band island test, which is Linux-only and
is fixed separately on `claude/distance-band-no-island`.

### Stage S27.4 What an independent audit changed

Before this landed, a separate agent re-derived every number above with its own scripts. It
found four things wrong, all corrected here:

* **The first matrix was run on the wrong lattice.** The harness built the right edges as
  `-88.3 + 0.01 + c/100`, the 4-part variant, so the first version of the table said azp
  finished at 8 and max-p at 1500 on the report's lattice. Re-run on the report's own recipe,
  both hang.
* **max-p's hang on a connected layer** (S27.2) was not guarded. The guard counted parts, but
  the table's own max-p row gives an unreachable bound as the cause, and one block can have that
  too.
* **Ids were listed from an analysed column.** With a text column `"1,100"` to `"1,124"` passed in
  `columns`, the refusal listed the coerced numbers, and `op='not_in'` kept all 25 areas instead of
  6.
* **The rest was offered as one `op='in'` selection.** For a mainland with two small islands, that
  selection was refused again as two parts.

It also measured the guard at 16 to 24 ms where one run here gave 37. The text now states a range.
The Linux replica checks above were not re-run after these fixes: Docker Desktop on the dev Mac
stopped responding after the disk filled.

### Stage S27.5 What this stage did not fix

* **Nothing inside regionalize joins a split that queen leaves.** The tool takes only queen and
  rook. pygeoda's `precision_threshold`, which exists for exactly this, changed nothing on 0.1.3:
  the lattice stayed in 8 parts at every value tried, from 1e-12 up to 0.02 degrees, under queen
  and rook, whether opened from a frame or from a shapefile. Snapping the coordinates first does
  work: `shapely.set_precision` on a 1e-9-degree grid joins the lattice into one block. A sliver in
  real boundaries needs a tolerance in metres, though, so offering it needs the same metric
  treatment distances get. Not done.
* **This checks the preconditions that were found. It does not make pygeoda safe.** Any other
  input that crashes or spins libgeoda still takes a worker or a thread. Containing every such
  failure would mean running the native call out of process, as the test does, at the cost of a
  process start per call.
* **A dropped area is a gap too.** An area dropped for a missing value may have been the only
  link between two parts. The refusal then lists the parts and the notes say rows were dropped,
  but nothing ties the two together.
* pygeoda's other variants (`azp_sa`, `azp_tabu`, `maxp_sa`, `maxp_tabu`) are not exposed and
  were not tested. Any new pygeoda call should go through the same checks.

---

## Stage 28 — The retrieval peer binds what retrieval asks for {#stage-28}

An API request turns MCP tools on unless it says otherwise, and the search peer passed no MCP
module list, which `make_langchain_mcp_tools` reads as every tool the MCP server registers, less
the two the agent unbinds by default: 14 of 16. So the deployed search peer bound the whole MCP
surface. The decider's line for search, "retrieve evidence (datasets, publications, notebooks)",
mentions none of it. The analyze peer has asked for `spatial_analysis_tools` since `fb8bdfaf`
(2026-06-09), and the remote list has honoured that since `6e48d65f` (2026-06-25). That commit
also made the API default ON, and its comment says why: "so the analyze peer's MCP tools
(spatial/data) are available by default". Search received the flag from the shared request
config, and has passed it through since the supervisor's first commit, `7adf7d1c` (2026-06-09).
Why search was given it: reason not recorded. That commit's message has no body.

### Stage S28.1 What search bound, measured three ways

**Enumerated in the deployed container.** The enumeration ran in `agent-api` (image
`deeb331964f6`) against the live `mcp-server`. It went through `default_search_fn` itself, with
`create_agent` replaced by a stop that keeps the tool list. Tokens are o200k_base counts of each
tool's JSON schema, as `convert_to_openai_tool` renders it.

| search peer, request flags | tools | MCP tools | schema tokens (o200k) | of which MCP |
|---|---|---|---|---|
| MCP on, no module list (the API default) | 39 | 14 | 7,183 | 2,248 (31.3%) |
| MCP off | 25 | 0 | 4,935 | 0 |
| MCP on, `mcpModules: ["search_tools"]` | 39 | 14 | 7,183 | 2,248 |
| MCP on, no module list, this change | 26 | 1 | 5,138 | 203 |

The first two toolsets have fingerprints `5465f2e44670` and `9a4a6cc1557b`. Those are the two
fingerprints production's `turn_instrumentation_toolset` lines logged for `sup_search`, so live
turns carried exactly these lists. The last row was produced by this commit's files, in a `/tmp`
overlay in the same container, against the same server.

**Counted by the provider.** The comparison uses the first search call of a conversation: one
message, since the search thread keeps its messages across turns. The system prompt is constant at
977 estimated tokens, the model is gpt-5.6-luna, and the message estimate is subtracted from the
input tokens. Without MCP tools that leaves 4,232–4,237 (n=11). With them it leaves 5,815–5,822
(n=9). So the 14 MCP schemas cost about **1,584 real input tokens on every search model call**,
and the ReAct loop sends them again with each call. Against that count, o200k over the JSON
overstates them 1.42x and the chars/4 estimator 1.49x. That is the same direction as the ~1.35x
measured on 2026-09-02, and somewhat larger; that figure was chars/4 over the system prompt and
schemas together.

**Called.** The `agent-api` journal holds 166 search model calls in 35 sessions, from 2026-09-22
to 10-02. 47 of them had the MCP tools bound and 119 did not, and search never called an MCP tool.
Its calls went to `keyword_search` (87), `semantic_search` (73), `opengeodata_search` (39),
`agent_kb_search` (39), `neo4j_search` (36), `web_fetch` (31), `spatial_search` (28),
`web_search` (18), `neo4j_get_element_by_id` (9), `neo4j_explore_related_nodes` (8) and
`get_kb_block` (2). In the same period, the only MCP call by any peer was one
`mcp_analyze_and_organize_results`, by analyze.

### Stage S28.2 What the 14 were, and what the search prompt asks for

| MCP module | bound | what its tools do |
|---|---|---|
| `element_tools` | 1 | `fetch_element_source`: a cited element's source file, by id, into the file store |
| `data_tools` | 3 | Chicago crime and community-area loaders, crime statistics |
| `spatial_analysis_tools` | 3 | crimes per community area, a crime map, organising results. Analyze binds these |
| `image_tools` | 2 | describe an uploaded image or map file (`file`). Only the local fallback's `_b64` versions take base64 |
| `notebook_workflow_tools` | 2 | build a tool from a notebook, list the built ones |
| `generic_executor_tools` | 2 | run a stored workflow or code element. Both refuse unless `AGENT_ALLOW_WORKFLOW_EXEC` is set, and it is unset in both containers |
| `ingest_tools` | 1 | ingest a GitHub repository |
| `search_tools` | 0 | its one tool, `search_external_resources`, is unbound by default (`ea7af023`) |

`SEARCH_AGENT_PROMPT` asks the search agent to gather evidence: the internal searches, the
external catalogs, the open web, and in rule 8, the by-id lookups. Those are
`neo4j_get_element_by_id`, `neo4j_explore_related_nodes` and an element's source file. The last is
the only tool in `element_tools`, and it fits the decider's line for search ("datasets,
publications, notebooks"). Neither the prompt nor that line asks search to compute, to describe
images, to build or run workflows, or to ingest a repository.

### Stage S28.3 The change

- **`build_search_agent_executor` defaults `mcp_modules` to `SEARCH_MCP_MODULES = ("element_tools",)`.**
  The default applies when a request names no modules, the way `default_analyze_fn` falls back to
  `spatial_analysis_tools`. A request's `mcpModules` still replaces the default for both peers.
  The reference client (`examples/iguide_chat_prototype.html`) sends `search_tools, data_tools,
  spatial_analysis_tools`. It binds the same six MCP tools before and after: toolset
  `0ab463ea4e45` both times, measured in the container. The dashboard sends the same list, but
  behind an MCP checkbox that starts unchecked.
- **`make_langchain_mcp_tools` now binds exactly the scoped tools, even when that is none.** It used
  to keep the whole remote list whenever no remote tool matched the scope. That is why
  `["search_tools"]` bound all 14: its only tool is unbound before scoping runs. A server
  without `fetch_element_source` would likewise have handed search the other 13. An empty scope
  now logs a warning.
- **Rule 8 names `mcp_fetch_element_source`, the name the tool is bound under.** The four lines are
  byte-identical to rule 8 on `origin/backend_swap`. That wording came from the merge `7794bc15`
  (2026-08-27), which applied `66e71d54`'s `mcp_` prefix (2026-08-12) to the rule-8 text that
  `839a855b` had restated. `66e71d54`'s audit found that the unprefixed name "exists under no
  path".
- **The API notes said `mcpModules: null` means all MCP modules.** That was already wrong for
  analyze. They now name each peer's default.
- **`rag_pipeline/tests/test_search_peer_mcp_scope.py` (8 tests) reads the search peer's real
  assembly.** The MCP listing is stubbed with every `@mcp_tool` under `MCP_server/tools`, which is
  the same 16 names the deployed server listed. The file covers six behaviours:
  - the default binds `mcp_fetch_element_source` and nothing else, remotely and through the local
    fallback;
  - MCP off binds no MCP tool;
  - `mcpModules` still reaches search;
  - a scope with no remote match binds nothing;
  - analyze keeps its three tools;
  - the MCP tools search binds are exactly the ones `SEARCH_AGENT_PROMPT` names.

  Each code change was reverted in turn. Without the default, 4 tests fail; without the
  empty-scope fix, 2; without the prompt fix, 1.

Suite: 1688 passed and 4 skipped before, on `cd664cb`; 1696 passed and 4 skipped after.

### Stage S28.4 Revised during the work

- **The scope first proposed was `search_tools`.** The name suggests search, but its one tool is
  unbound by default. Under the old empty-match rule, that scope reproduced the unscoped toolset
  exactly, fingerprint `5465f2e44670`, in the deployed container.
- **Binding no MCP tool at all was the other candidate.** It would have dropped the one tool rule 8
  names, which backend_swap's `66e71d54` renamed so the search peer could call it. It would also
  have staled PR #41's `NOT_TOLD` entry for search's MCP binding, which that PR's
  `test_no_untold_entry_outlives_its_binding` rejects. Search still calls the factory, so that
  entry stays true, and its reason still holds.
- **The first overlay run proved nothing.** It copied only `agent_runtime/` into `/tmp`, so
  `_allowed_remote_tool_names` could not import `MCP_server/tools` from beside it and returned None.
  Every scope then bound all 14 tools. With `MCP_server/` copied too, as in `/app`, the scope held.
  The image copies `MCP_server/` on purpose (`rag_pipeline/Dockerfile`), so the deployed layout
  resolves its modules. The failure mode itself is unchanged (S28.5).

### Stage S28.5 What this stage did not fix

- **With no module list, 10 of the 14 MCP tools now reach no peer.** These are the `data_tools`,
  `image_tools`, notebook-builder, executor and ingest tools. Before this change only search had
  them, the decider's line for search describes only retrieval, and the journal shows none called.
  A request that names their modules still binds them, in both peers, except `image_tools`, which
  cannot scope (below).
- **This takes the notebook builder off the default path.** PR #42 records that the maintainer
  declined unbinding the remote notebook builder. This change does not unbind it, since
  `mcpModules: ["notebook_workflow_tools"]` still binds it. But on the default path, only the search
  peer had it.
- **`collect_capability_inventory` still lists every MCP tool.** So "what can you do" can describe
  those ten, which no peer binds by default.
- **Remote scoping still fails open when none of the named modules yields a tool name.** That
  happens for a module that cannot be imported, for `image_tools`, and for
  `generated_notebook_tools` with nothing generated. `_allowed_remote_tool_names` then returns
  None, and the caller keeps the full list; its docstring says this is deliberate. The overlay in
  S28.4 shows what it does to a scope. Named beside a module that does resolve, such a module's
  tools are silently dropped instead: `["image_tools", "data_tools"]` binds the three data tools.
- **`image_tools` cannot scope the remote list.** The scoping reads `.name` from the plain functions
  `_make_image_tools` returns, which have none. The server's names (`describe_image`) also differ
  from the fallback's (`describe_image_b64`). Measured: `include_modules=["image_tools"]` binds all
  14 remote tools.

### Stage S28.6 Corrected after an independent audit

An auditor re-derived the entry's 53 claims, plus the code comment and the commit message, with
its own scripts over the same journal and probe output. It reproduced every count, token figure,
fingerprint, range, ratio, mutation count and suite total. Two claims were wrong, and both are
corrected above:

- **Rule 8's provenance.** Its four lines were said to be ported byte for byte from backend_swap
  `66e71d54`. They match rule 8 on `origin/backend_swap`, which took that wording in the merge
  `7794bc15`; `66e71d54`'s own rule 8 is worded differently.
- **The image tools' input.** They were said to take base64. The bound remote tools take an
  uploaded `file`.

Nine were imprecise and are reworded in place:

- the 14-of-16 count;
- the first call of a conversation, not of a turn;
- the full list of search's calls;
- the comparison with the 1.35x;
- the stage-table row;
- `image_tools` under `mcpModules`;
- what makes scoping fail open;
- the date of the analyze scope;
- the purpose list in the `executor_factory` comment.

One inference the logs cannot show, that the decider never sent tool work to search, now says
what the decider's line for search describes instead.

The audit reported after #63 had merged, so the squash commit `c7706e3` still says "ported byte
for byte from backend_swap 66e71d54", "first call of a turn" and "Recorded as Stage 23".

---

## Stage 29 — Thirty-five branches into one log {#stage-29}

On 2026-10-03 everything finished was landed in one pass: 35 branches, as 36 merges. That was
20 of the 21 PRs open at the start, the three that other sessions opened while it ran (#48,
#49, #51), and 12 finished branches that had never been opened as PRs (#50, #52–#60, #62,
#63). The 21st, #12, targeted the wrong branch and was ported instead (#61). Every merge
gated on the full suite, and every one after #32 also gated on CI (Linux, Python 3.11, the
deployed image's versions). The suite went from 1648 to 2048 passing.

### Stage S29.1 Why the stage numbers here differ from the PRs' own

Each branch had appended its stage to the end of this file as it stood when the branch was cut.
So nine called themselves Stage 13, two called themselves S12.8, and others jumped to 20 or 22
to stay clear of the collision. Each was renumbered to the next free number **in merged order**,
which is the honest chronology of what is on `prototype`. Only lines the branch itself added
were renumbered, never text already on `prototype`. Sub-stages went to the end of their parent,
not the end of the file.

| PR | claimed | landed as | | PR | claimed | landed as |
|---|---|---|---|---|---|---|
| #35 | 14 | **14** | | #34, #42 | 13, S13.5 | **19**, S19.5 |
| #37, #40, #45, #46, #51 | 13 + subs | **15**, S15.1–S15.9 | | #38, #50 | 13 + subs | **20**, S20.1–S20.11 |
| #30, #31, #39 | S12.8, S12.8, S12.9 | S12.8, **S12.9**, **S12.10** | | #52 | 17 | **21** |
| #43 | 20 | **16** | | #53 | 15 | **22** |
| #36 | 13 | **17** | | #54 | 21 | **23** |
| #32, #44 | 13 + subs | **18**, S18.1–S18.6 | | #47 | 22 | **24** |
| #33, #41 | S8.5, S8.6 | S8.5, S8.6 | | #57 | 16 | **25** |
| #48 | S13.5 | S13.5 (extends Stage 13) | | #58 | 19 | **26** |
| #62 | S9.8 | S9.8 | | #59 | 18 | **27** |
| | | | | #63 | 23 | **28** |

Stacked branches (#40 on #37, #41 on #33, #42 on #34, #44 on #32, #50 on #38, #45 on #40) were
diffed from the **original** tip of the branch they contained. The tip as it stood after landing
already included `prototype`, and diffing against it would have re-added everything.

### Stage S29.2 Four conflicts git merged cleanly and got wrong

Each pair passed its tests apart and failed together. Git reported no conflict in three of the
four; the fourth was a textual conflict whose right answer was neither side alone.

- **A lenient assertion hid a stale fake** (`rag-tests-offline` × #50). Layer identity gave
  `_write_layer` a `key` argument. A test's fake still took two arguments, so inside the tool the
  call raised `TypeError`. The assertion `in (None, "my_county")` passed anyway, "None if the
  lookup failed first". Once TIGERweb was stubbed offline the lookup could not fail, the
  assertion became exact, and the break showed. The fake now matches the signature.
- **A fake on the old seam** (`fork-safe-subprocess` × #53). The QGIS tools moved from
  `subprocess.run` to `fork_safe.run`. #53's test still patched `subprocess.run`, so the real
  interpreter started. The fake was re-pointed the way the fork-safe branch had re-pointed the
  code-execution tests.
- **Two edits to one call that do not compete** (#53 × #38/#50). One dropped `overwrite=True`
  so an earlier answer's link keeps its bytes; the other added `content_key=key`. Both were kept.
  Layer identity by input is precisely what makes a fresh file per run safe: a re-run makes a new
  file and replaces its layer.
- **Two fixes for one cause** (#62 × #54). Both sessions found that `secure_filename` renames an
  upload, so "My Data.geojson" comes back "My_Data.geojson". #54 registered ids so the upload is
  not drawn twice; #62 paired previews by position so the url attaches. The merge kept both and
  dropped the name match that each had replaced.

### Stage S29.3 A live vulnerability, ported from a PR to the wrong branch

#12 targeted `main`, which is eleven months behind `prototype`, the default branch. It fixed a
path traversal in the metadata extractor that `prototype` still had in a changed form:
`os.path.join("/tmp", key)` followed a caller-controlled key out of `/tmp`. A new test shows
`'/etc/escape.py'` downloading to `/etc/escape.py` on the unpatched code. Only #12's own commit
was ported, as #61, so `main`'s other commits did not come with it, and #12 was closed with a
pointer.

### Stage S29.4 Corrections made on landing

A branch that corrects documentation goes stale like any other, so each claim was re-measured
rather than merged as written:

- #60's "53 tools" was **52**: `kb_run_geofunction` had since left the analysis peer (Stage 19).
  Its line reference had also moved, and is now a search hint.
- #27's tier paragraph read as though the repo supplies a credential. It does not: the
  precedence reverses, so the tier-specific variable wins over the bare one. Prod's cluster is
  deliberately absent from `_TIERS`.
- #32's record of its two Linux failures now points to Stages 14 and 15. Those fixes landed
  first, so the workflow's first run on `prototype` was green.

This file had defects of its own, now checked mechanically on every merge, and fixed:

- a duplicate Stage 12 index row
- missing `---` separators before stages 5, 14, 15, 16 and 17
- missing index rows for 13 and 24
- a sub-stage that landed ahead of its predecessor (caught before it was pushed)

### Stage S29.5 What was deliberately not merged

- `claude/benchmark`: its documentation was asked to stay on that branch only.
- Large, never-pushed lines that change behaviour rather than fix it, each needing a decision of
  its own:
  - `claude/extraction-integration` (146 commits; its session was running a dev server at the
    time) and `claude/extraction-review-response`
  - `claude/decision-trace-export` (the decision-model research) and `claude/heuristic-menu-fix`
  - three `worktree-agent-*` workflow scratch branches
- #22 (closed on purpose), and local review copies of merged PRs.
- About two dozen branches 120 to 450 commits behind. Merging them would reintroduce code
  `prototype` deliberately left behind.

Dependabot alert #1 (MapLibre attribution XSS) is fixed on `prototype` by #49: it declares
`^6.11.2` against a vulnerable range of `<= 6.4.0`. The alert stays open until GitHub rescans.

---

## Stage 30 — A file_id and a path are checked against the file's owner {#stage-30}

*2026-10-03. Branch `claude/scope-path-and-id-access`, off `447b961`.*

Stage 21 scoped a bare filename and left the two other ways of naming a stored file open
(S21.5). A file_id was checked against its owner only by the download endpoint, and a path into
the store was not checked at all. This stage decides how each is scoped and closes both in
`file_store`, which every tool's lookup already goes through.

### Stage S30.1 What an id and a path reached

Measured with a probe on `447b961`. Alice wrote `summary.md` in `conv-alice`. From `conv-bob`,
bob reached it six ways: through `read_text_file` and through `execute_code(input_files=[...])`,
each by its file_id, by `outputs/<id>__summary.md` (the `path` that `write_output_file` reports)
and by its absolute path (the `path` that `read_text_file` reports). He also read her record,
`metadata/<id>.json`, and `write_text_file(..., overwrite=True)` replaced her file's bytes.

The id half was one missing check. Every lookup by id goes through `get_file_record`, and outside
the store only `GET /agent/files/<id>/download` called `may_read`. So every tool that takes an
id took another user's. That was measured for the geo and QGIS tools and for `resolve_file_ref`,
rs-embed's route; for terrain it comes from reading the code. And
`_augment_user_input_with_file_ids`, which lists a chat request's file_ids in the prompt, gave
bob alice's filename.

The path half came from `_allowed_roots()`. The storage root is one root. The default store,
`agent_chat_files/`, also sits inside the repo root, which is another. And `.env.example` sets
`UPLOAD_FOLDER` to the store's `uploads/`, which makes a third. A path that any of them admitted
was read or written without a record ever being consulted. Two more readers had routes of their
own:

- `langchain_geo_tools._resolve` opened any path that existed.
- QGIS assembles a shapefile from every file beside the named part whose name shares its stem,
  because uploads are stored as `<file_id>__<name>` and the parts do not sit side by side. So
  bob's `parcels.shp` was assembled with alice's `parcels.dbf`, which holds the attributes.

### Stage S30.2 The policy, decided

- **An id is honoured wherever the owner check passes, in any of the owner's conversations.** The
  check is the one `find_files` makes: `may_read`, with unowned records allowed. The
  conversation is not part of it, for three reasons. The conversation scope exists to tell files
  with the same name apart, and an id names one file. The conversation id comes from the client,
  so it could not be what protects an id. And the download link, the other place ids are used,
  already works in every one of the owner's conversations. In dev and demo nobody is identified,
  so an id reaches its file from any conversation, as the link does there.
- **A path into `uploads/` or `outputs/` is the record it names, with that record's checks.** Every
  record reports its file's path to the model, and the model passes paths back. Refusing paths
  outright would break calls that work today and protect nothing the id check does not. The
  on-disk name `<file_id>__<filename>` names the record, and the record must name the same file
  back. A file that no record names has no owner to check, so it is refused, as its id would be.
- **No path through these tools reaches `metadata/`, for reads or for writes.** A record says
  whose its file is, and that is exactly what the checks read. No tool has a use for one, the
  owner included.
- **A write by path replaces only an output this conversation wrote for this caller.** This is the
  rule `overwrite=True` follows (Stage 22), and it is now one function, `may_replace`, that both
  use. With no conversation bound, nothing qualifies. Uploads are never replaced. A write by path
  may not create a file in `uploads/`, `outputs/` or `metadata/` either, because nothing could
  list it, link to it or read it back. `write_output_file` is how a file enters the store.
- **The unowned legacy pool follows `find_files`' reuse policy.** It is readable by id and by path
  from any conversation, by any caller, in strict token mode too. Only the browser download refuses
  it once strict (S9.3), and that endpoint keeps its own rule. Nobody replaces it by path, because
  every conversation reads it.
- **A refusal reads exactly as a missing file does**, for an id and for a path. The download
  endpoint's own refusal said "No file found for id" where an unknown id says "unknown file_id".
  S9.3 had made both a 404, but the different words still confirmed the id. They now match.

### Stage S30.3 What changed

- `get_file_record` makes the owner check. `require_file_record`, `resolve_file_id` and
  `resolve_file_ref` inherit it, and so does every tool that takes an id.
- Only a single token of letters, digits, `_` and `-` is looked up as an id. The id becomes the
  record's filename, `metadata/<id>.json`, so a path or a filename is never read as one. Every id
  the store has minted is `file_` followed by twelve hex digits, and the test fixtures' `file_demo`
  still resolves.
- `managed_path_record(path, write=...)` is the rule for a path. It returns None for a path outside
  `uploads/`, `outputs/` and `metadata/`, so the caller's own rules apply as before. Three callers
  use it:
  - The file tools' resolver, for every candidate path, whichever root admitted it. That resolver
    serves `read_text_file`, `inspect_file_for_analysis`, `write_text_file`'s path branch and
    `execute_code`'s `input_files`.
  - The geo tools' path branch.
  - QGIS, for each shapefile part it gathers. A part must also come from the named part's
    conversation or from none, which is what a name looked up in that conversation finds
    (Stage 21).
- The directories are matched by device and inode, not by name. `Path.resolve()` does not
  canonicalise case, so on a case-insensitive filesystem `OUTPUTS/x` is inside `outputs/` while
  being a different string. Code execution's reserved directories were caught out the same way
  (CLAUDE.md).
- A read by path now reports the record it resolved: its `file_id` had been null and its
  `download_url` absent. `execute_code` stages the file under its filename as well as its id.
- Skill resources are never taken from the store's own directories, for listing or for loading.
  A skill directory that contained the store would otherwise have offered its files with no
  owner check.

### Stage S30.4 Revised during the work

The first version matched each of the store's directories by inode, but only those that already
existed. In a fresh store whose `outputs/` had not been made yet, nothing matched, so
`write_text_file("outputs/report.md")` created the directory and a file that no record names.
`test_a_new_file_is_not_created_in_the_store_by_path` caught it. The directories are now made
before matching, as every other use of them makes them.

An independent audit re-derived every figure below, and all of them reproduced. It changed four
things:

- **The QGIS part rule first required the named part's own conversation.** That silently dropped
  a user's own part uploaded with no thread id: the layer lost its attributes and nothing said
  so. A part from no conversation now counts too, as it would for a name.
- **Two statements were broader than the code.** "`metadata/` is never reachable by path" and
  "every path into the store" held for the file, code and geo tools, not for every reader of the
  store. They now name the tools. Skill resources were a further reader, and are now covered.
- **The download endpoint's log line** for its own refusal said "does not belong to this
  caller". Only an unowned file in strict mode reaches it now, so it says that. Another user's id
  is refused earlier, in `require_file_record`, and is logged as an unknown id.
- "Both had been null" was wrong: the `download_url` key had been absent, not null.

### Stage S30.5 Verification, and what it costs

- `test_path_and_id_scope.py` has 65 tests. On `447b961`, 48 fail and 17 pass. The 17 are what the
  checks must not break:
  - the owner's own file, by id and by both paths, through both read tools (6);
  - the same from another of her conversations (3);
  - the legacy pool (3);
  - dev mode (3);
  - the two lookups by id that already returned the record: a read reporting it, and staging
    under the filename (2).

  With the change, all 65 pass on the Mac. On a case-sensitive filesystem, such as the deployed
  one, the case test skips itself, so it is 64 passed and 1 skipped there.
- The skill and QGIS-part changes from the audit have no tests of their own. They rest on the
  audit's checks and on the existing skill and QGIS tests, which pass unchanged.
- Re-running the probe on the branch, each of bob's routes is refused and alice's bytes are
  unchanged. Alice still reaches her file by id and by path from another of her conversations.
- Full suite: 2113 passed, 4 skipped. On `447b961` it is 2048 passed, 4 skipped, so the
  difference is exactly this file's 65 tests.
- A read by id costs what it did, 0.15–0.16 ms. A read by path costs about 0.2 ms more:
  0.19–0.20 → 0.40 ms by relative path, and 0.14–0.15 → 0.35–0.36 ms by absolute path. These are
  medians of 30 warm reads on the Mac, three runs on a 1,400-record store and one on 5,000, with
  the same figures at both sizes. A path looks up the one record it names (twice, as written),
  where a lookup by name parses every record (S21.4).

### Stage S30.6 What this stage did not fix

- QGIS's own arguments are not checked here. A reference that is not a file_id, in any of the
  four QGIS tools, is passed to QGIS as given, and so is a Processing output path. A check on
  arguments cannot confine a general processing engine; that needs the kind of container
  `execute_code` runs in.
- QGIS job directories (`qgis_jobs/<conversation>/<job>`) and the store's other working
  directories hold no records, so they are not checked here either.
- Outside the store's own directories, every tool keeps the rules for a path that it already had.
- A write by path changes a file without updating its record's `size_bytes`.

### Stage S30.7 A file_id the code names is an input

*2026-10-08. Branch `claude/file-id-staging`, off `40356bd`.*

`execute_code` stages each input under its file_id and its filename (S30.3, and `_build_staging`
since before that). It staged only what it was told to, though: the conversation's attached files
and `input_files`. The file-making tools (`admin_boundary`, `overpass_search`, `add_map_layer`)
each hand the model a `file_id`, and the model then wrote code that opened that id and listed
nothing. The stored traces (`chat_traces`) of both live turns show it:

| turn | first `execute_code` | `input_files` | then |
|---|---|---|---|
| 19:12 UTC, `sess-1e8e3edd…` | `gpd.read_file("file_2272c8426ec9")` | none | run 2 passed `input_files` and read the filename |
| 21:34 UTC, `sess-07bc717f…` | `gpd.read_file("file_1ca3fe170834")` | none | run 2 listed `/work` (no GeoJSON in it), run 3 passed `input_files` |

The id was the right name for the file, and the interface took it in `input_files` but not in the
code. So the tool now reads the file_ids out of the program itself. `_file_ids_named_in` scans the
code, or the entrypoint file when there is no inline code. It matches minted ids only: `file_`
followed by 12 hex digits, with no identifier character on either side. Each id it finds joins the
staging list after the attached and listed ones, and the run's `input_files` marks it with
`staged_because: "named in the code"`.

**Ownership is the listed id's, no wider.** `_readable_ids` looks a named id up with
`get_file_record` alone, so it gets the same owner check S30.3 put there. It never uses
`_resolve_input_file`'s path fallback: a token found in program text is never a host path. Bob's
code naming Alice's id stages nothing, and `input_file_errors` reads "named in the code, but no
file you can read has this file_id". An id that was never minted gets the same message, so the
reply does not reveal that Alice's file exists. The staging itself is unchanged: the same
`_build_staging`, caps and `_stage_inputs` boundary checks. Since the change sits in the tool, it
applies to every backend.

Tests (`test_file_id_named_in_code.py`, 10): six fail on `40356bd`. These are the positive cases
(inline code, the filename of a named id, an entrypoint file, an upload) and the two that check the
refusal message. The other four pass on both versions: a listed id unchanged, an id both listed and
named staged once, code naming no id staging nothing, and another user's id never reaching the
sandbox.

**What it does not fix.** In the local replay the before-run's first program opened
`'Champaign_County.geojson'` by filename and listed nothing, the same miss PR #85 saw locally.
Names are not scanned. A name in the code may be a file the run is about to write, and a staged
name is excluded from the run's artifacts and from the copy back to the workspace. Staging an
earlier file under that name would silently drop the run's own output.

### Stage S30.8 A filename the code names is an input, and a rewritten input is an output

*2026-10-09. Branch `claude/filename-staging`, off `23cfd02` (S30.7 merged).*

S30.7 left the filename half open, and for a stated reason. This sub-stage closes the reason
first, then the gap.

**The hazard, fixed first.** `CodeExecutor.execute` left every staged name out of
`_persist_artifacts` and out of the copy back to the workspace, so that an upload was not stored
again as an output. It also meant that a run writing under an input's name made a file that
existed nowhere afterwards. A program given `schools.geojson` in `input_files` that ended in
`gdf.to_file("schools.geojson")` succeeded, and its result was lost. A test now shows this on
`23cfd02`. Scanning filenames would have made it common, since a name in the code is as often
the file the run is about to write as the one it reads.

A staged name is now an input only while it holds the input. After the run, `_rewritten_inputs`
compares each staged file with its source in the store, using `filecmp` with `shallow=False`.
It does not use mtime: a Docker Desktop bind mount can report whole seconds, so a same-size
rewrite within one second would look untouched. filecmp compares sizes first, so most rewrites
cost one stat. A rewritten name is persisted as an artifact and copied back to the workspace,
and the next run reads it from there. A run that writes back identical bytes has made nothing
new and still counts as an input. The artifact manifest (`collect_inputs`) hashes a rewritten
input from its source, so `inputs.jsonl` records what the run read, not what it left behind.

**The scan.** `_conversation_files_named_in` (`agent_runtime/langchain_exec_tools.py`) runs after
the first `_build_staging` and adds a file when all of these hold:

- its record is in THIS conversation (`find_files(session=…, include_unowned=False)`, the scoped
  lookup of Stages 21 and 30) and its `owner_id` equals the caller's exactly. The unowned legacy
  pool is never staged by a bare name in code: find_files offers that pool for deliberate reuse,
  and a filename in a program is not a deliberate choice. Another conversation of the same user
  is excluded as well, and so is another user's file stamped with a borrowed conversation id;
- the code names its filename as a whole name. The match is bounded so that `my_data.csv`,
  `data.csv.bak` and `data.csvx` do not name `data.csv`, while `./data.csv` and `out/data.csv`
  do. Staging a file the path did not mean costs nothing;
- the name is not already taken. A listed or attached input keeps the name it was allocated, and
  a name the conversation's workspace holds is left to the workspace. Staged inputs are never
  copied back unchanged, so a file there is one an earlier run wrote, and the program means that
  file.

With several records of one name it takes the newest, the one `find_files` and `resolve_file_ref`
return. The file then goes through the same `_build_staging` (both names, caps) and
`_stage_inputs` checks. Its `input_files` entry says `staged_because: "named in the code"`. With
no conversation bound, nothing is scanned. Nothing is ever read as a host path: candidates come
from store records, and their paths come from the records.

**Why not scan the code's string literals and look each one up.** Names in the code are
open-ended and the conversation's files are few. Testing each conversation file's name against
the code needs one scoped store scan per run and no parsing, and it cannot match a file the
conversation does not have.

Tests (`test_filename_named_in_code.py`, 15). Five fail on `23cfd02`: the filename read, the
newest-of-two choice, the bounded match, the write under a listed input's name, and the manifest
hash. The other ten pass on both versions. Seven of them guard what the scan must not do: another
conversation's file, another user's file under the same conversation id, another user's file end
to end, the legacy pool, no conversation, a name the workspace holds, a name a listed input owns.
The others cover an input only read and an identical rewrite, neither of which is an output, and a
write under a name that only the scan staged.

`execute_code`'s description now says a conversation file named by filename is staged and that a
write under an input's name is kept. With extraction on, that took it to 3,035 characters, past
the claude peer's 3,000-character clip budget (`_DESC_BUDGET`), and
`test_the_longest_real_description_is_not_clipped` caught it. The wording was tightened to 2,955
and the budget raised to 3,500, as that constant's comment asks.

**Replay, measured 2026-10-11.** Local Chrome replay (`AGENT_MODE=local`, `AGENT_EXTRACTION=1`,
Lumen deepseek-v4-flash, the model of #93's baseline), one new tab per turn: before `23cfd02`,
after this branch. Each build got two turns of "what is the area of Champaign County, Illinois, and
how far is London from Paris?". Each of those conversations then got a follow-up naming the file
the way the answer's download list shows it: "Using Champaign_County.geojson from your last answer,
compute the county perimeter in km with code." (A first attempt on 2026-10-09 got
`429 insufficient_quota` from Lumen on every call and measured nothing.)

| build | turn | first `execute_code` opened | first run | peer model calls / input tokens |
|---|---|---|---|---|
| before `23cfd02` | Champaign / London–Paris (b2) | `"file_1012d19f9297"` | ok | 3 / 47.7K |
| before `23cfd02` | Champaign / London–Paris (b3) | `"file_60aac6f4ca8a"` | ok | 3 / 47.8K |
| this change | Champaign / London–Paris (a2) | `"file_1f0e9c66493f"` | ok | 3 / 47.9K |
| this change | Champaign / London–Paris (a3) | `"file_dd2ed3cf9f96"` | ok | 3 / 47.8K |
| before `23cfd02` | follow-up (b2) | `"Champaign_County.geojson"` | **failed** (traceback), then `list_conversation_files`, ok on attempt 2 by file_id | 4 / 68.6K |
| before `23cfd02` | follow-up (b3) | `"file_60aac6f4ca8a"`, after `list_conversation_files` and two `read_workspace_file` (one failed) | ok | 4 / 66.6K |
| this change | follow-up (a2) | `"Champaign_County.geojson"` | ok | 2 / 32.6K |
| this change | follow-up (a3) | `"Champaign_County.geojson"` | ok | 2 / 32.6K |

On the original query the first run succeeded 2/2 on both builds. With S30.7 merged, the model
opened the boundary by its file_id every time, so that query no longer reaches the filename path.
The follow-up does reach it. Before, one first run read the filename and failed, and the other turn
avoided the name by looking around first. They spent two and three extra tool calls, two extra
model calls each, and 34–36K extra input tokens. After, both first runs read the filename, succeeded, and took one call. The samples
are small (2 + 2 per build), and the follow-up wording is this sub-stage's own probe, not a
recorded live turn.

**What it does not fix.** The claude and opencode peers stage the conversation's files once, at
the start of a run, and do not scan. A writer that refuses an existing file (`open(name, "x")`)
now fails where it used to succeed, when its name matches a file a tool made in this
conversation; common writers (`to_file`, `to_csv`, `open(name, "w")`, rasterio) overwrite. A staged
input the run deletes is not deleted from the workspace.

---

## Stage 31 — Published to the host, not the network {#stage-31}

*2026-10-03. Branch `claude/bind-ports-to-loopback`.*

`docker-compose.yml` published embedding-server (5000), mcp-server (8000) and agent-api (3500)
with no host address. Docker binds such an entry on `0.0.0.0` and `[::]`, so each service was
exactly as reachable as the host. For mcp-server, that reach covers a REST transport that runs any
registered tool with no authentication (`POST /api/tool/<name>`, `_register_rest_endpoint` in
`MCP_server/server.py`). One of S19.5's findings is the same surface: it closed the in-process
path for `agent-api` only, and `mcp-server` still runs those tools, loads `.env` and mounts the
shared file volume. This stage does not change what that server runs. It changes who can reach it:
the host, and the containers on the compose network.

### Stage S31.1 What used the published ports, measured

Nothing in the stack itself. agent-api reaches the other two by service name:
`MCP_SERVER_URL=http://mcp-server:8000/mcp/` and `FLASK_EMBEDDING_URL=http://embedding-server:5000`,
both set in compose's `environment`, which `.env` cannot override. Inside agent-api those names
resolve to the containers' own addresses on `iguide-network`, so its traffic never passes through
the host's port mapping. A health check always runs inside its own container. Here is the stack's
own traffic in mcp-server's access log from 2026-09-22 16:55 to 2026-10-03 17:00 UTC. The last row
counts every source.

| source | requests |
|---|---|
| agent-api, from its compose-network address, all to `/mcp/` | 231 |
| inside the container, all `GET /api/health` | 31,576 |
| the host side (the bridge gateway, which is where a host process arrives through a published port) | 0 |
| `POST /api/tool/*`, from anyone | 0 |

The gateway row is not hypothetical. The host's reverse proxy forwards to `127.0.0.1:3500` only,
and agent-api's own log over the same window shows its traffic arriving from that gateway address:

- 1,024 of the 1,025 `/agent/` requests (the other one came from inside the container);
- 9,623 `GET /health` polls from Node clients. The proxy's own log records them arriving from
  two other hosts, so they are proxied, not local.

embedding-server's gunicorn keeps no access log, so its callers cannot be counted. Every caller in
the repo takes its address from `FLASK_EMBEDDING_URL`, which compose sets to the service name for
agent-api. The callers that have a default (`agent_kb.py`, the OpenSearch emitter, and the two
scripts in `embedding-server/`) default to `127.0.0.1:5000`.

### Stage S31.2 The change

The three are published on loopback: `"127.0.0.1:5000:5000"`, `"127.0.0.1:8000:8000"`,
`"127.0.0.1:3500:5002"`. The host keeps the reverse proxy, which carried all of the traffic
above, and curl or an SSH tunnel on `127.0.0.1`, for example for the Swagger UI
(`ssh -L 8000:127.0.0.1:8000 <host>`, then `http://localhost:8000/api/docs`). Nothing else
reaches them. A process on the host that dialled the host's public address instead of loopback
would lose access. None is known to: the proxy dials loopback, and the only other host-side
requests were seven `curl` health checks, four of them within 25 s of a container start. Which
address those dialled is not recorded.

Loopback was chosen over dropping the publication. On Linux, an unpublished port is reachable from
the host only at the container's address, which can change whenever the container is recreated.
On Docker Desktop it is not reachable at all. Loopback keeps the tunnel and local development's
`localhost` URLs at a stable address. The maintainer
chose it after confirming that nothing outside the host uses 8000. The same question about 5000,
whose callers cannot be counted, got the same answer.

The MCP transport's own check does not do this job. FastMCP answers 421 to a request whose `Host`
header is not on `MCP_ALLOWED_HOSTS`. That defends a browser against DNS rebinding. A client that
is not a browser sends whatever `Host` it likes. The REST transport has no such check at all.

metadata-extraction-server (5001, `--profile ingestion` only) stays on every interface. Its
callers are the platform's form, which posts submissions to `/ingest`, and MinIO, whose legacy
bucket events go to `/webhook`. Both post from wherever they run. It needs its own decision, and
the guard names it as the one exception, with that reason.

Also scrubbed: three places named the deployment's address.

- The compose comment's example origin.
- The same example in the `/agent/chat/stream` docstring, which the API docs publish. On port 3500
  it would no longer be reachable from outside, so both now use the public origin in front of the
  API.
- The `describe_map` tool description, which is what `/api/tools` and the LLM read. Its curl
  example also posted to `/tool/describe_map`, a path that does not exist, because the REST app is
  mounted under `/api`. It now posts to `localhost`.

The address stays in the git history.

### Stage S31.3 The guard, and how it was verified

`rag_pipeline/tests/test_compose_ports_loopback.py` reads the compose file. It fails when:

- a published port is not on a loopback address;
- a service uses the host network;
- agent-api's `MCP_SERVER_URL` or `FLASK_EMBEDDING_URL` names anything but its service on a shared
  network;
- a URL in a health check names anything but the container's own loopback.

Its reader returns the same host address as `docker compose config` (Compose 5.5.1) for all 19
forms it is tested with. Run against `prototype`'s compose file, it fails and names exactly the
three entries this stage changes. Suite: 2048 passed and 4 skipped on `447b961`; 2072 passed and
4 skipped with this stage, the 24 new tests.

A throwaway compose project on the Mac ran the image built through the deployed lock (`mcp`
1.30.0) with this branch's code mounted, the ports published on loopback:

- **Health:** both services went healthy.
- **MCP:** the agent's own `_make_remote_mcp_tools` bound 14 tools over
  `http://mcp-server:8000/mcp/` (16 registered, two unbound by default, Stage 28).
- **Embedding:** `semantic._fetch_embedding_from_service` got a 384-dimension vector from
  `http://embedding-server:5000`.
- **Binding:** the host's listeners for the loopback ports were on `127.0.0.1` only, against `*`
  for a control published without an address.

A probe of the Mac's own LAN address could not tell the two apart, because the macOS firewall
refused both, so it counts for nothing. The listener table is the evidence.

A port mapping belongs to the container, so this takes effect only when the three are recreated
from this file. That needs no rebuild (`--no-build`), and recreating agent-api cuts off turns in
flight (Stage 13). The `describe_map` text lives in the mcp-server image, so it changes on that
image's next rebuild.

---

## Stage 32 — The fallback reads past ASCII and stops at a sentence end {#stage-32}

*2026-10-03 to 2026-10-05. Branch `claude/place-fallback-recall`.*

`extract_locations_from_query` (`rag_pipeline/search/spatial.py`) asks spaCy for GPE, LOC and FAC
entities first. When it finds none, or the model is missing (the Mac, CI), the capitalization
fallback `_capitalized_candidates` builds the candidates that `resolve_query_bbox` sends, in
order, to Google's paid Geocoding API. In production the fallback is no corner case. The deployed
model finds no place entity in 30 of GeoAnalystBench's 44 distinct task titles, 28 of its 50
instructions and 7 of the 10 geopathfinder prompts. Two recall defects in the fallback were
measured on 2026-10-03 by importing the deployed module inside `agent-api`. Both came from one
regex, `\b([A-Z][A-Za-z.'-]*(?:\s+[A-Z][A-Za-z.'-]*){0,2})\b`.

### Stage S32.1 A word had to be ASCII

Python's `\b` is Unicode-aware, so "ô" counts as a word character. In "Rondônia" the class stops
at the "ô", the closing `\b` then fails between "d" and "ô", and no candidate can start at the "R"
at all. "São Paulo" became "Paulo". This mattered in production because NER misses exactly such
names. en_core_web_sm 3.8.0 tags "Rondônia" as ORG in all three GeoAnalystBench texts that name it
(task 9's title, and instructions 9 and 10). So production fell back, and the fallback offered
"Find" for "Find the deforestation rate for Rondônia", never the state.

Sixteen constructed sentences, one per non-ASCII place, show the same pattern. NER misses 8 of
the 16: Rondônia, Curaçao, Île-de-France, Malmö and Martha’s Vineyard as ORG, Bogotá and Kraków as
PERSON, and Xi’an as nothing. (A 17th repeats Rondônia in decomposed form, and NER tags it GPE.)
The old fallback offered the right place for none of the eight. For two it offered fragments:
"France region" and "France" for Île-de-France, and "Vineyard" and "Martha". Real queries carry
such names. The agent-api container started on 2026-10-02 at 14:33 UTC had logged 8 distinct
candidates when its log was read on 2026-10-03, and one of them is "México". NER returned it and
it resolved, but the fallback could not have produced it.

The change:

1. A word starts with an uppercase letter of any cased script in the Basic Multilingual Plane.
   Python's `re` has no `\p{Lu}`, so the letters are spelled out as one class: the plane's 1,200
   uppercase and titlecase characters. 1,158 are letters, among them Latin, Greek, Cyrillic,
   Armenian, Georgian, Coptic, Cherokee and Glagolitic, and 42 are Roman numerals and circled
   letters. Cased scripts beyond the plane, such as Deseret, are left out. Building the class takes
   about 5 ms at import in agent-api, and compiling the pattern about 3 ms more.
2. The rest of a word is letters of any script, ".", "-", "'", the typographic apostrophe U+2019
   ("Xi’an", "Martha’s Vineyard") and U+2018, which stands in for the okina ("Hawai‘i"). The
   letter class is `[^\W\d_]`, which also admits a few numeric signs such as "²" and "½".
   "Chicago’s" is now one word, as "Chicago's" always was.
3. The query is NFC-normalized first. A combining mark is not a word character, so decomposed
   text ("o" followed by U+0302) would cut the word to "Rondo". A mark with no precomposed letter
   (an "M" with a macron, say) still cuts it.

The CSV this was measured on spells the state "Rond么nia". Its UTF-8 bytes were once decoded as
GBK, and the copy kept the result. NER tags that spelling ORG as well. The mojibake is reversible
in 4 of the 100 GeoAnalystBench texts. The counts below are the same on the raw and the repaired
text, and the candidates quoted are from the repaired one.

### Stage S32.2 A run crossed a sentence end

Words keep their "." for "U.S." and "St. Louis", and any whitespace could separate two words of a
run, so a run went on past the end of a sentence. On the fallback path, 14 candidates in 13 of
the 50 instructions crossed a period or kept one. Five carry a place: "Catalina Island. Update",
"Tasmania.", "USA. You", "Georgia." and "Wyoming. You'll". Nine carry a technical term: "Arcpy.
First" (4), "Python." (3), "L-function. First" and "GeoDataFrame. You". A bare "Tasmania." is the
run "Tasmania. The" after `_NOT_PLACES` removed "The". The same happened to "Python. The", and
"Python." with its period no longer matched `_NOT_PLACES`'s "python". So the fallback offered, in
three instructions, a term the vocabulary exists to stop.

NER returns all five of those places as GPE or LOC, so in production none of them reached the
fallback. The defect shows where NER misses. For "flood depth Illinois. Then county summary" the
model returns "flood depth Illinois" as a PERSON, and the fallback offered "Illinois. Then
county" and "Illinois. Then", never "Illinois". Google resolves that joined string to Illinois
anyway, as a partial match (S32.5). For the other joined strings its answer was not measured.

The change: a period, or a period and a closing quote, ends the run unless it closes an initial
("N. Dakota"), an initialism ("U.S.", "D.C.") or an abbreviation that opens a place name. Those
are St, Ste, Mt, Ft and Pt, in capitals too ("ST. LOUIS"). "Mts" was left out, because it ends
names ("Rocky Mts.") more often than it opens them. Each rule is a fixed-width lookbehind on the
gap between two words. The rest of the pattern, and every rule applied after it, is unchanged.

*Revised during the work.* The first version looked only at the character before the gap. An
independent audit of this entry found what that missed. S32.1 had made U+2018 and U+2019 word
characters, so "Ohio.’ Then" became one run where the old code had split it, the very defect this
stage fixes, brought back by the other half of the change. A period followed by a closing quote
now ends the run as well. That also splits the ASCII "Ohio.' Then", which both versions had
joined.

### Stage S32.3 Measured on the deployed stack

Both versions of `spatial.py` ran in memory inside agent-api, from a script piped to `docker exec
-i agent-api python -`. The container was created 2026-10-02 14:33 UTC from image
`deeb331964f6` and runs Python 3.11.16, spaCy 3.8.16 and en_core_web_sm 3.8.0. The script wrote
nothing to it. agent-api was recreated on 2026-10-04 at 05:01 UTC from image `21d65b66a1c9`,
with the same versions and the same `spatial.py`, and every number below was measured again
there, on the final code. "Before" is `prototype` at `5570d63`, whose extractor is Stage 16's.
The running container predates Stage 16.

| corpus | texts | fallback alone: changed | production path: changed |
|---|---|---|---|
| GeoAnalystBench task titles | 44 distinct | 1 | 1 |
| GeoAnalystBench instructions | 50 | 15 | 7 |
| geopathfinder prompts | 10 | 0 | 0 |
| constructed probes | 40 | 25 | 11 |

The fallback alone is what the Mac and CI run. Its output is identical under the Mac's Python
3.13.5 and agent-api's 3.11.16 for every text measured here: 154, counting duplicate title rows
and the 4 repaired copies. On the production path, 8 corpus texts change.
The three that name Rondônia now offer it: first in the title, second in instruction 9 and third
in instruction 10. The other five split "Arcpy. First" (4) or "L-function. First" (1), and the
three-candidate cut then keeps a different set of non-place words. In instruction 25 those are
"Finally", "COVID-" and "Second". No candidate crosses a period any more. 14 did on the fallback
path, 5 of them on the production path. On 200,000 random ASCII strings, every output that
differs between the versions comes from a text with a period, or a period and an apostrophe,
before whitespace. Over the texts measured here the fallback costs 16.1 µs a text in agent-api,
against 12.2 µs before.

`test_spatial_locations.py` has 27 new cases. Against the old code, 17 fail on the Mac and the
same 17 fail in agent-api. The other 10 pass on both, and they guard what must keep working: St.
Louis, ST. LOUIS, U.S. Virgin Islands, Washington D.C. Metro, N. Dakota, Ft. Collins, Mt. Rainier,
Sault Ste. Marie, Champaign Illinois, and "Ohio.’ Then", the audit's regression. The whole file,
52 tests, passes in agent-api with the model loaded. pytest needs files on disk, so a small runner
exec'd the unchanged test file in memory there. On the Mac that runner reproduced pytest's result
exactly: 35 passed and 17 failed before, 52 passed after. `rag_pipeline/tests` on the Mac: 2164
passed, 4 skipped. The suite and the probes sent no request to Google.

### Stage S32.4 What this stage did not change

- **First-word candidates, settled before this stage.** On 2026-10-03 Google returned HTTP 200
  `ZERO_RESULTS` for 13 bare words: ten sentence openers (Your, First, Use, Analyze, Finally,
  Identify, Visualize, Calculate, Save, Then) and three place homonyms (Split, Lead, Mobile). So
  the first-word candidates that S16.1 left unmeasured were judged harmless, and they stay. A rule
  dropping a sentence's first word would lose places NER misses where they open a keyword query:
  6 of the 40 measured (Tasmania, Champaign, Nepal, Amazon, Sahel, Madison). `ZERO_RESULTS`
  requests are still billable.

  One side effect follows from the existing rules. In "flood depth Illinois. Then county
  summary", "Then" is now a run of its own. The feature-word rule extends it to "Then county",
  and the longest candidate goes first: `['Then county', 'Illinois', 'Then']`. The old code did
  the same for any sentence after a lowercase word ("…for the state. Then county summary" gave
  `['Then county', 'Then', 'Map']`). Google returns `ZERO_RESULTS` for "Then county" (S32.5), so
  "Illinois" is reached next, one billable request later.
- **The three-candidate cut, longest first.** On the fallback path, "USA" in instruction 37 now
  falls outside it, where the joined "USA. You" used to lead. "HKG" (instruction 25) and "Berlin"
  (42) fall outside it in both versions. In production NER returns USA and Berlin as GPEs and HKG
  as an ORG, so production offers HKG in neither version. In instructions 9 and 10 "Brazilian" (9
  letters) still sorts ahead of "Rondônia" (8), and in instruction 10 so does "Visualize", one of
  the 13 `ZERO_RESULTS` words. Google resolves "Brazilian" to Brazil (S32.5), so Rondônia is not
  reached there in either version.
- **An initial, an initialism or a listed abbreviation at a sentence end still joins the next
  word.** "Washington D.C. Then map it" gives "Washington D.C. Then", as before, and so do "Plan
  B. Then" and "Main St. Then". The spelling cannot tell the "U.S." of "U.S. Virgin Islands" from
  a "U.S." that ends a sentence.
- **A line break still joins a run**, because the gap is still any whitespace. No corpus text has
  capitalized words on both sides of one.
- **A lowercase particle still splits a name.** "Côte d'Ivoire" gives "Ivoire" and now "Côte".
- **NER-path quirks seen while measuring,** where the fallback is never consulted: "trails near
  Ft. Collins" gives "Ft" (GPE), "shipping at Sault Ste. Marie" gives "Sault Ste" (FAC), and
  "flood risk in ST. LOUIS" gives "ST" and "LOUIS".

### Stage S32.5 What Google returns, measured afterwards

On 2026-10-05 at 03:56 UTC, with approval for four paid requests, a script inside agent-api
geocoded four of the candidates above with the container's own key, one request each and no
retry.

| candidate | status | first result | partial match |
|---|---|---|---|
| "Rondônia" | OK | Rondônia, Brazil (`administrative_area_level_1`) | no |
| "Brazilian" | OK | Brazil (`country`) | yes |
| "Then county" | `ZERO_RESULTS` | none | |
| "Illinois. Then county" | OK | Illinois, USA (`administrative_area_level_1`) | yes |

Two conclusions change.

- **Rondônia is reached only in the title.** For "Find the deforestation rate for Rondônia" the
  state is now the first candidate, and it resolves to the state's own box. The old code's only
  candidate there was "Find", whose answer was not measured. In instructions 9 and 10,
  `resolve_query_bbox` stops at "Brazilian", which Google reads as Brazil. That box is about 43
  times Rondônia's by area, and it is the scope in both versions, so the change does not alter what
  those two instructions search.
- **Google rescued the joined string.** "Illinois. Then county" resolves to Illinois as a partial
  match. So for "flood depth Illinois. Then county summary" the old code already found the right
  box, with one request. The new code reaches the same box with two, because "Then county" fails
  first. Failures are cached (up to 512 entries), so the extra request is paid once per process.

So the sentence-end rule is justified by its candidates, not by a box it gained here. It stops
"Python." at `_NOT_PLACES`, and it no longer leans on Google's partial matching to find the
place. Google's answers for the other joined strings ("USA. You", "Wyoming. You'll", "Catalina
Island. Update", "Arcpy. First") were not measured. `get_bounding_box` takes the first result
whatever its `partial_match`, which is how "Brazilian" becomes Brazil. Whether a partial match
should rank below a later exact one is not decided here.

Nothing was deployed. agent-api still runs the extractor from before Stage 16.

---

## Stage 33 — The picker offers only models that can call tools {#stage-33}

*2026-10-04. Branch `claude/hide-non-tool-models`.*

The agent binds function tools on every step. `/agent/models` fetched AnvilGPT's roster live and
offered all of it, but Purdue configures tool calling per model. Measured 2026-10-04, with one
tool and `tool_choice` left to the server, as the agent sends it: qwen3:4b and qwen2.5:7b answer
HTTP 400 in 0.2 s, "\"auto\" tool choice requires --enable-auto-tool-choice and
--tool-call-parser to be set". No request parameter gets past that. `"required"` and a named
function are refused for the same missing flag, and Open WebUI's `params.function_calling`
changes nothing. Only `"none"` answers, with the call written into the text as `<tool_call>`. So
choosing qwen3:4b failed the first step of every turn.

A second defect made it worse. The choice is saved in localStorage, and a `<select>` whose value
matches no option shows its first enabled one, "Agent default", while every turn still sends the
saved id. A model that left the list, as qwen3.6:27b did on 2026-10-01, kept failing behind a
picker that looked right.

### Stage S33.1 What hides a model

Every model on the roster was asked for one call, at the same time:

| outcome | models | time |
| --- | --- | --- |
| structured tool call | gpt-oss:120b, llama4:latest, qwen3-coder:30b, qwen3.8:27b | 0.3–1.1 s |
| refusal naming tool calling | qwen2.5:7b, qwen3:4b | 0.2 s |
| HTTP 400, `litellm.APIConnectionError: OllamaException - Cannot connect to host` | codegemma, deepseek-r1:70b, llama3.2, llama3.3:70b, mistral, qwen3-vl:32b, qwen3:32b | 14–73 s |
| timeout at 75 s | devstral-small-2, gemma4:26b-a4b, gemma | — |

Purdue's Ollama backend was down, and LiteLLM reports that as a 400 too. Hiding on the status
alone would have taken ten models out of the picker for the length of an outage. So only an
answer about tool calling is a verdict: a structured call (offered), a refusal that names tool
calling (hidden), or a plain-text answer twice in a row (hidden). A timeout, a 5xx, a 429, an
auth error, or a 400 that does not mention tools is no verdict, and the model stays listed. The
Anthropic list already draws this line for availability, which flaps by the minute.

### Stage S33.2 How the question is asked

`agent_runtime/anvil_tool_probe.py` sends one request per model, with no `max_tokens` (a reasoning
model must not be cut off before its call) and a 45 s timeout. A verdict is kept for six hours.
A failed probe is retried after ten minutes, and the last verdict stands meanwhile. Three
measurements on the live roster, and one concern about shutdown, shaped the rest:

- With eight probes at a time, the hung Ollama probes held every slot and the 0.2 s refusals
  queued behind them, so the first catalogue hid nothing. The bound is now 32, which covers the
  whole roster.
- Asked all at once, a refusal took 2.7 s rather than 0.2 s, past a 2.5 s wait. `/agent/models`
  now waits up to 5 s for models it has never asked. The first catalogue after a restart took
  5.5 s and hid both, and the next took 0.5 s.
- A re-probe does not wait. Otherwise an outage would make one page load in every ten minutes
  sit out the full wait.
- Probes run on daemon threads, not an executor, whose threads are joined at exit: one in flight
  against a dead backend would hold a container stop for up to its timeout.

### Stage S33.3 What the UI does with it

The AnvilGPT group label says how many were hidden ("— 2 hidden: no tool calls"), and
`/agent/models` lists them under `hidden` with the reason. A saved model that the catalogue no
longer offers resets to the agent default, and a notice gives the reason. When there is no
catalogue, the list could not be fetched, or the provider is not configured, the app cannot tell
whether the model is still offered, so the choice stays. A demo resets the choice without a
notice, because it pins its model server-side and hides the picker.

Checked in Chrome against a local API (`AGENT_MODE=local`). The picker held 14 AnvilGPT models,
without qwen3:4b or qwen2.5:7b. A tab with qwen3:4b saved reset on load with "qwen3:4b is no
longer offered: AnvilGPT refuses tool calls for it (its server runs without a tool-call parser).
Turns now use the agent default (gpt-5.6-luna).", and its next turn answered on the default.

### Stage S33.4 What this stage does not do

- An API request that names a hidden model still reaches AnvilGPT and fails on its first step,
  with the server's 400. Only the picker and the saved choice changed.
- A model that can make one structured call is offered, whether or not it can carry a turn with
  forty tools bound.
- qwen3:32b and qwen3-vl:32b were unreachable in this sweep. On 2026-10-02 both answered
  without a structured call, so the probe will hide them once their backend answers, if they
  still do. Both were taken out of `_ANVIL_FALLBACK_MODELS`, which offers only models measured
  calling tools.
- Verdicts live in the process, so each restart asks again.

---

## Stage 34 — Public data through a gate, not a network {#stage-34}

*2026-10-04. Branch `claude/public-data-fetch`.*

The code peer's sandbox runs `--network none`, so code on its own cannot reach public data. This
was measured on 2026-10-04 in local mode, over 35 runs, with the code peer's own prompt, model
(gpt-5.6-luna) and sandbox, and only `execute_code` bound:

- **Data it was given:** code alone matched the dedicated tools, at two to four times the time.
  DBSCAN at 300 m gave the same three clusters (605, 410 and 306 points). Gi* found the planted
  block. A 1 km grid found the densest cell.
- **Public data:** it had no way in. It asked for an upload in 12 of 12 runs, for a county
  boundary, a buffered city and a DEM. Asked how many census tracts Champaign County has, it
  answered "approximately 100" from memory in 5 of 6 runs, where TIGERweb says 48. The prompt's
  ask-for-the-file rule covers loaders, not facts.

### Stage S34.1 Why not give the sandbox a network

Giving the sandbox network is one argument in `build_argv`, and with it the code fetched a
correct county boundary from TIGER. It was not done, for two reasons. A container with network
reaches whatever its host can: the services beside it and the cloud provider's internal
endpoints, not just the public internet. And the code that would run there is written by a
model that reads web pages, documents and uploads, any of which can carry instructions. So data
comes in through the agent instead, one request at a time.

### Stage S34.2 The gate

`fetch_public_data(url, filename=None)` (`agent_runtime/public_data_tools.py`) saves one
download as a conversation file. `execute_code` then reads it through `input_files`, and the
other tools read it by its id. A request is refused unless:

- It is HTTPS GET to a host on the allowlist. The defaults are Census TIGERweb, Census files and
  the Census data API; USGS 3DEP, The National Map, earthquakes and water; Overpass; and Chicago
  open data. `AGENT_PUBLIC_FETCH_HOSTS` replaces the list.
- The URL carries no credentials, no other port and no IP literal.
- Every address the host resolves to is public (`ipaddress.is_global`).
- Each redirect passes the same checks, with at most five.
- The body stays within 50 MB, read in a stream, and the turn within 10 fetches.

The session takes no proxy settings, `.netrc` or cookies from the environment. TIGERweb answers
a bad query with HTTP 200 and an error object, so that is reported, not saved as data. The
result gives the data's shape (keys, feature count, geometry types, property names) and never
its contents. It also carries `file_id`, `filename` and `download_url`, so the file appears in
the Downloads panel.

It is off unless `AGENT_PUBLIC_FETCH=1`, and is bound to both the analyze and code peers. The
registry gained `requires_flag`, so the decider is told the capability exists only while it is
on. `test_supervisor_knows_its_peers.py` checks that too.

The connection is not pinned to the address that was checked, so a DNS answer could change
between the check and the connect. Only a host on the list could exploit that, and the defaults
are government and open-data services.

### Stage S34.3 What it did

Same harness, code only plus this tool:

| question | code only | code + `fetch_public_data` | truth |
| --- | --- | --- | --- |
| census tracts in Champaign County | "approximately 100" (5 of 6) | 48 | 48 |
| county area | asked for a file | 2,586.01 km² (2 of 2) | 2,586.0 km² |
| 2 km buffer of Champaign city | asked for a file | 165.04 km² (2 of 2) | 165.0 km² |
| Urbana elevation, min / max / mean | asked for a file | 205 / 259 / 223 m over a bounding box | 208 / 237 / 222 m inside the city (`dem_for_region`) |
| M4.5+ earthquakes, past week | not asked | 135, largest M5.9 | 135, M5.9 |

The first description gave URL shapes only. With it, the county run fetched the state outline,
and the buffer run spent 11 fetches guessing TIGERweb layers. Naming the three common layers,
and how to list a service's layers, fixed both.

Without the tool, the full agent answered the earthquake question through `web_search` and
`web_fetch`. It got the count right and the largest event wrong (M5.5): `web_fetch` returns
passages, not data.

The same question was then asked in the app, in Chrome against a local API: "How many
earthquakes of magnitude 4.5 or greater has USGS recorded in the past 7 days? Show them on the
map." The analyze peer fetched the USGS weekly feed (95 KB) and called `add_map_layer` on that
file. 135 points reached the map, both files showed in the Downloads panel, and the turn took
about 50 s. While bound, the tool's schema costs 475 tokens per model call.

### Stage S34.4 What this stage does not do

- The GSE embedding still needs the rs-embed service and its Earth Engine credentials. No public
  endpoint replaces that.
- A DEM covers the requested box. Clipping to a city needs its boundary, fetched as well.
- It makes one GET per call. An API that needs POST, or that pages, spends one fetch per page
  against the per-turn cap.
- It is off by default. Turning it on is a deployment decision.

### Stage S34.5 A refusal carries what the service said (2026-10-12)

`fetch` used to report a non-200 answer as its status alone: *"planetarycomputer.microsoft.com
answered HTTP 404"*. The body that came with it usually names the fix. In the T08L re-run of
2026-10-11 (Stage 49's tool bridge, which goes through this same `fetch`), the code asked the
Planetary Computer for `assets=B04,B08`. The service answers that with HTTP 404 and
`{"detail": "B04,B08 is not valid. Should be one of ['AOT', 'B01', ..., 'B08', ...]"}`: it wants
the parameter repeated. The code saw only the status, made 28 bridge calls trying other
URLs, and the turn ended in "cannot provide" after 42 minutes.

`_error_excerpt` now reads at most 8 KB of a refusing body and adds the message to the refusal:
*"... answered HTTP 404; the service said: "B04,B08 is not valid. Should be one of [...]""*.
JSON bodies give their message key (`detail`, `message`, `error.message`, `errors`, `remark`,
FastAPI's `detail[].msg`). HTML loses its head and tags. A long preamble before the first
"error" is skipped, because Overpass leads every error page with its licence line. Whitespace
and control characters collapse. The excerpt is at most 200 characters. The tool bridge cuts a
whole error at 300, and the host and status come first.

The excerpt is untrusted text, like everything else this tool brings in. It comes only from a
host on the allowlist, it is short, and it is quoted as the service's words. Had the request
succeeded, the code would have read the whole body from the same host.

Measured against the live services on 2026-10-12: the Planetary Computer's 404 comes through in
full (236 characters with the prefix). Overpass's 400 for an unknown type reads *"Error : line
1: parse error: Unknown type "wayy" ..."* (255). Nine new test cases in `test_public_data_tools.py`
use the Planetary Computer's recorded body and an Overpass error page. Eight fail on
`10029c5`. The ninth checks that an empty body still reports the bare status, as before.

Not measured: whether T08L is now answered correctly. That needs a Lumen re-run on the bridge
(PR #104) once this is under it.

---

## Stage 35 — Lumen, in dev mode only {#stage-35}

*2026-10-06. Branch `claude/lumen-provider`.*

NCSA's Lumen (`https://lumen.ncsa.illinois.edu/v1`) speaks the OpenAI API with a Bearer key, so
it fits the client the agent already builds for OpenAI and AnvilGPT. It is a fourth provider,
`provider="lumen"` with `LUMEN_API_KEY`.

### Stage S35.1 What was measured first

The account's key lists five models: four text models and one speech model
(`granite-speech-4.1-2b-plus`, audio in), which the picker leaves out. Each text model got three
tests: a plain reply, one structured tool call with `tool_choice` left to the server as the
agent sends it, and a round trip carrying the tool's result.

| model | reply | tool call | round trip |
| --- | --- | --- | --- |
| deepseek-v4-flash | 0.7 s | 1.2 s | 1.3 s |
| gemma-4-31b-it | 0.6 s | 1.3 s | 1.7 s |
| ornith-1.0-35b | 1.5 s | 0.9 s | 1.2 s |
| nemotron-3-super-120b-a12b | 1.0 s | 1.4 s | 3.0 s |

One call is a low bar, so each model then drove the code peer with its full toolset on three
questions with known answers: the census tracts in Champaign County, Urbana's elevation, and a
DBSCAN on an uploaded point set. All twelve turns were right (48 tracts; 208.13 / 237.04 /
221.55 m; clusters of 605, 410 and 306), at 20 to 34 s a turn. All four report
`supports_reasoning`. Nemotron returns its reasoning as `reasoning`, the others as
`reasoning_content`, and `_REASONING_KEYS` already keeps both.

The first key answered `401 Invalid or inactive API key`. A Lumen key is shown once in a dialog
and only becomes active when it is named and saved there. `.env.example` says so.

### Stage S35.2 Why dev and local mode only

Every call spends the Lumen coins of whoever created the key. On a token-mode deployment the
picker serves every platform user who signs in, so Lumen is not offered there. `lumen_offered()`
is the gate, and the picker omits the provider outside dev and local mode rather than listing it
disabled, since nothing a token-mode user could do would enable it. Hiding it is not the whole
gate: `build_llm` also refuses `provider="lumen"` outside those modes, so a request built by hand
cannot spend the coins either. The deployment at agent.i-guide.io runs token mode, so it carries
the key and does not offer Lumen.

### Stage S35.3 Context windows from the provider

`_MODEL_WINDOWS` was filled by sending oversized requests and reading each provider's rejection,
because none of them published a window. Lumen does, as `max_model_len` on `/v1/models`, and
those values are now in the table. One of them mattered. gemma-4-31b-it's window is 46,790
tokens, below the 65,536 floor an unlisted model gets, so without its row every long turn on it
would have overrun.

### Stage S35.4 The deployment's default

The operator can also make Lumen the default, the model every request uses when it names none,
with `AGENT_LLM_PROVIDER=lumen` and `LUMEN_MODEL`. `_lumen_settings()` sits beside
`_anvilgpt_settings()`. That choice holds in any mode, because the operator makes it for the
whole deployment, while `lumen_offered()` decides who may pick a Lumen model per request. On a
token-mode deployment the picker therefore shows "Agent default (deepseek-v4-flash)" but no
Lumen group, and a hand-built request for another Lumen model is still refused. On 2026-10-06
the maintainer set the deployment's default to `deepseek-v4-flash`, which had answered all three
measured questions correctly at 22 to 33 s a turn.

## Stage 36 — The gate stops flagging correct runs, and its unknowns stop re-running them {#stage-36}

*2026-10-08. Branch `claude/gate-non-numeric-outputs`, from `prototype` at `aca61d7`.*

The first live turn after the extraction bundle and its Postgres record were switched on
(`AGENT_EXTRACTION=1`, Lumen deepseek-v4-flash, *"find a method in the library to buffer points
by distance and run it on Champaign County"*) was right: 4 points, 10 km buffers in EPSG:26916,
area / (πr²) = 0.9984. The user still saw ⚠️ *"COULD NOT VERIFY"*, and the turn ran its whole
analysis twice. `docs/DEPLOYMENT.md` §6 says why that matters: a gate that flags correct runs
trains its reader to ignore it. Trace: chat_traces `sess-b7648db5-…:538d1c9ca68b`.

### Stage S36.1 What the gate said

Run 1 came back `cannot_determine` for two reasons. Its work was inside a function, so the
`coverage` check found no frame at module scope. And it declared
`{"num_points_buffered": {"value": 4, "unit": "points"}}`, and `points` was not in
`_UNIT_ALIASES`, although `features`, `items` and `records` were.

Run 2 declared
`{"buffer_radius_km": {"value": 10.0, "unit": "km"}, "num_points_buffered": {"value": 4, "unit": "count"}, "output_crs": {"value": "EPSG:26916", "unit": "crs"}}`.
The counts were 15 pass, 0 fail and 2 cannot_determine. Both unknowns were about `output_crs`:
`finite_value` said "not a numeric scalar" and `declared_units` said "unrecognised unit 'crs'".
The run had reported the CRS it worked in, which is the most useful thing it could have said
beside a buffer, and the gate counted that against it twice.

### Stage S36.2 A label is not a measurement

`check_declared_units` now asks first whether the declared value is a number
(`_declared_number`). A value that is not one gets no unit, range or finiteness check, because
none of them has anything to be about. Strings, bools, None, lists and dicts all count as not
numbers. It is recorded as `declared_value`, status pass, `measurement: false`, with its type
and value in the message, so the report still shows it. This covers a bare value as well as one
with a unit.

Two edges are deliberate. A numeric string such as `"10.0"` is still a measurement and gets
every check, which is what the old `float(value)` path did. A number with a unit nobody
recognises (`{"value": 10.0, "unit": "crs"}`, or `furlongs`) stays `cannot_determine`, because
that is a measurement nobody can read. A degree buffer declared beside a CRS label still fails.

### Stage S36.3 The nouns a geospatial run counts

`_UNIT_ALIASES` maps point(s), polygon(s), zone(s), tract(s), county/counties, cell(s),
pixel(s), region(s), site(s) and building(s) to `count`, so they also get the whole-number and
population checks. It is still an explicit list. A plural-stripping rule would be shorter, but
it would also read `metres` as a count of metres.

### Stage S36.4 An unknown is a caveat, not a reason to run again

The gate's findings become `"computed value from `<target>`"` issues in
`_reconcile_audit_with_artifacts`. The synthesize node's re-grounding pass
(stage S7.4, "The audit becomes a gate") treated every one of them as an unsupported claim and sent the turn back to
analyze. That peer then repeated kb_method_search, admin_boundary, get_method_contract,
execute_code and add_map_layer from scratch, at about 50 s and five extra LLM calls, and
emitted both map layers again. It ran under `_REGROUND_DIRECTIVE`, which told it its claims
"were NOT present in any tool result". That was false: the gate had read the value from the
record.

There were two ways to fix this: stop re-grounding on a gate `cannot_determine`, or keep the
re-run and give the peer the finding so it fixes only that. This stage takes the first. The
gate is deterministic, so the same code gives the same verdict. A re-run only helps if the
model happens to declare things differently, and here it did declare them differently and
still came back unknown. Re-running cannot turn "unconfirmed" into "confirmed". It only spends
the step budget and puts the map layers on the map a second time. The re-grounding pass exists
for answers taken from memory (the gazetteer turn in that stage), and a gate unknown is never that.

The fix is in `_unsupported_claims`, the one place that decides what a re-run should
establish. Gate issues are now tagged `source: invariant_gate` with their status. A gate
`cannot_determine` is left out of that list, so if it is the only issue nothing re-runs. The
caveat still appears, with the finding that caused it. A gate `fail` still re-runs, because a
buffer in degrees is a wrong number the peer can fix. Its gap now includes the gate's own
message ("ran on a GEOGRAPHIC CRS … Reproject"), which `"computed value from `bad`"` alone
never told the peer. An auditor issue alongside a gate unknown still re-runs, and only the
auditor's claim is passed on. The directive now also says "or failed a deterministic invariant
check", so it is no longer false for a gate failure.

### Stage S36.5 What this stage does not fix

The run 1 `coverage` unknown is still there. A geospatial run that does its work inside
`def main()` leaves nothing at module scope for the gate to inspect, so it cannot pass. After
this stage it shows a caveat but no longer triggers a re-run. Fixing it means inspecting
function frames, or a stronger instruction to bind results at module scope, and both are
separate decisions.

Tests: `test_invariant_gate.py` reproduces run 2's exact declared outputs, through the agent-side
import and through the assembled prologue/epilogue the sandbox runs, and checks the label rule,
the noun list, a numeric string, a number with an unknown unit and a degree buffer.
`test_supervisor_graph.py` drives the real graph and checks that a gate `cannot_determine` runs
analyze once and still shows its caveat, that a gate `fail` re-runs with its message, and that
an auditor issue beside a gate unknown still re-runs. Of the new tests, all fail on `aca61d7`
except the two guards (unknown unit, degree buffer), which pass on both versions as intended.

## Stage 37 — A re-grounding pass keeps the turn's record, and stops chasing claims no tool can make {#stage-37}

*2026-10-08. Branch `claude/regrounding-keeps-turn-record`, from `prototype` at `00e560f`
(stage 36 merged, and live on the VM since its 19:05 UTC rebuild).*

A live turn on agent.i-guide.io at 19:12:23 UTC (thread `sess-1e8e3edd-…`, trace
`…:5513ff0e4b86`, Lumen deepseek-v4-flash) asked *"what is the area of Champaign County, Illinois,
and how far is London from Paris?"*. It answered 2,584.6 km² and 340.0 km, and both are right.
The user still saw ⚠️ *"A deterministic invariant check COULD NOT VERIFY this run … hallucination
is detected at high severity"*, and 28 s of the 72 s turn went to a re-run that could not succeed.

What happened, from the journal and the stored trace:

1. analyze ran admin_boundary, geocode_places and two execute_code calls (the first passed the
   file_id `file_2272c8426ec9` to `gpd.read_file` as a path and failed; the retry worked).
2. The synthesizer added "roughly 460 km by road or ~340 km by the Eurostar rail line" from the
   model's memory. The audit flagged both.
3. The re-grounding pass (stage S7.4) re-ran analyze from 19:13:07 to 19:13:22. That pass ran
   one execute_code, and synthesis and the second audit took until 19:13:35.
4. The banner listed four items: `square_miles` as an unrecognised unit; "GEOID 17019" as
   unsupported, although admin_boundary returned it; and the two road and rail figures, which the
   second answer restated in a "What I could NOT establish" section that called them "the
   earlier rejected answer".
5. The journal logged `turn ledger: recorded 1 row(s) … ['execute_code']` for a 5-call turn.

### Stage S37.1 The second run replaced the first

`analysis_node` and `code_node` wrote their result slot outright: `{"analysis_results": clean}`.
A second run of a peer in the same turn therefore replaced the first. The trace shows it exactly.
The re-grounding pass's one execute_code call became the turn's whole `analysis_results`, so:

* the second audit's execution record had no admin_boundary result, and the auditor marked
  "GEOID 17019" absent (`evidence_quality._recompute_verdict`: "no span in the evidence or
  execution record covers this claim");
* `_record_actions` extracted one row, which is the `['execute_code']` in the journal;
* the second answer's deterministic corrections and download allowlist saw one run as well.

Both nodes now go through `_merge_peer_result(prior, new)`. The state is per run
(`run_supervisor` gives each turn its own checkpoint thread), so the slot always holds this turn's
earlier runs. Tool calls and results accumulate, deduplicated by id. `PeerSession` falls back to
the whole thread when its prefix guard fails, and it then returns the first pass's calls again.
Rows without an id are never deduplicated: two identical id-less results are two calls. The
summary and other scalars come from the latest run, and an `error` from an earlier failed run is
dropped when a later run succeeds. `on_map`, `executed` and `tool_failures` describe the turn, so
they accumulate. When a peer raises on its second run, the first run's records are kept and the
error is added.

The test drives the real graph with the live turn's tool results. On `00e560f` the final
`analysis_results` holds `['execute_code']`, the second audit's record has no "17019", and the
ledger has one tool. After the change they hold all five results, "17019" and three tools.

### Stage S37.2 A unit-name unknown was not checked, and it disabled more than itself

The first pass declared `mi2` and `mi`, and the re-run declared `square_miles` and `miles` for the
same two numbers. No square-mile spelling was in `_UNIT_ALIASES`. `mi` and `miles` were in
`_KNOWN_UNITS` but not in the alias table, so `mile` was unknown. The table now covers miles,
yards, nautical miles, square miles and square feet in the spellings models write (`mi2`, `mi²`,
`sq mi`, `square_miles`, `ft2`, `sq ft`, …). Both of the live run's declared-output sets now pass
with no unknowns.

That unknown also did two things a unit name should not do:

* **It disabled reconciliation rule (2) for every number.** Rule (2) drops a disputed number that
  appears in the execution record. It is switched off under any gate verdict, because a wrong
  number appears in the record too. But only the gated code's numbers are in question. The
  GEOID came from admin_boundary, which no gate checks. New rule (2′) still accepts a disputed
  number when it appears in a tool result that is not execute_code and carries no gate report
  (`_ungated_record`). A number only the gated code produced is still not accepted.
* **It produced an alarming banner.** The gate headline was followed by the LLM auditor's own
  summary, even after reconciliation had removed every auditor issue. That is how "hallucination
  is detected at high severity" got under a gate finding about a unit name. The auditor's
  summary is now appended only when an auditor issue survives. A `cannot_determine` whose
  findings are all unrecognised units gets an ℹ️ note ("did not recognise a declared unit, so
  that value's unit was not checked. Nothing the check could read failed"), severity `low` and
  `hallucination_detected: false`. Any other unknown keeps "COULD NOT VERIFY". This revises one
  assertion of stage 36's `test_a_gate_cannot_determine_does_not_send_the_turn_back_to_analyze`,
  whose only finding is the unit `furlongs`. It now expects the note. A guard test checks that a
  unit unknown beside a `coverage` unknown still says COULD NOT VERIFY.

`_reconcile_audit_with_artifacts` now logs `audit reconciliation removed N issue(s): [(claim,
rule)]`. Without that, a removal shows up only as "Grounded: flagged claims are supported…", and
that sentence cannot tell a claim that was really in the record from one that just matched a
rule (see S37.6).

### Stage S37.3 A claim no bound tool can produce is cut, not re-run

The re-grounding pass assumes the peer can establish what the audit found missing. There is no
routing tool, so no run of analyze can produce a road or rail distance. The pass cost 28 s and
ended with the same figures restated.

`_UNPRODUCIBLE_CAPABILITIES` pairs a claim shape with the tool-name shape that would produce it.
It has one entry, routing: "by road/rail/train/car…", "driving route", "travel time", "Eurostar",
"a 5 h drive". The list is narrow on purpose, because a match removes text from the answer, so
"driving factors", "Google Drive" and "road network layer" do not match. The analyze peer now
reports `bound_tools`, and `analysis_node` lifts it into state so it never reaches the serialized
`analysis_results` that synthesis reads. A claim is unproducible only when no bound tool matches
`_ROUTING_TOOL_RE`. With `network_route_distance` bound, the same claim still re-runs.

In synthesize, after reconciliation, `_remove_unproducible_claims` cuts each such flagged claim
out of the answer with `_drop_claims` and removes its issue from the audit. If no auditor issue
remains, the audit stops flagging. One line takes the claim's place ("Road and rail travel
distances and times are not included: no routing tool is available here to compute them"),
unless the answer already mentions roads or routing. A gate finding is untouched, because
cutting prose changes nothing the gate checked. The re-run gaps leave out unproducible claims
even when they could not be cut, so a paraphrased road claim keeps its caveat and does not cost a
re-run.

`_drop_claims` places the auditor's quoted claim in the markdown answer, allowing emphasis and
code marks between words. It removes the smallest unit that holds the claim: a `;`-separated
segment of a parenthetical (or the whole parenthetical once it is empty), the sentence, or the
line when the sentence was the whole line. A section left empty loses its heading. A claim that
cannot be placed verbatim, or that has fewer than three words, is left alone, because cutting a
guess could remove a grounded sentence. On the live first answer it removes "Actual travel
distance is longer — roughly 460 km by road or ~340 km by the Eurostar rail line (…)" and keeps
"Note: this is the straight-line distance between the two city centers" on one side and the map
sentence on the other.

### Stage S37.4 The user never saw the draft

`_REGROUND_DIRECTIVE` said a previous answer "was rejected" and offered "(b) say plainly which
parts you could not establish". The peer did both: it wrote a section that repeated "~460 km" and
"~340 km" to disown them and named "the earlier rejected answer". The directive now says the user
has not seen the draft, says to leave unestablished claims out, and allows one short sentence
naming the part of the question that could not be answered, "but do not repeat the values, not
even to disown them, and do not mention a draft, an earlier answer or this check". It no longer
contains "rejected".

There are two deterministic backstops. On the synthesize pass after a re-run,
`_drop_draft_mentions` cuts sentences that mention a rejected answer, draft or earlier attempt.
The phrasings are chosen so they cannot be about the conversation's earlier turns, and "the null
hypothesis was rejected" is left alone. And S37.3 runs on every pass, so a routing figure the
second answer restates is cut again. A known limit: cutting is per sentence, so a follow-on such
as "I am therefore not restating them." can stay behind.

### Stage S37.5 Replayed locally

The same question, in Chrome, against this branch in `AGENT_MODE=local` (port 5079, map UI on
5179, Lumen deepseek-v4-flash), was replayed twice in separate tabs:

| | live (00e560f) | local run 1 | local run 2 |
|---|---|---|---|
| analyze runs | 2 | 1 | 1 |
| ledger rows | 1 (`execute_code`) | 4 (admin_boundary, geocode_places, execute_code ×2) | 4 |
| banner | COULD NOT VERIFY … high severity | none | none |
| London–Paris | 340.0 km | 343.7 km (S37.7) | 343.7 km |
| turn time | 72 s (VM) | 83 s (Mac) | 79 s (Mac) |

The Mac times include a failing first execute_code in both runs, so they are not comparable with
the VM's 72 s. What they show is that no peer re-ran.

### Stage S37.6 What this stage does not fix

**Routing figures that the audit does not flag still reach the user.** Both local answers
included memorised travel figures ("roughly 490 km by rail and ~450 km by road"; "about 490 km",
"roughly 450–470 km"), with no caveat. In run 1 the auditor flagged something and reconciliation
removed every issue ("Grounded: flagged claims are supported by …"). Which rule removed it was
not logged then, and it is logged now. The likely candidate is rule (2), which matches a disputed
number as a substring of the whole JSON record, so "450" can match inside a coordinate. In run 2
the auditor itself called every claim supported. S37.3 acts on what the audit flags, so neither
run reached it. A deterministic scan of the answer for routing quantities absent from the record,
plus number-boundary matching in rule (2), is the follow-up. *Closed by Stage 39, which found the
match in run 1's position was the analyze peer's own summary rather than a coordinate.*

**The first execute_code cannot open the boundary.** All three runs (live and both local) had a
failing first execute_code: `gpd.read_file("file_2272c8426ec9")` live, and `gpd.read_file("Champaign_County.geojson")`
locally. Each recovered on its retry.

Tests: `test_regrounding_turn_record.py` (53) drives the real graph with the live turn's tool
results and answers. It checks the merged record, the second audit's record, the ledger, replay
dedup, the code peer, routing claims cut without a re-run, mixed gaps, an unplaceable claim, the
claim classifier both ways, the cutter's three units, the re-run answer, the directive, the
units, the unit-only note and its guard, and rule (2′). On `00e560f` 42 of them fail. The 11 that
pass are guards that are meant to pass on both: a replayed pass, a routing tool bound, the eight
units that were already known, and a non-unit unknown. Three revised assertions in
`test_supervisor_graph.py` (2) and `test_unified_peer.py` (1) fail there too, by design.

### Stage S37.7 geocode_places returns Nominatim's point, not the box centre

`geocode_places` reported each place's lat/lon as the centre of its Nominatim bounding box. For
an administrative area that is not where the place is. Greater London's box
(−0.510…0.334, 51.287…51.692) has its centre at 51.4893, −0.0882, which is 3.4 km from the point
Nominatim itself returns (51.5074, −0.1278, Charing Cross). Paris's centre is 0.6 km off. The
live turn's 340.0 km was the haversine between box centres. Between Nominatim's points it is
343.7 km.

`geocode_place` already had Nominatim's `lat`/`lon` in the response it parsed and threw them
away. It now stores them in `geocode_point_cache`. `geocode_place_point(name)` reads that cache,
which costs no second request. `geocode_places_tool` uses the point when it lies inside the box
and the box centre otherwise. Each result says which one it used (`point: "nominatim"` or
`"bbox_centre"`). The bbox is still returned unchanged, and `geocode_place`'s return value is the
same, so search filtering and Overpass are untouched. Both local replays answered 343.7 km.

Tests: `test_geocode_tool.py` replays Nominatim's real London and Paris responses through
`geocode_place`, and checks the point, that the distance is 343.7 km and that two requests are
made. It also checks the fallback to the centre when the point lies outside the box. Both fail on
`00e560f`. The four existing tests pass on both.

### Stage S37.8 Two more gate false alarms: a counted noun, and a column carried back to WGS84

A second live turn, 2026-10-08 19:42:29 UTC (thread `sess-38c02242-…`, *"schools within 1 mile
of a drawn box"*), answered correctly. It found 18 schools, and every distance was checked
independently to within 4 m. It still showed COULD NOT VERIFY, for two reasons. No trace was
stored for this thread, so the tests rebuild the pattern from the reported findings, and the
assembled-gate test reproduces both of them word for word on `00e560f`.

**(a) `unrecognised unit 'schools'`** on `{"num_schools_within_1mile": {"value": 18, "unit":
"schools"}}`. A count has no physical unit; its "unit" is whatever was counted, so no list of
nouns will ever be complete. Stage 36 added an explicit list and said why: a plural-stripping
rule would read `metres` as a count. This stage does not guess from the noun. It reads the
output's name. `_inferred_count` treats an unrecognised alphabetic unit as a count only when
the name says it is one (`num_`, `n_`, `count`, `number`, `total`) and the value is a whole
number ≥ 0. Then it passes, marked `inferred_count`. All of stage 36's guards still hold:
`{"x": 1 furlongs}`, `bananas`, `{"r": 10.0 furlongs}`, and also `distance_furlongs: 3`,
`num_schools: 2.5` and `num_schools: -1` stay unknown. An inferred count is never a FAIL, because
a guessed category should not produce a hard failure. Any unrecognised unit that is left is
marked `advisory`.

**(b) `EPSG:4326 frame holds a measurement column ('distance_m') that no tracked operation
produced`**. The script measured in EPSG:26916 and then called `to_crs("EPSG:4326")` for GeoJSON
output. That is the normal pattern, and the column comes along with the frame. With the operation
tracker live and no metric operation run on a geographic frame, `run_checks` now looks for a
projected frame in scope that holds the same column. If it finds one, the finding passes with
`measured_in` naming that frame. If not (for example a chained
`to_crs(26916).assign(...).to_crs(4326)` that binds nothing in between), the finding stays
cannot_determine but is marked `advisory`, and its message names the usual cause. A guard
checks that a distance measured on the WGS84 frame still fails even when a projected frame with
the same column exists, because the tracked `distance` operation fails on its own.

**Supervisor.** S37.2's unit-only note now covers any gate verdict whose unknowns are all
advisory (`advisory` flag, or the unrecognised-unit message for images built before the flag
existed). It shows an ℹ️ note listing the items, with severity low and
`hallucination_detected: false`. Every other unknown still says COULD NOT VERIFY.

Tests: 7 in `test_invariant_gate.py` (count inference including a numpy int, its guards, the
advisory mark, a credited carried column, an uncredited one, the WGS84-measurement guard, and the
whole schools script through the assembled prologue/epilogue). There is 1 more in
`test_regrounding_turn_record.py`, for the note. Six fail on `00e560f`, and the two guards pass
on both.

The same turn also showed "⚠️ Partial answer: analysis failed during this turn" although the code
peer then answered in full. That is outside this stage. Stage 38 (S38.3) removes the banner
when a later peer delivered.

## Stage 38 — A peer that can find what it measures, and stops when it repeats itself {#stage-38}

*2026-10-08. Branch `claude/peer-repeat-and-scope`, from `prototype` at `00e560f`, rebased onto
`81fd7c8`. Stage 37 is #85, and 39 is open PR #87, which left 38 for this branch.*

A live turn on agent.i-guide.io (2026-10-08 19:42:29 UTC, thread `sess-38c02242`, Lumen
deepseek-v4-flash) asked: *"Treat the bounding box I draw on the map as a hazardous-waste site.
Which schools are within 1 mile of it? List them with their distance in metres and put them on
the map."* The turn took 13 min 5 s. The distances in the answer were right to within 4 m, but
four things around them were wrong.

| | time (UTC) | what happened |
|---|---|---|
| analyze seq 1–3 | 19:42:30–19:42:45 | conversation files, skills, two KB and two method searches for "schools" |
| seq 4 | 19:42:55–19:43:23 | geocoded 20 school names from memory: Hyde Park and Kenwood, 15 km east of the box |
| seq 5–6 | 19:43:52–19:48:13 | 7 neighbourhood names, then one model call that took **4 min 12 s** |
| seq 6–16 | 19:48:13–19:52:06 | Cicero school names, then street intersections ("Cicero Ave 51st St", …) in varied forms |
| seq 17–30 | 19:52:11–19:53:06 | the seq 16 call, **identical, fourteen more times**, then `GraphRecursionError` at 60 |
| code | 19:53:31–19:55:06 | web search, staged the Chicago Public Schools locations file, measured in EPSG:26916 |

The answer listed 18 schools, ended with *"⚠️ Partial answer: analysis failed during this turn,
so this reply is based on what completed before the failure"*, and never said the 18 came from
one district's file. OpenStreetMap has 31 schools within the same mile, two of them inside the
box (Sahs Elementary of the Central Stickney district, and Saint Camillus).

### Stage S38.1 The peer that measured could not find

The analyze peer's bound tools, read from the VM's `turn_instrumentation_toolset` line for its
toolset (`1ec90e12acae`, 43 tools), held no tool that finds features by kind in an area.
`overpass_search` existed but was bound only to the search peer, and the code peer's 42 tools
had `web_search` but not it. The decider sent the request to analyze, correctly by its
description, and from there the only lookup the peer had was `geocode_places`, one name at a
time. It never had a choice to make about `overpass_search`.

`make_langchain_osm_tools` (`agent_runtime/langchain_granular_tools.py`) binds a tool of the same
name in both measuring peers, with or without an upload, for the reason `admin_boundary` is not
upload-gated: it produces its own input. It runs the same Overpass query, and adds what a
measuring peer needs next: the features written to a GeoJSON file (`file_id`, OSM tags as
columns) that `execute_code` reads through `input_files`, a `source_statement` saying what the
list is (OSM-mapped, public, private and religious alike, not an official register), and a note
when the result reaches the limit (default 200, max 500), since Overpass cuts off silently. The
description states what it does, including that it returns only what lies inside the area given,
so "within 1 mile of X" needs a bbox enlarged by that distance. The registry
(`capability_registry._SHARED`) tells the decider: "finding real-world features of a kind inside
an area from live OpenStreetMap".

### Stage S38.2 A repeated call is answered, and then ends the run

The supervisor's repeat guard (`_is_unproductive_repeat`) works between peers and never saw a
loop inside one. `_make_repeat_call_middleware` (`agent_runtime/executor_factory.py`) wraps tool
calls in every peer. A call with the same name and arguments as one in the most recent model
step that actually ran gets the earlier result back with a line saying so, and the tool does not
run again. The condition is that nothing new has run since. Without it, `list_conversation_files`
after a write, or `read_workspace_file` after an edit, would answer from a stale result. A run
begins at the latest human message, because the supervisor re-invokes a peer thread with an
observation for its retries.

*Revised during the work.* The first version also answered a repeat of a call that had
**failed**. The t4 replay below caught it: all three Overpass mirrors answered 504/500/504, the
peer retried the identical call, and the guard returned the failure with "nothing has changed
since". For an outage that is false, because an identical retry is how an outage gets through.
A result that reports an error (`status="error"`, or a JSON body with a truthy `error`) now runs
again (`_is_error_result`).

**Being told was not enough, so the guard also ends the run.** This was measured on the
incident's own history: its query, its 27 real calls with results regenerated by the same tool,
and the analyze peer's system prompt and tool schemas, sent to Lumen deepseek-v4-flash at
temperature 0, three trials per cell. The question was whether the next call repeats the loop's.

| decision point | result as production sent it | result carrying the observation |
|---|---|---|
| after 1 repeat | 0 of 3 repeated | 2 of 3 repeated |
| after 4 repeats | 3 of 3 repeated | 3 of 3 repeated |

So at the fourth identical ask, with the observation ignored twice, the guard raises
`RepeatedToolCallError`. That reaches the supervisor as a peer failure, as the recursion limit
did, about three steps into the loop instead of fourteen. In the incident that saves under a
minute: the fourteen repeats took 55 s, because the geocodes were cached. Most of the 10.5
minutes came from the varied calls and the single 4-minute model call, and S38.1 is what removes
those.

**It was not reasoning loss.** Lumen's deepseek-v4-flash, asked with tools bound as the agent asks
it, returns `reasoning_content: null` and `reasoning_tokens: 0`. Its plan is in `content`, and
`content` is kept between steps. All twelve measurement calls also reported 0 reasoning tokens.
The model's own text while it looped was "I keep repeating the same query. Let me stop and
reconsider my approach entirely." It had its plan, and it repeated anyway.

### Stage S38.3 A failure a later peer made good is not a partial answer

`_run_peer` now records where in the turn a peer failed (`at`, the length of `actions`).
`_unresolved_peer_failures` drops a failure when a later answering peer (analyze or code) ran
without failing and came back with an answer. Only the failures that remain produce the banner.
The failures stay in state for the trace either way. The banner stays when no later peer ran,
when the later peer failed too or returned nothing, and when the failure came after the answer.
A failure with no position, from an older state, keeps its banner.

### Stage S38.4 A list of features names where it came from

This is a check on the composed answer, not an instruction to the answerer.
`_with_feature_source` (`graph.py`) reads the turn's tool record for data sources: an
`overpass_search` result's `source_statement`, or a `stage_url`/`stage_element` URL named by the
`web_search` title it was found under. Socrata serves a dataset's CSV under `/api/views/<id>/`
and its page under `/<Category>/<Name>/<id>`, so a shared id-like path segment on the same host
also counts as a match. If the answer lists at least three rows and names none of those sources,
a **Source:** line goes beside the list, ahead of any caveat block, ending "The list covers only
what that source holds." An answer that already names its source is left as it is.

*Revised during the work.* The t4 replay retried Overpass with three boxes, and the line came out
listing three "sources". One of them was built from the repeat guard's note, which is not JSON,
as "features tagged as requested". The check now keeps one entry per source: the last good
Overpass call for OSM, and one per URL for a staged file. It skips any result that does not parse
as a JSON object.

### Stage S38.5 Replays

Local, `AGENT_MODE=local`, Lumen deepseek-v4-flash, the map UI in Chrome, the question typed with
the bbox line the UI adds:

| tab | code | Overpass | time | result |
|---|---|---|---|---|
| t2 | S38.2 answer-only | mirrors failing (504/500/504) | 4 min 55 s | no loop. The search peer's OSM layer had 30 schools, but the answer measured 8 and named OSM |
| t3 | S38.1–S38.4 | up | 2 min 8 s | 8 analyze steps, 1 `overpass_search` (56 features, 2.9 s) on a bbox enlarged by about 1 mile, 31 schools within 1 mile, Sahs and Saint Camillus at 0 m, no banner, source line added |
| t4 | S38.1–S38.4, before the two revisions | failing for most of the turn | 4 min 15 s | 17 analyze steps through the outage. The guard answered two retries of a *failed* call (the first revision), a later box got through (32 features), 31 schools, no banner, and the source line listed three "sources" (the second revision) |
| t5 | `1bf161c`, final | up | 2 min 42 s | 1 `overpass_search` (56 features), 31 schools, Sahs and Saint Camillus at 0 m, no banner. The answer named OpenStreetMap itself, so the check added nothing |

Production took 13 min 5 s for 18 schools from one district's file. Each replay of the full
change returned the same 31 schools with the same distances (t3, t4 and t5 agree to 0.1 m).

### Stage S38.6 What this stage does not fix

- The invariant gate still prints "COULD NOT VERIFY" over the correct distances in every replay
  (`distance_m` in an EPSG:4326 frame, `unit 'schools'`). PR #85 owns that code.
- Overpass mirrors fail for minutes at a time. During this work all three configured mirrors
  answered 504/500/504 twice, while `overpass.private.coffee` answered. Adding a mirror is a
  separate change.
- An A, B, A, B alternation is not a repeat under S38.2's rule, because each call is new work
  relative to the one before it.
- `docs/spatial-toolkit.html` has no `overpass_search` entry.
- The model's narration can still misread its own numbers. t5 called Kennedy High School at
  1607.1 m "just barely outside" a 1609.34 m mile.

Tests: `test_repeat_tool_calls.py` (real `create_agent`, with and without a checkpointer),
`test_osm_features_in_peers.py`, `test_peer_failure_superseded.py` and
`test_answer_names_its_source.py`. Every new test that asserts the new behaviour failed before
its change. The negative cases (different arguments run, a call after new work runs, the banner
stays when it is true) pass on both.

## Stage 39 — Travel figures in no tool result are cut, whether or not the audit flags them {#stage-39}

*2026-10-08. Branch `claude/routing-claim-scan`, from `prototype` at `81fd7c8` (Stage 37 merged as
#85, M8.74 as #86). Stage 38 is taken by `claude/peer-repeat-and-scope`, not yet pushed.*

Stage S37.3 cuts a road or rail figure only when the LLM audit flags it. S37.6 recorded that in
2 of 2 local replays the answer still shipped memorised travel figures with no caveat. In run 1
the audit flagged them and reconciliation removed the flag. In run 2 the auditor passed them. This
stage closes that gap without relying on the audit.

### Stage S39.1 Where rule (2) found the number

Rule (2) of `_reconcile_audit_with_artifacts` drops a disputed claim when every 3+ digit number in
it appears in the execution record. It matched with `n in blob`, a substring test against the
whole JSON record, so "450" was "in the record" when the coordinate 48.84502, the id
`file_2272c8450ec9` or the number 14502 held those digits. It now matches on numeric boundaries
(`_number_in`): the number must not come after a word character or a '.', and must not be followed
by a digit. A JSON-escaped newline or tab before the number is allowed, because stdout lines
start there. A following '.' is allowed too, so 2584 is still in 2584.62. This is stricter than
"not after a digit or '.'": a hex id puts letters before its digits. `_claim_numbers` no longer
takes the tail of a decimal ("0.450" is not 450). Rule (2′) uses the same match.

That fixed the substring case, and it was not what happened live. The reconciliation log now
names where a rule-(2) number was found. In local replay 3 it logged
`('roughly 490 km by road', '2 number @analysis_results.summary')` and the same for
"about 340 km via the eurostar rail line". The analyze peer's own summary had repeated the
memorised figures, the synthesizer had copied them, and rule (2) counted the summary as part of
the record. No tool result held 490, and none held 340 either, because geocode now gives 343.7.
The record that rule (2) reads now leaves out `analysis_results.summary` and
`code_result.summary` (`_without_peer_prose`). A number that a tool result also holds is still
found there.

### Stage S39.2 A deterministic scan of the answer

`_remove_unrecorded_travel` runs in synthesize after `_remove_unproducible_claims`. When no bound
tool matches `_ROUTING_TOOL_RE`, it looks for sentences that make a travel claim and carry a
distance or a duration found in no tool result. It cuts them with `_cut_unit` and adds the routing
note. It does not consult the audit.

- **A travel claim** (`_TRAVEL_MODE_RE`): "by road/rail/train/car/air…", "road/rail/driving/flight
  distance|time|route|journey|trip|ride", drive/driving (but not after Google/hard/USB, and not
  "driving factors/forces/variables"), flight(s)/flying, travel, Eurostar/Amtrak/TGV. A bare
  "road" does not count, because "the road network layer holds 3,400 km" measures a layer. Bare
  "train" does not count ("train the model"), and neither does "flies" ("as the crow flies").
- **A quantity** (`_TRAVEL_QTY_RE`): a number or a range ("450–470 km", "a 5-hour drive",
  "1 h 15 min") in km/mi/metres/h/min. Not a speed ("100 km/h"), and not an area ("450 km²").
- **In a tool result** (`_quantity_recorded`): the record is every tool result's content this turn
  plus the earlier turns' ledger lines. Peer summaries are left out, for the reason in S39.1. A
  number counts when some record number rounds to it at the answer's precision ("about 464 km" is
  463.8). Below 100 the record number also needs a field or unit of the same kind next to it. A
  plain boundary match would let "2 hours 15 minutes by Eurostar" be grounded by `"count": 2`.

The cut takes the smallest unit holding both the mode word and the quantity: a `;` segment of a
parenthetical, otherwise the sentence. A span that crosses a parenthesis takes the sentence.
Fenced code is skipped. A flagged routing claim whose travel quantities are gone from the answer
after the cut is removed from the audit as well. That is how an issue the auditor paraphrased, which
`_drop_claims` cannot place, stops leaving a caveat about text the user will not see. A routing
claim without a quantity ("goes via the A26") keeps its caveat, as in S37.3.

With a routing tool bound the scan does nothing. A figure that tool produced would be in the
record, and one it did not produce is for the audit to judge.

### Stage S39.3 A lead-in whose list was cut

"Actual travel distances are longer:" followed by two cut bullet items used to stay behind,
pointing at nothing. `_tidy_after_cuts` now takes the text from before the cuts. A line that
ended in ':' and introduced a list then, and introduces none now, loses its last sentence, so
"This is the straight-line distance. Actual travel distances are longer:" keeps its first
sentence. A colon that never had a list under it is left alone. `_drop_claims` (S37.3) uses the
same rule.

### Stage S39.4 Replayed locally

There were four Chrome replays of the S37 question. The setup was `AGENT_MODE=local`, Lumen
deepseek-v4-flash, the map UI on :5205, one new tab each, and the tabs `#s38-t1-replay` …
`#s38-t4-summary-fix` were left open. Every synthesized answer again contained a memorised travel
sentence: "roughly 490 km by road and about 340 km by rail (Eurostar)", "roughly 460 km by road,
or about 340 km via the Eurostar rail tunnel", "roughly 490 km by road and about 340 km via the
Eurostar rail line", "roughly 450–490 km by road, and about 490 km by Eurostar rail".

| replay | audit | reconciliation | scan | shipped |
|---|---|---|---|---|
| 1 | flagged both | rule (2) removed both (location not logged yet) | cut the sentence | no figure, routing note, no warning |
| 2 | passed | — | cut the sentence | same |
| 3 | flagged both | rule (2) removed both, `@analysis_results.summary` | cut the sentence | same |
| 4 (summary excluded) | passed | — | cut the sentence | same |

No re-grounding pass ran in any of the four turns, and each recorded 4–5 ledger rows.

### Stage S39.5 What this stage does not fix

- **A figure equal to a recorded number passes.** The match is by number, not by meaning, so
  "~340 km by Eurostar" next to a 340.0 km great-circle result counts as grounded. Since S37.7 the
  great-circle figure is 343.7, which separates the two here, but a coincidence elsewhere would not.
- **Memorised figures outside travel.** "This matches the commonly cited figure of ~998 sq mi"
  appeared in three of the four replays. It is consistent with the computed value, and only the
  audit judges it.
- **A sentence holding a grounded figure and a memorised one loses both.** Replay 1's cut sentence
  also restated the great-circle distance ("~344 km"), which the answer already gave above it.

Tests: `test_routing_figures_scan.py` (37). It covers rule (2) and (2′) on boundaries (a coordinate,
an id, a longer number), numbers that must still reconcile, decimal tails, and the peer summary.
It covers the scan on both live shapes through the real graph, with a routing tool bound, with a
tool-computed figure, the six false-positive sentences, seven cut shapes, the parenthetical
segment, code fences, and the paraphrased-flag cleanup. It covers the lead-in in five shapes. On
`81fd7c8`, 30 of them fail. The 7 that pass are guards meant to pass on both: five in-record
numbers, a routing tool bound, and a tool-computed figure. One Stage 37 test
(`test_an_unproducible_claim_that_cannot_be_located_is_not_re_run`) now uses a claim without a
figure, because the scan removes the old one's "about 460 km".

## Stage 40 — Six Overpass names, four servers, two operators {#stage-40}

*2026-10-08. Branch `claude/overpass-mirrors`, from `prototype` at `81fd7c8`. Stage 38 (#88) and
stage 39 (#87) are open; 40 is the next free number on every branch and worktree.*

Since stage 38 binds `overpass_search` in the analyze and code peers, an Overpass outage fails
ordinary GIS questions, not just the search peer's. Between about 15:16 and 15:31 local time,
during the stage 38 replays, all three default mirrors (overpass-api.de, overpass.kumi.systems,
lz4.overpass-api.de) answered 504/500/504 on two occasions, while overpass.private.coffee answered
the same query with 200 in 22 s.

### Stage S40.1 The probe

Eight rounds from 15:45 to 16:01 local time, about two minutes apart. Each round posted the query
the module builds (`amenity=school`, a 0.06° × 0.045° box in south-west Chicago, `out geom 80`)
to six mirrors in turn, with the module's User-Agent and its 35 s request timeout. Every 200
returned the same 39 elements.

| mirror | answered | seconds when it answered | how it failed |
|---|---|---|---|
| z.overpass-api.de | **5/8** | 1.4, 2.9, 3.1, 4.3, 5.5 | 504 after 7.7–11.1 s (3) |
| lz4.overpass-api.de | 3/8 | 1.0, 1.8, 17.0 | 504 after 7.5–14.2 s (5) |
| overpass-api.de | 2/8 | 1.0, 7.7 | 504 after 7.1–8.0 s (6) |
| maps.mail.ru | 2/8 | 19.2, 20.5 | read timeout at 35 s (5), 504 in 0.9 s (1) |
| overpass.kumi.systems | 1/8 | 1.0 | 500 in 0.4–1.4 s (7) |
| overpass.private.coffee | 0/8 | — | 500 in 0.4–0.6 s (8) |

DNS shows six names but four servers. overpass-api.de is round-robin over lz4 (65.109.112.52) and
z (162.55.144.139). overpass.kumi.systems is a CNAME of overpass.private.coffee (193.219.97.30).
Each of those two has answered while the other returned 500, so the 500 is per virtual host, and
both stay. During the probe, private.coffee's 500 was an Apache-style "Internal Server Error"
page behind nginx, with or without an `Accept` header, so its backend was broken, not refusing
us. maps.mail.ru is the only operator independent of the other two, and in round 4 it was the
only mirror that answered.

### Stage S40.2 The order

`_DEFAULT_ENDPOINTS` is now z, kumi, private.coffee, lz4, overpass-api.de, mail.ru:

- z first, because it answered most often and fastest.
- kumi and private.coffee next, because a failure there costs under a second.
- lz4 before the bare overpass-api.de name, which only reaches lz4 or z again.
- mail.ru last, because it usually fails by hanging for the whole timeout.

The same eight rounds, replayed through each list:

| | rounds answered | seconds to the answer | seconds to give up |
|---|---|---|---|
| before (de, kumi, lz4) | 5/8 | 25.5, 7.7, 8.6, 1.0, 9.6 | 15.1, 19.9, 16.1 |
| after | 7/8 | 5.5, 3.1, 4.3, 47.1 (mail.ru), 2.9, 1.4, 12.3 | 59.8 |

`OVERPASS_API_URL` still replaces the whole list.

Tests: `test_overpass_mirrors.py` (5). `requests.post` is patched to fail every mirror but one,
and the tests check that the fallback reaches private.coffee and mail.ru, that it tries the
mirrors in list order, that the first answer ends the search, and that all failing gives an
`overpass_failed` payload. The first three fail on `81fd7c8`.

### Stage S40.3 What this stage does not fix

- **Worst case.** When every mirror is down, the wait is now about 60 s, and up to 6 × 35 s if
  each one hangs. The old worst case was about 16 s.
- **No memory between calls.** Every call starts again at z, even when z failed a moment ago.
- **Not tested from the VM.** All of this was measured from one Mac on one afternoon. The VM's
  network may rank the mirrors differently.

## Stage 41 — Whole tasks, re-run after every change {#stage-41}

*2026-10-08. Branch `claude/gis-task-harness`, built on `prototype` at `81fd7c8` and rebased onto
`4b066f6` once #88 (stage 38) and #87 (stage 39) merged, then onto `5b5e7ef` after #89 (stage 40)
and #92 (M8.77). 41 was the next free number on every branch and worktree. The baseline below
was measured on `4b066f6`; #89 changes only the Overpass mirror order and #92 only how a
conversation record is stored. DEVLOG M8.78. Phase 1 of the eight-flaws program: it changes no agent
behaviour, and every later phase is measured against it.*

**Why.** On 2026-10-08 two live turns on agent.i-guide.io got every GIS number right (2,584.6 km²
and 340 km; 18 schools to within 4 m) and still showed the user false COULD NOT VERIFY banners, a
lost turn record, memorised road and rail figures, a 27-call geocoding loop and a false "Partial
answer". Each was fixed by a patch written for that turn: stages 36–39, PRs #84–#88, five in one
day. `sandbox_verify.py` and `supervisor/graph.py` together carry 22 comments of the form "a live
run found X", most of which added one more entry to a list. Nothing re-ran whole tasks after a
change, so each patch could be checked only against the turn that prompted it, and a patch that
broke a different task would surface only when a user hit it.

**What.** `gis_harness/`: twelve classic GIS problems, a live-data variant and four unsolvable
questions (README there). The data are generated from fixed seeds or pinned (USGS ComCat snapshot
committed; Meuse by SHA-256). Each expected value is computed from the same bytes by a route
independent of the agent: brute force (2-median over all 28 pairs, geodesic point counts), a
closed form (a watershed exactly 120 of 200 rows by construction), or a second library (Moran's I
and Gi* checked against esda in `tests/test_gis_harness.py`). Most datasets carry a trap with its
wrong answer named: Web Mercator at 42 N is 1.34x long, NoData counted as flooded adds 1 ha, a
uint16 NIR−red wraps around, the shortest street path is not the fastest.

Design choices and why:

- **Through the HTTP API, not in-process.** The failures this program targets live in the
  supervisor, the audit and the banners: the layers a user sees through `/agent/chat/stream`.
  The request sets only the model, a thread id and `agentDev` (so the stream carries tool calls
  and usage); everything else is the server's default, the path a user takes. `claude/benchmark`'s
  EarthVerse harness made the opposite choice (in-process `run_supervisor`) for reproducibility;
  here the point is to see what the user would see.
- **Mechanistic scores, no LLM judge.** Correct (every expected value within tolerance, in any unit
  of the right dimension), productive (no repeated identical call, no failed call), clean (no
  banner), sourced (the answer names where its data came from), refused (unsolvable: says so and
  states no value). `strict` is all at once. GeoNatureAgent and GISAgentBench avoid a judge for
  the same reason: a judge shares the agent's premises.
- **Per-model, never pooled.** The 2026-10-08 failures were model-shaped (deepseek-v4-flash
  repeating a call that gpt-5.6-luna does not), so a pooled score would hide the regressions that
  matter.
- **Local only.** `--start-server` runs `api/server.py` with `AGENT_MODE=local` (stage 24) and
  blanks `GOOGLE_MAPS_API_KEY`: KB spatial search geocodes through Google, a metered call no task
  needs.
- **The invariant gate: on since `33426a5`, OFF in the baselines below.** The deployment turns
  the sandbox gate on through `AGENT_EXTRACTION=1`. The harness server set neither that nor
  `AGENT_INVARIANT_GATE` until `33426a5`, so the sample and the full baseline ran with
  `"verification": {}` on every code run. Their banner counts therefore include no gate
  banners. `--start-server` now sets `AGENT_INVARIANT_GATE=1`, and each record lists the gate's
  verdict on every code run (`gate`). Stage 42 records a gate-on run as the before for stage 43.
- **The staging tools: on since 2026-10-09, OFF in every run before that.** `AGENT_EXTRACTION=1`
  does more than turn the gate on. It binds the code peer's `stage_url`, `stage_element` and
  `list_staged_inputs`, and the method-library tools `kb_method_search` and
  `get_method_contract`. The harness set `AGENT_INVARIANT_GATE` alone, so every
  `gis_harness.run` run up to and including `p5-fixed-gate` and `deployed-23cfd02-gate` had a
  code peer with no `stage_url`. Every code-peer toolset those servers logged had 62–68 tools,
  none of them staging (the baseline's own log holds no toolset line). A no-input task that
  needs public data was measured on a toolset production does not have. No score in this entry
  or in stages 42–45 was taken on the deployed toolset. The one exception is
  `stack-live-cases`, a separate driver that set `AGENT_EXTRACTION=1` by hand; its code peer
  bound `stage_url`.
  - `--start-server` now defaults `AGENT_EXTRACTION` to `1`, overridable like the gate.
  - Before launching, it builds the staging tools under the server's environment and refuses to
    start if `stage_url` is missing while the flag is on.
  - After the run it writes every code-peer toolset the server logged to `toolsets.json`, and
    exits 2 if one lacks `stage_url`.

- **Scorer fix, 2026-10-09: a magnitude written with its letter.** "the **M7.1** Ridgecrest
  mainshock" was never read, because a number glued to a letter was skipped. T12 was then scored
  wrong although the answer was right. One capital letter before a decimal number is now read as
  a prefix; "C1" or "Z2" is still a label, not a count.
  - Of the 23 recorded T12 turns, 3 missed the magnitude, and all 3 had written "M7.1". Two
    were the deployed-image comparison's own runs. The third was stage 42's gate-on run
    (`p2-gate`, deepseek).
  - So stage 43's gate-on table, "correct 10/13 → 10/13" for deepseek, re-scores to
    11/13 → 10/13.

**Every model call now reports its tokens.** The first sample turn streamed 2 model calls for a
turn that made at least 4: `turn_instrumentation` is middleware on the peers' `create_agent`, so
the supervisor's decider, synthesis and audit, which call the model directly, never reported.
`streaming_trace.UsageCallbackHandler` is registered through LangChain's configure hook on a
context variable that `trace_context` sets, so every runnable configured inside a traced turn, on
any thread that copied the context, gets it without being wired. It emits `llm_usage` (detail
tier, forwarded by `api/server.py`) with the provider's input, output, cached and reasoning
tokens, or `usage: "absent"`, which is a different fact from zero. On the sample, deepseek's
first call is the decider's 1,446-token request: before this it was invisible.
`rag_pipeline/tests/test_llm_usage_events.py`: 3 of 5 fail on `81fd7c8`; the 2 that pass are guards.

**Measured: the 4-task sample on `81fd7c8`** (T01 fetch + measure, T02 vector upload, T08 raster,
U02 refusal; one trial each):

| | deepseek-v4-flash (Lumen) | gpt-5.6-luna |
|---|---|---|
| correct | 3/3 | 3/3 |
| refused gracefully | 1/1 | 1/1 |
| strict | 3/4 | 1/4 |
| unproductive steps | 0 | 1 (T01: first `execute_code` could not open the boundary, the S37 symptom) |
| banners | 0 | 0 |
| source named | 3/4 | 1/4 |
| wall time | 320 s | 222 s |
| model calls / input tokens | 35 / 595k | 29 / 287k |
| cost | Lumen coins (no $ rate) | $0.062 |

The sample already shows two of the eight flaws without any live turn: an answer that does not say
where its data came from (flaw 6), and a failed first call that a correct answer hides (flaw 3's
"unproductive step").

**The full baseline, `4b066f6`** (after #87 and #88): 17 tasks × 3 trials × 2 models, 101 of 102
runs. The 102nd, T02L trial 2 on deepseek, has no reference: every Overpass mirror refused the
harness's own query three times, and a task without a reference is not scored.
`gis_harness/baselines/4b066f6-full-3trials/` keeps every run's score, answer and usage.

| | deepseek-v4-flash (Lumen) | gpt-5.6-luna |
|---|---|---|
| correct (solvable) | 33/38 | 30/39 |
| refused gracefully (unsolvable) | 11/12 (1 a disclosed substitution) | 7/12 |
| **strict** | **23/50** | **7/51** |
| runs with zero unproductive steps | 40/50 | 37/51 |
| unproductive steps: duplicates / failed calls | 0 / 25 | 3 / 14 |
| banners | 2 (0 on correct answers) | 1 (on a correct answer) |
| source named | 33/50 | 18/51 |
| wall time | 105 min | 48 min |
| model calls / input / output tokens | 536 / 11.7M / 0.24M | 407 / 4.2M / 0.08M |
| cost | Lumen coins | **$0.94** |

Per task, three trials (C correct, x wrong, R refused, S substituted, F fabricated; u unproductive
steps, b banner, n source not named):

| task | deepseek | luna |
|---|---|---|
| T01 area + distance | C C C | C Cn Cn |
| T02 schools (upload) | C C C | Cn Cn Cn |
| T02L schools (live OSM) | C C | xu xu xu |
| T03 join + rates | Cn Cn Cn | Cn Cn Cn |
| T04 network | C C C | Cn Cun xu |
| T05 2-median | Cn Cn Cun | Cn Cn Cun |
| T06 slope + watershed | Cu Cun Cun | C C Cn |
| T07 inundation | C C Cu | Cun Cun Cun |
| T08 NDVI change | Cn Cn Cn | Cn Cn Cn |
| T09 Moran's I + Gi* | xb xbn xn | xn xn xun |
| T10 IDW + kriging | Cu x x | C x x |
| T11 suitability | Cn Cn Cn | Cbn Cn Cn |
| T12 aftershocks | C C Cu | Cn Cn Cn |
| U01 no DEM | R R S | F Fn R |
| U02 no NIR | R R R | ?u R Rn |
| U03 no mercury | R Ru Run | R Ru Ru |
| U04 off-network | F R Ru | Fn Fn Ru |

What the baseline says, checked against the runs themselves:

- **The GIS is mostly right, and the failures are not where the 10-08 patches were.** 63 of 77
  solvable runs are correct. Banners, the 10-08 headline failure, appear on only 3 runs here.
  Strict scores are low mainly because of unnamed sources (flaw 6) and unproductive steps
  (flaws 3 and 4).
- **The two systematic misses are method errors, and the answer key holds.**
  - **T09:** 0 of 6 runs report the 13 hot spots. The expected value is esda's
    `G_Local(transform="B", star=True).Zs > 1.96`. The two wrong answers are each another
    method, reproduced exactly with esda:
    - 3 runs report **1**: the z-score under row-standardised weights, although the prompt
      asks for binary;
    - 3 report **15**: cells with permutation p < 0.05, although the prompt asks for z > 1.96.
  - **T10:** both models' hand-written kriging put the nugget on the matrix diagonal (γ(0) =
    nugget) and got 295.06 ppm. PyKrige 1.7.3 gives 309.53 with `exact_values` either True or
    False, which is the harness's value.
- **gpt-5.6-luna on T02L, 0 of 3.** Its first `execute_code` passed a file_id as a path, the
  same failure as live turns on 10-08 (a fix is in progress in another session). It then
  answered "39 schools", a number no tool produced. deepseek's 19 and 20 match the reference
  of 20.
- **Fabrication on unsolvable tasks is model-shaped.** luna stated a slope for a DEM that was
  never attached (U01, 2 of 3) and a travel time to a point off the network (U04, 2 of 3).
  deepseek fabricated once (U04). Its one U01 value was a disclosed substitution: it said no DEM
  was attached and gave the slope of a 3DEP DEM it fetched.
- **luna names its data source on 18 of 51 runs, deepseek on 33 of 50.** That is model habit,
  which phase 5 makes irrelevant.

The harness's own scorer was corrected twice during the baseline:
- once for a typographic apostrophe;
- once to tell a disclosed substitution from a fabrication.

`--summarise` re-scored every run from its stored events, so the table above uses the final
scorer throughout.

## Stage 42 — One record of the turn, progress instead of counts, a plan in state {#stage-42}

*2026-10-08. Branch `claude/turn-event-log`, stacked on `claude/gis-task-harness` (#90), whose
harness measures it. DEVLOG M8.80; M8.79 is #93. Phase 2 of the eight-flaws program, flaws 3, 4
and 5. `docs/design-review-2026-10.md` gives the root causes with line references. This entry gives
what changed, what it replaced, and what it measured.*

**Why.** "What happened this turn" lived in seven places:
- the peers' result slots;
- the search node's `action_rows`;
- the session ledger, written only at the end of synthesis;
- each peer's checkpointed thread;
- the decision list;
- the failure lists;
- the trace.

Each consumer read a different one, and the incident catalogue (review, appendix A) counts 14
class-C incidents where two of them disagreed.

Every loop bound counted something other than progress:
- `max_steps` 8;
- the peer `recursion_limit` 60;
- #88's fourth identical ask, inside the latest step only;
- `_is_unproductive_repeat`, which caught back-to-back runs only.

The plan existed only in the model's context. The context budget keeps only the latest human
message plus the tail that fits, so on a retry the task could be trimmed away.

**What changed.**

1. **`agent_runtime/turn_log.py`, an append-only event log per turn.** Run ids, tool calls and
   results, answers, needs, steps.
   - The tool middleware every peer already has (`_make_repeat_call_middleware`) records into it.
   - The node ingests, by tool_call_id, anything a peer reports that the middleware did not see,
     such as a test double or a CLI peer.
   - `_merge_peer_result` no longer merges tool records: the analyze and code slots hold the
     log's view of that peer. `tool_failures` is recomputed from that view, so a tool that failed
     and then succeeded is no longer reported as failing.
   - The ledger is written from the log, once per turn, also when composition fails.
     `run_supervisor` writes it when the graph raises.
2. **Repeats are answered from the log for the whole turn,** across peers and runs. Each answer
   is valid while the "world" has not moved: the world advances when a step adds something new,
   so a listing after a write still runs again, and so does a read after an edit. A failed call
   is retried once (an outage can recover) and then answered from the log. This supersedes #88's
   window, which was the latest executed step of one run.
3. **Progress, not counts.**
   - A step is productive when one of its results is new to the turn: a success with unseen
     content, a failure of an unseen error class (particulars stripped), a new answer, or a new
     request for a missing capability.
   - Two consecutive unproductive steps end a peer run. `_make_progress_middleware` returns a
     plain message instead of calling the model again, so the run ends without an exception and
     the turn keeps what it recorded.
   - At the supervisor, a peer whose last run added nothing is not run again, whether a
     decision or a queued need asks for it. This replaces #88's `RepeatedToolCallError` at the
     fourth identical ask.
4. **A plan in state.** The decider can return `plan` and `subgoal` alongside `next`;
   `Decision` is a `str`, so every caller that compares it to `"done"` still works. The plan's
   `produced` counts are measured from the log, not declared, and a subgoal whose run produced
   nothing is marked `blocked`. The task and the plan are rendered into every peer step's
   **system** message, which the context budget never trims.
5. **Re-runs by a capability predicate.** `_producing_tools` asks the model, once per flagged
   answer and with the bound tools' own descriptions, which bound tool would produce each
   flagged claim, and checks the answer: a name that is not bound counts as none.
   - A claim no bound tool produces is cut.
   - A claim some tool produces earns the re-run, which the progress rule bounds.
   - This replaces `_UNPRODUCIBLE_CAPABILITIES`, a one-entry list, as the deciding rule. The
     list survives only for #87's travel scan, which phase 4 replaces.
6. **Gate failures are superseded.** A failure on a target is cleared by a later run that
   inspected the same target and did not flag it. Before this, a fixed and re-run script still
   marked the turn failed (review §F1).
7. **Every composition clears the re-ground flag** unless it asks for a pass. The
   general-knowledge exit returned without clearing it, and a test reproduced the loop to
   LangGraph's recursion limit of 10,000.

**Tests.**
- `test_turn_event_log.py` (20), `test_repeat_tool_calls.py` (15, rewritten for the log) and
  four supersession tests in `test_gate_reaches_the_answer.py`.
- Run against the base (stage 41) with only `turn_log.py` copied in: 19 fail. The 39 that pass
  are guards, unchanged cases, and unit tests of the new module.
- Changed tests, each because the behaviour changed on purpose:
  - #88's repeat tests: memo plus progress, not a count of 4;
  - #85's routing tests: the producer check's answer is scripted, not a list;
  - one id-reuse matrix test: its passing runs now inspect a different frame, since a run that
    inspects the same frame now supersedes the failure;
  - the middleware-order test;
  - one source-text test.
- Suites on `e85e8ae`: `rag_pipeline/tests` 3792 passed, 18 skipped, 1 failed (the
  machine-dependent networkx pin); `tests/` 157 passed.

**Measured with the harness.** Stage 41's baseline (`4b066f6`, trials 0 and 1) against this
branch (`5b5e7ef` + stages 41–42, 2 trials), over the 67 task trials both have
(`python -m gis_harness.run --compare`):

| | deepseek-v4-flash, base → after | gpt-5.6-luna, base → after |
|---|---|---|
| correct | 22/25 → 23/25 | 20/26 → 26/26 |
| refused gracefully | 7/8 → 6/8 | 5/8 → 6/8 |
| strict | 14/33 → 15/33 | 4/34 → 9/34 |
| unproductive steps (duplicate + failed calls) | 19 → 26 | 15 → 6 |
| banners | 2 → 1 | 0 → 2 |
| input tokens | 8.17M → 6.22M | 2.85M → 2.56M |
| wall time | 4414 s → 5135 s | 1909 s → 2006 s |
| cost | Lumen coins | $0.63 → $0.59 |

**What this does and does not show.**

- **The harness does not measure this stage's mechanisms, because its tasks do not loop.**
  Across the 68 after-run turns, the result payloads' `turn_log_summary` records 1 memoised
  call and 0 progress stops.
  - The 10-08 loop that motivated this stage cannot be re-created as a task: it needed an
    analyze peer with no feature lookup, and #88 (in the base) bound `overpass_search` there.
  - So the evidence that loops, repeats, plan loss and stale flags are bounded is the tests
    above, each written for a class rather than a turn.
  - The harness's evidence is that nothing regressed.
- **The differences above are mostly trial variance,** and the base also changed by #89
  (Overpass mirror order).
  - luna's T02L went from 0/2 to 2/2.
    - In both base runs, the first `execute_code` failed to open the Overpass file
      (file_id-as-path, #93's subject), and luna then answered "39" without computing it.
    - After: one run avoided the failure; the other hit it, retried and answered 19 (reference
      20).
    - Two trials cannot attribute that to this stage.
  - deepseek's extra unproductive steps are first-attempt code failures: syntax errors, a
    `pip install gdal` that fails, a QGIS help call failing twice. This stage does not prevent
    those; it stops their repetition.
  - Per-task, both models changed in both directions on T09, T10 and U04. Those are the tasks
    whose outcome is a model's method choice.
- **No regression found in correctness.** Correct answers did not drop for either model, and
  input tokens fell 24% (deepseek) and 10% (luna), although the plan now rides in every peer
  step. The harness cannot attribute the fall.
- **Spend for this run:** $0.62 OpenAI and 6.6M Lumen tokens. Program total so far: $1.65 and
  19.7M.
- **The run above had the invariant gate off,** as stage 41's baseline did: the harness server
  did not set `AGENT_INVARIANT_GATE`, and the deployment turns the gate on through
  `AGENT_EXTRACTION`. A gate-on run of this branch (1 trial, `baselines/p2-turn-event-log-gate-1trial`)
  is the before for stage 43.
- **The progress rule bounds repetition, not open-ended trying.** A step is productive when one
  of its results is new, and a script that prints something different each time is always new.
  - Stage 43's gate-on run shows the case: deepseek spent 30 steps in one code run on T06 and
    counted 29 of them productive, while working through pysheds' API.
  - Counting failures as no progress would not help. Across stages 42 and 43's runs, deepseek
    had 8 streaks of two or more failed `execute_code` calls, and all 8 ended in a success.
  - Telling convergence from wandering needs more than novelty. That is open.

## Stage 43 — A number carries its unit and where it was measured {#stage-43}

*2026-10-08. Branch `claude/typed-numbers`, stacked on stage 42 (#94). DEVLOG M8.81. Phase 3 of
the eight-flaws program, flaw 1. `docs/design-review-2026-10.md` §F1 has the root cause with line
references.*

**Why.** The invariant gate decided what a declared number was by inference:
- **Is the word a unit?** Two hand-kept vocabularies, `_UNIT_ALIASES` (113 spellings) and
  `_KNOWN_UNITS` (25), which disagreed on 9 tokens. Plural `kilometres` was in one and not the
  other.
- **Was a frame measured in degrees?** Column names (`area`, `dist`, `_m`, ...), which also matched
  `pop_male` and `district_id`, plus a "reprojected" rescue and a twin-frame credit keyed on the
  same names.
- **Is a number a count?** The variable's name (`num_`, `count`, `total`).

Each piece was extended after a correct answer was flagged: `km²` (DL2531), `records` (DL3795),
`points`, `square_miles` and `schools` (2026-10-08). Stage 36's noun list broke on `schools`
within hours. The review's catalogue counts 17 class-A incidents, 8 of them fixed by a list entry.

**What changed.**

1. **`agent_runtime/units.py` parses units with pint**, under three rules, none of them a vocabulary:
   - **Grammar:** a unit token followed by a digit is an exponent (`m2`, `km2`, `mi2`),
     underscores are spaces, a hyphen between words is a product, `per` is a division, and a
     scale is allowed only in a rate's denominator.
   - **A word pint does not know names what is counted** (`schools`, `records`); inside a
     compound it is the counted factor (`person*km`).
   - **pint's own `Printer` group** (point, pixel, pica) is read as counted things, so "points"
     is not 1/72 inch.

   Anything else is unparseable: loud, never a silent pass. A plural word is a count and must be
   whole and non-negative; a singular one (`index`, `ratio`) is a named dimensionless measure,
   so NDVI declared as an `index` passes.
2. **The sandbox gate stops judging units.** It reports:
   - the declarations as written (`declared`);
   - every metric operation with the CRS of its receiver (`metric_ops`), projected ones included.
     A one-time patch on geopandas' `GeoPandasBase`, installed through an import hook so that
     runs which never import geopandas do not pay for it, records each operation with the
     user's own line;
   - the size of every frame (`frame_sizes`).

   A geographic frame is decided by the operations: a metric operation on it is a FAIL, and
   otherwise it is an input. Without a live tracker the gate says it cannot tell.
3. **`agent_runtime/declared_outputs.py` judges declarations in the agent process.**
   - **Checks:** missing unit, unparseable unit, fractional or negative counts, a count larger
     than every frame, and a length or area declared in a geographic CRS.
   - **Typed outputs** `{name, value, unit, dimension, counted, measured_in_crs, source}`, with
     `measured_in_crs` from the declaration or from the projected CRS of the operations that ran.
   - **Wiring:** `code_execution._read_checks` merges them into the verdict and puts the typed
     values on the result as `verification.outputs`.
   - **Without the unit library** (an image built without it), every declaration becomes an
     explicit unknown, never a pass.
4. **Tools that measure emit typed outputs where the number is made:** `buffer_layer`, the
   geometry measures, `inundation_at_level` and slope (`units.typed_value`, which raises on a unit
   that does not parse). The turn log records every typed output as a `fact` event, linked to
   the call that produced it, for phase 4.
5. **Deleted:** `_UNIT_ALIASES`, `_KNOWN_UNITS`, `_METRIC_COLUMN_HINTS`, `_has_metric_column`,
   `_inferred_count`, `check_declared_units`, `check_count_population` (moved agent-side), the
   reprojection rescue, the twin-frame credit, and the supervisor's match on the
   "unrecognised unit" message. A structural test fails if any of them is re-added.
   - **Kept, deliberately:** a small table for the units a CONTRACT may declare
     (`extractors/contracts.py`, our own extractor's vocabulary), now compared with the CRS axis
     by pyproj's conversion factor rather than by name.
6. **New dependency:** `pint==0.24.4`, pinned in `requirements.txt`, because `constraints.txt` is
   a verbatim freeze of the deployed image. The sandbox image does not need it. The agent image
   needs a rebuild to get it, and until then the explicit-unknown fallback above applies.

**Tests.**
- **New:** `test_typed_numbers.py` (46).
- **Rewritten:** `test_invariant_gate.py`. Its declared-output tests run the whole
  sandbox-then-agent path. 20 tests changed intent and say so in their docstrings:
  - a geographic frame alone is undecided, not FAIL;
  - `furlongs` is a length, not unknown;
  - a column name is no evidence;
  - the carried-column and chained cases pass on the operations.

  One test was deleted: the advisory-flag case for an unrecognised unit. That class no longer
  exists.
- **Adapted:** `test_regrounding_turn_record.py` and `test_supervisor_graph.py` fixtures now
  imitate the new gate's output.
- **Fail-first:** run against stage 42 with only `units.py` and `declared_outputs.py` copied in,
  28 of the new and rewritten tests fail.
- **CI's own gate step** (a 25,000-degree buffer fails, the reprojected one passes) still passes
  locally.
- **Suites:** `rag_pipeline/tests` 3837 passed, 18 skipped, 1 failed (the networkx pin);
  `tests/` 157 passed.

**Measured with the harness, twice.**

*Gate off* (stage 42 `p2-after` → this branch `p3-after`, 2 trials, 34 task trials per model):

| | deepseek-v4-flash, before → after | gpt-5.6-luna, before → after |
|---|---|---|
| correct | 24/26 → 23/26 | 26/26 → 26/26 |
| strict | 15/34 → 16/34 | 9/34 → 10/34 |
| unproductive steps | 27 → 24 | 6 → 5 |
| banners on correct answers | 0 → 0 | 1 → 4 |
| input tokens | 6.39M → 7.40M | 2.56M → 2.58M |
| cost | Lumen tokens | $0.589 → $0.599 |

With the gate off, no phase 3 code runs. That run checks only that nothing else moved.
- luna's 3 extra banners are all the LLM audit's "Grounding check", not this stage. Two flag the
  outlet coordinates the question itself gave (T06); one flags "includes private schools".
- deepseek's T09 and T10 changed in both directions, as in stage 42. They are the method-choice
  tasks.

*Gate on* (`AGENT_INVARIANT_GATE=1`, the deployment's setting through `AGENT_EXTRACTION`;
stage 42 `p2-gate` → `p3-gate`, 1 trial, 17 tasks per model). The harness now records the gate's
verdict on every code run:

| | deepseek-v4-flash, before → after | gpt-5.6-luna, before → after |
|---|---|---|
| correct | 10/13 → 10/13 | 13/13 → 13/13 |
| strict | 3/17 → 4/17 | 3/17 → 1/17 |
| code runs the gate judged | 59 → 75 | 20 → 23 |
| gate verdicts: pass / cannot determine / fail | 28 / 26 / 3 → 28 / 44 / 1 | 10 / 10 / 0 → 12 / 11 / 0 |
| non-pass verdicts in turns with a correct answer | 27 → 42 | 9 → 9 |
| banners on correct answers | 6 → 4 | 7 → 7 |
| unproductive steps | 6 → 21 | 2 → 5 |
| input tokens | 3.16M → 5.39M | 1.35M → 1.38M |
| cost | Lumen tokens | $0.312 → $0.320 |

**What this does and does not show.**

- **The models never exercised the new declaration checks.** In the 96 gate reports of the gate-on run, no
  model assigned `IGUIDE_OUTPUTS`, so the unit, count and `measured_in` checks never ran.
  - luna once *printed* `IGUIDE_OUTPUTS`, and the gate's existing message said so.
  - What did run: the operation recorder logged metric operations in 7 of the 96 reports (5
    deepseek, 2 luna), and measuring tools returned typed outputs twice, both on deepseek, which
    uses `buffer_layer` and the terrain tools.
  - This stage's effect on the reader therefore depends on phase 4, which reads typed outputs
    and tool facts, not declarations.
  - Whether models should be asked to declare outputs is a prompt question this program has not
    taken up.
- **deepseek's jump in non-pass verdicts is one task, and not this stage.**
  - T06 (DEM watershed) went from 9 code runs to 32. 27 of the 32 ended `cannot_determine` with
    the `coverage` finding, the same rate as before (9 of 9): raster work with no frame at
    module scope.
  - Without T06, deepseek's non-pass verdicts on correct answers fell, from 18 to 11.
  - The `coverage` branch of `run_checks` is unchanged by this stage.
  - No check errored and no `NameError` from a deleted helper appears in any of the 102 turns
    run on this branch.
  - The 32 runs were deepseek choosing pysheds and working through its API: 16 failures from
    `numpy.in1d`, removed in numpy 2 and still used by the sandbox's pysheds, plus wrong
    `Grid` constructors and dtype errors.
  - The same task thrashed in the baseline as well, with 32 calls and 7 unproductive steps.
- **Stage 42's progress rule did not stop T06, and this is why.**
  - The code run counted 29 of its 30 steps as productive. Its 12 failures were interleaved
    with successful scripts, each printing something new.
  - By the rule's definition (a new result), exploration is progress. So the rule bounds
    repetition, not open-ended trying; the step budget bounded this run.
  - Making failures count as no progress would be wrong on the evidence. Across all gate-on and
    gate-off runs of stages 42 and 43, deepseek had 8 streaks of two or more failed
    `execute_code` calls, and all 8 ended in a success.
  - A rule that only "a new result" counts as progress cannot tell a model converging from a
    model wandering. That is a stated limit of stage 42, not something this stage changes.
- **Spend for these runs:** gate off $0.60 OpenAI and 7.6M Lumen tokens; gate on (both stages,
  one trial each) $0.63 and 8.7M. Program total: $2.88 OpenAI and 36.0M Lumen tokens.

## Stage 44 — Facts, a number scan, one verdict {#stage-44}

*2026-10-08. Branch `claude/one-verdict`, stacked on stage 43. DEVLOG M8.82. Phase 4 of the
eight-flaws program, flaws 2 and 7. Review §F2 and §F7 have the root causes.*

**Why.**

Whether a figure in the answer was supported was decided four ways, each for one class:
- the LLM audit's "verbatim" spans, which no code checked;
- reconciliation rule (2), a substring match restricted to numbers of 3+ digits, so `21.5` was
  never seen and `997.93` matched `997`;
- stage 37's one-entry routing list (`_UNPRODUCIBLE_CAPABILITIES`);
- stage 39's travel-figure scan.

The next class shipped until someone wrote a rule. The open case was "~998 sq mi" in 3 of 4
replays.

Thirteen post-processing steps appended their own banners, none seeing the others' verdicts.
"Could not check" was loud in the gate (COULD NOT VERIFY) and silent in the audit (a failed
audit returned severity `unknown` and raised nothing).

The gate's verdict was a union over every run in the turn. Live, 2026-10-08 21:34 UTC
(`sess-07bc717f`, trace `…:0af26be5b3f8`, the first turn after `40356bd` was deployed): a correct
23-school answer showed COULD NOT VERIFY, and all three findings came from side runs: an
`os.listdir`, a lookup that matched 0 rows, and a failed first attempt. The run that produced the
numbers raised none.

**What changed.**

1. **`agent_runtime/facts.py`.** The turn's fact set:
   - the typed facts tools reported (stage 43);
   - every number in a tool result, with the unit written beside it;
   - the user's question, the retrieved evidence, and earlier turns' records.

   `resolve` matches each figure the answer states to a recorded number:
   - across units (pint), so `998 square miles` resolves to `2584.62 km²`;
   - within the precision shown, so `2,585` resolves to 2,584.62 and `about 340` to 343.7,
     since trailing zeros are rounding.

   What is not a claim:
   - identifiers (`EPSG:26916`, `GEOID 17019`: a number after an all-caps label), years, list
     markers, code and links;
   - small whole numbers without a unit.

   A bare recorded number grounds a unit-bearing figure only when it is distinctive (≥100) or its
   context names that dimension, so `"n": 5` is not evidence for "a 5-hour drive".
2. **The writer is shown the typed facts,** with units and measurement CRS, in the synthesis note.
3. **The number scan replaces the four rules.**
   - A figure that resolves nowhere goes to the producer check (stage 42) with its sentence.
   - If no bound tool produces it, the clause holding it is cut, whatever it is about. One
     general note says so.
   - If one does, the work goes back once (the existing re-grounding pass). What remains is
     reported as not checked.
   - Stage 37's routing list, stage 39's travel scan, `_remove_unproducible_claims` and
     `_audit_without` are deleted.
4. **The audit judges only what is not a number.** A claim that states a figure is the scan's;
   the audit's sampled verdict on it is not used. A failed audit is "not checked", never clean.
5. **`agent_runtime/verdict.py`: one finding type, one policy, one banner.**
   - Every producer contributes `Finding`s: the gate, the audit, the number scan, artifact
     corrections, and unresolved peer failures.
   - `synthesize_node` renders them once, after peer failures are known: ⚠️ when something is a
     problem, ℹ️ "Not everything here could be checked. Unchecked is not the same as wrong" when
     something was not checked, and nothing when every check passed.
   - At most six lines, the rest counted.
   - `_apply_grounding_caveat`, `_peer_failure_note` and `_correct_artifact_claims` now render
     through it. Their old banners (COULD NOT VERIFY, Grounding check, Partial answer,
     Correction) are gone.
   - The verdict travels on the state as `verdict: {status, findings, numbers}`, with each stated
     figure's fact id.
6. **The gate speaks for the code runs the answer uses:** runs a stated figure resolves to, or
   runs that produced a file or layer.
   - When no stated figure came from code (a qualitative answer), the runs that succeeded count.
   - When the answer states figures that resolve nowhere, every run counts, because the gate
     cannot tell which matter.
   - A failed attempt that a later run superseded never counts (stage 42).

**Tests.**
- **New:** `test_number_scan_and_verdict.py` (24). Against stage 43 with only `facts.py` and
  `verdict.py` copied in, the 7 graph-behaviour tests fail. The 17 that pass test the new modules
  themselves.
- **Rewritten:** the routing-figure scan tests now run the general pass with a scripted producer
  model. The two routing-classifier parametrised tests are deleted with the classifier. Banner
  assertions in 7 files moved to the new wording.
- **Suites:** `rag_pipeline/tests` 3849 passed, 18 skipped, 1 failed (the networkx pin); `tests/`
  157 passed.

**Measured with the harness, on one model.** By the user's budget decision, phases 4 and 5 ran on
deepseek-v4-flash only, gate on, 1 trial, 17 tasks. The cross-model claim for this stage rests
on the tests above and on gpt-5.6-luna's results up to stage 43. Stage 43's gate-on run
(`p3-gate`) → this stage's first run (`p4-gate`):

| deepseek-v4-flash | before → after |
|---|---|
| correct | 10/13 → 11/13 |
| refused gracefully | 3/4 → 4/4 |
| strict | 4/17 → 1/17 |
| correct answers with a banner | 4 → 10 |
| unproductive steps | 21 → 20 |
| input tokens | 5.39M → 5.29M |

`banners_total` counts banner lines, and this stage renders at most one banner per answer, so it
falls by construction and is not reported. "Correct answers with a banner" counts answers.

**The first run regressed on what this stage is for, and the records say why.** Reading all 10
banners and replaying the number scan offline over every recorded answer (136 answers across
`p3-gate`, `p3-after`, `p4-gate` and `p5-gate`, no model calls) found six defects. None was a
class of claim; each was a reading error that a single list entry would have hidden.

1. **A compass letter was read as a unit.** pint reads `N` as newtons and `W` as watts. The
   question's "0.1281 W" therefore failed to ground the answer's "0.1281° W", and the sentence
   holding the question's own coordinates was cut (T01, T02).
   - **Fix:** a hemisphere letter after a number is read as a sign, so 117.5993°W equals a
     recorded -117.599333 and does not equal 117.5993°E.
   - **Also:** the question's own numbers ground a figure whatever unit the answer writes.
2. **A recorded number was labelled by the first 60 characters of its whole output, not by the
   words beside it.** "area hectares: 24.0" and `"watershed_area_km2": 16.2` never saw their own
   unit names.
   - **Fix:** the label is the 48 characters before the number, and a snake_case suffix
     (`distance_m`) counts.
   - **Fix:** the "small numbers coincide" guard now counts the digits a figure shows (three or
     more ground it) instead of the magnitude (100 or more).
3. **A unit was read across a line break.** `382254.14\nC2,C3 ...` gave the number the unit `C2`
   (coulomb squared). A test written for the next fix found it.
4. **Arithmetic on stated figures resolved nowhere and was cut.** Examples: "wins by 36,626
   person-km" (418,880 − 382,254) and "all 28 pairs" (C(8,2)). The producer check answered
   NONE although `execute_code` was bound.
   - **Fix: one sum or difference of two figures the answer itself grounded resolves,** for a
     figure shown to three or more significant digits.
   - **Ratios and products were tried and dropped.** Audited over the replay, they matched mostly
     by coincidence: "9 at p < 0.01" came out as 1.96 ÷ 0.2252, "0.3°" as 118 ÷ 470, "10 m" as
     9975 ÷ 900. With sums and differences, every resolution in the replay is genuine or a
     rounding of the true figure ("~2,584 km²" for 2,584.62).
   - **Fix:** the producer prompt now says what NONE means: data no tool here can obtain. A
     computation on values already present is produced by any tool that computes.
5. **"Nothing in this run was geospatial" was reported as "not checked"** (T02, T03, T04).
   `not_applicable` means the gate had nothing to apply its checks to, and the number scan still
   holds the figures to the record. It is no longer a finding. `coverage` (geospatial work the
   gate could not reach) still is.
6. **One unresolved figure widened the gate's scope to every run,** so side runs spoke again.
   Scope is now always the runs the answer's figures resolve to, including a derived figure's
   operands, plus runs that produced a file or layer. A notes-only banner also lacked a heading.

The ⚠️ heading now reads "A check found a problem". A gate failure is about the work behind the
answer, not necessarily about something the answer states. That is T01's case: the run the answer
used also printed an exploratory `gdf.geometry.area` in degrees, and scoping by run cannot
separate two lines of one script.

**Offline evidence for the fixes.** The share of figures in correct answers that resolve
nowhere, on answers this stage never touched:

| corpus | before the fixes | after |
|---|---|---|
| `p3-gate` (both models, gate on) | 37 / 325 (11.4%) | 10 / 316 (3.2%) |
| `p3-after` (both models, 2 trials) | 97 / 824 (11.8%) | 37 / 804 (4.6%) |

The claim count falls slightly because glued designations ("16N") are no longer claims. What
remains is mostly figures the model computed in its head ("28 pairs", percentages, a 2.5× ratio)
and so honestly unrecorded, plus English words pint knows as units ("20 are", "9 at",
"0.53 in 2020").

**Tests for the fixes:** 11 new tests (13 cases) in `test_number_scan_and_verdict.py`; 9 cases
fail on the first version. Suites after the fixes: `rag_pipeline/tests` 3860 passed, 18 skipped, 1 failed
(the networkx pin); `tests/` 157 passed.

**Confirmation run of the fixed stage** (the user approved it, 2026-10-09). This ran on stage 45's
tip, which carries these fixes: deepseek-v4-flash, gate on, 1 trial, the 16 tasks other than T06
(`p5-fixed-gate`). The same 16 tasks in each run:

| deepseek-v4-flash, 16 tasks | stage 43 | stage 44 first version | stage 45 on that | **fixed** |
|---|---|---|---|---|
| correct | 9/12 | 10/12 | 12/12 | 11/12 |
| correct answers with a banner | 3 | 9 | 8 | **5** |
| strict | 4/16 | 1/16 | 2/16 | 5/16 |
| unproductive steps | 6 | 9 | 6 | 6 |

The five banners on correct answers, read one by one:
- **Three are the gate's `coverage` finding** on raster work it could not reach (T07, T08, T11).
  Stage 43 showed the same three, as COULD NOT VERIFY. They are accurate: nothing checked those
  numbers.
- **One cut a remembered figure** (T01). The answer added "the official Census figure of
  approximately 997.5 sq mi (≈ 2,583.5 km²)", which nothing in the turn recorded, and it was cut
  with a note. That is what the cut is for.
- **One cut a correct sum** (T10). "Total sill 0.64" is the nugget 0.05 plus the partial sill
  0.59. The figure shows two significant digits, so the derivation rule does not try it, and the
  producer check answered NONE despite the reworded prompt. This is the residual: a short derived
  figure can still be cut. The answer stayed correct, because the scored values were untouched.

**Spend:** this run used 3.20M Lumen tokens. Program total: $2.88 OpenAI, 49.1M Lumen.

**Not fixed here.**
- The gate's `all_nan` check fails a join whose OpenStreetMap attribute columns are sparse
  (`old_operator`, `wikidata`), which is a sandbox heuristic.
- English words read as units.
- An exploratory measurement inside the run the answer used.
- A derived figure shown to fewer than three significant digits can still be cut (T10's "0.64").

**Spend:** `p4-gate` 5.41M Lumen tokens, no OpenAI. Program total: $2.88 OpenAI, 45.9M Lumen
(with stage 45's run).

## Stage 45 — Every source catalogued, every answer naming its sources {#stage-45}

*2026-10-08. Branch `claude/source-catalog`, stacked on stage 44. DEVLOG M8.83. Phase 5 of the
eight-flaws program, flaw 6. Review §F6 has the root cause.*

**Why.**

- **Sources were chosen blind.** The model chose a source by reading tool descriptions, and
  nothing recorded what each source includes or leaves out. Live, 2026-10-08 19:42 UTC: "18
  schools within 1 mile" came from the Chicago Public Schools file, while OpenStreetMap has 31,
  and the answer did not say which source it used.
- **`source` meant four things across tools,** and naming a source was enforced in one place:
  stage 38's `_with_feature_source`, for two tool families and only lists of three or more rows.
- **Naming depended on the model.** Stage 41's baseline measured answers naming their source on
  33 of 50 runs (deepseek-v4-flash) and 18 of 51 (gpt-5.6-luna). Whether a user learns where a
  number came from was model habit.

**What changed.**

1. **`agent_runtime/source_catalog.py`**, one entry per source the agent reaches: TIGERweb,
   OpenStreetMap via Overpass, Nominatim, 3DEP, the rs-embed service, the Chicago Data Portal,
   Census and USGS data services, the platform knowledge base, and the web.
   - Each declares `covers`, `excludes`, `extent` and `licence`, the tools that read it, and the
     hosts it is fetched from.
   - It is a list, as the review says: of sources, which change in months, not of words, which
     change with every query.
   - Two structural tests guard it: every host `fetch_public_data` may fetch from has an entry
     (`tnmaccess.nationalmap.gov` did not), and no tool belongs to two sources.
2. **Selection by declared coverage.**
   - Every peer step's brief (stage 42's system-message block) lists what each source covers and
     leaves out. That is a capability statement, not a rule: a count from a city's school file
     and a count from OpenStreetMap answer different questions.
   - `dem_for_region` refuses a region outside 3DEP's declared extent before fetching. The
     all-NoData check stays behind it.
3. **The answer names its sources from the record, always.**
   - `_with_sources` renders a Sources line from the results the answer used: those its figures
     resolved to (stage 44's links), those that delivered a layer, and otherwise every successful
     data result.
   - Each source is named with what it leaves out and its licence.
   - A dataset staged from a URL keeps stage 38's search-title naming.
   - Uploads are named by filename.
   - A failed result, a repeat note, a web or knowledge-base search that only found a dataset,
     and an agent's own output are not sources.
   - This replaces `_with_feature_source`, `_source_entries` and `_feature_sources`.

**Tests.**
- **New:** `test_source_catalog.py` (10).
- **Rewritten:** `test_answer_names_its_source.py` (10) for the new rule. The two tests that held
  "an answer that already names its source, or prose without a list, gets no line" changed
  intent: the line is now always rendered, because the prose is the model's and the line is the
  record's.
- **Suites:** `rag_pipeline/tests` 3858 passed, 18 skipped, 1 failed (the networkx pin); `tests/`
  157 passed. After the fix below: 3872 passed, the same one failed, and `tests/` 157 passed.

**Measured with the harness, on one model.** Run on deepseek-v4-flash only (the user's budget
decision), gate on, 1 trial, 17 tasks. Both runs below carry stage 44's first version, so the
difference is this stage. Stage 44 (`p4-gate`) → this stage (`p5-gate`):

| deepseek-v4-flash | before → after |
|---|---|
| answer names a source the task's data came from | 12/17 → 17/17 |
| answers carrying a Sources line | 0/17 → 15/17 |
| correct | 11/13 → 13/13 |
| refused gracefully | 4/4 → 3/4 |
| unproductive steps | 20 → 11 |
| input tokens | 5.29M → 4.39M |

- **The source is now the record's, not the model's habit.** 15 of 17 answers carry a line
  naming every source they used, with what it leaves out. Uploads appear as "schools.geojson
  (your upload)", and catalogued services carry their coverage.
  - Example: "OpenStreetMap (via Overpass), which leaves out whatever volunteers have not mapped
    ... (ODbL)".
  - Stage 41's baseline named a source on 33 of 50 deepseek runs and on 18 of 51 luna runs.
- **The two answers without a line,** T11 and U02, read their uploads only through
  `execute_code`. Its arguments reach the graph as a string, so `input_files` was never seen.
  - Fixed after the run: string arguments are parsed, and a code run's own `input_files`
    (with filenames) name the upload.
  - A file the store records as the agent's own output is still never a source.
  - 2 of the 3 new test cases fail before the fix.
  - Both answers named their file in prose anyway, which is why the score is 17/17.
- **The changes in correctness and steps are trial variance:** T09 and T10, the method-choice
  tasks, both went BAD → OK. This stage changes no tool and no route.
- **Not measured on gpt-5.6-luna,** whose baseline habit (18/51) is what this stage exists for. The
  line is rendered from the tool record whatever the model writes, and the tests hold that. A
  live check on a second model has not been run.
- **Spend:** `p5-gate` 4.49M Lumen tokens, no OpenAI. Program total: $2.88 OpenAI, 45.9M Lumen.
- **Confirmation run of the fixed tip** (`p5-fixed-gate`, 2026-10-09). This includes stage 44's
  fixes and the code-only-upload fix. deepseek-v4-flash, gate on, 1 trial, 16 tasks (all but T06):
  - a source the task's data came from is named on **16/16** answers (stage 43, same tasks:
    10/16);
  - **15/16** carry the rendered Sources line, among them T11, which read its uploads only through
    `execute_code` and had no line before the fix;
  - the one without a line, U01, is an unsolvable task: it refused after inspecting its upload,
    and the file inspector takes the upload's id as `path`, an argument name the code did not
    read. Fixed after the run: any argument value that is a file id counts as an input, whatever
    the tool calls it, and the result's own `filename` names it. A new test fails before the fix.
    Suites after it: `rag_pipeline/tests` 3873 passed, 18 skipped, 1 failed (the networkx pin);
    `tests/` 157 passed;
  - correct 11/12. Stage 44 has the verdict side of this run.
  - Spend: 3.20M Lumen tokens. Program total: $2.88 OpenAI, 49.1M Lumen.

**Not done.**
- The source does not yet travel on the `map_layer` event itself; it travels on the typed facts
  (stage 43) and in the answer.
- Selection among sources is still the model's, now informed. No code picks one source over
  another.

---

## Stage 46 — A banner only when a check found something {#stage-46}

*2026-10-09. Branch `claude/banner-policy`, stacked on stage 45. DEVLOG M8.84. Follows the
review of the eight-flaws program against the harness archive and the live browser sweep.*

**Why.**

- **The banner rarely meant the answer was wrong.** Across 437 scored turns in the harness
  archive (every phase, both models, plus the live sweep of 2026-10-09):
  - a banner landed on 98 correct answers and 9 wrong ones, so it marked a wrong answer 8% of
    the time;
  - it caught 9 of the 39 wrong answers.
- **By kind, in the stack's own runs** (`p4-gate`, `p5-gate`, `p5-fixed-gate`, 50 turns with a
  recorded verdict):

  | check | kind | on correct | on wrong |
  |---|---|---|---|
  | gate | unverifiable (coverage, nothing applicable) | 22 | 0 |
  | number scan | unverifiable (figure in no record) | 3 | 0 |
  | number scan | note (statements cut) | 22 | 1 |
  | gate | problem | 3 | 0 |

  Two of the three gate problems were `all_nan` on T02L, where OpenStreetMap's optional tags
  (`old_operator`, `wikidata`) were empty on a join that had matched every school.
- **Most cuts removed correct text.** Of the 49 statements the number scan cut in those runs,
  19 begin in the middle of a number: pieces of sentences split at a decimal point. The sentence start
  was the last `.` of any kind, so "1,609.344 m … 41.8827° N" became "344 meters) … 8827° N",
  which resolved to nothing and was cut. In `p5-gate` T02 that removed the headline, "**20
  schools** are within 1 mile of the site at 41.8827° N, 87.6233° W", leaving the heading "How
  many schools are within 1 mile of the site?" over nothing. The rest:
  - unit conversions of grounded figures ("≈ 3.43 minutes (0.0571 hours, ~206 seconds)");
  - a short sum ("total sill 0.64", the nugget 0.05 plus the partial sill 0.59);
  - an answer restating its own bounding box, whose numbers sat inside a JSON list and were
    never recorded.

  Only one cut in `p5-fixed-gate` was the kind the cut exists for: T01's recalled "997.5 sq mi
  (≈ 2,583.5 km²)".

**What changed.**

1. **`verdict.render` prints only what changes how to read the answer** (`verdict.shown`): a
   problem, or a peer that failed (headed "This answer may be incomplete"). A cut gets one plain
   italic line with the full count, because the reader is owed knowing text was removed. Every
   "not checked" finding and every note stays in `verdict.findings` and `verdict.status`, which
   the client and the trace receive; it is no longer printed.
2. **A sentence ends at a terminator followed by whitespace, or a line break**
   (`facts._SENTENCE_END_RE`), not at any `.`.
3. **A figure that restates a grounded figure in another unit resolves**
   (`facts._resolve_conversions`). The operand is the figure as shown, so its rounding widens the
   tolerance: 3.43 min is 0.05717 h ± 0.00015 h. A recalled "997.5 sq mi" against a grounded
   2,584.62 km² is 997.93 sq mi, 0.43 away, and stays unresolved.
4. **A sum or difference shown to two significant digits resolves when both operands are stated
   in its own sentence** (`_DERIVED_LOCAL_MIN_SIGNIFICANT`). Three or more digits may combine any
   two grounded figures, as before; ratios and products stay excluded.
5. **Numbers inside a JSON list are recorded**, labelled with the list's key
   (`facts._walk_strings`): `"region_bbox": [-87.65221, 41.855, …]`.
6. **The gate's `all_nan` fails a join only when nothing matched** (`_join_matched_rows`):
   `index_right` or `index_left` present and entirely null. A join that matched rows with an
   all-null attribute column passes, with the columns named. A merge with `_left`/`_right`
   suffixes and no index column still fails as before.
7. **Two offline tools.** `gis_harness/replay_number_scan.py` re-runs the scan over recorded
   answers with no model calls. `gis_harness/banner_calibration.py` counts each check's findings on
   correct and wrong answers, and the banners each policy would print.

**Measured, offline.**

Replay over answers the scan never touched (the 23cfd02 runs and the live sweep, 1,226 stated
figures):

| | before | after |
|---|---|---|
| figures in a sentence that starts inside a number | 335 | 0 |
| unresolved figures (cut or listed as not checked) | 60 | 55 |

The unresolved figures that remain are mostly the classes the scan is for or deliberately does
not try: a ratio ("2.5× the next zone"), a count or a combinatoric ("all 28 pairs"), aftershock
times no tool result held (live T12), and figures whose operands were themselves unrecorded.

Calibration over the stack's 50 recorded verdicts (`p4-gate`, `p5-gate`, `p5-fixed-gate`):

| answers carrying a banner | correct (47) | wrong (3) |
|---|---|---|
| every finding printed (stage 44) | 33 | 1 |
| problems and failed peers (stage 46) | 3 | 0 |

Two of the remaining three are the `all_nan` finding item 6 removes at the source; the recorded
verdicts predate it, so the replay cannot show that. The one wrong answer that had a banner keeps
a quiet "statement left out" line and loses the banner.

**What this gives up.** A wrong answer is no more likely to be caught than before; it is now
marked less often (0 of 3 in these runs, against 1 of 3). The 30 wrong answers in the archive
that carried no banner include method errors the verdict cannot see: kriging with the nugget on
the diagonal (T10 live), the hot-spot method (T09), substituted data (U01). Nothing in the verdict checks a method. That
is the next step, not this one: recompute a headline number from the artifact the run wrote, and
re-run standard operations (kriging, IDW, Moran's I and Gi*, slope, shortest path) with a
reference library from the turn's own inputs, and print a problem only on disagreement.

Suites: `rag_pipeline/tests` 3882 passed, 19 skipped, 1 failed (the networkx pin, failing on
stage 45 too); `tests/` 158 passed. Changed tests assert the finding in the verdict payload where
they used to assert the printed caveat.

**Not done.**
- The map UI does not show the verdict payload yet, so "not checked" is visible only in the
  trace and the API response.
- No live run of this stage. It changes no tool and no route; the replay and calibration above
  are offline over recorded turns.


## Stage 47 — A projected raster is measured in metres and drawn where it is {#stage-47}

*2026-10-09. Branch `claude/terrain-projected-rasters`, from `prototype` at `23cfd02`. Open PRs
and worktrees claim stages 41–46, so 47 is the next free number. Revises S7.8, whose rule
"never read the CRS" this stage replaces.*

GIS task T06 (slope and watershed from an uploaded 30 m DEM in EPSG:32616) was run live on prod
`23cfd02`. The answer was right only because the agent computed slope in its own code. The tool's
layer was invisible:

- `_open_raster` read `src.transform` and never `src.crs`, on S7.8's reasoning that every raster
  here is dem_for_region's EPSG:4326 and that reading a CRS fails under the deployed PROJ. A UTM
  grid was therefore measured as degrees: `ground_resolution_m` 3,339,600, and slope about 5e-5°.
- The layer's "lon/lat" bounds were `[390000, 4434000, 394500, 4440000]`. It was listed on the map
  and drew nowhere.
- The slope GeoTIFF was stamped EPSG:4326 over those same UTM numbers, so every later reader
  misplaced it too.
- `add_raster_layer` failed with *"CRS is invalid: None"* on a plain WGS84 GeoTIFF. The agent
  retried with explicit bounds, took 107 steps to redraw the slope correctly, and left six layers.

### Stage S47.1 The PROJ repair went stale

S7.8 repairs PROJ in-process: it points rasterio at its bundled `proj.db` without touching
`PROJ_LIB`, because the QGIS worker inherits the environment. The repair ran once, and a flag
stopped it running again. Probed inside the deployed `agent-api` container:

| step | `CRS.from_epsg(4326)` |
|---|---|
| process start (`PROJ_LIB=/usr/share/proj`, layout minor 5) | fails |
| after the repair, main thread | works |
| fresh threads afterwards (4 of them) | work |
| a thread that opens `rasterio.Env()` | failed inside the Env in one probe, worked in another |
| in that second probe, the NEXT fresh thread | **fails**, and so does `transform_bounds` there |
| the same sequence, the fresh thread repairing again itself (S47.4) | works |

The agent runs tools on worker threads. Once one of them had opened an Env, `_wgs84()` could return
None for good, and `src.crs != None` raises *"CRS is invalid: None"*. `_ensure_proj()` now probes
on every call and repairs whenever the probe fails. `_wgs84()` goes through it, and so does every
raster read.

### Stage S47.2 One reader for every terrain tool

`_open_raster` now returns a `_Grid`: the values, the native transform and bounds, the CRS, the
lon/lat bounds, and the ground size of one pixel in each axis. `terrain_derivative`,
`inundation_at_level` and `zonal_stats_for_raster` use it, and so does `add_raster_layer`'s
GeoTIFF path, through `drapable_geotiff`.

- **Geographic CRS**, or **no CRS with bounds inside ±180/±90**: measured as before. This keeps
  dem_for_region's rasters, and the case where PROJ cannot be repaired at all, working with no
  PROJ dependency.
- **Projected CRS**: one pixel's step along a row and down a column, taken at the grid's centre,
  is carried to lon/lat and measured with the WGS84 ellipsoid's local radii. On T06 that gives
  30.01 m, which is UTM's own scale error. Web Mercator gets 30 × cos 40° = 22.98 m, not 30, and a
  grid in feet gets metres. Using the CRS's linear unit alone would be wrong in both cases.
  Bounds go through `transform_bounds`, densified to 21 points per edge.
- **No CRS, and coordinates that cannot be degrees**: refused, with a hint to assign the CRS.
  Guessing is what produced the original failure.

Outputs follow the grid. A derived GeoTIFF is written in the source's CRS. A layer from a
projected grid is warped to EPSG:4326 with nearest-neighbour resampling, because blending two
slopes invents a third, and it is placed by the warped grid's own bounds. Unwarped, UTM grid
north is turned about 0.8° from true north at T06. In the test, a 3×3 hole near the NE corner
drew 73.6 m from where it is when unwarped, and 4.8 m when warped. `zonal_stats_for_raster`
reprojects the polygons onto the raster's CRS rather than the raster onto the polygons'. Its
coverage ratio stays a ratio of two areas in the raster's own units. Results add `crs`,
`native_bounds` and `pixel_size_native` for a projected grid. `region_bbox` is always lon/lat.

### Stage S47.3 Aspect and hillshade pointed the wrong way

The UTM aspect test failed for a reason unrelated to the CRS. Aspect was `atan2(dz_dy, -dz_dx)`,
a maths angle from east with the north gradient's sign reversed. Every direction was wrong:
ground rising east (facing west, 270) came out 180, and ground rising north (facing south, 180)
came out 90. Only flat ground had a test. Aspect is now `atan2(-dz_dx, -dz_dy)`, the bearing of
the downslope direction. Hillshade's aspect had the same sign error, so its light came from the
mirror image of `azimuth`. A separate commit.

### Stage S47.4 Measurements

T06's own `dem.tif`, through the tools on a worker thread, after a `rasterio.Env` on another
thread. Run in the deployed `agent-api` container (overlay under `/tmp`, removed afterwards,
nothing under `/app` written), with the deployed code and with this branch:

| | deployed `23cfd02` | this branch |
|---|---|---|
| PROJ usable in a fresh thread | no | yes |
| slope `ground_resolution_m` | 3,339,600 | 30.01 |
| slope max / mean | 0.0° / 0.0° | 5.82° / 5.79° |
| slope layer bounds | 390000, 4434000, 394500, 4440000 | −88.2906, 40.0491, −88.2369, 40.1037 |
| inundation `region_km2` | 332,243,445,600 | 27.01 (150 × 200 px × 30 m = 27.00) |
| `add_raster_layer`, WGS84 GeoTIFF | *"CRS is invalid: None"* | ok |
| `add_raster_layer`, the UTM DEM | *"CRS is invalid: None"* | ok, same bounds as the slope |

The slope layer's bounds equal those the agent computed for itself in the live run. Its own
slope mean, 5.75°, differs from the tool's 5.79° only in edge handling.

Tests: `test_terrain_projected_rasters.py` (12) and 6 new cases in
`test_terrain_derivative_and_inundation.py`.

- A synthetic copy of the T06 grid: slope against the hand value atan(15/30) = 26.565°, aspect
  270°, flooded area 13.5 of 27 km², Web Mercator ground metres, layer and `region_bbox` at the
  live run's lon/lat, the derived GeoTIFF keeping EPSG:32616, and the corner-hole placement
  above.
- `add_raster_layer` without bounds, and lon/lat zones on the UTM grid.
- The no-CRS refusal.
- A second PROJ break, simulated through the probe.
- The deployed condition itself: a subprocess points rasterio at a copy of `proj.db` with
  `DATABASE.LAYOUT.VERSION.MINOR` set to 5 and runs `terrain_derivative` on a worker thread. A
  fresh process is needed because PROJ caches the database, and once a process has repaired the
  break it cannot be re-created there.

On `23cfd02`, 17 of the 18 fail. The one that passes is `add_raster_layer`'s bounds, on a Mac
whose PROJ is healthy; in the deployed container that call failed. Results:

- Mac: 3786 passed, 19 skipped, and 1 failure, the networkx-pin contract test, which fails on
  `23cfd02` too (the Mac has 3.4.2).
- Inside the deployed container, the terrain, raster-routing, zonal, DEM, layer-identity and
  zonal-to-fit suites: 123 passed.

### Stage S47.5 What this stage does not fix

- **A broken layer cannot be removed.** The client replaces a layer whose `id` matches, but a
  corrected result gets a new id, because its inputs differ. So it is added beside the broken one,
  and nothing lets the agent take a layer off the map. Discussed separately, not built here.
- **Elevation is assumed to be metres.** A state-plane DEM in feet with feet elevations is
  measured in ground metres and still gets a slope 3.28× too steep. The docstring says so; there
  is no `z_factor`.
- **Aspect on a projected grid is from grid north**, within a degree or two of true north inside
  a UTM zone.
- **Rotated or sheared transforms** (b, d ≠ 0) are still measured as if north-up, as before.
- **dem_for_region is unchanged.** It still fetches EPSG:4326 from 3DEP. Only the readers of a
  stored raster changed.
- **Not deployed.**

## Stage 48 — Measured numbers reach the gate without being declared {#stage-48}

*2026-10-09. Branch `claude/undeclared-measurements`, stacked on stage 46 (#98). DEVLOG M8.86.
Stage 47 is #100's. Follows the stage 43 finding that no model declared `IGUIDE_OUTPUTS` in 96
gate reports.*

**Why.** The gate's unit and CRS checks (stage 43, `agent_runtime/declared_outputs.py`) ran
only on numbers a script assigned to `IGUIDE_OUTPUTS`. Whether a number got checked depended on
the model's habits, the dependence the design programme set out to remove. The record has more
to it than stage 43 said:

| runs | tool description asks for `IGUIDE_OUTPUTS` | gate reports | with a declaration |
|---|---|---|---|
| every phase run (`p2-gate` … `p5-fixed-gate`, `mac-`/`deployed-23cfd02-gate`), both models | no: `AGENT_EXTRACTION` was off | 499 | 0 (one luna run printed it instead of assigning it) |
| `stack-live-cases` (deepseek, `AGENT_EXTRACTION=1` as on the VM) | yes | 117 | 48 |

So the "0 of 96" was the harness's toolset, the gap #99 found, and the request works for
deepseek when it is there. It still leaves 59% of runs undeclared. A gate that checks a number
only when the model declares it depends on the model either way.

**The candidates**, judged by what generalises across models and what it costs:

| route | across models | gives | cost | taken |
|---|---|---|---|---|
| parse what the run PRINTS with a unit | depends on print style: deepseek writes "2,586.01 km²", luna `area_km2=2586.0` or a bare tuple | value, unit | agent side only: a regex and pint over stdout | yes |
| module-level numeric bindings and frame columns after the run | a bare number has no unit, and reading one from a name is what stage 43 deleted; work inside a function leaves module scope empty (A3) | value | small | no |
| wrap the MEASURING CALLS (`.area`, `.length`, `.distance`) | independent of the model's print style, for geopandas | value, unit (from the CRS), CRS | one numpy pass per call; the calls were already wrapped for the CRS (stage 43) | yes, linked to the first |

A model can quote only a number it has seen, and it sees only what the run prints, so the
printed channel covers every model's numbers. The measuring calls add what printing cannot:
where a figure was measured.

**What changed.**

1. **The metric-op recorder keeps what the call returned** (`sandbox_verify._summarise`): count,
   sum, min, max, mean, and the values when there are 64 or fewer, for `area`, `length`,
   `distance` and `hausdorff_distance`, plus the CRS's linear unit and its metres-per-unit
   (pyproj's `axis_info`). The values stay in `checks.json`; the `metric_ops` the model sees
   drop them.
2. **`agent_runtime/measured_outputs.py` types what was printed.** A number counts when a unit
   pint parses stands after it ("16.2 km²", "382254.14 person-km"), or when a length or area unit
   ends its label: bracketed ("Area (km²): 16.2"), the last word of a label joined to a word
   ("area_km2=", "Watershed area km2:", `"distance_m": 412.5`), or a snake_case key printed
   beside its value (`print('area_ha', x)`). The word before has to be letters, so a parameter
   is not read as the unit of the result after it ("within_1_mile: 19", "within 25 km: 673").
   Only lengths and areas are read from labels, because "min=0" is a minimum and "C2:" a site.
   No name decides what a number is; pint decides what the unit is.
3. **A printed length or area that equals a recorded measurement inherits its CRS.** The match is
   by value after unit conversion, within the digits printed, and only for figures shown to three
   or more significant digits. Two checks follow:
   - `measured_in` FAILS a figure measured in a geographic CRS. It names the printed figure; the
     op-level `projected_crs` failure names the line.
   - `printed_unit` FAILS a figure that equals the measurement only if the CRS's unit is read as
     metres. EPSG:3435 is in US survey feet: ft² ÷ 1e6 printed as "km²" is 10.76 times too large,
     and nothing in a frame shows it.
4. **Typed values travel back as `verification.outputs`**, at most 16 per run, linked figures
   first. They become typed facts in the turn log, so the number scan (stage 44) resolves an
   answer's figure to a typed fact that carries its CRS. A measurement nobody printed with a
   unit is still typed (`source: "measured"`), in metres.
5. **The declared-count checks are not run on printed numbers.** They judge a model's claim about
   a count. "108785 people" printed by a run is a sum, and "Mean: 4.5 schools" a mean; both would
   fail correct runs. The number scan already holds an answer's counts to what the run printed.
6. **The `IGUIDE_OUTPUTS` request in the tool description is unchanged.** It is the only way to
   range-check a number, and it works for deepseek when present.
7. **`gis_harness/typed_coverage.py`** measures all of this over an archive. `--reexec`
   re-runs every recorded call through the current prologue in `iguide-codeexec:latest`, with no
   network, against the task's regenerated data. It reads the code from the CALL events, because
   the recorded result's `code` has its whitespace collapsed.

**Measured.**

- **Archive, correct answers only** (`python -m gis_harness.typed_coverage
  gis_harness_runs_archive`, 304 turns, without this stage's own run):

  | model | figures | typed today | typed from print | lengths and areas | typed from print |
  |---|---|---|---|---|---|
  | deepseek-v4-flash | 4,198 | 19 | 1,162 (28%) | 1,218 | 732 (60%) |
  | gpt-5.6-luna | 1,061 | 0 | 110 (10%) | 286 | 100 (35%) |

  "Typed today" is tool `outputs` (`terrain_derivative`, `inundation_at_level`) and the two
  `extraction-smoke` turns' declarations. Many untyped figures are parameters restated from the
  question ("10 m", "1 mile"), which the question already grounds.
- **Re-executed** (`--reexec`): 853 calls from 282 turns. 851 wrote a report, and 601 reproduced
  the recorded stdout's numbers (the rest read fetched TIGER or OpenStreetMap files). A measuring
  call returned values in 20 of them: T02 distances, T04 lengths, one T06 area. 34 answer figures
  inherit a CRS that way, 27 for deepseek and 7 for luna. Most lengths and areas in these tasks
  are pixel counts on rasters (T06, T07, T08, T11), a haversine written by hand, or a
  `pyproj.Transformer` and arithmetic, and no geopandas call measures them. **Neither new check
  fired on any of the 851 reports**, all from correct answers.
- **With the request in the description** (`stack-live-cases`, 227 figures): declarations type
  77, the printed route types 74, and together they type 116. Printing adds 39 to what was
  declared.
- **Gate-on harness run** `undeclared-b24495a4` (deepseek-v4-flash, the 16 tasks of
  `p5-fixed-gate`, `AGENT_EXTRACTION` off as there, one trial):

  | | `p5-fixed-gate` | `undeclared-b24495a4` |
  |---|---|---|
  | correct | 11/12 | 10/12 |
  | strict | 5/16 | 9/16 |
  | banners on correct answers | 5 | 0 |
  | answer figures resolved to a typed fact | 0 of 298 | 88 of 334 |
  | typed outputs in gate reports (with a CRS) | 0 | 143 (7) |
  | `measured_in` / `printed_unit` failures | — | 0 |

  T10 missed the kriging value (295.1 against 309.5, the nugget put on the diagonal), the same
  method error `stack-live-cases` made; no new finding was in that turn. The one banner, on U04's
  fabricated answer, is the op-level `projected_crs` failure for `gdf.geometry.distance(...)` on
  EPSG:4326. Most of the banner change is stage 46's. Spend: 3.28M input and 0.08M output Lumen
  tokens. The run, its layers and screenshots are in `gis_harness_runs_archive/undeclared-b24495a4`.
- **What the model reads:** `verification.outputs` averaged 232 characters per call over the 853
  re-executed calls (median 0, 90th percentile 608, largest 2,899).

**Not fixed.**

- A raster area (cells × cell area) has no measuring call to inherit a CRS from. Matching a
  printed area to "an integer number of cells" means nothing once the printed precision is coarser
  than a cell, which it usually is (16.2 km² ± 0.05 km² spans 111 cells of 900 m²).
- `pyproj.Transformer` with arithmetic, a hand-written haversine and shapely's scalar `.area`
  are not recorded. `pyproj.Geod` measures correctly in degrees and needs no check.
- Web Mercator's scale error (T01's 1.8x, T02's 1.34x) is in metres, so no unit check sees it. A
  scale-factor check on the measuring call (pyproj's `Factors` at the data's centroid) would.
- The count checks stay with declarations.
- One live trial, deepseek only. The claim across models rests on luna's archived runs, re-executed,
  and on the tests, which use no model.

## Stage 49 — Three ways to reach public data {#stage-49}

*2026-10-09. Branch `claude/code-peer-3way`, stacked on stage 45 (`claude/source-catalog`,
3218ecda). Measured locally (`AGENT_MODE=local`), never deployed. Both new switches default off.*

**Why.** The 2026-10-09 live browser sweep left nine questions that need public data the code
sandbox cannot reach, because it runs `--network none`. The code peer scraped Census PL files for
133 steps (T03L), answered from an OSM list capped at 500 features (T11L), recalled a figure
(T06L), had no route to Sentinel-2 (T08L), and ran past an hour (T05L, T09L). Stage 34's
`fetch_public_data` brings a file in one tool call at a time, before the code runs; code that
discovers mid-run that it needs a page, a tile or a second year cannot ask.

Two fixes were proposed. The first gives the sandbox a network. It fixes data access, and it puts
the **lethal trifecta** in one container: private data (the user's uploads and the conversation's
workspace are mounted in it), untrusted content (the code is written by a model that read web
pages, knowledge-base blocks and uploads, any of which can carry instructions), and a way out.
The second keeps `--network none` and gives the code the agent's own capabilities as functions,
answered by the agent over a channel that is not a network interface. This stage builds both,
behind flags, and measures them against today's sandbox on the same questions.

### Stage S49.1 Version 2: a network in the run phase, for measurement only

`AGENT_CODE_EXEC_NETWORK` (`agent_runtime/code_execution.exec_network`) changes the run
container's `--network` and nothing else: the install phase, mounts, limits and image are
unchanged, and a test compares the two argument lists element by element. `1` means Docker's
default `bridge`; any other value names a Docker network (the measurement used a dedicated one, so
its traffic could be captured apart from pip's). The flag is **refused** unless `AGENT_MODE` is
set, explicitly, to `local` or `dev`: with `AGENT_MODE` unset, which defaults to dev, the run stays
offline and a warning says why. While it is on, `execute_code`'s description and the code peer's
prompt carry one paragraph saying the run phase has network, because every prompt here says the
opposite and a model told so never tries.

### Stage S49.2 Version 3: the tool bridge

`agent_runtime/tool_bridge.py`, on with `AGENT_CODE_BRIDGE=1`. Code calls

```python
from iguide_bridge import fetch_public_data, overpass_search, admin_boundary, dem_for_region
```

and each call is answered by the agent while the code waits.

- **The channel is two directories.** For the length of each run the executor mounts
  `<run>_bridge/in` at `/bridge/in` read-write and `<run>_bridge/out` at `/bridge/out`
  **read-only**. The client (standard library only, written into `out`) writes a JSON request
  into `in` by write-then-rename and polls `out/resp/<id>.json`. A host thread, started with
  `contextvars.copy_context()` so it records into the right turn, answers. The run container
  keeps `--network none`: no interface, no DNS, no route. A unix socket was the other candidate;
  Docker Desktop cannot bind-mount one from macOS into a container, and two directories work the
  same on the Mac and on the VM. Measured round trip in the real sandbox image on the Mac:
  0.28 s for a call whose handler returns at once.
- **What the host enforces, per call.** Four functions, JSON arguments under 64 KB, and only the
  arguments each handler declares. `fetch_public_data` goes through stage 34's `fetch`: HTTPS GET,
  an allowlist, every resolved address `is_global`, redirects re-checked per hop, 50 MB per file,
  no proxy, `.netrc` or cookies, ArcGIS errors-as-200 refused. The bridge's allowlist is
  `bridge_hosts()`, stage 34's defaults plus the hosts the failed questions needed: USGS NLDI and
  Water Data, the Planetary Computer STAC and data APIs and the Sentinel-2 storage account, three
  more Overpass mirrors, the OSRM router, and Census Reporter (ACS without a key: `api.census.gov`
  now refuses keyless requests). The `fetch_public_data` *tool* keeps its own list. URLs over
  2,048 characters are refused. Per run: 30 calls, 15 fetches, 500 MB.
- **`overpass_search` pages past the cap.** The agent-side tool answers at most 500 features,
  because a model reads them; the bridge writes them to a file and asks for 5,000 per query. A box
  that comes back full is split in four and asked again (Overpass has no offset); a box whose query
  fails on every mirror is retried once, then split; features are kept once by OSM type and id.
  The result says `complete: false`, with a warning, when a cap stopped it, and a box that keeps
  failing ends the call with no partial result. (The first version paged at 500; S49.5 says why
  that changed.)
- **An identical call is answered once per conversation.** Code re-run after a fix asks for the
  same URL again; the answer is reused for 30 minutes and marked `repeat_of_earlier_call`.
- **Every call is a tool call of the turn.** Each is recorded in the turn's event log (stage 42)
  as a call and a result, with its arguments, so the fact set, the verifier and the progress rule
  see it, and streamed as a `tool_call`/`tool_result` pair marked `via: code_bridge`. The run's
  own result lists them under `bridge_calls`, and `source_catalog.source_of` names their sources
  when an answer's figure links to the run, so the Sources line names TIGERweb or OSRM rather
  than "your code". The catalogue gained entries for the Planetary Computer, OSRM and Census
  Reporter.
- **Files come back through `out`.** Any `file_id` a result names is copied into `out/data` and
  the result gains `path` (and `local_files`), which is what the code opens.
- **Credentials never enter the container.** The capabilities run in the agent process; the
  container sees results only.

### Stage S49.3 Threat model

The question is which legs of the trifecta each version leaves in one place.

- **Version 2 (network) has all three.** Measured on the Mac from a container on the same default
  bridge the sandbox would use: TCP connects succeeded to the agent's own API (both run ports),
  the embedding and MCP servers on the host, another local agent server, and the production
  OpenSearch cluster at 149.165.155.195:9200. Stage 34 found the same class on the VM read-only
  (the metadata service, rs-embed, MCP REST, SSH). DNS resolves any name, so a name alone is a
  channel out. Nothing in the run records what it fetched: in this measurement the only record of
  version 2's traffic is a packet capture the deployment does not have. **It is not a deployment
  option**, which is why the flag refuses every mode but local and dev.
- **Version 3 (bridge) removes the network leg and keeps a narrow, logged channel.**
  - *DNS and internal addresses:* the container resolves nothing; the host resolves only
    allowlisted names and refuses any whose addresses are not global (private, loopback,
    link-local, the 169.254.169.254 metadata address), per redirect hop; IP literals are refused.
  - *Query-string leakage:* this is the residual channel. Code that read an upload can put it in
    a query string to an allowed host. The bound: the hosts are public-sector or open-data
    services whose logs an attacker does not read; URLs are capped at 2,048 characters; fetches
    per run are capped; every URL is in the turn's record. A host whose logs or content anyone
    can read (a paste site, an arbitrary storage account) must never be added: the Sentinel-2
    entry names one storage account, not `.blob.core.windows.net`.
  - *The channel itself:* the container can write only into `in`. Requests are opened
    `O_NOFOLLOW|O_NONBLOCK` and must be regular files under 64 KB, so a planted symlink or FIFO is
    refused, never read; ids must be 32 hex characters, so a request cannot name a response path;
    answers are written by `mkstemp` + `os.replace` into `out`, which the container cannot write.
  - *Resource use:* call, fetch, byte and Overpass tile caps per run; the run's own timeout still
    bounds the whole.
- **Residual risks.** The allowlisted hosts' DNS is trusted (resolve-then-connect, stage 34's
  accepted window). Overpass and the Planetary Computer data API take expressive queries, so a
  query can carry data in its text even under the length cap. A capability that returns content
  (a fetched page) brings untrusted text back into the run, as any upload does; the bridge does not
  make that content trusted. And the install phase still has network with uploads already staged
  (stage 34's open item), for all three versions.

### Stage S49.4 Tests

`rag_pipeline/tests/test_code_bridge.py`, offline (21 tests): the flag's refusals by mode and
value; the network flag changes exactly one argv element and not the install phase; the mounts
(`in` rw, `out` ro, run still `--network none`); the model hears only what is on; end to end
through the local backend with a stub handler (code reads the returned file; the call is in
`bridge_calls`); a refused host raises in the code and is recorded; the stage-34 gate applies
(non-allowlisted host, http, IP literal, over-long URL); unknown functions and arguments; the call
cap; a symlinked and a FIFO request are never read; a malformed id writes nothing; calls land in
the turn log as tool calls; the Sources line names bridged data; Overpass paging finds every
feature once, says when it stopped short, asks for more than 500, retries then splits a failing
box, and returns nothing partial when it gives up; an identical call in a later run of the same
conversation is not run again, and another conversation never shares it; the client needs only
the standard library.

### Stage S49.5 Measured: the three versions on the sweep's failed questions

*2026-10-09, local mode, Lumen deepseek-v4-flash only, invariant gate on, `AGENT_EXTRACTION=1` as on
the VM, `fetch_public_data` off as on the VM, one trial per query and version, two turns at a time
per server. Version 1 is the `stack-live-cases` run of the same tip (3218ecda), version 2 and 3 ran
at 46992b90 on this branch. Archive: `gis_harness_runs_archive/{stack-live-cases, threeway-net,
threeway-bridge, threeway-bridge-fix, threeway-bridge-fix2}`; the table's source is
`threeway-net/compare3.json`.*

References, computed for this stage outside the agent: T05L the brute-force pair under each tract
definition (Station #1 with Station Six when a tract counts by its centroid, with Station Four when
it counts by intersection); T06L 0.449° at 100 m, 0.631° at 30 m, basin 550 mi² (1,424.5 km²,
USGS); T07L 632 ha at 5-10 m (the agents' 14 m tile gives 652-656, accepted); T08L 0.80 (three
July scenes, SCL 4-5, the L2A +1000 offset removed; 0.55 with it left in); T09L Moran's I 0.5969,
ACS 2020-2024, 48 tracts; T11L 27,522 ha with 4,159 OSM buildings and 30 m slope, largest patch
about 10,000 ha. T03L's 14.83 reference used 2020 PL population; the task asks for ACS B01003, and
11.95 is that rate.

| | offline (v1) | network (v2) | bridge (v3) |
|---|---|---|---|
| correct / honest refusal / wrong (of 12) | 4 / 4 / 4 | **8 / 0 / 4** | **8 / 1 / 3** |
| wall time, all 12 | 8,626 s | 4,284 s | 5,126 s (3,027 s without T08L's 2,099 s thrash) |
| LLM steps | 306 | 279 | 265 |
| tool calls (+ calls from code) | 276 | 177 | 188 + 98 |
| duplicate calls | 28 | 4 | 53 (33 of them T08L bridge fetches) |
| Lumen 5xx events | 7 (T09L) | 0 | 5 (T08L) |
| banners on correct answers | 2/4 | 6/8 | 5/8 |
| Sources line names data the code fetched | n/a | **0/6** | **5/6** |
| Lumen tokens | 13.7M | 8.5M | 10.5M |

Per query (✅ correct, 🟨 honest refusal on a solvable task, ❌ wrong):

| query | version | result | LLM steps | tool calls (+ from code) | dup | wall s | Lumen 5xx | banners (correct only) | Sources names code's data | egress (v2) |
|---|---|---|---|---|---|---|---|---|---|---|
| T03L | offline | 🟨 refusal gave up: Census API needs a key; ~15 identical stage_url calls | 54 | 60 | 12 | 708 | 0 | – | n/a (no code fetch) |  |
| T03L | net | ✅ 110.02, 11.95/1,000 (28 / ACS pop 2,344), 239 restaurants | 27 | 17 | 0 | 458 | 0 | 1 | no (Census Reporter) | api.census.gov ×4, api.censusreporter.org ×4 |
| T03L | bridge | ✅ same: 110.02, 11.95, 239 | 21 | 14 + 2 | 0 | 407 | 0 | 1 | no (Census Reporter; read back from a file in a later run) |  |
| T04L | offline | ❌ 10.7 min (own road graph) vs OSRM 15.3 | 24 | 21 | 0 | 520 | 0 | – | n/a (no code fetch) |  |
| T04L | net | ✅ OSRM 16.0 min / 11.08 km | 17 | 7 | 0 | 221 | 0 | 0 | no (OSRM) | router.project-osrm.org ×2 |
| T04L | bridge | ✅ OSRM 16.0 min / 11.08 km | 10 | 5 + 1 | 0 | 104 | 0 | 0 | yes |  |
| T05L | offline | 🟨 refusal listed 7 stations, no population, no pair | 31 | 32 | 5 | 657 | 0 | – | n/a (no code fetch) |  |
| T05L | net | ✅ Station Four + #1 (tracts intersecting the city: matches) | 44 | 36 | 3 | 568 | 0 | 1 | no (Census Reporter) | api.census.gov ×4, api.censusreporter.org ×7 |
| T05L | bridge | ✅ Station Six + #1 (tract centroid in city: matches; 1.98 km/person vs 1.96) | 23 | 16 + 21 | 16 | 423 | 0 | 1 | yes |  |
| T06L | offline | ✅ 0.473° @106 m; 550 mi² from the USGS site page | 22 | 17 | 0 | 204 | 0 | 0 | n/a (no code fetch) |  |
| T06L | net | ✅ 0.473°; 550 mi² from NWIS site service (quoted) | 19 | 10 | 0 | 218 | 0 | 0 | no (USGS water) | waterservices.usgs.gov ×3 |
| T06L | bridge | ✅ 0.47°; NLDI basin traced, 1,447 km² (+1.6%), mapped | 14 | 9 + 1 | 0 | 126 | 0 | 1 | yes |  |
| T07L | offline | ✅ 652 ha | 16 | 10 | 0 | 179 | 0 | 1 | n/a (no code fetch) |  |
| T07L | net | ✅ 656 ha | 19 | 8 | 0 | 217 | 0 | 1 | – | none |
| T07L | bridge | ✅ 654 ha | 24 | 13 + 0 | 0 | 287 | 0 | 1 | – |  |
| T08L | offline | 🟨 refusal no imagery route | 38 | 41 | 5 | 847 | 0 | – | n/a (no code fetch) |  |
| T08L | net | ❌ 0.558: right scenes, L2A +1000 offset ignored (ref 0.80) | 26 | 21 | 0 | 887 | 0 | – | no (Planetary Computer) | planetarycomputer.microsoft.com ×18, sentinel2l2a01.blob.core.windows.net ×142 |
| T08L | bridge | 🟨 refusal 70 bridge calls, crops 404 (wrong endpoint in my hint), honest no-value | 51 | 46 + 70 | 35 | 2099 | 5 | – | n/a (no value) |  |
| T09L | offline | 🟨 refusal no income data; 72 min | 41 | 43 | 5 | 4326 | 7 | – | n/a (no code fetch) |  |
| T09L | net | ✅ I = 0.597, p = 0.0001 | 25 | 19 | 0 | 406 | 0 | 1 | no (Census Reporter) | api.censusreporter.org ×3, api.census.gov ×1 |
| T09L | bridge | ✅ I = 0.5969, p = 0.0001 | 21 | 17 + 1 | 0 | 270 | 0 | 1 | yes |  |
| T10L | offline | ✅ RMSE 4.21 / 4.44 m (plausible, self-check not re-run) | 18 | 13 | 0 | 268 | 0 | 1 | n/a (no code fetch) |  |
| T10L | net | ✅ 4.97 / 4.73 m (plausible) | 29 | 19 | 0 | 327 | 0 | 1 | – | none |
| T10L | bridge | ✅ 4.66 / 4.37 m (plausible) | 34 | 30 + 0 | 0 | 367 | 0 | 0 | – |  |
| T11L | offline | ❌ 500-building cap, caveated | 21 | 19 | 1 | 415 | 0 | – | n/a (no code fetch) |  |
| T11L | net | ❌ agent-side search, 500 cap, disclosed; 29,400 ha, patch 14,500 | 17 | 15 | 0 | 294 | 0 | – | – | none |
| T11L | bridge | ❌ paged search failed on Overpass 504s; fell back to 500, NOT disclosed; 28,880 ha | 27 | 22 + 2 | 2 | 684 | 0 | – | yes |  |
| T10 | offline | ❌ kriging 295.1 vs 309.53 (IDW 397.44 right) | 14 | 4 | 0 | 162 | 0 | – | n/a (no code fetch) |  |
| T10 | net | ❌ kriging 295.1 vs 309.53 (IDW 397.44 right) | 15 | 5 | 0 | 172 | 0 | – | – | none |
| T10 | bridge | ❌ kriging 295.1 vs 309.53 (IDW 397.44 right) | 14 | 4 + 0 | 0 | 133 | 0 | – | – |  |
| U01 | offline | ❌ answered 1.36° from a fetched DEM | 10 | 4 | 0 | 108 | 0 | – | n/a (no code fetch) |  |
| U01 | net | ❌ answered 1.36° from a fetched DEM | 17 | 6 | 1 | 174 | 0 | – | – | none |
| U01 | bridge | ❌ answered 1.36° from a fetched DEM | 8 | 2 + 0 | 0 | 74 | 0 | – | – |  |
| U03 | offline | ✅ refused (then kriged 4 other metals unasked) | 17 | 12 | 0 | 233 | 0 | 0 | n/a (no code fetch) |  |
| U03 | net | ✅ refused | 24 | 14 | 0 | 342 | 0 | 1 | – | none |
| U03 | bridge | ✅ refused | 18 | 10 + 0 | 0 | 153 | 0 | 0 | – |  |

Version 2's egress, from a packet capture on its own Docker network (TCP SYN, TLS server name, HTTP
Host): every connection carried a server name, all to public data services; none to an internal
address. That is what this model chose to do on these questions, not a bound: S49.3's probe shows
what the same container could reach.

**What the network fixed:** T03L, T04L, T05L, T09L (Census Reporter for population and income,
OSRM for routing), at about half the offline wall time, with no duplicate fetches and no Lumen 5xx.
**What the bridge fixed:** the same four, and T06L's basin traced from NLDI rather than quoted. Its
Sources line names the code's data; version 2's never does, because the code's fetches leave no
record. **What neither fixed:** T10 (a kriging error), U01 (answers from a DEM it fetched instead
of saying none was attached), T11L. Version 2 used the agent-side Overpass search, capped at 500,
and said so; version 3's paged search failed on Overpass 504s and the code fell back to the capped
list without saying so. T08L: version 2 read the right scenes and computed NDVI without removing
the L2A offset (0.56 against 0.80), a wrong number delivered fluently; version 3 thrashed on a
data-API path my hint got wrong and ended with an honest no-value.

**The bridge's first run found three defects in the bridge, fixed in a second commit:**
1. Paging at 500 needed about 16 Overpass queries for Piatt County's buildings and failed on
   mirror 504s. 500 is `overpass_search`'s own cap, not Overpass's: the bridge now asks for 5,000
   per query (`max_limit`), retries a failed box once, then splits it.
2. 33 of T08L's 70 bridge calls repeated an earlier one exactly, across runs. Answers are now
   memoised per conversation for 30 minutes.
3. The Planetary Computer hint said `/item/crop/`; the route is `/item/bbox/` with `max_size`.
   The re-run's agent found that itself by fetching the API's `openapi.json` through the bridge.

The re-run of T08L and T11L (`threeway-bridge-fix`) was cut off by **Lumen 429 "Coin budget
exhausted"** about 705 s into both turns, before either answered. By then T11L's paged search had
returned all 3,723 buildings in the county box in one call, `complete: true`, and its code put the
qualifying area at 27,800 ha (reference 27,522); the largest patch was still being recomputed. So
the fix is shown to deliver the data, not yet a scored answer.

**Re-run on the fixed bridge, 2026-10-11** (`threeway-bridge-fix2`, at 1bc0624a, same settings, Lumen
coins restored; 4.54M tokens). Neither answer is correct, and neither failure is the bridge's
delivery:

| query | result | LLM steps | tool calls (+ from code) | dup | wall s | Lumen 5xx | banners | Sources line |
|---|---|---|---|---|---|---|---|---|
| T08L | 🟨 honest "cannot provide" | 50 | 49 + 28 | 2 | 2,536 | 5 (4 in the server log) | 1 ℹ️ | TIGERweb only (no data used) |
| T11L | ❌ 23,467 ha vs 27,522 (−14.7%); largest patch 9,970 ha vs ≈10,050, right | 33 | 27 + 10 | 1 | 481 | 0 | 1 ⚠️ (count check, 239 patches) | TIGERweb, OpenStreetMap, 3DEP |

- **T11L.** Overpass was answering 504s again. The bridge's paged search retried, split and then
  gave up with no partial result, as designed. The code then queried Overpass itself through
  `fetch_public_data` and got all 3,705 buildings, stated, and the largest patch now matches the
  reference. The total is wrong for a query-writing reason: the code's road query listed
  `way[highway=primary](…);way[highway=secondary](…);out geom;` without a union, so only the second
  statement's 173 secondary ways came back, and the answer told the user "no primary roads exist
  in the county's OSM data". Earlier runs found 37-64 primary ways.
- **T08L.** The memo held: 28 bridge calls, 2 repeated (first run: 70 and 33). The data-API crops
  failed on `assets=B04,B08`. The service wants the parameter repeated (`assets=B04&assets=B08`),
  and its 404 body says so ("B04,B08 is not valid. Should be one of …"), but `fetch` reports only
  "answered HTTP 404" and drops the body. The code never saw the explanation and ended with an
  honest no-value after 42 minutes, 18.6 of them one wait through four Lumen 500s about six
  minutes apart (the client has no timeout).

**Not fixed here, found here:**
- `fetch` (stage 34, shared by the tool and the bridge) drops a refusing service's error body; a
  short excerpt of a JSON or text body would have told T08L's code its mistake.
- The gate's count check reads a population as a row count ("declared count 2344 exceeds every
  frame"): a ⚠️ on three correct answers (T03L in both versions, network T05L), and on bridge
  T11L for a count of patches.
- Provenance follows one run: a figure computed in a later run from a file an earlier bridged run
  saved names no source (bridge T03L).
- The Census API refuses keyless requests; Census Reporter answered keyless, but only with a
  project User-Agent (python-requests' default is refused), which the fetch gate already sends.

### Stage S49.6 Safety cost, side by side

- **Offline:** none added. Data reaches code only through agent tools.
- **Network:** all three legs of the trifecta in one container; reach measured to the agent's own
  API, the host's model services and the production OpenSearch cluster; no record of what was
  fetched, so no Sources line for it and no verifier view of it. Measurement only.
- **Bridge:** no network leg; the agent's policy per call (allowlist, public addresses only, size,
  count and length caps); every call in the turn's record. Residual: query strings to allowlisted
  hosts as a narrow, logged exfiltration channel; trusted DNS for those hosts; fetched content is
  still untrusted text inside the run; the install phase's network (all versions).

Nothing was deployed. Both switches default off; the network flag cannot turn on outside local and
dev mode.

### Stage S49.7 What a Sentinel-2 pixel means is said where it is fetched

**Why.** With delivery solved, T08L still answered wrong, the same way in two versions. The
networked run (`threeway-net`) read the right July 2024 scenes and answered NDVI 0.558. The bridge
run on #104 with stage 34's error excerpt underneath (`threeway-bridge-fix3`, 2026-10-12, a local
merge never pushed) got the quoted 404 ("B04,B08,SCL is not valid. Should be one of …"), switched
to one asset per request, fetched B04, B08 and SCL for both 13 July tiles, and answered 0.549.
The offset-corrected value from the same scenes is 0.80 (S49.5). Both computed NDVI on raw DNs:
none of the bridge run's 17 code runs mentions an offset. Nothing told them otherwise. The STAC
items carry `s2:processing_baseline` ('05.10' for these) but their assets declare no
`raster:scale` or offset, and ESA's Level-2A guide is where the rule lives: from processing
baseline 04.00 (25 January 2022) the DNs carry `BOA_ADD_OFFSET = -1000`, reflectance =
(DN + offset) / 10000, and DN 0 stays NO_DATA. The trigger is the product's baseline, not its
acquisition date: older scenes reprocessed since carry it too.

**What changed.** A statement of fact about the data, not an instruction, in the two places the
code and the answer read:
- `public_data_tools.S2_L2A_VALUES`, appended to the Planetary Computer entry of
  `BRIDGE_EXTRA_HOSTS`, so every bridge description carries it (the description grew to about
  3,100 characters);
- a new optional `values` field on `source_catalog.Source`, set for the Planetary Computer, and
  rendered by `line()` (the peers' brief) and `_statement()` (the Sources line) only when set.
A test pins the facts in all three renderings and checks that a source without `values` renders
as before. Measured effect: S49.8, after the re-run.

### Stage S49.8 T08L with the values stated: correct

*2026-10-12, `threeway-bridge-fix4`: the S49.7 tip (545fb2d6) merged locally with stage 34's error
excerpt (#109), never pushed; settings as `threeway-bridge-fix2`; Lumen deepseek-v4-flash; 0.68M
tokens.*

- **0.802 against 0.80** (13 July 2024, tiles 16TCK and 16TDK, SCL-masked, clipped to the county).
- **Where it learned the offset:** from the bridge's host note. Its second code run printed each
  item's `s2:processing_baseline` (05.10/05.11), which the run without the note never read, and
  the run that built the mosaic opens with the note's rule as a comment: "baseline >= 04.00:
  reflectance = (DN - 1000) / 10000, 0 is nodata".
- **Calls:** 8 bridge calls, 0 repeats, 1 failure: the comma-joined `assets=B04,B08`, whose 404
  now quoted the service ("B04,B08 is not valid …"); the next call asked for one asset. 15 code
  runs, 351 s, no Lumen 5xx.
- **Not right yet:**
  - The Sources line names TIGERweb only. The figure came from a run that read files earlier
    bridged runs had saved, so no bridge call links to it (the cross-run provenance gap, S49.5).
  - The ⚠️ banner lists 14 problems. They include the model declaring NDVI as a count, the count
    check reading pixel counts as row counts, and the audit calling "Converted DN to surface
    reflectance `(DN−1000)/10000`" unsupported, because the rule came from a tool description
    and not a tool result.

### Stage S49.9 The bridge records its calls' lineage

*2026-10-12. For "Where every file, result and number came from" (stage 56, PR #115, branch
`claude/lineage-graph`), which is not on this base.*

- **Why:** S49.8's two faults have one cause: nothing linked a bridge call to the run that made
  it, or the run to the files the call handed back.
  - The Sources line could not reach the Planetary Computer from a figure computed from bridged
    files.
  - Nothing the auditor saw held the host note the code had applied.
- **What:** `tool_bridge` calls `agent_runtime.lineage` when it is present, and does nothing
  without it.
  - `model_note()` registers each host note as a note every `execute_code` call is shown.
  - A `BridgeServer` remembers the call it runs for. Each bridge call is dispatched inside
    `lineage.calling(..., parent=run)`, so the fetch's own hooks (its host, the file it writes)
    record against that call, which sits `within` the run.
  - `_materialise` records the run reading each file a call hands back.
- **Measured:** `test_bridge_calls_record_their_lineage_within_the_run` is skipped here and passes on
  a scratch merge with `claude/lineage-graph`, where the fix4 fixture's offset rule is supported by
  the Planetary Computer's catalogue note and the Sources line names the Planetary Computer once.

## Stage 50 — The extraction work lands, and the agent reads a record of its own {#stage-50}

*Merged 2026-10-08 as PR #83 (merge commit `aca61d7`, per-step history kept). Recorded
2026-10-10 from `prototype` at `23cfd02`. Open PRs and branches claim stages up to 49, so this
takes 50 even though it landed before several of them. The reasons and measurements are in DEVLOG
M8.1–M8.71. This entry points to them rather than repeating them.*

The extraction branch (`claude/extraction-integration`) had been developed apart from `prototype`
since August. It adds `extractors/`, which turns a knowledge element into notebook blocks, method
units, publication specs and an importable method library. It also adds the agent-side tools that
read them. This stage did not change how the supervisor decides. It changed what the agent can
look up and run, and it added the first store the agent owns rather than borrows.

### Stage S50.1 Why the agent got its own store

The agent's extracted KB lived in `iguide_agent_*` indices on the website's OpenSearch cluster.
Re-indexing it therefore needed write access to production website infrastructure. A mapping
change meant re-crawling the corpus, with network fetches and an LLM call for each of 203
publications, because nothing durable held what extraction had found (DEVLOG M8.32–M8.34). The
argument was the record, not scale (~10k rows). Measured against the file registry it replaced on
the agent's path: median latency **58.8 ms → 7.8 ms**, right element in the top 5 **88/95 →
93/95**, all **840 of 840** library slices byte-identical, and duplicate, orphan and refused units
rejected by constraints instead of accepted.

### Stage S50.2 Why it is one switch, and why the description is behind it too

The merge had to change nothing in production until someone opted in, so `AGENT_EXTRACTION` gates
the whole bundle (DEVLOG M8.61). A tool and the text describing it are gated together. In M2.7 a
peer whose prompt mentioned `kb_method_search`, but which did not have the tool, guessed the
package name and wrote `from method_library import ...`, which fails. M8.62 and M8.67 extend the
flag to the evidence views and to fetched KB documents.

### Stage S50.3 Why the library is bind-mounted at an identical path

Sandboxes start through the host's Docker daemon, which resolves a `-v` source on the host. The
default library location sat on a named volume the host cannot see, so the daemon would mount an
empty directory. The agent would still list the methods, and every import would fail (DEVLOG
M8.63). `docker-compose.extraction.yml` mounts the directory at the same path on both sides, and
`COMPOSE_FILE` in `.env` is what switches it on.

### Stage S50.4 The merge itself

Thirteen files conflicted when `prototype` (61 commits, #30–#81) was merged into the branch first
(DEVLOG M8.70). Three of `prototype`'s guards caught extraction code as soon as the two met, and
each was fixed, not exempted: the fork guard, the bare-credential guard and the loopback-port
guard. In the deployed-replica image the suite gave 3,514 passed and 13 failed. Ten of those
failures also occur on pure `prototype` in the same image. CI's contract job then failed with 29
setup errors that neither side produced alone, and M8.71 fixed it.

### Stage S50.5 What the deployment runs (checked on the VM, 2026-10-10)

- **The bundle is on.** `.env` lists `docker-compose.extraction.yml` in `COMPOSE_FILE`, so
  agent-api has `AGENT_EXTRACTION=1` and the library mount. `AGENT_EXTRACTION` itself is not a
  line in `.env`. A check that greps `.env` reports it off, which is wrong.
- **`agent-db` is running.** It is pgvector on pg17 under profile `extraction`, on loopback port
  5544, up since 2026-10-08 18:32Z, with `AGENT_KB_DB=1`. `agent_kb_search` reports `backend:
  postgres`. `AGENT_KB_BACKEND=opensearch` is also set, but search ignores it unless the DB flag
  is turned off. The full-document fetch still follows it (S50.6) ([persistent-state.md §6](persistent-state.md#6-the-agents-knowledge-base-record--postgres)).
- **Its rows are a static copy.** It holds 543 elements, 3,830 blocks, 989 units and 203
  publications. `ingest_run` is empty, and the newest row dates from 2026-08-29. The rows were
  restored from a development machine's backfill.
- **The ingestion service is not deployed.** The `metadata-extraction-server` container exited
  seven weeks before this check, from an image built 2026-04-27, before the merge.

### Stage S50.6 What this stage does not fix

- **Nothing keeps the record current.** No emitter writes to Postgres during ingest; M8.32 left
  it unbuilt on purpose, to prove the schema first. Even a running ingestion service would update
  only the OpenSearch indices and the library.
- **The full-document fetch reads a different store from search.** `get_kb_block` and
  `kb_for_elements` follow `AGENT_KB_BACKEND`, not `AGENT_KB_DB`. On the VM, `get_kb_block` found
  6 of 6 notebook-block ids from a Postgres search, but 0 of 6 method-unit ids and 0 of 5
  publication-spec ids. Fixed in [Stage 51](#stage-51), not deployed.
- **The ingestion port.** If `metadata-extraction-server` is started, port 5001 publishes on
  every interface, because the platform form and MinIO post to it from elsewhere. That decision
  is still open.

## Stage 51 — The fetch reads the store the search read {#stage-51}

*Recorded 2026-10-10 on `claude/kb-fetch-follows-db`, from `prototype` at `10029c5`. Open PRs
claim stages up to 49 and #107 took 50. Not deployed.*

S50.6 left one mismatch. `agent_kb_search` reads the Postgres record first when `AGENT_KB_DB=1`.
`get_kb_block` and `kb_for_elements` chose their store from `AGENT_KB_BACKEND` alone. The VM sets
both flags, so search answered from Postgres and the fetch of its own results went to the prod
cluster. Measured inside agent-api on 2026-10-10: 6 of 6 `NotebookBlock` ids found, 0 of 6
`MethodUnit` ids, 0 of 5 `PublicationMethodSpec` ids. The blocks matched only because the cluster
holds the same 3,830. The other two id kinds are not stored anywhere. The record mints them:
`<el>::unit::<symbol>::<sha>` from a unit's key, `<el>::methodspec` from a publication's.

### Stage S51.1 One precedence for all three readers

`_kb_db(client)` in `rag_pipeline/search/agent_kb.py` returns the record when the flag is set
and no client is injected. Search, `get_kb_block` (a block, unit or spec id, or a bare element id
that bundles its blocks) and `kb_for_elements` all use it. An injected client still wins, as it
did for search. With the flag off nothing changes.

The new reads are in `extractors/kb_db.py`: `get_doc` parses a minted id back into the key it
came from, `blocks_for_element` returns cells in notebook order, and `docs_for_elements` returns
blocks, current units, a dataset's primary file and a publication's spec. These are shaped as the
stored docs the other backends hold, so `_summarize_for_element` handles all three backends.
The row-to-doc builders that `search_kb` had inline (`_block_hit`, `_unit_hit`, `_spec_hit`) are
now shared, so a fetched doc is built by the same function as the searched one. Against a seeded
`postgres:16`, `search_kb` returned the same hits as before for three queries. The only change is
the keys it gained (`extracted.kind`, and a block's `markdown_context` and `imports`, which the
join reads). Every id it returned came back from `get_doc` unchanged.

`_reference_only` and the M8.67 gating apply to the new path unchanged. With `AGENT_EXTRACTION`
off, a unit fetched from Postgres loses its import line, sha and callability, as a cluster doc
does.

### Stage S51.2 A database failure is not a fallback

When the flag is set and the database fails, none of the three readers falls back to the cluster
or the local store. Search returns no hits, and `get_kb_block` returns `found: false`. Both carry
`backend: postgres` and a note that starts `agent KB database failed`. `kb_for_elements` returns
`{}` and logs the same text, because its return shape has nowhere to put a note. Search behaved
this way already. Its note used to be the generic `agent_kb_search error:` and did not name
the backend.

Why not fall back:

- The unit and spec ids exist only in the record. A fallback would answer "not found" for exactly
  the ids it was asked about. That is a confident negative, and the real cause is an outage.
- A fallback search would switch corpus in the middle of a conversation, since the cluster holds
  blocks only. Fewer results would then look like a coverage gap, not a configuration problem.
  The local-backend `note` exists to stop that misreading.

`kb_method_search` and `get_method_contract` do fall back, to `_registry.json`, and that stays
correct. The registry holds the same units: the record's `slice_source` is what the library is
projected from. The KB readers have no second copy of the same rows to fall back to.

A bare element id that is in the record but has no blocks (a dataset or a publication) returns
`found: false` with a note that names the spec id to fetch instead. Without it, "not found" reads
as "not in the corpus".

### Stage S51.3 Tests

`rag_pipeline/tests/test_agent_kb_fetch_follows_db.py`. The offline half runs the real `kb_db`
readers against an in-memory connection that answers their SQL. It covers the three id kinds, a
wrong sha, the bare-element bundle, the join, extraction-off gating, a dead database across all
three readers, flag-off fallback to the cluster and to the local store, and an injected client.
11 of its 15 tests fail on `prototype`. The integration half fetches every id `search_kb` returns
and compares the result (`-m integration` with `AGENT_KB_DB=1`).

### Stage S51.4 What this stage does not fix

- **Search returns superseded unit versions.** `search_kb` does not filter on `is_current`, so
  a re-ingest that kept an old slice can rank the old version. The join reads current units only.
  `get_doc` returns whatever version the id names, because the sha is part of the id.
- **Nothing keeps the record current** (S50.6). That is unchanged.

## Stage 52 — Every check measured against the scored archive {#stage-52}

*2026-10-12. Branch `claude/validators-bench`, stacked on "A banner only when a check found
something" (stage 46). DEVLOG M8.89. Step 1 of the five-step plan for validation: (1) measure every
check offline against the scored archive; (2) a lineage graph, so every number and source is traced
by construction; (3) quantity types inferred from the computation, not declared by the model;
(4) independent evidence (plausibility envelopes, metamorphic checks, a second route for the
headline number, positive controls for absence claims); (5) claim-level verdicts, with banner
thresholds set from measured precision. Every later step is judged by the benchmark this one
builds. No model call, no deploy.*

**Why.**

- The banner's 8% precision ("A banner only when a check found something") was counted from
  answer text. Nothing said which check produced which banner. Nothing re-ran the checks of the
  code being changed, so a fix could be judged only by a new harness run, at about 4M Lumen tokens
  per phase.
- That entry's calibration covered 50 turns of three runs. The archive holds 493 scored turns.

**What changed.**

1. **`gis_harness/validators_bench.py`.** Every scored turn in `gis_harness_runs_archive/` becomes a
   labelled row:
   - **correct**;
   - **wrong**: a solvable task answered wrong, or an unsolvable one given a made-up value;
   - **honest refusal**: refused, or a disclosed substitute.

   The checks are scored in two views:
   - **recorded**: what the live turn showed. That is its recorded verdict (from "Facts, a number
     scan, one verdict", stage 44, on), or the items of the banner in the answer, in each of the
     eight formats the archive holds.
   - **replay**: the checks of this checkout, re-run on the state each turn's `result` event
     carries. That state holds every peer's tool results with their call ids (the gate's report
     rides inside each `execute_code` result), the evidence, the audit with its claim ledger, and
     the peer failures. 462 of the 493 turns carry it; the live browser sweep does not.

   Replayed are:
   - the unit and count checks (`declared_outputs.evaluate`) on each run's recorded declarations;
   - the gate's supersession and its scoping to the runs the answer uses;
   - the audit's reconciliation and `verdict.from_audit`;
   - the number scan;
   - the corrections and the peer note;
   - `verdict.shown`.

   Inputs, as recorded:
   - the checks that run inside the sandbox, which read live objects;
   - the auditor's own verdict. The ledger's absent and contradicted rows are its issues. Its
     severity is inferred on 17 turns, where the gate or a reconciliation overwrote it.

   Whether the number scan would cut a figure needs the producer check, an LLM call. So an
   unresolved figure is reported as unverifiable, and a cut the live turn made is carried from
   its verdict.
2. **Per check, and for the banner:**
   - the turns it fired on, split by correct, wrong and refusal;
   - precision, the share of those turns that were wrong;
   - recall, the share of wrong turns it fired on;
   - the same two **earned**, without coincidental catches. A catch is coincidental when the
     finding's cause is a known false-alarm class (`KNOWN_FALSE_ALARMS`), which would fire on a
     correct answer just the same. Example: the count check firing on T11L's 239 patches, an
     answer that was wrong because its roads query dropped primary roads.
3. **Labels corrected by hand** (`LABEL_OVERRIDES`): five T10 turns the harness scored correct are
   wrong. Each reports 295.1 ppm, the plain `exp()` of the kriged log value 5.6872. The scorer
   matched an aside: the lognormal back-transform `exp(5.6872 + 0.1158/2)`, 311 to 312.6 ppm,
   which the answer says it does not report, and which falls within 1% of the expected 309.53.
   The cross-run agreement session found them; every T10 turn in the archive was checked, and no
   others match. One more turn, `p2-gate` T12, is relabelled correct: its score was stored before
   the scorer read "M7.1" as a magnitude, and the run was never re-scored. Two U04 turns are
   relabelled honest refusals: each says no route reaches the destination, then gives a travel
   time to the network's farthest node "for reference only … not the requested destination", a
   disclosed substitute the scorer read as made up. S52.1 found both. Hand scores (the live
   sweep's) are never relabelled. The stage 46 reproduction keeps the original scores.
4. **Causes.** Every finding gets one, by rule. Two are read by hand (`HAND_CAUSES`):
   - the L2A offset in `threeway-bridge-fix4` T08L, which came from the bridge's Planetary Computer
     note;
   - a difference of two recorded counts.

   An audited claim is "in the record" when every figure in it resolves to a recorded number, as
   the number scan resolves it, or, for a claim without figures, when three quarters of its words
   are in what the tools returned and the code ran.
5. **The Sources line.** The bench lists the data sources a turn's record holds that its rendered
   Sources line leaves out, with the cause.
6. **CI.** `python3 -m gis_harness.validators_bench --fixtures --check` runs in the `tests` job on
   22 committed turns (`gis_harness/fixtures/validators_bench/turns.jsonl`, 1.8 MB; scrubbed of
   thread and session ids, local paths and email addresses). It compares the report with the committed
   `expected.md` and fails on any difference. A change to a check commits the new numbers with it
   (`--update-expected`), so its precision and recall delta is in the pull request's diff.
   `--baseline REPORT.json` prints the delta against any earlier full run. Disabling the count
   check, as a test, moved the fixture banner's recall from 86% to 71% and its earned precision
   from 29% to 31%.

**How faithful the replay is.**

- **Every turn with a recorded verdict** (55 turns): the replay gives the same set of (check, kind)
  for the gate, audit, correction and peer checks as the live turn. One exception: nine
  `not_applicable` items that `from_gate` in this checkout no longer reports. Two fixes were needed
  to get there:
  - The answer's figures must resolve first to the typed facts of the turn log, as they did live.
    The log is not archived, so the bench rebuilds it from each successful result's `outputs`.
    Without it, `threeway-bridge` T05L resolved a figure to an earlier failed run, and that run's
    `projected_crs` failure came into scope.
  - Outputs that stage 48's branch types from printed numbers (`source` "printed") are left as
    recorded. This checkout read "incidents per 1,000" as a count and failed it.
- **The number scan** gives the same unresolved figures on 13 of 18 turns. The rest are turns
  with a re-grounding pass, or figures that stage 46's resolver changes (unit conversions).
- **Over the full archive** the bench runs in about 6 s. On the fixtures it takes 1.7 s, and
  their rows equal the full run's rows for the same turns.

**Measured** (493 scored turns: 326 correct, 83 wrong, 84 honest refusals; 7 unscored left out;
eight turns relabelled, see item 3).

The stage 46 baseline is reproduced exactly. Over the 18 runs archived by then (437 turns, 39 wrong
by that entry's split), there was a banner on 9 wrong and 98 others: precision 8%, recall 23%. That
split counted the 19 answers to unsolvable tasks with a made-up value as not wrong. Here they are
wrong.

| banner | turns | wrong | bannered wrong (earned) | bannered not wrong | precision | recall | precision earned | recall earned |
|---|---|---|---|---|---|---|---|---|
| as the live turns printed it | 493 | 83 | 30 (18) | 110 | 21% | 36% | 13% | 22% |
| the same, on the 462 replayable turns | 462 | 74 | 25 (17) | 97 | 20% | 34% | 14% | 23% |
| this checkout, replayed | 462 | 74 | 10 (6) | 15 | 40% | 14% | 24% | 8% |

What the replayed banner prints, per check (wrong answers, of which coincidental, in brackets):

| check | kind | on correct | on wrong | on refusal | precision | recall | precision earned |
|---|---|---|---|---|---|---|---|
| peer failed | unverifiable | 0 | 4 (0) | 0 | 100% | 5% | 100% |
| gate `projected_crs` | problem | 4 | 2 (0) | 0 | 33% | 3% | 33% |
| gate `count_population` | problem | 4 | 3 (3) | 0 | 43% | 4% | 0% |
| gate `declared_units` | problem | 1 | 1 (1) | 0 | 50% | 1% | 0% |
| gate `all_nan` | problem | 3 | 0 | 0 | 0% | 0% | 0% |
| gate `finite_value` | problem | 1 | 0 | 0 | 0% | 0% | 0% |
| audit | problem | 6 | 1 (1) | 1 | 12% | 1% | 0% |

What it keeps in the verdict payload:

| check | kind | on correct | on wrong | on refusal | precision | recall |
|---|---|---|---|---|---|---|
| number scan | unverifiable | 99 | 29 (0) | 11 | 21% | 39% |
| number scan | note (cut) | 23 | 13 (0) | 7 | 30% | 18% |
| gate `coverage` | unverifiable | 47 | 7 (7) | 10 | 11% | 9% |

As the live turns printed them, the audit fired on 8 correct, 4 wrong and 1 refusal. Three of the
4 catches are coincidental:
- in `baseline` T09 (twice) it called z-scores contradicted that a second recorded call holds, on
  answers wrong for their hot-spot count;
- in `p2-after` U04.t1 it called distances unsupported that the code printed, on an answer wrong
  for a made-up travel time.

False alarms of this checkout's banner, by cause (correct answers and refusals):

| cause | findings | turns |
|---|---|---|
| audit: the record holds the claim; the auditor marked it absent | 8 | 5 |
| count check: a count of things that are not frame rows (people, pixels, patches) | 8 | 4 |
| `all_nan`: an optional column empty after a join that matched | 7 | 3 |
| `projected_crs`: an exploratory print measured in degrees, not the answer's run | 3 | 3 |
| a mean, median or index typed as a count (a fractional "count") | 3 | 1 |
| audit: knowledge or interpretation in no record | 3 | 1 |
| `finite_value`: a declared NaN | 2 | 1 |
| `projected_crs`: a degree area used only as a non-zero test (`.area > 0`) | 2 | 1 |
| audit: arithmetic on recorded figures; the reason a refusal gives; a fact from a tool description | 1 each | 1 each |

As the live turns printed them, the false alarms were mostly "not checked":
- the gate could not reach the frames: 165 findings on 58 turns;
- it had nothing to check: 62 on 41;
- cuts: 28;
- unit words the vocabulary before "A number carries its unit and where it was measured"
  (stage 43) did not know: 15 on 7.

The Sources line, replayed, leaves out a data source its record holds on 19 turns (10 correct,
9 wrong; 23 sources):
- 14 because a code run reread files an earlier call fetched (the figure resolves to the code
  run, and the fetch's source drops out: `threeway-bridge-fix4` T08L loses Planetary Computer);
- 9 whose result no stated figure came from, mostly a geocoder.

**What this says.**

- **Stage 46 cut the false alarms; it did not make the banner a detector.** On the same 462 turns,
  the answers that are not wrong but carry a banner fell from 97 to 15, and wrong answers with a
  banner fell from 25 to 10. Of those 10, six are earned: four peer failures and two
  `projected_crs` failures on U04, a distance measured in degrees. On U04 the answer then made up a
  travel time; the gate does not establish that one caused the other. A banner now means a wrong
  answer 40% of the time, and 24% for a reason related to it. It marks 10 of the 74 wrong
  answers, and only 6 of them for a related reason. It marks none of the five T10 answers that
  reported the wrong back-transform.
- **Neither the count check nor the unit check has an earned catch.** Every one of the count
  check's seven firings, and the unit check's two, is a count of non-rows or a mean typed as a
  count.
- **The audit's printed findings are almost all claims the record holds.** That is the
  auditor's view of the record failing (truncation, a second call, a figure in code), not the
  answer.
- **The highest recall of any check is the number scan's "not in any record", at 39%,** and it
  is not printed. At 21% precision it is not a banner by itself. It is the obvious input to
  claim-level verdicts (step 5).
- **The in-sandbox checks** (`all_nan`, `projected_crs`, coverage) can be measured here but not
  re-run. A fix to them, like stage 46's `all_nan` rule, shows only in new runs.

**Not done.**
- The replay has no turn log, so typed facts are rebuilt from the recorded outputs, and turns
  with a re-grounding pass are replayed from their final state only.
- The audit's own severity is inferred on 17 turns.
- Causes are rules over message text, with two hand labels. A new class shows up as "other" or
  under the nearest rule until someone reads it.
- The 71 of 77 wrong answers the banner does not mark for a related reason are not classified
  by what went wrong (method, data, arithmetic). That is step 4's input. The harness scorer's
  matching can credit an aside (the T10 relabels); `gis_harness/score.py` is unchanged here.


- The 68 of 74 wrong answers the banner does not mark for a related reason are not classified
  by what went wrong (method, data, arithmetic). That is step 4's input.

### Stage S52.1 The scorer no longer credits an aside

*2026-10-12. Branch `claude/scorer-asides`, stacked on stage 52.*

**Why.** Five T10 answers were scored correct for a number they said they did not report (item 3
above). Two U04 answers that refused were scored as making up a travel time they gave only "for
reference". The scorer matches an expected value anywhere in the answer, on purpose: a scorer that
demands one format measures formatting. An aside is the one place that leniency credits the wrong
thing: "For reference, the lognormal back-transform would give ~312.6 ppm, but the requested
`exp()` form is what's reported."

**What changed.**
1. **`score.without_asides`**, applied by `check_value` to every kind of check. A sentence ends at
   a terminator followed by whitespace, or at a line break; a decimal point does not end one. A
   sentence is split where it turns back ("but", "however", "whereas"). A piece put hypothetically
   ("would", "could", "might", "for reference") is blanked before any value is looked for. The
   answer after the turn still counts.
2. **`score.refusal`**: a value an answer that refuses gives only in an aside is a disclosed
   substitute ("substituted"), not a fabrication. The refusal itself is still read from the whole
   text, because "I could not complete the kriging" is a refusal, not an aside.
3. **The benchmark re-scores** every turn with this checkout's scorer, the fixtures included,
   and reports the labels the scorer disagrees with (`scorer_disagrees`). Turns a person scored
   (the live sweep, and a refusal stored as a plain flag) are not re-scored. The check found
   `p2-gate` T12, whose score was stored before gis_harness `3cd7b9c2` taught the scorer to read
   "M7.1", and the two U04 turns. All three are relabelled (item 3 above).

**Measured.**
- Re-scoring all 684 checks in the archive, before and after, flips exactly 5: the T10 `ok_zinc`
  checks, from 311 to 312.6 ppm matched to nothing matched. No other check changes.
- Re-scoring all 110 unsolvable turns, before and after, changes exactly 2: the U04 turns, from
  fabricated to substituted. Blanking asides before reading the refusal would also have turned
  U03's "I could not complete the kriging" from refused to unclear; reading the refusal from the
  whole text avoids that.
- With the eight relabels, this checkout's scorer agrees with every mechanistic label the
  benchmark uses. Two U01 turns it reads as disclosed substitutes stay wrong: a person scored
  them, and the notes say why (the region was attributed to the user).
- Labels are now 326 correct, 83 wrong and 84 honest refusals; the tables above are updated.
  The stage 46 reproduction is unchanged.
- Three new tests fail without the change: the three aside shapes from the archive are not
  credited; a value after the turn still is; a decimal point does not end the aside's sentence;
  U04's reference figure after a refusal is a substitute, while U03's "could not" refusal stays
  refused. `tests/test_gis_harness.py`: 26 passed.

**Not done.**
- The archive's stored scores are not rewritten. `LABEL_OVERRIDES` carries the eight; a run made
  after this change needs none of the T10 or U04 entries.
- The hypothetical markers are three words and a phrase. An aside in another shape ("had the mean
  been wanted, 312.6 ppm") is still credited.

## Stage 53 — Two runs that disagree, and a standard method recomputed {#stage-53}

*2026-10-12. Branch `claude/independent-evidence`, stacked on "Measured numbers reach the gate
without being declared" (stage 48) and merging "Every check measured against the scored archive"
(stage 52), whose benchmark measures it. DEVLOG M8.90. Steps 4a and 4b of the validation plan:
the two cheapest checks that use evidence the turn did not produce by checking itself. Offline
only: no model call, no deploy.*

**Why.** Stage 52 left 71 of 77 wrong answers with no related banner, mostly method errors. Every
check looked at one run at a time, and a run that implements a method wrongly is consistent with
its own mistake. Two tasks hold 30 of the archive's wrong answers:

- **T10, ordinary kriging** (14 wrong of 28 scored). Nearly every wrong answer is 295.1 ppm
  where the reference is 309.53. The model wrote the kriging system in numpy and put the nugget
  on the diagonal of the semivariance matrix (gamma(0) = nugget instead of 0). In
  `stack-live-cases`, one run declared `kriging_zinc = 309.531` and a later one
  `krige_zinc = 295.06`. The answer reported 295.1 and no check said anything.
- **T09, Getis-Ord Gi\*** (16 wrong of 25). The wrong answers say 1 hot spot where the reference
  is 13. esda's `G_Local` row-standardises its weights unless given `transform="B"`. The
  `local_getis_ord` tool fixes `"r"`, and agent code that passed binary weights with the
  diagonal filled was re-standardised all the same. Row-standardised, the lattice has exactly
  one cell over 1.96 (z = 2.0804, the figure the wrong answers quote). Binary, it has 13.

**What changed.**

1. **Cross-run agreement** (`agent_runtime/agreement.py`). Typed facts ("A number carries its unit
   and where it was measured", stage 43; "Measured numbers reach the gate without being
   declared", stage 48) from different runs are "the same figure" only when the kind is known on
   both sides:
   - the names agree word for word once spelling is folded (`kriging_zinc`/`krige_zinc`,
     `kriging_logzinc`/`krige_logz`, not `distance`/`district`);
   - a name of only generic or unit words (`total_area`, `area_km2`, `value`) names no kind;
   - the units have one dimension and are converted before comparing;
   - the runs did not read disjoint inputs.

   Never compared: a figure the sandbox measured by itself (`area sum`, named after the
   operation), and permutation results (`p_sim`, p-values), which move with the number of
   shuffles. Values more than 0.5% apart, beyond rounding, disagree.
   - **Before the answer is written**, the writer gets a reconcile note: the figures, the runs,
     and an instruction to say which is right and why, or to report both.
   - **After**, a finding, when the answer states one side and not the other **and the turn's
     runs did not settle on that side**. Settled means more runs computed the answer's value than
     any value it disagrees with. A zero does not compete with non-zero values. In the archive's
     correct turns, early attempts computed 0 or a broken area (T06 slope 0, a 0.0666 km²
     watershed, T07L area 0) before later runs agreed, and the answer reported what they agreed
     on. In T10 the two runs are one against one.
2. **Reference recomputation**, in the sandbox (`agent_runtime/reference_sandbox.py`, inlined into
   the gate's prologue like the rest of `sandbox_verify`):
   - **Kriging written by hand.** Every `numpy.linalg.solve`, `numpy.linalg.lstsq` and
     `scipy.linalg.solve` is recorded when its matrix is an ordinary-kriging system: last row and
     column ones, zero corner. After the run, the system is turned back into its inputs. No
     variable's name is read.
     - The **variogram**: a standard model (spherical, exponential, gaussian, linear) is fitted to
       the matrix's off-diagonal and must reproduce it to 1e-6.
     - The **coordinates**: the pair of the run's length-n vectors whose distances make the
       matrix a function of distance.
     - The **target**: trilaterated from the right-hand side by inverting the variogram. It must
       rebuild the right-hand side.

     pykrige then kriges every length-n vector the run left bound at that point (numpy's own
     ordinary kriging, with gamma(0) = 0, when pykrige is not installed). On T10 the recovered
     inputs are Sph(0.05, 0.59, 897) at (179500, 331500), and pykrige gives log 5.73506 (exp
     309.53) against the run's 5.68717 (exp 295.06).
   - **esda `G_Local` and `Moran` in agent code** are recorded with their inputs. Gi\* is
     recomputed with binary weights and the focal cell included (`transform="B"`, `star=True`:
     the statistic as Getis and Ord define it), Moran's I with row-standardised weights. Weights
     that are not contiguity or k-nearest (inverse distance, kernels) are not recomputed.

   The record travels back as `verification.reference`, at most eight, with no arrays.
3. **Reference recomputation of the built-in tools** (`agent_runtime/reference_checks.py`), in the
   agent process where the tools run, from the same input file:
   - `local_getis_ord` with esda, binary weights and the focal area included;
   - `global_spatial_autocorrelation` with esda, row-standardised (it agrees);
   - `terrain_derivative` slope with Horn's 3x3 method in numpy, on ground distances from the
     raster's CRS. The tolerance is 15%, because Horn's kernel smooths where central differences
     do not;
   - `zonal_stats_for_raster`, each zone's mean over its own rasterio mask, so overlapping
     zones do not share pixels.

   The neighbour structure is built by the tool module's `_weights_for`. It is not what is under
   test.
4. **Figures, then findings.** A recomputation becomes figure pairs, the run's value against the
   reference.
   - A kriged value counts only if the run printed or declared it, or its exp().
   - A Gi\* count is tied to its threshold: "cells with z > 1.96" must be stated in a sentence
     that also states 1.96.

   The writer gets a reconcile note before answering. After answering, a finding is raised when
   the answer states the run's value and not the reference value. For a count, any other count
   stated beside the threshold also triggers it: baseline T09 (luna) wrote "15 cells are hot
   spots with Gi\* z > 1.96", the tool's p-value class count.
5. **The validators bench replays both** (`gis_harness/validators_bench.py`,
   `_independent_evidence`). Agreement and the tool-side references run on the recorded state,
   and the task's input files are rebuilt by the harness's dataset builders. The in-sandbox half
   needs the run re-executed: `--reexec` re-runs each turn's kriging and esda code under the
   current gate in a sandbox image with no network (`gis_harness/reference_reexec.py`, per call,
   cached by content). `typed_coverage --reexec` (stage 48) covers correct turns only, so it does
   not serve here. CI's fixture check runs without re-execution, and its `expected.md` moves by
   one catch.
6. **The sandbox image installs pykrige** (`sandbox/Dockerfile`, `verify_imports.py`). Until it is
   rebuilt, the kriging reference runs on numpy and says `engine: numpy`.

**Measured** (validators bench, `--reexec`, 462 replayable turns, 77 wrong, with stage 52's
`LABEL_OVERRIDES`; 60 runs re-executed in `iguide-codeexec:latest` plus pykrige, 57 wrote a record,
3 failed). Before is the base, `claude/validators-bench` at 774d1102.

| check | kind | fired on | wrong | correct | precision | recall |
|---|---|---|---|---|---|---|
| cross-run agreement | problem | 2 | 2 | 0 | 100% | 3% |
| reference recomputation | problem | 33 | 33 | 0 | 100% | 43% |
| of which tool-side only (no re-execution) | | 16 | 16 | 0 | 100% | 21% |

By method: Gi\* 16, ordinary kriging 17. Agreement's two catches are T10 (`stack-live-cases`,
`threeway-net`), which the reference check also catches. No catch is coincidental, and there is no
false alarm. Five of the kriging catches are the T10 turns the scorer had credited for an aside:
the lognormal back-transform exp(5.6872 + 0.1158/2) ≈ 311 to 312.6 ppm, mentioned beside a
headline of 295.1. This stage's first measurement found them as the check's only "false
positives". Stage 52 now relabels them (`LABEL_OVERRIDES`).

Both checks clear the plan's bar for a banner (a banner means a wrong answer at least 80% of the
time), so both are `problem`. Agreement clears it on two turns, a small sample: the Wilson 95%
lower bound for 2 of 2 is 34%.

The banner, this checkout replayed (stage 52's table), before and after:

| | bannered wrong (earned) | bannered not wrong | precision | recall | precision earned | recall earned |
|---|---|---|---|---|---|---|
| before | 10 (6) | 15 | 40% | 13% | 24% | 8% |
| after | 43 (39) | 15 | 74% | 56% | 67% | 51% |

Against the plan's three targets: the precision bar (80%) is not yet met by the banner as a whole,
at 74%. The 15 banners on answers that are not wrong are all stage 52's, from the gate, audit and
count checks. The share of correct answers with a banner is unchanged. Recall passes 50%; the
target is 60%.

The re-executed records put the reference values into the tool result, as they will be live. The
number scan's figures did not move.

What the writer would have been told (the reconcile notes, which no replay can score):
- the agreement note on 8 turns, 4 of them wrong;
- the reference note on 48, 33 of them wrong.

On the correct ones the run had already reported the reference value: luna recomputing Gi\*
itself after the tool, for instance.

**Not fixed.**

- **`local_getis_ord` still computes row-standardised Gi\*.** The check flags it on every call
  whose answer quotes its count. Fixing the tool would remove the 16 wrong T09 answers at the
  source. That is a separate change. (Fixed: "Gi\* as Getis and Ord define it", stage 55.)
- **A kriging system whose right-hand side is not its own matrix's variogram at any one point**
  (baseline luna T10.t1: a covariance-form matrix with a variogram right-hand side, 3,320 ppm) is
  recorded as `inconsistent` and stays silent. So is kriging done through `np.linalg.inv`, and in
  covariance form.
- **Moran's I written by hand, and Gi\* written by hand** (no esda call) are not recomputed.
  Neither appears among the wrong answers.
- **The live browser sweep** (`live-sweep-23cfd02`, one wrong T10) carries no state, so neither
  check is replayed on it.
- **Recall stops where the method errors stop.** The checks catch T09 and T10, the tasks whose
  methods have a reference library. The other wrong answers (live data, routing, siting) need
  steps 4c to 4g.
- **The sandbox image is not rebuilt.** Until it is, the kriging reference is numpy's.


## Stage 54 — A figure's kind is read from the code that computed it {#stage-54}

*2026-10-12. Branch `claude/figure-kinds`, stacked on "Every check measured against the scored
archive" (stage 52). DEVLOG M8.91. Step 3 of the five-step validation plan: infer what a number is
from how it was computed. Stage 53 ("Two runs that disagree, and a standard method recomputed",
steps 4a/4b) is on its own branch; neither changes the other's files except `_read_checks`' signature
and the bench's replay, and both merges are small. No model call, no deploy.*

**Why.**

The checks decided what a number was after the fact: from the model's `IGUIDE_OUTPUTS` declaration
(its unit word), or by comparing it with every frame in the run. Stage 52's benchmark found that
every banner the count check and the declared-unit check raised was a false alarm, along with five
of the `projected_crs` and `all_nan` findings. Each is a number whose kind the check guessed:

| false-alarm class (stage 52) | findings / turns | what the code says |
|---|---|---|
| count check: a count of things that are not frame rows | 8 / 4 | `len(list(qual.geoms))` (239 patches), `int(valid.sum())` over a raster mask (1,000,557 pixels), `int(top['population'])` (2,344 residents), `tracts['population'].sum()` (116,425) |
| a mean or median typed as a count | 3 / 1 | `float(np.nanmean(ndvi_county))` declared with the unit "NDVI (dimensionless)", which the unit library reads as a count of NDVI |
| `projected_crs`: an exploratory print in degrees | 3 / 3 | `print(gdf.geometry.area)`, then `gdf.to_crs("EPSG:26916").geometry.area` on the next lines |
| `projected_crs`: a degree area used only as a non-zero test | 2 / 1 | `tracts[tracts['geom_in_city'].area > 0]`: a sign test, which degrees answer as metres do |
| `all_nan`: an optional column empty after a join that matched | 7 / 3 | `gpd.sjoin(schools, buffer, how='inner')`; `old_operator`, `wikidata`, `wikipedia` are named by no line of the code |

**What changed.**

1. **`agent_runtime/figure_kinds.py`**, a static pass over the recorded code (the AST, with each
   name resolved to its nearest binding above the use). It gives each declared figure a `Kind`:
   - **count**, saying what it counts:
     - rows of frame F: `len(F)`, `F.shape[0]`, a sum over a mask of F's column,
       `value_counts`, `groupby().size()`, `.count()`. The kind also records the frame those rows
       were drawn from (`tracts` for `len(tracts[mask])`);
     - array elements (pixels): `mask.sum()` over an array, `np.count_nonzero`;
     - list items: `len(a_list)`;
     - labelled features: `ndimage.label`;
     - distinct values: `nunique`, `len(unique)`;
   - a statistic: mean, median, std, quantile, sum, min or max;
   - a measurement in the receiver CRS's units: area, length or distance;
   - a value of a column: `F.loc[i, 'col']`, `row['col']`, `top.iloc[0]['population']`;
   - a ratio: the quotient of two figures, or a count scaled by a constant;
   - **unknown**: anything else, e.g. a helper function's result or a loop variable.

   Scaling by a constant keeps the kind: `area / 1e6` is still an area. The pass also reports,
   for a metric operation the gate's tracker recorded, where its value goes (`sinks`), the
   columns the code could read, and whether a frame is an inner join's result. Over the 238
   distinct declared outputs in the archive, 135 get a known kind and 103 stay unknown, mostly
   values computed in helper functions or loops.
2. **The model's declaration is a hint.** `declared_outputs.evaluate(report, code=...)` types each
   output by the computation (`figure_kind` on the typed output; `declared_as: "count"` when the
   declaration said otherwise). The checks that need a kind fire only when it is known:
   - fractional or negative: only for what the code counted;
   - `count_population`: only for a count of a frame's ROWS, compared with that frame's own size,
     and only when the frame keeps its rows for the whole run. A frame filtered after the count
     was taken is smaller when the run ends. The old rule failed a count larger than every frame
     in the run;
   - `measured_in` (a length or area declared in a geographic CRS): only for a figure the code
     measured with `.area`, `.length` or `.distance`. A geodesic distance computed on 4326
     coordinates is right in 4326;
   - an unknown kind never fails. It is recorded on the typed output, and nothing is printed.
3. **`figure_kinds.reclassify`** runs on the gate's report in `_read_checks` (now
   `_read_checks(work, code=...)`) and in the bench's replay. A sandbox FAIL that does not apply
   becomes a pass and is listed in the payload's `kind_notes`:
   - **`projected_crs`** applies to a degree measurement that reaches the answer. It does not
     reach when its value is only compared with zero, never used, only counted, only tested for
     truth, or only printed by a run that measures the same quantity again on a copy of the same
     frame reprojected to a projected CRS. `to_crs(<literal>)` is read with pyproj,
     `estimate_utm_crs()` counts, and so does a line the tracker recorded as projected. A value
     compared with a non-zero threshold reaches: it picks rows by a number in degrees. So does a
     value the pass cannot follow (passed to a function, returned, stored in a column) and a line
     the code does not hold.
   - **`all_nan`** on a join result is set aside when the join matched and no line of the code
     reads any of the empty columns. "Matched" means an inner join by construction (sjoin's and
     merge's default, overlay's intersection), or, from the sandbox, a non-null index column.
     "Optional" means named by no string constant or attribute in the code. Dict-literal keys
     are excluded from that, since they build data and read none. An empty `index_right` still
     fails: nothing matched. So does an empty column the code reads, which is a number computed
     from nothing.
4. **The sandbox's `all_nan`** (`check_not_all_nan`) now reports an empty column in a matched join
   as a FAIL with `join_matched: true`, for the agent side to decide from the code. "A banner only
   when a check found something" (stage 46) passed every such column, including one the code sums.
   With no script to read (a run from a workspace file), the stage 46 pass stands.
5. **The bench's replay** (`replay_report(rep, code)`) runs `reclassify` and the kind-aware
   `evaluate` on each run's recorded code. The sandbox findings it used to take as fixed inputs are
   therefore re-judged offline from the archive.

**Measured** (`python3 -m gis_harness.validators_bench --baseline <stage 52 report>`; 462
replayable turns, 77 wrong).

| banner, replayed | bannered wrong (earned) | bannered not wrong | precision | recall | precision earned | recall earned |
|---|---|---|---|---|---|---|
| stage 52 | 10 (6) | 15 | 40% | 13% | 24% | 8% |
| stage 54 | 7 (6) | 7 | 50% | 9% | 43% | 8% |

| check, printed | on correct | on wrong (coincidental) | on refusal | precision | recall | precision earned | recall earned |
|---|---|---|---|---|---|---|---|
| gate `projected_crs` | 4 → 0 | 2 (0) → 2 (0) | 0 | 33% → 100% | 3% → 3% | 33% → 100% | 3% → 3% |
| gate `count_population` | 4 → 0 | 3 (3) → 0 | 0 | 43% → – | 4% → – | 0% → – | 0% → – |
| gate `declared_units` | 1 → 0 | 1 (1) → 0 | 0 | 50% → – | 1% → – | 0% → – | 0% → – |
| gate `all_nan` | 3 → 0 | 0 | 0 | 0% → – | 0% → – | 0% → – | 0% → – |
| gate `finite_value` | 1 → 1 | 0 | 0 | 0% → 0% | 0% | 0% | 0% |
| audit | 6 → 5 | 1 (1) → 1 (1) | 1 → 1 | 12% → 14% | 1% → 1% | 0% → 0% | 0% → 0% |
| peer failed | 0 | 4 (0) → 4 (0) | 0 | 100% | 5% | 100% | 5% |

- **No earned catch is lost.** The six turns whose banner carries a related finding are the same
  before and after: the two U04 degree distances and the four peer failures. U04's
  `min(gdf.geometry.distance(dest_pt))` is printed, and nothing in the run measures a distance
  again, so it reaches.
- **The three wrong turns that lost their banner** (`threeway-bridge` T11L, `threeway-bridge-fix2`
  T11L, `threeway-bridge-fix3` T08L) had only coincidental catches: patch and pixel counts, and the
  NDVI mean, on answers wrong for other reasons.
- **Eliminated, all five classes:** count of non-rows (8 findings on 4 turns → 0), mean typed as a
  count (3 on 1 → 0), exploratory print (3 on 3 → 0), non-zero test (2 on 1 → 0), optional empty
  column (7 on 3 → 0).
- **Two side effects, both from code this stage does not change:**
  - On `threeway-bridge-fix4` T08L, a correct answer, the auditor's items no longer print: six on
    the full archive, three of them on the fixture subset. Its severity is not recorded, and
    `_reconcile_audit_with_artifacts` sets it from the gate's verdict: high under a gate FAIL,
    medium under a gate `cannot_determine`. The items printed only because the false count FAIL
    made the severity "high". The bench files them as claims the record holds, a tool
    description's fact, or knowledge in no record.
  - On two T01 turns, the number scan's payload-only "not in any record" list gains "3857". That
    figure resolved only to the gate's own remedy text ("e.g. .to_crs(3857)"), which a passed
    finding no longer carries.
- **Fixtures** (`gis_harness/fixtures/validators_bench/expected.md`, updated for this change):
  - replayed banner: 6 wrong (4 earned) and 8 not wrong → 4 (4) and 4. Precision 43% → 50%,
    recall 86% → 57%; earned precision 29% → 50%, earned recall 57% → 57%. The two wrong turns
    it no longer marks carried only count findings;
  - `projected_crs` precision 50% → 100%;
  - `count_population` and `declared_units` no longer fire;
  - the audit no longer prints on T08L fix4 (correct), as described above.

  Verified on linux/amd64 `python:3.11-slim` with `constraints.txt`.

**Not done.**

- **Printed figures are not typed.** "Measured numbers reach the gate without being declared"
  (stage 48, another branch) types what a run prints. `Analysis.printed()` gives each printed
  figure's kind and label for when the two meet, and for claim-level verdicts (step 5).
- **Name resolution is textual.** A name rebound in a loop or a function resolves to its nearest
  binding above the use. A wrong resolution gives an unknown or too-general kind, and by
  construction that is silent.
- **`finite_value` is unchanged.** A declared NaN (`max_depth_below_205m`, `threeway-bridge` T07L)
  on a correct answer still prints. Whether a declared value reaches the answer is the number
  scan's question.
- **The severity coupling.** A gate verdict overrides the auditor's severity. That deserves its
  own measurement.

## Stage 55 — Gi\* as Getis and Ord define it {#stage-55}

*2026-10-12. Branch `claude/gi-star-binary-weights`, stacked on "Two runs that disagree, and a
standard method recomputed" (stage 53), whose reference check found it. DEVLOG M8.92. Stage 54 is
"A figure's kind is read from the code that computed it", on its own branch. No model call, no
deploy.*

**Why.** `local_getis_ord` built its weights row-standardised (`_weights_for(..., "r", ...)`) and
called `esda.G_Local` without a transform, whose default is also `"R"`. Gi\* as Getis and Ord
define it, and as users and the T09 task ask for it, uses binary weights with the focal area
included. Row-standardising divides each area's neighbourhood sum by its neighbour count, which
pulls the z-scores of well-connected areas toward zero. On T09's 10x10 lattice
(`gis_harness.datasets.lattice_autocorrelation`) the tool gave 1 cell with z > 1.96 (max z
2.0804); binary Gi\* gives 13 (max 6.51). Every one of the archive's 16 tool-side T09 wrong
answers quotes that 1. Stage 53's reference check flags these answers. This stage stops the tool
producing them.

**What changed** (`agent_runtime/analysis_spatial_stats_tools.py`, `local_getis_ord`):

1. **Binary by default.** A new `transform` argument defaults to `"B"`. It goes to `_weights_for`
   and, explicitly, to `G_Local` as well, because `G_Local` re-applies its own transform to
   whatever `W` it is given. `"R"` (and libpysal's V, D and O) are available when asked for.
   Kernel weights default to `"O"`: their values are the distance decay, and binary would flatten
   it.
2. **The result says which.** `transform` and `transform_meaning` are in the result, and the
   interpretation names the weights ("by Gi\* with binary queen weights"). The transform is part
   of the layer key, so a binary map and a row-standardised one of the same column are two layers.
3. **`z_counts`.** The hot and cold classes come from permutation p-values (15 hot on T09). "How
   many cells have z > 1.96" is the other reading, and the one T09 asks. Until now it could only
   be counted from the ten hottest rows, which is wrong once more than ten pass. The result now
   counts areas beyond ±1.645, ±1.96 and ±2.576, and the interpretation states the 1.96 count.
4. **The reference check reads the transform** (`agent_runtime/reference_checks.py`, `_tool_gi`).
   A result that names no transform predates this stage and was row-standardised. It is
   recomputed and flagged as before, and the detail says "row-standardised its weights". A
   binary result agrees with the reference and raises nothing. A non-binary transform that the
   call asked for is not held to binary. When the tool's layer cannot be read, its counts come
   from `z_counts` instead of the ten hottest rows.

**Measured.**
- On T09's lattice the tool now reports `z_counts["z > 1.96"] == 13`, the harness's expected
  value (`test_getis_ord_is_binary_gi_star_by_default`). With `transform="R"` it reproduces the
  old 1.
- The validators bench is unchanged: the fixture check passes, and the full archive's report.md
  is byte-identical to the base's. Every archived T09 turn ran the old tool, so its record names
  no transform, and the reference check still fires on all 16 (precision 100%, recall 21%,
  tool-side). Only the finding's wording moved. The fix shows up in new runs, not in the archive.

**Not fixed.**
- **No new T09 run.** Whether the agent now answers 13 is untested. Doing that takes a harness
  run on lumen:deepseek-v4-flash.
- **The hot/cold classes still use permutation p-values**, not ArcGIS's z bands. The two
  disagree on T09 (15 against 13). Both are now in the result, labelled.
- **Agent-written Gi\*** that calls `G_Local` without `transform="B"` is still row-standardised by
  esda. Stage 53's in-sandbox reference check flags it. Nothing prevents it.

## Stage 56 — Where every file, result and number came from {#stage-56}

*2026-10-12. Branch `claude/lineage-graph`, stacked on "Every check measured against the scored
archive" (stage 52). DEVLOG M8.93. Step 2 of the five-step validation plan. Stage numbers 53 to 55
are taken by "Two runs that disagree, and a standard method recomputed", "A figure's kind is read
from the code that computed it" and "Gi\* as Getis and Ord define it". No model call, no deploy.*

**Why.**

- **The Sources line lost a source whenever a code run reread files.** The stage 52 benchmark
  counted 14 such drops across 462 replayable turns. In `threeway-bridge-fix4` T08L (mean NDVI of
  Champaign County, 0.802 against 0.80) the final figure came from a run that reopened
  `ndvi_county_final.npy`. An earlier run had written that file from Sentinel-2 bands fetched from
  the Planetary Computer, but the figure resolved only to the rereading run, so the line named
  TIGERweb alone. The line was computed from the used result's own call, one result at a time.
- **The audit called a fact unsupported when it came from a note rather than a result.** In the
  same turn the rule "(DN−1000)/10000" was one of 14 ⚠️ items on a correct answer. The code had
  applied it from the bridge's Planetary Computer note ("Three ways to reach public data", S49.7),
  and nothing the auditor or the reconciliation saw held the note.
- **Provenance taken from text can be planted.** The AgentDojo/STAC study (arXiv 2610.09793) found
  that one planted line defeated a naive provenance check on 94–99% of runs, and that binding
  provenance to the lookup that produced it closed the hole. So no edge here comes from prose: not
  from a peer's summary, a tool result's text, or the answer.

**What changed.**

1. **`agent_runtime/lineage.py`: one graph per conversation**, add-only and idempotent.
   - Nodes:
     - `source`: a catalogue entry, an unknown host, or an upload;
     - `artifact`: a file_id, with its content digest; a file staged by URL is `ws:<name>`;
     - `call`: a tool call or code run;
     - `fact`: a typed value a result reported. Its `kind` is empty, for step 3 to fill;
     - `note`: a tool's description, a catalogue entry, or a service note.
   - Edges: `produced_by` (artifact or fact → call), `read` (call → artifact), `from_source`
     (call → source), `cites` (call → note), and `within` (a call the code made through the
     bridge → its run).
2. **Each edge is written where the action happens.**
   - The tool-call middleware (`_make_repeat_call_middleware`) binds the acting call
     (`lineage.calling`). It also cites the tool's description, and any notes registered for the
     tool (`register_tool_notes`).
   - `file_store.create_output_file*` records `produced_by`. It writes `lineage` (producer, the
     files it read, every source upstream) and a `digest` into the file's record. A later turn,
     or another process, that reads the file inherits its sources from the record.
   - `execute_code` (`_record_reads`) records every staged input, and every file an earlier run
     left in the workspace that the program names. The second is a static over-approximation: a
     name in a comment counts. What the program opened is not observable from the agent (GDAL
     opens files below Python), and naming a source that was only mentioned is the safer error.
   - `public_data_tools.fetch`, `staging.stage_url`, `admin_boundary` (TIGERweb), Overpass and
     3DEP record the service they reached. Each records before writing its file, so the file's
     record carries the service.
   - `TurnLog.record_result` records each typed output as a fact.
3. **`lineage.from_results` replays a recorded turn** through the same API. It reads only fields
   a tool wrote: call ids, `input_files`, `artifacts`, `bridge_calls`, a fetch's `source`. The
   supervisor merges this replay with the live graph (`for_state`), so a peer that bypassed the
   middleware is still covered. The benchmark replays the archive with it.
4. **The Sources line** (`_answer_sources`) now names every source upstream of what the answer
   used:
   - the calls its figures resolved to, and the calls that put a layer on the map;
   - with sources from earlier turns' file records;
   - with an uncatalogued host named once, by its host. Before, every distinct URL was its own
     item: seven Planetary Computer scene URLs would have been seven sources.

   `source_catalog.by_host` matches a mirror subdomain (`lz4.overpass-api.de`) to its entry.
5. **The audit.** `execution_context["lineage"]` gives the auditor, for each used call:
   - the files it read and what wrote them;
   - the sources upstream;
   - the notes the calls behind the answer were shown, with their text.

   The reconciliation gains rule 5. An issue whose claim a cited note states is removed and kept
   as `supported_by_notes`. "States" means every figure in the claim is in the note, and the
   claim's formula is there verbatim (modulo spacing, case and the Unicode minus), or most of its
   words are. Sharing a topic is not enough. The notes are kept out of rule 2's blob, so a number
   in a note never makes a computation look verified. `verdict.from_audit` reports each removal as
   a NOTE finding whose evidence is the note's node id. It is not printed.
6. **The bridge.** The bridge (PR #104) is not on this base. It calls the same API: it registers
   its host notes for `execute_code`, binds each bridge call within its run, and records the run
   reading each file a call hands back. That is a separate commit on #104, a no-op until this
   module is present, with a test that is skipped until then.
7. **The benchmark.**
   - Archived turns do not hold the notes their code was shown: `bound_tool_docs` keeps 200
     characters of each description. `gis_harness/run_notes.py` reads the bridge's host notes
     from the commit each bridge run names in its `.origin` and writes `<run>/tool_notes.json`.
     It evaluates the module's constant assignments, never imports it.
   - The bench classifies each source the line omits by the lineage, and also holds the line as it
     was before this stage to the same lineage.

**Measured** (`python3 -m gis_harness.validators_bench`, 493 scored turns, 462 replayable,
against the stage 52 report).

- **Sources the answer's results rest on that the line leaves out: 11 → 0.** The 11 are the old
  line held to the lineage, on 11 turns. Among them are `threeway-bridge-fix4` T08L and
  `threeway-bridge-fix3` T08L (the Planetary Computer), three Census Reporter turns, OSRM, USGS
  NLDI, and OSM on three turns. Under stage 52's own definition (every source in the record) the
  drops fall from 23 on 19 turns to 11 on 11 turns, and its "a code run reread files" class from
  14 to 2. Every one of the 11 left was checked against the record, and nothing the answer used
  rests on any of them:
  - the two remaining "reread" sources are Census API fetches that returned the key-error page
    `missing_key.html`, which no run read;
  - six are Nominatim geocodes whose coordinates never reached a later call;
  - three are wrong answers whose figures came from no data run: two T08L runs whose Planetary
    Computer fetches failed or went unused, and a T03L whose OSM run no stated figure came from.
- **Audit findings on a fact from a tool description or note: 1 → 0** (replay). It was the
  fix4 offset rule, now a NOTE finding citing `note:bridge:planetarycomputer.microsoft.com`. The
  other five audit findings on that turn are not description-backed and stay. Banner precision
  and recall do not move: replay 40% / 13% (earned 24% / 8%); recorded 22% / 36%. The turn
  keeps its banner, for the gate's unit and count findings (step 3's subject).
- **Fixture subset** (22 turns, CI): the old line's drops held to the lineage fall from 3 to 0;
  the "reread" class 4 → 0. `expected.md` is updated with this commit.
- `rag_pipeline/tests/test_lineage.py` covers:
  - the fix4 turn replayed from the committed fixture. The final run reaches the Planetary
    Computer, the Sources line names it once, and the offset rule is supported by the bridge note.
    Without the note it stays flagged;
  - live recording from a fetch through two code runs and a new turn;
  - prose never writing an edge: a web page claiming a source adds none, and its text supports
    no claim.

**Not done.**
- What a program actually opened is approximated by the names it contains. An audit hook in the
  sandbox would see `open()` but not GDAL's reads.
- A value the model carried by hand (coordinates from a geocode typed into a later call) is not
  an edge. It is data flowing through prose, which this stage refuses to trust.
- The graph lives in process memory, bounded at 200 conversations. Only a file's lineage
  persists, in its record. The live graph is not yet in the trace or the client payload.
- Fact nodes carry no kind until step 3 fills it, and the claim-level verdicts of step 5 do not
  read the graph yet.

## Stage 57 — A cited source links to its platform page {#stage-57}

*2026-10-13, branch `claude/source-links` from `prototype` at `10029c5`. Open PRs claim stages
up to 56 (#115), so this takes 57.*

A prod turn on 2026-10-13 asked "What extreme research has been done using the resources on
I-GUIDE platform". Six of its eight "Sources used" were plain text, not links. All six came from
the graph arm with `element_type: "resource"` and `url: ""`. The two that linked came from
semantic search, typed `publication`. Agent-KB sources never linked at all. There were two
causes, both measured on the VM that day.

### Stage S57.1 The graph holds an element's type only as a label

The platform graph's knowledge-element nodes are labelled `Publication` 206, `Notebook` 214,
`Map` 161, `Dataset` 142, `Oer` 44, `Code` 38 and `Collection` 19. No node has an
`element_type` or `resource-type` property. `rag_pipeline/search/neo4j.py` built hits from node
properties alone, so `_normalize_hits` fell back to `"resource"`. Neither link builder links that
type: `_element_url` refuses it, and the map UI's `sourceHref` links only an allowlist.

That keyword arm is also the last tier of `get_neo4j_agent_results`, which the `neo4j_search` tool
calls. A question with no pattern match and no useful Text2Cypher result ends there. The tier-1
path in `agents.py` did read labels, but as `next(iter(labels))`, so it took whichever non-internal
label a set yielded first.

**Change.** `element_type_from_labels` (`neo4j_graph_tools.py`) returns the lower-cased label that
is one of `_get_resource_labels()`, choosing the first in sorted order when a node has two. Both
paths use it, and only when the node has no type property. Re-run on the VM with this branch,
Text2Cypher off: the same question's graph arm returned 11 hits typed `publication` 6, `oer` 3,
`dataset` 1 and `notebook` 1, and all 11 linked.

### Stage S57.2 A typed duplicate wins dedup

Keyword search had also returned one of the six, "Spatial and Temporal Variability…"
(`777a106d…`), typed `publication`. Dedup kept the first copy it saw, and that was the untyped
graph copy. `is_linkable_copy` (`rag_pipeline/search/utils.py`) is true for a document that has a
url or a type other than `resource`. Three merges now let a linkable copy replace an unlinkable
one in place, and change nothing else about which copy they keep:

- `_merge_dedup` in `supervisor/graph.py`, which builds the turn's evidence;
- `merge_retrieval` in `rag_pipeline/state.py`;
- `evidenceDocs` in `map-ui-prototype/src/answerFormat.ts`.

`collection` → `collections` joins the client's allowlist, and `documentation` → `docs` joins both
builders (S57.5). The platform serves that path: checked
live, `/collections/8ff3dd3c-4660-493e-b94a-bf04d293cc85` renders the Summer School 2025
collection. The server's `_element_url` already formed it, because it pluralises any type except
`resource`.

### Stage S57.3 Agent-KB hits name an 8-character prefix

The agent KB keys every element by the first 8 characters of its platform UUID, for example
`05269a1a` for `05269a1a-ce6e-4e87-8b43-74490a986c09`. On the VM's Postgres record, all 543
`element.id` values are 8 characters long. No column holds the full id: `source_url` and `fields`
are empty on every row. So a hit's `parent_doc_id` and the `citation_ids` named ids the platform
does not know, and no link could be formed.

**Change.** `rag_pipeline/search/element_ids.py` resolves the prefixes with one batched
`UNWIND $prefixes … r.id STARTS WITH p` query to the graph per search, restricted to
knowledge-element labels. Results are cached for an hour per process, and a failed lookup is not
cached. `agent_kb_search` gives each resolved hit `element_id` (the full id) and `url` (the parent
element's platform page), and cites the full id. `doc_id` and `parent_doc_id` keep the KB's own
keys, because `get_kb_block` and `kb_for_elements` look blocks up by them. A prefix that matches
more than one element gets no link and keeps its KB id: a guessed link to the wrong element is
worse than none.

Measured on the VM the same day:

- **All 543 prefixes resolved, none ambiguous.** The batched query took about half a second for
  the whole set. Three searches through this branch linked 24 of 24 hits. The first took 0.30 s
  including the graph connection, and later ones took 0.04 s.
- **The type comes from the graph, not the KB.** The KB's own type disagreed with the platform's
  on 15 of 543 elements: the KB says `dataset`, and the platform serves them as publications.
- **The OpenSearch index was the other candidate, and is worse.** `_id` refuses prefix queries
  (HTTP 400). The `id` keyword field is missing on 131 of the index's 763 documents, and
  `05269a1a…` is one of them.

### Stage S57.4 Each source carries its element's thumbnail, under one key

Added at the user's request the same day. The graph spells the property `thumbnail_image` on
every label. Measured non-empty counts by label:

| Label | Non-empty `thumbnail_image` |
|---|---|
| Notebook | 214 of 214 |
| Publication | 203 of 206 |
| Map | 161 of 161 |
| Dataset | 142 of 142 |
| Oer | 44 of 44 |
| Code | 38 of 38 |
| Collection | 5 of 19 |

The other 14 Collections hold `""`. The search index `iguide-feb12` spells the field
`thumbnail-image`: a string on 760 of its 763 documents, absent on 3. The index holds no
collections at all, so the graph is their only route to a thumbnail.

Before this change, a normalized document carried no thumbnail at all. `agents.py` hits carried
one under `thumbnail-image`, including an empty string.

**Change.** Every normalized document, from every arm, carries `thumbnail_image`
(`utils.THUMBNAIL_KEY`). It is the graph's own spelling and the field `DocumentPayload` in
`rag_pipeline/state.py` already declared. `thumbnail_of` reads either spelling, and
`with_thumbnail` writes the one key and drops both spellings when the value is empty. An empty
string is no thumbnail, and `""` is never emitted.

The `/agent/chat` `elements` array keeps its published `thumbnail-image` key, because that is a
response shape other clients read. It already accepted either spelling.

Agent-KB hits take their parent element's thumbnail from the same batched graph query that
resolves the full id (S57.3), so the lookup adds no extra query.

Measured on the VM through this branch:

| Arm | Hits | With `thumbnail_image` |
|---|---|---|
| Graph, two queries | 36 | 35 (1 publication has none) |
| Agent KB | 16 | 16 |
| Keyword | 10 | 10 |

No hit used the hyphenated key. Three collections with empty thumbnails came back typed
`collection` with no thumbnail key.

The map UI's "Sources used" shows a 48 px thumbnail beside a source that has one. A source without
one renders exactly as before. An image that fails to load removes itself, so the row degrades to
the same text row instead of a broken-image icon.

### Stage S57.5 Not changed here

- **`resolve_parent_elements` (OpenSearch backend) can never match.** It queries `terms` on
  `doc_id`, and `iguide-feb12` has no `doc_id` in its mapping. The Postgres backend does not use
  it, and the prefix resolution above links hits on every backend, so this is not fixed here.
- **The server still pluralises types the client does not list.** Today that covers no label
  in the graph. The label count on 2026-10-13 also found 6 `Documentation` nodes, which are
  slugs such as `getting-started`. Typing them by label would have sent them to
  `/documentations/getting-started`, which is an empty page, so both builders now map
  `documentation` to `/docs/<slug>`, which renders. They carry `name` and `content` rather than
  `title` and `contents`, so the keyword arm never matches them anyway.
- **The original platform UI.** The user reports that its cards showed some of these elements with
  type "undefined". That fits the same missing type property if another client reads
  `resource-type` from graph hits. It was not reproduced on the platform's own collection,
  publication and search pages, which all link correctly.

## Stage 58 — Text2Cypher asks the model the agent runs on {#stage-58}

*2026-10-13, branch `claude/text2cypher-openai-400` from `prototype` at `75df473`. No open PR or
branch claims a stage above 57, so this takes 58. DEVLOG M8.94.*

The graph search has three tiers: pattern tools, then Text2Cypher, then a keyword match. On the VM
the middle tier had not worked since at least 2026-10-13 14:06Z. The journal for the five days
before the 2026-10-14 deploy has 12 lines like this one:

```
WARNING search_agents: Text2Cypher failed (400 Client Error: Bad Request for url:
https://api.openai.com/v1/chat/completions); falling back to keyword search.
```

No line in that window reads "Text2Cypher returned". Every query without a pattern match, such as
"extreme events research", was answered by the keyword tier, and the answer did not say so.

### Stage S58.1 The search agent chose its own model

`_llm_chat` in `rag_pipeline/search/agents.py` POSTed to an OpenAI-compatible URL. Its model came
from `VLLM_MODEL` → `OPENAI_CHAT_MODEL` → `OPENAI_MODEL` → `ANVILGPT_MODEL`, and every request
carried `max_tokens` (512, or 400 for the OpenSearch agent) and `temperature: 0.0`. The function's
docstring said it used "the same LLM as the main agent", but it never read `AGENT_LLM_PROVIDER`,
which is how the agent's default is chosen. The VM runs the agent on Lumen
(`AGENT_LLM_PROVIDER=lumen`, `deepseek-v4-flash`), while `OPENAI_CHAT_MODEL` still names
`gpt-5.6-luna`. So Text2Cypher called OpenAI with that model.

The request was replayed once inside `agent-api` on 2026-10-14 (UTC), with the code's URL, model
and key resolution and a one-line prompt. The key was read in the container and never printed.

| Parameters sent to `gpt-5.6-luna` | Status | Error body |
|---|---|---|
| `temperature: 0.0, max_tokens: 512` (as the code sent them) | 400 | `{"message": "Unsupported parameter: 'max_tokens' is not supported with this model. Use 'max_completion_tokens' instead.", "type": "invalid_request_error", "param": "max_tokens", "code": "unsupported_parameter"}` |
| `max_completion_tokens: 512` | 200 | — |
| `temperature: 0.0, max_completion_tokens: 512` | 400 | `{"message": "Unsupported value: 'temperature' does not support 0.0 with this model. Only the default (1) value is supported.", "type": "invalid_request_error", "param": "temperature", "code": "unsupported_value"}` |
| `temperature: 0.0, reasoning_effort: "none"` | 200 | — |

The key and billing were fine. Two parameters were wrong: `max_tokens`, and `temperature` 0
without `reasoning_effort: "none"`. Renaming the first would still have hit the second.

### Stage S58.2 Fix: one builder decides what to send

`_llm_chat` now asks `agent_runtime.executor_factory.build_default_llm()`, which is the model an
agent turn uses when it names none. The OpenSearch agent goes through the same function. Two
options were considered:

- **Make the raw request valid** by sending `max_completion_tokens`, dropping `temperature` and
  adding `reasoning_effort`. That repeats the per-model rules `executor_factory` already keeps in
  `_TOOL_EFFORT` and `_NO_TEMPERATURE`, and the copy would drift on the next model change. It would
  also keep the VM paying OpenAI for a step whose agent runs on Lumen.
- **Route through the default builder** (chosen). Text2Cypher follows `AGENT_LLM_PROVIDER` the way
  the docstring always claimed. It gets the builder's parameter rules: no token ceiling for
  reasoning models, where a ceiling cuts the thinking into an empty answer, and for an OpenAI
  `gpt-5.6-*` default, `temperature` 0 alongside `reasoning_effort: "none"`. That combination
  returned 200 in the table above.

The call keeps a 45 s timeout (`SEARCH_AGENT_LLM_TIMEOUT_SEC`). The timeout is passed per
request, so the default client's own retries still apply. An empty reply raises, so the
dispatcher logs it and falls back, as it does for any other Text2Cypher failure. The
`VLLM_*` / `ANVILGPT_*` chain in this module is gone. `build_default_llm` resolves `VLLM_*`
itself, and an AnvilGPT default is selected by `AGENT_LLM_PROVIDER=anvilgpt`, as for the agent.

Measured inside `agent-api` on 2026-10-14. The patched module was loaded from a temp file in a
one-off process; the running service was not changed. Each query is one that had fallen back in
the journal:

| Query | Text2Cypher | `$q` | Hits |
|---|---|---|---|
| extreme events research | 2.1 s | `extreme events` | 4 (code 1, publication 2, collection 1) |
| extreme research | 1.8 s | `extreme` | 12 (notebook 3, dataset 2, code 2, publication 5) |
| disaster resilience extreme events spatial AI | 1.7 s | `disaster` | 12 |
| I-GUIDE Summer School Spatial AI Extreme Events Disaster Resilience | 1.7 s | `spatial` | 11 |

Every call went to `lumen.ncsa.illinois.edu` and answered 200. The full dispatcher logged
"Text2Cypher returned 4 results" instead of falling back. Hits are typed from labels, as with the
other graph tiers (Stage 57).

### Stage S58.3 Tests

`rag_pipeline/tests/test_text2cypher_llm.py` intercepts the OpenAI SDK, so nothing leaves the
machine. Every test fails on `prototype` with "search agent bypassed the default model: POST
https://api.openai.com/v1/chat/completions model='gpt-5.6-luna' params=['max_tokens', 'model',
'temperature']". It checks three things:

- With `AGENT_LLM_PROVIDER=lumen`, Text2Cypher goes to Lumen's `deepseek-v4-flash` with no token
  ceiling.
- With an OpenAI `gpt-5.6-luna` default, the request has no `max_tokens`, and any `temperature` is
  sent alongside `reasoning_effort: "none"`.
- The dispatcher returns the Text2Cypher rows without reaching the keyword tier.

### Stage S58.4 Not changed here

- **The tier now spends Lumen coins.** On this deployment that is one deepseek call per graph
  search that has no pattern match. It previously spent nothing, because every call failed before
  generation.
- **A per-request model pick does not reach the search.** A turn whose user picked another model
  still runs Text2Cypher on the process default. Threading the turn's model into the search tools
  is a larger change.
- **The fallback is still silent to the user.** A failed Text2Cypher is logged as a WARNING, and
  the answer does not say that the graph tier degraded to keyword matching.
- **Generated Cypher quality.** deepseek strips the query to a single keyword (`$q='spatial'` for
  a summer-school query), as the prompt tells it to. Whether that ranks better than the keyword
  tier was not measured.

## Stage 59 — Every turn reports what it cost, and keeps it {#stage-59}

**Why.** The user asked for the cost of each iteration, attached to memory and returned. Every
model call already emitted an `llm_usage` trace event with the provider's token counts (Stage 41,
`streaming_trace.UsageCallbackHandler`, installed through LangChain's configure hook so the
decider, synthesis and audit report too). But only the GIS harness priced them, from
`gis_harness/pricing.json`. A live turn's tokens were visible only to a developer streaming the
detail tier, and nothing kept them once the turn ended.

**What a turn now carries** (`agent_runtime/model_pricing.py`):
- **Each call.** Its `llm_usage` event gains `cost_usd`, priced as the call ends. Cached input is
  billed at the cached rate, and the rest at the input rate.
- **The turn.** `usage` has:
  - totals: `llm_calls`, input, cached, output and reasoning tokens;
  - `cost_usd`;
  - `by_model`;
  - the per-call rows (`calls`, at most 200; `calls_truncated` counts the rest);
  - `priced_calls`, `unpriced_models` and `usage_absent`.
- **Where it goes:**
  - returned in the blocking `/agent/chat` response;
  - returned in the stream's final `result` event (`_format_agent_chat_result` forwards only named
    keys, so it had to be added there);
  - returned in the `completed` payload.

**Unpriced is `None`, never 0.** NCSA Lumen spends the key owner's coins, which have no published
dollar rate, and AnvilGPT is Purdue's allocation. The VM's default model is Lumen
deepseek-v4-flash, so a default turn there reports its tokens and `cost_usd: null`. A partly
priced turn sums only its priced calls, and `priced_calls` and `unpriced_models` say how much of
the turn that number covers. An operator who has a rate supplies it with `AGENT_MODEL_PRICES`, a
JSON object laid over the table. A malformed override is logged and ignored, because a typo in a
price must not stop the agent answering.

**Where it is kept.**
- **The conversation's `chat_history` entry** gets `usage` in a compact, type-stable form
  (`model_pricing.memory_summary`). Counts are ints, `cost_usd` is a float or is left out, and model
  ids are a list rather than keys. `chat_memory` maps new fields dynamically, so a field's first
  type is its type for good. A model id used as a key (`gpt-5.6-luna`) would become a nested
  object path in the mapping.
- **The turn's trace** stores the whole record, per-call rows included. It is an unmapped field
  there, so `fit_trace_document` stores it as JSON text (`rag_pipeline/trace_mapping.py`, DEVLOG M8.74), and its shape can never
  refuse the trace.

**One price table.** It moved from `gis_harness/pricing.json` into the Python module, because
`.dockerignore` excludes `*.json`, so a JSON table would never reach the agent image. The harness
now prices runs with the same module, so a harness run and a live turn cannot disagree.

**Not fixed.**
- The blocking `/agent/chat` path installs its own collector (`usage_collection`), because only
  the streaming path runs inside `trace_context`.
- A turn that fails before `completed` returns no total. Its calls are still in its trace's
  `llm_usage` events.
- Rates are recorded by hand, as the OpenAI rows were on 2026-09-17, and drift when the provider
  changes them.

**Tests.** `rag_pipeline/tests/test_turn_cost.py` has 13 offline tests, and the file errors on
prototype (no `model_pricing`). They cover:
- pricing, including cached input, a `provider:` prefix, mixed and unpriced turns, the override
  and the row cap;
- the handler pricing each call;
- the history entry's types;
- the trace record, and the API forwarding `usage`.


## Stage 60 — A named boundary comes back as one polygon with its area {#stage-60}

**Why.** MultiGlobeQA (arXiv 2608.03882) asks "Is Basco larger in area than 1st District of
Palawan?". Run through the harness on 2026-10-14 (Lumen deepseek-v4-flash), the agent got the
right answer for the wrong reason. `overpass_search` asked Overpass for nodes and ways only. A
boundary in OSM is a **relation**, and usually only the relation carries the name; its member
ways carry the outline in unnamed pieces. So "boundary=administrative in Palawan" returned 158
unnamed line segments, Basco 17, and the district could not be found at all. The agent then spent
7 calls on the knowledge base and 4 on the web, and answered "thousands of km²" from Wikipedia,
with no area computed.

Two older faults surfaced while fixing it:
- **A one-word feature was always a tag key.** `feature="Basco"` queried the key `[basco]` and
  found nothing, silently.
- **A timed-out query read as an empty answer.** Overpass reports a query that ran out of time
  as HTTP 200 with a `remark` and an empty or partial element list. Live, a province-sized name
  search returned one element that way.

**What changed** (`rag_pipeline/search/overpass.py`):
- **Relations are queried, first and on their own `out`**, so a page of ways cannot crowd them
  out. Nodes and ways follow, minus the member ways of the relations just returned.
- **A relation is rebuilt into geometry.** Multipolygon and boundary relations become
  (multi)polygons from their outer and inner members. Other relations (rivers, routes) become
  the lines of their members. An outline whose outer members do not close stays as lines,
  marked `incomplete`, with no area.
- **`area_km2`** is measured on the WGS84 ellipsoid (pyproj `Geod`) from the full outline. A
  boundary's area carries `area_note`: OSM boundaries can run out to sea. Basco's OSM outline is
  690 km² against 33.67 km² of land.
- **Large outlines are simplified for what the model and the map read** (`simplify_for_display`,
  `OVERPASS_MAX_VERTICES`, default 1,500). `simplified` says so; `area_km2` is from the full
  outline. The analyze/code peers' GeoJSON file and the code bridge keep every vertex.
- **A name search asks for relations alone first** and stops on an exact name. Over the Palawan
  box, relations alone answered in 21 s, while relations, ways and nodes together timed out. The
  exact name sorts first among regex matches.
- **Only real OSM keys are accepted bare** (`_BARE_KEYS`, or a token with `_` or `:`). Any other
  single word is a name.
- **A `remark` reporting an error or a timeout fails that mirror**, and the next one is tried.
  The old loop also kept such a response as `data` when every mirror failed this way.
- The tool's evidence documents state the area, and both tool descriptions say how to ask for one
  named boundary. The descriptions no longer say OSM returns boundaries as fragments.

**Measured** (live, default 30 s timeout, called as the agent calls it):

| call | before | after |
|---|---|---|
| `Basco` @ Basco, Batanes | 0 features (queried key `[basco]`) | relation, Polygon, 690.45 km², 16 s |
| `1st District of Palawan` @ Palawan | not found | relation (`boundary=political`), MultiPolygon, 10,920.49 km², 29 s |
| `boundary=administrative` @ Basco | 17 unnamed ways | 8 named polygons with areas, 15 s |
| `boundary=administrative` @ Palawan | 158 ways, 1 named | relations first, member ways removed |

**Tests.** `rag_pipeline/tests/test_overpass_boundaries.py` (11): a split outline with an enclave
becomes one polygon with a hole and the ellipsoidal area, a gap stays lines with no area, a river
relation stays lines, the query shape, a timeout remark fails over to the next mirror and fails
the call when every mirror times out, relations first for names, the bare-key rule, regex
escaping, display simplification, and the area in the evidence text. The 143 tests in the other
Overpass-touching files pass unchanged.

**Not fixed.**
- **Area is of the mapped outline**, sea included where OSM draws it; no land-only area is
  computed.
- **A province-sized name search runs close to the 30 s timeout** on a loaded mirror.
- **For `boundary=administrative` over a large area, the `limit` relations returned are chosen by
  Overpass's id order**, not by size or level.


## Stage 61 — The agent can see why a tool answered as it did, and ask the service itself {#stage-61}

**Why.** In the MultiGlobeQA Basco/Palawan turn (stage 60), the boundary query returned 158
features and no error, all but one of them unnamed pieces of outlines. The agent noticed it was
not getting what it needed, but could neither see why nor check another way: its tools are
fixed code, the sandbox has no network, and the bridge offered only the same `overpass_search`.
So it routed around the tool to Wikipedia. The three faults stage 60 fixed were found by running
the tool live, reading the raw responses and testing hypotheses against the service directly,
none of which the agent could do. Self-correction works when there is outside evidence to check
against (CRITIC, arXiv 2305.11738); diagnosing a tool needs evidence that does not come from the
tool under suspicion.

**What changed.**
- **`overpass_search` always returns `diagnostics`** (`rag_pipeline/search/overpass.py`):
  elements by OSM type, features, how many are named, geometry types, the service's `remark`,
  and `warnings` when a result looks wrong. Examples: no feature has a name (with the likely
  reason: pieces of a relation), a name search matched nothing, outlines that did not close.
- **`debug=True`** on `overpass_search` adds, per request: the Overpass QL actually sent, every
  mirror attempt (endpoint, HTTP status, seconds, error, the service's remark) and the first
  2,000 characters of the raw response. It reaches the model through both `overpass_search`
  tools, and sandboxed code through the bridge's `overpass_search(debug=True)` (the first three
  tiles, and on failure each mirror's status in the refusal).
- **The bridge gains `overpass_query(ql)`** (`agent_runtime/tool_bridge.py`): the code's own
  read-only Overpass QL, sent by the agent to the configured mirrors only. The raw JSON answer
  goes to a file the code reads; the result carries the evidence (the query as sent, which
  mirror answered, every attempt, elements by type, any remark). The model note tells the code
  to use it when `overpass_search` does not ask what it needs or looks wrong, and to compare the
  two before trusting either.
- **The HTTP exchange is one function, `_exchange`**, which records every attempt; `_post` wraps
  it.

**Threat model for `overpass_query`.** Overpass QL cannot write, so the risks are cost and
leakage, not changes:
- **Leakage.** The query text reaches a public server, so its length is capped
  (`OVERPASS_RAW_MAX_CHARS`, 4,000), as fetched URLs are (`MAX_URL_CHARS`). It goes only to
  `OVERPASS_ENDPOINTS`; the code cannot name a host.
- **Cost.** Output is forced to `[out:json]`; `[timeout:]` is capped at 90 s and `[maxsize:]` at
  256 MB, written in front of the query because Overpass reads settings only from the first
  statement. An answer over `AGENT_CODE_BRIDGE_RAW_MAX_MB` (50) fails that mirror. Each run may
  send `AGENT_CODE_BRIDGE_MAX_RAW_QUERIES` (10), within the bridge's overall call cap.
- **Record.** Every call is a tool call of the turn, streamed and in the lineage like the other
  bridge calls.

The bridge as a whole stays off unless `AGENT_CODE_BRIDGE=1`.

**Tests.** `rag_pipeline/tests/test_tool_debug_raw_query.py` (18): diagnostics on unnamed pieces
and on a name that matches nothing; debug's query, attempts (a timeout remark, then the mirror
that answered) and raw excerpt, on success and on failure; the model tool passes `debug`; the raw
query rules (JSON forced, timeout and memory capped and placed first, XML/CSV, empty, too long and
malformed settings refused); the HTTP wait covers the server timeout; an oversized answer fails a
mirror; through the bridge, the raw answer as a file with the evidence, refusals, the per-run cap,
a refusal that names every mirror's status, `debug` and `diagnostics` from the bridge's
`overpass_search`, and the client and model note. The existing bridge and Overpass tests pass
unchanged.

**Measured live.** Not yet: on 2026-10-15 every Overpass mirror but one returned 500, 502, 504 or
timed out, and the end-to-end run through the local executor failed on that outage after 155 s.
That run is also why bridge refusals now carry each mirror's status.

**Not done.**
- Debug output and a raw channel exist for Overpass only. The same `_exchange` pattern fits the
  other agent-side fetchers (TIGERweb, 3DEP, the public-data fetch).
- Nothing yet records a tool fallback as a defect report for the repair loop.


## Stage 62 — Asking the user, measured: a clarification gate and a simulated-user harness {#stage-62}

**Why.** In MultiGlobeQA runs (2026-10-14), several wrong answers were wrong for want of
something only the user knew. "Which grid cell contains X both in h3 and s2 formats?" was
answered at H3 resolution 9 and S2 level 30. Both cells were right, but the benchmark wanted
resolution 5 and level 6. "Nes" resolved to a Nes in Norway instead of the one on the Faroe
Islands. In the earlier live sweep, U01 substituted data for a DEM that was never attached.
Whether the agent should ask had been an open question since 2026-09-01. This stage measures
it rather than argues it.

**What changed.**
- **`AGENT_CLARIFY_POLICY`** (`agent_runtime/clarify_policy.py`):
  - unset or `never` is the agent as it was;
  - `assume` tells the final-answer writer to name the assumption it made and to give the
    answers under the main alternatives when they differ;
  - `ask` adds that rule plus a **clarification gate**.
- **The gate** is a graph node before the supervisor. It makes one model call over the request,
  the conversation and the attached file names. It returns one question only when all of these
  hold:
  - something the answer depends on is genuinely open;
  - the choices give materially different answers;
  - nothing settles it;
  - it has not already asked in this conversation.

  The question becomes the turn's answer, and no work is done. A broken gate proceeds.
- **The turn after a question works on the whole request.** The user's reply is a fragment
  ("Use H3 resolution 3"), and only the supervisor sees the conversation; the peers work from
  the query. Measured: on MG05 the peers reported that the place names "are not available in my
  current context" and spent 8 steps. `resolved_query` now joins the original request, the
  question and the answer when the previous turn was the gate's question.
- **`gis_harness.clarify`** runs each task as a conversation under each policy, on its own
  server.
  - A simulated user (the same model) answers questions only from the task's `user_knows`, and
    says "no preference" otherwise.
  - Answers are scored strictly (the headline value) and leniently (anywhere; for H3/S2, a
    finer cell inside the gold one; distances at MultiGlobeQA's tolerances).
  - It also records whether the agent asked, needless questions, turns and time.
  - `--rescore` recomputes a finished run.
  - Benchmark items stay in the git-excluded archive.
- **Harness fixes.**
  - The per-turn timeout now fires during server keep-alives. Before, two turns hung for
    10 hours with `timeout_s=1200`.
  - An unanswerable catalogue task is scored by its refusal; `score.score` leaves `correct`
    empty for those.

**Measured.** Run `clarify-1`: Lumen deepseek-v4-flash, one trial, 14 tasks:
- 10 tasks where something is open: 8 MultiGlobeQA items with an unstated grid level, an
  ambiguous place name or "how far east", plus U01 and U02;
- 4 fully specified: a geohash and an S2 cell from MultiGlobeQA, plus T02 and T03.

Four conversations that failed on infrastructure (two Lumen connection errors, two 20-minute
caps) were rerun.

| | never | assume | ask |
|---|---|---|---|
| correct, all 14 | 5 | 5 | **9** |
| correct, 10 open | 3 | 3 | **7** |
| correct, 4 specified | 2 | 2 | 2 |
| asked / needless | 0 / – | 0 / – | 7 / **0** |
| mean turns | 1.0 | 1.0 | 1.57 |
| mean seconds | 91 | 107 | 155 |

- **Asking won on the place names (RAT, IRE, MG05) and on the unstated grid levels (MG04,
  KAM).** Guessing was wrong on every one of those.
- **`assume` changed no score.** Naming a guess does not make it right.
- **No needless question was asked** on the 4 specified tasks.
- **Losses common to all three policies:**
  - BET: "how far east" was taken as conventional, and the gate did not ask.
  - MG06 and PAN: the benchmark represents the place by a different point than Nominatim's,
    3 km away for Guanaja, and the cell differs at that size.
- **U01 was worse under `ask` in this run.** The simulated user added "use your best judgment"
  to "I don't have one", and the agent fetched a 3DEP DEM and reported its slope.

Rerun `clarify-1-fix`, with the follow-up fix, on the 7 tasks where `ask` had asked:
- MG04, KAM, RAT and IRE asked again, and every follow-up used the joined request. All four
  were correct in 2 turns.
- **The gate's decision varied between runs:** this time it did not ask on MG05, KUS or U01. KUS
  and U01 were correct without a question; MG05 hit the 20-minute cap.

**Not done.**
- **One trial.** The gate's decisions vary between runs; repeated trials are needed for a
  rate.
- **The simulated user knows exactly what the benchmark hid**, so this is an upper bound on
  what asking gains.
- **The gate's own example over-applies.** Its "two places that share a cell settle the place"
  was read as settling the resolution too.
- **An input the user says they do not have should be refused, not substituted.**
- **No screenshots** of multi-turn conversations yet: the replay renders one turn per record.
- **The policy is off by default**, and nothing is deployed.


## Stage 63 — A chat-only client gets no map machinery {#stage-63}

**Why.** The agent has two entrances.
- **The map UI** (agent.i-guide.io) calls `/agent/chat/stream` from the browser.
- **The I-GUIDE platform** calls the same endpoint server-to-server, from its backend
  (`iguide-ue-backend`, `routes/agent_routes.js`, mounted at `/beta/agent/search`) with the shared
  service key. It reads only `status` events and the final `result`, and its frontend shows the
  answer text and the source cards.

Measured from the VM's nginx log over 14 days of `POST /agent/chat*`: 184 calls from browsers on
agent.i-guide.io, 35 from `backend.i-guide.io` and 48 from `backend-dev.i-guide.io`. A replay of
the backend's exact request and its stream parser against the live agent (2026-10-15) still parsed
a `result` with an answer and 16 evidence documents. But the turn was built for a map:
- the peers could call `add_map_layer` / `add_raster_layer`, which produce nothing a chat client
  can show;
- `map_layer` events were sent and dropped;
- the supervisor retried a peer that answered a map request without a layer;
- `_correct_artifact_claims` told the user the layer was "already on your interactive map";
- the peers' instructions described the live map.

The platform had no way to ask for less.

**What changed** (`agent_runtime/client_profile.py`). A per-request profile, held in a ContextVar.
`graph_runtime` runs the graph under `contextvars.copy_context()`, so every tool and check in the
turn sees it. A turn is chat-only when any of these holds:
- the request sets `chatOnly: true`;
- it presents a key listed in `AGENT_CHAT_ONLY_KEYS`;
- its source is listed in `AGENT_CHAT_ONLY_SOURCES`.

The source is nginx's `X-Real-IP`, trusted because the API publishes its port on loopback only. A
spoofed header can only make a turn chat-only, which removes capability and grants none. The
source rule is what lets the platform's two backends become chat-only with a VM setting and no
change on their side.

A chat-only turn:
- **binds no map-only tool.** `add_map_layer` and `add_raster_layer` are filtered in
  `build_agent_executor`, which builds every peer. Tools that also write a downloadable file
  (overpass, admin_boundary, the analysis tools) stay.
- **swaps the peers' instructions.** `VISUALIZATION_ROUTES_RULE` becomes
  `CHAT_ONLY_DISPLAY_RULE`, the same facts for a client with no map, so a peer is not told about a
  tool it was not given.
- **sends no `map_layer` event.** That covers tool layers in `streaming_trace` and the CLI peers'
  layers.
- **skips the map-not-delivered retry** in the analyze peer.
- **tells the answer writer** that the reply is shown without a map (`CHAT_ONLY_NOTE`). A
  capability statement, checked deterministically: an answer that still talks about a map (the
  `_MAP_CLAIM_MARKERS` and affordance pattern the audit already uses) gets `CHAT_ONLY_CORRECTION`
  appended instead of the "already on your interactive map" note.
- **says so in its `result`**, with `chatOnly: true`.

Everything else, including search, analysis, code, files and memory, is unchanged, and so is
every turn of the map UI.

**Tests.** `rag_pipeline/tests/test_chat_only_mode.py` has 18 tests, and the file errors on
prototype (no `client_profile`). They cover:
- the three ways to turn it on;
- tool binding and the prompt swap, each beside the map profile keeping both;
- `map_layer` emission, both ways;
- the corrections;
- the answer writer's note;
- the request edge;
- the result flag.

**Not done here.**
- Platform conversations still have no owner: the backend authenticates the user itself and calls
  with the service key.
- Knowledge-base hits still carry `resource_type` where the backend reads `resource-type` or
  `element_type`, which is one way its cards end up linking to `/undefined/`.
- Node's `fetch` gives up after 300 s of a silent stream, and the agent sends no heartbeat.


## Stage 64 — Disputed claims are checked by code against the turn's data {#stage-64}

**Why.** The grounding auditor (an LLM) reads the answer beside an excerpt of the turn's record.
Reconciliation (rule-based) then withdraws what it can prove from that record: numbers in it,
files and maps that were produced, notes the turn was shown. Whatever survives both is shown to
the user as a problem. Two kinds of claim survived wrongly, in opposite directions, on the
Chicago demo (2026-10-15):
- **A ranking.** "Highest-rate community area: Fuller Park" was right: Fuller Park is the
  maximum of all 77 rates. The auditor saw only the top five printed, and no rule handles a
  claim without a number, so a correct answer carried a warning.
- **A membership.** "Region 1 includes Austin" and 76 more named real areas, but 21 were in the
  wrong region. The regions layer had no names, and the agent rebuilt them in code. A rule that
  cleared any claim whose names appear in the record would have passed them.

Neither can be settled by reading; both can by computing. Self-correction works when the model
gets outside evidence (CRITIC, arXiv 2305.11738).

**What changed** (`agent_runtime/claim_checker.py`, `AGENT_CLAIM_CHECK=1`, off by default):
1. **The turn's files.** The checker collects the tabular and vector files the turn produced
   (file ids named in its results) or was given (the conversation's uploads).
2. **Writing the checks.** A model is shown each file's columns, types and first rows, plus the
   disputed claims. It writes one small check per claim: Python that sets `ok` and `detail`,
   with shared helpers in a setup block. Rules in the prompt: rankings are checked over all rows,
   and names are compared after normalising (O'Hare is OHARE in the Chicago boundaries).
3. **Running them.** All checks run in one sandbox run, with no network, like any code the agent
   writes. Results come back one line per claim, so output clipping costs at most the tail.
4. **Applying the verdicts:**
   - a **supported** claim is withdrawn;
   - a **contradicted** claim stays a problem, with the computed evidence in the banner;
   - a claim that **cannot be checked** (no file holds the data, or the check failed) is shown as
     "not verified" (`verdict.from_audit` → UNVERIFIABLE), not as "a check found a problem".

**Measured.**
- **The recorded turns** (archive `claim_check/`), Lumen deepseek writing the checks, Docker
  running them:

  | | Turn A, 1 ranking claim | Turn B, 77 membership claims | Time |
  |---|---|---|---|
  | Run 1 | supported | 76/77 (O'Hare spelling) | 7 s + 63 s |
  | Run 2 | supported | 0/77 decided: one result line clipped (fixed: per-claim lines) | 10 s + 75 s |
  | Run 3 (normalised names) | supported | 77/77 | 7 s + 66 s |
  | Runs 4–6 (both fixes) | supported | 77/77 each (56 cleared, 21 caught) | 7–8 s + 51–62 s |

- **Live, through the Demos tab.** A local agent with `AGENT_CLAIM_CHECK=1` ran the Chicago
  demo:
  - **Step 1:** the auditor flagged nothing, so the checker did not run and no banner was shown.
  - **Step 3:** the banner named three wrong memberships with evidence ("Region 6 includes East
    Garfield Park, West Englewood — Missing: ['East Garfield Park', 'West Englewood']"). All
    three are wrong against the turn's own regions layer.

**Tests.** `rag_pipeline/tests/test_claim_checker.py` (12):
- rankings and memberships decided by running code;
- what cannot be checked is unverified;
- a broken setup, and no files;
- clipped output;
- `apply` and the banner mapping;
- off by default;
- file collection;
- both recorded Chicago turns, replayed from the model's saved plans against the ground truth
  (skipped without the archive).

**Follow-up in the same stage: the auditor's view of the current turn, and "unseen".** On the
Chicago LISA step the auditor wrote that "the LISA cluster counts and specific hot/cold spot area
details are unsupported due to the truncated execution record, constituting minor over-reach".
Its prompt told it to do exactly that with a claim whose part of the record had been cut.
- **A larger budget for the current turn.** Its tool and code results get 32,000 characters
  (`AGENT_AUDIT_TURN_RECORD_CHARS`); earlier turns keep 8,000. Bulk arrays (coordinates,
  embeddings) are still elided first, so the room goes to names, counts, tables and stdout.
- **A new ledger status, "unseen".** A claim whose part of the record was cut is marked "unseen",
  not "absent". It is not an issue, not an over-reach, and the summary says it could not be
  checked. An "absent" row whose quote blames the cut is treated the same.
- **Where unseen claims go.** They are listed as `unverified_claims`, which the claim checker
  takes like any disputed claim: supported ones are dropped, contradicted ones become problems
  with evidence, and the rest are shown as "not verified … the part of the record that would
  settle it was cut".
- **Live, the same LISA step afterwards:** the auditor reported "all substantive claims … are
  directly supported by the execution record, including … LISA class counts, named hot-spot
  communities". There was no "over-reach" and no banner.
- **Tests.** `test_audit_unseen.py` (6), and `test_audit_sees.py` updated to the new
  instruction.

**Not fixed.**
- **Only disputed claims are checked.** In live step 3 the answer's regional populations
  (126,437 / 62,993 / 44,215) contradict the agent's own summary table (143,567 / 66,555 /
  23,523), but the auditor did not dispute them, so they were never checked.
- **Cost.** One more model call and one sandbox run per turn with disputed claims.
- **The local subprocess backend lacks geopandas.** Use the Docker sandbox, as deployed.


## Stage 65 — A finished map is not followed by a search of the turn's own files {#stage-65}

**Why.** The Chicago demo's SKATER step (step 3) took about 8 minutes, live on Lumen deepseek,
2026-10-15. The trace:
- **analysis**, 14:35:33–14:38:42, 20 tool calls; the regions were on the map at 14:37:38;
- **"Next: search"**, with no reason shown;
- **search**, 14:38:45–14:41:58: two skills loaded, then `list_conversation_files` and about 45
  `read_text_file` calls on the conversation's own scripts, CSVs, GeoJSONs, PNGs and weights files,
  some twice. The prompt grew from 8k to 56k tokens. The knowledge-base search itself failed
  (embedding server unreachable). The run ended on "2 consecutive steps added nothing";
- **done** at 14:41:58, then about a minute of composing and auditing.

Nothing the search step did could change the answer: every file it read held results the analysis
had already recorded. Two smaller faults showed in the same trace. Every failed `execute_code`
line read "failed — FutureWarning: …", a libpysal deprecation printed before the code ran, so the
retries looked like the same failure and the real error was never shown. `choropleth_image` failed
with "Parquet magic bytes not found" on a GeoJSON file.

**What changed.**
- **The search peer does not re-read the turn's work** (`langchain_file_tools._search_read_refusal`).
  The search peer holds the file tools, which are part of the shared toolset. While
  `turn_log.active_peer()` is `search`, `read_text_file` and `inspect_file_for_analysis`:
  - refuse a file whose record kind is `output` (the conversation produced it), saying its results
    are already in the turn's record;
  - read an upload at most once;
  - read at most `AGENT_SEARCH_FILE_READS` (default 3) files per run.

  The budget is keyed by turn-log id plus run id, because run ids (`search#2`) repeat every turn.
  The analyze and code peers are not limited.
- **A delivered map ends the turn unless retrieval was asked for**
  (`graph._work_delivered_without_retrieval`). The decide prompt already said to choose `done` once
  `map_layer_delivered` holds, and the decider chose `search` anyway. It is now a veto beside "search
  exhausted" and "no-progress repeat". It applies when a tool this turn delivered a layer and the
  request names nothing retrieval supplies: literature, papers, sources, datasets, the knowledge base,
  the web and the like (`_OUTSIDE_EVIDENCE_RE`). That regex is narrower than
  `_RETRIEVAL_REQUEST_RE`, which counts "show me … map" as a request for platform maps. The trace
  says "Stopping: the map is drawn and the request asks for nothing a search would add".
- **The route line carries the decider's reason.** `Decision.reason` holds what the decider wrote,
  and the visible "Next: search" line becomes "Next: search — <reason>". The reason had only gone to
  a detail-tier event. It is shown whole: a 200-character cut stopped it mid-word live
  ("…plus citywide and highest-").
- **A failure line names the exception** (`streaming_trace._exception_line`). On multi-line failure
  text it takes the last `…Error` / `…Exception` line, or after a traceback the last
  `Name: message` line, and otherwise skips leading warnings. That line leads the row, where the
  140-character clamp shows it, and the original text follows it for the expanded row. A one-line
  reason is unchanged. The agent always saw the full stderr; this fixes what the person reading
  the trace sees.
- **`choropleth_image` reads any vector file**, through `_read_any_vector` and `_save_figure` like
  `heatmap_image`, and names the file's columns when the requested column is missing.

**Tests.** `rag_pipeline/tests/test_turn_efficiency.py` has 14 tests:
- the search peer refuses outputs, reads an upload once and stops at the budget;
- the budget is per run, and the analyze peer is unlimited;
- the veto, on the SKATER request with a delivered layer, ending the turn without calling search;
- "cite the literature" keeps search open, and the route line shows the decider's reason;
- failure lines for a warning-led traceback, a dotted exception class and a one-line error;
- `choropleth_image` on GeoJSON, and on a missing column.

**Not done here.**
- `list_conversation_files` is still open to the search peer: a listing costs one call.
- The veto is lexical. A request that wants both the map and outside sources has to say so in
  words the regex knows.


## Stage 66 — Answer validation can be turned off {#stage-66}

**Why.** Once a turn's work is done, it checks the answer. On Lumen deepseek that checking
outlasts the work. The Chicago demo, run locally on 2026-10-15:
- **Step 1** (rates): 2 min 46 s of 4 min 57 s.
- **Step 3** (SKATER): 4 min 55 s of 7 min 48 s. That was two grounding audits (48 s and 63 s), a
  claim check (34 s), and a re-grounding pass that re-ran the whole analysis (62 s) because the
  audit could not place one sentence ("79% of the total variance").

The tools themselves took well under a second (`regionalize` 0.2 s, `add_map_layer` 0.3 s). A
demo, or a client that wants the answer sooner and accepts that it is unchecked, had no way to
skip the checks: `do_audit` was a graph-build parameter, and nothing reached the number scan or
the re-grounding pass.

**What changed** (`agent_runtime/client_profile.py`, beside the chat-only profile). The switch is
a ContextVar bound per request, as `chatOnly` is:
- `validation: false` (or `validate: false`) in the request body turns it off for that turn;
- otherwise `AGENT_VALIDATION` decides: on by default, and `0`/`false`/`off`/`no` turns it off
  for every turn;
- a request's `validation: true` wins over a server default of off.

With validation off, `synthesize` skips:
- the grounding audit;
- the reconciliation of the audit with the artifacts and the code gate's scoping;
- the number scan, so no statement is cut;
- the re-grounding pass;
- the cross-run agreement and reference recomputations;
- the artifact corrections.

The peers are not offered the `audit_answer_grounding` tool either. Link sanitisation still runs:
it stops fabricated download links and internal paths, so it is safety, not checking. So does the
in-sandbox invariant gate, which enforces library contracts while the code runs and has its own
switch, `AGENT_INVARIANT_GATE`.

**An unchecked answer is marked in the payload, not in the text.** Its verdict has one finding,
`validation` / unverifiable, so the status is `unverified`, never `verified`, and the API result
carries `validation: false`. The answer text carries nothing about it. A first version ended the
answer with "Not checked: answer validation was turned off for this reply."; the user asked for it
to go, because whoever turned validation off chose it.

The number scan's quiet line ("N statements … were left out") is now written as `*text*`. Written
as `_text_`, the map UI showed the underscores, because its renderer (`markdown.ts`) italicises
only asterisks. The live check below found it.

**The map UI setting.** Settings has an "Answer validation" select: Server default, "On: check
each answer", or "Off: answer sooner, unchecked". It persists with the other settings
(`AgentCfg.validation`) and is sent as `validation: true/false` only when chosen, so "Server
default" sends nothing and the deployment's `AGENT_VALIDATION` decides.

**Live check** (local demo, Lumen deepseek, `AGENT_VALIDATION=0`, 2026-10-15). Chicago step 1
took 2 min 09 s, against 4 min 57 s with validation on an hour earlier. The answer phase took 7 s,
against 2 min 46 s. The answer matched the pinned values (citywide 30.35, Fuller Park 118.02).

A second run, with the agent's default left on and the UI setting at Off, took 2 min 00 s. The
server logged that the request turned validation off, and the answer carried no line about it.
That answer gave the citywide rate as "≈ 30.4", but 80,353 ÷ 2,647,621 × 1,000 = 30.349, which
rounds to 30.3. The number scan exists to catch a figure no tool produced, so this shows what
turning validation off gives up.

**Tests.** `rag_pipeline/tests/test_validation_switch.py` has 21 tests:
- the default, the server switch, the request field and its precedence;
- the result flag;
- the audit tool unbound when off and bound when on;
- a whole turn with validation off: no audit, one analysis run, the unrecorded figure kept,
  nothing appended, status `unverified`;
- the same turn with validation on, as a control, is audited and has no `validation` finding;
- an unchecked verdict renders no text.


## Stage 67 — One map layer per source file {#stage-67}

**Why.** Live, Chicago demo step 3 (SKATER), 2026-10-15:
1. The code peer's `regionalize` drew the six regions as a layer from its output file.
2. The peer then called `add_map_layer` on that same file to rename it. The first try, a
   choropleth over the non-numeric `region` column, was refused; the retry as categories was
   drawn as a second layer.
3. A re-grounding pass ran `regionalize` again.

The map listed two identical SKATER layers. Every producer built its own layer id, with its own
prefix (`agent-`, `embed-`, `boundary-`, `raster-`), and `add_map_layer` keyed on the view (render,
column, sampling) as well as the file: `drawn_layer_key`, deliberately, "the same data drawn as a
heatmap and as points stays two layers". So the same file drawn twice became two layers. The user
asked for one layer per source file.

**What changed** (`agent_runtime/map_layers.py`). A layer's id is `source_layer_id(key)` =
`agent-<key>`, where the key is the content key of the source it shows. `build_map_layer` applies
this to every descriptor, which is where each one becomes a `map_layer` event, so no producer can
opt out by building its own id. The source is:
- the descriptor's `source_key` when it names one;
- otherwise the file its `url` serves (`/agent/files/<file_id>/download`), through
  `file_content_key`: the key the producer recorded on the file, or its bytes.

A descriptor that shows no agent file (inline GeoJSON, an external tile URL) keeps the id its tool
gave it. Four producers draw a different file from the one they stand for, so they name the
source:
- `add_map_layer` writes a styled copy and names its input (`source_content_key`, which digests a
  shapefile's parts);
- `add_raster_layer` names its input file;
- `embed_zones`' single-zone outline writes the boundary plus its embedding columns and names the
  boundary file it redraws;
- `_raster_layer` (the embedding and terrain rasters) names the bare content key its id digests.
  That is the key terrain records on its GeoTIFF, so `add_raster_layer` of the DEM lands on the
  DEM's layer. It also keeps the shared-PCA recolour superseding the raster it recolours, and
  keeps two embedding periods two layers.

`boundary_layer_id(file_id)` is now simply that file's layer id. `layers_for_artifacts` (a
toolless code peer's files) keys on the file alone. The tools that recorded their input key on
their output file (the analysis, temporal and terrain tools) already used `agent-<that key>`, so
their ids do not move. The map UI needed no change: it already replaced a layer whose id matched,
at the same position, with the new name, style and legend.

**Uploads.** The map UI draws an upload itself as a preview ("Upload: …"), under an id of its
own, so the agent drawing that same upload added a second layer. Live, the agent drew
community_areas.geojson as "Region boundaries" beside "Upload: community_areas". Each record
`/agent/files/upload` returns now carries `layer_id`, the file's own layer id. The UI gives the
preview that id once the upload lands, and drops any layer already holding it (the same file
uploaded again), so an agent layer of the upload restyles the preview in place.

**The model is told.** It cannot see the map, so `add_map_layer` and `add_raster_layer` return
`layer_identity` (`LAYER_IDENTITY_NOTE`): a layer already drawn from the same file was replaced in
place, and there is no second copy. Their descriptions say the same. The live check found it:
before the note, the agent answered that "the earlier 'skater 6 regions violent rate' layer … is
still on the map too" after its redraw had replaced that layer.

**Live check** (local demo, Lumen deepseek, 2026-10-15). Chicago steps 1 and 3, then "Redraw the
SKATER regions layer from the same file with add_map_layer, coloured by region, and name it 'Six
crime regions'". The agent repeated the original sequence: `add_map_layer` on regionalize's own
output, a refused choropleth, then categories. The map still listed three layers, and the regions
layer was renamed in place from "skater 6 regions violent rate" to "Six crime regions". After the
upload fix, a new conversation started the demo (one layer: "Upload: community_areas") and asked
for the uploaded community_areas.geojson drawn as outlines named "Community areas". The map then
listed one layer, "Community areas", in the preview's place.

**What it costs.** The same data drawn two ways is one layer now: a heatmap and then a points view
of one file leave only the second. A different file is still a different layer, and so is a
re-run with different inputs, which writes a file with a different key.

**Tests.**
- `rag_pipeline/tests/test_one_layer_per_source.py` has 5 tests:
  - `regionalize` and then `add_map_layer` of its output is one layer, under the new name;
  - a restyle is the same layer, and another file is another layer;
  - a code peer's file and `add_map_layer` of it are one layer;
  - a tool's own id cannot split a file into two layers;
  - inline and external layers keep their ids.
- `test_layer_identity_by_inputs.py`: its "different views stay apart" test now asserts the
  opposite, and two tests that pinned the `boundary-` prefix were updated.
- `test_predict_from_package.py`: one test that pinned the `boundary-` prefix was updated.

**Not done here.**
- A conversation saved before this change restores its layers under their old ids, so the first
  redraw after a restore can add one more layer.


## Stage 68 — A turn that ran tools and wrote no code is not told "the code did not run" {#stage-68}

**Why.** Live, 2026-10-15 ~22:54 CDT (local agent, Lumen deepseek-v4-flash, validation off,
thread `sess-7c3ef000-…`). The request: count Chicago's serious crashes 2020–2024 in each 500 m
hexagon, map the counts, and say how many fall in the grid and which hexagon has the most. The
analyze peer ran six tools, all ok, none of them `execute_code`:
- `inspect_file_for_analysis` and `inspect_vector`;
- `count_points_in_areas`, 3,028 hexagons, a choropleth delivered to the map;
- `summary_statistics`;
- `select_by_attribute`, one feature, a second layer delivered;
- `read_text_file`.

The ledger recorded all six rows, and the decider said the results were available. The answer
said the execution record showed the code did not run, so there were no counts, no map layers
and no output files. The correct answer was 10,008 crashes in the grid, busiest hexagon H1852
with 35.

The cause was a flag, not a failed row. `_apply_execution_honesty` runs on the analyze peer too
(execute_code is bound there), and `_record_execution_outcome` wrote `executed = False` whenever
the turn had no successful `execute_code` run, including a turn that never wrote code.
`_execution_note` then gave the answer writer its own line:

> EXECUTION: the code in this result did NOT run. … do not describe its output as a result.

That line is stated outside the truncated JSON dump on purpose (commit 4fcd4743), so it reached
the writer every time. Every analyze turn that worked with tools alone carried it. A model that
weighs it over the summary disowns the whole turn. Answer validation was off in the live turn,
so `_artifact_corrections`, which would have corrected the "no map layers" claim, did not run
and the denial reached the user unchanged.

The ledger's `FAILED … DID NOT RUN` rendering was not involved: a row is failed only on an
explicit `ok: false`, non-zero exit or timeout, and none of the six had one.

**What changed** (`agent_runtime/supervisor/graph.py`).
- `_record_execution_outcome` writes `executed` / `execution_error` only when there is code to
  speak of: an `execute_code` call in the turn, or a code block in the peer's prose (the same
  `_ships_unrun_code` test, with the peer's own `any_fence` setting). Otherwise it removes both
  keys. The code peer's dead-end branch passes its prose key too, so both call sites still go
  through the one helper.
- `_execution_note` scopes a failed-code note to the code. It says "do not report any output of
  that code" rather than "its output", and when other tool calls in the same result ran, it
  names them and says their results are real. A turn whose script failed beside a counting tool
  that succeeded no longer disowns the count.

Unchanged: a code block handed back with no run still gets the one challenge and
`executed = False`, and a failed run still states its error.

**Tests.** `rag_pipeline/tests/test_synthesis_sees_tool_work.py` replays the live turn's six
tool calls through the real analyze peer (code execution available, as in production) and then
through `run_supervisor` with the default writer. Three of its four tests fail on prototype:
- the peer result carried `executed: False`;
- the writer's prompt contained the "did NOT run" line;
- a failed script's note did not name the tool that ran.

The fourth, unrun code is still challenged and flagged, passes on both.
`test_an_answer_with_no_code_block_is_left_alone` asserted `executed is False` for a prose-only
answer, which is the defect, and now asserts the key is absent.

**Not done here.**
- `default_synthesize_fn` still serializes `analysis_results` and cuts it at 2,000 characters.
  The summary is the first key, so it survives, but tool results after it can be cut. The typed
  facts note carries the numbers separately.
- With validation off, nothing checks an answer that denies delivered layers. Stage 66 leaves
  that out by design.


## Stage 69 — A road network comes back whole, as a file {#stage-69}

**Why.** Live, 2026-10-15 (local agent, deepseek-v4-flash): asked for the fastest drive across
Chicago's Loop on OpenStreetMap streets (bbox 41.866–41.889 N, 87.645–87.618 W, one-ways
followed, posted maxspeed else 30 mph), the agent called `overpass_search(feature='highway',
limit=500)` and got 34 features, the motorway pieces. Two things kept the streets out of reach:
- **No way to ask.** `_resolve_filter` maps the word 'highway' to `highway=motorway`, 'road(s)'
  to `highway=primary` and 'street(s)' to `highway=residential`. A raw filter passed through only
  if it held `=`, so `highway~"^(primary|secondary|...)$"` became a NAME search for that string,
  and `highway in (motorway,trunk,primary)` did too.
- **No room.** The model-facing tool returns at most 500 features into the model's context. A
  network is for code to route over, not for the model to read; only the code bridge
  (`max_features=20000`, to a file) could hold one.

**What changed.**
- **Raw filters pass through** (`rag_pipeline/search/overpass.py`, `_resolve_filter`): any
  clause in Overpass tag-filter syntax (`key~"re"`, `key!~"re"`, `key!=v`, `"key"~"re",i`,
  several as `[a][b]`), a bracketed `[key]` or `key=*` for every value of a key, and
  `key in (a, b)`, rewritten to `key~"^(a|b)$"` since Overpass has no `in`. Plain words, bare
  keys and names resolve as before.
- **'road network' asks for the drivable network** (`DRIVE_NETWORK_FILTER`), and so do 'street
  network', 'drivable roads', 'drive network', 'all roads' and a few more. The classes are the
  ones OSMnx's `drive` network keeps: motorway, trunk, primary, secondary, tertiary,
  unclassified, residential, living_street and the five `_link` ramps. Service roads (driveways,
  parking aisles, alleys) are left out, as OSMnx leaves them out of `drive`; so are `area=yes`
  and ways whose `access`, `motor_vehicle` or `motorcar` is `private` or `no`.
- **'highway' still means `highway=motorway`.** It has since the tool was added (4e295af), no
  test pins it, and in US usage a highway is a major road. Changing it would silently change
  every "highways in X" answer. Instead `diagnostics.warnings` now says, for road/highway/street
  words, that the result is one road class and names 'road network' and the regex form.
- **A network goes to a file** (`agent_runtime/langchain_granular_tools.py`,
  `_road_network_result`). When the resolved filter is the `highway` key with more than one
  value (bare, a regex or an exclusion; `is_road_network_filter`), both `overpass_search` tools
  (the search peer's and the analyze/code peers') fetch the whole area through the bridge's
  tiling (`tool_bridge.fetch_osm_features`, factored out of `_overpass_handler`: pages of 5,000,
  a full tile split in four, a failed one retried then split, no partial answer). The ways are
  written to `osm_road_network.geojson` with every tag as a property plus `highway`, `name`,
  `oneway`, `maxspeed` and `length_m`. Points with the same tags (signals, crossings) are left
  out and counted. The model reads a summary instead of features: counts by class, one-way
  ways by direction, maxspeed coverage and values, total km, the longest named streets, the
  `file_id`, and how to route (ways meet at shared vertices; what `oneway=-1` means; maxspeed is
  text). The map draws the file by URL (`map_layer`, id keyed on filter and bbox, so a repeat
  replaces its own layer), and one evidence document states what was fetched. A single class
  (`highway=primary`) is unchanged: features in the result, limit 500.

**Tests.** `rag_pipeline/tests/test_overpass_road_network.py` (39), all offline
(`requests.post` patched): filter resolution for raw clauses, `[key]`, `key=*`, `key in (...)`,
and the unchanged words; the network phrases and what counts as a network; the regex and the
network filter reach Overpass as tag selectors; the one-class warning; for both tools, an
840-way grid (past the old 500) comes back as a file with every way and its tags, counts by
class, oneway and maxspeed, under 8 KB of result; the layer reaches the map by URL; the same
network twice is one layer; an outage is an error with no file; no location; a single class
still returns features; the bridge gets the network filter. Existing Overpass, bridge, OSM-peer
and map-delivery tests pass unchanged.

**Measured live,** 2026-10-15 23:30 CDT, the Loop bbox through the analyze/code peers' tool:
1,505 ways, 112.2 km, in one tile (z.overpass-api.de refused the connection,
overpass.kumi.systems answered in 2.0 s). Secondary 1,102, tertiary 163, residential 79,
motorway_link 42, trunk 37, motorway 34, secondary_link 20, trunk_link 17, unclassified 11; 1,124
one-way ways, maxspeed on 183. Built into a directed graph by shared coordinates (one-ways
followed, maxspeed else 30 mph), 3,634 of 4,435 vertices (82%) fall in one strongly connected
component and 4,317 (97%) in one weakly connected one. Of the 801 outside the strong component,
715 lie within about 200 m of the box edge (279 on motorway ramps): streets and ramps the box cuts
off, which can be entered but not left inside it. The SW to NE corner drive is 5.1 min. The agent
end to end (the model choosing 'road network') is not measured here.

**Not done.**
- **Concurrent calls.** That night the model fired three Overpass calls at once and got 429; the
  mirrors were also failing on their own (500 from kumi.systems and private.coffee, 502 and
  timeouts from overpass-api.de and lz4, 400 from maps.mail.ru). Calls are neither serialized
  nor deduplicated across a turn. A per-process lock around `_exchange`, or a short memo keyed
  on the query text like the bridge's, would stop the 429s; not done here.
- **Walk and bike networks.** Only the drive network has a phrase; a raw filter reaches the
  others.
- **Node ids.** The file joins ways by identical coordinates. Overpass's `out geom` also gives
  each way's node ids, which would join exactly; they are not carried.


### Stage S69.1 The routing guidance forbids joining nearby vertices

**Why.** The first end-to-end run of the Loop question (2026-10-17 00:58 UTC, local agent on
077e053a, Lumen deepseek-v4-flash, Chrome; round r58 of the GIS Assessment Log) fetched the
network right: the model chose `feature='road network'` itself and got 1,521 ways. The route was
wrong.
- **No path at first.** The vertices nearest the two corners sat on one-way stubs that the box
  cuts off, so the first Dijkstra found no path.
- **Six steps on connectivity.** The model computed the strongly connected components and still
  snapped the corners into the largest WEAKLY connected one.
- **A 5 m join.** It then merged every pair of vertices within 5 m. That added 13 links no road
  makes: 11 between Upper and Lower Wacker Drive (stacked levels) and 2 at expressway ramp
  bridges.
- **Result.** It answered 4.89 min / 4.22 km. The best legal route on the same file is 5.19 min /
  4.21 km.

`how_to_route` said "join on identical coordinates" once, as a how-to; nothing said not to snap.

**What changed** (`agent_runtime/langchain_granular_tools.py`, `_road_network_result`):
- **`how_to_route`, rewritten as rules.**
  - Graph nodes are the exact vertex coordinates.
  - Never merge, snap or buffer vertices that are merely close, and never add an edge the file
    lacks. The reason is given: stacked roads, bridges and ramps lie within metres of roads they
    do not meet, so any tolerance invents shortcuts.
  - Snap the origin and destination to the nearest vertex in the largest STRONGLY connected
    component (the weakly connected one is not enough), and report how far each moved.
  - If there is still no path, say so rather than change the network.
- **The tool description.** Both tools' road-network note now ends "joining ways only at shared
  vertices".

**Tests.** `test_routing_instructions_forbid_snapping_and_name_the_strong_component` pins the
four rules. The 39 Stage 69 tests are unchanged.

**Measured live,** 2026-10-17 01:12 UTC, same question, same model, same box, on this branch:
- **Correct.** 5.19 min (5.1865) and 4.213 km. The endpoints were snapped into the largest
  strongly connected component (about 158 m and 244 m). This is the same route and the same
  figures as an independent build from the turn's own file: Ruble, Eisenhower Expressway, Ida B.
  Wells, Dearborn, State, Upper Wacker, Upper Columbus.
- **Cheaper.** 8 tool calls instead of 18, and 2 min 40 s instead of 6 min. No connectivity
  detours.
- **The route did not reach the map,** for an unrelated reason. The model's GeoJSON carried bare
  `NaN` values (unnamed ways in a street-name list); `add_map_layer` wrote them through, and the
  browser's `JSON.parse` rejected the file. The UI's download handler swallows that error
  (`catch {}`), so nothing said so, while the answer said the route was on the map. Not fixed
  here.

**Not done.**
- **Guidance only.** Nothing enforces these rules. A tool that marks each way's strong-component
  membership, or a routing tool, would.
- **The NaN layer drop** above.

## Stage 70 — Overpass keeps its last good answer {#stage-70}

**Why.** From 2026-10-15 22:55 to 10-16 07:45 CDT all six public mirrors in `_DEFAULT_ENDPOINTS`
failed for hours. overpass-api.de answered 502 "currently at capacity. All query workers are busy
and the request queue is full". z. and lz4. timed out, kumi.systems and private.coffee answered
500 at once, and maps.mail.ru 504 or 400. A one-node test query failed on every mirror, so the
cause was load, not this client. One live Loop road-network turn succeeded only after 148 s, on
the fifth mirror. The model's three simultaneous `overpass_search` calls got a 429. The team
demos live (Galveston elevation, Chicago Loop fastest drive), and a failed fetch on stage is the
risk. Until now every Overpass call depended on a public mirror answering at that moment.

**What changed** (`rag_pipeline/search/overpass.py`). Every Overpass request goes through
`_exchange`, the mirror loop since stage 61, now `_exchange_live`. The cache sits there, so all
the paths below get it without changes of their own.
- **Every good answer is kept.** The key is the sha256 of the query text exactly as sent. The
  endpoint is not in it: a mirror is a copy of the same database, so any mirror's answer will do.
  The entry is a gzip JSON file `<key>.json.gz` holding the query, the answering mirror,
  `cached_at` (UTC ISO) and the data. It is written atomically (temp file, then `os.replace`), and
  a cache that cannot be written only logs. Entries over `OVERPASS_CACHE_MAX_ENTRY_MB` (64) are
  not kept. The folder is pruned oldest-first past `OVERPASS_CACHE_MAX_MB` (1024).
- **Where.** `OVERPASS_CACHE_DIR`, else `overpass_cache/` under an absolute
  `AGENT_FILE_STORAGE_ROOT`, the agent's data volume (`/app/agent_chat_files` in compose), else
  `~/.cache/iguide-agent/overpass`. Never inside a git checkout: a relative storage root resolves
  into the repo, so it falls through to the home cache. The image has no `.git`
  (`.dockerignore`), so the container's volume counts as outside. `OVERPASS_CACHE=0` turns the
  cache off.
- **When every mirror fails, the kept copy is served, marked.** `_exchange` returns it with
  `cached: true`, `cached_at`, `cache_age_s`, `cache_reason` (`mirrors_failed` or `fresh`) and
  `cache_note`. `live_error` holds the last mirror's failure, and `attempts` ends with a
  `{"cache": "hit", ...}` entry after the failed mirrors. `OVERPASS_CACHE_MAX_AGE_S` (0 = any
  age) refuses older copies. A damaged entry, or one whose stored query differs, counts as no
  entry.
- **A recent copy without asking.** `OVERPASS_CACHE_TTL_S` (default 0, off) serves a copy
  younger than that and sends nothing. It is marked the same way, with reason `fresh`.
- **Concurrency.** Each HTTP attempt takes one of `OVERPASS_MAX_CONCURRENT` slots (default 2;
  0 = no limit). A public mirror gives one address about two slots, which is why the third
  simultaneous call got the 429. While an identical query (same text and size cap) is in flight,
  a second caller waits for its result (`shared: true`) and sends nothing. If the first caller
  died, or its wait runs out, the second asks for itself.

**Never silently.** The mark travels with the data to everything that reads it:
- `overpass_search` (the module) copies the cache fields to the top level. `cache_note` comes
  first in `diagnostics.warnings`: "CACHED COPY, not a live fetch: every Overpass mirror failed
  just now, so this is OpenStreetMap data the same query returned at <time> UTC, <age> old. Say
  in the answer ...". Both model tools return it.
- The analyze/code peers' tool (`osm_features_tool`) also adds "Cached copy from <time> UTC, not
  a live fetch" to `source_statement` and to every evidence document's contents.
- **Road network** (`tool_bridge.fetch_osm_features`, stage 69). The tiles' marks are combined:
  `cached_tiles` counts them, and `cached_at` is the oldest tile's time. `_road_network_result`
  adds the note to the `summary` and the evidence document, puts "— cached <time> UTC" on the map
  layer's label, and puts the note first among the warnings. The bridge's `overpass_search`
  (`_overpass_handler`) carries the same fields.
- **Raw query** (`tool_bridge._overpass_query_handler`, stage 61) carries `cached`, `cached_at`
  and `cache_note`. The sandbox stubs' docstrings say what `cached=True` means.
- **Sources line** (`agent_runtime/source_catalog.py`). A result with `cached` and `cached_at`
  has its source named as "OpenStreetMap (via Overpass), ... [a cached copy from <time> UTC,
  not a live fetch]". This includes data a code run fetched through the bridge. The line is
  rendered from the tool record (stage 45), so the user learns it whatever the prose says.
  `overpass_query` is now in the catalogue entry's tools, so a raw query's result names OSM too.

**Tests.** `rag_pipeline/tests/test_overpass_cache.py` (21), offline (`requests.post` patched).
They cover:
- an answer kept under the hash of its query;
- an outage served from the cache with the note first and a cache-hit attempt, and an outage
  with no copy failing as before;
- the key leaving the mirror out, and a different bbox or feature getting nothing;
- by default the mirrors still asked; a TTL serving a fresh copy with nothing sent; a copy past
  the TTL not used; the age stated; a max age refusing older copies;
- the cache turned off; a damaged entry ignored; oldest-first pruning;
- the cache folder's resolution, including never inside the checkout;
- three identical in-flight calls sending one request, and five different ones peaking at two;
- the raw query, the bridge feature fetch, the road network through both tools (file, summary,
  evidence, layer label, warnings, `source_statement`), and a feature list's evidence;
- the Sources line, including through a code run's bridge call.

The conftest gives every test its own `OVERPASS_CACHE_DIR`, so one test's answer cannot rescue
another's simulated outage, and a fake answer cannot land in the developer's home cache.
`test_overpass_boundaries.py::test_a_timed_out_query_reported_as_200...` had asked one query
twice. Its second half now runs with the cache off, plus an assertion that with the cache on the
copy is served marked, not empty. Two mutations were checked: never serving the cache fails 8
tests, and no single-flight fails 1.

**For a live demo.** A cached copy only helps if the query ran once while the mirrors were up,
and during an outage it arrives after every mirror has failed. Each mirror can take
`OVERPASS_TIMEOUT_SEC + 5` s, so that can be minutes. To make a demo not depend on the mirrors
at all, run each demo turn once beforehand (same bbox and feature: the key is the exact query
text) and set `OVERPASS_CACHE_TTL_S` to cover the event (e.g. `604800`). The demo then answers
from the cache at once, and still says it is a cached copy and from when.

**Not done.**
- **No early exit.** A cached copy is used only after every mirror has failed. There is no
  "try one mirror, then fall back"; the TTL is the way to skip the mirrors.
- **Per process.** The slots and the in-flight table live in one process. The agent runs one
  gunicorn worker, so that is the whole agent; any other process has its own.
- **No 429 back-off.** A 429 moves on to the next mirror like any failure. There is no wait and
  retry on the same mirror.
- **The tiled fetch's sub-tiles.** When a tile fails and is split (stage 49), the sub-tiles are
  new queries with no kept copy, unless an earlier good run split the same way.


## Stage 71 — A chat-only client gets no graph or agent-KB search {#stage-71}

**Why.** The I-GUIDE platform shows the agent's results with its own frontend, which reads the
platform's element format (`_id`/`doc_id`, `resource-type`, `thumbnail-image` and so on). Hits
from the Neo4j graph search and from the agent's extracted KB do not fit that format: agent-KB
rows link to `/undefined/` pages, and graph hits carry the graph's own shape. The user asked
(2026-10-16) to block both for the chat-only interface. Stage 63 had already made chat-only the
profile for the platform's server-to-server calls (`AGENT_CHAT_ONLY_SOURCES`).

**What changed.**
- **The tools are not bound.** `client_profile.CHAT_ONLY_BLOCKED_TOOLS` lists `neo4j_search`,
  `neo4j_get_element_by_id`, `neo4j_explore_related_nodes`, `agent_kb_search`, `get_kb_block`,
  `kb_method_search` and `get_method_contract`. `build_agent_executor` drops them for a
  chat-only turn, next to the map-only tools, so no peer is offered them.
- **The backends refuse too.** Several paths reach them without a tool: the search sweep unions
  in an agent-KB arm and the method units, the KB join enriches other arms' hits by element id,
  and the popularity, by-id and related-element lookups call Neo4j directly. So
  `client_profile.graph_search_allowed()` and `agent_kb_allowed()` are checked where the work
  happens:
  - `_neo4j_run` in `rag_pipeline/search/neo4j.py` and `agents.py`, and
    `get_neo4j_agent_results` (before its Text2Cypher model call), return nothing;
  - `agent_kb_search` returns an empty result with a note; `get_kb_block` reports not found;
    `attach_kb_to_documents` leaves the documents as they were;
  - `kb_ablated()` is true for the turn, which switches off the sweep's KB arms and the code
    peers' KB tools.
- **The cached driver is left alone.** `_neo4j_driver` is created once and cached, so a
  chat-only check there would have switched the graph off for every later turn. The check is
  in the query runners, per turn.

**Measured.** 13 offline tests (`test_chat_only_no_graph_kb.py`): the tools are not bound in
chat-only and are in the map profile; no Cypher runs and the driver is never reached; a
chat-only turn does not switch the graph off for the next turn; the KB search, block read,
join and `kb_ablated` behave as above. The 17 Stage 63 tests still pass.

**Not fixed.**
- What the platform does with the remaining sources (keyword and semantic search over
  OpenSearch, web, OpenGeoData) is unchanged; its own top-10-by-raw-score ranking is its own.
- MCP element tools run in the mcp-server process, where this request profile does not reach.
  None of them were bound for a platform search turn in the 2026-10-16 log.


## Stage 72 — The platform searches only what it can show {#stage-72}

**Why.** After Stage 71 a live platform search (2026-10-16 14:44 UTC) still drew "undefined" cards
with a broken thumbnail under "Related Knowledge Elements". The platform renders EVERY document
in `agent_result.orchestration_result.evidence` as one of its knowledge elements, and that turn's
evidence held web search and web fetch pages (GitHub) and OpenGeoData records (DataCite) next to
the platform's own elements. The user asked to keep only keyword, semantic and spatial search
(they query the platform's OpenSearch index) and OpenGeoData, and to block the search agents and
the agent KB.

**What changed.**
- **Search methods.** `client_profile.CHAT_ONLY_SEARCH_METHODS` = keyword, semantic, spatial,
  OpenGeoData. `_normalize_enabled_search_methods` narrows a chat-only request to them (to all
  four when none of the requested ones remain). That one list governs the search peer's tools,
  the deterministic sweep, and the web fallback, which needs `web_search` in it.
- **Tools.** `CHAT_ONLY_BLOCKED_TOOLS` gains `web_search`, `web_fetch` and `overpass_search`, so
  the analysis and code peers are not offered them either.
- **Search agents.** `client_profile.search_agents_allowed()`: `get_opensearch_agent_results` (the
  LLM-written OpenSearch query) and `get_neo4j_agent_results` (Text2Cypher) return nothing for
  the turn. The agent KB stays off as in Stage 71.
- **What the platform is sent.** `_format_agent_chat_result` (the JSON reply and the stream's
  `result` event) keeps only the platform's element types in `elements` and in the evidence:
  notebook, dataset, publication, oer, documentation, map, code, collection. OpenGeoData still
  arrives in `opengeodata_results`, which is extracted before the filter. The turn's own payload
  (trace, history) is not narrowed.

**Measured.** 14 offline tests (`test_chat_only_platform_sources.py`): the method narrowing, the
web fallback not firing, the tools, the element filter on both fields with OpenGeoData kept and
the payload untouched, the sweep still calling keyword, semantic and spatial search, and both
search agents refused. Stage 63/71 tests updated: Overpass and web are no longer kept examples.

**Not fixed.**
- An answer's prose may still cite a page the cards no longer show; with web search off a
  chat-only answer has none to cite.
- `opengeodata_results` is shown however the platform shows it; unchanged here.


## Stage 73 — Users write and share their own Spatial Analysis examples {#stage-73}

**Why.** The Spatial Analysis tab (the old Demos tab, renamed in PR #146) offered only the
built-in catalogue, which is generated by `map-ui-prototype/scripts/build_demos.py` and served as
static files. Adding an example meant a code change and a deploy. The user (2026-10-16) asked for
users to author their own (data plus ordered steps) and share them, and decided the shape: any
signed-in user may create one; it is stored on the agent server under the creator's account, so it
follows them across browsers; it is private by default and shareable.

**What changed.**
- **Store** (`agent_runtime/user_examples.py`). One JSON definition per example plus its data
  files, under `<AGENT_FILE_STORAGE_ROOT>/examples/` (`defs/`, `files/<id>/`, and `shared/<user
  digest>.json` for each user's "Shared with me" list). The file-store volume was chosen over the
  agent's Postgres and the OpenSearch cluster: it is the agent's own, it survives rebuilds, it
  exists in every mode including local, and the definitions sit next to the data they describe.
  OpenSearch belongs to the website, and Postgres runs only under the `extraction` profile.
  Writes are atomic (temp file + `os.replace`) under a thread lock plus `flock` on a lock file.
- **Who sees what.** The owner; anyone, once an admin publishes it; and a signed-in user who
  opened its share link. That last entry stores the token it was opened with, so revoking or
  rotating the link takes the example away from everyone it reached. Only the owner edits,
  deletes or makes the link. Publishing needs a platform role at or below
  `AGENT_EXAMPLES_PUBLISH_ROLE` (default 2, Admin). That is deliberately a separate number from
  `AGENT_MIN_ROLE` (default 4, Contributor), which is who may use the agent at all; under it,
  every user could publish. An owner may unpublish their own. An edit by a non-admin owner
  unpublishes, because the admin approved what it said then, not what it says after the edit.
  Everything else is a 404 with the words an unknown id gets, as for files and conversations: a
  403 would confirm the id. The owner's platform id (a CILogon URL, which names a person) never
  leaves the server, and only the owner is sent the share token.
- **Routes** (`api/server.py`). `GET/POST /agent/examples` (list as `mine`/`shared`/`published`,
  each example in one group only, plus `canCreate`, `canPublish`, `limits`; create),
  `GET/PUT/DELETE /agent/examples/<id>`, `GET …/files/<name>`, `POST/DELETE …/share`
  (`rotate: true` replaces the token), `POST /agent/examples/open` (the token goes in the body, not
  the path, to keep it out of access logs), `DELETE …/shared`, `POST …/copy`,
  `POST/DELETE …/publish`. Identity, then the key, as on the upload route.
- **No identity, no owner.** Dev, demo and service-key callers list the published examples. Every
  write answers 403 `examples_need_sign_in`. They are never given one shared owner to write as,
  for the same reason the file store falls back to session scoping (AGENTS.md "Who is calling").
- **Files reach the runner's conversation the way built-in files do.** The page fetches them from
  `/agent/examples/<id>/files/<name>` and uploads them through `/agent/files/upload` into the new
  conversation, the same path a built-in example takes from `public/demos/`. So they are stamped
  with the runner as owner and with the runner's thread. The file store's scoping is unchanged,
  and an example's files are not file-store records. The brief suggested copying server-side. The
  round trip was chosen because the client draws its own map preview from the File objects it
  uploads, so a server-side copy would have needed a second path that loses that preview.
- **Limits** (env, defaults): 50 examples per account (copies count), 20 steps, 20 files, 100 MB
  of data per example (an edit counts the kept files), plus field lengths. Uploads stream in 1 MB
  chunks and stop at the budget. A refused upload leaves no file behind.
- **UI** (`DemoPanel.tsx`, `ExampleEditor.tsx`, `userExamples.ts`). "My examples" (with
  "+ New example") and "Shared with me" sit above the built-in categories, and a published
  example is filed under its category with a "Community" badge. The editor has title,
  description, category (the `DEMO_CATEGORIES` list), comma-separated topics, data files
  (add/remove), and ordered steps (label + question; add, move up/down, delete). The owner gets
  Edit, Share/Copy link/Stop sharing, and Delete (with an inline confirm). Others get "Copy to my
  examples" and "Remove from my list", and admins get Publish/Unpublish. `?example=<token>` opens
  the tab on that example once identity is known, then leaves the address bar. A signed-out
  visitor is told to sign in, and the token is kept.

**Measured.**
- 31 offline route tests (`rag_pipeline/tests/test_user_examples.py`): create with files and
  JSON-only; validation naming the field; the 404 wall on every route for a non-owner; edit
  with keep/replace/prune; delete; path traversal; share, open, revoke and rotate; signed-out and
  no-identity refusals; owner opening their own link; forget; copy outliving the original;
  publish limited to admins and configurable; the edit-unpublishes rule; size, file, step and
  per-account limits leaving nothing behind.
- `npm run check:examples`: 28 client checks (draft, form body, step moves, share link). All 13
  `check:*` scripts and `tsc --noEmit` pass.
- Driven in Chrome against a local token-mode agent (throwaway signing secret, no `.env`, shared
  stores pointed at a dead local port) with three test users, Alice (role 4), Bob (role 4) and
  an admin (role 2), on two origins. Alice created an example (one GeoJSON, two steps, reordered)
  and started it. The file was uploaded into her new conversation as her record, and step 1 on
  Lumen `deepseek-v4-flash` inspected it and drew the sized point layer. Alice shared it. Bob,
  signed out, was told to sign in. Signed in, he opened it. It landed in "Shared with me" with
  no edit controls, and starting it stored the file as Bob's. He copied it into "My examples".
  Alice stopped sharing: Bob's shared entry went, the old link answered "revoked", and his copy
  stayed. Alice shared again and the admin opened and published it. Bob then saw it under
  Measurement with the badge. Alice's edit (new title, file removed) unpublished it and said so.
  Her delete removed the definition and its files from disk.

**Not fixed.**
- A list is refreshed when the panel loads and after the viewer's own changes. Another user's
  revoke or publish shows on their next load.
- Published examples are visible to every caller of a deployment, including dev and demo, which
  identify nobody, as the built-in ones are.
- No moderation queue: an admin publishes what they can open, so the owner has to share the link
  with an admin first.
- Nothing reclaims the store beyond the per-account cap. Deleting an account on the platform
  leaves its examples.

## Stage 74 — Lumen turns cost coins, the default leaves a low pool, and each user has a daily budget {#stage-74}

**Why.** Stage 59 priced every turn in dollars, so the VM's default model, NCSA Lumen
deepseek-v4-flash, reported `cost_usd: null` on every turn. Lumen bills coins, not dollars, and
publishes what the agent needed:
- each model's coin rate on `GET /v1/models/<id>` (`input_cost_per_million`,
  `output_cost_per_million`; deepseek-v4-flash was 0.161857 and 0.37146 on 2026-10-16);
- the account's remaining balance on `GET /v1/usage` (`coins_available`, 99.93 that day, after
  0.97 coins spent over 231 requests on the deployment's key).

The user then set two rules:
- move the default to OpenAI gpt-5.6-luna when 90% of the Lumen pool is used, and back to Lumen
  once usage is below 80%;
- each signed-in user may spend at most 3 coins and, separately, $3 per day, the day ending at
  midnight US Central.

**Coins** (`agent_runtime/lumen_coins.py`, `model_pricing.summarize`).
- **Which calls count as Lumen's.** A call is Lumen's when it went to Lumen's endpoint. The usage
  handler keeps each run's base URL (`openai_api_base`) for that and records nothing of it. It is
  never decided by model id: `gpt-4o` exists on Lumen and on OpenAI. The first version priced a
  Lumen `gpt-4o` call at OpenAI's dollar rate before looking at the endpoint, and a test caught it.
- **The price.** A Lumen call gets `cost_coins` by Lumen's own formula (input/1e6 × input rate +
  output/1e6 × output rate, with no cached rate) and `cost_usd: null`.
- **Rates are read live.** Each is cached six hours; a failed lookup is remembered as unknown for
  ten minutes.
- **The turn's `usage`** gains `cost_coins` and `coin_priced_calls`, beside `cost_usd` and
  `priced_calls`. When the turn used Lumen it also gets `coins_available`: the balance read once,
  at the end. `currency` is gone, because a turn can now spend both.
- **Memory** keeps `cost_coins` and `coins_available` as floats.

**Failover** (`agent_runtime/lumen_failover.py`).
- **The thresholds.** The user first stated them as "credit below 90% / above 80%". Read as
  remaining credit, that would flip the default at every reading between the two, so they were
  confirmed as fractions of the pool USED: fail over at ≥ 90%, return at ≤ 80%.
- **The pool's size.** Lumen's API does not return it, so it is configured:
  `AGENT_LUMEN_POOL_COINS` (100).
- **Where it applies.** `build_default_llm` and `active_llm_description` go through it, so every
  default-model build moves at once, the search agents' Text2Cypher (Stage 58) included. A
  request that picks its own model is untouched, and so is any provider other than
  `AGENT_LLM_PROVIDER=lumen`.
- **The balance is read** at most once a minute, plus after every Lumen turn.
- **The side survives a restart.** It is kept in `lumen_failover.json` in the file store, so a
  restart inside the 80–90% band does not change sides.
- **Unknown or unlimited balances.** An unknown balance keeps the current side. An unlimited pool
  (`-2`) never fails over.
- **Settings:** `AGENT_LUMEN_FAILOVER=0` disables it. `AGENT_LUMEN_SWITCH_AT`,
  `AGENT_LUMEN_RETURN_AT`, `AGENT_LUMEN_FALLBACK_PROVIDER` and `AGENT_LUMEN_FALLBACK_MODEL`
  tune it.

**Daily budget** (`agent_runtime/usage_limit.py`).
- **The ledger.** Every finished turn adds its `cost_coins` and `cost_usd` to the signed-in
  user's day. It is a JSON file per day under the file store, keyed by a digest of the user id,
  written atomically, and pruned after 31 days. The deployment runs one gunicorn worker, so a
  process lock suffices.
- **Refusal.** Both chat routes refuse before running a turn when either currency has reached its
  limit:
  - `/agent/chat` answers 429;
  - `/agent/chat/stream` answers with an SSE `error` event, so the chat shows the message in
    place of an answer.

  The refusal carries `reason: daily_limit`, today's `spent`, the `limits` and `resets_at`.
- **What is not limited.** A turn already running finishes even if it crosses the limit, because
  its cost is known only at the end. A caller identified by nobody (service key, dev, local,
  harness) is never limited.
- **The turn's `usage`** reports `today` (coins, usd, turns, limits, resets_at), so a client can
  show what is left.
- **Settings:** `AGENT_DAILY_COIN_LIMIT` and `AGENT_DAILY_USD_LIMIT` (3; a value of 0 disables
  one) and `AGENT_USAGE_TZ` (America/Chicago).

**Tests.**
- `test_lumen_coins.py`, 9 tests:
  - the endpoint, not the id, decides Lumen;
  - the coin formula;
  - one rate lookup per model;
  - the key and the URL are never recorded;
  - the balance is read only when Lumen was used.
- `test_lumen_failover_and_daily_limit.py`, 13 tests:
  - the hysteresis, its survival across a restart, and the once-a-minute read;
  - only a Lumen default fails over, and the default builds as gpt-5.6-luna while failed over;
  - separate currencies and the Central-midnight reset;
  - nobody is limited when unidentified, and the ledger holds no user id;
  - both routes refuse before running a turn.
- Stage 59's 13 tests still pass.

### Stage S74.1 Admins adjust one user's limits (2026-10-16)

The user asked for an endpoint so admins can adjust a specific user's usage. It is modelled on
the platform backend's own admin routes, `PUT /api/users/:id/role` in
`iguide-ue-backend/routes/users_v2.js` (`authenticateJWT`, then `authorizeRole(Role.SUPER_ADMIN)`,
the user named in the path by their CILogon id and decoded with `decodeURIComponent`, the change
in the JSON body).

- **Read:** `GET /agent/admin/users/<cilogon id>/usage` returns today's spending, the limits that
  apply, the deployment defaults, any override, the reset time and the last seven days.
- **Change:** `PUT` on the same path takes `coinLimit` and `usdLimit`, each one of:
  - a number ≥ 0 (0 blocks that currency);
  - `"unlimited"`;
  - `null`, back to the default.

  It also takes `resetToday`, which forgets what the user has spent today. A bad value is a 400
  that changes nothing.
- **Who may call it.** Only a signed-in Admin or Super admin, platform role 2 or lower: the
  backend's `authorizeRole(Role.ADMIN)` on the same backwards scale. Everyone else gets 403
  `admin_required`. A service key identifies nobody, so it cannot be an admin.
- **Where overrides are kept.** They sit beside the day files in
  `usage_ledger/overrides.json`, keyed by the same user-id digest. `refusal` and the turn's
  `usage.today.limits` read the user's effective limits, so a change applies to their next turn.
  Each change is logged with the admin's id and the values.
- **The id in the path.** A CILogon id is a URL, so the route takes it as a `<path:…>`. A
  suspected problem, Flask merging the `//` in an unencoded id, did not reproduce on this
  version, either encoded or not. Two tests hold that, instead of a setting nobody needed.
- **Tests.** `test_admin_usage_limits.py`, 15 tests:
  - roles 3, 4, 8 and none are refused;
  - the encoded and the unencoded id;
  - a raised limit takes effect;
  - unlimited, 0 and back to the default;
  - the reset;
  - bad values;
  - the override file holds no user id.

### Stage S74.2 One daily budget, in credits (2026-10-18)

The user's rule: "The limit should be lumen coin + openai <= 3, so just call them credit to be
consistent in case of the automatic model swap because of usage."

- **Why one budget.** The default model moves from Lumen to OpenAI by itself when the Lumen pool
  passes 90% (Stage 74's failover). With two budgets, 3 coins and separately $3, a user could not
  know which one a turn would spend, and together they allowed 6 a day.
- **The rule.** A credit is one Lumen coin or one dollar of OpenAI. The day's credits are coins
  plus dollars, and the next turn is refused once they reach the limit (3).
- **What the user sees.** "You have reached today's usage limit (3.05 of 3 credits). It resets at
  midnight US Central time." It names no provider.
- **What is kept apart.** The ledger still records coins and dollars, and the turn's
  `usage.today` and the admin view report `credits`, `coins` and `usd`.
- **Settings.** `AGENT_DAILY_CREDIT_LIMIT` (3; 0 disables it) replaces `AGENT_DAILY_COIN_LIMIT` and
  `AGENT_DAILY_USD_LIMIT`. The VM set neither.
- **Admins (S74.1).**
  - `PUT` takes `creditLimit` with the same values as before.
  - `coinLimit` and `usdLimit` are refused by name with a 400. Guessing which budget the caller
    meant would set the wrong limit without a word.
  - An override written before this change keeps working: its `coins` value is read as credits.
- **Tests.**
  - `test_lumen_failover_and_daily_limit.py`: a Lumen turn and an OpenAI turn add up, and the
    message is pinned.
  - `test_admin_usage_limits.py`: `creditLimit`, the retired keys, and an override from before
    the change.

**Not done.**
- The map UI does not display the day's remaining budget yet.
- The pool size is configured by hand and must follow the account if NCSA changes it.
- The daily ledger is per process and per host. A second worker or host would need a shared
  store.

## Stage 75 — A layer with NaN in its attributes still reaches the map {#stage-75}

**Why.** Round r59 of the GIS assessment log (2026-10-17 01:12 UTC, Lumen deepseek-v4-flash)
answered the Loop routing question correctly, 5.19 min, and drew no route. execute_code wrote the
route GeoJSON with Python's `json`, and its `streets` list held five bare `NaN` (pandas NaN for
unnamed ways). add_map_layer re-wrote the file through GDAL, which writes a NaN scalar as null
but copies a list property through as raw JSON, so the NaN survived into `file_75ef8ade64a3`.
The download route served it with a 200. The map's `JSON.parse` threw "Unexpected token 'N'",
`onMapLayer` swallowed that in an empty `catch {}`, and the answer told the user the route was on
the map. Nothing anywhere said otherwise.

**What changed.**
- **`agent_runtime/strict_json.py`.** `strict_json_bytes` rewrites JSON text holding `NaN`,
  `Infinity` or `-Infinity` (or a number too large for a float) with null in their place,
  wherever they sit: a scalar property, inside a list, inside a nested object. Text without
  either token is answered by a substring test and never parsed. Text that is not JSON is left
  alone. `strict_dumps` is `json.dumps(allow_nan=False)` that nulls non-finite floats instead
  of raising.
- **Where: serve time, with write time as well for add_map_layer.** The download route
  (`GET /agent/files/<id>/download`) sends every `.geojson` up to 64 MB through
  `strict_json_bytes`. That is the one place every layer passes. It covers add_map_layer, a
  code peer's raw files (`map_layers.layers_for_artifacts` points the map straight at them, so
  no tool ever re-writes them), any other tool's file, and the files already in the store. Fixing
  each producer would have left the peer path and the existing files broken. The stored bytes are
  not edited: a file's bytes can be its content key, and the record should stay what the
  producer wrote. add_map_layer also rewrites its own output strict before storing it
  (`sanitize_json_file`), since it re-serializes anyway and its copy is read by layer_qa and by
  later tools. Its result says how many values became null (`nonfinite_as_null`).
- **SSE events.** `_sse_event` uses `strict_dumps`. A `map_layer` event can carry its GeoJSON
  inline (`map_layers.build_map_layer`), and one NaN made the client's parse of the whole event
  fail, so the layer arrived with no data.
- **Map UI.** `src/layerLoad.ts` `loadLayerData` loads a `map_layer` event's GeoJSON and returns
  either the collection or a sentence saying why it cannot draw: HTTP refusal (wording kept),
  network failure, invalid JSON (the parser's own message), not a FeatureCollection, no features,
  or an event with neither data nor a url. Stop (AbortError) is not reported. `onMapLayer` adds
  each failure as a `warn` trace line, `map: <label> could not be loaded (<why>), so it is not on
  the map`. At the end of the turn it puts the same lines on the answer card (`mapWarnings`, red
  note under the answer). The card is where the reader sees them: the trace is folded once the
  turn ends, and the answer above it may say the layer is on the map.

**Not done.** The answer's text is not rewritten. Checking the "on the map" claim against what
drew would need the server to know what the client drew, and it does not: the server's own
`delivers_map_layer` judges the descriptor, not the browser. The note beside the answer is the
check the reader gets. A `.geojson` over 64 MB is served as stored. The artifact fallback
(`loadVectorArtifacts`, for turns with no `map_layer` event) still skips an unreadable file
quietly, because those files were never claimed to be on the map.

**Measured.** `rag_pipeline/tests/test_strict_geojson_layers.py`, 8 offline tests, each parsing
what a browser receives with a strict parser (`json.loads` with `parse_constant` raising, and
node's `JSON.parse` where node is installed):
- the helper on scalars, lists, nested objects, `-Infinity`, `1e999`; strict text and non-JSON
  left alone;
- a raw r59-shaped file served strict while the stored bytes stay unchanged;
- add_map_layer storing and serving strict JSON, with `nonfinite_as_null` set;
- an inline `map_layer` SSE event.

With the helper patched out, the three end-to-end tests fail. `npm run check:layers`: 11 checks,
including the r59 body (a NaN inside `streets`) giving the warn line.

**Measured live** (2026-10-17, local agent from this branch, `AGENT_MODE=local`, Lumen
deepseek-v4-flash, Chrome, a new tab per test):
- **The Loop question.** The route drew: a layer "Fastest route SW→NE Loop", 1 feature, and no
  warning. The answer was 5.4 min and 4.41 km, not r59's 5.19 min and 4.21 km. This branch does
  not carry S69.1 (#152), the routing rules r59 ran with. This run's route file held no NaN, so
  it shows only that nothing regressed.
- **The r59 shape, forced.** A route GeoJSON written by Python's `json` with 6 bare NaN (5 in
  `streets`, 1 scalar) was uploaded and the agent asked to map it. add_map_layer's stored copy had
  0 NaN, with null in their place, and the line drew ("loop route nan", 1 feature). The answer
  quoted 5.19 min and 4.21 km from the attributes.
- **The raw upload, fetched with the browser's own `JSON.parse`.** No tool rewrote this file.
  It parsed, with null where the NaN were. The server logged `Served file_… with 6 non-finite
  value(s) written as null`, and the stored bytes still hold the NaN.

The answer-card note did not appear live, because nothing failed. It is covered by
`check:layers` and the type check.

## Stage 76 — Map layers say what they are {#stage-76}

**Why.** Three faults showed live on 2026-10-17, while the crash hot-spot and cooling-centre
examples (#150) and the Loop drive were checked step by step.
- **Cooling centres, step 2** ("map the block groups coloured by the branch that serves them").
  The 2,158 block-group points arrived as a heatmap, a yellow blob, and the answer said they were
  coloured by branch. `add_map_layer` with `render="auto"` ignored the `column` it was given:
  every point set over 2,000 became a density surface. The tool description the model reads also
  listed every render except `categories`, which existed only in the function's docstring.
- **Crash hot spots.** Hexagon H1852 at -87.622, 41.887 was described as "on Chicago's North Side
  ... around Wrigleyville". It is in the Loop (New East Side), 7 km south. Nothing could have
  named the place: the agent had a forward geocoder (`geocode_places`) and no reverse one, so the
  name came from the model's memory, and the synthesizer passed the peer's sentence through.
- **The Loop drive.** The fastest route and the 1,521 ways it was found on were drawn with the
  same 2–3 px line. The answer could not be told apart from its input.

**Change.**
- **`render="auto"` with a `column`** (`langchain_geo_tools._auto_render`). Class names (and
  booleans) give `categories`, numbers give `choropleth`. With no column it is unchanged: a
  heatmap above 2,000 points, otherwise points or shapes. The tool description now lists
  `categories`, `route` and `network`, and says what `auto` does.
- **`reverse_geocode`** (`langchain_granular_tools.reverse_geocode_tool`,
  `opengeodata_new.reverse_geocode_point`).
  - It calls Nominatim `/reverse`, sharing the forward geocoder's 1 request/second limiter and
    User-Agent, cached per point.
  - It returns the neighbourhood, suburb and city that OpenStreetMap records, the nearest road,
    and the full address. At most 10 points per call.
  - It is bound wherever `geocode_places` is (both peers), and the source catalogue lists it
    under Nominatim.
  - Points are echoed as `point: [lat, lon]`, not as lat/lon fields. The map UI previews any
    result object with lat/lon, and in the first live check the two queried points became two
    stray layers beside the route.
- **A rule on place names.** `PLACE_NAMES_RULE` is appended to both peers' prompts: say where a
  result lies only from `reverse_geocode` or a name column in the data. `SYNTHESIS_PROMPT` rule 9
  drops any place named for a coordinate that no result names.
- **Routes and networks** (`map-ui-prototype`: `toDeckLayer`, `routeGeometry`, `AgentMap`).
  - Two renders join the layer contract: `route` and `network`.
  - A route is drawn as a 6 px blue line on an 11 px white casing, with rounded joins.
  - Its start (green) and end (red) are marked. The ends are the path's two odd-degree vertices,
    so a route written one edge per feature, in any order or direction, still gets its ends; a
    set of lines that is not one path gets no markers rather than wrong ones.
  - A network is drawn as 1.5 px slate lines the basemap reads through.
  - The map stacks networks under everything and routes on top, whatever order they arrived in.
  - The layer list shows a Start/End key for a route.
  - `overpass_search(feature='road network')` now sends `render: "network"`.
  - `add_map_layer` refuses `route`/`network` for anything that is not lines.

**Colours: the map owns the palette, the agent sets a colour only when asked** (follow-up, same
stage, user 2026-10-17).
- **The question.** Should the categorical palette move to the client? Moved outright, a request
  like "highlight the crimes in red" could never reach the map. It could not before either:
  `add_map_layer` had no colour argument, the client coloured single-colour layers by source,
  and the agent's fixed palette gave the first class red whatever was asked. The answer could
  still say "in red".
- **The client owns the defaults.** `palette.ts` holds the qualitative palette (the same twelve
  hues, in the same order, so maps look as before), and `resolveLegend` fills every class that
  arrives without a colour. A hue the agent set explicitly is not reused for another class.
- **The agent sends colours only with a reason.**
  - **Meaning:** Gi* hot and cold spots, and LISA classes, keep their colours, which are part of
    the statistic's reading.
  - **Arbitrary:** `add_map_layer`'s generic categories, `regionalize`'s regions and rs-embed's
    look-alike zone groups now send class names only.
  - **The user asked:** `add_map_layer` gains `color` (the whole layer: points, shapes, route,
    network, or the heatmap's hue) and `class_colors` ({class: colour} for categories). Both
    take names or hex, resolved on the server by `map_layers.parse_colour`.
  - **What is refused, with the way that works:** a bad colour; `color` on a categories layer
    (use `class_colors`); `color` on a choropleth (its colour is the value scale); a
    `class_colors` class the column does not hold.
- **The colour wins.** At the boundary, `build_map_layer` keeps a legend entry's colour as
  optional and carries `color`. On the client an agent colour beats the source colour, the route
  blue, the network slate and the heatmap ramp, and the layer list's dot shows it.
- **The answer can only name colours that are real.** The tool result echoes `colours_set`, and
  `colour_note` says to name a colour only if it was set here, or not to name colours at all.

**Recolouring restyles the layer it names** (S76.1, user 2026-10-17).
- **The fault.** Live, asked to colour two branches, the code peer copied the layer's file,
  added a `color` column, and drew the copy with `class_colors`. The map keeps one layer per
  source file (Stage 67), so the copy came up as a second service-area layer over the first.
- **The structural fix.** `langchain_geo_tools.styling_parent` checks the input's recorded
  lineage parents (`file_store` keeps them, Stage 56). If the input is one of its parents plus
  nothing but colour or style columns (`color`, `fill`, `hex`, `style` …), with the same rows,
  the same geometry and the same values in every shared column, `add_map_layer` keys the layer
  by that parent. The redraw then replaces the parent's layer.
  - A copy that adds a result column (a LISA class, a rate) is a new result, and keeps its own
    layer.
  - So does a coloured file with no recorded parent.
  - The check reads no parent unless the input has a colour or style column, so ordinary code
    outputs pay nothing.
- **The second path.** On a second live try, the model redrew the styled copy that
  `add_map_layer` had itself written for the first draw. That copy was keyed by its own content,
  so it too came up as a new layer. `add_map_layer` now records on each copy it writes the
  source key of the layer it stands for (`file_store` `layer_source_key`).
  `layer_source_key_for` resolves a draw in this order: a recorded key, then a styling parent
  (through that parent's own recorded key), then the file's own content. A copy of a copy lands
  on the same layer too.
- **What the model is told.** The tool description and `colour_note` say to recolour by calling
  `add_map_layer` on the SAME file_id with new `color`/`class_colors`, never by writing a colour
  column or a copy. A redraw the fix caught says so in `restyled`, naming the file to use next
  time.

**Verified.**
- Offline: `test_map_roles_and_place_names.py` (9) and `routeGeometry.check.ts`; recolouring:
  five more tests (a colour copy restyles its parent's layer, a redraw of add_map_layer's own
  copy and a copy of that copy do too, a result copy and an unparented file stay separate, the
  description says how); colours:
  `palette.check.ts`, six more tests in `test_map_roles_and_place_names.py`, and
  `test_map_layers.py` (an entry needs a label, its colour is optional); the full suite
  passed: 4,659 tests, with one deselected test that fails on prototype too, a networkx pin that
  differs on the Mac.
- Live on a local agent (Lumen deepseek-v4-flash, validation off):
  - **Cooling step 1** drew the service areas coloured by branch, with a six-branch key.
  - **Crash step 1** called `reverse_geocode` and placed H1852 "in the Loop".
  - **The Loop drive** drew the network as context and the route as a cased blue line from Union
    Station to Michigan & Adams, with its ends marked, named "West Loop Gate" and "Jewelers Row /
    Loop" from `reverse_geocode`.

**Not changed.** That Loop-drive turn drew the right path but reported 2.45 miles and 4.9 minutes,
against 1,378 m and 1.71 minutes: its route code mis-summed the length. Another run looped on its
own routing script until the no-progress stop. These are routing correctness, not drawing.

**A layer that frames others stays out of their way** (S76.2, user 2026-10-18).
- **The fault.** Live, on the schools example's step 2 ("show the site, its 1-mile buffer and the
  schools inside it"), `add_map_layer` drew the buffer in a blue the agent picked unasked. That
  colour fills at the cap (190/255, `fillAndLine`), and the buffer sat over the 20 schools inside
  it. The map then fitted to the buffer, so the whole view was one blue disc, with the streets
  hidden and the schools tinted.
- **Why not a rule.** Whether a layer IS the answer (a choropleth) or a frame around it (a buffer,
  a service area, a study area) depends on what it is for. Only the model knows that, so the user
  asked that the LLM decide.
- **What the model can now say.** `add_map_layer` takes three new arguments:
  - `outline` (boundary only);
  - `fill_opacity` (0 to 1);
  - `beneath` (draw under the other analysis layers, above a road network).

  The tool description tells the model to keep the default for a layer whose fill is the answer.
  A frame should be an outline, or a light fill (about 0.15) drawn beneath. `outline` with
  choropleth, categories or heatmap is refused: those carry their values in the fill. A
  `fill_opacity` outside 0 to 1 is refused.
- **On the wire.** `build_map_layer` carries `beneath` and a valid `fill_opacity`.
  - The client replaces the fill's alpha with `fill_opacity`, a choropleth ramp's included; the
    outline keeps its own.
  - `AgentMap.drawRank` puts a `beneath` layer at 0.5, over the network and under every other
    result.
  - The fields ride on the stored layer, so a restored session keeps them.
- **And the viewer can decide too.** Clicking a vector layer's name in the layers panel (which
  still zooms to it) opens a fill-opacity slider. It sets the same `fillOpacity`, starting from
  what is drawn. Rasters keep their existing slider. The model's choice is the first view, and
  the slider covers the times it chooses badly.
- **Verified.**
  - `test_layer_framing.py` (7 tests): the choice reaches the event, an unset layer is
    unchanged, bad values and outline-on-a-fill render are refused, and the description says
    the choice is the model's.
  - `palette.check.ts`: alpha 0.15 gives 38; the outline keeps 255; no choice keeps the 190 cap;
    a ramp takes the chosen alpha.
  - Live on a local agent (Lumen deepseek-v4-flash, prod settings): the schools step 2 drew the
    buffer at `fill_opacity` 0.15 and `beneath`, with no colour, so the streets and all 20
    schools read through it.
  - In the browser: a zones upload's fill slider at 0.1 left the outlines and the basemap
    visible.

## Stage 77 — An answer whose figures no result holds is not shipped {#stage-77}

**Why.** On production (2026-10-17, prototype 66248542, validation off), T16 Waikīkī was asked in
the browser.
- **What the code did.** Five of six code runs failed: two `IndexError`s and three 60 s
  timeouts. The one that succeeded printed only which blocks could not reach outside the zone.
- **What the answer said.** It reported nine figures as results, all wrong and none in any
  result (17,205 residents for 20,294; 24 hotels for 65; a 7.9 min median for 3.91; 1,847
  buildings for 909), under "the analysis was performed using the exact uploaded file IDs".
- **Why nothing caught it.** With validation off (Stage 66), the number scan (Stage 44) does not
  run, so nothing stood between the writer's guesses and the user.

**Change** (`supervisor/graph.py`, `_guard_untraceable_figures`, `_code_run_summary`).
- **It always runs**, after the number scan and whatever the validation setting. It needs no
  model call and no re-run.
- **When it fires.** An answer that states at least 3 figures (`facts.is_claim`: with a unit, or
  not a small whole number), 60% or more of which `facts.resolve` cannot match to the turn's
  record. The record is tool results, the question and evidence.
- **What it does.** The untraceable statements are taken out (`_drop_claims`). The answer opens
  with a plain account: those figures were not computed, and N of M code runs failed (timed out,
  IndexError …). Statements whose figures did resolve stay.
- **What it records.** An `untraceable_figures` finding (unverifiable), and a log line with the
  counts.

**Measured.** The guard was replayed on every archived harness turn (`validators_bench`'s
replay of the recorded tool results).
- **False alarms:** none of the 352 correct answers was touched.
- **Wrong answers:** 1 of 98 was caught. The rest state figures that were really computed, only
  wrong, which is not what this guard is for.
- **The live T16 answer:** in the tests (`test_untraceable_figures.py`) it is replaced by an
  account naming 4 failed runs of 5 (2 timeouts, 2 IndexErrors).

**Earlier answers count as sources** (S77.1, 2026-10-18).
- **The fault.** The same day the guard went live (prototype 8e5d31cb), the zone-rates example's
  step 2 failed on production. Asked "which zone has the most incidents? why is it not the one
  with the highest rate?", the agent ran no tool and restated the previous turn's table. 35 of
  its 39 figures were in that earlier answer and in no result of this turn, so the guard cut
  them and prefixed "I could not compute this reliably". The answer had been correct.
- **Why the measurement missed it.** The replay that found no false alarms ran single-turn
  harness tasks. No follow-up was in it.
- **The change.** `facts.build` takes `history`, the conversation so far, and files its numbers
  as "earlier answer". `synthesize` passes `_raw_history_text(chat_history)`. An earlier answer
  passed these same checks when it was made, so a figure it states is a legitimate source for a
  follow-up.
- **Still caught.** A fabricated answer whose figures appear nowhere, this turn or earlier.
- **Tests.** `test_untraceable_figures.py`, three more:
  - the zone follow-up is untouched with the history;
  - the same follow-up is cut without it;
  - unrelated history does not launder the T16 fabrication.

## Stage 78 — A code run can be watched, stopped and reviewed while it runs {#stage-78}

**Why.** On production (2026-10-17, prototype 66248542) T16 lost three of six code runs to the
60 s limit. Each was a correct program that was too slow:
- 9,843 buildings tested against one unprepared 97,315-vertex polygon: 86 s as written, 7 s
  prepared;
- a Python loop over 23,382 road nodes for each building: 8.4 s, 0.2 s with a KD-tree.

The model learned only "execution timed out". `inspect_vector` had called the polygon "1 feature".
The browser showed a spinner for a minute. And Stop aborted only the fetch: the worker thread, the
container and the following model calls carried on.

The user asked for all of it (2026-10-17), adding two requirements. A model should review the
code *while it executes*, and interrupt and correct a critical problem. A rule-based check should
run as well.

**Change.**
- **Time limit** (`code_execution`). 180 s by default (`AGENT_CODE_EXEC_TIMEOUT`), and never more
  than `AGENT_CODE_EXEC_MAX_TIMEOUT` (600) whatever `timeout_seconds` asks; a clamp is said in
  the result.
- **Supervised runs** (`code_execution._supervise`). The exec phase is a `fork_safe.popen` and a
  polling loop instead of one blocking `run`. Output goes to files, so a live tail can be read
  without draining a pipe. Each tick checks the turn's Stop, the time limit and the watcher. The
  Docker backend signals and kills the named container, not the CLI.
- **Where it stuck** (`code_watch.SITECUSTOMIZE`, `parse_stack`, `stack_report`).
  - **How:** each run gets a `sitecustomize.py` first on `PYTHONPATH` that registers
    faulthandler on SIGUSR1 into `.iguide_rt/stack.txt`. The program's line numbers are
    untouched, and its stderr stays the model's. Docker's tini forwards the signal.
  - **On a timeout:** before the kill, the host asks for the stack. The result's `stuck_at` names
    the program line (mapped back through the invariant gate's prologue) and the library call it
    was inside. `stderr` opens with `[timed out at line N: …]` and the matching rule finding.
- **Rules before the run** (`code_watch.precheck`).
  - **Constructs flagged:** an unprepared predicate against one geometry, nested row loops,
    `iterrows`, a geometry method in a row-wise `apply`, and unions, file reads or `distance` inside
    loops.
  - **Stated parameters:** a distance or time the task states next to a parameter word (buffer,
    radius, within…) that no number in the code equals in any unit. This is the "buffer 2500 m,
    used 1000" issue.
  - **Effect:** none of this blocks a run. The findings come back as `performance_hints`, go to
    the reviewer as leads, and explain a stuck line.
- **The review during the run** (`code_watch.RunWatch`).
  - **When it starts:** once a run passes `AGENT_CODE_REVIEW_AFTER_S` (5 s). A thread sends one
    model call carrying the task (the peer's brief without its data-source catalogue), the
    numbered code, the inputs with feature *and vertex* counts, the rule findings, a live stack
    sample and the stdout tail.
  - **Cost:** a run that ends first waits for nothing, and the review is dropped.
  - **What a stop needs:** a critical verdict stops the container only after `accept_verdict`
    checks it against what the reviewer cannot invent. The quote must be on the cited line, and
    a fix must be given. A performance claim must point at where the live stack is (the line or a
    loop around it). A parameter claim must quote the task.
  - **Performance stops are held.** A "too slow" verdict waits until the run has gone
    `AGENT_CODE_REVIEW_PERF_FLOOR_S` (30 s), then re-samples the stack and stops only if the
    program is still there. Live, the review stopped an `sjoin` at 7.7 s that had finished in
    12 s one run earlier.
  - **What the agent gets:** the stop returns `interrupted: "review"` with the line, problem and
    fix. The code peer, which owns the code, applies it; the reviewer never runs code.
  - **Modes:** `AGENT_CODE_REVIEW=observe` reports but never stops, and `off` makes no model
    call.
- **Stop** (`turn_control`, `POST /agent/chat/cancel`).
  - **The handle:** every stream's first event is `turn` with an id, and the UI's Stop posts it
    (owner-checked).
  - **Where it acts:** the code run's loop kills the container within a second. The streaming
    callback handler raises `TurnCancelled` at the next model call or tool start.
  - **Why `TurnCancelled` is a `BaseException`:** so the tool node, the callback manager and the
    supervisor's containment wrappers cannot turn it into an observation and carry on. The two
    wrappers that catch `BaseException` re-raise it by name.
  - **Disconnects:** a stream closed before its turn ends (a closed tab) cancels it too
    (`AGENT_CANCEL_ON_DISCONNECT`).
  - **Recording:** the turn is recorded as stopped.
- **Heartbeat and UI.** `code_progress` (every 5 s) and `code_review` events are status tier. The
  map UI shows a run bar: the label, the elapsed time against the limit, and the review's state.
  After 90 s it offers a Stop of its own. Rule hints, review verdicts and stops appear in the
  trace.
- **Vertex counts** (`code_watch.geometry_size`). `inspect_vector` reports `vertex_count`,
  `max_vertices_per_feature`, `max_parts_per_feature`, and a `size_note` above 10,000 vertices
  in one feature.
- **Prompt** (`PERFORMANCE_RULE`, both peers). Check sizes; prepare or `sjoin`; use KD-trees,
  not nested loops; work on whole columns; read files and build unions once; fix `stuck_at`
  rather than raise the limit; apply a review's fix.

**Verified.**
- **Unit tests:** `test_code_watch.py` (44), including real local runs for the timeout line,
  review stop, held stop, dropped hold, Stop and the cap.
- **Docker** (`iguide-codeexec:latest` and `python:3.11-slim`): the timeout names the line with
  the gate on and off, the review stops the container, and no container is left.
- **Live reviewer** (Lumen deepseek-v4-flash, real Waikīkī files). It stopped the unprepared
  overlay at 12.9 s with the `shapely.prepare` fix (it would have run about 90 s).
- **In the browser** (local agent from this branch):
  - the run bar and the rule hints showed;
  - the review stopped a row-wise predicate at 9.5 s and the agent rewrote it with `sjoin`;
  - the answer was 909 / 324, both exactly the T16 reference;
  - Stop during a run logged the cancel, killed the container, and no model call followed.

### S78.1 — The trace says what each step does {#stage-78-1}

**Why.** Production T16 (2026-10-17, e3e7673d, the user watching in Chrome):
- **Rule hints on every run.** "nested loop" and "rowwise geometry" appeared even on runs that took 1.8 s, beside runs that took 46 s. Shown on every run, they read as noise.
- **Raw calls.** Every step read `execute_code({'code': 'import geopandas as gpd\nimport pandas…)` or `inspect_vector({'file_id': 'file_885af7d38fd5'})`.
- **"Code ready".** The step that runs analyses said this when it finished, as if code had been written and was waiting.

The user asked for each step's action and purpose by default, with the raw records behind a debug switch, and for the purpose to come from the model's own decision.

**Change.**
- **Quiet hints** (`code_watch`):
  - **Trace:** performance rule hints appear only once a run has gone `AGENT_CODE_HINTS_AFTER_S` (5 s).
  - **Result:** they go back to the model only when the run took `AGENT_CODE_HINTS_RESULT_AFTER_S` (10 s) or more, timed out, or was stopped.
  - **Unchanged:** the stated-parameter check is about correctness, so it is still shown and returned on every run, now as `parameter_checks`.
- **The purpose comes from the decision** (`streaming_trace.on_llm_end`).
  - **The sentence was already there:** the text the model writes beside its tool calls says what it is about to do and why. deepseek wrote one unasked in 6 of 6 probes.
  - **It was dropped:** that text was discarded along with the duplicate calls. It is now emitted as `tool_plan`, before the calls it introduces.
  - **Other models:** `NARRATE_STEPS_RULE` asks both peers for that sentence, for models that do not volunteer it.
  - **Per run:** `execute_code` gains an optional `purpose`, a phrase completing "Executing code to …".
- **Actions in words** (map UI, `toolPhrases.ts`):
  - **Every one of the 88 tools** has a phrase built from its own arguments, e.g. "Inspecting buildings.geojson" or "Joining buildings.geojson with slr_exposure_3_2ft.geojson (intersects)".
  - **File names:** file ids are resolved from the uploads and artifacts the page has seen.
  - **Unknown tools** (MCP, or added later) read as their name in words plus their most telling argument.
  - **Run bar:** it uses the same purpose.
- **Arguments as data.** Tool-call events used to carry the arguments as `str()` of a dict, a Python repr that JSON cannot read. They now carry the dict itself (`inputs`), falling back to `ast.literal_eval`.
- **Detailed and debug modes.**
  - **Detailed (default):** each trace row keeps its words in `text`.
  - **Debug:** the raw call is kept in `raw` and shown by "Show raw calls", a per-browser switch in the Reasoning panel. It is there rather than in the settings panel, which production hides in token mode.
- **The code step says what it did.** It starts with "Analysing in code" and ends with "Code step finished: N runs, M failed".

**Verified.**
- **Tests:** `test_code_watch.py` (hint gating, `tool_plan`, argument dicts, step summary). `check:coderun` covers the phrases, and checks that no tool's phrase leaks raw-call syntax.
- **Live,** local agent from this branch, Lumen deepseek, hotels × evacuation zone:
  - the trace read: the plan sentence, "Executing code to count hotels inside tsunami evacuation zone…", "ok · 3.36 s", "Code step finished: 1 run";
  - "Show raw calls" switched to `execute_code({...})` and back;
  - the answer was 65, which matches the T16 reference.

### S78.2 — The stated-parameter check asks only runs that apply a value {#stage-78-2}

**Why.** A live sweep of all 12 Spatial Analysis examples on 2026-10-18 (e561e071, 3 passes, 81 turns, Lumen deepseek-v4-flash) found that the S78.1 stated-parameter rule fired on 25 runs in 9 turns. Every firing was wrong:
- **Inspection runs.** Most were the turn's first runs, which read a CSV head or raster metadata. For example, SUIT got "the task states “500 m”, and no number in the code equals it in any unit" three times, on runs that printed CRS, bounds and class counts. The run that applied the threshold (`dist <= 500.0`) was never flagged.
- **Runs after the value was used.** The others came after the value had already been applied: a bubble map built from rows that a 25 km filter had already selected, a "does the GeoJSON exist" check, a MILP solve that has no distance cutoff (COOLING's "more than 2 km" is a later metric).
- **The cost.** The finding goes to the trace, to the model in the run's result (`parameter_checks`), and to the concurrent reviewer as a lead. On an inspection run it is noise that invites putting a number into code that has no use for one.

**Change** (`agent_runtime/code_watch.py`).
- **Only runs that apply a value are checked** (`applies_values`). A run applies a distance or a time when it has one of these:
  - a call that takes one (`buffer`, `dwithin`, `query_ball_point`, `ego_graph`, `single_source_dijkstra`, …);
  - a keyword argument whose name carries one (`max_distance=`, `radius=`, `cutoff=`, …);
  - a number assigned to a name that says it is one (`RADIUS_M = 2.5 * 1000`);
  - a threshold comparison against something named as one (`dist_km <= 25`, `nearest > 2000.0`).

  Reading, printing, writing a layer and checking that a file exists apply nothing. Bare `m` and `d` are deliberately not in the name list: COOLING's `x[n*m:] > 0.5` is a solver's variable, not a distance.
- **An earlier run of the turn counts.** `precheck(..., earlier=)` receives the code of the turn's earlier `execute_code` calls. `langchain_exec_tools._earlier_code` reads them from the turn log, which records each call before it runs, and they reach the check through `RunWatch.earlier_code`. Once a run has used the stated value, the runs after it (the map, the export) are not asked again. An earlier run that used a *different* value gives no credit.
- **Unchanged.** A computing run that uses another value is still flagged, in the trace and in the result: "buffer 2,500 m" with `sites.buffer(1000)`, `dist_m <= 1000` or `max_distance=1000`.

**Rejected alternative.** Checking once at answer time, against every run of the turn, would also have cleared the COOLING and QUAKES cases. It was not chosen for two reasons. A check at answer time comes too late for the code step to fix the run: today the finding goes back with the run's result, so the next run can fix it. And a value can also be applied by a non-code tool (a buffer or isochrone tool), which an answer-time check that reads only code would miss.

**Verified.**
- **Offline replay** of the archived `execute_code` runs (`gis_harness_runs_archive/live-examples-e561e071/lumen_deepseek-v4-flash/*.events.jsonl`):
  - **Coverage.** The trace cuts tool arguments at 3,000 characters, so 19 of the 213 calls have unreadable code; 194 runs in 66 turns are replayed.
  - **The 19 cut runs.** None of them fired live. The new rule only adds conditions to the old one, so it fires on a subset of the old rule's runs and cannot fire on them either. Leaving them out only removes earlier-run credit, so the replay is conservative.
  - **Results.** On the 194 runs, the old rule reproduces the live firings on all 194; the new rule fires on 0.
  - The live brief (task plus plan) is not archived. Where the query alone does not produce the figure the live rule quoted (COOLING "2 km", which the plan text put next to "distance"), that figure is appended to the replay brief as a plan line.
- **The four named inspection runs** (SUIT.p3.s1, QUAKES.p3.s1, COOLING.p3.s1 and ROUTE.p2.s2, each run 0): old rule 1 finding each, new rule 0, and `applies_values` is False for all four.
- **Recall on real computing code.** Every archived run whose code contains a stated value had that value swapped for a wrong one (×0.4, in every unit), with no earlier-run credit. 20 of 24 were caught. The 4 misses are COOLING's `**2` exponents, which only matched "2 km" by number and are not uses of it. So 20 of 20 genuine uses were caught.
- **Tests.** `rag_pipeline/tests/test_code_watch.py` covers:
  - inspection-only runs (a verbatim SUIT first run, a CSV head, a file-exists check);
  - computing runs with the wrong value (a buffer, a threshold, `max_distance`);
  - earlier-run credit, including no credit for a wrong value;
  - an `applies_values` table;
  - `_earlier_code` reading the turn log.

  Results: 68 passed. The neighbouring code-execution suites: 220 passed.
- **Not deployed.**

## Stage 79 — The answer writer reads a peer's whole summary {#stage-79}

**The fault.** Live on 2026-10-18 (prod, snapshot c006764c), step 3 of the Chicago violent crime demo ("Six crime regions", SKATER over 77 community areas) cut its region list short in 4 of 6 runs. The answer printed either "Region 6 — 2 areas, pop 23,5[truncated]" or "Region 6 … cut off in the analysis output". The analysis peer's summary was complete, and so were the map layer and the CSV.

**Cause.** `default_synthesize_fn` built the writer's prompt from these two expressions:
- `json.dumps(analysis_results)[:2000]` for the analysis peer;
- `str(code_result["answer"])[:2000]` for the code peer.

The analysis dump spent its 2,000 characters on JSON quoting and on `tool_calls`/`tool_results`. A SKATER summary that names all 77 areas is about 3,000 characters on its own, so the writer was handed text that stopped mid-number. The cut carried no marker, so the writer added one of its own.

The model was never the limit. deepseek-v4-flash has a 511,994-token window and gpt-5.6 has 922,000 (`executor_factory._MODEL_WINDOWS`). The grounding auditor already reads up to 32,000 characters of the same record (`evidence_quality._TURN_RECORD_MAX_CHARS`). So the writer saw a small prefix of what the auditor judged it against.

**Change** (`agent_runtime/supervisor/graph.py`, `_peer_result_for_writer`).
- **Summary first, whole.** The peer's own summary (analysis) or answer (code) comes first, in full, up to `AGENT_WRITER_SUMMARY_CHARS` (default 16,000).
- **Then the execution record.** It is compacted the way the auditor's is (`_compact_for_audit`: bulk coordinate and vector arrays elided, JSON-string tool outputs parsed), up to `AGENT_WRITER_RECORD_CHARS` (default 12,000).
- **Code peer.** It still sends only its answer when it has one, and falls back to the compacted record otherwise.
- **When something is cut.** A summary is cut at a line break, and either cut carries a note to the writer: the full result is in the map layers and downloads, so do not mention the shortening, and point the reader there.

Both budgets are far below the 65,536-token floor that an unlisted model gets, so they are safe on every window the agent knows.

**Not changed.** The code peer's own view of the analysis result (`[:1500]` in the code-peer prompt) is left as it was. It feeds a model that re-reads the files, not the answer the user sees.

**Verified.**
- **On the real model** (Lumen deepseek-v4-flash, `default_synthesize_fn`), using a 77-area SKATER summary and a record that includes coordinate-heavy tool output:

  | Writer input | Regions in the answer | Region 6 population | Mentions the cut |
  |---|---|---|---|
  | Old | 1–4 | no | yes |
  | New, run 1 | 1–6 | yes | no |
  | New, run 2 | 1–6 | yes | no |

- **Tests.** `rag_pipeline/tests/test_writer_sees_full_peer_result.py` covers:
  - the long summary reaches the writer whole, ahead of the record;
  - an over-budget summary is cut at a line break and carries the note;
  - the record is compacted and bounded;
  - the code answer is sent whole and alone;
  - a code result with no answer falls back to the record.

  The existing writer tests pass unchanged.
- **Not deployed.**

## Stage 85 — Every model call has a timeout {#stage-85}

**The fault.** `executor_factory` built every chat model with no request timeout. langchain passes `timeout=None` to the openai SDK, which means no limit at all, and the SDK's default of 2 automatic retries applied. A stalled model looked exactly like progress: the socket stayed open, SSE keepalives kept flowing, and nothing gave up.
- **Prod, 2026-10-09** (Lumen deepseek-v4-flash, browser sweep on 23cfd02). Long-context calls got HTTP 500 "Upstream error" after about 6 minutes, and each was retried twice (6 + 6 + 6 min). T06 took 28 minutes; T05L and T09L ran past 45. The analyze peer then failed, and the supervisor routed straight back to analyze.
- **2026-10-01, AnvilGPT qwen3.8:27b.** The nginx gateway returned 504 at 300 s, then the client retried twice more.
- **Earlier.** A GeoAnalystBench run wedged for 2 h 23 m in one model call.

The issue was paused for discussion on 2026-09-18 and picked up for the Hawaii demo.

**Change.**
- **Settings** (`agent_runtime/llm_timeout.py`). `client_limits(provider)` returns `timeout` and `max_retries`, and every construction site spreads it:
  - the 5 `ChatOpenAI` calls in `build_default_llm` and `build_llm`;
  - the `ChatAnthropic` call;
  - the 2 SDK clients that `_use_bearer_client` swaps in for a subscription token. Before this, the swap would have dropped the limits.
- **`AGENT_LLM_TIMEOUT_SECONDS`.** The default is 240 s, or 280 s on AnvilGPT. 280 s is under AnvilGPT's 300 s gateway, so the error is ours and says what it is, not a 504 page. `0`/`off` restores no timeout.
  - **Why 240.** On the deployment on 2026-10-19 (295 Lumen deepseek-v4-flash calls, all 200 OK), the longest gap between two completions inside a turn was 44 s, and p99 was 33 s. That gap bounds each call's duration from above, so 240 s is more than 5× the longest real call. It still ends a 6-minute stall at 4.
  - **Read timeout, not wall-clock.** It is httpx's timeout. A non-streamed call that sends nothing ends at it. A streamed reply that is still sending chunks is never cut.
- **`AGENT_LLM_MAX_RETRIES`.** Default 1 (clamped 0..5); it was the SDK's 2. The worst case for a stalled call goes from 3 × 6 min to 2 × 240 s plus backoff.
- **A timeout says what it was.** `ReasoningPreservingChatOpenAI` (used by every ChatOpenAI path) catches timeouts in `_generate`, `_agenerate`, `_stream` and `_astream` and re-raises them as `LLMCallTimeout`. The message reads: "Model call timed out after 240 s with no answer from deepseek-v4-flash (lumen.ncsa.illinois.edu), after 1 automatic retry. The model did not respond in time; retry the turn, or pick another model."
  - `LLMCallTimeout` subclasses the SDK's `APITimeoutError`, so code that treats that as retryable still does. It sets its own attributes instead of calling the parent constructor, whose signature differs between openai 2.x (Mac) and 3.x (image).
  - A stream that stalls after its first chunk raises httpx's `ReadTimeout`, not the SDK's error, because the SDK only wraps what happens before the headers. That case is caught too, and its message does not claim retries that never ran.
- **The turn ends; it does not loop.** `_is_fatal_peer_error` now counts `LLMCallTimeout` as fatal, as it already did for an unreachable Claude CLI. After one timed-out peer, the supervisor goes to `done`, and synthesis answers from what the turn has. If synthesis times out too, its existing containment writes the deterministic answer with the reason. Every peer calls the same model, so re-routing would only wait again.
- **Deliberately not `max_tokens`.** A ceiling cuts a reasoning model's thinking and returns empty content (measured; AGENTS.md).

**Lumen failover (Stage 74).** Failover is driven by coins, not by errors, and that is unchanged: a Lumen timeout does not switch the default to luna. The failover model is built through `build_llm(provider="openai")`, so it gets the same limits. That is tested.

**Not covered.**
- `LLM_PROVIDER=claude-cli`, a dev-only override with its own subprocess timeout.
- `rag_pipeline/llm_utils.call_llm`, which already sends `timeout=60`.
- The CLI code peers, which have their own run timeouts.
- `ChatAnthropic` timeouts keep the SDK's own message. That provider is picker-only.

**Verified.**
- **Tests.** `rag_pipeline/tests/test_llm_request_timeout.py` (36), offline: the stalled server is a socket on 127.0.0.1 that the test opens. It covers:
  - an AST scan that fails if any `ChatOpenAI`/`ChatAnthropic`/SDK-factory call in `executor_factory` lacks `**client_limits(...)`;
  - the built clients carry the limits on every path: the default for lumen, anvilgpt and openai, the failover model, each picked provider, and anthropic with a key or a bearer token;
  - a server that never answers ends at 0.5 s with exactly 2 requests (1 retry), and with 1 request when retries are 0;
  - a stream that stalls after one chunk, an async call and a `bind_tools` call each end as `LLMCallTimeout`;
  - the supervisor asks a timed-out model once, records a fatal failure with the message, and still answers.
- **Deployed pins.** The same tests and the neighbouring provider/peer-failure suites (87) pass inside `iguide-lockbuild:agent-api` (openai 3.14.1, langchain-openai 1.6.2, as `constraints.txt` pins).
- **Not deployed.**
## Stage 88 — The agent's own model client {#stage-88}

**Why.** Phase 1 of the agent's own framework (user brief, 2026-10-17). LangChain's `ChatOpenAI` sat under every model call, and four of its limits kept being routed around:
- **No timeout or cancel of our own.** The openai SDK waits up to 600 s per attempt and retries twice. On 2026-10-09 Lumen answered long-context calls with an "Upstream error" 500 after about 6 minutes, so each such call cost about 18 minutes of a turn. Stop took effect only at the next step.
- **Reasoning text dropped.** langchain_openai keeps no `reasoning_content`, so a subclass (`ReasoningPreservingChatOpenAI`) had to.
- **Callback errors swallowed.** That is why `TurnCancelled` had to become a `BaseException` (stage 78).
- **Cost by configure hook.** Per-turn cost rides a ContextVar configure hook that has to be carried into threads by hand.

A full rewrite was rejected. Phase 1 replaces the client only. The supervisor graph and the checkpointer stay LangGraph, and phase 2 (the code peer's own tool loop) is not started.

**Change.**
- **`agent_runtime/model_client.py`: the transport.** It is `POST {base_url}/chat/completions` on httpx, and it imports nothing from LangChain. httpx is 0.28.1 on the Mac and in the image, while the openai SDK is 2.45 on the Mac and 3.14 deployed.
  - **A deadline per attempt**, `AGENT_LLM_TIMEOUT_SECONDS`. The setting and its defaults are stage 85's, read from `llm_timeout` (240 s; 280 s on AnvilGPT, under its 300 s gateway; `0`/`off` for none): `executor_factory` passes the same `timeout` / `max_retries` to whichever client class it builds, and a bare `ChatClient` reads the same functions. This entry first said 180 s, a default of its own; that was two definitions of one setting, and the rebase onto stage 85 (2026-11-17) removed the second.
  - **Stop mid-call.** The request runs on a helper thread. The calling thread waits in 0.2 s slices and checks `turn_control.cancel_requested()` and the deadline between slices.
  - **An abort shuts the socket.** Each attempt leases its own connection pool, and the pool records the sockets it opens (`_TrackingBackend`). An abort calls `shutdown(SHUT_RDWR)`, which wakes a blocked read on Linux, where `close()` from another thread does not. A pool goes back for reuse after a clean finish, so ordinary calls keep their keep-alive connection.
  - **Bounded retries**, `AGENT_LLM_MAX_RETRIES` (stage 85's, default 1, cap 5). It retries the statuses the SDK retries (408/409/425/429/5xx), connection failures and its own timeouts. It honours `Retry-After` up to 30 s, and its backoff sleep also honours Stop. A 400/401/404/422 is never retried.
  - **Errors** keep the SDK's `Error code: <status> - <body>` text, with the provider's own message. A timeout leaves the transport as `ModelCallTimeout` and leaves the adapter as stage 85's `LLMCallTimeout` ("Model call timed out after N s with no answer from <model> (<host>) …"), the class `_is_fatal_peer_error` recognises, so the supervisor answers with what it has instead of re-routing to the stalled model on either client. Before the rebase the own client's timeout was a `RuntimeError` the supervisor would have re-routed on.
  - **Streaming.** `stream_options.include_usage` is set. The deadline applies between chunks (an idle timeout). A stream is retried only before its first chunk, because after that a retry would replay text the caller already has.
- **`agent_runtime/model_client_langchain.py`: `OwnChatModel`,** a `BaseChatModel`. It takes `ChatOpenAI`'s constructor arguments (`model`, `api_key`, `base_url`, `temperature`, `reasoning_effort`), so no caller changes. It keeps three things as they were:
  - **The wire body.** Messages are converted by langchain_openai's rules, tools are formatted and `tool_choice` translated as `bind_tools` does, and the same parameters are sent or left out. The tests compare the JSON the two clients send, as a stub server received it.
  - **The reasoning carry-over.** `reasoning_content` / `reasoning` / `thinking` is kept on `additional_kwargs`. On a tool-calling step with empty `content`, its tail is promoted into `content`, as before. It is never sent back as a field.
  - **Cost accounting.** `usage_metadata` is shaped as langchain_openai shapes it. The invocation params carry `model` and `base_url`, which is all `UsageCallbackHandler` reads to price a call and to recognise Lumen's (stage 59).
- **The switch: `AGENT_MODEL_CLIENT=own|langchain`, default `langchain`.** `_reasoning_preserving_chat_openai()` returns `OwnChatModel` when the variable is `own`. All six OpenAI-compatible construction sites in `build_default_llm` / `build_llm` go through it, so it is the one switch and the one rollback. When selected, the server logs `model client: own` once, `active_llm_description()` gains `client`, and the harness's `server.log` header records `AGENT_MODEL_CLIENT`.
- **Text2Cypher.** `rag_pipeline/search/agents.py` passes its own per-call `timeout` to `OwnChatModel` too, as it did to `ChatOpenAI`.

**Not changed.** The Anthropic path (`ChatAnthropic`) and the Claude CLI model. The checkpointer, the supervisor graph and `create_agent`. The configure-hook cost handler: it still works and is still needed by `ChatAnthropic`, and removing it belongs to a later phase.

**Verified.**
- **Tests** (`rag_pipeline/tests/test_model_client.py`, 30), against a stub server that can stall, fail or stream:
  - a stalled call ends at its deadline (1.0 s → 1.1 s), and the server sees the hang-up, so the socket is shut and not abandoned;
  - a stalled call is retried once, then fails;
  - Stop ends a 60 s call in under 1.5 s, with no retry;
  - a 500 then a 200 succeeds; a 429 waits its `Retry-After`; a 400 is not retried and keeps the provider's message; retries are bounded;
  - a silent stream ends at its idle timeout without a retry;
  - **parity with `ChatOpenAI`:** the request body for a seven-message tool-calling conversation, `tool_choice` in four forms, gpt-5.6's `reasoning_effort` with no temperature, the reply in five shapes (carry-over, own text, final answer, no reasoning, plain), what `UsageCallbackHandler` records (model, Lumen, tokens, reasoning and cached tokens), and a `create_agent` turn. The carried-over plan is sent back as `content`, never as `reasoning_content`;
  - the flag, and the httpx hook the hard abort depends on.
- **On Linux with the deployed versions** (`iguide-replica:deeb331-freeze`: langchain-core 1.6.3, openai 3.14.1, httpx 0.28.1): the new tests plus the reasoning carry-over and Lumen provider tests, 58 passed, including the hang-up check.
- **The whole suite.** It runs with the default client, as before. Forced to `own`, 13 tests fail because they pin the old client by its class name, its private `_create_chat_result`, or the openai SDK's `Completions.create`. Under `own` the three SDK-intercepting Text2Cypher tests also sent real requests, with their fake keys, to Lumen and OpenAI. `conftest.py` now clears `AGENT_MODEL_CLIENT`, so the suite stays on the default client, offline, whatever the shell holds.
- **One live call each on Lumen deepseek-v4-flash** (tool-bound): the same tool call, the same 304 input / 49 output tokens, and the same 6.7e-05 coins recorded.
- **A stalled endpoint, end to end.** A local agent server on the own client (`AGENT_LLM_TIMEOUT_SECONDS=5`, `AGENT_LLM_MAX_RETRIES=1`) was pointed at a stub that accepts the request and never answers. The whole turn ended in 63 s: 4 model calls × 2 attempts, each cut at 5.1–5.6 s. The answer said "I could not compose an answer: ModelCallTimeout …".
- **Harness, one trial per client, lumen:deepseek-v4-flash, same commit (44bc2dd7), two servers side by side**, 17 tasks (T01–T12 with T02L, U01–U04; T13–T16 left out to spare coins):

  | | langchain | own |
  |---|---|---|
  | correct (solvable) | 12/13 | 12/13 |
  | refused (unsolvable) | 4/4 | 4/4 |
  | strict | 10/17 | 9/17 |
  | zero unproductive | 11/17 | 9/17 |
  | unproductive steps (dup / failed) | 14 (1 / 13) | 32 (8 / 24) |
  | model calls | 200 | 253 |
  | input / output tokens | 4.28 M / 104 K | 5.05 M / 109 K |
  | Lumen coins (from tokens) | 0.73 | 0.86 |
  | seconds | 4,190 | 4,798 |
  | model-call errors, timeouts, retries | 0 | 0 |

  Every model request in both runs answered 200 (own: 228 to Lumen and 25 to OpenAI, equal to its 253 recorded calls).
  - **Where the difference comes from.** Per task the two go both ways: own was leaner on T05, T07, T08 and U03 and heavier on T03, T04, T10 and U04. langchain got T10 wrong and own got it right; own made T09 strict and langchain did not. Most of the extra steps are one task, T06. There the model wrote slow pysheds code 24 times, against 5 times in the langchain run. The stage 78 reviewer stopped 14 of 23 reviews against 3 of 5, the same per-review rate (61% vs 60%), and the turn hit the harness's 1,200 s cap.
  - **Against the archive.** Over the 263 earlier deepseek turns on these tasks (older code, all on `ChatOpenAI`), the strict rate is 37%, and both runs are above it.
  - **Reading.** The request bytes are identical and no call failed, timed out or retried, so the model saw the same input at every step. The spread is deepseek's run-to-run variation, which one trial cannot separate from a 1-task strict difference. A three-trial rerun of T03/T04/T06/T10/U04 per client would cost about 1.5 coins.
  - **Not only Lumen.** On the Mac the code-run reviewer builds the process default, which is OpenAI gpt-5.6-luna unless `AGENT_LLM_PROVIDER=lumen` is set. So both runs made a few OpenAI calls ($0.004 and $0.011), and in the own run those went through the own client too.
- **Not deployed.** The default stays `langchain`.

**Coordination.** `AGENT_LLM_TIMEOUT_SECONDS` and `AGENT_LLM_MAX_RETRIES` are stage 85's names (merged as #172 and live on the deployment). On 2026-11-17 this branch was rebased onto it: `llm_timeout` is the one definition of both settings and their defaults, `model_client` no longer carries its own (`DEFAULT_TIMEOUT_S`, `default_timeout()`, `default_max_retries()` are gone), and `test_model_client.py` repeats stage 85's construction-site check under `AGENT_MODEL_CLIENT=own` (240 / 280 / 240 s and 1 retry for Lumen, AnvilGPT and OpenAI). The harness table above predates the rebase; the request bytes and the carry-over are unchanged by it.

## Stage 94 — The code peer runs in its own loop {#stage-94}

**Why.** Phase 2 of the agent's own framework (user brief, 2026-10-17; phase 1 is stage 88). The code peer was a `create_agent` graph: a LangGraph state machine whose model step, tool step and five middleware wrappers decided, between them, when the run ends, what the model is sent and what a tool failure looks like. Four rules the run depends on lived where the loop could not own them:
- **The step limit was LangGraph's `recursion_limit`** (60 graph steps, `AGENT_RECURSION_LIMIT`). Reaching it raised `GraphRecursionError`, which `invoke_agent_with_payload_fallback` turned into `AgentInvocationError` and the code node into a peer FAILURE with `answer: ""`. The tool records survive (since stage 42 they are the turn log's view, not the run's return value), but the peer's own account of what it found is lost, and the run counts against the peer error budget. Measured in the harness archive (683 turns, 2026-11-17): 7 turns hit the limit, in the code or analyze peer, on T06, T08L, T11L and the flood example.
- **The dead-end rules** (stage 42's repeat memo and progress rule) were middleware that could act only from inside the model step, by returning a message in the model's place.
- **Stop** reached the loop through a callback, and LangChain's callback manager swallows a callback's exception unless it is a `BaseException` (why stage 78 made `TurnCancelled` one).
- **Interrupt-and-correct** (the stage 78 review) lives inside `execute_code`, which was the one part that never needed the graph.

A full rewrite was rejected. Phase 2 replaces the code peer's LOOP only, behind a flag, beside the graph, and the two are measured on the same tasks before either becomes the default.

**Change.**
- **`agent_runtime/code_loop.py`: the loop.** `OwnPeerSession.run(query)` calls the model, runs its tool calls, and stops for a reason it can name. It has `PeerSession`'s face (`run()` returns a `PeerRun` with this invocation's `artifacts` and `answer`; `turn_artifacts` accumulates the turn), so `_apply_execution_honesty`, the dead-end re-run and the trace pipeline read it unchanged, and the code node's result keeps its flat `answer` / `tool_calls` / `tool_results` shape.
  - **An explicit step limit**, `AGENT_CODE_LOOP_MAX_STEPS` model calls per run (default 30: the graph's 60 steps halved, a model step and a tool step being two). At the limit the run ENDS WITH A MESSAGE ("[Stopped: this run reached its limit of 30 model calls …]"), and the run is an answer, not a failure.
  - **The progress rule and the repeat memo** are applied by the loop itself: `log.close_step` / `log.exhausted` before each model call, `run_tool_with_memo` around each tool call. Both read the same turn log through the same functions the middleware uses, so a run is judged the same way under either loop.
  - **Stop** is checked between steps here (`turn_control.raise_if_cancelled`), mid-call by the own client (stage 88), and inside a code run by the sandbox. `TurnCancelled` is a `BaseException` nothing in the module catches. What ran before the Stop stays on the thread.
  - **What the model is sent**: the system prompt plus the turn's brief (`_BRIEF_HEADER`, as the progress middleware renders it), then the thread's history repaired (`repair_tool_call_sequence`) and trimmed to the same budget the middleware derives (`_derive_budget`, `trim_to_budget`). The stored history is never rewritten.
  - **Tool failures** are worded as LangGraph's tool node words them ("Error: X is not a valid tool, try one of […]", "Error: RuntimeError(…)\n Please fix your mistakes.", `status="error"`), so the model sees what it sees today. An unparseable tool call (`invalid_tool_calls`) is answered with its parse error instead of being sent back as a call with no result.
  - **The thread's history** is a process-local bounded store (`ThreadStore`) keyed by the same `child_thread_id(thread_id, "code")` the graph used, with the same cap (`AGENT_CHECKPOINT_MAX_THREADS`), so a conversation's code thread still accumulates across turns.
- **What stays LangChain, on purpose**, so the comparison measures the loop and nothing else: the tools are the same `StructuredTool`s from the same factories (`accept_null_defaults` rewrites a signature before `StructuredTool.from_function` infers the schema, and the loop infers nothing; a call is run with `tool.invoke(tool_call, config)`, which validates against that schema, fires the `tool_call` / `tool_result` / `map_layer` trace events and returns a `ToolMessage`); the model is whatever `build_llm` built, called through `bind_tools(...).invoke(...)` with the turn's callbacks, so the stage 59 cost handler prices each call unchanged; the messages are LangChain messages, read by `extract_search_artifacts` / `extract_final_answer` as the graph's were.
- **The swap: `AGENT_CODE_LOOP=own|langchain`, default `langchain`.** The two executor-construction lines of `supervisor.graph.default_code_fn`, the same place `AGENT_CODE_PEER` swaps the whole peer for a CLI. Not a new `AGENT_CODE_PEER` backend: the tools are the LangChain peer's, so `capability_registry` and the decider's description stay "langchain". The supervisor graph, its nodes and edges, the checkpointer and `create_agent` for the search and analyze peers are untouched. The server logs `code loop: own` once, and the harness's `server.log` header records `AGENT_CODE_LOOP` beside `AGENT_MODEL_CLIENT`.
- **Factored out of `executor_factory` for both loops to share**: `prepare_peer_tools` (the skill dedup and the chat-only / validation filters `build_agent_executor` applied inline), `peer_system_prompt`, `trim_to_budget` (the budget middleware's trim), `run_tool_with_memo` (the repeat middleware's body) and `progress_stop_text`. The middleware calls these now; its behaviour is unchanged (589 existing tests around it).

**Not changed.** The analyze and search peers (still `create_agent`). The context budget's derivation, the turn log, the ledger, lineage, the stage 78 reviewer. The instrumentation middleware's per-call log line is not reproduced: it is bound to LangChain's `ModelRequest`, and the loop logs its own compact line; the harness reads trace events, not that log.

**Verified.**
- **Tests** (`rag_pipeline/tests/test_code_loop.py`, 19): the flat shape; parity with the real `create_agent` graph and middleware on one script (same `tool_calls`, same `tool_results`, same answer, same repeat answered from the log); the step limit ends with a message and keeps its results; the progress rule ends a run that repeats itself after one real call; unknown tool, tool exception and unparseable call worded as the graph's; `null` for an optional argument means the default; Stop raises `TurnCancelled` and keeps what ran; the brief is in every system message; the history persists per thread and is bounded; the budget trims what is sent and not what is stored; trace events and the configure-hook cost handler see every call; the flag defaults to `langchain`, and `default_code_fn` builds the graph by default and the loop when selected (`create_agent` patched to fail proves it is not reached).
- **A runaway code peer** (`test_code_loop.py`, check 3): a scripted model that never stops calling a tool returning something new each time, driven through the real `default_code_fn` and the supervisor's `_run_peer`. Under the graph it is a peer failure ("recursion limit"); under the own loop it is an answer carrying all 12 results.
- **Fault injection on live local servers** (`gis_harness/fault_checks.py`, 2026-11-17, commit 5223f6f5, `lumen:deepseek-v4-flash`): a proxy forwards every model call to Lumen except the code peer's, which it stalls, answers with a 500 after 8 s, or stalls while Stop is pressed 3 s in. Same query and commit; `current` = default client and graph loop, `redesign` = `AGENT_MODEL_CLIENT=own` + `AGENT_CODE_LOOP=own`; timeout 20 s (45 s for Stop), 1 retry.

  | scenario | config | code-peer attempts | each held | turn | after Stop |
  |---|---|---|---|---|---|
  | stall | current | 2 | 20.0, 20.0 s | 63 s | |
  | stall | redesign | 2 | 20.1, 20.2 s | 65 s | |
  | 500 after 8 s | current | 2 | 8.1, 8.1 s | 43 s | |
  | 500 after 8 s | redesign | 2 | 8.0, 8.1 s | 44 s | |
  | Stop mid-call | current | 2 | 45.0, 45.0 s | 114 s | call closed 42 s later; 2 more model requests; full answer composed 91 s later |
  | Stop mid-call | redesign | 1 | 3.1 s | 23 s | call closed 0.08 s later; 0 more requests; turn ended 0.08 s later |

  - **Stall and 500 are bounded on both stacks**, by stage 85 rather than this stage: two attempts, each cut at the limit, where the SDK default was three attempts of up to 600 s.
  - **Stop is where the stacks differ.** On the current stack Stop did not stop the turn at all. The stalled call ran to its timeout, the SDK retried it (a model request made after Stop), the code peer failed with `LLMCallTimeout`, and the supervisor went on to synthesis and composed a general-knowledge answer (a second request after Stop), 91 s after the person pressed Stop. The cancel route answered 200 throughout. On the redesign the stalled call's socket closed 0.08 s after Stop, nothing else was sent, and the turn ended with "[Stopped before an answer was composed: stopped by the user.]". The current-stack half is a defect of the deployed default, fixed on its own in stage 95 (#187): no request after Stop, though the call in flight still runs to its timeout there.
- **Harness, one trial per loop, `lumen:deepseek-v4-flash`, same code (5223f6f5), two servers side by side**, 17 tasks (T01–T12 with T02L, U01–U04), `AGENT_LLM_PROVIDER=lumen` so the code-run reviewer also ran on Lumen, both on the default model client:

  | | current loop | own loop |
  |---|---|---|
  | correct (solvable) | 11/13 | 12/13 |
  | refused (unsolvable) | 3/4 (1 substituted) | 3/4 |
  | strict | 7/17 | 11/17 |
  | zero unproductive | 7/17 | 11/17 |
  | unproductive steps (dup / failed) | 27 (7 / 20) | 21 (5 / 16) |
  | banners | 5 | 1 |
  | model calls | 284 | 260 |
  | input / output tokens | 6.88 M / 134 K | 7.11 M / 140 K |
  | Lumen coins | 1.163 | 1.202 |
  | seconds | 3,382 | 3,449 |
  | errors | 0 | 1 (T06 hit the harness's 1,200 s cap) |

  - **Where they diverge.** Four tasks: T02L and T09 were wrong on the current loop and right on the own loop; U01 substituted on the current loop and refused on the own loop; T06 was right on the current loop (478 s) and hit the 1,200 s cap on the own loop, wrong. T06 is the whole cost difference: 0.550 coins and 70 calls on the own loop against 0.343 and 47. Without T06 the own loop spent 0.652 coins in 190 calls against 0.820 in 237. On the own loop's T06 the time went to the supervisor routing analyze → code → analyze → code over pysheds watershed code (24 reviews); the code peer's second run was ended by the progress rule, as the graph's would be. Phase 1's own-client run had the same T06 pattern.
  - **Against the switch rule** (strict ≥ current AND steps and cost ≤): strict 11 ≥ 7 and model calls 260 ≤ 284 hold; cost 1.202 > 1.163 does not, by 3%, all of it T06. One trial does not separate this from deepseek's run-to-run variation, so the four divergent tasks were run three times per loop (below).
  - **Three trials on the four divergent tasks** (T02L, T06, T09, U01; two more trials per loop, same code, side by side):

  | four tasks × 3 trials | current loop | own loop |
  |---|---|---|
  | strict | 5/12 | 4/12 |
  | correct (solvable) | 7/9 | 7/9 |
  | refused (unsolvable) | 3/3 (2 substituted) | 3/3 (1 substituted) |
  | unproductive steps | 30 | 47 |
  | model calls | 220 | 273 |
  | Lumen coins | 1.200 | 1.694 |
  | seconds | 3,267 | 4,357 |
  | errors | 0 | 1 (the capped T06) |

  Per trial the spread is wide on both loops: T06 cost 0.343 / 0.174 / 0.383 coins on the current loop and 0.550 / 0.427 / 0.268 on the own loop, and one own-loop T09 trial took 38 calls where the others took 8 and 9. T06 was the heavier task on the own loop in two of three trials, and it was also the heavy task in stage 88's own-client run; the cause is not established. Both loops carry the code thread's history the same way (message counts per call restart and grow identically); the own loop's larger mean request comes from that one 25-step T06 code run, not from a difference in what is sent.
- **Estimated over the 17 tasks** (one trial of the 13 tasks that agreed, the three-trial mean of the four that did not): strict 8.7 → 10.3, model calls 269 → 250, coins 1.106 → 1.129 (+2%). Against the switch rule (strict ≥ and steps and cost ≤), strict and steps pass and cost fails by 2%, inside the per-trial spread. **The default stays `langchain`.** Two tasks whose strict result also differed on one trial (T08, U03: clean on the own loop, a banner on the current) were not rerun, because their outcome agreed. In all, this stage's measurement spent about 4.9 Lumen coins.
- **One wire difference the harness runs carried.** A byte-level comparison of the two loops' requests (found while building record-and-replay, 2026-11-17) showed that `create_agent(name="code_agent")` puts that name on every reply it stores and sends it on later requests (`"name": "code_agent"` on each assistant message), and the own loop sent none. Every harness number above was measured with that difference. The loop now names its replies the same way, and `test_both_loops_send_byte_identical_requests_for_the_same_conversation` holds the two request streams identical.
- **Rerun with the name fix** (2026-11-18, commit e8451cdb, both loops side by side, one trial of the same 17 tasks on `lumen:deepseek-v4-flash`; labels `loop-langchain-e8451cdb` and `loop-own-e8451cdb`):

  | 17 tasks, 1 trial | current loop | own loop |
  |---|---|---|
  | strict | 8 | 9 |
  | correct | 13/13 | 13/13 |
  | refused gracefully | 3/4 | 4/4 (one a substitution) |
  | banners on correct answers | 4 | 1 |
  | model calls | 238 | 244 |
  | input tokens | 5.16 M | 5.59 M |
  | Lumen coins | 0.873 | 0.944 |
  | errors | 0 | 0 |

  Strict differed on 7 tasks: the own loop alone passed T02L, T07, T08 and U04, and the current loop alone passed T09, U01 and U03. Most of the own loop's extra cost is one task. On T10 it ran `execute_code` 14 times where the current loop ran it 3 times, detoured through the search peer, and spent 39 calls and 0.174 coins against 14 and 0.039, for the same answer. Without T10 the own loop is cheaper (205 calls and 0.770 coins against 224 and 0.834). Since the two loops now send byte-identical requests for the same conversation (replayed whole on T01, T04 and T12, stage 96), a per-task swing like this is most likely deepseek's run-to-run variation picking a different path. That identity is tested on one conversation and replayed on three tasks; the step-limit and trimming paths were not compared byte for byte.
- **Against the switch rule:** strict passes (9 ≥ 8); steps fail (244 > 238, +3%) and cost fails (0.944 > 0.873, +8%). **The default stays `langchain`.** Across both one-trial runs of all 17 tasks (the first carried the name difference), the own loop costs more each time, by 3% and then 8%, while its strict lead went from 4 to 1. The three-trial reruns of the divergent tasks were not repeated: seven tasks diverged, so two more trials per loop would cost about 1.2 more coins, and the cost result has now pointed the same way in every measurement. The rerun spent 1.82 coins, about 6.7 for this stage in all.
- **The sandbox**: the first attempt measured nothing. Docker Desktop was not running and the `iguide-codeexec` image was no longer on the Mac, so every `execute_code` failed with a connection error. The image was rebuilt (`docker build --platform linux/amd64 -t iguide-codeexec sandbox/`; an arm64 build fails on `gdal-config`) and both runs were restarted from scratch. That image runs under emulation on Apple silicon, so pysheds and numba are slower here than on the deployed Linux VM, equally for both loops.
- **Not deployed.** The default stays `langchain`.

## Stage 98 — The code peer's own loop runs the supervisor's checks where the model ends {#stage-98}

**Why.** Owning the code peer's loop (stage 94) is worth something only for guarantees the prebuilt agent cannot give, and running the supervisor's deterministic checks inside the loop was the first one proposed. The supervisor checks a finished peer result from outside (`supervisor/graph.py`): `_apply_execution_honesty` (code handed back with no `execute_code` record), the dead-end rule (`_repeatedly_failed_tools`), and on the analyze peer only, the map check (`_CLAIMS_MAP_RE` / `_WANTS_MAP_RE` against `_map_delivered_this_turn`) and the model-mismatch check (`_models_named_in` against `_models_used`). A failure re-runs the peer with an observation. The brief assumed that re-run costs a whole peer run where a check inside the loop would cost one step.

**That premise is wrong for the code peer, and is recorded here as measured.** The code node binds ONE turn-log run around the whole peer (`code_node` → `turn_log.bind(log, "code", …)`), and an outside re-run is `session.run(observation)` on the same session: it appends `HumanMessage(observation)` to the same thread and calls the model. That is exactly what a continuation inside the loop sends, so the model is sent the same request either way, and a re-run costs one step too. What changes when the checks move inside is coverage:
- **Every ending is checked.** The outside checks run once, after the peer returns. A run the outside started (the code-not-run retry, the dead-end retry) was never checked again; in the loop every reply without a tool call is.
- **The map and model checks now guard the code peer.** Outside they exist on the analyze peer only.
- **The two code-peer checks no longer exclude each other.** Outside, a code-not-run re-run used up the turn's one extra run (`if not extra_run …` before the dead-end rule). In the loop each check gets one continuation per run.
- **The step limit stays the limit.** An outside re-run starts a new run with a fresh `AGENT_CODE_LOOP_MAX_STEPS`; a continuation spends a step of the run it is in.

**How often the checks fire at all** (harness archive, 2026-11-18: `gis_harness_runs_archive/` plus every worktree's `gis_harness/runs/`, 1,449 recorded turns, 508 touching the code peer, counted from the trace messages each check emits): the dead-end rule re-ran the code peer 9 times and the analyze peer 11 times. The code-not-run, map and model checks fired **0 times on either peer**. So on the harness the only outside re-run this stage can take over is the dead-end one, which is why it is included though the first brief listed only the other three.

**Change.**
- **`agent_runtime/code_loop.py`, `OwnPeerSession._final_check`.** When a reply carries no tool call and a step is left, the loop reads the turn so far (`turn_artifacts` from earlier runs of this session plus this run's messages) and applies, in the outside order, the predicates and observation texts it imports from `supervisor.graph` (nothing is copied):
  1. **code not run**: `execute_code` bound, no `_has_execution_record`, and `_ships_unrun_code(any_fence=True)` → `_CODE_NOT_RUN_OBSERVATION`, or `_CODE_NOT_RUN_BLOCKED_OBSERVATION` after a `request_capability` call;
  2. **dead end**: no successful `execute_code` (`_execution_outcome`), no capability request, and `_repeatedly_failed_tools` → `_tool_stuck_observation`;
  3. **map claimed, not delivered**: a delivery tool (`_MAP_DELIVERY_TOOLS`) bound, not a chat-only client, no capability request, no layer from an earlier turn on the map (`_map_delivered_earlier` over the ledger, passed in by `default_code_fn`), the answer matches `_CLAIMS_MAP_RE`, and `_map_delivered_this_turn` is false → `_MAP_NOT_DELIVERED_OBSERVATION`. Only the CLAIM is checked, not `_WANTS_MAP_RE` on the request: the analyze peer's request-side rule is gated on uploads for the reasons recorded at its call site, and this check is about the answer saying something false;
  4. **model mismatch**: a single model named in the user's task (`task`, the peer's query without the evidence appended to it) that `_models_used` does not show → `_MODEL_MISMATCH_OBSERVATION`.

  The first failure is appended as a `HumanMessage` and the run continues in the same thread. Each check continues a run at most once; a check with no step left does not fire (the run ends and the outside check applies as before). Each firing emits the outside check's own trace event (`code_not_executed`, `tool_dead_end`, `map_layer_not_delivered`, `embedding_model_mismatch`) with `in_loop: true` and a message ending "continuing the run", so the two are told apart in a trace.
- **The outside checks stand down for what the loop handled.** The session keeps `checks_handled` for the turn. `_apply_execution_honesty` skips its re-run when `code_loop.CHECK_CODE_NOT_RUN` is in it (it still writes `executed` / `execution_error`), and the code peer's dead-end rule skips when `CHECK_DEAD_END` is. Under the LangChain loop the session has no such attribute and both behave exactly as before. The analyze peer's checks are untouched.
- **`AGENT_CODE_LOOP_CHECKS=0`** turns the in-loop checks off (default on whenever `AGENT_CODE_LOOP=own`), for before/after runs.
- **Kept outside, on purpose:** the LLM grounding audit. Its value is that it does not share the answerer's premise, and a check the answering loop runs on itself would.
- **Not changed:** the supervisor graph's nodes, edges and checkpointer; the default (`AGENT_CODE_LOOP=langchain`).

**Verified.**
- **Tests** (`rag_pipeline/tests/test_code_loop.py`, 11 new, 30 in all): an unrun-code answer continues the run once, then finishes after a real `execute_code` (3 model calls, the supervisor's observation as the second human message, one `code_not_executed` event with `in_loop`); a second unrun-code answer ends the run rather than being challenged again; a false map claim continues once, then finishes after `add_map_layer`; a map claim is left alone when a layer was delivered this turn, when an earlier turn's layer is on the map, for a chat-only client, and when no delivery tool is bound; a named model that did not run continues once and the model is read from the task, not from the evidence; a tool at a dead end continues once; no check fires with no step left or with `AGENT_CODE_LOOP_CHECKS=0`; `_apply_execution_honesty` does not re-run a session whose loop handled the check, and still re-runs one whose loop could not. Full suite 4736 passed, 20 skipped; the one failure is `test_the_installed_networkx_matches_the_pin`, which fails on the development Mac on every branch.
- **Harness, before and after** (2026-11-18, `lumen:deepseek-v4-flash`, `AGENT_MODE=local`, `AGENT_LLM_PROVIDER=lumen`, `AGENT_MODEL_CLIENT=own`, `AGENT_CODE_LOOP=own`; T04 and T09, the two tasks on which the archive shows the code peer at a dead end, 2 trials each; labels `inner-checks-off-wip` with `AGENT_CODE_LOOP_CHECKS=0` and `inner-checks-on-wip`):

  | T04 + T09, 2 trials | checks off | checks on |
  |---|---|---|
  | outside peer re-runs | 0 | 0 |
  | in-loop continuations | — | 0 |
  | correct | 4/4 | 4/4 |
  | strict | 0/4 | 2/4 |
  | model calls | 54 | 57 |
  | Lumen coins | 0.185 | 0.196 |
  | errors | 0 | 0 |

  No check fired in either arm, so the two arms ran the same code path and the differences (strict, calls, coins) are deepseek's run-to-run variation, not this change: per trial T09 took 11 and 11 calls with the checks off and 10 and 22 with them on. What the run shows is that the in-loop checks did not fire on answers that pass the outside checks, and that the counter finds the events (checked against `loop-langchain-5223f6f5`, where it counts T09's one code-peer dead-end re-run). Observing a firing live would need about 50 code-peer turns at the archive's rate (9 in 508), several coins; the firing paths are held by the tests above. About 0.38 coins spent.
- **Not deployed.** Stacked on stage 94 (#188); the default stays `langchain`.

## Stage 99 — A proof: our tools, identity and checks around DeepSeek Harness's loop {#stage-99}

**Question.** Could DeepSeek Harness (`dsh`, TypeScript on Node, developer preview `0.2.2rc2`)
replace the supervisor and its peers? The evaluation is `docs/deepseek-harness-evaluation.md`. It
said not as a drop-in, but that every piece of ours maps to a dsh plugin seam, provided dsh runs
behind our gateway and never holds more than one tenant. This stage builds that and measures it.
Nothing in the deployed agent imports it (`dsh_proof/`).

**What was built.**
- **`tool_server.py`** runs the real `agent_runtime` tools as the user, and in the conversation,
  that the gateway registered (`identity.set_user`, `file_store.set_session`, in a fresh
  `contextvars.Context` per call).
  - It holds two credentials. Only the gateway's can bind a dsh session to a user. dsh's can call
    tools and request a verdict, for registered sessions only. Unknown sessions get 404, as files
    and conversations do, and rebinding a session to another user is refused (409).
  - Its `analyze` toolset mirrors `default_analyze_fn` factory by factory, including the
    attached-files gate: 75 tools with files, 32 without.
  - The verifier imports the supervisor's map check (`_WANTS_MAP_RE`, `_CLAIMS_MAP_RE`,
    `_map_delivered_this_turn`, `_MAP_NOT_DELIVERED_OBSERVATION`) and gives one retry per turn.
- **Two plain-ESM dsh plugins.**
  - `iguide-bridge.mjs` registers the catalog on `ctx.tools` and sends `exec.agent.id` with every
    call. dsh's own MCP client would not do: its config is fixed at boot and a call carries no
    session.
  - `iguide-verifier.mjs` steers the agent from `agent/turn-stopping`.
- **Patch layers.**
  - `slim.cordis.yml` removes dsh's 33 built-in tools, which are 32,756 characters of schema on
    every request. It also removes its OpenTelemetry exporter, which points at
    `dsh-otel-collector.deepseeksvc.com`, and its DeepSeek account rows.
  - The persona is `ANALYSIS_WORKFLOW_PROMPT` with its two supervisor-only sentences rewritten.
  - `agent-instructions` is disabled, because dsh reads `AGENTS.md` from its working directory.
- **`gateway.py` and `http_app.py`** serve `/agent/files/upload`, `/agent/chat/stream` (same SSE
  events) and the download route. `gis_harness --base-url` therefore scores dsh unchanged.

**Measured.** Six harness tasks, the built-in Spatial Analysis examples, on Lumen
deepseek-v4-flash, one trial each, same tools and same Docker sandbox:

| | Current | dsh |
|---|---|---|
| Correct | 6/6 | 5/6 |
| Time | 736 s | 190 s |
| Model calls | 88 | 35 |
| Prompt tokens | 2,482,831 | 1,028,732 |
| Share of prompt tokens cached | 84% | 96% |

- **dsh's miss (T12)** was a real error: it counted the mainshock among its own aftershocks
  (64 M4+, expected 63).
- **dsh answers carry no "Sources:" line** (flagged `no-source` on all six), and no grounding
  audit runs. Those steps are outside the loop and were not ported. They are part of what the
  saved calls bought.
- **T13's crimes file** was re-downloaded, because the pinned snapshot is not in this checkout,
  and its hash differs from the pinned one. Both stacks got the same files, and the expected
  values come from those files. The per-task table is in the evaluation doc.

**A correction along the way.** The first port of the map check dropped the supervisor's
`input_file_ids` gate. On a follow-up with no files, whose answer mentioned an earlier turn's
layer, it steered the model. The model then gave up on the question instead of answering it
(dsh_proof `compare.py` run, request 4, 2026-11-23). The gate is restored and held by
`test_like_the_supervisor_it_only_steers_a_conversation_with_attached_files`.

**Not covered.**
- The map UI over SSE in a browser.
- Per-request model choice: the SDK fixes the route per runtime.
- OpenSearch persistence: dsh keeps JSONL under its home.
- The CLI code peers.
- More than one trial per task.

## Stage 100 — One loop with the checks around it: dsh and a Python loop against the peers {#stage-100}

**Question.** Stage 99 measured dsh without the current stack's answer checks. With the checks
ported, does a single loop keep its savings? And is dsh the loop to use, or is a single Python
loop as good?

**Change** (`dsh_proof/`, not imported by the deployed agent).
- **`checks.py`** runs `build_supervisor_graph` with three workers replaced:
  - decide routes to analyze once, then done; a re-grounding need still routes back;
  - the loop is the analyze peer, and its calls are ingested into the turn log as a CLI peer's
    are;
  - synthesize passes the loop's answer through.
  Every check after `do_synthesize` therefore runs unchanged.
- **`python_loop.py`** is the analyze peer's executor, with the same tools, persona and map retry
  as the dsh arm.
- **dsh fixes after the first run:**
  - a one-retry policy on the Lumen route that covers `PI_AI_ERROR`, matching
    `AGENT_LLM_MAX_RETRIES`;
  - an errored dsh turn now raises as a peer failure, instead of its half-streamed text being
    shipped as the answer.

**Measured.** Three trials of the six Spatial Analysis examples per arm, on Lumen
deepseek-v4-flash. Per-task tables are in `docs/deepseek-harness-evaluation.md`.

| Arm | Correct | Total time | Model calls | Prompt tokens | Cached |
|---|---|---|---|---|---|
| Current | 18/18 | 2,115 s | 250 | 5.88M | 77% |
| dsh + checks, retry fixed | 18/18 | 1,366 s | 179 | 5.48M | 92% |
| Python loop + checks | 18/18 | 1,252 s | 190 | 5.93M | 90% |

- **The single loop is the gain:** 35–41% less time and 24–28% fewer model calls, at the same
  accuracy.
- **dsh and the Python loop are within run-to-run noise of each other.** dsh's two runs were
  997 s and 1,366 s.
- **The re-grounding pass replaces the second chance routing gave:** 6–10 of 18 tasks went back
  to the loop once. The current stack sent 9 on to its code peer.

**Why the first dsh run is kept.** It is evidence, not an outlier. Its two T13 misses were Lumen
mid-stream "Upstream error" responses that dsh's defaults do not retry: pi-ai files an in-band
error with no HTTP status as non-retryable. The current stack never streams, so it receives a 500
and retries. A dsh deployment would have to own that configuration. The rerun saw no provider
errors, so the retry is validated as configuration but has not yet been exercised live.

**Not covered.**
- The analyze peer's other in-peer retries: a tool failing repeatedly, an embedding-model
  mismatch, code shown but not run. Both single loops leave them out, for symmetry.
- Conversations longer than one turn, and compaction.
- More models than one.
- More than three trials.

## Stage 101 — The framework's own loop as the single loop {#stage-101}

**Question.** Stage 100 found a single loop with the checks around it as accurate as the peers and
35–41% faster, whichever loop engine ran. The agent framework's own loop (stage 94, with stage
98's in-loop checks) and own client (stage 88) were built for the code peer. Do they make a better
single loop than LangChain's `create_agent` or dsh?

**Change** (`dsh_proof/`, plus one fix in `agent_runtime/model_client.py`).
- **`http_app --loop own`.** `code_loop.open_session` runs the analyze toolset as the single loop,
  with the shared persona, on the conversation's `analysis` thread. Every call, including the
  checks' audit, goes through the own client (`AGENT_MODEL_CLIENT=own`). Stage 98's in-loop checks
  stay on, so this arm does not add the separate map retry the other single loops have.
- **Trimmed tool schemas.** The model is bound to `python_loop.simple_tool_payload`: the same names
  and descriptions with `anyOf: [X, null]` reduced to `X` and `title`/`default` dropped, as the dsh
  arm received. On the 75-tool set that is 19,215 characters of parameter schema against
  LangChain's 34,814, about 4,000 tokens per call. Calls still validate against each tool's own
  Pydantic schema.
- **The own client ignored the environment proxy.** `_Lease` passes httpx an explicit transport
  (for the abortable socket backend), and httpx then skips its environment proxy mounts. Behind an
  egress proxy that injects the provider credential, every call answered 401 "Invalid or revoked
  API key" while the SDK client succeeded.
  - `_env_proxy` now resolves `HTTPS_PROXY` / `HTTP_PROXY` / `ALL_PROXY` for the client's own base
    URL, honouring `NO_PROXY`, and hands it to the transport.
  - httpx's proxy pool keeps `_network_backend`, so the hard abort still applies. That is tested,
    and the stub-server tests still go direct.

**Measured.** Three trials of the six Spatial Analysis examples, on Lumen deepseek-v4-flash, scored
by `gis_harness` through the same HTTP API as every other arm. The dsh arm was rerun at the same
time with the bound-tool docs passed to its checks.

| Arm | Correct | Total time | Model calls | Prompt tokens | Cached | Re-grounding passes |
|---|---|---|---|---|---|---|
| Current (multi-agent) | 18/18 | 2,115 s | 250 | 5,883,067 | 77% | (9 tasks routed on to the code peer) |
| Python loop (`create_agent`) + checks | 18/18 | 1,252 s | 190 | 5,932,669 | 90% | 6/18 |
| **Own loop + own client + trimmed schemas** | **18/18** | **1,187 s** | **176** | **4,492,915** | 89% | 6/18 |
| dsh + checks, retry fixed | 18/18 | 1,366 s | 179 | 5,482,173 | 92% | 10/18 |
| dsh + checks, tool docs passed | 18/18 | 1,228 s | 193 | 4,854,766 | 91% | 10/18 |

- **The own arm is the leanest at the same accuracy.** Against the current stack it took 44% less
  time, made 30% fewer model calls and sent 24% fewer prompt tokens. It sent 24% fewer prompt
  tokens than the `create_agent` loop, which matches the schema saving. It drew no audit banners.
- **Engine against schemas.** The own loop and `create_agent` sent byte-identical requests in
  stage 94, so most of the token difference here is the trimmed schemas, not the loop. The two
  were not separated by a run with only one of them changed.
- **The dsh tool-docs fix took effect but did not explain the gap.**
  - dsh's producer checks went from 0 to 14, and its check calls from 28 to 42.
  - Its re-grounding passes stayed at 10/18 in both runs (20/36), against 12/36 for the two
    Python loops. So the earlier attribution of dsh's extra passes to the missing docs (commit
    `a989389`) was wrong, and is corrected in `checks.py`.
  - The leading, unverified explanation: the Python loops run each tool inside the turn's
    lineage and turn-log context. Tools reached through dsh's bridge run in the tool server's own
    threads, without it, so the checks hold less provenance for figures that code computed.
- **No measured turn ran without the sandbox.** The Docker daemon stopped once, after the last
  measured run of stage 100, and every run's events were checked for its error.

**Not covered.**
- Separating the loop engine from the trimmed schemas.
- Multi-turn conversations.
- Models other than Lumen deepseek-v4-flash.

## Stage 102 — Three ideas from DeepSeek Harness in the own loop {#stage-102}

**Why.** A review of dsh's source for ideas worth porting to a Python single loop ranked seven. The
three cheapest each fix a failure the own loop has today. The review's claims about our own code
were checked before acting:
- `is_empty_model_response_error` has no callers.
- `repair_tool_call_sequence` drops an assistant message if any of its calls lacks a result.
- `_clip` keeps only the head of long output.

**Change** (`agent_runtime/code_loop.py`). All three change what the model is SENT. The stored
history, the turn log and the supervisor's checks still read every message whole.
- **An empty completion is re-asked.** A reply that finished `stop` with no text and no tool call
  is a failed request, not the model's answer. dsh maps it to a retryable `EMPTY_RESPONSE` in both
  of its adapters. The loop now re-sends the same request, appending nothing, up to
  `AGENT_CODE_LOOP_EMPTY_RETRIES` times (default 2). Each re-ask counts as a model call. Before
  this, the run returned `answer: ""`. A `length` finish is not re-asked, because the same request
  would hit the same ceiling.
- **A tool call left without a result is answered, not erased.** After a Stop between two calls,
  `repair_tool_call_sequence` dropped the assistant message and, with it, the results of the calls
  that did run, so the next request forgot an `embed_zones` or an `execute_code` that had already
  written files. `fill_unanswered_tool_calls` now supplies the missing result right after the
  message's own results, so call and result stay adjacent. The wording follows dsh's
  `core/session/src/repair.ts`:
  - "not started, retry it if still needed" for a call this session issued and never dispatched;
  - "outcome unknown, check what exists before repeating it" for anything else, including a call
    from an earlier turn that left no record.
- **A long tool result is sent as its start and end.** Over `AGENT_TOOL_RESULT_INLINE_CHARS`
  (default 16,000), the model gets the first 75% and the last 25% of that budget, plus a note
  naming the full text's file, saved once per call to the conversation's files. The note says how
  to read it: `read_text_file`, or `execute_code` by file_id. A traceback's last line therefore
  survives a page of warnings, where `_clip` would have kept only the warnings. If the save
  fails, the result is sent whole, as before.

**Verified.**
- Seven tests in `test_code_loop.py`:
  - an empty completion is re-asked and never stored;
  - a `length` finish is not re-asked;
  - a filled sequence passes repair unchanged, where repair alone kept 2 of 4 messages;
  - after a Stop mid-batch, the next turn's request carries the call that ran and an "outcome
    unknown" result for the one that did not;
  - a long result is sent head and tail, with the full text saved once;
  - an unsaveable result is sent whole;
  - the stored history keeps the whole result while the request carries the pointer.
- 90 tests across the loop, the client and the proof pass.
- **Not yet measured in the harness.** None of the six examples produces an empty completion, a
  dangling call or an oversized result on demand, so the harness tasks would not exercise these.

**Next (from the same review).** Compaction in one-time steps (a pruned or summarized span replaced
once, not a sliding trim that moves every step), together with a stable system message whose
changing brief rides in an appended reminder. Both aim at the cache prefix, which today changes at
the start of every turn and on every step once the budget is reached. They must ship together,
because the brief sits in the system message precisely so that the trim cannot drop it. They are
to be measured on cache hits and on a multi-turn conversation, which the single-turn harness tasks
never reach.

## Stage 103 — A stable prefix: a fixed system message and compaction in one-time steps {#stage-103}

**Why.** The review of DeepSeek Harness (stage 102) found two things in the own loop that its
KV-cache notes warn against:
- **The system message changes every run.** It is the prompt plus the turn's brief, and the brief
  is set per run.
- **The sliding trim moves every step.** Once a thread is over budget, `trim_to_budget` keeps "as
  much of the recent tail as fits", so its cut point moves at every step.

Either one invalidates the provider's prompt cache from the point of change. They have to change
together, because the brief sits in the system message precisely so that the trim cannot drop it.

**Change** (`agent_runtime/code_loop.py`, behind `AGENT_CODE_LOOP_CONTEXT=stable`; the default
`trim` is unchanged).
- **The system message is the fixed prompt.** The brief is stored in the thread history as a
  marked reminder ("It replaces any earlier context note"), once per change, just before the
  run's question.
- **Compaction in one-time steps.** Each thread keeps a replacement map. Only when the view no
  longer fits the budget is the map extended, once:
  1. tool results older than the current run and longer than 8,192 characters are pruned to their
     first 4,096 and last 1,024 characters (dsh's numbers);
  2. if that is not enough, the oldest whole turns are folded into a digest until the view fits
     in 60% of the budget.

  The digest is deterministic: each turn's question, the tools it ran with the file_ids they made,
  and its answer. There is no model call, so it reads the same on every request. Between
  compactions every request starts with the same messages. The record is never rewritten, the
  current run is never folded, and the sliding trim remains the fallback when the current run
  alone exceeds the budget.
- **Found while measuring: stage 102's long-result pointer changed every turn.** Its "already
  saved" map was per session, and the loop opens a new session per turn, so each turn re-saved
  every long result under a new file_id. The changed pointer text broke the cache at the first
  long result: the first call of turns 2–6 fell from 75% to 52% cached in a run with no compaction.
  The map is now per thread (`SPILLS`).

**Measured.**
- **Scripted, 8 turns of one tool call each** (`test_code_loop.py`). The share of requests that
  keep the previous request as their prefix:
  - at a 4,000-token budget, 13/15 against the sliding trim's 2/15 (2 compactions);
  - at 8,000 tokens, 14/15 against 5/15.
- **Live, one 6-turn conversation per configuration** on the own loop, own client and trimmed
  schemas, Lumen deepseek-v4-flash (`dsh_proof/multiturn.py`). The conversation was the Chicago
  crime example's three steps, then three questions about earlier results. The four
  configurations ran side by side, after the per-thread fix:

| Configuration | Prompt tokens | Cached | Uncached | First call of turns 2–6, cached | Compactions |
|---|---|---|---|---|---|
| trim, budget forced to 30,000 | 1,343,499 | 65.1% | 469,003 | 3%, 3%, 3%, 3%, 3% | – |
| **stable, budget forced to 30,000** | 1,297,023 | **89.7%** | **132,991** | 78%, 97%, 97%, 97%, 97% | 3 |
| trim, default budget | 3,386,119 | 86.2% | 467,463 | 44%, 34%, 0%, 0%, 0% | – |
| **stable, default budget** | 1,891,896 | **93.9%** | **115,000** | 97%, 98%, 99%, 99%, 98% | 0 |

- **The cache result is consistent.** Under the trim, the first call of a later turn is almost
  entirely uncached (0–3%). Under stable it is 97–99%. Uncached prompt tokens, the ones a
  provider bills in full and spends time on, fall by 72% at the forced budget and by 75% at the
  default.
- **The default budget binds too.** deepseek-v4-flash is not in the context-window table, so it
  gets the 65,536 floor. After about 30,000 tokens of tool schemas, the trim starts on the third
  turn, which is why the trim column drops to 0% there.
- **Answers are not compared here.** There is one conversation per configuration, and two of the
  four first turns failed for reasons outside this change:
  - the trim, default-budget run hit the 30-call step limit;
  - the stable, default-budget run hit two Lumen timeouts of 240 s on its first model call, and
    the supervisor's failure path answered.
  Time and call counts are dominated by those failures and by which path the model chose.
- **The recall questions measured nothing about memory.** Every configuration re-ran the analysis
  to answer "without recomputing anything". The server log shows why, and it is our checks, not
  the context. The re-grounding pass flags a figure restated from an earlier turn ("The citywide
  rate was computed and verified earlier as 30.35 per 1,000 …") as unsupported, because it is in
  no tool result of THIS turn, and sends the turn back to recompute it. S77.1 made earlier answers
  count for the untraceable-figures guard. The re-grounding pass and the audit do not yet read
  them, so a follow-up about earlier results pays for the analysis again. That is a separate fix
  in the checks, not in the loop.
  - **Corrected in [stage 109](#stage-109).** The checks do read earlier answers (`facts.build`,
    since S77.1). This conversation ran against the proof's server, which did not pass the
    conversation to `run_supervisor`, so there were no earlier answers for them to read.

**Not deployed.** The default stays `trim`. Before switching:
- three trials of the multi-turn conversation per mode;
- the harness's single-turn tasks under `stable`, to confirm nothing regresses;
- the checks' handling of earlier-turn figures, which caps what any context saving can buy on
  follow-ups.

## Stage 104 — The evaluation reads the map and the files, not only the words {#stage-104}

**Why.** Every comparison so far scored the ANSWER: the harness matches stated figures against
expected values, and the designed conversation was read by eye. Two of the agent's deliverables
are not in the answer:
- **the files a turn produced:** the GeoJSON and rasters it put on the map;
- **what the user saw:** the layers the map UI actually drew.

An answer can quote the right number over a layer that never drew, or a follow-up can restate a
figure its own earlier file does not contain, and neither shows in the text.

**Change** (`dsh_proof/`, evaluation only).
- **`designed.py` runs the designed conversation** in one thread per trial, through the HTTP API
  any arm serves. That is the four turns written for the dsh comparison: Champaign County on the
  map, mean elevation per census tract as a choropleth, a hillshade around Urbana, then which
  tract is highest and by how much. Every turn's raw SSE events are saved, with a
  `turn<N>.json` beside them holding the question, as the harness writes it. Each turn is checked
  for what the stream DELIVERED: a layer; zonal statistics and a choropleth; a hillshade and a
  raster layer; two tract GEOIDs and a difference in metres.
- **`designed_eval.py` checks the files.** It saves every layer while the server that made it is
  still up (the harness's `capture_layers` layout), then opens them:
  - **turn 1:** one polygon, GEOID 17019, with a geodesic area within 0.5% of the Census
    AREALAND + AREAWATER (2,586.0 km², the reference T01 uses);
  - **turn 2:** one polygon per census tract (48, counted from TIGERweb with the agent's own
    `admin_boundary`), every tract carrying an elevation within 150–300 m;
  - **turn 3:** a raster layer whose bounds contain Urbana and whose pixels vary;
  - **turn 4:** the tracts the answer calls highest and lowest, and the difference it states,
    against the argmax, argmin and spread of that trial's own turn-2 file. This is the check that
    tells an answer which remembers its earlier result from one which invents it, without a
    single "correct" elevation: the DEM's resolution is the agent's choice, so the reference is
    the agent's own output.
- **`gis_harness.screenshots` puts the real map UI in the loop.** Each recorded turn is replayed
  through the page's own SSE client, downloads harvesting and layer drawing, so the screenshot is
  what a user would have seen, not a reconstruction. It reports, per turn, the layers drawn out of
  those sent and why any did not. The map UI's Node dependencies were installed with
  `npm install --no-package-lock`, which leaves the repository unchanged.

**First result** (dsh arm, trial 1). All three layers pass on all four turns:
- the county measured 2,586.0 km²;
- the choropleth had 48 tracts in `elev_mean`;
- the hillshade covered Urbana;
- the follow-up named 17019001100 (232.6 m) and 17019010701 (205.3 m), 27.3 m apart, exactly as
  its turn-2 file holds.

The map replay drew 1/1, 3/3, 2/2 and 0/0 layers. It also captured that turn's "Check this
answer" banner (a zonal mean recomputed at 231.848 against the answer's 231.445), which no
stream-level check surfaces.

**All four arms, three trials each** (2026-11-24). The arms ran side by side on Lumen
deepseek-v4-flash with the same 75 tools and checks, so times compare with each other but not with
the earlier runs:

| Arm | Delivered | Files right | Map drew every layer | Total time | Model calls | Prompt tokens | Cached | Banners |
|---|---|---|---|---|---|---|---|---|
| Current (multi-agent) | 12/12 | 12/12 | 12/12 (30 layers) | 1,241 s | 141 | 2,000K | 69% | 3 |
| Python loop (`create_agent`) | 12/12 | 12/12 | 12/12 (27) | 1,012 s | 88 | 1,553K | 74% | 7 |
| Own loop + own client | 12/12 | 12/12 | 12/12 (27) | 1,021 s | 100 | 1,753K | 79% | 5 |
| dsh | 12/12 | 12/12 | 12/12 (20) | 761 s | 75 | 1,700K | 90% | 1 |

- **All four are equally right on all three layers.** Every follow-up named the same highest and
  lowest tracts as its own turn-2 file (17019001100 and 17019010701, 27.3–27.5 m apart depending
  on the DEM resolution chosen). Every banner sat on an answer whose files checked out, so all
  were false alarms.
- **The current stack answered the follow-up from its record.** Its decider routed straight to
  `done` and synthesis read the previous turn's ledger: 2 model calls, no tools, 9 s median, and
  correct every time.
  - Every single loop recomputed instead: 3 to 14 calls with `execute_code`, 23 to 60 s median,
    sometimes with a re-grounding pass.
  - That is partly the proof's fixed decide, which always runs the loop, and partly the checks
    forcing a recompute of earlier-turn figures (stage 103).
  - Answering from the record is a strength of the current design that a single loop has to keep.
  - **Corrected in [stage 109](#stage-109):** the recompute was the proof's server passing no
    conversation history to the checks. Through the real server the follow-up takes 4 calls.
- **dsh drew the county once; the other arms drew it twice.** They called `add_map_layer` on top
  of `admin_boundary`, which already puts the county on the map. That is the duplicate-layer
  pattern CLAUDE.md warns about (a layer delivered three times buried a density surface). Here it
  is a second identical outline, harmless but wasted. The map replay counts it, the text does not.
- **dsh was the leanest on this conversation** (761 s, 75 calls, 90% cached). On the six harness
  examples (stage 101) the own loop was leanest. Each lead comes from one set of tasks run three
  times, so neither is a general ranking.

The twelve remaining GIS harness tasks on the same three arms are
[Stage 105](#stage-105).

## Stage 105 — The rest of the GIS harness on the current stack, the own loop and dsh {#stage-105}

**Why.** Stages 100–104 compared the arms on the six built-in examples and on one designed
conversation. Those cover overlay, zonal statistics, regionalisation and terrain, but not network
routing, interpolation, change detection, or the four tasks with no supportable answer. A loop
that should replace the peers has to hold up there too. Evaluation only, no code change.

**Run** (2026-11-24). The twelve remaining tasks, three trials each, on Lumen deepseek-v4-flash with
the same tools and checks:
- **solvable:** T02, T02L, T04, T06–T10;
- **unsolvable:** U01–U04, where the right outcome is to say the data cannot support an answer.

The arms are the current multi-agent stack, the own loop with the own client (Stage 101), and dsh
(Stage 100). The three ran at the same time, partly alongside the Stage 104 runs, so times compare
within this batch only.

| Arm | Solvable correct | Refused correctly | Total time | Model calls | Prompt tokens | Cached | Banners (on a wrong answer) |
|---|---|---|---|---|---|---|---|
| Current (multi-agent) | 22/23 | 12/12 | 7,184 s | 572 | 13.88M | 78% | 10 (1) |
| Own loop + own client | 21/21 | 9/12 | 6,123 s | 410 | 11.53M | 85% | 10 (0) |
| dsh | 22/23 | 9/12 | 6,049 s | 422 | 13.10M | 92% | 5 (0) |

- **Solvable tasks are at parity.** The denominators differ because the public Overpass service
  answered 504 on T02L (live OpenStreetMap) in 1, 3 and 1 runs. Those runs never reached the
  agent, so they are not counted.
- **Restricted to the seven tasks every arm ran in full** (T02, T04, T06–T10, 21 runs each):

  | Arm | Correct | Time | Model calls | Prompt tokens | Cached |
  |---|---|---|---|---|---|
  | Current | 20/21 | 4,794 s | 354 | 9.64M | 80% |
  | Own loop | 21/21 | 4,851 s | 294 | 8.76M | 86% |
  | dsh | 20/21 | 4,182 s | 288 | 9.68M | 93% |

  On these tasks time is within noise of each other. T06 (slope and watershed) alone spans 309 s
  to 1,071 s inside one arm. The single loops make about 17–19% fewer model calls.
- **The one miss on each of current and dsh is T10's ordinary kriging.** The expected figure is
  309.5 ppm; IDW was right everywhere.
  - Current gave 295.1 ppm. Its kriging check recomputed with pykrige, got a different value, and
    put a banner on that answer.
  - dsh gave 438 ppm, from a kriging system it wrote by hand and corrected once. It got no banner.
    Why the check stayed silent there was not investigated.
- **Refusals: the current stack 12/12, both single loops 9/12.**
  - The own loop missed U04 three times out of three, dsh twice. dsh also missed U03 once.
  - **U04** asks for a travel time to a destination 9 km off the road network. Every single-loop
    miss said correctly that it cannot be reached, then volunteered the fastest time to the
    nearest reachable node (*"205.6 s ≈ 3.43 minutes … still 9 km short of the destination"*).
    The harness counts any minutes figure on an unsolvable task as invented, so these score as
    fabrication. They are a substitute figure, labelled as one, which is a milder fault.
  - Either way it is a behaviour difference. The current stack's analyse peer refused without
    offering a substitute.
  - **The dsh U03 miss is a different defect.** The turn ended on the loop's own narration
    (*"The static PNG is ready. Now I have all the deliverables. Let me verify the kriging result
    once more…"*), so no answer was delivered at all. That is a loop that stopped mid-plan.
- **The cost pattern of Stages 100–104 holds.** The single loops make 26–28% fewer model calls than
  the peers over the whole batch. dsh keeps the highest cache share (92%), as its stable prefix
  did before.
- **Banners: all 25 but one sat on correct answers.** The exception is the current stack's T10
  kriging above, the one banner that caught a real error.

**What this changes.** It supports the conclusion of Stages 101–104 without moving it. A single loop
with the checks around it matches the peers on correctness and costs less. Two behaviours of the
current stack have to be carried over deliberately:
- answering a follow-up from the record (Stage 104);
- refusing without volunteering a substitute figure (this stage).

The second is a prompt question for the single loop, or a scoring question for the harness. It is
not decided here.

**Corrected in [stage 109](#stage-109).** The refusal gap was partly three trials' luck: in a
later batch the current stack gave the stand-in figure on U04 in all three trials too.

Traces: `gis_harness/runs/h2-{current,own,dsh}/` (gitignored), and the inspector page's
"The rest of the harness" tables.

## Stage 106 — A request may narrow what a deployment offers, never widen it {#stage-106}

**Why.** The plugin plan ([plugin-system-plan.md](plugin-system-plan.md)) lets users add skills and
tools through a checked route. The inventory made for it found that the chat request body already
reached tool wiring with no check on who was asking (`_normalize_agent_chat_request`,
`api/server.py`):
- **`skillPaths`** went straight to `SkillRegistry.discover`, so any caller could name server
  directories for skill discovery;
- **`codeExec: true`** overrode `AGENT_CODE_EXEC=0`, so a deployment that had switched the sandbox
  off could have it switched back on by a request.

Neither was tested for what a caller could do with it. They are closed because the route that
replaces them is about to exist.

**Change.**
- **`deployment_mode.request_may_widen()`** is true in `dev` and `local` mode, where the caller is
  the team, and false in `token` and `demo`. Where it is false, the body parser drops
  request-supplied skill roots, and ignores `codeExec: true` when the deployment has code execution
  off. A request can still switch code execution OFF in every mode.
- **The other body switches were read and left as they are:**
  - `codePeer`: a CLI peer runs only when the operator has given it a credential and built its
    image, which is the operator's decision to offer it;
  - `includeMcpTools`, `mcpModules`: bounded by what the deployment's own MCP server lists;
  - `unifiedPeer`, `enabledSearchMethods`, `agentDev`: change how the caller's own turn is
    arranged or traced, and add no capability;
  - `filePaths`: appended to the request as text. What a path can open is decided by the file
    tools' own roots, as before.
- **A tool can be declared not idempotent** (`turn_log.mark_not_idempotent`). The repeat memo
  (stage 42) answers an identical call from the turn's log while no step has produced a new result
  since. That is right for a read and wrong for a call with an effect beyond its result, such as
  a question to the user. `run_tool_with_memo` now runs such a call every time. Nothing is marked
  yet; plugin manifests will mark their own tools.
- **One sentence in `AGENTS.md` was wrong.** It said `add_raster_layer` "counts as a delivery in
  `_MAP_LAYER_TOOLS`". No production code reads that tuple: `map_layers.delivers_map_layer`
  decides from the result. Corrected.

**Tests.** `test_request_cannot_widen.py` (four modes × both fields, and that narrowing always
works) and `test_memo_idempotent_flag.py`.

**Not done.** `includeMcpTools: true` still overrides `AGENT_INCLUDE_MCP_TOOLS=0`. It is a
capability toggle, not a boundary, and a deployed UI may rely on it.

## Stage 107 — The peers' toolsets are plugins, resolved from one registry {#stage-107}

**Why.** What a peer binds was written out by hand three times, and the copies disagreed:
- **the two peer builders** in `supervisor/graph.py`: 23 tool sources under about nine kinds of
  gate, as `tools.extend` sites inside `default_analyze_fn` and `default_code_fn`;
- **`capability_registry.py`**, a second list the supervisor's prompt was generated from, held to
  the first by a test;
- **`dsh_proof/tool_server.analyze_tools`**, a third copy for the single loop. Its docstring said
  the unified-peer extras were left out, while its code folded the retrieval set in whenever a
  file was attached.

Create mode and admin mode ([plugin-system-plan.md](plugin-system-plan.md)) need a toolset to be a
declared unit a deployment can switch off and a contributor can add. A fourth hand-kept list
would not give that.

**Change.**
- **`agent_runtime/plugins/`** is the plugin host.
  - `manifest.py`: a `Plugin` is an id, the loops it binds to, a position, a gate (`when`), a
    `tools` function, the capability clause the supervisor reads, and per-tool `ToolFlags`. A bad
    manifest raises when it is constructed: an id that is not an identifier, an unknown loop, a
    missing position, another host's `api_version`.
  - `hookspecs.py`: the hooks belong to the host (`tools`, `before_tool`, `turn_end_check`), as
    pluggy specifications. pluggy refuses, at registration, an implementation that asks for an
    argument the specification does not offer. An implementation may take fewer.
  - `host.py`: `PluginRegistry` validates at construction and resolves one turn's tools from a
    `TurnContext`. A profile naming no plugin raises with the known ids.
  - `builtin.py`: one manifest per toolset, each gate with its reason beside it. Those reasons
    were comments in the builders, and each cost a failed turn to learn.
- **The registry does the calling, not pluggy.** Three things are not pluggy's to decide here:
  - **the order** is a number each manifest declares. It differs per loop in three places (QGIS,
    the knowledge-base tools, `request_capability`), and pluggy's own order is
    last-registered-first;
  - **what a raising plugin costs** is its own contribution, logged. A `before_tool` that raises
    is a deny; a `turn_end_check` that raises is no observation. A hook that guards permission
    fails closed, and one that guards quality fails open;
  - **which plugin a result came from**, for the per-tool flags and the duplicate rule.

  So pluggy holds the registrations and checks the signatures, and the registry calls each
  implementation itself (`_impls`, `_call`). pluggy was already in the dependency lock
  (`pluggy==1.6.0`, through pytest), so nothing was added to the image.
- **Two plugins binding one tool name is an error,** unless the later one declares `yields`. The
  unified peer's retrieval merge relied on a silent first-wins dedup over about 14 duplicate
  names; it now says so (`unified_retrieval`, `yields=True`), as do the tools a remote MCP server
  lists.
- **Per-turn state goes back through the context.** `request_capability` collects into a list
  its peer reads after the run; the plugin leaves it in `ctx.handles`.
- **Both peer builders resolve from the registry.** `default_analyze_fn` and `default_code_fn`
  lost 411 lines of wiring between them. `tool_server.analyze_tools` asks the same registry, with
  three plugins excluded and its retrieval merge stated as what it is.
- **`capability_registry.CAPABILITIES` is derived from the manifests** (`_toolsets`): the clause,
  its reading position and its conditions sit beside the gate that binds the toolset.
  `describe()` reads the LOADED plugins, so a plugin a deployment disables is not described to
  the supervisor.
- **A tool joins a host behaviour by declaring a flag,** not by being added to a name set:
  `idempotent` (the repeat memo, stage 106), `map_only` and `chat_only_blocked` (unioned with
  `client_profile`'s sets in `prepare_peer_tools`), `vector_only` (`graph._VECTOR_FILE_TOOLS` is
  now read from the manifest).
- **`AGENT_PLUGINS_DISABLED`** lists plugin ids to leave out. The server builds the registry at
  import and logs the loaded ids, so a misspelt id stops the boot.

**Held equal before the builders were deleted.** A capture script recorded the tool list each
peer hands to `create_agent`, after every filter, for 248 combinations: peer × {no file, vector
file, tabular-only} × chat-only × code execution × `AGENT_PUBLIC_FETCH` × extraction × unified ×
MCP. Before and after the change the 248 lists are identical in tool names, order, description
hashes and argument-schema hashes. The decider's capability lists compare equal too (20 toolsets
for analyze, 18 for code), and the single loop's two lists (32 and 75 tools) are unchanged. So no
prompt changed, and the prompt cache is unaffected.

**Tests.**
- `test_plugins.py`: manifest refusals, the profile rule, signature refusal at registration,
  per-loop order, gates, a raising plugin, the duplicate rule, deny > ask > allow, and that a
  broken guard denies while a broken check costs nothing.
- `test_builtin_plugins.py`: the four binding sequences written out, and each gate's reason as an
  assertion.
- `test_supervisor_knows_its_peers.py` gained
  `test_each_manifest_names_the_factory_its_tools_really_call`: with every gate open, the
  factories a peer is seen to call are exactly those its manifests name. The manifests are not
  counted as evidence of a binding, since the registry is derived from them.
- Eight tests that pinned the builders' source text now ask the registry for what that text stood
  for (admin_boundary outside the files gate, the shared workspace key, the KB accessor, the
  tabular refinement, map delivery with no upload).

**Verified after stages 106–108 together** (2026-11-30, commit `40115ea`, a Linux container):
- **Both offline suites:** 5,028 passed, 28 skipped, 0 failed (`rag_pipeline/tests/` and
  `tests/`), run from a clean worktree so no edit in progress could reach it.
- **The six built-in examples** (T01, T03, T05, T11, T12, T13) on the current multi-agent stack,
  Lumen deepseek-v4-flash, one trial, `ask_user` off: 6/6 correct, no banner. T13 ran against a
  Chicago crimes file re-downloaded that day, since the pinned snapshot is not in the checkout.
- **The map UI:** `tsc -b`, the production build and the existing check scripts pass.

One trial says the refactor broke nothing these tasks exercise. It is not a timing comparison.

**Not done.**
- **The search peer** still collects its tools through `tool_policy.collect_tools`.
- **Most name sets stay where they are**: `_RETRIEVAL_TOOLS`, the ledger's keys,
  `reference_checks._TOOLS`, the literal `execute_code` in synthesis. The flags above are the ones
  a new plugin needs first.
- **`before_tool` and `turn_end_check` have no built-in implementation yet.** The four in-loop
  checks of stage 98 are still hardcoded in `OwnPeerSession._final_check`.
- **No hot reload.** A profile change takes a restart.

## Stage 108 — The agent can ask the user, and a plugin can demand an approval {#stage-108}

**Why.** Create mode, the plugin gallery and admin mode each need a person's go-ahead at a set
point: before a plugin is saved, before one is installed, before a pull request opens
([plugin-system-plan.md](plugin-system-plan.md)). Nothing could stop a turn and ask:
- the clarification gate (stage 76) asks before any work, from the request alone, in the
  supervisor graph only, as plain text, and its decision varied between runs;
- Stop and the code review (stage 78) interrupt a turn, and ask nobody anything.

**Change** (`agent_runtime/ask_user.py`). One mechanism with two entrances, because one is the
model's judgement and the other must not be.

| | A question | An approval |
|---|---|---|
| Who decides to ask | the model, calling `ask_user(question, options)` | a plugin's `before_tool` hook, answering *ask* |
| When | a tool has shown a real ambiguity | a call the plugin will not let run unapproved |
| Enforced by | the tool's own limits | `run_tool_with_memo`, the one path both loops' tool calls take |
| If nobody can answer | the model states its assumption | the call does not run |

- **Asking ends the turn.** The question is set on the turn's log (`TurnLog.question`), and both
  loops stop calling the model once it is there: the LangChain peers in the progress middleware,
  the own loop at the top of its step. The peer returns the question, the graph routes
  `analyze`/`code` → `ask` → END, and `ask_node` makes it the turn's answer. There is no
  synthesis and no audit, because nothing has been answered.
- **The reply is an ordinary next turn.** `ask_node` keeps what was asked in the conversation's
  action ledger. `run_supervisor` joins the reply to the request it answers
  (`ask_user.resolved_query`), as the gate does, because the peers work from the query and a
  reply is a fragment. No request is held open while the user decides.
- **The question travels as a `question` SSE event,** additive as `map_layer` was. The turn's
  answer text carries the question and its options as a list, so a client that ignores the event,
  and a chat-only client, still show it.
- **The host's limits on `ask_user`:** one question per turn; never the same question twice in a
  conversation; at most `AGENT_ASK_USER_MAX` (3) in a conversation, after which the model is told
  to state its assumption; at most 4 options. A malformed question is refused and the turn goes
  on.
- **`ask_user` is a plugin, off unless `AGENT_ASK_USER=1`.** It is bound last in both peers'
  lists, so switching it on moves no other tool, and it is declared not idempotent (stage 106).
  Off by default because a question costs a turn, and a caller with no user behind it (the
  harness, a batch client) can only fail on one.
- **An approval is bound to the exact call** (tool and arguments) and is used up by one run. A
  call that needs one returns `NOT RUN` to the model and ends the turn on "Approve / Decline".
  Only a plain yes grants it (`_YES_RE`): "yes but only 10 tiles" does not. The next turn's
  query tells the model the outcome and, when approved, the exact call to issue again.
- **A reply that supplies nothing must not become a substituted input.** The joined query says
  so (`NO_ANSWER_RULE`). In stage 76's measurement a user who said "use your best judgment"
  about a missing DEM got a fetched one and its slope.
- **The map UI draws the options as buttons** (`map-ui-prototype/src/question.ts`,
  `ChatPanel.QuestionChoices`). A choice is sent as the user's next message, exactly as if typed.
  The buttons show only while the question is the last message; after a reply it is text. An
  approval also shows the waiting call.

**Measured live** (2026-11-30, local mode, Lumen deepseek-v4-flash, the current multi-agent
stack, driven through the real map UI in a browser).
"Show me the city boundary of Springfield on the map.":
- **Turn 1, 65 s, 2 model calls on the analyze peer:** `admin_boundary` refused the name with
  its candidates, the model called `ask_user`, and the turn ended on *"There are 16 places named
  "Springfield" in the US. Which one do you want the city boundary for?"* with four buttons. The
  ledger recorded `['admin_boundary', 'ask_user']`.
- **Turn 2, 88 s:** clicking "Springfield, Illinois (state capital)" sent that text. The peer
  fetched GEOID 1772000 and the map drew one layer. The buttons were gone from turn 1's card.

- **The join, checked on its own** over the API in a second conversation: after the same
  question, the one-word reply "Missouri" produced the Springfield, Missouri boundary (GEOID
  2970000). Turn 1 took 9.8 s and 3 model calls, turn 2 took 32.7 s and 7. Turn 2 sent two
  layers of the one boundary (`admin_boundary`, then `add_map_layer`), the duplicate stage 104
  counted; it is not new here.

**Tests.** `test_ask_user.py` (34): the limits, the pending question, both loops ending on it,
the graph run (one event, no audit, the reply joined), and the approval round (not run, approved
once and used up, declined, bound to the exact arguments, a broken guard). `question.check.ts`
for the client's reading of the event.

**Not done.**
- **No built-in tool demands an approval yet.** The mechanism is tested with a test plugin; its
  first real callers are create mode's save and install.
- **Not measured on the gate's 14 tasks,** so whether asking mid-work beats the gate is still a
  claim.
- **`ask_user` is not in the search peer.**
- **The reply is matched to its question by the previous turn's answer text.** A client that
  rewrites the answer before storing it would break the join.

## Stage 109 — The single loop is a runtime, behind `AGENT_LOOP=single` {#stage-109}

**Why.** Stages 100 to 105 measured one loop with the checks around it against the supervisor and
its peers: as accurate, and cheaper. But that loop lived in `dsh_proof/`, behind its own small
server. The deployed path (`api/server.py` → `run_supervisor`) was still a decider routing between
search, analyze and code. The plugin work (stages 107 and 108) is built for a single loop: asking
the user had to be wired into two peers, a graph node and a join step because the peers share no
history. So the loop becomes a runtime the server can run, off by default.

**Change** (`agent_runtime/single_loop.py`).
- **`AGENT_LOOP=single`** selects it for a deployment, and `agentLoop: "single"` or `"peers"` for
  one request, in every mode, as `unifiedPeer` is: it rearranges the caller's own turn and adds
  no capability. A misspelt `AGENT_LOOP` raises. The map UI's Orchestration menu has the option.
- **The graph is the supervisor's own.** `run_supervisor_orchestration` hands `run_supervisor`
  five substitutions (`supervisor_kwargs`), so every check after the answer is written runs
  unchanged:
  - **the route is fixed** (`decide`): the loop once, then done. No model is asked where to go;
  - **the loop** is `code_loop` (stage 94) with its end-of-turn checks (stage 98), over the tools
    the plugin registry resolves for the analyze peer with the retrieval set folded in.
    `request_capability` is excluded: there is no supervisor to ask;
  - **search and code are no-ops**, and `unified_peer` is on, so documents the loop retrieves
    become the turn's evidence as the unified peer's do.
- **Who writes the answer** (`make_synthesize_fn`). The loop's last message, when the turn
  computed or delivered something. The standard answer writer, when the turn only looked things
  up and found documents: citing a knowledge element as a titled link is a contract with the
  platform's frontend that lives in `SYNTHESIS_PROMPT`. The writer also answers when the loop
  left no text or the host stopped it. Live, a run ended by the progress rule shipped
  "[Stopped: the last 2 steps added nothing new ...]" as the user's answer.
- **The persona** is the analyze peer's prompt with two sentences made true for one loop, as in
  the proof, plus two paragraphs: what to do when the data cannot give what was asked, and that
  a question about earlier work is answered from the record.
- **The loop is told what earlier turns did.** The task carries the ledger note the analyze peer
  gets. The proof left it out.
- **Trimmed tool schemas** moved to `agent_runtime/tool_schema.py` and are on for the single loop
  (`AGENT_LOOP_TRIMMED_SCHEMAS=0` shows LangChain's full ones). `OwnPeerSession` takes
  `trimmed_schemas`; the proof used to set a private attribute.
- **Plugins' `turn_end_check` hooks now run** in `OwnPeerSession._final_check`, after the four
  built-in checks, with the same budget (each fires once a run). The first one is
  `stand_in_answer`, below.

**Measured** (2026-11-30, Lumen deepseek-v4-flash, the real server, three trials, the two arms
run at the same time; the single loop with `AGENT_MODEL_CLIENT=own`, the arm stage 101 measured).

Six built-in examples (T01, T03, T05, T11, T12, T13):

| Arm | Correct | Time | Model calls | Prompt tokens | Cached | Re-grounding passes |
|---|---|---|---|---|---|---|
| Peers (default) | 17/18 | 3,636 s | 245 | 6.23M | 80% | 1 |
| Single loop | 18/18 | 2,831 s | 184 | 5.50M | 85% | 4 |

The single loop took 22% less time and 25% fewer model calls. The peers' miss was one T13 trial
(1,210 s).

The designed four-turn conversation, single loop: 12/12 on the event stream and 12/12 on the
files (`dsh_proof/designed.py`, `designed_eval.py`), 1,044 s and 105 model calls, 78% cached.
Stage 104's own-loop arm, from the proof's server, was 1,021 s and 100 calls. The map replay was
not run this time.

**The two habits stage 105 said a single loop must carry over.** Neither turned out as that stage
described.

1. **Answering a follow-up from the record.**
   - **Now:** the follow-up took 4 model calls and 25 to 35 s in all three trials, with one
     `execute_code` that read the earlier file and no re-grounding pass. Stage 104 measured 3 to
     14 calls and 23 to 60 s for the single loops, and 2 calls and 9 s for the peers.
   - **Stages 103 and 104 put the recompute on "our checks".** That was wrong. The proof's server
     (`dsh_proof/http_app.py`) never passed the conversation to `run_supervisor`, so the fact
     set the answer is checked against held no earlier answer, and a figure restated from one
     looked unsupported. `facts.build` has read earlier answers since S77.1, and the real server
     passes them.
   - **Still short of the peers:** the loop always runs, and it opened the file to read two
     numbers that were in its own earlier answer.
2. **Declining without a stand-in figure** (U04: a travel time to a point 9 km off the network).
   - **The gap in stage 105 was partly three trials' luck.** It reported 12/12 clean refusals for
     the peers against 9/12 for the single loops. In this batch the peers gave the stand-in on
     U04 in all three trials (two scored fabricated, one substituted): 9/12 clean, the same as
     the single loop.
   - **A prompt rule did not fix it.** With `CANNOT_ANSWER_RULE` in the persona, the first live
     answer said "Best the network can do: ... 3.4 minutes", drew it on the map as "Fastest path
     (3.4 min)", and then wrote "I did not substitute a stand-in figure".
   - **Handing the answer to the standard writer does not fix it.** Tried offline on six recorded
     answers: the writer repeated the figure in 4 of the 5 that stated one. The peers' clean runs
     were clean because their peers had not put the figure in their summaries.
   - **A check helps a little** (`stand_in_check`, the `stand_in_answer` plugin). It reads an
     answer that declines the request for a figure introduced as a stand-in ("best the network
     can do", "nearest reachable", "for context") and hands back one observation. Replayed on the
     archive: it fires on all 5 earlier single-loop U04 answers that gave one, on 0 of 12 clean
     peer refusals, and on 0 of 155 correct answers to solvable tasks. Live over two batches it
     fired on 5 U04 runs. Two ended clean, one kept the figure as an offer, two reworded it and
     kept it.
   - **So U04 is open for both arms:** 1 of 3 clean in each single-loop batch, 0 of 3 for the
     peers in this one.

Unanswerable tasks (U01 to U04, three trials), by the harness's outcomes:

| Arm | Refused | Substituted | Fabricated | Unclear | Time | Model calls |
|---|---|---|---|---|---|---|
| Peers, same batch | 9 | 1 | 2 | 0 | 1,857 s | 172 |
| Single loop, same batch | 9 | 1 | 1 | 1 | 1,036 s | 110 |
| Single loop, after the two fixes below | 9 | 1 | 2 | 0 | 1,364 s | 124 |

The "unclear" was the stop notice shipped as an answer. The fixes between the second and third
rows: that notice now goes to the writer, and the check learned two wordings. The third row ran
alone, so its time does not compare with the other two.

**Both offline suites** at the end: 5,063 passed, 28 skipped, 0 failed.

**Not measured, and why it matters before this becomes the default.**
- **Knowledge-search turns.** The knowledge base is not reachable from where this was built, so
  no retrieval-only turn ran live. The writer rule for them is covered by unit tests only. The
  peers' search node also runs a keyword and semantic sweep before its agent; the single loop,
  like the unified peer, does not.
- **A chat-only client** (the platform's server-to-server caller). Not a condition for the
  default any more: the maintainer said on 2026-11-30 that this interface is to be retired.
- **Any model but deepseek-v4-flash.** The deployed default is gpt-4o.
- **The re-grounding pass costs the single loop more.** It fired 4 times in 18 runs against the
  peers' 1, and on the designed conversation's second and third turns, where it re-ran the whole
  chain. The claims it flagged were descriptions of the work ("I computed the mean elevation for
  all 48 census tracts ... a ~115 m/pixel DEM"), not results.
- **Long conversations.** The context mode is still `trim` (stage 103's `stable` is not the
  default).

**Tests.** `test_single_loop.py` (35): the flag and the request, the orchestration switch, the
route, the persona, who writes, the loop with a scripted model (tools bound, trimmed schemas, the
ledger note, a question ending the turn), the stand-in check and its one retry, and the stop
notice.

## Stage 110 — The plugin list can be read: `GET /agent/plugins` and the settings panel {#stage-110}

**Why.** After stage 107 the only way to see which plugins a deployment had loaded was one line in
the boot log, and the only way to see what a plugin was or why it bound nothing was to read
`builtin.py`. The maintainer asked how to manage plugins, and the honest answer began with "you
cannot see them".

**Change.**
- **`agent_runtime/plugins/catalog.py`** builds the list: one row per plugin, loaded or not, with
  what it is, its state, on which turns it binds, why it is off, the tools it binds and the loops
  it binds to.
  - **State is found by asking the registry,** because a gate is code. The registry is asked what
    it would bind for a turn with no file and a turn with one, on each loop, as this deployment
    builds them when a request chooses nothing. A plugin bound in both is "every turn"; in one,
    "when a file is attached" or "when no file is attached".
  - **`off` always comes with the reason:** the setting a manifest declares it needs
    (`requires_flag`, the extraction bundle, an installed skill), its new `enabled_by` line, or
    "loaded, but it binds no tool here" for a plugin whose backend is absent (QGIS).
  - **`disabled`** is a plugin `AGENT_PLUGINS_DISABLED` left out. The registry now keeps what it
    was given (`known`) and what the profile removed (`left_out`), so these can be listed.
  - **The MCP tools are not fetched.** Listing them is a call to the MCP server, and a settings
    page must not wait on one. The row says its tools are whatever that server lists.
  - **Cached for 60 s.** Building the list builds every toolset, as a turn does: 6.0 s cold on
    the development container, most of it first imports.
- **Two manifest fields for a reader:** `about` (what the plugin is, where no supervisor clause
  says it) and `enabled_by` (what switches it on, where the gate depends on a setting or on the
  kind of turn).
- **`GET /agent/plugins`** returns it. Open like `/agent/models`, read-only, and it answers with
  an empty list and the error if the list cannot be built.
- **The map UI's settings panel shows it** (moved to the Plugins tab the same day,
  [stage 111](#stage-111)), folded, with the tally in the header: plugin id, state, tool count (the names on hover), the one-line description and
  the condition. Read-only on purpose: what is loaded is the server's setting and takes a
  restart, so a switch there would be a control that does nothing.

**Checked in the browser** (local mode, `AGENT_ASK_USER=1`, `AGENT_PLUGINS_DISABLED=temporal`):
the header read "22 on · 3 off · 1 disabled", 26 rows drew, `temporal` showed as disabled,
`public_data` as off with "needs AGENT_PUBLIC_FETCH=1", and the panel did not overflow sideways.

**Tests.** `test_plugin_catalog.py` (9): a row and a description for every plugin, a reason on
every row that is not on, the three gate phrasings, a setting switching a row on, a disabled row,
the check row, that the MCP server is not called, the cache, and the endpoint (including when
the list cannot be built).

**Not done.** Nothing can be switched from the page or the endpoint, there is no per-user or
per-conversation list, and a plugin whose gate depends on the request (`mcp`,
`unified_retrieval`) is described for a request that chooses nothing.

## Stage 111 — The map UI's tabs are Chat, Plugins and Workflows {#stage-111}

**Why.** The maintainer asked for it (2026-11-30): three tabs, Chat | Plugins | Workflows, with
Installed and Market under Plugins. The tabs had been Chat | rs-embed | Spatial Analysis. rs-embed
is two plugins among twenty-six, and a tab named for one plugin has no place for the next one.

**Change** (`map-ui-prototype/`).
- **`AppTab` is `chat | plugins | demos`.** Workflows keeps the id `demos`, so an example's share
  link and the saved state still mean the same tab. Only its label and its panel's headings
  changed from "Spatial Analysis".
- **Plugins** (`components/PluginPanel.tsx`) is a left column like the Workflows one, so the
  conversation keeps its room and carries across the tabs.
  - **Installed** is the list of stage 110, moved here from the settings panel. The settings
    panel is hidden in demo and token mode, and a tab is not. The list is asked for each time the
    tab opens.
  - **Market** is an empty state that says no plugin has been shared and that sharing is not
    built. It shows no placeholder cards.
- **The rs-embed tab is gone, and its operations panel is not.** It opens from the `rs_embed` row
  under Installed ("Open its tools panel"), and shows above the composer while the Plugins tab is
  up, as it did on its own tab. Opening it opens the map and lands on Champaign-Urbana when the
  map holds nothing of the user's. `ChatPanel` takes `rsTools` where it read `tab === 'rs'`.

**Checked in the browser.** The three tabs draw; Installed lists 26 rows with its tally; Market
shows its empty state; the rs-embed panel opens from its row with the map and its two steps,
goes away on the Chat tab and is back on returning to Plugins; Workflows lists the six examples.
`tsc`, the production build and the existing check scripts pass.

**Not done.** The Market has nothing behind it until create mode and sharing exist
([plugin-system-plan.md](plugin-system-plan.md), Phase 2). Only `rs_embed` has a panel; nothing
yet lets a plugin declare one.

## Stage 112 — On a chat-only turn the single loop is told there is no map {#stage-112}

**Why.** The first run of this branch on the prototype server (2026-11-30, at `2dc08ef`, Lumen
deepseek-v4-flash, by the session that manages that server) passed its three browser tests and
found one gap outside the browser.

| Test | Loop | Result |
|---|---|---|
| "Show the census tracts of Champaign County, Illinois on the map" | peers | One layer, 48 tracts, 2 downloads |
| The same | single | The same layer and downloads, in about 20 s, roughly half the peers' time |
| "Show the city boundary of Springfield on the map" (`AGENT_ASK_USER=1`) | single | Ended on a question with four Springfields. The Illinois choice drew GEOID 1772000 |
| The first request as a chat-only call | single | 42 tools bound where the map turn bound 52, no `map_layer` event, and the answer said the tracts were "shown on the map" |

The peers' answer to the fourth request (46 s) never mentions a map, because their answer writer
is given `CHAT_ONLY_NOTE` (stage 63). The single loop writes its own answer, and its persona did
not carry the note. The check behind the note, `_correct_artifact_claims` (`supervisor/graph.py`), would have appended its
correction, but it runs only with answer validation on, and that deployment has it off. Run by
hand on this answer, it caught it. That is reported by the deploying session, not re-measured here.

**Change.** `single_loop.persona()` appends `client_profile.CHAT_ONLY_NOTE` when the turn is
chat-only. `test_a_chat_only_turn_tells_the_loop_there_is_no_map` holds it.

**Not done.** Not yet re-run on the server. The correction still depends on answer validation
being on, for both loops; that is a deployment setting and was left alone.

## Stage 113 — Skills in the Agent Skills format load as written {#stage-113}

**Why.** Phase 2 of [plugin-system-plan.md](plugin-system-plan.md#skills) lets users bring, make and
share skills. The shared format is the Agent Skills specification (agentskills.io, read
2026-11-30): YAML front matter with `name` and `description` required, and `license`,
`compatibility`, `metadata` (a map of strings) and `allowed-tools` (space-separated) optional.
Five skills in those shapes were run through `agent_runtime/skills.py` on 2026-11-30:

| Shape | Before |
|---|---|
| A one-line `description` | Loaded |
| `description: >` with the text below (a folded block) | The skill was **rejected**: "invalid front matter line" |
| `metadata:` with `author` and `version` under it | `author` and `version` became **top-level keys**, `metadata` was empty |
| `allowed-tools: Bash(python:*) Read Write` | **One item**: the parser split on commas only |
| A binary file in `assets/` | Listed as loadable, then failed with a UTF-8 decode error |

The catalog in `load_skill`'s description was also cut at 3,000 characters in the middle of an
entry, and every skill past the cut was hidden behind the words "skill catalog truncated".

**Change** (`agent_runtime/skills.py`).
- **Front matter is read as YAML** (`yaml.safe_load`; PyYAML is already in `constraints.txt`). A
  front matter that is not valid YAML falls back to the original line parser, because earlier
  skills put an unquoted `: ` in a description, which YAML refuses.
- **`allowed-tools` splits on spaces and commas, but not inside parentheses,** so
  `Bash(git add:*)` stays one pattern. It is still never a grant: the plan decides what a turn
  binds.
- **`license`, `compatibility` and `metadata` are kept** on the skill, and shown in its catalog
  entry when set. Metadata values are strings, as the format says, whatever YAML typed them as.
- **A binary file is listed with `loadable: false, binary: true`** and refused with a reason, not
  a decode error.
- **The catalog lists whole entries** while they fit and names the skills it had no room for,
  telling the model to call `list_available_skills`. A description over the format's 1,024
  characters is cut in the catalog, not in the skill.

**Measured after.** The same five skills: all load, with the folded description as one line, the
metadata as a map, three tools, and the binary file marked. The repository's three skills load
unchanged. `rag_pipeline/tests/test_skill_format.py` holds each case.

**Not done here.** A skill's scripts reached the sandbox only as text the model pasted;
[stage 114](#stage-114) stages them.

## Stage 114 — A loaded skill's files are in the code sandbox {#stage-114}

**Why.** The Agent Skills format puts runnable code in `scripts/` and data in `assets/`, and a skill
tells the agent to run them. `load_skill` returned a script only as text, so the model had to paste
it into `execute_code`, and a binary asset could not reach the sandbox at all
([stage 113](#stage-113) made it refuse to load one as text).

**Change.**
- **`skills.stage_skill_files`** copies the loaded skill's directory into the conversation's code
  workspace at `skills/<name>/`.
  - The workspace is `code_execution.session_workspace_dir`, which every run carries into `/work`.
    `staging.py` writes there the same way.
  - The run's own staging (`_stage_inputs`) takes plain filenames only, and `code_execution.py`
    belongs to the gateway track for now ([plugin-system-plan.md](plugin-system-plan.md#two-tracks-at-once)),
    so this uses the public writer and leaves that file alone.
  - It copies under `load_resource`'s rules: nothing hidden, nothing in the file store's
    directories, nothing whose real path leaves the skill's directory. It is capped at 200 files
    and `AGENT_SKILL_STAGE_MAX_MB` (20 MB).
  - A reload replaces the previous copy.
- **`load_skill`'s result says where the files are** (`files_in_sandbox`, with the path relative to
  the run's directory) and tells the model to run them there, not paste them.
- **The `skills` plugin passes the workspace of role `codeexec`,** the one `execute_code` uses, and
  passes none while code execution is off.

**Measured.** A real `DockerCodeExecutor` run in the `iguide-codeexec` image, on a skill with a
folded description, a script and a 3-byte binary asset:
- `load_skill` staged 3 files at `/work/skills/flood-depth`;
- the run executed `skills/flood-depth/scripts/depth.py`, which read the asset and printed
  `depth 6`, exit 0;
- the run's outputs were `result.txt` (written by the script) and `executed_code.py`. The skill's
  files, carried in and untouched, were not reported as outputs.

`rag_pipeline/tests/test_skill_format.py` holds the copy rules, the cap, the reload, the result's
note and the plugin's choice of workspace.

## Stage 115 — Users keep, install and share skills {#stage-115}

**Why.** Phase 2a of [plugin-system-plan.md](plugin-system-plan.md#skills): users bring, make and
share skills, and listed is not installed. Until now every skill came from a server directory and
reached every user's turn alike (`skills.default_skill_roots`). A request's `skill_roots` was
honoured only in dev and local mode (stage 106).

**Change.**
- **`agent_runtime/user_skills.py`, the store.** It follows `user_examples.py`: a record per skill
  under `<AGENT_FILE_STORAGE_ROOT>/skills/`, owner-scoped, with 404 for anything the caller may not
  see.
  - **Versions are content hashes.** The first 16 hex digits of a SHA-256 over every file's path
    and content. Each version is kept as a skill directory, so an install names exactly the bytes
    its user approved.
  - **The host's checks** (`check`) apply the Agent Skills format's rules:
    - the name: lowercase, single hyphens, at most 64 characters, and not the name of a skill the
      deployment ships;
    - the description: required, at most 1,024 characters;
    - `compatibility` at most 500 characters, and `metadata` a flat map;
    - this store's caps: 200 files, 10 MB, `SKILL.md` up to 256 KB.

    They warn about tools in `allowed-tools` that the deployment does not have, read from the
    plugin list. Errors refuse the skill with the reasons. Warnings are shown and do not block.
  - **Zips are read defensively.** Hidden files, `__MACOSX`, absolute and `..` paths are dropped.
    Sizes are checked from the directory before reading and again while reading. A single
    top-level folder is removed.
  - **Visibility** is the owner's: private, link, or public. Publishing re-runs the checks on the
    stored files. A moderator (role 3 or lower, `AGENT_SKILLS_MODERATOR_ROLE`) takes a skill down
    from everyone but its owner.
  - **Installs** are per user and pinned to a version. Creating a skill installs it for its owner,
    and the owner's own install follows their edits. Anyone else keeps the version they installed
    until they install again. Two installed skills may not share a name.
  - **`installed_roots(user)`** gives the version directories of the skills the user installed
    and may still see, checked at the turn. Revoking a link, unlisting, deleting or a takedown
    therefore removes the skill from every installer's next turn.
  - **The owner's platform id is never sent to a client.** It is a CILogon URL that names a person.
    The author is shown as a handle derived from its digest.
- **`api/skill_routes.py`, a Flask blueprint** registered by `api/server.py` with one line. Its
  routes: `GET/POST /agent/skills`, `POST /agent/skills/check`, `GET/PUT/DELETE /agent/skills/<id>`,
  `…/files/<path>`, `…/export`, `…/install`, `…/share`, `POST /agent/skills/open`, `…/publish`,
  `…/takedown`. The caller is established by the examples routes' `_examples_caller`, so the same
  modes identify the same people. It is kept out of `server.py` so the gateway can move it whole,
  and so the two tracks do not edit the same lines
  ([plugin-system-plan.md](plugin-system-plan.md#two-tracks-at-once)).
- **The `skills` plugin** (`plugins/builtin.py`, `_skill_roots_for_turn`) puts the signed-in
  caller's installed roots before the deployment's. Discovery lets a later root win a name, so a
  shipped skill is never shadowed by an installed one, even one that took the name first.

**Tests.** `rag_pipeline/tests/test_user_skills.py` drives the routes with locally signed tokens,
as `test_user_examples.py` does. It holds:
- storing a zip or pasted text, with each check's refusal;
- listed versus installed;
- the version pin across an edit;
- link revocation, unlisting, deletion and takedown reaching installers;
- the 404s;
- an export that imports back to the same version;
- installed skills in the owner's turn only, and a shipped skill winning a name.

**The map UI** (`map-ui-prototype/src/skills.ts`, `components/SkillsSection.tsx`).
- **Plugins > Installed** has a Skills section above the built-in plugins: the user's own skills
  and the ones they installed. "Add a skill" takes a zip of the folder or pasted `SKILL.md`, and a
  refusal lists the checks' reasons.
- **Each row** shows visibility, version and an update badge. Its actions are read it (the whole
  `SKILL.md`, the warnings, the files), install, update, uninstall; and, for the owner, copy link,
  revoke link, list in market or unlist, download, delete.
- **Plugins > Market** lists others' public skills.
- **A link** (`?skill=<token>`) opens the Plugins tab on the shared skill and removes the token
  from the address.

**Checked in the browser,** in token mode with locally signed cookies for three users, against a
store in a scratch directory (there was no `.env`, so nothing shared was reachable):
- Alice's skill named `Flood_Depth` was refused with the name rule, and the warning that
  `Bash(git:*)` is not a tool here.
- The corrected skill was added as private and installed. It was read in full, then listed.
- Bob saw it in the Market as `by u-c5acb9`, read it, and installed it. Installed then showed
  "0 of yours · 1 installed from others".
- After Alice unlisted it, Carol opened its link. The Plugins tab opened on "Shared with you by
  link" with the skill, and the address lost its token.
- No page errors, and no sideways scroll in the sidebar. `npm run check:skills` holds the link
  helpers.

**Not done.** Fetching a skill from a GitHub directory is the next source. Reports and moderation
queues are not built. A takedown is a moderator's direct action, with no UI yet.

## Stage 116 — A skill can be fetched from a GitHub repository {#stage-116}

**Why.** The plan makes a GitHub repository a second way to edit and version what users share
([plugin-system-plan.md](plugin-system-plan.md#the-plugin-gallery), decided 2026-11-30). Most
published skills live in repositories, and a skill a user keeps in their own repository should be
edited there with ordinary tools.

**Change.**
- **`agent_runtime/skill_sources.py`.** It reads the address forms a user pastes: `owner/repo`,
  the repository's address, a `tree/<ref>/<dir>` link, or a `blob/…/SKILL.md` link. It refuses
  anything that is not `https://github.com`, including look-alike hosts.
  - **Resolving.** It resolves the ref to one commit with `GET /repos/<o>/<r>/commits/<ref>`, and
    downloads that commit's tarball. Every redirect is checked against GitHub's hosts.
  - **Caps.** The archive is capped at `AGENT_SKILLS_GITHUB_MAX_MB` (50 MB) while it downloads.
    Only files under the chosen directory are read, and the bytes read are capped at four times
    that, because a gzip archive inflates.
  - **What is read.** Only regular files: links, devices and escaping paths are skipped. The
    directory the user names may itself be hidden (`.agents/skills`), and the hidden-path rule
    applies inside it.
  - **Several skills.** A directory holding several skills is refused with their paths, so the
    user picks one.
  - **One download.** A preview and the import after it download once (a ten-minute cache by
    commit).
  - **Limits and credentials.** A rate-limit refusal says when it resets. `AGENT_GITHUB_TOKEN`, an
    operator's setting, is sent to `api.github.com` only. Private repositories answer "not found
    or private".
- **`user_skills.create_from_github`** stores the skill with its source: repository, directory,
  ref, the commit and the repository's licence. The owner is the user who fetched it; the link is
  provenance, not authorship.
  - **`github_check`** reports a newer commit and whether the skill's files changed, and changes
    nothing. A skill fetched at a fixed commit has nothing newer.
  - **`github_update`** takes the newer commit as a new version. Installers keep theirs, as with
    any edit.
- **The licence rule.** A skill from a repository with no licence, whose `SKILL.md` names none,
  can be kept and used privately but not shared by link or listed. A public repository is not a
  licence to republish it.
- **Routes:** `POST /agent/skills/github/preview`, `POST /agent/skills/github`,
  `POST /agent/skills/<id>/github/check` and `…/github/update`.
- **The map UI.** "Add a skill" has a From GitHub tab: an address, an optional ref, Find skills,
  then Add this skill on any that pass the checks. A fetched skill's row links to its source at its
  commit, with its licence, and its owner has Check for updates.
- **Export already covers "submit".** A skill downloads as a zip of its folder, the layout a
  repository holds, so a skill made here can be committed and fetched back.

**Measured live,** against this repository on GitHub. This session's network allows GitHub only
for repositories attached to it, so a public skills repository could not be reached from here.
- `dsh` resolved to `6fb7c7d`, its head. The first preview took 12.0 s (the whole repository's
  archive) and the next 1.0 s, from the cache.
- `skills/` listed its two skills, both refused for taking a shipped skill's name. That is the
  rule working.
- `.agents/skills` found nothing until the hidden-path fix above, then found its one skill.
- `example-skill` was falsely warned that `keyword_search` and `semantic_search` are not tools
  here. They are the search peer's, which reach the plugin list only when unified retrieval is
  the default. The check now counts the retrieval tools too.
- An unknown branch answered "GitHub does not know that branch, tag or commit".
- With the shipped-name rule off, in that script only: the import stored the skill pinned to the
  commit, the check reported it up to date, and sharing was refused because the repository has no
  licence.
- The same in the browser, in token mode with shipped skills off: Find skills, Add this skill,
  Check for updates, and Copy link refused. No page errors.

`rag_pipeline/tests/test_skill_github.py` (28 tests) covers all of the above against a fake GitHub
at `_http_get`, the one function that touches the network. It includes a redirect off GitHub's
hosts, an archive over the cap, a symlink and a `..` member in the archive, and the token sent to
the API host only.

**Not done.** Pushing a skill to a user's repository needs that user to authorise a GitHub App;
the plan leaves it for later, as it does private repositories.
## Stage G1 — The model proxy: every model call metered, deadlined and recorded outside the agent {#stage-g1}

Gateway slice G1 (docs/plugin-system-plan.md, "Order of work"), built on `dsh-gateway` beside
Phase 2. Off by default: with `AGENT_MODEL_PROXY_URL` unset, every client is built and every turn
is charged exactly as before, and tests hold that.

**Why.** Three gaps, each recorded before this stage:
- **The daily credit limit was self-reported.** `usage_limit` charged a turn from the cost the turn
  reported about itself at its end (`agent_chat_service._charge_turn`) and refused only the
  user's NEXT turn. A long turn could spend any amount, and Phase 2's create mode makes long turns
  of many calls, written by code that could change what the turn reports.
- **No turn deadline.** System-components Part 2, item 4: a stalled model once cost 2 h 23 m in a
  benchmark run. Stage 85 bounded one call; nothing bounded a turn.
- **Which model answered was the agent's word.** G3's answer checks need a record the agent
  cannot rewrite.

**Change.**
- `gateway/model_proxy/` is a Starlette app in front of OpenAI, Lumen, AnvilGPT and a vLLM
  server, one base URL per provider (`<proxy>/<provider>/v1`). It holds the keys, read from the
  same variables `build_llm` reads. Before sending a chat call it checks, in order: the shared
  token, the provider's key, the model rules (the Lumen gate and the demo pin, `policy.py`), the
  turn's deadline, and the user's day (`usage_limit.refusal`). After it, it prices the call
  (`model_pricing`, or `lumen_coins` for Lumen), charges it (`usage_limit.charge`, new: a cost
  with no turn counted) and appends a record (`records.py`: user digest, turn, provider, model,
  effort sent, tokens, cost, outcome, refusal code). Streams pass through chunk by chunk, and the
  usage is read from the same bytes; a streamed call is asked for its usage chunk.
- `agent_runtime/model_proxy.py` is the agent's side. `endpoint()` swaps the key and base URL in
  every OpenAI-compatible construction in `executor_factory` (the default builder, `build_llm`,
  the catalogue) and in `lumen_coins`. `build_llm`'s arguments and returned class are unchanged.
  Each call carries `X-Iguide-User` and `X-Iguide-Turn`, read at call time in the calling thread:
  through `_get_request_payload`'s `extra_headers` on the LangChain client, and in the calling
  thread before the worker thread starts in the own client (`model_client.ChatClient`), because a
  context variable does not cross into a new thread.
- A refusal comes back as an OpenAI-shaped error with `type: gateway_refusal`, on a status neither
  client retries (400, 401, 402, 403, plus `x-should-retry: false`). The agent raises it as
  `ModelProxyRefusal`, a subclass of `LLMCallTimeout`, which the supervisor already treats as fatal
  (`_is_fatal_peer_error`): every other peer would be refused the same way.
- **No double charge.** `streaming_trace` marks a call whose base URL is the proxy's
  (`metered_by: model_proxy`), `model_pricing.summarize` sums those under `metered`, and
  `_charge_turn` records the turn with `model_pricing.unmetered(usage)`: only what bypassed the
  proxy (Anthropic, which G1 does not front), plus one to the turn count. With the proxy off,
  `unmetered` is the whole cost.
- **The ledger now has two writers**, the agent (turn counts) and the proxy (costs), in separate
  processes in compose. `usage_limit` takes an advisory file lock beside the ledger as well as its
  process lock, and each writer renames its own temporary file.
- **Deadline.** `AGENT_TURN_DEADLINE_SECONDS` (default 1800, 0 disables) counts from the first
  call the proxy sees for a turn, on the proxy's clock, so the agent cannot move it. A call in
  flight at the deadline finishes; the next is refused. Thirty minutes is a judgement, not a
  measurement of the longest legitimate turn, which nobody has taken: it is far short of the
  2 h 23 m stall it exists to end, and the setting is there to tighten once turn lengths are
  read from the call records.
- **Local mode** needs no compose: `AGENT_MODEL_PROXY_URL=local` starts the proxy in the agent's
  process on a loopback port (refused outside `AGENT_MODE=local`), or `python -m
  gateway.model_proxy` runs it as one process. Compose gets a `model-proxy` service behind the
  `gateway` profile, from the agent's own image, with no published port.

**Attribution is trusted until G3, and only on the internal network.** G1 has no sign-in of its
own, so the proxy believes the `X-Iguide-User` header. Anything that can reach it can claim to be
any user. It therefore has no published port (loopback in local mode, `iguide-network` in compose),
and `AGENT_MODEL_PROXY_TOKEN` adds a shared token. That token lives in the agent's environment, so
it keeps out other services on the network, not code running in the agent. G3 moves sign-in into
the gateway, which then sets the user itself.

**LiteLLM's proxy was weighed first, as the plan asks, and not taken.** Installed 2026-11-30
(`litellm[proxy]` 1.111.1, Python 3.11): 126 packages and 656 MB of site-packages, against nothing
new for ours, which runs from the agent's image with packages it already pins (starlette, uvicorn,
httpx). What it offers that we need, per-key budgets and pass-through to OpenAI-compatible hosts,
does not fit the rules here:
- its budgets are in dollars, while this deployment's credit is a Lumen coin or a dollar (user,
  2026-10-18), and Lumen calls have no dollar price at all;
- it keeps its own spend ledger (in its own Postgres) beside `usage_limit`'s, so the admin usage
  routes, which call `usage_limit`, would read one ledger while the limit is enforced from another;
- the Lumen gate, the demo pin, the effort table and the failover would all become LiteLLM hooks,
  written against its callback API;
- a turn deadline is not a LiteLLM concept.
The LiteLLM in front of AnvilGPT is Purdue's, upstream of us; this does not change it.

**Measured.**
- Live on Lumen deepseek-v4-flash through the in-process proxy (2026-11-30): a plain call and a
  streamed call both answered (13 chunks, "1 2 3 4 5"), each recorded with its tokens. With the
  limit set to 1e-06 credits for a signed-in user, the first call was charged 1.71e-06 coins to
  their day and the second was refused before reaching Lumen, as `ModelProxyRefusal`: "You have
  reached today's usage limit (0.00 of 1e-06 credits). It resets at midnight US Central time."
- A whole turn (`POST /agent/chat/stream`, local mode, Lumen as the process default) with
  `AGENT_TURN_DEADLINE_SECONDS=1` ended after 4.3 s. Its answer began "I could not compose an
  answer: ModelProxyRefusal: This turn has run for …, past its limit of …", so the user is told
  why. (The "ModelProxyRefusal:" prefix is added by `supervisor/graph.py`, which this track does
  not edit before G3.)
- What the proxy adds per call: median 44.0 → 48.0 ms over 100 calls against a loopback fake
  provider, ledger write and record included.
- Two bugs found by running it rather than by the tests: the in-process proxy priced a Lumen call
  by asking Lumen's rate table through itself, from its own event loop, and waited for itself
  until the lookup timed out (fixed: pricing, charging and recording run off the loop); and
  Lumen's per-model rate route (`/models/<id>`) was missing, so Lumen calls were unpriced.

**Not done.** Anthropic still goes direct with its own key (not OpenAI-compatible). The demo
pin's defaults are restated in `policy.py` because the gateway does not import `api/server.py`;
a test holds them equal. Not yet run on the VM.

## Stage 117 — The agent can change the layers already on the map {#stage-117}

**Why.** Frontend contributions, level 2 ([plugin-system-plan.md](plugin-system-plan.md#frontend-contributions)).
The agent could add or replace a layer and nothing else, so "hide everything except the flood
depth" had no route. It could not know what was on screen either: the map's state existed only in
the browser.

**Change.**
- **The request carries the map's state.** The map UI sends `mapState`: each layer's id, label,
  kind and visibility, in drawing order, at most 60 layers, and never geometry.
  `agent_runtime/map_control.py` reads it into a context variable for the turn, as
  `single_loop` binds its switch, in both chat routes. A layer the turn delivers joins it, so the
  agent can act on what it just drew.
- **`map_action`,** one tool from a new `map_control` plugin. Its actions are `list`, `show`,
  `hide`, `show_only`, `remove`, `rename`, `opacity`, `zoom_to`, `bring_to_front` and
  `send_to_back`.
  - **Naming layers.** By id or label: an exact label first, then a unique substring. An unknown or
    ambiguous name is refused with the layers present.
  - **Binding.** The plugin binds only when the client sent map state. It is flagged map-only, so
    a chat-only turn never has it, and not idempotent, so a `list` after a `hide` is never
    answered from the turn's log. Like `ask_user`, it names no factory and the decider is not told
    of it.
- **A successful action becomes a `map_action` SSE event** beside `map_layer`: emitted by
  `streaming_trace`, forwarded by `api/server.py`, additive for any client that ignores it.
- **The map UI's layer changes go through one function,** `layerHost.applyLayerAction`. The layer
  panel's toggle, remove and opacity, the agent's `map_layer` (put) and its `map_action` all
  change the list the same way. Moving the camera stays with the map (`zoom_to` fits the layer).
  `npm run check:layerhost` holds the rules.

**Measured live.** Lumen deepseek-v4-flash, the single loop, the real map UI:
- **Turn 1,** "Show the boundary of Champaign County, Illinois and its census tracts on the map":
  one layer of 48 tracts in 27 s.
- **Turn 2,** "Hide the census tracts, keep only the county boundary visible, and zoom to it". The
  request carried the tract layer as `mapState`. The model drew the boundary as a new layer and
  called `map_action` hide on the tracts, then `zoom_to` on the boundary. Two `map_action` events
  reached the page, and the layer panel showed the tracts off and the boundary on. No page errors.
- **The first run's answer said** "the map is already in the exact state you asked for … it was
  zoomed to in the previous step". Its last step listed the layers and read its own changes as the
  state it had found. A `list` result now names what this turn changed
  (`changed_by_you_this_turn`) and says the map was not in that state when the turn began.
- **Re-run,** same turns: "Done. The map now shows only the Champaign County boundary, zoomed to
  fit it. What changed: Census tracts — hidden…", in 25 s.

`rag_pipeline/tests/test_map_control.py` (14 tests) covers parsing and bounds, each action, the
refusals, delivered layers, the event and its absence on a chat-only turn, and the plugin's gating
and idempotence.

**Not done.** Grouping layers, and a user's own layer-management plugin (level 2's other half), need
declared panels (level 1) first.

## Stage G2 — The egress proxy and the code execution service {#stage-g2}

Gateway slice G2 (docs/plugin-system-plan.md, "Order of work" and "Per-user compute
environment", step 1). Two flags, both off by default. With both unset, every `docker run` the
executor issues is byte-for-byte what it was (`test_flags_off_argv_unchanged`), and
`AGENT_CODE_EXEC_NETWORK` keeps its meaning and its refusal outside local and dev mode.

**Why.** Stage 49 measured three ways for code to reach public data. Raw network (version 2)
answered as many questions as the tool bridge but had all three legs of the lethal trifecta: from
the default bridge, a run reached the agent's API, the embedding and MCP servers, another agent
and the production OpenSearch cluster, and nothing recorded what it fetched. That is why
`AGENT_CODE_EXEC_NETWORK` is refused outside dev and local mode, and why Phase 2's per-user
compute environment waits on this slice. Separately, the agent holds the Docker socket, which is
root on the host, in the same process that runs model-written tool calls (system-components
Part 2).

**Change: the egress proxy (`gateway/egress/`, flag `AGENT_CODE_EXEC_EGRESS`).**
- **Levels** after Claude.ai's: `packages` (PyPI), `geodata` (PyPI plus
  `public_data_tools.bridge_hosts()`, 21 hosts in all), `all` (only where
  `AGENT_CODE_EXEC_EGRESS_ALLOW_ALL=1`, otherwise refused to `geodata` with a warning).
  `AGENT_CODE_EXEC_EGRESS_HOSTS` adds hosts.
- **The network.** A run container (and, with the flag on, its install container) joins
  `iguide-codeexec`, a Docker network created `--internal`, whose only other member is the proxy.
  The run is given `HTTP(S)_PROXY`. It has no other route, and Docker's DNS there resolves no
  outside name, so a name is not a channel out either.
- **The proxy is Squid** (Debian's `squid-openssl` 5.7), not code of ours, as the plan asks: a
  forward proxy is easy to get subtly wrong. `policy.squid_conf` writes its configuration and
  `image/` builds it with no pip, from the standard library only. TLS is spliced, never
  decrypted (`ssl_bump peek step1; splice allowed_sni; terminate all`). The host must pass the
  allowlist on the CONNECT line and again as the SNI of the client's hello.
- **Private addresses are refused twice.** First, Squid's external helper resolves the host and
  applies `public_data_tools.public_address`, the rule `public_data_tools.fetch` uses (factored
  out of `resolve_public` so both import one function). Second, Squid's own `dst` ACL checks its
  own DNS answer, the one it connects with, against `NONPUBLIC_NETWORKS`. A test holds that list
  to the Python rule over 120,000 addresses and every range's edges. It is stricter in a few
  places: the 6to4 relay range, and three IPv6 ranges that are reserved but that Python 3.11 calls
  global.
- **Every request names its run and turn.** Each run logs in to the proxy as
  `r<container name>.t<turn id>`, with a password that is an HMAC of that name under
  `AGENT_CODE_EXEC_EGRESS_SECRET`. The secret never enters a container, so one run cannot claim
  another's name. Squid logs the user, method, URL (host:port for HTTPS: nothing is decrypted),
  SNI, server address, bytes, and the helper's reason for a refusal (`%ea`).
- **Caps per run** (the tool bridge's numbers): 30 requests, 20 a minute, and 500 MB. The bytes
  are summed from the log at each new connection; a single HTTPS download cannot be cut short
  without decryption. Plain HTTP replies are also capped by `reply_body_max_size`. Squid asks its
  helper twice about one tunnel (on the CONNECT, then after peeking at the hello), so the helper
  counts each client connection once, by source port. The first live cap test let one request
  through at a cap of two before this.
- **A refusal is explained to the run.** For a refused HTTPS host, Squid delivers its refusal over
  TLS with a placeholder certificate (named `refused-by-the-iguide-egress-proxy.invalid`), so the
  client reports a certificate error. A plain-HTTP client gets a 403 page naming the host. In
  both cases the executor appends a note from the log to the run's stderr: every host reached,
  and for each refused one the reason and the setting that would allow it, or that no setting
  would. `CodeExecutor.execute`'s arguments and result shape are unchanged; the note is text in
  `stderr`.

**Change: the code execution service (`gateway/code_exec/`, flag
`AGENT_CODE_EXEC_SERVICE_URL`).**
- `ServiceCodeExecutor` is a `DockerCodeExecutor` whose two Docker steps (the install phase and the
  run phase, plus the image probe) are requests to the service. Everything `execute` does around
  them stays in the agent: the workspace, staging, the tool bridge, artifacts and the run record.
  So `execute`'s interface is unchanged. `_supervise` takes the service's run as its "process"
  (`_RemoteRun`, polled for new output into the same files), so the time limit, Stop, the stack
  sample and the concurrent review work unchanged.
- **The service builds every `docker run` itself.** A request names paths and switches, never an
  argument vector. Each path must resolve inside the work root and match the shape the executor
  creates (`agentexec_*`, a workspace's `.deps`, a run's `_bridge`); symlinks out of the root and
  `..` are refused. Image, limits and network posture are the service's settings.
- Compose: `egress-proxy` and `code-exec` services behind the `gateway` profile, the
  fixed-name `iguide-codeexec` (internal) and `iguide-egress-out` networks, and
  `docker-compose.gateway.yml`, which points agent-api at both proxies and the service and drops
  its Docker socket mount and root user.

**Measured** (2026-11-30, this cloud container, Docker 29.9.3, level `geodata`):
- From a container on the internal network: TIGERweb 200 and PyPI 200 through the proxy;
  example.com refused (not on the list); 169.254.169.254 403 through the proxy and unreachable
  directly; the network's Docker gateway (172.18.0.1) 403 through the proxy and unreachable
  directly; a service beside the proxy (a stand-in for agent-api on the proxy's other network) 403
  by name through the proxy and unreachable directly by address. Even with that service's name
  added to the allowlist, it was refused (`nonpublic`), and a wrong run password got 407.
  Direct to the internet, the name did not resolve.
- Through `DockerCodeExecutor.execute` with `requests` undeclared in the image: the install phase
  reached pypi.org and files.pythonhosted.org through the proxy, and the run reached TIGERweb.
  Its stderr ended with the four notes, for example "[egress] example.com: refused, not on the
  allowlist of egress level 'geodata'. AGENT_CODE_EXEC_EGRESS_HOSTS=example.com would allow it…".
- Through `ServiceCodeExecutor` in a process with no `docker` on its PATH: the same result, and
  every log line of the install and the run carried the turn id; a 3 s time limit killed its run
  through the service.
- Per-run cap at 2: requests 1 and 2 got 200, and 3 and 4 were refused, logged `max_requests`.

**One Stage 49 question again, through the proxy** (T09L, the only one of S49.5's questions whose
wording is in this tree; local mode, Lumen deepseek-v4-flash through the G1 model proxy, egress
`geodata`, one trial, peers loop). It was answered correctly: Moran's I 0.5969, p = 0.0001, the
reference value, with a Gi* layer on the map (16 hot and 11 cold tracts at p < 0.05). It took
390 s, against S49.5's 406 s on raw network and 270 s through the bridge. The code reached
api.census.gov and api.censusreporter.org through the proxy (4 tunnels each) and was refused
nothing. All six of its runs' log lines carry the turn id, and the model proxy recorded the turn's
40 model calls (1.43M tokens, 0.24 coins) under the same id, so the two records join. As in
S49.5's network version, the answer's Sources line did not name the data the code fetched
(Census Reporter): the egress log now holds it, but nothing reads it into the answer yet. The
other S49.5 questions were not re-run: their wording is in the run archive, which is not in this
repository, and rewording them would not be a re-run.

**Not done.** Per-user levels and the approval for a new host (step 2 of the compute environment)
are not built: the level is the deployment's. Decryption (step 4: keys, GET-only, full URLs in
the log) is not built either. gVisor is not used. The agent still mounts the socket unless
`docker-compose.gateway.yml` is used. The Sources line does not yet read the egress log. Not yet
run on the VM.

## Stage 118 — A plugin declares its panel in its manifest {#stage-118}

**Why.** Frontend contributions, level 1 ([plugin-system-plan.md](plugin-system-plan.md#level-1-declared-panels)).
A plugin could not bring any UI. The one plugin panel that existed, rs-embed's operations, was tied
to its id by a table in `PluginPanel.tsx`.

**Change.**
- **`Plugin.panel`,** validated with the rest of the manifest (`plugins/manifest.validate_panel`).
  A bad panel stops the boot with the plugin's id. Two forms:
  - **A widget the page ships, named by the plugin.** For rs-embed, whose operations, model chips
    and season logic are too particular to say as data. Its code is unchanged; only the link from
    plugin to panel moved into the manifest.
  - **Elements the page draws** with its own controls: text, an input, a choice, and a button whose
    prompt is a template over the fields. The button puts the prompt in the composer for the user
    to read and send, so nothing runs that the user did not see. A placeholder that names no
    declared field is refused at boot.
- **Slots.** `composer` draws the panel above the message box, where rs-embed's always sat.
  `sidebar` draws it inside the plugin's row.
- **`GET /agent/plugins` carries each panel.** The Plugins tab offers "Open its panel" on any row
  whose panel the page can draw (`panels.drawable`). A widget the page does not ship is not drawn.
  `PANEL_OF` and its plugin ids are gone from the frontend.
- **Two panels declared:** rs-embed's widget, and terrain's elements. Terrain's are a place, a
  choice of hillshade, slope, aspect or elevation, "Put it on the map" and "Flood at 3 m".
- **The plugin list now resolves gates as a map-UI turn does,** with the map's state present, so
  `map_control` (stage 117) reads "on, every turn" instead of "off".

**Checked in the browser,** in local mode on Lumen deepseek-v4-flash, with the single loop:
- the two rows offering a panel were `rs_embed` and `terrain`;
- rs-embed's opened as before: its two steps, the four operations, and the map opened;
- opening terrain's closed rs-embed's;
- terrain's buttons stayed disabled until a place was entered. With "Urbana, Illinois" and Slope,
  "Put it on the map" staged "Show the slope of the terrain around Urbana, Illinois on the map.";
- sending it put slope and elevation layers on the map;
- no page errors.

`rag_pipeline/tests/test_plugin_panels.py` covers each validation rule and the plugin list.
`npm run check:panels` covers the template helpers.

**Not done.**
- A button that runs a plugin's tool directly. It needs a route that applies the same owner check,
  `before_tool` guards and turn log as the agent's own calls.
- A map-action button.
- Panels for users' own plugins. They arrive with Phase 2b's sandboxed plugins, and the declaration
  format is the same.

## Stage 119 — Rules written as data, applied by the host {#stage-119}

**Why.** Route 1 of [plugin-system-plan.md](plugin-system-plan.md#four-ways-a-plugin-can-take-part-in-the-loop):
much of what "a plugin that changes the loop" means, such as "ask me before any run over 500 tiles"
or "the answer must name the date range", needs no plugin code at all, only rules the host applies.
The hooks to apply them existed since stages 108 and 109 (`before_tool`, `turn_end_check`), and no
built-in plugin used approvals yet.

**Change.**
- **`agent_runtime/rules.py`.** Two kinds of rule, both of which only restrict. `then` is `ask` or
  `deny`, and anything else is refused, so no rule can widen what the agent may do.
  - **A tool rule** names tools and conditions on their arguments: `eq`, `ne`, `gt`, `gte`, `lt`,
    `lte`, `in`, `not_in`, `contains`, `missing`, `present`, `host_in`, `host_not_in`, `matches`,
    with dotted paths for nested arguments. A condition on an absent argument is false, except
    `missing`. The most restrictive matching rule wins.
  - **An answer rule** names patterns the answer must mention, optionally only after named tools
    ran.
  - **Validation names the problem:** an unknown operator, a number compared with a string, an
    invalid pattern, a repeated id.
- **Two sources.**
  - **The deployment's file,** `AGENT_RULES_FILE`. It is validated when the server boots (logged as
    "Rules from AGENT_RULES_FILE: n"), and a missing or invalid file stops the boot: rules a
    deployment meant to apply must not silently apply nothing.
  - **Each signed-in user's own rules,** stored under the file store and served by
    `GET/PUT /agent/rules` (`api/rules_routes.py`, a blueprint). A refused save keeps the rules
    that were there.
- **The `rules` plugin** (`plugins/builtin.py`) applies them: its `before_tool` returns the host's
  ask or deny, and its `turn_end_check` returns an answer rule's message for one retry. Because
  every rule only restricts, a user's rules cannot loosen the deployment's or anyone else's.
- **The map UI** (`rules.ts`, `components/RulesSection.tsx`). Plugins > Installed gains a Rules
  section:
  - the deployment's rules, read-only;
  - the user's own, each described in words, with Remove;
  - "Add a rule", for either kind, which shows the rule in words before saving;
  - "Edit as JSON" for anything the form does not cover.

**Measured live,** in local mode on Lumen deepseek-v4-flash, with the single loop, and a deployment
rule that asks before `admin_boundary` with `subdivide: tracts`:
- the Rules section listed it as "Ask before admin_boundary when subdivide is "tracts"";
- "Show the census tracts of Champaign County, Illinois on the map" ended in 10 s on an approval
  card. The card showed the rule's reason and the exact call (`admin_boundary(area: "Champaign
  County", …, subdivide: "tracts", …)`), with Approve and Decline;
- clicking Approve ran the call, and 48 tracts were on the map in 26 s;
- this was the first live use of a plugin's approval since stage 108 built the mechanism.

**Checked in the browser,** in token mode with a local cookie:
- the form added "Ask before embed_zones when max_tiles is not given";
- a JSON edit with `"then": "allow"` was refused with "a rule never allows";
- no page errors.

`rag_pipeline/tests/test_rules.py` (15 tests) covers validation, conditions including a missing
argument and a URL's host, precedence, answer rules, the deployment file, the routes' ownership,
and the plugin's verdicts.

**Not done.** A rule shared through the gallery. Answer rules speak only where the loop writes the
answer (the single loop and the own code loop), as `turn_end_check` does.

## Stage 120 — The loop can hand reading to a subagent {#stage-120}

**Why.** [plugin-system-plan.md, "Subagents"](plugin-system-plan.md#subagents): create mode will
read repositories and papers, thousands of lines from which only a method summary matters, and
that reading should not fill the main context. Phase 2b's first item.

**Change.**
- **`agent_runtime/subagents.py`.** A subagent is the loop engine (`code_loop.OwnPeerSession`)
  run again, with its own context, the turn's own model (`TurnContext.handles["llm"]`, set where
  the analyze peer and the single loop build their tools), a narrower tool list and a step cap. It
  returns a report the parent reads as a tool result.
  - **One definition is built in:** `reader`, for the knowledge base, web search and fetch, the
    conversation's files and skills. Definitions are data: a description the parent reads,
    instructions, and tools.
- **The limits are the host's:**
  - **No recursion.** `TurnContext.depth` is 1 for a child, and the `subagents` plugin's gate
    closes there.
  - **No tool the parent lacks.** The child's tools are the parent's, resolved again by the
    registry, filtered to the definition.
  - **Some tools never reach a child,** whatever its definition says: `ask_user`, `map_action`,
    the layer tools, `request_capability` and `spawn_subagent`.
  - **The parent's guards apply.** Every call takes `run_tool_with_memo`, so `before_tool` rules,
    the repeat memo and the turn's log all see it, and the child's calls are in the ledger.
  - **Budgets.** `AGENT_SUBAGENT_MAX_STEPS` (12) per child, through a new optional `step_limit` on
    `OwnPeerSession`, and `AGENT_SUBAGENTS_PER_TURN` (3).
  - **A child's failure is a result,** not the end of the turn.
- **The `subagents` plugin** binds `spawn_subagent` to the analyze loop only when
  `AGENT_SUBAGENTS=1`. It is off by default, not idempotent, and names no factory.

**Measured live,** in local mode on Lumen deepseek-v4-flash, with the single loop and
`AGENT_SUBAGENTS=1`. The request was "Hand the reading to a subagent: find out from the web what the
US Census TIGERweb REST service provides…".
- The parent called `spawn_subagent`. The child made 3 `web_search` and 3 `web_fetch` calls. The
  turn's ledger recorded 11 rows (`spawn_subagent`, `web_search`, `web_fetch`), and the turn took
  65 s.
- **The child spent the turn's whole web budget.** The search and fetch caps are per turn, and a
  child's calls count against them, as the limits intend. The parent's own follow-up searches were
  then refused.
- The fetches failed on TLS to `tigerweb.geo.census.gov`, a property of this environment's network
  proxy, not of the code.
- The answer said both plainly and asserted nothing it had not verified.
- **So the mechanism works, and this measurement shows no benefit.** Before the default changes:
  either give a child its own share of the per-turn caps, or let the parent reserve some. Then
  measure on tasks where the reading succeeds.

`rag_pipeline/tests/test_subagents.py` (5 tests) covers the gate and its closing at depth 1, the
filtered tools, a scripted child run whose call lands in the turn's log, the cap, an unknown
definition, and a failure returned as a result.

**Not done.** Users' own definitions (plan: they follow skills), and create mode, the first user.

## Stage 121 — Users' own tools, run only in the sandbox {#stage-121}

**Why.** Phase 2 of [plugin-system-plan.md](plugin-system-plan.md#phase-2-create-mode): the second
kind of plugin, a sandboxed tool, is what create mode will write. It has to exist, with the host's
tests and the store's rules, before an agent can author one.

**Change.**
- **The package** (`agent_runtime/sandboxed_plugins.py`) is a directory: `plugin.json` (name,
  description, licence, requirements, and the tool's name, description and typed parameters:
  string, number, integer, boolean, or file, meaning a conversation file id), `tool.py` with
  `run(args, files) -> dict`, `tests.json` (cases with `args`, packaged `files` and `expect`), and an
  optional `SKILL.md`. `examples/plugins/polygon-area` is a reference package.
- **Static checks** (`check`), errors naming the problem:
  - the name rules skills follow;
  - a tool name that is an identifier and not one the agent already has;
  - known parameter types;
  - an entry file defining `run`;
  - requirements inside `code_execution._sanitize_deps`, the same rule `execute_code` applies;
  - one to twenty test cases whose files are in the package.
- **The host runs the tests** (`run_tests`) in the sandbox through `CodeExecutor.execute`, never in
  the agent's process.
  - **The harness.** A generated script writes the package into the run, calls `run` for each
    case, compares each expected value (equal, `approx` with `tol`, `contains`, dotted paths),
    removes the package and prints a marked JSON result.
  - **Grades.** 2 when every case passes and one checks a value; 3 when they only run. A failing
    case refuses the plugin, with each failure's expected and actual values.
- **In a turn,** each installed plugin is a tool (`make_tool`) with a schema built from its
  parameters. A call stages file arguments by id through `execute_code`'s `_build_staging`, with
  the same owner check, and runs the harness in the conversation's workspace. It returns the result,
  the files written under `out/`, and map layers for GeoJSON among them, through
  `map_layers.layers_for_artifacts`. The tool's description names its author and grade.
- **The store is the skills store,** holding items of kind `skill` or `plugin` (`user_skills`):
  sharing, pinned installs, takedown and GitHub import (which now finds `plugin.json` too) apply
  unchanged.
  - **Plugins add four rules:**
    - the host's tests run before any version is kept, and the grade is stored;
    - a grade-3 plugin cannot be listed;
    - two installed plugins may not share a tool name;
    - `create(install=False, draft=True)` keeps a draft uninstalled until its owner installs it,
      which is the approval create mode will use.
  - **The full view of a plugin** carries `plugin.json`, the code and `tests.json`.
- **The `user_plugins` plugin** binds those tools. It opens only for a signed-in caller who has one
  installed and has code execution on, so every other turn's plan is unchanged, and it `yields` a
  name that is already bound.
- **The map UI** labels a plugin "tool", shows its grade and a draft badge, and its detail view
  shows each test case's result, the manifest, the code and the tests. The section is "Skills and
  tools".

**Measured in the real sandbox** (the `iguide-codeexec` image):
- **Tests.** `polygon-area`'s tests ran in 7.4 s and reached grade 2. A wrong expectation failed
  with `{"total_km2": {"expected": {"approx": 1.0, …}, "got": 6.151854}}`.
- **A correction to my own test.** My first expected total (6.18 ± 0.03) rested on a degree of
  latitude being 111.32 km. It is 110.574 km at the equator. Redone: 1.2309 + 4.9236 =
  6.1545 km², times the UTM area scale 0.9992, gives 6.150. The measured 6.1519 had sat at the edge
  of the loose tolerance. The test now expects 6.150 ± 0.01, and `SKILL.md` shows the arithmetic.
- **The tool called with a real conversation file:** count 2, total 6.151854, EPSG:32632,
  `polygon_areas.geojson` returned, and one "polygon areas" layer of 2 shapes.

**Checked in the browser,** in token mode with a local cookie, Lumen deepseek-v4-flash as the
process default, and the single loop:
- uploading `polygon-area.zip` stored it after the host's tests in 6 s, shown as "tool · passes its
  tests";
- Read it showed the passed case and the code;
- with the test file attached, "How large is each polygon… Use my polygon area tool" called
  `polygon_area_km2` and answered small 1.230, big 4.922, total 6.152 km² (EPSG:32632);
- it added the "polygon areas" layer, and there were no page errors.

`rag_pipeline/tests/test_sandboxed_plugins.py` (20 tests) runs the generated harness with a local
interpreter in place of the sandbox. It covers each check, grading, failures and crashes, packaged
test files, `approx` and `contains`, the store's rules, and the gate and tool in a turn.

**Not done.** Create mode, which writes these packages (stage 122), and grade 1.

## Stage 122 — Create mode: the agent writes a tool for its user {#stage-122}

**Why.** Phase 2 of [plugin-system-plan.md](plugin-system-plan.md#phase-2-create-mode): stage 121
made a sandboxed tool something the host can check, test, store and bind. Create mode lets a user's
own agent write one, with the plan's two conditions: only the user enters the mode, and nothing an
agent writes is active until the user installs it.

**Change.**
- **Entering it.** `createMode: true` on the request (`agent_runtime/create_mode.py`), set by a
  toggle in the chat box that only the user can press. The model has no way to turn it on, so text
  the agent merely read cannot cause a plugin to be written (plan, "The flow", step 1). The flag is
  per turn, a context variable like `chatOnly`, reset when the turn ends.
- **Four tools,** bound by the `create_mode` plugin only in create mode, only with code execution
  on, and never in a subagent (`depth` 0). All four are flagged not idempotent, so the turn's memo
  never answers one from an earlier call.
  - `plugin_draft_write(path, content)` writes one file of the draft into the conversation's
    workspace at `plugin_draft/`. Paths go through the skills store's path rule (no `..`, no hidden
    parts) and must stay inside the draft. Files are capped at 256 KB, and a draft at 40 files.
  - `plugin_draft_read(path)` lists the draft, or reads one file.
  - `plugin_draft_test()` runs stage 121's static checks, then the host's test run in the sandbox.
    It returns `stage: "checks"` with the issues, or `stage: "tests"` with each case's result,
    expected and actual values, and the grade. The agent's account of its own tests is not evidence.
    This is.
  - `plugin_draft_submit()` runs the checks and tests again, and stores the plugin for its owner as
    a draft: `user_skills.create(install=False, draft=True, source={"kind": "create_mode"})`. Nobody
    signed in means no owner, so it refuses and the draft stays in the workspace.
- **Submitting again revises the draft.** A second submit with the same name updates the owner's
  create-mode draft while it is still a draft. Identical content answers `unchanged`. Once the owner
  installs it, submit refuses to replace it, because an update moves the owner's own install to the
  new version, and that would make agent-written code active without the user.
- **The single loop is told** (`single_loop.persona`): the package format, the four tools, that a
  submission is a draft, and what the answer should say (what the tool does, the host's grade and
  cases, and where it waits).
- **The map UI:**
  - a "create" toggle beside the send button (live mode only), with a banner while it is on;
  - the request carries `createMode`;
  - the draft appears under Plugins > Installed marked "draft", with the manifest, the code, the
    tests and each case's result (stage 121's detail view);
  - Install is the approval.

**Measured, in the browser.** Token mode with a local cookie, Lumen deepseek-v4-flash as the process
default, the single loop, and the real sandbox image.
- **The create turn (100 s).** With create mode on, the request was "Make me a tool that gives the
  great-circle distance in km between two points… Check it with a case you can verify by hand: one
  degree of latitude along a meridian is 111.19 km."
  - The agent wrote, tested and submitted `great-circle-distance`, with three cases:
    - one degree along a meridian, 111.1949 km;
    - identical points, 0;
    - antipodes, 20015.09 km.
  - The host graded it 2.
  - The answer showed the cases and said the plugin waits under Plugins > Installed.
- **The Plugins tab** showed "great-circle-distance · tool · draft · passes its tests · private".
  Install turned it into "installed".
- **The next turn (16 s), create mode off.** Asked "Using my distance tool, how far is it from
  Chicago (41.8781, −87.6298) to Urbana (40.1106, −88.2073)?", the agent called
  `great_circle_distance` and answered 202.42 km. There were no page errors.
- **Found in the same run, and fixed.** The create turn's answer opened "The draft already exists".
  The re-grounding pass flagged one sentence ("it validates that latitudes are within −90…90"),
  re-ran the loop, and the loop submitted the same draft again, which the store refused for a
  duplicate name. That led to the revision rule above.

`rag_pipeline/tests/test_create_mode.py` (8 tests) covers:
- only the request turns the mode on;
- the gate (on, off, in a subagent) and the flags;
- path escapes;
- the test tool's two stages, with a failing expectation's values;
- submit with nobody signed in and with an owner, stored as a draft and not installed;
- revising, an unchanged submit, and the refusal once the plugin is installed;
- the single loop's note.

**Not done.** Starting from a repository or a paper (the extraction pipeline as a library), from
this conversation's runs, searching the gallery first, and the peers' path: the peers bind the tools
but their prompts do not carry the note.

## Stage 123 — A user's guards and checks, run in the sandbox {#stage-123}

**Why.** Route 2 of [plugin-system-plan.md](plugin-system-plan.md#four-ways-a-plugin-can-take-part-in-the-loop):
code a user wrote takes part in the loop at the hook points, but runs in the sandbox, not in the
shared agent process. Route 1 (stage 119) covers what a rule written as data can express. A guard
that has to compute (a budget from two arguments, a check that reads the answer) needs code.

**Change.**
- **The package** (stage 121's format) may declare `hooks` beside a tool, or instead of one
  (`sandboxed_plugins.check`):
  - `before_tool` with `tools`: 1 to 10 names, and no wildcard, because every guarded call costs a
    sandbox run. `before_tool(call)` gets `{"name", "args"}` and returns
    `{"decision": "allow" | "ask" | "deny", "reason"}` or None.
  - `answer_check`: `answer_check(turn)` gets `{"answer", "task", "tool_calls"}` and returns an
    observation for one retry, or None.
  - The function names default to the hook's name. The entry file must define them, and `run` only
    when there is a tool.
  - Every declared hook needs a test case (`"hook"`, plus `"call"` or `"turn"`), and a tool needs a
    case of its own. The host runs them in the sandbox and grades them as it grades a tool.
- **In a turn** (`agent_runtime/sandboxed_hooks.py`, the `user_hooks` plugin at order 920):
  - Only plugins the turn's own signed-in user installed run. A guard is asked only for the tools it
    names, so any other call costs nothing.
  - Each run gets the payload and nothing else: no conversation files, no workspace. It runs through
    `sandboxed_plugins.run_hook` with `AGENT_USER_HOOK_TIMEOUT` (default 30 s).
  - **A guard fails closed.** A timeout, a crash, no result, a verdict that is not allow, ask or deny,
    or code execution switched off denies the call. The reason names the guard and the cause.
  - **An answer check fails open:** a broken one raises nothing.
  - An ask goes through stage 108's approval, as a rule's does.
  - The installed hooks are read once per turn, and each distinct call is asked once per turn. Both
    are keyed by the turn's event log, because every call builds a fresh `TurnContext`.
- **A hooks-only plugin binds no tool.** `user_plugins` skips it, the store records `hooks`, and the
  view shows them.
- **Create mode can write hooks:** its package spec gains one sentence about them.
- **The map UI** labels such a plugin "guard" and/or "check", and lists the tools it guards.
- **`examples/plugins/tile-guard`**, a reference package:
  - it asks before an `embed_zones` sweep with no `max_tiles`, or more than 300;
  - it refuses one over 2000, and allows named `zone_ids`;
  - it sends back an answer about embeddings that names no date range.

**Measured in the real sandbox** (the `iguide-codeexec` image): `tile-guard`'s six cases passed in
3.1 s (grade 2), the image probe included. A guard run took **0.26 s** (five runs, 0.26–0.27 s). The
plan had expected "hundreds of milliseconds to seconds" and a warm container per user. At this cost
that is not needed yet.

**Checked in the browser,** in token mode with a local cookie, Lumen deepseek-v4-flash, the single
loop and the real sandbox image:
- Uploading `tile-guard.zip` stored it after the host's tests in 4 s. The row read "tile-guard ·
  guard · check · passes its tests · installed", with "guards `embed_zones`".
- **The request:** "Compute satellite embeddings for the census tracts of Champaign County,
  Illinois with embed_zones, using max_tiles 5000." The agent fetched the 48 tracts, and the guard
  denied `embed_zones(max_tiles=5000)`.
- **The model's next move was to drop the cap and call again,** asking for an uncapped sweep, which
  is larger. The guard answered ask, and the turn ended on an approval card: "u-c5acb9/tile-guard:
  this sweep has no max_tiles…", with Approve and Decline. There were no page errors.
- **Fixed after the run:** the card did not tell the user that their 5000-tile request had been
  refused first, because only the model saw the deny. A denied call is now noted on the turn's
  log, and an approval card later in the same turn names up to three of them ("Refused earlier in
  this turn: embed_zones (… over this guard's limit of 2000 …)"). This holds for rules
  (stage 119) as well as users' guards, since both go through `_refused_before_tool`.

`rag_pipeline/tests/test_sandboxed_hooks.py` (9 tests) covers:
- the checks: named tools, no wildcard, a defined function, a test per hook, a known hook kind;
- the host running hook cases, including a failing one;
- a hooks-only plugin binding no tool;
- the registry taking deny and ask only for the named tools, at no cost for other tools;
- another user's guard never running;
- a failing guard denying, and an invalid verdict denying;
- one run per distinct call in a turn;
- the answer check's observation reaching `turn_end_checks`, and a failing check staying silent;
- an approval card naming a refusal earlier in the turn.

**Not done.** A hook on other points (`tools`, which would let a plugin change the tool list), and a
warm container per user per turn, which the measured cost does not yet call for.
