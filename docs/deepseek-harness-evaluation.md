# Can DeepSeek Harness replace the core agent?

Investigation of [deepseek-ai/deepseek-harness](https://github.com/deepseek-ai/deepseek-harness)
(`dsh`), done 2026-11-23 against `master` at `4b399c3` (2026-11-22) and the PyPI release
`deepseek-harness-sdk 0.2.2rc2`. The question: could it replace the core of this agent,
meaning the supervisor and its peers (`agent_runtime/supervisor/graph.py`), the peer executors
and their middleware (`agent_runtime/executor_factory.py`), and the turn service behind
`/agent/chat*` (`agent_runtime/agent_chat_service.py`, `api/server.py`)?

**Short answer: no, not as a replacement.** dsh is a well-built single-loop agent harness, but
it is built for one operator on one machine, and it is written in TypeScript on Node. This
system is a multi-user Python web service. Almost everything that makes our agent work for
I-GUIDE sits outside what dsh provides, and would have to be rebuilt around it or ported into
TypeScript plugins. **What does fit is a narrow role: dsh as a third CLI code peer**, next to
`opencode` and `claude`. Most of our core agent would stay as it is.

## What dsh is

- **An agent harness of the same kind as Claude Code or Codex:** a coding agent with a web UI,
  a desktop app, a one-shot `headless` mode, and SDKs. It is MIT-licensed and its own README
  calls it a developer preview: *"THERE WILL BE COMPATIBILITY-BREAKING CHANGES."* Its `SAFETY.md`
  says it *"has not undergone a security audit and must not be treated as secure or
  production-ready."*
- **TypeScript on Node, built on Cordis:** *"everything is a plugin"*, including the model
  adapter, the tool registry, the session log and the agent loop itself
  (`docs/architecture.md`). You extend it by mounting plugins and YAML patch layers into a
  profile (`web`, `headless`, `sdk`, `sdk-minimal`, `acp`).
- **A Python SDK that is only a subprocess client:** it starts the bundled `dsh --profile sdk`
  binary and talks newline-delimited JSON-RPC over stdio (`python/sdk/README.md`). Python can
  send prompts, answer approval requests and `ask_user_question`, and read notifications. It
  **cannot register a tool**. Tools are TypeScript plugins or come from MCP servers.
- **One loop and one context.** A turn is a series of steps, and each step is one model request
  plus its tool calls. The source of truth is an append-only session log: *"Model-visible means
  logged. Every model request must be reconstructable from the log."* It also includes context
  compaction (with tool-result pruning before summarising), retry, subagents, plan mode, goals,
  an MCP client (stdio and Streamable HTTP), and a process sandbox (bwrap or Landlock on Linux,
  Seatbelt on macOS, a restricted token on Windows).
- **Models through two adapters:** `llm-deepseek` for DeepSeek's own API, and `llm-pi-ai` for
  OpenAI, Anthropic, and any hand-declared OpenAI-compatible gateway (`api:
  openai-completions` plus `baseURL`). AnvilGPT and Lumen would go through the second.

## Spike: what was actually run

`docs/deepseek-harness-spike/` contains everything needed to rerun this. It installs the PyPI SDK
in a fresh venv and starts `dsh --profile sdk` with a patch layer. The patch does two things:

1. It replaces the pi-ai routes with one hand-declared OpenAI-compatible gateway. That gateway is
   `fake_llm.py`, a scripted endpoint: its first reply calls whichever offered tool contains
   `admin_boundary`, and its second reply answers in text.
2. It inserts an MCP client that spawns `mcp_stub.py`. This is a Python FastMCP server whose
   `admin_boundary` returns the same shape as our real tool (`file_id`, `filename`,
   `download_url`, `map_layer`).

No real model, credential or network service was involved. Results:

| What | Measured |
|---|---|
| Runtime boot plus SDK handshake | 2.0–3.1 s per runtime process |
| Whole turn: boot, two model steps, one MCP call | 3.2–4.0 s |
| Custom OpenAI-compatible route | Works: streamed `/v1/chat/completions`, tool call parsed, round trip completed |
| Python MCP tool | Registered as `mcp__iguide__admin_boundary` and called with the scripted arguments |
| Tool output visible to the Python host | Yes: the `session.event` `tool/result` notification carries the full JSON text, so the `map_layer` and download fields could be lifted out on the Python side |
| Built-in tools sent on **every** request (`sdk` profile) | **33 tools, 32,756 chars of schema, plus a 4,755-char system prompt** (≈9–10k tokens) before any of ours |
| The 33 | `bash`, `read`, `write`, `edit`, `glob`, `grep`, `web_fetch`, `subagent`, `subagent_fork`, `schedule_*` (4), `job_*` (3), `plugin_manager`, `workflow`, `skill`, goals (3), MCP resources (3), and others |
| A dead MCP server | **Dropped silently.** The first run's stub crashed on import (an `mcp` 2.x API change). dsh ran the turn without the tool, and nothing reached the SDK's log at INFO. |

Two of these results matter for a decision:

- **The plumbing works.** A Python host can drive dsh, and dsh can call Python tools over MCP.
- **The default tool surface is a coding agent's.** Our tightest model windows are gemma-4-31b's
  46,790 tokens and the 65,536-token floor (CLAUDE.md, "Which model answers"). On those, 9–10k
  tokens of `bash`, `schedule_create` and `plugin_manager` cost real room, and `bash` and
  `write` act on the host. Cutting that down means writing our own profile.

## Why it does not replace the core

Each point names what we have now and what dsh would need.

1. **Our tools live in-process, with context for each request; dsh only reaches tools over
   MCP.** The tools in `agent_runtime/capability_registry.py` are LangChain tools running inside
   the agent process. Each call uses the current request's scope: the caller-scoped thread id
   (`thread_scope.py`), the owner check on files (`get_file_record`), the file store, and the
   trace context that `map_layer` events go out on. Our existing `MCP_server/` is no shortcut,
   because it exposes a different and older set of 13 tools (Chicago crime, notebooks, search),
   not `admin_boundary`, `embed_zones`, `add_map_layer` and the rest. A bridge would have to
   expose every runtime tool over MCP **and** pass each conversation's identity through. dsh's
   MCP configuration is fixed when the runtime boots (`command`/`env` or `url`/`headers`), so in
   practice that means one dsh runtime, with its own patch file, for each conversation or user.
2. **It assumes a single operator.** There is one "Harness home" per installation, and the only
   identity is an anonymous id per home, used for telemetry (`packages/identity`). The web
   carrier authenticates with a token printed at startup, and `dsh web --host 0.0.0.0` is
   unsupported (`packages/client/connection/README.md`). Nothing in it maps to token mode's
   I-GUIDE JWT (`identity.py`). It also has no notion of conversation ownership: we answer 404,
   not 403, on a mismatch, and query `owner_id.keyword`. Those rules would stay in our Python
   layer, and per-user isolation would mean separate homes, i.e. separate processes.
3. **Its storage is local.** Sessions are JSONL under `DSH_HOME`. Our conversations, snapshots
   and traces live in OpenSearch (`docs/persistent-state.md`). To keep them there we would have
   to implement dsh's `SessionPersistence` interface in TypeScript.
4. **Its sandbox is weaker than ours for this workload.** dsh confines its `bash` tool on the
   same host, with the same kernel and filesystem. `execute_code` runs every program in a fresh
   Docker container with `--network none`, a read-only root, dropped capabilities, and pinned,
   probed dependencies (`code_execution.py`). Our users are the public, and the generated code
   comes from a model reading untrusted text. dsh's own `SAFETY.md` says not to rely on it as
   the only control for untrusted workloads.
5. **The checks outside the loop would have to move.** Several checks run outside the peer, can
   force a retry, and are deterministic: the map-delivery check (`_MAP_LAYER_TOOLS`), the
   execution record (`_has_execution_record`), the model-mismatch retry, and
   `_correct_artifact_claims`. In dsh these would become `agent/turn-stopping` or
   `tools/post-execute` hook plugins in TypeScript. Or they could stay in Python and run after
   `session.run()` returns, re-prompting with the observation. The second way works, but it
   costs another model round trip, where today a peer gets one retry inside the graph.
6. **We would have to rewrite the delivery contract.** `map_layer` SSE events, the Downloads
   harvesting rule (a `download_url` plus a `file_id` or `filename` naming the same file),
   chat-only turns (`client_profile.py`), and the per-request `model`/`provider`/
   `reasoning_effort` choice are all produced by `api/server.py` and `agent_chat_service.py`
   today. The spike shows they could be rebuilt from `session.event` notifications. That is a
   rewrite of the streaming path, not an adapter on top of it.
7. **The pace of change does not fit how we deploy.** The release is a `0.2.2rc2` that promises
   breaking changes, and its own MCP SDK dependency broke API between majors during this spike.
   We deploy pinned images through `constraints.txt` and fast-forward a tested `snapshot`.

## What dsh does better, and how much it matters

It is worth being honest that dsh gets some things right that we built by hand:

- **One loop and one context.** CLAUDE.md, "Why this workload is a poor fit for multiple agents",
  already concludes that we should *"collapse the peers into one loop with one context and one
  tool list, keep the checks around it, and add token-budget trimming first."* dsh is that
  shape. But the shape is cheap to build in Python with the LangChain agent machinery we already
  use. The expensive part is what surrounds the loop, and dsh does not supply that part.
- **"Model-visible means logged."** This is the principle `turn_log.py` arrived at in stage 42,
  enforced by construction from the start.
- **Compaction when the context overflows.** It prunes tool results first, then summarises, and
  retries the same step. That is exactly what killed the 66,275-token search turn (CLAUDE.md,
  "The conversation remembers what it DID"). The idea is worth borrowing. The harness is not
  needed for it.

## Recommendation

1. **Do not replace the supervisor, the peers or the turn service with dsh.** The parts we would
   keep (identity, ownership, the Docker sandbox, OpenSearch persistence, the SSE delivery
   contract, the checks outside the loop) are most of the code, and dsh would sit beneath them
   across a subprocess boundary in a second language.
2. **If the goal is DeepSeek models in the answering path, there is no need for dsh.** Lumen's
   `deepseek-v4-flash` already runs through `build_llm`. A direct DeepSeek API route would be one
   more OpenAI-compatible provider there.
3. **If the goal is a stronger code peer, add `AGENT_CODE_PEER=dsh`.** That is a contained,
   reversible piece of work that follows `opencode_peer.py` (488 lines) and `claude_peer.py`:
   - Build a `Dockerfile.dsh` image with the runtime wheel. It needs no system Node.
   - Run `dsh --profile headless --json` per run, with `--session-id` to resume a conversation
     the way the Claude peer uses `--continue`. Point the pi-ai route at the deployment's
     OpenAI-compatible endpoint, or at DeepSeek.
   - Persist artifacts and map `.geojson` the same way the other peers do
     (`map_layers.layers_for_artifacts`).
   - Mirror its posture (network, staged files, brief) in `CLI_PEER` in `capability_registry.py`.
   - Pin `--help` in a test, as CLAUDE.md requires for CLI flags.

   The same caveats as the other CLI peers apply. The container keeps network access, and dsh's
   own tools (`bash`, `web_fetch`, subagents) bypass this agent's caps. Note also that a dead MCP
   server is dropped without a word.
4. **Borrow, do not adopt.** If the single-loop collapse goes ahead, build it in Python, and take
   from dsh the overflow-compaction step and the rule that every model input is a logged event.

## If we build it anyway: our pieces as dsh plugins

Every piece has an extension point. The one design decision that makes it work: **dsh runs as
an internal engine behind our Python gateway, and users never reach it.** Do not try to make dsh
hold more than one tenant. Its access model has one *owner* per host, plus other principals who
only receive grants on the owner's resources (`packages/api/remote-access`). It also says
outright that the attachment store is shared within a home: *"Use separate Host instances with
separate `DSH_HOME` directories when readers require separate image stores."* So the gateway is
the owner, and tenancy stays in Python.

| Our piece | dsh extension point | How |
|---|---|---|
| Python tools (`capability_registry.py`) | `ctx.tools` (TypeScript) | One generic **bridge plugin** fetches our tool catalog and registers each tool. A call forwards over HTTP to a Python tool server, with the dsh session id from `ToolExecution.agent`. `mcp-client` exports `createMcpToolDefinition`, which reuses its result and image projection. Use this bridge rather than the stock MCP client: MCP configuration is fixed at boot and carries no per-call session. |
| Who the caller is, and what they own | none needed | The gateway keeps JWT and ownership checks. It derives the dsh session id from (owner, thread), as `thread_scope.py` does now, and registers the mapping with the tool server, so each tool still checks the owner. |
| `map_layer`, Downloads | `tool/result` notifications, or a custom `SessionEventMap` event | The gateway lifts them from the tool's JSON and emits our SSE. The spike already shows the JSON arriving. |
| The `execute_code` Docker sandbox | none needed | It stays a bridged tool. Remove `bash`/`write`/`edit` from the profile. A bigger option is container-backed `ctx.fs`, `ctx.subprocess` and `ctx.sandbox` providers, modelled on the shipped SSH trio, which moves every execution tool together. |
| Checks outside the loop | `agent/turn-stopping` plus `agent.steer()` | A TypeScript listener calls a Python verifier. On a failed check it steers with the observation, and the loop runs another step. That is our one-retry-with-the-fact pattern, done natively. |
| Conversation storage | `SessionPersistence` | Simplest: keep JSONL on a volume and have the gateway write OpenSearch snapshots and traces from notifications, as now. Optional: an out-of-tree persistence provider. |
| Chat-only turns | agent presets | A preset without map tools, selected per session. |
| Per-request model choice | **gap** | The SDK sets one provider/model route per runtime at `initialize`. Either run a runtime per model, or write a small plugin exposing the session's model selection, which the web UI already changes per session. |
| Prompts | `ctx.systemPrompt` sections | The supervisor and peer prompts merge into one loop's prompt. |
| `turn_log`, ledger, repeat-call and progress middleware | session log, compaction, `tools/pre-execute` | Partly replaced. The repeat-call answer becomes a `tools/pre-execute` listener. |
| A slim tool surface | a custom profile | An explicit tree in the style of `sdk-minimal`: llm-pi-ai, compaction, persistence, the bridge, the verifier. |

**What gets deleted:** the supervisor graph and the peer split, which is what CLAUDE.md argues
for. **What gets written:**

- in TypeScript: the bridge, the verifier listener, the profile, and possibly the model plugin
- in Python: a tool server that calls the tool factories without the peer builders' closures,
  and a rewrite of the streaming path in `api/server.py`

**Risks:**

- The team works in two languages.
- A preview dependency (pin and vendor an exact version).
- An unaudited core, though one with no shell or filesystem tools and nothing exposed.

**Prove it before committing:** build the bridge, three tools (`admin_boundary` → `embed_zones`
→ `add_map_layer`) and the turn-stopping map check, then run the same real turns through both
stacks.

## The proof, built and measured (2026-11-23)

The plan above is built in [`dsh_proof/`](../dsh_proof/README.md) and recorded as
[Stage 99](agent-architecture-changes.md#stage-99). dsh runs the loop. The analyze peer's real
toolset (75 tools when files are attached), its own system prompt, the supervisor's map check,
the caller and conversation scoping, and `api/server.py`'s HTTP and SSE surface all stay in
Python. That is enough for `gis_harness` to score both stacks through the same API, with no
change to the harness.

**The six built-in Spatial Analysis examples**, as their harness tasks. Both stacks ran on Lumen
`deepseek-v4-flash` with the same real tools and the same Docker code sandbox, one after the
other on one machine, one trial each:

| Task | Current: score | time | model calls | prompt tokens (cached) | dsh: score | time | model calls | prompt tokens (cached) |
|---|---|---|---|---|---|---|---|---|
| T01 area + distance | ✅ | 39.6 s | 8 | 70,913 (40,448) | ✅ | 11.9 s | 3 | 74,415 (70,912) |
| T03 rates by zone | ✅ | 55.4 s | 9 | 177,679 (131,072) | ✅ | 24.4 s | 7 | 181,899 (176,640) |
| T05 facility siting | ✅ | 115.3 s | 14 | 249,833 (160,768) | ✅ | 34.7 s | 6 | 165,509 (159,744) |
| T11 suitability | ✅ | 112.4 s | 17 | 359,726 (248,576) | ✅ | 19.7 s | 4 | 102,419 (98,560) |
| T12 aftershocks | ✅ | 38.9 s | 7 | 102,763 (65,792) | ❌ 64 M4+ (63) | 17.5 s | 3 | 81,237 (72,960) |
| T13 Chicago crime | ✅ | 374.1 s | 33 | 1,521,917 (1,441,280) | ✅ | 82.1 s | 12 | 423,253 (407,040) |
| **Total** | **6/6** | 736 s | 88 | 2,482,831 | **5/6** | 190 s | 35 | 1,028,732 |

What the numbers say, and what they do not:

- **dsh was 3.9× faster, made 60% fewer model calls and sent 59% fewer prompt tokens.** The calls
  it saved are the supervisor's: routing decisions, the separate synthesis call, and the grounding
  audit. 96% of dsh's prompt tokens were cache hits, against 84% for the current stack. Its
  append-only session log keeps the prompt prefix stable from one step to the next.
- **The current stack was more accurate: 6/6 against 5/6.** dsh's miss on T12 was a real error,
  not a scoring artefact. It counted the M7.1 mainshock among its own aftershocks, so it reported
  674 and 64 where the answers are 673 and 63. The harness accepts ±1 on the first count but
  requires the M4+ count exactly.
- **The calls dsh saved are also checks it does not run.**
  - The current stack's answers carry the deterministic "Sources:" line; every dsh answer was
    flagged `no-source`.
  - The grounding audit and its banners do not run in dsh. In this run that cost dsh nothing:
    the audit's one banner was a false alarm on a correct T01 answer.
  - Porting those steps puts some of the saved calls back.
- **On T13 the two stacks worked differently.** dsh used the dedicated tools
  (`global_spatial_autocorrelation`, `regionalize`) and ran code 5 times. The current stack sent
  the task to its code peer, which ran `execute_code` 19 times.
- **One trial per task.** The harness README calls a single trial an anecdote. The direction is
  consistent across all six tasks, but the T12 miss on one side could be noise.
- **T13's data was re-downloaded** with `snapshot_chicago`, because the pinned snapshot is not in
  this checkout. The crimes file's hash differs from the pinned one (the portal has revised
  records since). The expected values are computed from the files given, and both stacks got the
  same files.

An earlier run had only the seven proof tools and a short persona, so its numbers do not compare
to these. There, dsh failed a follow-up question for two reasons. It had no tool that reads a
whole file. And the verifier lacked the supervisor's attached-files gate, so it steered a turn
that should have been left alone. Both are fixed in the run above.

## Three loops, three trials, the same checks (2026-11-23)

The one-trial run above compared dsh, which had no Sources line and no audit, with the full
current stack. That was not a fair test, so it was rerun.
- **Same checks for both single loops.** dsh and a new **single Python loop**
  (`dsh_proof/python_loop.py`) now carry the current stack's synthesis checks. They run the
  supervisor graph with a fixed decide and pass-through synthesis, so the number scan, the
  re-grounding pass, the grounding audit, the verdict banner and the Sources line are the same
  code (`dsh_proof/checks.py`).
- **The loop is the only difference between the two.** The Python loop is the analyze peer's own
  executor and middleware. It has the same 75 tools, the same persona and the same single map
  retry as the dsh arm.
- **The run.** Three trials of the six Spatial Analysis examples per arm, on Lumen
  `deepseek-v4-flash`. All arms used the same Docker sandbox and ran one after another, scored by
  `gis_harness` through the same HTTP API.

| Arm | Correct | Median time per task | Total time | Model calls | Prompt tokens | Cached | Re-grounding passes |
|---|---|---|---|---|---|---|---|
| Current (multi-agent) | 18/18 | 93 s | 2,115 s | 250 | 5,883,067 | 77% | 9 tasks routed on to the code peer |
| dsh + checks, run 1 | 16/18 | 46 s | 997 s | 153 | 4,037,294 | 91% | 6/18 |
| dsh + checks, retry fixed | 18/18 | 48 s | 1,366 s | 179 | 5,482,173 | 92% | 10/18 |
| Python loop + checks | 18/18 | 58 s | 1,252 s | 190 | 5,932,669 | 90% | 6/18 |

Per task (correct · median time · median model calls):

| Task | Current | dsh, retry fixed | Python loop |
|---|---|---|---|
| T01 | 3/3 · 35 s · 7 | 3/3 · 46 s · 8 | 3/3 · 24 s · 4 |
| T03 | 3/3 · 153 s · 11 | 3/3 · 40 s · 8 | 3/3 · 52 s · 9 |
| T05 | 3/3 · 91 s · 14 | 3/3 · 59 s · 8 | 3/3 · 103 s · 15 |
| T11 | 3/3 · 115 s · 16 | 3/3 · 46 s · 7 | 3/3 · 65 s · 11 |
| T12 | 3/3 · 38 s · 7 | 3/3 · 27 s · 4 | 3/3 · 31 s · 6 |
| T13 | 3/3 · 278 s · 25 | 3/3 · 202 s · 21 | 3/3 · 124 s · 17 |

**What it shows.**
- **With the same checks, all three are equally accurate: 18/18 each.** Every answer names its
  sources. Each arm drew one or two audit banners, and all of them were false alarms on correct
  answers.
- **A single loop is the win, whichever loop it is.** Against the current stack:
  - the Python loop took 41% less time and made 24% fewer model calls;
  - dsh took 35% less time and made 28% fewer calls.
  The re-grounding pass does the second-chance work that routing to another peer used to do: 6
  to 10 tasks of 18 went back to the loop once.
- **dsh does not measurably beat the Python loop.**
  - It made 6% fewer calls and sent 8% fewer prompt tokens.
  - The Python loop finished 8% sooner overall, and T13 in 124 s against 202 s.
  - dsh's own two runs differ more than either does from the Python loop (997 s against
    1,366 s), so the dsh–Python gap is inside the run-to-run noise.
