# Reviewing the development branch

The branch `dsh` is to be merged into `dev` for release 1.0. It holds 498 commits and changes 837 files, so it
is reviewed by risk (decided on 22 December 2026): first the code that was there before and has changed, then the new
code that holds keys, runs code or reaches outside, then admin mode, then everything else.

This is the way through it, for reviewers who did not take part. Each section has a command that shows its changes. It
says what they are for, what to look at, which tests hold them, and what is still open. Every changed file is in exactly
one section.

| Part | Section | Files | Lines |
|---|---|---|---|
| **1.** What was there before and has changed | [1.1 The agent](#11-the-agent) | 57 | +4,771 −3,228 |
|  | [1.2 The server](#12-the-server) | 1 | +751 −1,495 |
|  | [1.3 The page](#13-the-page) | 45 | +2,962 −1,912 |
|  | [1.4 Search, extraction, embeddings, the MCP server](#14-search-extraction-embeddings-the-mcp-server) | 29 | +429 −114 |
|  | [1.5 How it is run](#15-how-it-is-run) | 20 | +1,123 −92 |
|  | [1.6 Moved out of the way: the CLI agents](#16-moved-out-of-the-way-the-cli-agents) | 7 | +28 −14 |
|  | [1.7 Tests that were there and changed](#17-tests-that-were-there-and-changed) | 61 | +2,453 −999 |
| **2.** New: what holds keys, runs code or reaches outside | [2.1 The gateway's front](#21-the-gateways-front) | 17 | +3,203 |
|  | [2.2 The gateway's three proxies](#22-the-gateways-three-proxies) | 17 | +1,893 |
|  | [2.3 Where code runs](#23-where-code-runs) | 17 | +5,075 −684 |
|  | [2.4 A network for code (off in every release)](#24-a-network-for-code-off-in-every-release) | 13 | +2,205 |
|  | [2.5 The user's JupyterHub](#25-the-users-jupyterhub) | 17 | +4,514 |
|  | [2.6 The tests of Part 2](#26-the-tests-of-part-2) | 56 | +15,023 |
| **3.** New: admin mode | [3.1 The server's side](#31-the-servers-side) | 18 | +9,050 |
|  | [3.2 The page](#32-the-page) | 22 | +3,026 |
|  | [3.3 Its tests and measurements](#33-its-tests-and-measurements) | 23 | +9,231 |
| **4.** New: everything else | [4.1 Plugins](#41-plugins) | 34 | +8,428 |
|  | [4.2 The loop and what a conversation keeps](#42-the-loop-and-what-a-conversation-keeps) | 12 | +4,934 |
|  | [4.3 What people make and share](#43-what-people-make-and-share) | 46 | +6,193 −18 |
|  | [4.4 The page's new files](#44-the-pages-new-files) | 114 | +18,257 |
|  | [4.5 Measurements and a comparison](#45-measurements-and-a-comparison) | 42 | +5,389 −36 |
|  | [4.6 The other new tests](#46-the-other-new-tests) | 143 | +25,370 |
|  | [4.7 Documents](#47-documents) | 21 | +26,667 −475 |
|  | [4.8 Large jobs](#48-large-jobs) | 4 | +655 |

Lines are counted at `6ceb508` (23 December 2026) against `dev` at `26f5b67`, which has not moved since the branch
began. This file is not counted.

## Before you start

```bash
git fetch origin dev dsh
```

- **Use the commands, from the top of the repository,** or an editor that can compare two branches. GitHub's comparison
  page shows 300 files at most. The commands show the branch as it is now, so what was corrected shows as corrected.
- **Lines that only moved** are easier to skip with `--color-moved=dimmed-zebra` after `git diff`, which makes them grey.
  Sections 1.1 to 1.3 have many of them.
- **A number in brackets is a stage,** such as (344). The branch was built in stages, and
  [agent-architecture-changes.md](agent-architecture-changes.md) has a section for each: why, what was measured, what was
  not done, how it was tested. The table at its top lists them all. The file is long, so search it for `{#stage-344}`.
- **[AGENTS.md](../AGENTS.md) has the rules that hold now.** Read there what it says about your section before the code.
- **The parts cannot be merged one by one,** because they use each other. They are for reading.
- **A fault that you find** is corrected on the branch, with a test that fails first.

The tests need no network and no keys:

```bash
PYTHONPATH="$PWD" python3 -m pytest rag_pipeline/tests/ tests/ -q
```

The page's checks need Node 22:

```bash
cd map-ui-prototype && npm ci && npx tsc --noEmit -p . && npm run | grep -o 'check:[a-z]*' | sort -u | xargs -n1 npm run -s
```

## Words used here

- **Turn:** a question and all the work up to its answer.
- **The loop:** the model is asked, the tools that it calls are run, and it is asked again with their results, until it
  answers. Before this branch, three agents (search, analyze and code) took turns under a fourth. The code calls them
  *peers*. They are still there and can be chosen, but nothing new is built on them.
- **Plugin:** a set of tools with what belongs to them. One in this repository is part of the agent. One that a user made
  runs in the sandbox only.
- **Guard:** what a plugin checks before a tool is run. It can allow the call, refuse it, or have the user asked.
- **The gateway:** servers of ours between the page, the agent, and everything outside. Its *front* is the one that the
  page talks to.
- **The gate:** what grades a change that admin mode proposes.

## How a turn runs now

Read this first. Nearly every file of Part 1 has its place in it.

1. **The page asks.** It sends the question to `/agent/chat/stream` with a key for this turn. With the gateway,
   `gateway/front/server.py` signs the person in, decides what the request may ask for, loads the conversation and passes
   the turn on to the agent. Without it, `api/server.py` does the same with the same functions.
2. **The turn is a job.** `gateway/turn_jobs.py` writes its events to a numbered log, and the page reads that. The page
   can be closed and opened again (361).
3. **The agent prepares it.** `agent_chat_service.py` cuts the conversation back when an earlier message was edited (183),
   and collects what was said before. `turn_control.py` gives the turn a place, or lets it wait.
4. **Small questions are answered at once** (`orchestrator_graph.py`): small talk, and "what can you do?". Everything else
   goes to the loop.
5. **The loop is put together** (`single_loop.py`). The registry of plugins says which tools this person has in this turn.
   The instructions are a text with places that plugins fill.
6. **The loop runs** (`code_loop.py`). Each tool call goes through `executor_factory.run_tool_with_memo`: the guards are
   asked, a call that was made before is answered from the record, and the others run with their limits.
7. **The answer is checked outside of the loop** (`supervisor/graph.py`). Did the code run that the answer speaks of? Is
   the layer on the map? Were these the figures? If not, the loop gets it back once, or the answer gets a correction.
8. **The turn is kept.** The log of the conversation, its files and what was done are stored, by the agent or by the
   front.

## Part 1. What was there before and has changed

This is the code that people use today, so a fault here costs the most. The files stand in the order in which they are
easiest to read.

### 1.1 The agent

57 files, 4,771 lines added, 3,228 removed.

Three changes explain most of it. A turn runs in **one loop** instead of three agents (109, 167, 196). The tools come
from **plugins**, which one registry holds, instead of lists written by hand (107). And every tool call takes **one
path**, `run_tool_with_memo`, where the guards are asked, a repeat is answered from the record and time limits apply
(94, 108, 141, 369).

```bash
git diff -M origin/dev...origin/dsh --diff-filter=MD -- agent_runtime ':!agent_runtime/code_execution.py' \
    ':!agent_runtime/*_peer.py'
```

Paths are in `agent_runtime/`.

| File | Lines | What changed |
|---|---|---|
| `supervisor/graph.py` | +574 −756 | The checks around an answer. The tool lists come from the registry (107). Its nodes became functions, so that the one loop can walk them without LangGraph (196). A run can end on a question to the user (108). The checks that are rules always run, and only those that ask a model can be turned off (344). The code for the CLI agents is gone (171) |
| `executor_factory.py` | +541 −269 | How a model client is built and how a tool call is made. Model calls can go through the gateway (G1), and Stop ends one that waits (337). `run_tool_with_memo` is the one path for a tool call |
| `supervisor/orchestration.py` | +43 −23 | Chooses the one loop, which is the default, or the three agents (109, 167) |
| `supervisor/prompts.py` | +154 −50 | The one loop's instructions are text with named places that plugins fill (205) |
| `agent_chat_service.py` | +86 −78 | A turn's beginning and end. An earlier message can be edited (183). The gateway may bring the history and take the record (G3b). Every finished turn is remembered (363) |
| `graph_runtime.py` | +40 −42 | A turn waits for a place when too many run at once (361) |
| `orchestrator_graph.py` | +10 −7 | An "ok" after a question is its answer, not small talk (363) |
| `turn_control.py` | +197 −8 | Stop reaches a model call that waits (337). Places for turns, and the line for them (361) |
| `turn_log.py` | +34 −1 | The turn's record holds a question that waits and a call that was approved (108, 363) |
| `session_memory.py` | +161 −25 | What a conversation remembers survives a restart (135) and is cut back when a message is edited (183) |
| `streaming_trace.py` | +51 −18 | The events that the page receives. A plugin declares its own (138), and a tool call comes with its words (322) |
| `runtime_utils.py` | +132 −22 | Cleans what a model wrote: thinking and tool markup in the text (187.1, 203, 206). Only the model's last reply is the answer (258) |
| `capability_registry.py` | +77 −142 | What each agent can do is read from the plugins (107) |
| `capabilities.py` | +146 −158 | "What can you do?" lists what this person's own turns have (202, 369) |
| `client_profile.py` | +55 −20 | "There is no map" and "this is the platform's client" are two questions now (138) |
| `deployment_mode.py` | +17 | Whether a request may ask for more than the deployment gives: only the team's (106) |
| `identity.py` | +95 −3 | Who is asking. New: the platform's token, kept for the person's own hub (193.7, 362), people whom an admin named (365), and a stand-in for local work (126) |
| `usage_limit.py` | +90 −17 | The daily limit is charged with each model call, across processes (G1). What is left can be asked (333) |
| `model_pricing.py`, `lumen_coins.py`, `anvil_tool_probe.py`, `llm_timeout.py` | +73 −8 | What a call cost, and three helpers for the providers. They know the gateway now (G1) |
| `file_store.py` | +232 −9 | The one lookup by which a tool opens a file: by id, filename or place in the store, after asking who the caller is (372) |
| `langchain_exec_tools.py` | +99 −103 | `execute_code`: its inputs are stored files only (372). A run may have 50, and those it asks for come first (334) |
| `facts.py`, `chat_claude_cli.py` | +15 −3 | A number in `sleep(…)` is a time and no result (326). A tool's description may be longer (334) |
| `tool_bridge.py` | +72 −19 | Code that calls the agent's functions. Off in every release. The guards and the user's switches hold for it now (377) |
| `langchain_file_tools.py` | +36 −150 | The tools for text files use the same lookup, and no longer read the program's own folder (372) |
| `langchain_geo_tools.py` | +86 −41 | Layers from stored files only (372). What is said when a raster has no place (376) |
| `langchain_granular_tools.py` | +64 −42 | How the QGIS tools are offered (370) |
| `terrain_tools.py` | +296 −188 | Elevation, slope, flooding, zonal statistics. The slope at the edge of the data was wrong (374), a large raster took all memory (375), and one that is stored bottom row first was mirrored (376) |
| `analysis_spatial_stats_tools.py`, `analysis_overlay_tools.py` | +250 −93 | Statistics and joins of large layers fit into the memory: they look first whether a result fits, and go over pairs in parts (383, 385) |
| `rs_embed_zonal_worker.py`, `analysis_temporal_tools.py`, `admin_boundary_tools.py` | +56 −69 | Each zone gets its own pixels (386). Layers are written in parts (384) |
| `fork_safe.py` | +27 −2 | `run_watched`: a child that ends with its turn or its time limit (383) |
| `staging.py` | +115 −24 | Loading a dataset from a link: every address on the way is checked, and two files never share a name (401) |
| `reference_checks.py` | +19 −11 | The second computation of a slope works on some rows at a time (375) |
| `rs_embed_tools.py` | +78 −119 | No pickled files any more, because opening one runs code (371) |
| `public_data_tools.py` | +107 −16 | Downloads. The one rule for which addresses may be reached is here, and the gateway uses the same one (G2). The gateway may make the download (284) |
| `source_catalog.py` | +37 | What code fetched counts as a source of the answer (304) |
| `map_layers.py` | +7 −2 | The ids of the layers that a result puts on the map (339) |
| `code_watch.py` | +30 −4 | The second model that reads running code is told what the code can reach (G2.4) |
| `skills.py` | +253 −21 | Skills in the common Agent Skills format (113). A loaded skill's files are there for the code (114) |
| `user_examples.py` | +257 −180 | Workflows that people share go by the shared listing rule (367) and name the tools that they need (225) |
| `__init__.py` | +3 | Which geodata formats this process opens, set before anything else is loaded (373) |
| `intent_classifier.py` | +0 −412 | Deleted, because nothing called it (314) |
| `agent_architecture.md` | +8 −5 | A note that it describes the three agents as they were in September |
| `claim_checker.py`, `clarify_policy.py`, `layer_qa.py`, `strategy.py`, `tool_policy.py`, `graph_state.py`, `analysis_aggregate_tools.py`, `supervisor/evidence_subgraph.py` | +48 −68 | A few lines each: wording, unused arguments, the settings of the CLI agents, a call that Pillow gives up |

**Look at**

- `graph.py`: is there a check that used to run and no longer does? `validation_enabled` may only decide about checks
  that ask a model.
- `run_tool_with_memo`: guards first, then the repeat, then the run with its limits, then the record. Is there a way
  to run a tool past it?
- `file_store.require_stored_file`: does every tool that takes a file use it? `test_tools_open_stored_files.py` calls
  each of them with files of somebody else's.
- `identity.py`: the platform's token must reach no log and no file.
- `terrain_tools.py`: the numbers. The reasons and the measurements are in the sections of stages 374 to 376.

**Held by** `test_single_loop.py`, `test_single_loop_driver_parity.py`, `test_supervisor_knows_its_peers.py`,
`test_ask_user.py`, `test_approvals.py`, `test_tools_open_stored_files.py`, `test_large_rasters.py`,
`test_raster_orientation.py`, `test_code_bridge.py`

**Still open**

- The core still names a plugin's tool in 39 places. A test lists them, and they may only get fewer (366).
- Only one model was measured, Lumen's `deepseek-v4-flash` (167).
- To find a file by its name, every record is read: 74 to 91 ms with 1,400 files (372).

### 1.2 The server

1 file, 751 lines added, 1,495 removed.

`api/server.py`. Who the caller is and what a request means moved to the gateway's folder, unchanged, because the
gateway answers the same questions (G3e).

```bash
git diff -M origin/dev...origin/dsh -- api/server.py
```

The three files together, with the lines that only moved in grey:

```bash
git diff --color-moved=dimmed-zebra origin/dev...origin/dsh -- api/server.py gateway/signin.py gateway/request_contract.py
```

| File | Lines | What changed |
|---|---|---|
| `api/server.py` | +751 −1,495 | **At the start:** the release's profile is applied first (365), a broken plugin or rules file stops the start (107, 119), so does a profile that says who may use the agent where nobody signs in (379), and only listed sites get an answer with credentials (170.1). **Routes:** plugins (110, 187), what is left of the daily limit (333), and one file of routes each for skills, the shared catalogue, rules, switches, access, admin mode and turns in progress. **Chat:** which loop (109), a plugin's own fields (151), editing an earlier message (183), a turn that goes on without its page (361). **Deleting a conversation** deletes its log, its memory and its turns too (135, 361). **The texts under the chat routes** are the page at `/apidocs/`, written anew (378). They are most of the lines here |

**Look at**

- Does each new route ask who the caller is (`_require_user`, `_personal_caller`, `_require_admin`)?
- What does a route answer when the thing is somebody else's? It should be 404, not 403.

**Held by** `test_api_auth.py`, `test_request_cannot_widen.py`, `test_request_fields.py`,
`test_conversation_delete.py`, `test_turn_places.py`

### 1.3 The page

45 files, 2,962 lines added, 1,912 removed.

The page became a shell with named places, and what belongs to one kind of result is a plugin that fills them. The map
is the first (134, 160). `npm run check:shell` fails when the shell loads a plugin's code directly.

```bash
git diff -M origin/dev...origin/dsh --diff-filter=MDR -- map-ui-prototype
```

Paths are in `map-ui-prototype/`.

| File | Lines | What changed |
|---|---|---|
| `src/App.tsx` | +801 −894 | The shell. The map's code left it (134). A turn can be read again after a reload (361). An earlier message can be edited (183, 369). The pane beside the chat has tabs (209) |
| `src/components/ChatPanel.tsx` | +343 −440 | The chat. The panel for satellite embeddings became a plugin (136). Files wait until the message is sent (178). A question's choices are buttons (108), and an approval shows the whole call (363) |
| `src/agentClient.ts`, `src/upload.check.ts` | +223 −205 | How the page talks to the agent. A turn has a key and is read through `turnStream.ts` (361) |
| `src/sessionStore.ts` | +51 −3 | A conversation kept in the browser knows about a turn that is still running (361) |
| `src/main.tsx` | +21 −5 | The plugins are there before the page is drawn (134) |
| `vite.config.ts` | +4 −1 | The development server listens on its machine only (389) |
| `src/styles.css` | +897 −100 | Styles of the new parts, and of the chat on a phone (364) |
| `src/components/TopNav.tsx`, `src/components/TopNav.platform.tsx`, `src/uiVariant.ts` | +51 −87 | The bar has no tabs any more. One button shows and hides the panel at the left (146, 150) |
| `src/components/DemoPanel.tsx`, `src/components/ExampleEditor.tsx`, `src/userExamples.ts`, `src/userExamples.check.ts` | +184 −67 | Workflows that people share (367), and the tools that one needs (225) |
| `src/components/AccountBadge.tsx`, `src/auth.ts`, `src/auth.check.ts` | +44 −17 | "No access" became a way to ask for it (365) |
| `src/markdown.ts`, `src/markdown.check.ts` | +31 −2 | Code in an approval is shown as it is (363) |
| `src/toolPhrases.ts` | +41 −1 | Words for a tool call. The agent sends them now, and these are for an older one (322) |
| `src/contracts.ts` | +4 | A layer names its group and the tool that made it (219, 220) |
| `src/agentBrain.ts` | +0 −33 | The starter questions moved to `suggestions.ts` |
| `src/plugins/map/AgentMap.tsx`, `src/plugins/map/LeftPanel.tsx`, `src/plugins/map/layerLoad.ts`, `src/plugins/map/layerLoad.check.ts` | +88 −10 | Moved with the map (160) and changed: the map reopens where it was left (161), layers have groups (219), and layers of a turn arrive in their order (361) |
| `src/plugins/map/analysis.ts`, `src/mapFit.ts`, `src/plugins/map/palette.ts`, `src/plugins/map/palette.check.ts`, `src/plugins/map/routeGeometry.ts`, `src/plugins/map/routeGeometry.check.ts`, `src/plugins/map/toDeckLayer.ts` | +2 −16 | Moved (160). At most the path of an import changed |
| `src/codeRun.check.ts`, `src/components/foldTrace.check.ts`, `src/conversations.check.ts`, `src/files.check.ts`, `src/replay.check.ts`, `src/restore.check.ts` | +65 −12 | More cases in checks that were there |
| `package.json`, `README.md`, `.gitignore`, `scripts/check-hook-deps.mjs`, `scripts/replay-shots.ts` | +112 −19 | The new checks have their commands. No package was added or changed |

**Look at**

- What the page sends goes as it is, and leaves alone what somebody is writing (369).
- What does somebody see after a reload in the middle of a turn? `npm run browser:turns` plays it through.
- The page on a phone (364).

**Held by** `npm run check:shell`, `check:hooks`, `check:turnstream` and the others; `browser:turns`,
`browser:panels`, `browser:layerrules`, `browser:admin` in a real browser

### 1.4 Search, extraction, embeddings, the MCP server

29 files, 429 lines added, 114 removed.

Small changes in the parts that the agent uses.

```bash
git diff -M origin/dev...origin/dsh -- rag_pipeline extractors services MCP_server \
    embedding-server opengeodata_prototype smart-search metadata-extraction-server scripts/repro_macos_fork_crash.py scripts/graph_census.py ':!rag_pipeline/tests' \
    ':!rag_pipeline/qgis_*' ':!rag_pipeline/Dockerfile' ':!MCP_server/test_*' \
    ':!rag_pipeline/search/web_service.py' ':!rag_pipeline/search/web_keyless.py'
```

| File | Lines | What changed |
|---|---|---|
| `rag_pipeline/memory_module.py` | +48 −13 | The store of conversations. An edited message cuts the stored one as well (183). The owner check believes the gateway's own check of this conversation in this turn, and no other (G3b) |
| `rag_pipeline/search/web.py` | +61 −18 | Web search goes on to the next service when one fails (273), or through the gateway (290) |
| `rag_pipeline/search/web_fetch.py`, `rag_pipeline/search/agents.py`, `rag_pipeline/search/agent_kb.py` | +111 −20 | Page reads through the gateway (290), a time limit (88), unused code removed |
| `rag_pipeline/search/failures.py`, `rag_pipeline/search/keyword.py`, `rag_pipeline/search/neo4j.py`, `rag_pipeline/search/opengeodata.py`, `rag_pipeline/search/semantic.py`, `rag_pipeline/search/spatial.py` | +74 −11 | A search whose server failed says so, and is no longer the same as one that found nothing (403) |
| `extractors/geo_handles.py` | +26 −15 | Tables are saved as Parquet and no longer as pickles (371) |
| `extractors/open_access.py` | +37 −2 | Every open copy of a paper is tried, and its licence is kept (272, 272.1) |
| `extractors/emitters/skill_emitter.py` | +10 −5 | Writes the common format (113) |
| `extractors/__init__.py`, `MCP_server/tools/data_tools.py`, `extractors/data_extractor.py` | +8 −2 | The same limits on geodata formats as in the agent (373), and a call that xarray gives up (315) |
| `services/rs-embed-webapp/server.py`, `services/rs-embed-webapp/README.md` | +5 −1 | The embedding service opens no pickles (371) |
| `extractors/kb_db.py` | +1 −1 | A database that does not answer is given up after ten seconds (397) |
| `extractors/sources.py` | +32 −15 | The download under `staging.py`: a file appears when all of it is there, and has a limit (401) |
| `MCP_server/server.py`, `embedding-server/*` (2 files), `metadata-extraction-server/minio_webhook.py`, `opengeodata_prototype/opengeodata_server.py`, `smart-search/smart_search_server.py` | +13 −8 | Started by hand, each listens on its machine only (389) |
| `scripts/repro_macos_fork_crash.py`, `scripts/graph_census.py` | +3 −3 | Two lines for the same formats (373), and one of a message |

**Look at**

- `memory_module.assert_owner`: when does it believe the gateway? Only for this conversation, in this turn.

**Held by** `test_memory_ownership.py`, `test_gateway_storage.py`, `test_web_keyless.py`,
`test_no_peer_execs_stored_code.py`

**Still open**

- The embedding service's copy on its host is not in this repository. It needs the same line by hand (371).

### 1.5 How it is run

20 files, 1,123 lines added, 92 removed.

The gateway's services are in the compose file, and start only with `--profile gateway`. Without it the agent answers
the page itself, as before. What a release allows is one file, its profile (153, 365).

```bash
git diff -M origin/dev...origin/dsh -- docker-compose.yml rag_pipeline/Dockerfile requirements.txt .env.example \
    .dockerignore .gitignore .github deploy scripts/offline.sh scripts/count_network_attempts.c \
    scripts/run_agent_api_dev.sh ':!deploy/admin-frontend.Dockerfile'
```

| File | Lines | What changed |
|---|---|---|
| `docker-compose.yml` | +339 −10 | The gateway's services, each with its own secrets (G1 to G3d, 338). The agent's service no longer sets what a profile decides (365), and it keeps the log of conversations (135) |
| `deploy/profiles/*.json` (5 files) | +53 | What each release has and allows. `production` and `beta` are the two to read (365) |
| `rag_pipeline/Dockerfile` | +26 −2 | `git` for admin mode (168), the gateway's code (G1), 64 threads (361) |
| `deploy/gunicorn.conf.py` | +12 | After a restart, admin runs that it cut go on (346), and the log says what the knowledge base holds (397) |
| `deploy/update.py` | +157 | Replaces what runs without cutting a turn: pause, wait, start (380) |
| `deploy/backup.py` | +286 | Backs up the files and the database, and brings them back (395) |
| `.github/workflows/verify.yml`, `scripts/offline.sh`, `scripts/count_network_attempts.c` | +154 −10 | The checks on GitHub: every test folder, every check of the page, and a run fails when a test tried to reach another machine (390) |
| `scripts/run_agent_api_dev.sh` | +6 −1 | Starts a developer's agent on its machine only, in local mode (389) |
| `deploy/agent-watchdog.sh`, `deploy/install-watchdog.sh` | +7 −8 | Comments only |
| `.env.example` | +66 −61 | Settings that left (171, 372) and came (365, 370) |
| `requirements.txt` | +9 | `cryptography` (207) and `ipykernel` (210) |
| `.dockerignore`, `.gitignore` | +8 | The profiles go into the image (153). `gateway.env` is never committed |

**Look at**

- Which container has the Docker socket? With the gateway only `code-exec` has it, and `agent-api` has not.
- Is every port bound to `127.0.0.1`?
- `production.json`: is this what release 1.0 should allow?

**Held by** `test_deployment_contract.py`, `test_profiles.py`, `test_sandbox_offline.py`,
`test_compose_ports_loopback.py`, `test_gateway_own_secrets.py`

**Still open**

- The limits of a release (3 credits a day, 8 turns at once, 3 for one person, 2,000 MB of files) wait for a load test on
  staging. The program for it is there (365, 400).
- Nobody has set up a daily backup on the server (395).

### 1.6 Moved out of the way: the CLI agents

7 files, 28 lines added, 14 removed.

Two experiments that let a command-line agent write the code. They are kept for reference, and nothing imports them
(171). There is nothing to review but that.

```bash
git diff -M origin/dev...origin/dsh -- experiments 'agent_runtime/*_peer.py' 'Dockerfile.*' \
    tests/test_claude_peer.py tests/test_opencode_peer.py
```

Paths are in `experiments/cli_peers/`.

| File | Lines | What changed |
|---|---|---|
| all | +28 −14 | Moved to `experiments/cli_peers/`, with changed paths and a short README |

### 1.7 Tests that were there and changed

61 files, 2,453 lines added, 999 removed.

When a test changes together with the code, the question is whether it still holds what it held. These are the
reasons.

```bash
git diff -M origin/dev...origin/dsh --diff-filter=M -- rag_pipeline/tests tests 'MCP_server/test_*' \
    ':!rag_pipeline/tests/README.md'
```

Paths are in `rag_pipeline/tests/`, except those that start with `tests/` or `MCP_server/`.

| File | Lines | What changed |
|---|---|---|
| `test_qgis_headless_tools.py`, `test_output_overwrite_scope.py`, `test_layer_identity_by_inputs.py`, `test_fork_safe.py` | +413 −400 | **QGIS runs in a container (370).** The tests have a stand-in for QGIS and look at what goes in and what comes out |
| `test_path_and_id_scope.py`, `test_input_staging_names.py`, `test_analysis_aggregate_tools.py`, `test_analysis_overlay_tools.py`, `test_read_by_name_scope.py`, `test_file_id_named_in_code.py`, `test_filename_named_in_code.py`, `test_turn_efficiency.py` | +72 −120 | **A tool opens stored files only (372).** The tests store their files first. Cases of files outside the store are now refusals, or gone |
| `test_supervisor_knows_its_peers.py`, `test_tool_set_gaps.py`, `test_admin_boundary.py`, `test_kb_ablation.py`, `test_method_library_tools.py`, `test_staging.py`, `test_evidence_consumers.py`, `test_capabilities.py`, `test_capability_agent.py` | +319 −330 | **The tools come from the registry (107, 171, 198, 202).** What used to read the source's text asks the registry |
| `test_supervisor_graph.py`, `test_action_ledger.py`, `test_audit_sees.py`, `test_trace_messages.py` | +141 −35 | **The nodes are functions of their own (196).** The tests look at the new place, and `test_action_ledger.py` has new cases (339) |
| `test_validation_switch.py`, `test_session_memory.py`, `test_user_examples.py`, `test_code_execution.py`, `test_chat_only_mode.py`, `test_no_peer_execs_stored_code.py`, `test_declared_dependencies.py`, `test_apidocs_spec.py`, `tests/test_gis_harness.py`, `MCP_server/test_spatial_analysis_tools.py` | +583 −90 | **Changed on purpose.** Rules always check (344). Every finished turn is remembered (363). Sharing goes by one rule (367). Only ready-made packages are installed (368). The map's plugin sends the layers (138). No pickles (371). A file is downloaded before it is opened (373). The page about the API is compared with the code (378). The harness reads both loops (336) |
| `test_untraceable_figures.py` | +31 | A number in `sleep(…)` is a time (326) |
| `conftest.py`, `test_agent_kb_backend_visibility.py`, `test_agent_kb_fetch_follows_db.py`, `test_demo_mode.py`, `test_peer_failure_superseded.py`, `test_retrieval_window.py`, `test_turn_survives_a_peer_failure.py`, `test_compose_ports_loopback.py`, `test_agent_runtime_contract.py`, `test_agent_skills.py`, `test_answer_link_sanitation.py`, `test_api_auth.py`, `test_clarify_harness.py`, `test_code_bridge.py`, `test_code_watch.py`, `test_conversation_delete.py`, `test_deployment_contract.py`, `test_llm_request_timeout.py`, `test_map_layer_identity.py`, `test_memory_ownership.py`, `test_one_layer_per_source.py`, `test_session_snapshot.py`, `test_shared_pca_basis.py`, `test_snapshot_mapping.py`, `test_terrain_derivative_and_inundation.py` | +894 −24 | **Only new cases,** and stand-ins that know a new argument |

**Look at**

- Is there a case that is gone and that nothing holds any more?

## Part 2. New: what holds keys, runs code or reaches outside

A fault here can cost more than a wrong answer: somebody else's data, a key, a machine. So read the code for what it
must never do.

### 2.1 The gateway's front

17 files, 3,203 lines added.

A server between the page and the agent. It signs people in, decides what a request may ask for, passes the turn on,
checks the answer against what it saw itself, and stores the record. The agent behind it needs no secret. It is off
unless a deployment starts it (G3a to G3d).

```bash
git diff -M origin/dev...origin/dsh -- gateway/__init__.py 'gateway/*.py' gateway/front api/internal_routes.py \
    agent_runtime/pushed_memory.py 'docker-compose.gateway*.yml' ':!gateway/model_proxy' ':!gateway/search_proxy' \
    ':!gateway/fetch_proxy' ':!gateway/egress' ':!gateway/code_exec'
```

Paths are in `gateway/`, except those that start with `api/`, `agent_runtime/` or `docker-compose`.

| File | Lines | What it is |
|---|---|---|
| `front/server.py` | +695 | The server itself. Read `chat_stream` first, then `forward` |
| `signin.py` | +213 | Who the caller is. Moved here from `api/server.py`, unchanged (G3e) |
| `request_contract.py` | +385 | What a request means. Moved in the same way (G3e) |
| `api/internal_routes.py` | +313 | The agent's side: the route that the front calls, and whom it believes |
| `agent_runtime/pushed_memory.py` | +103 | The history that the front brings into a turn, and the record that it takes out (G3b) |
| `turn_jobs.py` | +383 | A turn that its page can leave and come back to, with the gateway and without it (361) |
| `pause.py` | +107 | Before an update, new questions are refused and the turns under way are waited for (380) |
| `turns.py` | +78 | Which person each turn belongs to, for the proxies of section 2.2 |
| `checks.py` | +295 | What the front finds wrong in an answer from its own records (G3c, 286) |
| `own_secrets.py` | +95 | Starts each service with its own secrets and none of the others' (338) |
| `hub_tokens.py` | +71 | A person's JupyterHub token, good for one hour (362) |
| `agent_pool.py` | +372 | An agent for each person, off by default (277). It is always told what the deployment does not allow (379) |
| `docker-compose.gateway*.yml` (2 files) | +72 | The agent without the model keys and the Docker socket, and then without any secret |
| `__init__.py`, `front/__init__.py`, `front/__main__.py` | +21 | What the package is, and how it starts |

**Look at**

- The agent believes who is asking only from the front: `api/internal_routes.py` compares the token before it reads
  any header. Is there another place that reads one?
- `_without_sign_in` takes the platform's cookies out of what goes to the agent, and `_AGENT_COOKIES` lists what
  stays.
- `decide_turn`: may a request ask for something that only the front may decide?
- `write_record` stores a turn only in the conversation that the front loaded and whose owner it checked (341).
- `turn_jobs.py`: who may read a turn's events, and how many can read at once?

**Held by** `test_gateway_front.py`, `test_gateway_secrets.py`, `test_gateway_storage.py`,
`test_gateway_turn_jobs.py`, `test_gateway_rewind.py`, `test_gateway_own_secrets.py`, `test_gateway_move.py`

**Still open**

- A restart of the front or of the agent ends the turns under way, and their pages say so (361).
- The agents of the pool share all folders, so the pool alone separates nobody's files (277).

### 2.2 The gateway's three proxies

17 files, 1,893 lines added.

They hold the keys and make the calls: to models, to the search cluster, and to public websites. Each writes down what
it did.

```bash
git diff -M origin/dev...origin/dsh -- gateway/model_proxy gateway/search_proxy gateway/fetch_proxy \
    agent_runtime/model_proxy.py rag_pipeline/search/web_service.py
```

Paths are in `gateway/`, except those that start with `agent_runtime/` or `rag_pipeline/`.

| File | Lines | What it is |
|---|---|---|
| `model_proxy/server.py` | +390 | A model call: token, then key, model, deadline and daily limit, then the provider (G1) |
| `model_proxy/policy.py` | +112 | Which models a call may use, and what is sent |
| `model_proxy/meter.py` | +155 | What a call cost, and whom to charge |
| `model_proxy/records.py`, `model_proxy/upstreams.py`, `model_proxy/__init__.py`, `model_proxy/__main__.py` | +184 | The record of each call, and where each provider is |
| `agent_runtime/model_proxy.py` | +267 | The agent's side. A refusal ends the turn |
| `search_proxy/policy.py` | +129 | What the agent may ask the search cluster: reads of the knowledge base's indices, by name (G3d) |
| `search_proxy/server.py`, `search_proxy/__init__.py`, `search_proxy/__main__.py` | +139 | The search proxy itself |
| `fetch_proxy/server.py`, `fetch_proxy/records.py`, `fetch_proxy/__init__.py`, `fetch_proxy/__main__.py` | +416 | Downloads, web searches and page reads, and their record (284, 290) |
| `rag_pipeline/search/web_service.py` | +101 | The agent's side of web searches and page reads (290) |

**Look at**

- Does any of the three write a key into a log, a record or an answer?
- `search_proxy/policy.py`: is there a search that reads an index it should not? One index can be asked for inside a
  search of another.
- The search proxy asks nobody for a token, so its port must stay inside the compose network.
- The fetch proxy uses the rule for addresses in `public_data_tools.py`, and asks it again after each redirect.

**Held by** `test_model_proxy.py`, `test_gateway_secrets.py`, `test_gateway_fetch_proxy.py`,
`test_gateway_web_proxy.py`

**Still open**

- Calls to Anthropic do not go through the model proxy (G1).

### 2.3 Where code runs

17 files, 5,075 lines added, 684 removed.

Code that a model or a user wrote runs in containers without a network, on copies of its files. So does QGIS. The
service that starts them takes names of folders, never a command.

```bash
git diff -M origin/dev...origin/dsh -- agent_runtime/code_execution.py gateway/code_exec sandbox \
    agent_runtime/live_kernels.py agent_runtime/kernel_bridge.py 'agent_runtime/sandboxed_*.py' \
    agent_runtime/view_check.py 'rag_pipeline/qgis_*' agent_runtime/gdal_formats.py
```

Paths are in `agent_runtime/`, except those that start with `gateway/`, `sandbox/` or `rag_pipeline/`.

| File | Lines | What it is |
|---|---|---|
| `code_execution.py` | +768 −80 | A run: what is copied in and out, and the command that starts the container. New: links that lead out of a folder are dropped (352), the service may start the container (G2), and only ready-made packages are installed (368), a run that writes or prints too much is stopped (393) |
| `gateway/code_exec/server.py` | +601 | The service. The only one with the Docker socket. It builds each command itself (G2, 342, 345, 353) |
| `gateway/code_exec/records.py`, `gateway/code_exec/__init__.py`, `gateway/code_exec/__main__.py` | +93 | Which runs a turn started (G3c) |
| `live_kernels.py`, `kernel_bridge.py` | +991 | The live kernel of a notebook, in a copy of the conversation's folder (210, 360). Each person has two, and whoever loses one hears why (396). Its state is on the page (325) |
| `sandboxed_plugins.py` | +1,029 | A tool that a user wrote: its package, its tests, its runs (121, 254) |
| `sandboxed_hooks.py` | +177 | A guard or a check that a user wrote (123) |
| `view_check.py`, `sandbox/viewcheck.Dockerfile` | +387 | A page that a user made is opened in a browser without a network first (208) |
| `rag_pipeline/qgis_job.py` | +305 | One call of a QGIS tool: what goes into its folder, and what comes out (370) |
| `rag_pipeline/qgis_headless_tools.py`, `rag_pipeline/qgis_pyqgis_worker.py` | +532 −604 | The QGIS tools, and what runs beside QGIS |
| `rag_pipeline/qgis_basemap.py` | +119 | The map tiles under a QGIS map, fetched before QGIS starts |
| `gdal_formats.py` | +66 | The formats that the agent's own process opens. One that names other files is left out (373) |
| `sandbox/Dockerfile` | +7 | IPython's kernel for notebooks (210) |

**Look at**

- Each `docker run`: `--network none`, a root that is read-only, no capabilities, and which folders it gets.
  `test_sandbox_offline.py` holds the first for every kind of run and every release.
- `_inside`, `_work` and `_only_checked` in the service: can a caller name a folder outside the work folder?
- `_copy_tree` and `drop_links`: does the host ever follow a link that code in a container made?
- `qgis_job.py`: does a path that the model wrote reach QGIS in another way than through `place`?

**Held by** `test_sandbox_*.py`, `test_code_execution.py`, `test_gateway_egress.py`, `test_sandboxed_plugins.py`,
`test_sandboxed_hooks.py`, `test_view_check.py`, `test_qgis_*.py`

**Still open**

- A second wall around the containers (gVisor) is built for those with a network, and was not tried on the deployment
  (299).
- Each file is copied into a call of a QGIS tool, however large it is (370).

### 2.4 A network for code (off in every release)

13 files, 2,205 lines added.

A proxy through which a user's code could reach chosen hosts. It was decided on 22 December 2026 that code with a
network runs on the user's JupyterHub only (368), so no release switches this on. It can be read last. What matters
now is that it stays off.

```bash
git diff -M origin/dev...origin/dsh -- gateway/egress agent_runtime/compute_env.py agent_runtime/user_packages.py \
    api/compute_env_routes.py
```

Paths are in `gateway/egress/`, except those that start with `agent_runtime/` or `api/`.

| File | Lines | What it is |
|---|---|---|
| `policy.py` | +512 | The proxy's rules, and the network arguments of a run (G2) |
| `keys.py` | +206 | Users' keys, sealed, and added to requests by the proxy (294) |
| `log.py`, `__init__.py` | +154 | What a run fetched, read from the proxy's log |
| `image/*` (6 files) | +377 | The proxy's container and its five small programs |
| `agent_runtime/compute_env.py`, `api/compute_env_routes.py` | +560 | Each user's own level and hosts (124, G2.1) |
| `agent_runtime/user_packages.py` | +396 | Each user's own packages, built once (295) |

**Look at**

- Is there a way to switch it on without the profile saying so?

**Held by** `test_sandbox_offline.py`, `test_gateway_egress.py`, `test_egress_*.py`, `test_compute_env.py`,
`test_user_packages.py`

### 2.5 The user's JupyterHub

17 files, 4,514 lines added.

The one place where code of a conversation may use a network: the user's own account on the platform's JupyterHub,
under their own name. Planned for release 1.2, and not part of `production` until then.

```bash
git diff -M origin/dev...origin/dsh -- agent_runtime/plugins/packages/platform_jupyter \
    agent_runtime/plugins/packages/auto_approve scripts/local_jupyterhub gis_harness/hub_live_check.py
```

Paths are in `agent_runtime/plugins/packages/platform_jupyter/`, except those that start with `agent_runtime/`, `scripts/` or `gis_harness/`.

| File | Lines | What it is |
|---|---|---|
| `hub_auth.py` | +191 | How the agent gets a token for this person, and nobody else (193.7, 362) |
| `__init__.py` | +739 | The tools, and what each asks before it runs. Read `_before_tool` first |
| `hub_run.py` | +186 | Code of the conversation on the hub (193.9). The user approves each run |
| `hub_project.py` | +376 | Files and commands in a project folder on the hub, with a copy kept before each change (193.8) |
| `hub.py`, `hub_files.py` | +813 | The hub's interface, and its files (193.4, 193.6) |
| `hub_kernel.py`, `hub_conda.py` | +472 | A notebook's kernel on the hub (193.3), and an environment for it (193.10) |
| `hub_plugins.py` | +148 | A user's own tool on their hub (193.11) |
| `agent_runtime/plugins/packages/auto_approve/*` (4 files) | +1,290 | Approves some hub commands for the user, who has to switch it on (329, 331). `classify.py` decides which, and `code_check.py` which program may run unasked (332) |
| `scripts/local_jupyterhub/*` (3 files), `gis_harness/hub_live_check.py` | +299 | A hub on your own machine, and a check that runs the tools against a real one (281) |

**Look at**

- Can one person's token reach another's server? `hub_auth.py` is the only place that hands one out.
- Does the question show all that will run? What is not shown was not approved (363).
- `classify.py`: is there a command that it takes for reading only, and that writes?

**Held by** `plugin_packages/platform_jupyter/` and `plugin_packages/auto_approve/` among the tests, and
`test_gateway_hub.py`

**Still open**

- It was tried against a local JupyterHub of the platform's version, not yet against the platform's own (362).
- After two hours, or a restart of the front, a long turn loses its access to the hub (362).

### 2.6 The tests of Part 2

56 files, 15,023 lines added.

Read each beside its section. The names say which: `test_gateway_*`, `test_sandbox*`, `test_egress_*`, `*qgis*`.

```bash
git diff -M origin/dev...origin/dsh --diff-filter=A -- 'rag_pipeline/tests/test_gateway_*' \
    'rag_pipeline/tests/test_sandbox*' 'rag_pipeline/tests/test_egress_*' rag_pipeline/tests/test_model_proxy.py \
    rag_pipeline/tests/test_view_check.py rag_pipeline/tests/test_compute_env.py \
    rag_pipeline/tests/test_user_packages.py rag_pipeline/tests/test_plugin_network.py \
    'rag_pipeline/tests/*qgis*' rag_pipeline/tests/plugin_packages/platform_jupyter \
    rag_pipeline/tests/plugin_packages/auto_approve \
    rag_pipeline/tests/plugin_packages/notebook/test_live_kernel.py \
    rag_pipeline/tests/plugin_packages/notebook/test_live_kernel_docker.py tests/test_hub_live_check.py
```

Paths are in `rag_pipeline/tests/`, except those that start with `tests/`.

| File | Lines | What it is |
|---|---|---|
| `test_gateway_*.py` (15 files), `test_model_proxy.py` | +5,186 | Sections 2.1 and 2.2: the gateway, against stand-ins for the agent and the providers |
| `test_sandbox*.py` (10 files), `test_view_check.py`, `*qgis*` (6 files), `plugin_packages/notebook/test_live_kernel*.py` (2 files) | +4,547 | Section 2.3: where code runs |
| `test_egress_*.py` (2 files), `test_compute_env.py`, `test_user_packages.py`, `test_plugin_network.py` | +1,094 | Section 2.4: a network for code |
| `plugin_packages/platform_jupyter/*` (12 files), `plugin_packages/auto_approve/*` (4 files), `tests/test_hub_live_check.py` | +4,196 | Section 2.5: the JupyterHub |

## Part 3. New: admin mode

An admin asks for a change to this repository, an agent writes it, the change is graded, tried and proposed as a pull
request. The agent that writes is not trusted, and neither is what it wrote. The grade has to come from outside of
what the change can touch.

### 3.1 The server's side

18 files, 9,050 lines added.

Start with the gate. Everything else may fail; the gate may not pass what it should not.

```bash
git diff -M origin/dev...origin/dsh -- 'agent_runtime/admin_*' ':!agent_runtime/admin_boundary_tools.py' agent_runtime/github_link.py \
    agent_runtime/runaway_reply.py api/admin_routes.py deploy/admin-frontend.Dockerfile
```

Paths are in `agent_runtime/`, except those that start with `deploy/` or `api/`.

| File | Lines | What it is |
|---|---|---|
| `admin_gate.py` | +2,201 | **The grade.** Which files a change may touch (`PROTECTED`, `HELD`), the tests of the version before the change, and what a new plugin's code may reach (133, 189, 213, 319) |
| `admin_run.py` | +1,412 | A run from the request to the pull request, and how it goes on after a restart (168, 346) |
| `admin_engine.py` | +1,285 | The agent that writes the change, and its tools (173) |
| `admin_containers.py` | +340 | The containers that grade and try a change (353) |
| `admin_try.py`, `admin_try_boot.py`, `admin_page_build.mjs` | +688 | The changed agent, started so that the admin can use it (345, 349) |
| `admin_door.py` | +249 | The one way out that a tried change has. It holds the keys, and the change does not (345) |
| `admin_browser.py`, `admin_browser_run.py` | +491 | A browser that opens the changed page (350), and takes its pictures (408) |
| `admin_frontend.py`, `deploy/admin-frontend.Dockerfile` | +441 | The grade of a change to the page (214) |
| `admin_pull.py` | +374 | The pull request, and how a change goes on after it is open (357) |
| `github_link.py` | +360 | Each admin's own GitHub account (207) |
| `admin_ask.py` | +529 | What the agent asks the changed agent, the changed page, a model that sees pictures, and the admin (348, 350, 408) |
| `admin_files.py` | +149 | Files that the admin attaches. They go into a change only when the agent copies them there (358) |
| `runaway_reply.py` | +242 | A model's reply that repeats itself without end is stopped (305) |
| `api/admin_routes.py` | +289 | The routes, for admins only |

**Look at**

- `PROTECTED`: is every file on it that grades, guards or deploys?
- Do the tests that grade a change come from the version before it, with their helpers and settings?
- `admin_try.py`: what does a tried change get in its environment? It has to be nothing worth taking.
- What people write on GitHub never goes to the agent by itself, only when the admin quotes it.
- Nothing here merges or approves a pull request.

**Held by** `test_admin_gate*.py` (four files), `test_admin_run*.py`, `test_admin_try.py`, `test_admin_containers.py`,
`test_admin_pull.py`, `test_admin_ask.py`, `test_admin_browser.py`, `test_admin_looks.py`, `test_github_link.py`

**Still open**

- How often a run succeeds with the real model is not measured yet (351). Three designed tasks passed once each (317).
- The gate reads code for what it reaches. Code that was written to hide it, or that behaves differently in a test, is
  for a person's review (319).
- No GitHub App is registered yet, so no real pull request was opened by an admin (359).

### 3.2 The page

22 files, 3,026 lines added.

A change is shown as a conversation, with what it came to beside it (347). A changed page is shown in a frame that has
no access to the admin's own session (349).

```bash
git diff -M origin/dev...origin/dsh --diff-filter=A -- map-ui-prototype/src/plugins/admin \
    'map-ui-prototype/src/try*' map-ui-prototype/src/components/TryStrip.tsx
```

Paths are in `map-ui-prototype/src/`.

| File | Lines | What it is |
|---|---|---|
| `tryFrame.ts` | +243 | The frame that holds a page nobody has reviewed. The one file here that guards something |
| `tryPage.tsx`, `tryRun.ts`, `tryRun.check.ts`, `components/TryStrip.tsx`, `plugins/admin/TryView.tsx` | +353 | Trying a change from the page (345, 349) |
| `plugins/admin/standing.ts`, `plugins/admin/timeline.ts`, `plugins/admin/timeline.check.ts` | +1,033 | What the page says about a change, without any drawing. `npm run check:admin` holds it |
| `plugins/admin/People.tsx`, `plugins/admin/access.ts` | +188 | Who may use the agent, and who asked to (365) |
| `plugins/admin/*` (11 files) | +1,209 | The section, the conversation, its steps and views, the routes, the GitHub account |

**Look at**

- `tryFrame.ts` must never have `allow-same-origin`.

**Held by** `npm run check:admin`, `check:try`, `test_admin_page.py`, `test_admin_browser.py`

### 3.3 Its tests and measurements

23 files, 9,231 lines added.

```bash
git diff -M origin/dev...origin/dsh --diff-filter=A -- 'rag_pipeline/tests/test_admin_*' \
    rag_pipeline/tests/test_github_link.py rag_pipeline/tests/test_runaway_reply.py 'gis_harness/admin_*' \
    'tests/test_admin_*'
```

Paths are in `rag_pipeline/tests/`, except those that start with `gis_harness/` or `tests/`.

| File | Lines | What it is |
|---|---|---|
| `test_admin_*.py` (17 files), `test_github_link.py`, `test_runaway_reply.py` | +7,749 | One file for each part, named after it |
| `gis_harness/admin_*.py` (2 files), `tests/test_admin_*.py` (2 files) | +1,482 | Measures how often a run succeeds: designed tasks, and past stages done again (215, 216, 351) |

## Part 4. New: everything else

New files where a fault gives a wrong answer or a broken page, and seldom more. Where it could be more, the section
says so. What Part 1 changed uses most of them, so you will have met their names there.

### 4.1 Plugins

34 files, 8,428 lines added.

A plugin is a set of tools with all that belongs to them: when they are offered, what is said about them, what is
checked before and after a call. A plugin in this repository runs in the agent. A user's own runs in the sandbox only
(section 2.3).

```bash
git diff -M origin/dev...origin/dsh -- agent_runtime/plugins ':!agent_runtime/plugins/packages/platform_jupyter' \
    ':!agent_runtime/plugins/packages/auto_approve' agent_runtime/tool_limits.py agent_runtime/tool_phrases.py agent_runtime/tool_check.py \
    agent_runtime/tool_schema.py agent_runtime/panel_run.py agent_runtime/plugin_prefs.py \
    agent_runtime/request_errors.py api/plugin_prefs_routes.py
```

Paths are in `agent_runtime/`, except those that start with `api/`.

| File | Lines | What it is |
|---|---|---|
| `plugins/manifest.py`, `plugins/hookspecs.py`, `plugins/context.py` | +803 | What a plugin is, and the points where it takes part in a turn (107, 137 to 144) |
| `plugins/host.py` | +665 | The registry. It resolves the tools and asks the guards. When a guard fails, the call is refused |
| `plugins/builtin.py`, `plugins/builtin_phrases.py` | +1,102 | The plugins for the tools that were there before (107, 322) |
| `plugins/packages/*` (16 files) | +3,227 | Plugins in folders of their own: the map (138), notebooks (192, 210) and eight small ones (131) |
| `plugins/profile.py` | +375 | What a release has, and its rules (153, 365) |
| `plugins/catalog.py`, `plugins/local.py`, `plugins/__init__.py` | +408 | The list for people (110, 369), and plugins of a machine's owner (233) |
| `tool_limits.py`, `tool_phrases.py`, `tool_schema.py`, `request_errors.py` | +751 | Time limits (141), words for a call (322), shorter descriptions, a failed model request (142) |
| `tool_check.py` | +441 | A command that calls every tool once on a server (405) |
| `plugin_prefs.py`, `api/plugin_prefs_routes.py`, `panel_run.py` | +656 | What a user switched off (125, 185), and a button that runs a tool (187) |

**Look at**

- `host.before_tool`: the strictest answer counts, and a guard that fails denies.
- Does a plugin that is off leave anything behind, such as words in the instructions?

**Held by** `test_plugins.py`, `test_plugin_attach_points.py`, `test_builtin_plugins.py`, `test_core_boundary.py`,
`test_profiles.py`, `test_panel_run.py`

### 4.2 The loop and what a conversation keeps

12 files, 4,934 lines added.

The one loop itself, the client that calls the model, and the files that hold a conversation's state.

```bash
git diff -M origin/dev...origin/dsh -- agent_runtime/single_loop.py agent_runtime/code_loop.py \
    'agent_runtime/model_client*.py' agent_runtime/conversation_log.py agent_runtime/rewind.py \
    agent_runtime/ask_user.py agent_runtime/rules.py api/rules_routes.py agent_runtime/subagents.py \
    agent_runtime/map_control.py agent_runtime/answer_checks.py
```

Paths are in `agent_runtime/`, except those that start with `api/`.

| File | Lines | What it is |
|---|---|---|
| `single_loop.py` | +635 | How a turn's loop is put together: tools, instructions, history (109, 167) |
| `code_loop.py` | +1,330 | The loop: ask the model, make its calls, again (94, 98, 103) |
| `model_client*.py` (2 files) | +960 | The agent's own client for models (88). Used where `AGENT_MODEL_CLIENT=own` |
| `conversation_log.py` | +399 | A conversation's log on disk. A failed write never ends a turn (135) |
| `rewind.py` | +202 | Going back to an earlier message (183) |
| `ask_user.py` | +337 | A question to the user, and an approval of one exact call (108, 363) |
| `rules.py`, `api/rules_routes.py` | +371 | Rules written as data: ask before a call, or refuse it (119) |
| `map_control.py` | +363 | The agent changes layers that are on the map (117) |
| `answer_checks.py` | +92 | What counts as a claim about the map. Moved out of `graph.py`, unchanged (G3e) |
| `subagents.py` | +245 | A helper with fewer tools. Off in every release (120) |

**Look at**

- What is approved is what runs: `ask_user.approved` and the first call of `code_loop.py`.
- Is each piece of a conversation's state cut back when an earlier message is edited?

**Held by** `test_single_loop.py`, `test_code_loop.py`, `test_conversation_log.py`, `test_rewind.py`, `test_rules.py`,
`test_model_client.py`

**Still open**

- A process that is killed in a turn loses that turn (135).

### 4.3 What people make and share

46 files, 6,193 lines added, 18 removed.

Skills, tools, subagents and workflows that users make. Everyone sees only the version that a moderator approved
(367). In release 1.0 only admins and people they name make them, and sharing is off (365).

```bash
git diff -M origin/dev...origin/dsh -- agent_runtime/access.py agent_runtime/catalogue.py \
    agent_runtime/user_skills.py agent_runtime/skill_sources.py agent_runtime/create_mode.py \
    agent_runtime/plugin_check.py agent_runtime/plugin_sources.py agent_runtime/paper_sources.py \
    api/access_routes.py api/catalogue_routes.py api/skill_routes.py skills .agents examples
```

Paths are in `agent_runtime/`, except those that start with `api/`, `skills/`, `.agents/` or `examples/`.

| File | Lines | What it is |
|---|---|---|
| `access.py`, `api/access_routes.py` | +272 | Who may use the agent, make, share and approve (365), and only where people sign in (379) |
| `catalogue.py`, `api/catalogue_routes.py` | +709 | The rule for sharing, the same for all four kinds (367) |
| `user_skills.py`, `api/skill_routes.py` | +1,862 | The store of what users made and installed (115) |
| `create_mode.py`, `plugin_check.py` | +1,118 | The agent writes a tool for its user (122), and the store's checks as a command (228) |
| `skill_sources.py`, `plugin_sources.py`, `paper_sources.py` | +1,085 | Taking a skill or a method from GitHub (116, 128) or a paper (235) |
| `skills/*` (23 files), `.agents/*` | +977 −18 | The guide that the agent reads when it writes a tool (132), and the older skills in the common format |
| `examples/*` (11 files) | +170 | A tool, a guard and a method, as examples and for the tests |

**Look at**

- `catalogue.shown`: can somebody see a version that nobody approved?
- Who reported something is told to nobody.

**Held by** `test_access.py`, `test_catalogue.py`, `test_user_skills.py`, `test_create_mode.py`,
`test_create_mode_guide.py`, `test_plugin_sources.py`

**Still open**

- A shared item is not on the platform's own pages yet; that needs the platform team (367).

### 4.4 The page's new files

114 files, 18,257 lines added.

The shell, and the page's plugins in `src/plugins/`. The one for admin mode is in section 3.2.

```bash
git diff -M origin/dev...origin/dsh --diff-filter=A -- map-ui-prototype ':!map-ui-prototype/src/plugins/admin' \
    ':!map-ui-prototype/src/try*' ':!map-ui-prototype/src/components/TryStrip.tsx'
```

Paths are in `map-ui-prototype/`.

| File | Lines | What it is |
|---|---|---|
| `src/shell/*` (10 files) | +858 | The shell: named places, tabs, and what a plugin may do (134, 209) |
| `src/turnStream*.ts` (2 files) | +356 | Reads a turn from any point, also after a reload (361) |
| `src/plugins/views/*` (5 files) | +457 | A page that a user made, in two frames. `bridge.ts` decides what it may ask for (139). Read this one |
| `src/plugins/map/*` (16 files) | +1,632 | The map as a plugin (134) |
| `src/plugins/notebook/*` (11 files) | +2,268 | Notebooks beside the chat (192, 210), and the files on the hub (193.4) |
| `src/panels*.ts` (2 files), `src/panelRun.ts`, `src/components/DeclaredPanel.tsx` | +647 | The panel that a plugin declares, drawn by the page (118), and its buttons (187) |
| `src/plugins/tools/*`, `src/components/Plugin*.tsx` (2 files), `src/components/Skills*.tsx`, `src/components/Rules*.tsx`, `src/components/ComputeEnv*.tsx`, `src/components/Item*.tsx` (2 files), `src/components/DiffLines.tsx`, `src/skills*.ts` (2 files), `src/rules.ts`, `src/computeEnv*.ts` (2 files), `src/tool*.ts` (5 files) | +2,788 | The Tools section: switches, settings, skills, rules (115 to 126, 193.12) |
| `src/catalogue*.ts` (2 files), `src/components/Catalogue*.tsx`, `src/components/Review*.tsx` (2 files), `src/components/ReasonButton.tsx`, `src/components/reviewQueue.ts` | +611 | What people share, and the moderators' queue (367) |
| `src/plugins/*` (15 files) | +1,363 | The small ones: create mode (122), workflows, auto approval (329), notifications (330), map buttons (221), the hub's files and code on the hub (193.5, 193.9), satellite embeddings |
| `scripts/*` (8 files) | +1,055 | The checks in a real browser, and the one that keeps plugins out of the shell |
| `package-lock.json` | +5,100 | Written by npm: the versions that the page is built from (388). Not to be read |
| `src/*` (16 files) | +1,122 | Parts of the chat: the list of chats (146), files that wait (178), a question's buttons (108), editing a message (183), asking for access (365) |

**Look at**

- `views/bridge.ts` and the frames around it: that page is written by somebody else, and must reach nothing.

**Held by** `npm run check:shell`, `check:tabs`, `check:views`, `check:turnstream`

### 4.5 Measurements and a comparison

42 files, 5,389 lines added, 36 removed.

Nothing of it runs in a deployment.

```bash
git diff -M origin/dev...origin/dsh -- rag_pipeline/search/web_keyless.py gis_harness dsh_proof \
    ':!gis_harness/admin_*' ':!gis_harness/hub_live_check.py'
```

| File | Lines | What it is |
|---|---|---|
| `rag_pipeline/search/web_keyless.py` | +247 | This one does run: web searches through services that need no key (273) |
| `gis_harness/*` (22 files) | +2,654 −36 | Drivers that measure the agent on designed tasks (156, 236, 249, 279) |
| `dsh_proof/*` (18 files) | +2,167 | A comparison with DeepSeek Harness (99 to 105). Can be skipped |
| `gis_harness/load_test.py` | +321 | Many people asking at once, as the page does: who got an answer, how long they waited, what it cost (400) |

### 4.6 The other new tests

143 files, 25,370 lines added.

One file for each new part, and its first lines say what it holds.

```bash
git diff -M origin/dev...origin/dsh --diff-filter=A -- rag_pipeline/tests tests \
    ':!rag_pipeline/tests/test_gateway_*' ':!rag_pipeline/tests/test_sandbox*' \
    ':!rag_pipeline/tests/test_egress_*' ':!rag_pipeline/tests/test_model_proxy.py' \
    ':!rag_pipeline/tests/test_view_check.py' ':!rag_pipeline/tests/test_compute_env.py' \
    ':!rag_pipeline/tests/test_user_packages.py' ':!rag_pipeline/tests/test_plugin_network.py' \
    ':!rag_pipeline/tests/*qgis*' ':!rag_pipeline/tests/plugin_packages/platform_jupyter' \
    ':!rag_pipeline/tests/plugin_packages/auto_approve' \
    ':!rag_pipeline/tests/plugin_packages/notebook/test_live_kernel.py' \
    ':!rag_pipeline/tests/plugin_packages/notebook/test_live_kernel_docker.py' ':!tests/test_hub_live_check.py' \
    ':!rag_pipeline/tests/test_admin_*' ':!rag_pipeline/tests/test_github_link.py' \
    ':!rag_pipeline/tests/test_runaway_reply.py' ':!tests/test_admin_*'
```

Paths are in `rag_pipeline/tests/`, except those that start with `tests/`.

| File | Lines | What it is |
|---|---|---|
| `test_single_loop*.py` (3 files), `test_code_loop.py`, `test_conversation_log.py`, `test_rewind.py`, `test_model_client.py`, `test_ask_user.py`, `test_rules.py`, `test_subagents.py`, `test_map_control.py`, `test_step_context.py`, `test_request_errors.py`, `test_restrict.py`, `test_result_notes.py`, `test_persona_slots.py`, `data/persona_725e917/*` (3 files) | +5,011 | Section 4.2: the loop, and where plugins take part in it |
| `plugin_packages/*` (29 files), `test_plugin*.py` (12 files), `test_panel*.py` (7 files), `test_tool_flags*.py`, `test_tool_limits.py`, `test_tool_phrases.py`, `test_*plugin*.py` (17 files), `test_profiles.py`, `test_dev_profile.py`, `test_core_boundary.py`, `test_layer_rules.py`, `test_map_buttons.py`, `test_market_builtins.py`, `test_upload_fields.py`, `test_request_fields.py` | +8,676 | Section 4.1: plugins |
| `test_access.py`, `test_catalogue.py`, `moderation.py`, `test_user_*.py` (2 files), `test_create_mode*.py` (2 files), `test_draft_card_whole.py`, `test_skill*.py` (3 files), `test_subagent_definitions.py`, `test_paper_sources.py`, `data/view_case_study_page.html` | +4,052 | Section 4.3: what people make and share |
| `test_dsh_proof.py`, `test_kb_turns.py`, `tests/*` (5 files) | +1,427 | Section 4.5: the measurements |
| `test_feature_pairs.py`, `test_zone_sweeps.py`, `test_zones_keep_their_pixels.py`, `test_large_*.py` (3 files), `test_scratch_folders.py`, `test_what_a_person_may_keep.py` | +2,513 | Section 4.8: large jobs |
| `test_deploy_*.py` (2 files), `test_load_test.py`, `test_user_guide.py`, `test_agent_kb_says_what_to_do.py`, `test_a_failed_model_in_words.py` | +920 | Updates and backups (380, 395), the load test (400), the guide (399), and what the agent says when something is missing or fails (394, 397) |
| the others (25 files) | +2,771 | Part 1: the agent, its tools, the server and web search |

### 4.7 Documents

21 files, 26,667 lines added, 475 removed.

```bash
git diff -M origin/dev...origin/dsh -- docs AGENTS.md README.md rag_pipeline/tests/README.md
```

| File | Lines | What it is |
|---|---|---|
| `AGENTS.md` | +1,188 −125 | The rules that hold now. Read it before the code |
| `docs/agent-architecture-changes.md` | +21,568 −7 | Each stage: why, what was measured, what was not done. To look things up in |
| `docs/DEPLOYMENT.md` | +304 −1 | How to deploy, with the gateway, the hub and the GitHub App |
| `docs/plugin-system-plan.md` | +2,037 | The plan that the plugins, create mode and admin mode were built from |
| `docs/persistent-state.md` | +106 −16 | What is stored where, and what deletes it |
| `docs/system-components.md` | +39 −31 | The parts of the system, and why the gateway is separate from the agent |
| `docs/*` (13 files), `README.md`, `rag_pipeline/tests/README.md` | +1,425 −295 | The rest |

### 4.8 Large jobs

4 files, 655 lines added.

One process answers everybody, so one person's job must not take its memory or its time. These count what a job needs
before it begins, do it in parts, or run it in a process that can be ended.

```bash
git diff -M origin/dev...origin/dsh -- agent_runtime/feature_pairs.py agent_runtime/zone_sweeps.py \
    agent_runtime/analysis_regions_worker.py agent_runtime/scratch.py
```

Paths are in `agent_runtime/`.

| File | Lines | What it is |
|---|---|---|
| `feature_pairs.py` | +157 | Joins and neighbours without holding a number for every pair (385) |
| `zone_sweeps.py` | +395 | How many tiles an embedding of zones needs, and what that means: go on, ask, or refuse (381). Overlapping zones in parts that do not overlap (386) |
| `analysis_regions_worker.py` | +64 | Regionalisation, in a process of its own (383) |
| `scratch.py` | +39 | Temporary folders that go when a tool's call has ended (393) |

**Look at**

- `zone_sweeps.py` counts tiles as the embedding service does. A test compares it with a copy of the service's way, and
  not with the service itself.

**Held by** `test_feature_pairs.py`, `test_zone_sweeps.py`, `test_large_spatial_statistics.py`,
`test_zones_keep_their_pixels.py`, `test_scratch_folders.py`
