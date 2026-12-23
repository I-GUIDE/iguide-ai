# I-GUIDE Platform Flask Servers

The agent of the [I-GUIDE Platform](https://platform.i-guide.io), for geospatial research. It searches the platform's knowledge base,
public data catalogs and the web, analyses data with geospatial tools and with code that it writes, and answers with its sources, with
layers on a map and with files to download.

| To | Read |
|---|---|
| change the code | [AGENTS.md](AGENTS.md): how to run and test it, and the rules that hold |
| see how the parts work together | [docs/system-components.md](docs/system-components.md) |
| deploy it | [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) |
| review the development branch `dsh` | [docs/review-map.md](docs/review-map.md) |
| find out why something is as it is | [docs/agent-architecture-changes.md](docs/agent-architecture-changes.md) |

## The parts

```
map-ui-prototype/             The page: a chat, with the map, notebooks and the tools as plugins of it
gateway/                      Between the page and the agent, optional: sign-in, keys, limits, records,
                              and the service that starts the containers for code
api/                          The agent's HTTP interface (Flask, port 5002)
agent_runtime/                The agent: its loop, its tools as plugins, the checks on an answer, admin mode
rag_pipeline/                 Search, answers with citations, and the QGIS tools
extractors/                   Turns the platform's knowledge elements into what the agent can search and run
skills/                       Skills that come with the agent
sandbox/                      The image that generated code runs in
MCP_server/                   Geospatial tools over the Model Context Protocol and over REST (port 8000)
embedding-server/             Sentence embeddings for semantic search (port 5000)
metadata-extraction-server/   Takes in new knowledge elements (port 5001)
deploy/                       Release profiles, the server's settings, the watchdog
gis_harness/                  Designed tasks that measure the agent
```

### How a question is answered

```
question, POST /agent/chat/stream
  -> gateway/front/server.py               who is asking, and what they may ask for (where a gateway runs)
  -> agent_runtime/agent_chat_service.py   the turn: history, files, the stream of events
  -> agent_runtime/single_loop.py          one loop: ask the model, make the calls it wants, ask again
       agent_runtime/plugins/              the tools. The guards are asked before each call
       rag_pipeline/search/                the searches, below
  -> agent_runtime/supervisor/graph.py     checks on the answer, outside of the loop
  -> the answer, its sources, map layers and files
```

An older design, a supervisor over three agents, can still be chosen with `AGENT_LOOP=peers`. `POST /query` works without the agent: it
searches, reranks and writes one answer with citations (`rag_pipeline/pipeline.py`).

| Search | How |
|---|---|
| `keyword.py` | BM25 in OpenSearch |
| `semantic.py` | Nearest vectors, through the embedding service |
| `neo4j.py`, `neo4j_graph_tools.py` | The knowledge graph: prepared queries, then a query that a model writes, then keywords |
| `spatial.py` | By place: finds the places in the question and compares shapes |
| `opengeodata.py` | Public catalogs: STAC, OGC, CKAN, NASA CMR |
| `agent_kb.py` | The agent's own knowledge base, which `extractors/` fills |
| `web.py`, `web_fetch.py` | The web, and one page of it |

## Quick start

Python 3.11, a model behind an OpenAI-compatible interface, and OpenSearch for the knowledge base. Running code needs Docker, and the page
needs Node 22.

```sh
cp .env.example .env          # then fill in the model and OpenSearch
pip install -r requirements.txt -c constraints.txt
```

The agent on your own machine:

```sh
PYTHONPATH="$PWD" PORT=5055 AGENT_MODE=local AGENT_CHAT_API_KEY= python3 api/server.py
```

`AGENT_MODE=local` matters: without it, a run on your machine writes its conversations into the stores that `.env` names, which others may
share. The agent listens on your machine only, since it asks nobody for a key here. `AGENT_HOST=0.0.0.0` opens it to the network.

The page, at http://localhost:5173:

```sh
cd map-ui-prototype && npm ci
AGENT_TARGET=http://localhost:5055 npm run dev
```

One question from the command line (`--help` lists the options):

```sh
AGENT_MODE=local python -m agent_runtime.graph_runtime "What's the risk of aging dams"
```

### With Docker Compose

```sh
docker compose up
```

This starts embedding-server (5000), mcp-server (8000) and agent-api (3500 → 5002).
Each is published on 127.0.0.1 only, so from another machine go through a reverse proxy or an
SSH tunnel (`ssh -L 8000:127.0.0.1:8000 <host>`, then the Swagger UI at
http://localhost:8000/api/docs). `--profile ingestion` adds metadata-extraction-server (5001), and `--profile extraction` the database of
the agent's own knowledge base. For the gateway, see [section 8 of docs/DEPLOYMENT.md](docs/DEPLOYMENT.md#8-the-gateways-services-and-their-secrets).

## API

The server describes its API at `/apidocs/`, except the routes that only its own page uses. The main ones:

| Endpoint | Method | What it does |
|----------|--------|--------------|
| `/agent/chat/stream` | POST | A question to the agent, with events while it works (SSE) |
| `/agent/chat` | POST | The same, answered in one piece |
| `/agent/files/upload`, `/agent/files/<id>/download` | POST, GET | Files for a question, and files that the agent made |
| `/agent/conversations` | GET | A user's conversations |
| `/agent/models`, `/agent/plugins` | GET | The models one can choose, and the tools that this deployment has |
| `/query`, `/query/batch` | POST | Search and an answer, without the agent |
| `/health` | GET | Whether the server is well, and how many turns are under way |

## Configuration

[.env.example](.env.example) has the variables worth setting, with what each does. The ones to start with:

| Variable | Required | Description |
|----------|----------|-------------|
| `AGENT_MODE` | No | `local` on your own machine, `dev`, `demo`, or `token` for signed-in users (default: `dev`) |
| `AGENT_PROFILE` | No | A release's plugins, rights and limits in one file of `deploy/profiles/` (default: every plugin) |
| `OPENSEARCH_NODE` | Yes | OpenSearch endpoint |
| `OPENSEARCH_INDEX` | Yes | Document index name |
| `VLLM_API_KEY` or `OPENAI_KEY` | Yes | LLM API key |
| `VLLM_PROXY` or `OPENAI_BASE_URL` | No | Where the model is (default: OpenAI's own service) |
| `FLASK_EMBEDDING_URL` | Yes | Embedding service URL |
| `NEO4J_URI` | No | Neo4j connection (enables graph search) |
| `GOOGLE_MAPS_API_KEY` | No | Enables NLP-based spatial search |
| `MCP_SERVER_URL` | No | MCP tool server URL (default: http://127.0.0.1:8000/mcp) |
| `AGENT_QGIS_IMAGE` | No | Image the QGIS tools' containers start from (default: the agent's own) |
| `QGIS_PROCESS_BIN` | No | Local mode: `qgis_process` executable for the QGIS Processing tools |
| `QGIS_PYTHON_BIN` | No | Local mode: Python executable that can import `qgis.*` |
| `QGIS_PREFIX_PATH` | No | Local mode: QGIS install prefix |
| `AGENT_SKILLS_ENABLED` | No | Enables native filesystem skill discovery (default: `1`) |
| `AGENT_SKILL_PATHS` | No | Comma-separated extra skill roots; defaults also scan `skills/` and `.agents/skills/` |
| `AGENT_SKILL_MAX_RESOURCE_BYTES` | No | Max bytes loaded from a skill resource (default: `65536`) |

### QGIS tools

The agent has five headless QGIS tools:

- `qgis_processing_help` describes the parameters of a QGIS Processing algorithm.
- `qgis_processing_run` runs one Processing algorithm.
- `qgis_metric_buffer` buffers by metres, in the UTM zone where the layer lies.
- `pyqgis_layer_summary` inspects one layer.
- `qgis_map_image` renders layers to a PNG.

Each call works in a container of its own, on copies of the files it names, with no network. What it writes becomes stored files with ids and
download links, and its folder is removed. The container starts from the agent's image, so it needs Docker or the code execution service. In
local mode QGIS runs as a child of the agent, on your own installation, unless `AGENT_QGIS_IMAGE` names an image.

## Tools and skills

A **tool** of the agent belongs to a plugin: a manifest that says which tools it has, when they are offered, what the model is told about
them, and what is checked before and after a call. The built-in ones are in `agent_runtime/plugins/builtin.py`, and a new one goes into a
folder of its own under `agent_runtime/plugins/packages/`. `AGENTS.md` has the rules ("The tool surface").

A **skill** is guidance for one kind of work, in a folder of its own under `skills/` or `.agents/skills/`. `AGENT_SKILL_PATHS` and the
command line's `--skill-paths` name further folders. So does the API's `skillPaths`, in `local` and `dev` mode only.

```text
skills/
  geospatial-report/
    SKILL.md
    references/
      style-guide.md
    scripts/
      validate.py
```

`SKILL.md` begins with YAML, in the [Agent Skills format](https://agentskills.io/specification):

```md
---
name: geospatial-report
description: Use when producing a cited geospatial analysis report.
allowed-tools: keyword_search semantic_search spatial_search
metadata:
  tags: geospatial, reporting
---

# Geospatial Report

Follow this workflow when the user asks for a report...
```

The model sees only names and descriptions until it calls `load_skill`, which returns the text and copies the skill's folder to where its code
runs, so `execute_code` finds the scripts. A skill of this repository is trusted like its code.

**Users** can make skills and tools too, for themselves or to share, in the page's Tools section. Their tools never run in the agent's own
process, only in the sandbox or on their own JupyterHub.

## Tests

```sh
python3 -m pytest rag_pipeline/tests/ -q
python3 -m pytest tests/ -q
python3 -m pytest MCP_server/ -q
```

They need no service and no key. Those that do are skipped unless `RUN_LIVE_BACKEND_TESTS=1`. The page has its own checks, in
`map-ui-prototype/`: `npx tsc --noEmit -p .` and the `check:*` and `browser:*` scripts of its `package.json`. CI runs all of this on every
pull request.

These scripts try one part each against real services:

```sh
python scripts/run_local_rag_test.py            # Search and an answer, with a check of each connection
python scripts/run_full_pipeline.py             # The same, showing each step
python scripts/check_neo4j_search.py            # The knowledge graph's three ways to search
python scripts/check_hallucination.py           # The audit of one answer
python scripts/check_memory_thread.py           # Several turns of one conversation
python scripts/check_mcp_install.py             # Whether the MCP server's packages are there
```

## Tracing with LangSmith

```sh
export LANGSMITH_TRACING=true
export LANGSMITH_API_KEY=your_langsmith_api_key
export LANGSMITH_PROJECT=i-guide-agent
```

Each turn's model calls and tool calls then appear there. What is sent includes the question and the results of the tools, so ask first
whether they may leave your machine.
