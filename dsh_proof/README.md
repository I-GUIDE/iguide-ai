# dsh_proof — our tools, identity and map check around DeepSeek Harness

A working proof that the I-GUIDE agent's loop can be DeepSeek Harness (`dsh`), with everything that
makes it ours kept in Python. The evaluation, the measurements and the recommendation are in
[`docs/deepseek-harness-evaluation.md`](../docs/deepseek-harness-evaluation.md); the architecture
entries are Stages 99 and 100 of [`docs/agent-architecture-changes.md`](../docs/agent-architecture-changes.md#stage-99).
Nothing in the deployed agent imports this package.

```text
 client ──► gateway.py ──(Python SDK, JSON-RPC over stdio)──► dsh runtime (Node)
              │  who is calling, which conversation,              │  agent loop, session log,
              │  map_layer / file events                          │  compaction, retries
              │                                                   │
              │ GATEWAY_TOKEN: bind session → user + conversation │ RUNTIME_TOKEN: call tools,
              ▼                                                   ▼ verify a turn
           tool_server.py ◄──────────── HTTP ─────────── dsh/iguide-bridge.mjs   (ctx.tools)
              │  real agent_runtime tools, run as the     dsh/iguide-verifier.mjs (agent/turn-stopping)
              │  registered user in the registered
              ▼  conversation; supervisor's map check
         TIGERweb, USGS 3DEP, the file store
```

| File | Role |
|---|---|
| `tool_server.py` | Runs the real tools (`admin_boundary`, `dem_for_region`, `terrain_derivative`, `zonal_stats_for_raster`, `inspect_vector`, `add_map_layer`, `add_raster_layer`) under the caller's `identity` and `file_store` session. Translates their schemas to the subset dsh accepts. Hosts the verifier, which imports the supervisor's own map check. |
| `gateway.py` | What `api/server.py` would become: scopes the thread to the caller (`thread_scope`), derives the dsh session id, registers it, runs the turn, emits `map_layer` and `file` events as tools finish, counts usage. |
| `dsh/iguide-bridge.mjs` | dsh plugin: registers the tool catalog on `ctx.tools`; every call carries the dsh session id. |
| `dsh/iguide-verifier.mjs` | dsh plugin: on `agent/turn-stopping`, asks the verifier and steers the agent with its observation (one retry per turn). |
| `dsh/slim.cordis.yml` | Turns off dsh's 33 built-in tools, its telemetry exporter and its DeepSeek account rows. |
| `dsh/lumen.cordis.yml` | Model route: NCSA Lumen through dsh's pi-ai adapter. |
| `dsh/iguide.cordis.yml` | Our persona; mounts both plugins; disables AGENTS.md discovery. |
| `compare.py` | Same requests through the current stack and this one. |
| `tests/fake_model.py` | Scripted model for the offline whole-stack test in `rag_pipeline/tests/test_dsh_proof.py`. |

## Run it

The dsh SDK is deliberately not in `requirements.txt`.

```bash
pip install deepseek-harness-sdk==0.2.2rc2
```

Tests (offline; the whole-stack one skips without the SDK):

```bash
python3 -m pytest rag_pipeline/tests/test_dsh_proof.py -q
```

One turn against Lumen (needs `LUMEN_API_KEY`):

```bash
PYTHONPATH=$PWD AGENT_MODE=local python3 -c "
from dsh_proof import tool_server, gateway
tool_server.serve(18500, 'gw', 'rt')
g = gateway.DshGateway(tool_server='http://127.0.0.1:18500', gateway_token='gw', runtime_token='rt',
                       dsh_home='/tmp/dsh-home', work_root='/tmp/dsh-work')
print(g.turn('Show me Champaign County, Illinois on the map.', 'sess-1').answer)
g.close()"
```

The comparison needs the current stack running in local mode first:

```bash
PYTHONPATH="$PWD" PORT=5055 AGENT_MODE=local AGENT_CHAT_API_KEY= python3 api/server.py
```

```bash
PYTHONPATH=$PWD AGENT_MODE=local python3 dsh_proof/compare.py --out /tmp/dsh-compare
```

## What this proof does not do

- No browser client: the gateway returns events to Python, not over SSE. `api/server.py`'s
  streaming path is the part that would be rewritten.
- One model route per dsh runtime: the SDK fixes provider and model at `initialize`, so per-request
  model choice needs a runtime per model or a small plugin.
- Seven tools, not the full registry. Adding one is adding its name to `EXPOSED`.
- No `execute_code`: it needs the Docker sandbox, which this container does not have. As a bridged
  tool it would run exactly as today.
- dsh keeps its sessions as JSONL under its home; conversations are not written to OpenSearch.