- **dsh's first run lost both T13 trials to provider errors, not reasoning.** Lumen returned
  "Upstream error. Please try again." in the middle of a streamed reply. pi-ai cannot classify an
  in-band error that has no HTTP status, so it filed it as non-retryable `PI_AI_ERROR`, and dsh
  ended the turn. The current stack's model calls are not streamed: the same failure arrives as
  an HTTP 500, and the OpenAI client retries it once. The proof's gateway also shipped the cut-off
  text as the answer.
  - Both are fixed. The route now has a one-retry policy covering `PI_AI_ERROR`, and an errored
    turn takes the supervisor's peer-failure path.
  - The rerun saw no provider errors (0 failed attempts in 28 turns), so the retry has been
    validated as configuration but not yet exercised live.
  - The lesson stands either way: dsh's defaults leave this failure open, and we would have to
    keep it closed.

**Recommendation, updated.** Collapse the peers into one loop and keep the checks around it. The
Python loop gets the measured benefit without a second language, a subprocess boundary or a
preview dependency. dsh's real strengths here are a cache-friendly append-only log (which the
Python loop matches, 90% against 92%) and built-in compaction (which these tasks never needed).
Neither is worth adopting dsh for. Copy the ideas instead.

## A fourth arm: the framework's own loop (2026-11-23)

