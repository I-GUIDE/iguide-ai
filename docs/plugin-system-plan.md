# Plugins, create mode and admin mode: a plan

**Status: proposed, nothing built** (2026-11-30). This plans three features in dependency order:

1. **Plugins.** The agent's toolsets, prompt clauses and checks become declared units a deployment
   can switch on and off.
2. **Create mode and the gallery.** Any signed-in user's agent writes a new plugin for that user,
   who can share it publicly in a plugin gallery.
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

**Who may use it.** Everyone who may chat (decided 2026-11-30). A plugin needs an owner, so saving
one needs a signed-in caller. In demo mode, which has no identity, a draft lives for its
conversation only.

**Done when:**
- five designed create tasks × 3 trials each end in a verified plugin;
- a follow-up task is solved with the plugin in fewer model calls than without it, at equal
  correctness (the with-and-without baseline Anthropic's skill-creator uses);
- a second user's request for a private plugin's id answers 404;
- a draft whose description carries an instruction is shown whole on the approval card.

### The plugin gallery

Users share plugins publicly, as they share Spatial Analysis examples (decided 2026-11-30). The
store already follows `user_examples.py`, so the gallery reuses its three visibilities, with one
change: the owner, not an admin, makes a plugin public.

| Visibility | Who sees it | Who sets it |
|---|---|---|
| Private | the owner | the default |
| Link | signed-in users who open the owner's link; revoking the link takes it back from all of them | the owner |
| Public | everyone, in the gallery | the owner, after the host's checks pass again |
| Verified (a badge on a public plugin) | everyone | a moderator: role 3, Content moderator, or lower |

**Why a plugin needs more care than an example.** An example is a set of prompts its runner reads
and runs once. A plugin's description enters the prompt of every later turn, and its code runs
whenever the model picks it. So the gallery separates two things an example treats as one:

- **Listed** means anyone can read it. The owner decides that.
- **Installed** means it is active in one user's agent. Only that user decides that, for
  themselves.

**Rules.**
- **Nothing is active for a user who did not install it.** A public plugin is never loaded into
  anyone's turn by being public.
- **The gallery page shows everything the model will read:** the description verbatim, the code,
  the tests with the host's results, the author, the version hash, and what the plugin can touch
  (the sandbox: no network, and only the files a call passes to it).
- **An install is pinned to a hash.** It never updates on its own. A new version shows its diff
  and needs the installer's approval again. `user_examples.py` already unpublishes an example
  when it is edited (`unpublished_by_edit`); this is the same rule.
- **Names are `author/name`.** A plugin cannot shadow a built-in tool or another author's plugin.
- **A takedown reaches every installer.** A moderator, or the owner, removing a plugin removes it
  from every installer's next turn, as revoking an example's link does.
- **Any user can report a plugin.** Reports go to moderators.
- **Create mode searches the gallery first,** so the agent offers an existing plugin before
  writing a duplicate.
- **An example can name the plugins it needs.** Running it offers to install them.

**The risk that remains.** A sandboxed tool cannot reach the network, so its code cannot send data
anywhere. Its description is the weak point: text that steers the model could make it misuse a
tool that CAN reach the network (`web_fetch`, `fetch_public_data`). The install card, the hash
pin, reports and takedown reduce that. They do not remove it. Two further measures:
- the host marks every result of a user-written plugin as untrusted data in the turn;
- a plugin's description is length-capped and passed as a tool description only, never as system
  text.

**Done when:**
- a public plugin is absent from the turn of a user who has not installed it;
- an edited public plugin does not reach an installer until they approve the new version;
- a takedown removes the plugin from an installer's next turn;
- a private plugin's id answers 404 to another user, and to the gallery listing.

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

## Decisions

**Made** (2026-11-30): everyone who may chat can use create mode, and users share plugins publicly
in a gallery.

**Open:**

| Decision | Recommended |
|---|---|
| Does the registry serve the current peers too, or only the single loop? | Both. It is the same wiring, and it removes the hand-kept mirror in `dsh_proof/`. |
| Does a public listing wait for a moderator? | No. It goes live once the host's checks pass, because nothing is active for anyone until they install it. Moderators take down and verify afterwards. This differs from examples, which an admin publishes. |
| Does admin mode start with plugin-only pull requests? | Yes. |
| Hook dispatch: adopt `pluggy`, or a small registry of our own under its rules? | Our own. Four hooks do not justify a new line in the dependency lock. |

## How hook dispatch works

A hook is a named moment in a turn where the core asks the plugins whether they have something
to add. Dispatch is the code that, at that moment, finds every plugin registered for the hook,
calls them in a fixed order, and combines what they return. It settles three things per hook:

| Hook | Order | How answers combine | If a plugin raises |
|---|---|---|---|
| `tools(ctx)` | `order`, then id | all collected; a duplicate tool name raises | that plugin's tools are left out and the failure is logged, as the peers do today |
| `prompt_sections(ctx)` | `order`, then id | all joined | as above |
| `turn_end_check(turn, ctx)` | `order`, then id | the first observation wins and costs one retry; each check fires once per run | logged, and counted as no observation |
| `ledger_facts(call, result)` | the plugin that owns the tool | one answer | logged, and the row keeps its uncurated facts |
| `before_tool` (later) | `order`, then id | any deny wins | counted as a deny |

The last column follows one rule: a hook that guards quality fails open, so a broken check cannot
take an answer down with it; a hook that guards permission fails closed.

Signatures are checked when a plugin registers, not when the hook first fires. A plugin whose
`turn_end_check` asks for an argument the host does not supply stops the boot with its name.
A plugin may take FEWER arguments than the host offers, so the host can add one later without
breaking existing plugins (pluggy's rule).

**pluggy or our own.** `pluggy` is the library pytest's plugins run on, and it does all of this.
Two things weigh against it here:
- it is a new package in the image, and a package added to `requirements.txt` floats until the
  dependency lock is retaken after a deploy;
- its order is last-registered-first with `tryfirst`/`trylast` nudges, where this plan wants an
  explicit number per plugin.

Our own dispatcher is about 150 lines. The cost is that we write and test the registration-time
signature check ourselves.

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
