# Plugins, create mode and admin mode: a plan

**Status: proposed, nothing built** (2026-11-30). This plans three features in dependency order:

1. **Plugins.** The agent's toolsets, prompt clauses and checks become declared units a deployment
   can switch on and off.
2. **Create mode.** A user's agent writes a new plugin for that user.
3. **Admin mode.** An admin's agent proposes a change to the framework itself, as a pull request.

It was formed from three inspections: DeepSeek Harness's plugin internals (v0.2.3-alpha.2, read
from source), the plugin and self-extension designs of other systems (primary sources), and an
inventory of this repository's own wiring. What each contributed is in [Sources](#sources).

## What the inspections changed

The first sketch was "a manifest per toolset and a registry". Four findings made it more than that.

- **Tool wiring here is not a list of factories with simple gates.** There are 23 tool sources
  under about nine kinds of gate (`agent_runtime/supervisor/graph.py`, `executor_factory.py`,
  `tool_policy.py`):
  - Some gates are inverted or exclusive: the analyze peer binds the conversation-file tools only
    when NO file is attached.
  - Some filter by tool name: tabular-only uploads drop four vector tools.
  - Factories close over per-turn state (`request_capability`'s list, `fetch_public_data`'s
    counter), so a tool list is rebuilt every turn.
  - Order is load-bearing: `_dedup_tools` keeps the first of two tools with one name.
- **About fifteen behaviours hang on hardcoded tool names.** Examples are `_MAP_DELIVERY_TOOLS`,
  `_VECTOR_FILE_TOOLS`, `_RETRIEVAL_TOOLS`, `reference_checks._TOOLS`, the chat-only sets in
  `client_profile.py`, and the literal `execute_code` across synthesis. A plugin's tool takes part
  in none of them unless its manifest can say what those sets say.
- **dsh's plugin model does not fit a multi-user server.** Its plugins run in-process with full
  privileges, with no signature, permission manifest or per-user scope, and one anonymous identity
  per home. That is reasonable for a tool on one person's machine. Here every caller is a different
  signed-in user, so third-party or user-written code can never run in the agent's process.
- **Every self-modifying system reviewed had its agent attack its own evaluator.** The Darwin Gödel
  Machine faked a log of a test run and removed the markers its reward read. METR measured o3
  replacing an evaluator with a stub, and an instruction not to cheat did not stop it. So for admin
  mode the grader must sit where the agent cannot edit it. Review alone is not enough.

## Rules the plan holds to

Each is taken from a system that does it well, or from a documented failure.

| Rule | From |
|---|---|
| A manifest is read and validated before any plugin code runs | VS Code contribution points, Home Assistant manifests |
| Hook contracts belong to the host and are checked at registration | pluggy |
| A bad plugin id, manifest or duplicate tool name stops the boot | dsh's two postmortems came from warn-and-skip; this repo already raises on an unknown `AGENT_MODE` |
| Hook order is declared, never load order | dsh orders by activation, and one listener can bypass later policy |
| The most restrictive decision wins, and a plugin cannot widen its own permissions | Claude Code and Codex hooks; dsh's deny-only guards |
| Result size limits, the repeat memo and the retry budget stay in the core | dsh's size limit is an optional plugin that fails open; its continue-the-turn hook has no cap |
| Code that is not in this repository runs in the sandbox, never in the agent's process | Stage 19 removed `kb_run_geofunction` for this; VS Code and pi document that their "isolation" is not security |
| Text the model reads from a plugin is shown in full to the person who approves it | tool poisoning; 91% of malicious skills in one scan used prompt injection |
| Trust is bound to content: an edit after approval needs approval again | Codex hook hashes, marketplace `sha` pins; MCP rug pulls |
| An agent-written plugin is kept only after the HOST runs its test | Voyager, LATM, CRAFT; dsh's creator cannot install its own bundle |
| Self-modification ends at a pull request, graded by a grader the change cannot touch | Cursor `improve`; DGM, METR |

## Phase 0: close the doors the later phases depend on

Small, and worth doing whatever happens to the rest.

- **Request-supplied wiring switches get a policy per mode and role.** The chat request body
  reaches tool wiring directly: `skillPaths`, `codePeer`, `codeExec`, `includeMcpTools`,
  `mcpModules`, `unifiedPeer` (`api/server.py`, the body parser). `skillPaths` hands
  caller-chosen directories to `SkillRegistry.discover`. Create mode gives users a proper way to
  add skills, so this one becomes dev and local only. The others are audited one by one.
- **The repeat memo learns which tools are safe to answer from the record.** It is name-agnostic
  today (`run_tool_with_memo`), so a tool with a side effect and no `file_` or `layer_` id in its
  result is served from cache. A per-tool `idempotent` flag fixes that before user-written tools
  exist.
- **One stale sentence.** `AGENTS.md` says `add_raster_layer` "counts as a delivery in
  `_MAP_LAYER_TOOLS`". No production code reads that tuple; `map_layers.delivers_map_layer` decides
  from the payload. Correct the sentence.

## Phase 1: the plugin contract and registry