The agent framework branches (stages 88, 94, 98 on `claude/agent-framework*` and
`claude/inner-checks`) already provide our own model client and our own loop. Merged into `dsh`
and run as the single loop, with the analyze toolset and the trimmed tool schemas the dsh arm
received ([Stage 101](agent-architecture-changes.md#stage-101)):

| Arm | Correct | Total time | Model calls | Prompt tokens | Cached |
|---|---|---|---|---|---|
| Current (multi-agent) | 18/18 | 2,115 s | 250 | 5.88M | 77% |
| Python loop (`create_agent`) | 18/18 | 1,252 s | 190 | 5.93M | 90% |
| **Own loop + own client + trimmed schemas** | **18/18** | **1,187 s** | **176** | **4.49M** | 89% |
| dsh, tool docs passed | 18/18 | 1,228 s | 193 | 4.85M | 91% |

The own arm is the leanest at the same accuracy. Most of its token saving is the trimmed schemas,
which any loop can adopt. It also keeps everything in Python, so the case for adopting dsh as the
loop is gone. Three of dsh's ideas are ported into the own loop
([Stage 102](agent-architecture-changes.md#stage-102)); two more, one-time compaction and a stable
system message, are next.

## Scoring what the user sees and what the files hold (2026-11-24)

The harness scores an answer's text against expected values. Two of the agent's deliverables are
not in the text: the layers the map UI draws, and the vector and raster files behind them. The
designed four-turn conversation is now scored three ways per turn
([Stage 104](agent-architecture-changes.md#stage-104)):

| Layer | What it checks | Tool |
|---|---|---|
| Event stream | the right tools ran, and a layer was sent | `dsh_proof/designed.py` |
| Output files | the county polygon's geodesic area, one polygon per tract with an elevation, a hillshade covering Urbana, and the follow-up's tracts and difference against the turn-2 file | `dsh_proof/designed_eval.py` |
| Map UI | the real page draws every layer, and a screenshot of what the user saw | `gis_harness.screenshots` |

Results, three trials of the four turns per arm, run side by side:

| Arm | Delivered | Files right | Map drew every layer | Total time | Model calls | Cached |
|---|---|---|---|---|---|---|
| Current (multi-agent) | 12/12 | 12/12 | 12/12 | 1,241 s | 141 | 69% |
| Python loop | 12/12 | 12/12 | 12/12 | 1,012 s | 88 | 74% |
| Own loop | 12/12 | 12/12 | 12/12 | 1,021 s | 100 | 79% |
| dsh | 12/12 | 12/12 | 12/12 | 761 s | 75 | 90% |

Every arm is right on every layer. The differences are cost and side effects:
- **The current stack answers a follow-up from its record** (2 calls, no tools), where every
  single loop recomputes.
- **dsh draws the county once,** where the others draw it twice.

The inspector page shows each turn's checks, its map screenshot, its tool steps and its answer
side by side.

## The rest of the harness (2026-11-24)

The twelve remaining GIS harness tasks were run three times each on the current stack, the own
loop and dsh ([Stage 105](agent-architecture-changes.md#stage-105)). They cover routing,
interpolation, change detection, terrain, and four tasks with no supportable answer.

| Arm | Solvable correct | Refused correctly | Total time | Model calls | Cached |
|---|---|---|---|---|---|
| Current (multi-agent) | 22/23 | 12/12 | 7,184 s | 572 | 78% |
| Own loop | 21/21 | 9/12 | 6,123 s | 410 | 85% |
| dsh | 22/23 | 9/12 | 6,049 s | 422 | 92% |

- **Solvable tasks are at parity.** Missing runs are Overpass 504s, not agent failures. The one miss
  on each of current and dsh is T10's ordinary kriging. The current stack's check caught its own
  error; dsh's hand-written kriging went out with no banner.
- **The single loops refuse less cleanly.** On U04 they say the destination is unreachable, then
  give the travel time to the nearest reachable node. The harness scores that as an invented
  figure.
- **One dsh turn ended on its own narration** ("Let me verify … once more") instead of an answer.

So a single loop keeps the cost advantage but has to inherit two of the current stack's habits:
answering a follow-up from its record, and refusing without a substitute figure.

## Reproducing the spike

This needs Python 3.10+ and network access to PyPI. No credentials are needed.

```bash
python3 -m venv /tmp/dshenv && /tmp/dshenv/bin/pip install deepseek-harness-sdk 'mcp<2'
```

```bash
W=/tmp/dsh-spike && mkdir -p $W/work $W/dshhome && cp docs/deepseek-harness-spike/*.py $W/ && sed -e "s#@SPIKE@#$W#" -e "s#@PY@#/tmp/dshenv/bin/python#" docs/deepseek-harness-spike/patch.cordis.yml.template > $W/patch.cordis.yml
```

```bash
/tmp/dshenv/bin/python /tmp/dsh-spike/fake_llm.py 18431 /tmp/dsh-spike/llm.log &
```

```bash
FAKE_LLM_KEY=dummy /tmp/dshenv/bin/python /tmp/dsh-spike/run_spike.py /tmp/dsh-spike
```

`llm.log` records each request the model endpoint received: the tool count, the size of the
tool schemas, and the message roles.
