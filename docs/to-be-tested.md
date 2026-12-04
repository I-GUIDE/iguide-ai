# To be tested

Changes the maintainer means to try, most of them through admin mode
([plugin-system-plan.md, Phase 3](plugin-system-plan.md#phase-3-admin-mode)). An item gives its
origin (the stage that found it, with the measurement), what would change, where, and how to tell
whether it worked. When an item is tried, record the result in
[agent-architecture-changes.md](agent-architecture-changes.md) under the stage that made the
change, and move the item to "Tried" below with a link to that stage.

The maintainer's rule (2026-12-04): patch the agent's core as little as possible. An item is
done in a plugin package wherever an attach point can carry it, and the core changes only for
what none reaches. The plugin host is protected, so a new attach point is a person's change, not
an admin run's.

Started 2026-12-04, after stage 187.2. Admin mode has two scopes since stage 189: one plugin
package, or the core (the agent's own code outside the protected paths, with tests of its own;
an existing test may be rewritten and is then listed for a person's review, stage 190). Each item says which, if either, can take it.

## Open

### 1. One model request attempt instead of two

- **Origin.** Stage 187.1/187.2. A slope turn with terrain switched off ended its twelfth step on
  `LLMCallTimeout`: 240 s, then a retry of another 240 s. The maintainer asked whether to remove
  the time limit (2026-12-04). The answer was to keep it: the limit is on silence, not on thinking.
  In 295 measured deepseek calls the longest gap was 44 s. Before the limit existed, stalls ran 18+
  minutes, and once 2 h 23 m (stage 85).
- **What would change.** `AGENT_LLM_MAX_RETRIES` default from 1 to 0
  (`agent_runtime/llm_timeout.py`). A stall then costs one timeout (about 4 min), not two
  (about 8).
- **How to tell.** Over a week of the deployment's model calls, count the requests that failed
  once and succeeded on the retry (the retry's value), against the turns that waited out two
  timeouts. Keep 1 if retries rescue real calls.
- **Scope.** A core file. A setting needs no code change: an operator can set the variable today.
- **Through admin mode** (stages 189 and 190). A core-scope run. It has to rewrite
  `rag_pipeline/tests/test_llm_request_timeout.py`, which pins `max_retries() == 1`: the gate
  then lists that test's base failure for a person's review instead of refusing the change.

### 2. Show the model's reasoning beside the answer

- **Origin.** Stage 187.1. A deepseek answer reached the user starting with its own reasoning and a
  literal `</think>`. `strip_inline_reasoning` now discards that block. The maintainer asked whether
  to display reasoning (2026-12-04).
- **What would change.**
  - The loop sends a `reasoning` stream event with the text a provider gives: the
    `reasoning_content` the client keeps (`model_client_langchain.py`), and the leading block
    `strip_inline_reasoning` removes, kept instead of discarded.
  - The page shows it under that step of the collapsible "Reasoning" section, never in the answer.
- **Expect it mostly empty.** OpenAI never sends reasoning. deepseek-v4-flash on Lumen usually
  sends none with tools bound (AGENTS.md, "Not every repeat loop is this defect"). Reasoning
  narrated in plain prose inside an answer (seen once in stage 187.2: "The instruction is
  explicit: …") has no marker, so it cannot be separated from the answer.
- **How to tell.** Over 20 turns on deepseek, count how many show any reasoning, and confirm no
  answer changes.
- **Scope.** Core (`code_loop.py` or `streaming_trace.py`, `runtime_utils.py`) and the frontend
  (`map-ui-prototype/src/agentClient.ts` and the trace view).
- **Through admin mode** (stage 189). The backend half (the `reasoning` event) is in the core
  scope. The frontend half is refused until the grading image can build and test the page.

### 3. Does the switched-off note help?

- **Origin.** Stages 125, 185 and 187.2. On "compute the slope map around Urbana" with terrain
  switched off, the runs since stage 185 took 2 steps; 12 steps and 12 minutes; 4 steps; and 3
  steps. Stage 125's run with no note took 105 s of workarounds.
- **What to measure.** The same question with and without the note, three runs each,
  deepseek-v4-flash. Count steps, seconds, and whether the answer says where to switch terrain
  back on. Since stage 191 the note is the `tool_availability` plugin's prompt section, so
  "without" is that plugin switched off for the test user (Tools > Installed), with no code change.
- **A variant.** Have the note also say what goes with the plugin (no elevation source without
  terrain). Run 1 spent its steps on a QGIS slope route that needed a DEM it could not fetch.
- **Scope.** One plugin package, `agent_runtime/plugins/packages/tool_availability/` (stage 191;
  it was core, `plugin_prefs.py`, until then).
- **Through admin mode.** The variant is a plugin-scope run on `tool_availability`. The
  measurement itself is a set of turns on the server, not a change.

### 4. The capability answer's total

- **Origin.** Stage 187.2. With terrain off, the capability answer named terrain's tools as off
  and also called "the full 91-tool surface" on. `list_my_capabilities` now returns
  `available_to_you`, but the model quoted the deployment's total.
- **What would change.** The capability prompt says which number to quote, or the listing gives
  only the user's number when something is switched off.
- **Scope.** `agent_runtime/capabilities.py` and `agent_runtime/prompts.py`, core.
- **Through admin mode.** A core-scope change; neither file is protected.

### 5. Narrated deliberation in the answer

- **Origin.** Stage 187.2, one sample. An answer's middle read as the model talking to itself
  ("The instruction is explicit: when a request needs the terrain tool, I should say so plainly…
  Let me verify there's no other path."), with no tag around it.
- **What to measure first.** How often it happens. Over the deployment's saved answers, count
  first-person deliberation phrases ("Let me", "I should", "The instruction"). Change nothing
  before there is a rate.

### 6. A "network error" with a 200 response

- **Origin.** Stage 187.1, not reproduced. One follow-up turn showed "Request failed: network
  error". The server logged the supervisor's `done`, nginx a 200 with 7,047 bytes, then no
  synthesis and no trace write, and no error.
- **What to look for.** The same pattern in nginx's access log: a 200 on `/agent/chat/stream`
  with no matching `chat_traces` write.

### 7. A package lock for the map UI

- **Origin.** Stage 187.1. `map-ui-prototype` has no lock file, so the server builds with
  `npm install` and versions float within `package.json`'s ranges.
- **What would change.** Commit a lock taken from the deployed build, and build with `npm ci`.
- **Scope.** The dependency lock is a protected path.
- **Through admin mode.** Not possible: the lock is protected, and the frontend is ungraded.

### 8. A panel button that acts on map layers

- **Origin.** Stage 187. The plan's third kind of button (level 1). It needs a way for a panel
  to name a layer or a group of layers, which is level 2's open item.
- **Through admin mode.** Not yet: it needs layer groups in the frontend, which is ungraded.

## Tried

(None yet.)
