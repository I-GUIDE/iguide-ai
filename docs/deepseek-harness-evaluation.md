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