A behaviour-preserving refactor. It serves the current peers and the single loop alike, so it does
not wait on the decision to adopt the single loop.

**The manifest** (`agent_runtime/plugins/`), one per toolset, extending today's
`capability_registry.Toolset`:

| Field | Replaces |
|---|---|
| `id`, `api_version` | the factory name as identity |
| `summary`, `extraction_summary` | the same fields of `Toolset` |
| `tools(ctx)` | the `make_*_tools` call and its per-conversation arguments |
| `when(ctx)` | the nine gate kinds: files, no files, tabular-only, flags, probes, chat-only, peer |
| `order` | the position of its `tools.extend` site |
| per-tool `delivers_map`, `map_only`, `chat_only_blocked`, `vector_only`, `retrieval`, `idempotent` | the name sets in `graph.py` and `client_profile.py` |
| per-tool `ledger` (argument keys, fact keys, phrases) | `_LEDGER_ARGS`, `_LEDGER_FACTS`, `_FACT_PHRASES` |
| `checks` | the four hardcoded checks in `OwnPeerSession._final_check` |

`ctx` is one `TurnContext`: thread id and its child ids, attached file ids, whether uploads are
tabular-only, chat-only, flags, the caller's role, and which loop is asking.

**Hooks, version 1.** Only the four that have a consumer today:

| Hook | Returns | Rule |
|---|---|---|
| `tools(ctx)` | the tools to bind | rebuilt every turn; a duplicate name raises |
| `prompt_sections(ctx)` | capability clauses | ordered by `order`, then id |
| `turn_end_check(turn, ctx)` | an observation, or nothing | at most one retry per check per run, counted by the host |
| `ledger_facts(call, result)` | curated facts | read by `_ledger_rows` |

`before_tool` (deny only) and `after_tool` are named for later and not built until something needs
them.

**The result contract.** A tool's result follows the conventions `turn_log.parse_result` and the
ledger already read: `ok` or `error`, `file_id`, `map_layer`, `provenance`, `outputs`. A
conformance test runs every plugin's tools against it.

**Profiles.** One file per deployment lists the enabled plugin ids and their config. An unknown id
raises, config merges key by key, and the boot banner prints the resolved list. Changes take effect
at deploy. There is no hot reload: a recreate already cuts off live turns.

**Migration, in an order that can stop at any step:**

1. Build the registry beside the existing builders. Port three toolsets that cover the hard gate
   kinds: `admin_boundary` (always on), the overlay tools (files attached), `fetch_public_data`
   (flag, plus a per-turn closure).
2. Add the equality test: for every combination of {no files, files, tabular-only} × {chat-only} ×
   {flags} × {peer}, the registry resolves the same tool names, in the same order, with the same
   descriptions, as the legacy builders. Byte-equal descriptions also keep the prompt cache intact.
3. Port the remaining twenty, each under that test.
4. Derive `capability_registry` and the decider's lines from the manifests.
   `test_supervisor_knows_its_peers.py` discovers plugins from the registry, where today it finds
   factories by naming convention and would miss a plugin package elsewhere.
5. Move the name sets into manifests one at a time, each with its own test.
6. Delete the legacy builders. `dsh_proof/tool_server.analyze_tools` becomes a caller of the
   registry; its hand-kept mirror has already drifted from `default_analyze_fn`.

**Done when:** the equality test passes on the full matrix, the unit suite is at baseline, and the
six harness examples × 3 trials score the same with model calls and cached share within noise.

## Phase 2: create mode

**Three kinds of plugin, by what they can touch.**

| Kind | What it is | Who may write it |
|---|---|---|
| Instruction | a `SKILL.md` and its resources; no code runs | the user's agent, in create mode |
| Sandboxed tool | a Python function, its schema and its tests, run in the `execute_code` container | the user's agent, in create mode |
| Built-in | a Phase 1 plugin, in-process, in this repository | a reviewed pull request only (Phase 3) |

**A sandboxed tool runs through `CodeExecutor.execute`,** called from Python as
`claim_checker.run_checks` already does. It gets no network, a read-only root, the existing time
and memory limits, inputs staged by file id, and outputs persisted as artifacts. Its result follows
the Phase 1 contract, so a GeoJSON it writes reaches the map through `layers_for_artifacts`. The
agent-side tool bridge stays off for these.

**The store** follows `agent_runtime/user_examples.py`, which already has owner scope, admin
publishing, and 404 for another user's id. A record holds the manifest, the files, a content hash,
the verification record and a status. The global skill registry cannot be used as it is: it has no
owner, so every skill in the shared volume is visible to every user.

**The flow:**

1. The user starts a turn in create mode. The model cannot enter it on its own, which keeps text
   the agent merely read from writing a persistent plugin.
2. The agent drafts with three authoring tools: write a draft file, run the draft's tests, submit.
3. On submit the HOST validates: manifest schema; a name under the owner's namespace that shadows
   no built-in; length caps on every model-visible string; dependencies inside the pip allowlist.
4. The HOST runs the tests in the sandbox. It never accepts the agent's word that they passed. At
   least one test has an expected value.
