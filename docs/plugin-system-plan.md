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

**Done:** [Stage 106](agent-architecture-changes.md#stage-106). Small, and worth doing whatever
happens to the rest.

- **Request-supplied wiring switches get a policy per mode and role.** The chat request body
  reaches tool wiring directly: `skillPaths`, `codePeer`, `codeExec`, `includeMcpTools`,
  `mcpModules`, `unifiedPeer` (`api/server.py`, the body parser). `skillPaths` hands
  caller-chosen directories to `SkillRegistry.discover`. Create mode gives users a proper way to
  add skills, so this one becomes dev and local only. The others are audited one by one.
- **The repeat memo learns which tools are safe to answer from the record.** It answers an
  identical call from the turn's log while no step has produced a new result since
  (`run_tool_with_memo`), whatever the tool. A per-tool `idempotent` flag lets a call with an
  effect beyond its result run every time, before user-written tools exist.
- **One stale sentence.** `AGENTS.md` says `add_raster_layer` "counts as a delivery in
  `_MAP_LAYER_TOOLS`". No production code reads that tuple; `map_layers.delivers_map_layer` decides
  from the payload. Correct the sentence.

## Phase 1: the plugin contract and registry

**Registry done:** [Stage 107](agent-architecture-changes.md#stage-107), for the analyze and code
peers and the single loop. The single loop itself became a runtime behind `AGENT_LOOP=single`
in [Stage 109](agent-architecture-changes.md#stage-109), where plugins' `turn_end_check` hooks
first run. A behaviour-preserving refactor: it serves the current peers and the
single loop alike, so it does not wait on the decision to adopt the single loop.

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

**Hooks, version 1.** Only those with a consumer:

| Hook | Returns | Rule |
|---|---|---|
| `tools(ctx)` | the tools to bind | rebuilt every turn; a duplicate name raises |
| `prompt_sections(ctx)` | capability clauses | ordered by `order`, then id |
| `turn_end_check(turn, ctx)` | an observation, or nothing | at most one retry per check per run, counted by the host |
| `ledger_facts(call, result)` | curated facts | read by `_ledger_rows` |

`before_tool` (allow, deny or ask) joins version 1 for approvals: see
[Asking the user](#asking-the-user). `after_tool` is named for later and not built until something
needs it.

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

## Asking the user

**Built:** [Stage 108](agent-architecture-changes.md#stage-108). Create mode needs an approval
card, the gallery needs an install card, and admin mode needs a go-ahead before a pull request
opens. So a way to stop and ask the user is a prerequisite of
Phases 2 and 3, and it is built in Phase 1.

**What exists today.**
- **A clarification gate** (`agent_runtime/clarify_policy.py`, `AGENT_CLARIFY_POLICY=ask`, off by
  default). One model call before any work returns one question, which becomes the turn's
  answer. Measured once on 14 tasks (Lumen deepseek-v4-flash): 9 correct with the gate against
  5 without, no needless question on the 4 fully specified tasks, 1.57 turns against 1.0, and
  155 s against 91 s. The gate's decision varied between runs.
- **Stop** (`POST /agent/chat/cancel`), and a model review that can interrupt a code run
  (Stage 78). Neither asks the user anything.
- **Not there:** the gate lives in the supervisor graph, so the single loop has no way to ask. A
  question is prose, with no choices to click. Nothing can pause a turn for an approval.

**What to build.** Two different things, because one is the model's judgement and the other must
not be.

| | A question | An approval |
|---|---|---|
| Who decides to ask | the model, when it meets a real ambiguity | the host, from a rule the tool's manifest declares |
| Example | `admin_boundary` finds 16 places named Springfield | `embed_zones` plans 1,140 imagery requests; a plugin is about to be saved or installed |
| Mechanism | an `ask_user` tool: a question and up to four options | the `before_tool` hook answering allow, deny or ask |
| If no one can answer | the model states its assumption (the `assume` rule) | denied |

- **Asking ends the turn; the reply resumes it.** The loop stops at the pending call and the
  stream closes. The user's reply arrives as a normal next turn and becomes that call's result.
  The own loop already keeps each thread's history and already repairs a tool call left
  unanswered when a turn stops (`fill_unanswered_tool_calls`, Stage 102); here the repair text is
  the user's answer. No request is held open, so a container recreate loses nothing.
- **The question travels as a new `question` event,** additive as `map_layer` was. The map UI
  draws the options as buttons. A client that ignores unknown events still gets the question as
  the turn's text.
- **A chat-only client cannot click,** so it gets the question as prose and answers in prose. An
  approval it cannot give is a denial.
- **Asking mid-work beats the gate.** The model asks at the moment a tool shows the ambiguity,
  with that tool's candidates as the options. The gate has to guess from the request alone, and
  its answer varied between runs.
- **Limits the host enforces:** one question per turn, and never the same question twice in a
  conversation (the gate already records its questions in the ledger).
- **`before_tool` moves into hook version 1** for this. Its answers are allow, deny or ask; any
  deny wins over ask, and ask wins over allow.
- **The known trap.** In the gate's measurement a user who replied "use your best judgment" to a
  question about a missing DEM got a substituted DEM and its slope. A reply that supplies nothing
  must lead to a refusal, the same habit Stage 105 found the single loops lacking.

**Done when:**
- the gate's 14 tasks × 3 trials, run through the single loop with `ask_user`, score at least what
  the gate scored, with no question on the fully specified tasks;
- a tool whose manifest demands approval does not run without it, whatever the model does;
- a turn stopped at a question resumes after a server restart.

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

**What a plugin can be created from.** "Create a plugin from this repository" or "from this paper"
is the same flow with a different starting point. The extraction pipeline already reads both
(`extractors/`, Stage 50), so create mode calls it as a library and adds the step extraction
never had: verification.

| Starting point | What exists to read it | Where the test's expected value comes from |
|---|---|---|
| Nothing (a description) | the agent writes the code | the user confirms a worked example |
| This conversation ("make what you just did reusable") | the thread's `execute_code` runs and their outputs | the outputs the user already accepted |
| A code repository | `code_extractor` and `notebook_extractor` cut it into method units; `Callability` says which can run on their own and what blocks the rest | the repository's own tests, notebook outputs or README example |
| A paper | `publication_extractor` returns the method as a summary, steps, datasets, tools and parameters; `open_access` finds a legally open copy by DOI | a figure, table or number the paper reports, on the paper's data |
| A paper with its repository | both | the code from the repository, the expected value from the paper |

- **A repository is mostly wrapping.** The code exists. The work is choosing the method, deriving
  the schema from its signature, and resolving what `Callability.blocked_by` lists.
- **A paper is mostly writing.** The extractor's own docstring says a publication spec is "NEVER
  executable": the agent implements the method from the description. A plausible implementation
  that is wrong is the main risk, so the reference value matters most here.
- **The card says how the plugin was verified,** as one of three grades:
  1. it reproduces a result its source reports;
  2. it passes a test its author supplied;
  3. it runs without error.

  A paper's method whose data is not available cannot reach the first grade, and the card says so
  in those words. A plugin at the third grade cannot be made public.
- **The manifest carries provenance:** the repository and commit or the DOI, the licence, the
  method's location in the source, and which result was reproduced at what tolerance.
- **These conversations lean on [asking the user](#asking-the-user):** which of a repository's
  methods to wrap, which inputs to expose, whether a reproduced value is close enough.

Limits, all from the sandbox the plugin runs in:
- **No network at run time.** A method that downloads its data needs that data passed in as a
  file, fetched by the agent first.
- **Python, within the run limits** (180 s by default, 600 s at most, 4 GB). A method needing a
  GPU or a long training run does not fit.
- **Dependencies inside the pip allowlist.**
- **Only openly licensed text and code.** `open_access` already takes only the legally open copy
  of a paper. A repository with no licence can be wrapped for private use and not shared.

A repository or a paper is untrusted text the model reads while writing the plugin. The host's
validation and the approval card are what stand between that text and a saved description.

**Scale and rot.** A fixed budget of descriptions is listed per turn; beyond it the agent searches
its owner's plugins by description. A same-name submit is a new version, not a silent overwrite.
Unused plugins are reported to their owner.

**Who may use it.** Everyone who may chat (decided 2026-11-30). A plugin needs an owner, so saving
one needs a signed-in caller. In demo mode, which has no identity, a draft lives for its
conversation only.

**Done when:**
- five designed create tasks × 3 trials each end in a verified plugin;
- three repositories and three open papers, each with a known result, yield plugins that reproduce
  that result, and a paper without available data is graded and labelled as such;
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

**GitHub repositories are a second way to edit and version a plugin** (decided 2026-11-30). The
gallery itself stays in the server's store, as examples do. A plugin has one of two sources:
written in create mode, or linked to a directory of a GitHub repository.

| Action | What happens |
|---|---|
| Fetch | The user gives a repository URL, an optional path and a branch or tag. The agent process (never the sandbox) downloads it and resolves it to one commit. |
| Verify | The same steps as a create-mode submit: the host validates the manifest, runs the tests in the sandbox, and shows the approval card. |
| Version | The commit hash plus the content hash. The gallery page links to the repository at that commit. |
| Update | "Check for updates" finds a newer commit and offers it as a new version with its diff. It is verified and approved again; it is never applied on its own. |
| Submit | A plugin written in create mode is exported in the same directory layout, so it can be committed to a repository and edited there. |

- **One directory layout serves both sources:** a manifest, the code, the tests and a `SKILL.md`.
  A person, or any coding agent, can edit it in a repository with ordinary tools, and one
  repository can hold several plugins.
- **Fetching a public repository needs no credential.** The download goes to GitHub's hosts only,
  with a size cap. `extractors/ingest.py` already fetches repositories by URL for the knowledge
  base (`ingest_from_github`).
- **Submit starts as a download.** The user gets the plugin as an archive and commits it
  themselves. Pushing straight to a user's repository needs that user to authorise a GitHub App on
  it, because sign-in here is the platform's, not GitHub's. That is a later step, as is fetching
  from a private repository, which needs the same authorisation.
- **The validator ships as a command.** An author runs the manifest check and the tests in their
  repository's CI and sees the same result the server will give.
- **A repository link is provenance, not proof of authorship.** On the platform the owner is the
  user who fetched it.
- **The same route serves admin mode.** A plugin an admin's agent writes in Phase 3 is a pull
  request to a repository, fetched under these checks.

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
- a plugin fetched from a repository is pinned to its commit, and a later commit changes nothing
  until its owner approves it;
- a plugin exported from create mode and fetched back from a repository verifies unchanged;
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
- **Argument rewriting in `before_tool`.** Allow, deny and ask are enough until a real need shows.
- **Holding a request open while the user decides.** A question ends the turn.

## Decisions

**Made** (2026-11-30):
- Everyone who may chat can use create mode.
- Users share plugins publicly in a gallery, kept in the server's store as examples are.
- A plugin can be fetched from, and exported to, a GitHub repository, as a second way to edit and
  version it.
- The registry serves the current peers and the single loop.
- Admin mode starts with plugin-only pull requests.
- Hook dispatch starts on `pluggy`.

**Open:**

| Decision | Recommended |
|---|---|
| Does a public listing wait for a moderator? | No. It goes live once the host's checks pass, because nothing is active for anyone until they install it. Moderators take down and verify afterwards. This differs from examples, which an admin publishes. |
| Which questions may the agent ask, and when must it ask? | One question per turn at most, chosen by the model; approvals are declared by tools and enforced by the host. See [Asking the user](#asking-the-user). |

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
| `before_tool` | `order`, then id | deny beats ask, ask beats allow | counted as a deny |

The last column follows one rule: a hook that guards quality fails open, so a broken check cannot
take an answer down with it; a hook that guards permission fails closed.

Signatures are checked when a plugin registers, not when the hook first fires. A plugin whose
`turn_end_check` asks for an argument the host does not supply stops the boot with its name.
A plugin may take FEWER arguments than the host offers, so the host can add one later without
breaking existing plugins (pluggy's rule).

**pluggy first** (decided 2026-11-30). `pluggy` is the library pytest's plugins run on, and it
does all of the above: host-owned hook specifications, signature checks at registration, and
`firstresult` for a hook where the first answer wins.

- **It is not a new dependency.** `constraints.txt` already pins `pluggy==1.6.0`, because
  `requirements.txt` lists pytest. An earlier draft of this plan called it a new package in the
  image. That was wrong.
- **One mismatch to handle.** Its order is last-registered-first, with `tryfirst` and `trylast`
  as the only nudges. This plan wants an explicit number per plugin. The registry therefore
  registers plugins in descending `order`, so pluggy's call order equals the declared order, and a
  test pins that.
- **When to drop it.** If that ordering shim, or the per-hook failure rule in the table above,
  needs more code around pluggy than a dispatcher of our own would take (about 150 lines), we
  write our own under the same rules.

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