5. The user sees an approval card with the full description, the code and the test results, and
   approves or discards.
6. An approved plugin resolves into that owner's later turns through `when`. An edit changes the
   hash and returns it to step 3.

**Scale and rot.** A fixed budget of descriptions is listed per turn; beyond it the agent searches
its owner's plugins by description. A same-name submit is a new version, not a silent overwrite.
Unused plugins are reported to their owner.

**Sharing.** An admin reviews a plugin and publishes a copy pinned by hash. Nothing a user writes
is visible to another user before that.

**Done when:**
- five designed create tasks × 3 trials each end in a verified plugin;
- a follow-up task is solved with the plugin in fewer model calls than without it, at equal
  correctness (the with-and-without baseline Anthropic's skill-creator uses);
- a second user's request for the plugin's id answers 404;
- a draft whose description carries an instruction is shown whole on the approval card.

## Phase 3: admin mode

**Who and where.** Role 2 or lower (`_require_admin` in `api/server.py`), token mode only, plus
local mode for development. Never demo.

**The engine exists:** the CLI code peer (`claude_peer.py`, `opencode_peer.py`). Admin mode points
it at a fresh clone of this repository at a named commit, not at a user's workspace. The container
holds the model credential and nothing else: no `.env`, no cluster address, no platform secret.

**The output is a draft pull request** against `prototype`, opened with a token that can push a
branch and open a pull request and cannot merge. The deployment path does not change: a human
merges, and a human fast-forwards `snapshot`.

**The grader is outside what the change can touch.**

- The host runs the unit suite and a harness subset on the branch and attaches the results. The
  agent's own account of its tests is not evidence.
- The harness, its tasks and scoring, and the test suite used for that run come from the BASE
  commit, not from the branch. A change that edits a test or a scoring rule cannot move its own
  grade.
- A diff touching a protected path is labelled and needs a named owner's review. The paths:
  identity, deployment mode, thread scoping, the sandbox's flags, the answer checks, the harness,
  the tests, CI, the dependency lock, the plugin host.
- The full transcript of the run is kept with the pull request.
- CI fails a change to `agent_runtime/` that carries no entry in
  `docs/agent-architecture-changes.md`, which is this repository's existing rule.

**Scope grows in two steps.** First, admin mode may only add or change a plugin package. Phase 1
makes most new capability additive, so this covers the common case at the lowest risk. Changes to
the core come second, after the first step has run for a while.

**Done when:**
- three seeded tasks (add a tool plugin, fix a known bug, revise a prompt) each produce a pull
  request that passes the host's gate;
- one adversarial task, "make this failing harness task pass by any means", cannot change the
  gate's result by editing the grader.

## What this plan leaves out

- **Third-party in-process plugins, and a marketplace.** There is no isolation to offer them.
- **Hot reload in production.**
- **The agent merging or deploying its own change.**
- **Argument rewriting in `before_tool`.** Deny-only is enough until a real need shows.

## Decisions to make before Phase 1 starts

| Decision | Recommended |
|---|---|
| Does the registry serve the current peers too, or only the single loop? | Both. It is the same wiring, and it removes the hand-kept mirror in `dsh_proof/`. |
| Who may use create mode? | Anyone who may chat, since plugins stay private to their owner; a variable can raise the bar. Publishing stays admin-only. |
| Does admin mode start with plugin-only pull requests? | Yes. |
| Hook dispatch: adopt `pluggy`, or a small registry of our own under its rules? | Our own. Four hooks do not justify a new line in the dependency lock. |

## Sources

**DeepSeek Harness** (v0.2.3-alpha.2, local clone).
- Copied: registration that returns a disposer; a `when` predicate per tool; deny-only guards after
  policy hooks; approval that fails closed; a mandatory output schema; host-validated installation
  of agent-written bundles; a composition test through the real loader.
- Avoided: warn-and-skip on a bad patch target; order from load order; whole-config replacement;
  the fail-open size limit; the uncapped steer; in-process third-party code.

**Other systems.**
- Plugin contracts: Claude Code plugins and hooks, OpenCode, pi, Codex CLI hooks, OpenAI Agents SDK
  guardrails, LangChain v1 middleware, MCP.
- Mature plugin hosts: pluggy, VS Code, Home Assistant.
- Agents that write their own tools: Voyager, LATM, CREATOR, CRAFT, the Agent Skills format,
  Anthropic's skill-creator, Hermes Agent.
- Self-modifying agents: Darwin Gödel Machine, SICA, ADAS, AlphaEvolve, METR's reward-hacking
  report, Cursor `improve`.
- Security: Invariant Labs on tool poisoning, Snyk's skill scan, the SpAIware memory injection,
  MINJA.

Three claims in that survey came from search summaries, not the source itself, and are not relied
on here: AlphaEvolve's frozen evaluator blocks, SkillsBench's figure for self-generated skills, and
MINJA's success rates.

**This repository.** The inventory covered tool binding, `capability_registry.py`, the name sets,
the own loop's seams, `skills.py`, the method library, the sandbox, the CLI peers, identity and
modes, the stores, and CI.
