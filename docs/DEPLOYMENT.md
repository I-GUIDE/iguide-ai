# Deploying the I-GUIDE agent

Everything here is either enforced by a test in `rag_pipeline/tests/test_deployment_contract.py`
or was measured on this branch. Where a number appears, it came from a run — not an estimate.

---

## 1. What must be true before deploying

These are the settings whose absence produces a system that *looks* like it works. Each one has
a symptom that reads as something else, which is why they are listed with the symptom rather
than just the value.

| Variable | Value | If unset, the symptom is… |
|---|---|---|
| `AGENT_CHAT_API_KEY` | required | The service credential for callers without a browser (scripts, eval). A verified platform user (token mode) or demo mode is an alternative to it. **Unset disables the key check** outside token mode, where identity still refuses anonymous callers (prototype's model, kept by the 2026-10-01 integration); `/query` and `/query/batch` use the same check as the agent routes. |
| `AGENT_EXTRACTION` | unset (off) until enabled deliberately | **Intended.** Off, none of the extraction bundle is exposed: no method-library or staging tools, no library mount in the sandbox, no invariant gate, no run artifacts, no per-turn agent-KB join, and no prompt, tool description, capability clause or evidence view mentions any of them. (The rest of the 2026-10-01 merge is not behind this switch.) `1` turns the whole bundle on (`agent_runtime/extraction_flag.py`). On a compose deployment, turn it on by including `docker-compose.extraction.yml` (see §3), not with this variable alone: the override also mounts the library where the host's Docker daemon can see it. |
| `AGENT_CORS_ORIGINS` | explicit allowlist | Browser blocks every request from the prototype; looks like a dead backend. |
| `AGENT_KB_BACKEND` | `opensearch` | **Silently reads a local file store.** The symptom is "fewer results", which reads as a retrieval-quality problem, not a config one. The payload now names the backend and warns once, but set it. As it starts, the server logs which store it reads and how much is in it (`agent KB: …`). To see the same later: `docker compose exec agent-api python -m rag_pipeline.search.agent_kb`. |
| `AGENT_METHOD_LIBRARY_DIR` | a persistent host path, bind-mounted at the **identical** path (`docker-compose.extraction.yml`) | With `AGENT_EXTRACTION=1`: `kb_method_search` reports an empty library and the sandbox mount is missing — the agent concludes no such method exists. Worse under Docker-out-of-Docker: the default path is on a named volume the host cannot see, so the daemon mounts an **empty** directory. The methods are listed and none imports; a run that tries says so (`_diagnose_library_import`). |
| `OPENSEARCH_NODE` + credentials | cluster | Agent-KB arm returns nothing. |
| `FLASK_EMBEDDING_URL` | reachable embedder | A *wrong* URL is completely silent; the resolved value is logged once at first use. |
| `AGENT_SEARCH_TOP_K` | `20` | Retrieval window drops to 8; recall@20 was measured at **34/37**, recall@8 at 22/37. |
| `AGENT_INVARIANT_GATE` | follows `AGENT_EXTRACTION` | Unset, it follows the bundle (off by default). `1` forces it on, `0` off. Off: no `checks.json`, so no numeric claim is verified. |
| `AGENT_ARTIFACT_EMIT` | follows `AGENT_EXTRACTION` | Unset, it follows the bundle (off by default). Off: runs are not reproducible after the fact. |
| `AGENT_CODE_EXEC_IMAGE` | `iguide-codeexec@sha256:…` | See §2 — a tag is not a pin. |
| `LLM_PROVIDER` | `vllm` or `openai` | **Never `claude-cli`.** See §4. |
| `AGENT_ALLOW_WORKFLOW_EXEC` | unset / `0` | See §4. |
| `WEB_CONCURRENCY` | `1` | See §5. |

MinIO / platform credentials are **agent-side only**. They must not appear in the sandbox
container's environment or in the MCP service env. `--network none` in the sandbox is what makes
that a real boundary rather than a convention.

---

## 2. The sandbox image

Build and pin by **digest**, not by tag. `python:3.11-slim` resolves to different bytes next
month, so an artifact recording a tag records nothing about the environment that produced the
number in it.

```bash
docker build -t iguide-codeexec:latest sandbox/
docker image inspect iguide-codeexec:latest --format '{{index .RepoDigests 0}}'
```

Use the digest as `AGENT_CODE_EXEC_IMAGE`. `agent_runtime/artifacts.py::resolve_image_digest`
records it in every manifest; a reference that already contains `@sha256:` is passed through
unchanged, and one that cannot be resolved is recorded as `null` rather than omitted — "we could
not pin this" is information a replay needs.

The image bakes the geospatial stack (`geopandas`, `pyogrio`, `rasterio`, `pyproj`, `rtree`,
`contextily`, `mapclassify`) from wheels. Without it every session that touches a GeoDataFrame
pays a `pip install geopandas` before any work happens, and the library's strongest clusters are
all geospatial. The pyproj CRS database is warmed at build time because the invariant gate reads
`crs.axis_info` on every geometry frame, inside a container with no network.

---

## 3. Order of operations for a fresh environment

Each step has a check that tells you whether it worked, because most of these fail quietly.

0. **Turn the extraction bundle on** — in `.env`:
   ```bash
   COMPOSE_FILE=docker-compose.yml:docker-compose.extraction.yml
   AGENT_METHOD_LIBRARY_DIR=/a/persistent/host/directory
   ```
   then `docker compose up -d --build`. `COMPOSE_FILE` is the switch: the override sets
   `AGENT_EXTRACTION=1` and bind-mounts the library at the identical path, because agent-api
   starts sandboxes through the host's daemon. It does not disturb the watchdog, which acts by
   container name. Pick a directory that survives a reboot (not `/tmp`).
   *Check:* `docker compose config` fails without the path, and
   `docker compose exec agent-api env` shows `AGENT_EXTRACTION=1`.
1. **Create the agent indices** — `python scripts/create_agent_indices.py`.
   *Check:* 5 indices exist and the kNN dimension matches the embedder's real output. A
   mismatch fails at query time, not at creation.
2. **Build the method library** — inside agent-api, so it writes where the server reads:
   `docker compose exec agent-api python scripts/build_method_library.py --type notebook`.
   *Check:* `modules written` equals the non-alias unit count in `_registry.json`. They matched
   at 227/227 on this branch; a divergence means the registry kept entries for units that no
   longer exist, and a stale contract is worse than a missing one.
3. **Backfill the agent KB** — the extraction with `--targets opensearch,library`.
   *Check:* `agent_kb_search` returns a non-zero `count` and `backend: "opensearch"`.
4. **Smoke-test the sandbox mount, from inside agent-api**:
   ```bash
   docker compose exec agent-api python scripts/smoke_end_to_end.py --offline
   ```
   It drives the real executor, so the library is mounted exactly as a turn mounts it. A
   `docker run` from the host, which this step used to be, mounts the library from a host path
   and passes while every turn in the container gets an empty one.
   *Check:* section 1 shows "library path visible to the host", and section 4's "correct run
   verdicts pass" — a library import, inside a sandbox started the way a turn starts one. That
   sandbox's environment carries only `HOME` and `PYTHONPATH` (`build_argv`), so no MinIO or
   platform credential reaches it.
5. **Run the suite inside the built image**, not on the host. Host and image resolve different
   dependency versions; the drift was 3 packages when last measured.

---

## 4. Two settings that are security boundaries, not preferences

**`AGENT_ALLOW_WORKFLOW_EXEC` stays off.** `MCP_server/tools/generated_notebook_tools.py` is a
bare `exec()` of ingested third-party notebook source, in a process that has network access,
mounts the shared `agent_chat_files` volume, and carries cluster credentials. The method-library
path delivers the same reuse safely. Re-open this only if `_run_generated_manifest` is
re-pointed at `DockerCodeExecutor`.

**`LLM_PROVIDER=claude-cli` is development-only.** It shells out to a personal Claude Code
subscription. Anthropic's consumer terms restrict automated access to API-key access and
separately forbid making the account available to others, so it must not back a server handling
other people's requests. `test_deployment_contract.py` asserts it is absent from compose.

It is also *operationally* unsuitable regardless of terms: every supervisor step is a separate
subprocess, and a full code-executing turn took **several minutes** end-to-end when measured
through the prototype.

---

## 5. Single worker, deliberately

`WEB_CONCURRENCY=1`. The supervisor graph now compiles **with** a checkpointer, but under a
**per-run** namespace — deliberately not the conversation thread, because binding the
conversation would make a second turn resume the first, inheriting its `step`, `actions` and
`evidence` so a follow-up would start at step 8 and route straight to `done`.

Raising concurrency therefore needs more than flipping the number: it needs a *shared* (not
in-memory) checkpointer and a decision about turn identity. Until then use sticky routing and
publish the concurrent-session ceiling. Recoverability and cross-turn resumption look like the
same feature and are not.

**How many turns at once** ([stage 361](agent-architecture-changes.md#stage-361)):

| Variable | Default | What it limits |
|---|---|---|
| `AGENT_MAX_TURNS` | 8 | turns that work at the same time; 0 is no limit |
| `AGENT_MAX_TURNS_PER_USER` | 3 | the same, of one signed-in user |
| `AGENT_NOTEBOOK_KERNELS_MAX` | 6 | notebook kernels alive in the sandbox at once. An idle one takes about 70 MB, and one may take as much memory as a code run |
| `AGENT_NOTEBOOK_KERNELS_PER_USER` | 2 | the same, of one signed-in user |
| `AGENT_NOTEBOOK_KERNEL_IDLE_S` | 1800 | seconds after which a kernel that nobody uses is shut down |

The other turns wait in order, and their pages say so. When 32 wait, the next is told that the agent is busy.
A button that runs a tool, and the test run of a tool that somebody stores, count as turns. They give up after 20 seconds without a place.
Choose the numbers by what the machine and the model provider carry, not by the threads: the page's requests
wait on at most 40 of the server's 64. A client that sends no `turnKey` is different. Its response holds a thread for as long as its
turn works or waits. So with such clients and more than about 24 places, raise `--threads` too (the `CMD` of `rag_pipeline/Dockerfile`, and
the `gateway` service's command in `docker-compose.yml`).

**How much one person may send and keep** ([stage 391](agent-architecture-changes.md#stage-391)):

| Variable | Default | What it limits |
|---|---|---|
| `AGENT_UPLOAD_MAX_MB` | 500 | one upload, all its files together; 0 is no limit |
| `AGENT_FILES_MAX_MB_PER_USER` | none; 2,000 in `production` | a signed-in user's uploads and results together, and as much again for the data of their workflows |

Whoever has no room left is told how to make some: delete a conversation together with its files. nginx has a limit of its own for one request
(`client_max_body_size`). Keep it at `AGENT_UPLOAD_MAX_MB` or above, or its refusal comes first and says nothing helpful.

**How long a tool call may take** ([stage 382](agent-architecture-changes.md#stage-382)): 300 seconds, unless the tool has a limit of its own,
as code runs, notebooks and the embedding tools have. The turn then goes on without the call. Every call is a line of the log, and this
shows how long the calls of each tool took, beside the limit that they have:

```bash
journalctl CONTAINER_NAME=agent-api --since "7 days ago" | docker compose exec -T agent-api python -m agent_runtime.tool_limits
```

Set another limit in `.env` with `AGENT_TOOL_TIMEOUTS=web_fetch=60,overpass_search=240`, or under `tools` in the release's profile. 0 is no limit.

**Whether every tool works on this server** ([stage 405](agent-architecture-changes.md#stage-405)): this calls each tool once, with small
made-up data whose right answers are known, and with the services that this server names. It asks no model, takes a few minutes, and deletes what it
stored. Run it after a deployment, and whenever a service has moved. The exit code is 1 when a tool failed or answered wrongly.

```bash
docker compose exec agent-api python -m agent_runtime.tool_check
```

Name tools to try only those. "not here" is a tool that no turn of this server has, because a switch or the release leaves it out.

**How many processors a calculation takes** ([stage 387](agent-architecture-changes.md#stage-387)): a code run gets two (`AGENT_CODE_EXEC_CPUS`)
and one calculation thread for each. The agent's own tools and the text model behind the search calculate with one thread, set in their images.
`OMP_NUM_THREADS` in `.env` sets another number for both. More threads are faster only while processors are idle.

**To update, use `deploy/update.py`** on the machine that the agent runs on ([stage 380](agent-architecture-changes.md#stage-380)). A restart ends
every turn under way, so this waits for them. It builds the images while the agent works, has it take no new question, lets the turns under way
end, starts what has changed, and waits until the agent answers. Whoever asks something meanwhile reads that the agent is being updated, and the
page sends the question again until it is answered.

```bash
git pull --ff-only
```

```bash
deploy/update.py
```

- **After a change of `.env` alone** leave the build out: `deploy/update.py --no-build`. Name a service to replace only that one, as in
  `deploy/update.py --no-build agent-api`. The services that it depends on are then left as they are, and the outage is shorter.
- **Behind the gateway, `.env` has to name the gateway's files and its profile.** The command knows what `docker compose` knows in this checkout. Without
  these lines it says that the gateway is missing, and changes nothing.

  ```bash
  COMPOSE_FILE=docker-compose.yml:docker-compose.gateway.yml:docker-compose.gateway-secrets.yml
  COMPOSE_PROFILES=gateway
  ```

- **If the turns do not end within 35 minutes** (`--wait`), nothing is changed, and the agent takes questions again. `--now` ends them without waiting.
- **It does not wait for** an admin's run, which the next server takes up, for an upload, or for a live notebook kernel, whose variables are lost.
- **An agent from before stage 380 cannot be paused.** The command says so and changes nothing. For that one update build first, wait for a moment
  without a turn, and use `--now`. (An agent from before stage 361 does not count its turns either. Look in its journal for one that has not ended.)

  ```bash
  docker compose build
  ```

  ```bash
  until curl -s http://127.0.0.1:3500/health | grep -Eq '"turns": ?\{"waiting": ?0, ?"working": ?0\}'; do sleep 5; done; deploy/update.py --no-build --now
  ```

A restart by other means (`docker compose restart`, the watchdog, a reboot) ends the turns under way, and their pages say so.

**To back up what the agent keeps, use `deploy/backup.py`** ([stage 395](agent-architecture-changes.md#stage-395)) with a folder on another
disk, made for it, that only the people who run the server can read: it holds what users wrote and uploaded. The agent goes on working. After the first one, a backup
takes the time and the room of what is new. The newest 14 are kept (`--keep`).

```bash
deploy/backup.py /media/backups/agent
```

For one every night, add this line to the crontab of somebody who may use Docker, with the paths of the server:

```
17 3 * * * cd /path/to/iguide-ai && deploy/backup.py /media/backups/agent >> /media/backups/agent.log 2>&1
```

To bring one back, look up its name with `--list` and run this. It says which services to stop first, and `docker compose start` with the same names starts
them again. What the store held until then is kept in it as `replaced-<time>/`.

```bash
deploy/backup.py /media/backups/agent --restore 2026-12-23T031702
```

`--restore-database` does the same for the knowledge base's record. Not in a backup: `.env`, which has to be kept somewhere safe by hand, and the conversations that the
page lists, which are in the platform's OpenSearch.

---

## 6. Verifying a deployment

```bash
pytest rag_pipeline/tests/test_deployment_contract.py rag_pipeline/tests/test_api_auth.py -q
```

Then, against the running service:

| Check | Expected |
|---|---|
| `POST /agent/chat` with no key | 401 |
| `POST /agent/chat/stream` with a key | SSE stream ending in a `result` event |
| A geospatial question | answer, plus `checks.json` in the run's artifact directory |
| A deliberately geographic-CRS buffer | `verdict: fail`, and the answer carries the ⛔ caveat *with the remedy text* |
| A correct reproject-then-measure run | `verdict: pass` and **no** caveat |

That last row matters as much as the one above it. A gate that flags correct runs trains its
reader to ignore it, and then it is worse than absent — it cost real work and buys nothing.

The last three rows need the extraction bundle on (§3, step 0). With it off — the default — there
is no gate, so no `checks.json` and no verdict, and their absence is correct rather than a fault.

---

## 7. What is knowingly not covered

- **Retrieval ranking for the method library** is token overlap with no IDF. It is adequate at
  227 units and is the first thing to index properly as the corpus grows.
- **Non-notebook element types** contribute few callable units; extraction coverage is the
  binding constraint on the library's breadth, not the extractor's correctness.
- **The `analyze` peer was not retired** (planned as M5). Across 7 live runs, analyze↔code
  ping-pong was **0**, so the exit criterion was already met and the change would have bought
  nothing for 44 sites of orchestration-core risk. Tagged `pre-m5-analyze-retire`.

---

## 8. The gateway's services and their secrets

The gateway is optional. Its services are under compose's `gateway` profile, all but the egress proxy.
That one has a profile of its own, `egress`, for a deployment that gives code in the sandbox a network
(`AGENT_CODE_EXEC_EGRESS`). No release does (stage 368). The headers of
`docker-compose.gateway.yml` and `docker-compose.gateway-secrets.yml` say how to start them and which
secrets to move out of `.env`. Those go in `gateway.env`, beside `.env` and git-ignored. agent-api is
never given that file.

Fill in the one file. The split is made as each service starts: `gateway/own_secrets.py` lists the
secrets each one reads (`READS`) and starts it without the rest. So the egress proxy, which untrusted
code connects to, does not hold the model keys.

- **The first line of a service's log names what it was started without.** If a service reports a
  missing key that `gateway.env` has, look there. A secret the code newly reads has to be added to
  its row.
- **Put no password inside a URL setting** (`https://user:password@host`). Secrets are recognised by
  the variable's name.
- **agent-api stops being root.** `shared-files`, which runs once at each `up` and ends, gives `appuser`
  what root wrote in the file store and in `/tmp/iguide_codeexec`. Use `deploy/update.py`
  ([section 5](#5-single-worker-deliberately)), so that no turn is under way then: what the old agent-api writes after that
  step stays root's until the next `up`. Going back to `docker-compose.yml` alone needs nothing, since root can write either.
- **Admin mode's images are named for both services** (stage 353). Behind the gateway code-exec starts the containers that
  check, open and try a change, and the browser that opens a draft's page. `.env` gives `AGENT_ADMIN_TEST_IMAGE`,
  `AGENT_ADMIN_FRONTEND_IMAGE` and `AGENT_VIEW_CHECK_IMAGE` to agent-api and to code-exec, so set them there, build the images on
  that host and recreate both. Where one is missing, admin mode's page says which. With an agent per user, `AGENT_POOL_ENV`
  has to list `AGENT_VIEW_CHECK_IMAGE`, or create mode does not open a draft's page. The image for the page holds the packages of
  `map-ui-prototype/package-lock.json`: build it again whenever that file has changed, since no change to the page is checked until then.
- **A second model looks at the page that admin mode changed** (stage 408), because the one that writes the change reads text only.
  It is Lumen's `gemma-4-31b-it`, with the key and the coins of `LUMEN_API_KEY`, and gets pictures of the page with sample answers on
  it, and what an admin attached. In token mode Lumen is not offered: name another in `AGENT_VISION_PROVIDER` and `AGENT_VISION_MODEL`.
  Without one, admin mode still shows the admin its pictures. The same model answers users' questions about their own pictures.
- **QGIS works in a container too, with and without the gateway** (stage 370). It starts from the agent's own image, which has it, so there is
  nothing to build or name. `AGENT_QGIS_IMAGE` in `.env` names another. `.env` must not set `PROJ_LIB`, `PROJ_DATA` or `GDAL_DATA`: with the
  system's copy, which QGIS needed as a child of the agent, rasterio in the agent finds no coordinate system.
- **A change's checks run at the same time** (stage 356), and the agent's own tests in as many parts as the host has room
  for: three quarters of its processors, 2 GB of free memory for each, at most 8. `AGENT_ADMIN_TEST_PARTS` in `.env`
  sets another number. Users' turns come first where both want the processors.
- **A deployment can hold admin mode to plugins** (stage 355): `"admin": {"scope": "plugin"}` in its profile
  ([section 11](#11-the-releases-rules)). Without it, an admin's change may touch all that can be checked. The page says which.
- **Users' own keys need a key pair**, where code in the sandbox has a network. `python -m gateway.egress.keys` prints one. The private half
  goes in `gateway.env` and the public half in `.env`. Compose already names where the egress proxy
  writes the CA bundle runs trust (`AGENT_CODE_EXEC_EGRESS_CA`, a bind at `/var/lib/iguide-egress-ca`
  shared by `egress-proxy` and `code-exec`); without that shared path the proxy exits at startup once
  the private half is set. Leave both as compose ships them.

## 9. The GitHub account that opens pull requests

Admin mode proposes a change as a draft pull request. With a GitHub App registered for the deployment, each admin connects their own
account on the admin page, and the pull request opens in their name (stages 207 and 359). Without one, only the shared
`AGENT_ADMIN_GITHUB_TOKEN` can open one, in one name for everybody. With neither, a change can be made, checked and tried, and not
proposed.

**Registering the App** needs somebody who owns the GitHub organization, or whom it lets manage its apps: the organization's Settings,
Developer settings, GitHub Apps, New GitHub App.

| Field | What to give |
|---|---|
| Callback URL | the address the page is opened at, without what follows a `?`, such as `https://agent.example.org/`. It has to match to the last character. Up to 10, one for each address |
| Expire user authorization tokens | on, as it is by default. A token then ends after 8 hours, and an account not used for 6 months has to be connected again |
| Request user authorization (OAuth) during installation | off. The admin page asks |
| Webhook, Active | off. Nothing here listens |
| Repository permissions | Contents and Pull requests: read and write. Checks and Actions: read, to show GitHub's own checks and what a failed one printed |
| Where can this GitHub App be installed? | Only on this account. Then only members of the organization can connect, so an admin has to be one |

Install it on this repository only, and generate a client secret.

**Three settings**, in `gateway.env` where agent-api holds no secrets ([section 8](#8-the-gateways-services-and-their-secrets)), and in `.env` elsewhere:

- `AGENT_GITHUB_APP_CLIENT_ID` and `AGENT_GITHUB_APP_CLIENT_SECRET`, from the App's page.
- `AGENT_GITHUB_LINK_KEY`, which the accounts are sealed with at rest. Make one with
  `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`. After it is changed, each admin has to
  connect again.

**Protect the branch that changes go into**, with a rule on GitHub that asks for a review. A token can do what both the App and the person may do, and
whoever may write contents may push to a branch, or merge into it, unless a rule stops them. Admin mode does neither, but the
rule holds whatever this code does.

## 10. JupyterHub, as each user

With these settings the agent works on the platform's JupyterHub in the account of whoever is asking: their files, commands, notebook
kernels and environments (stages 193 and 362). A deployment without them has none of it. Nobody configures an account or a token. The
user's platform sign-in signs in at the hub, and the hub makes a token for that user's own server, which ends after an hour.
It is also the only place where users' code has a network (stage 368).

| In `.env` | Value |
|---|---|
| `AGENT_PLATFORM_JUPYTER_URL` | the hub's address, such as `https://jupyter.example.org`. It has to be https |
| `AGENT_PLATFORM_JUPYTER_AUTH` | `jwt` |
| `AGENT_PLATFORM_JUPYTER_JWT_COOKIE` | the cookie that the hub reads the platform's token from, where it is not the platform's own (`JWT_ACCESS_TOKEN_NAME`) |
| `AGENT_NOTEBOOK_KERNEL` | `hub`, for notebooks to run there too. Without it they run in the sandbox. A profile can hold this one ([section 11](#11-the-releases-rules)) |

- **Behind the gateway** the front signs in at the hub, and the agent asks it for the token (`AGENT_GATEWAY_URL`, which compose sets). So
  the front needs the first three as well, and has them where both read `.env`. It also has to reach the hub over the network, as the agent does.
- **With an agent per user**, `AGENT_POOL_ENV` has to list all of these that are set, and `AGENT_GATEWAY_URL`, which the front then needs too.
- **The hub** has to accept the platform's token (its JWT authenticator), and let a user make a token that lasts an hour. JupyterHub does
  unless `token_expires_in_max_seconds` is set lower.
- **Someone the hub does not let in** has no hub here for ten minutes: none of its tools, and their notebooks run in the sandbox. Then the agent
  tries again. So letting them in at the hub needs no change here. A hub that is down turns nobody away, and the agent says that it is down.
- `AGENT_PLATFORM_JUPYTER_USER` and `AGENT_PLATFORM_JUPYTER_TOKEN` are the other way: one account that everybody shares, for a test
  account. The tools that work on files and run code refuse it outside local and dev mode.

**To check it**, open the page signed in, and then the Hub section of the left panel. It lists the user's own home.

**For the security review.** On the hub, code and commands have the user's files and the hub's network, which the sandbox does not give them.
They are written by a model that may have read untrusted text. What stands between is a question to the user, with all of the code or
command, before each run (`hub_shell`, `hub_run_code`, and any file replaced or deleted). Look at these:

- that question, and that what runs is what was shown (stage 363);
- the switch "Code on JupyterHub", which moves a conversation's code there;
- that the agent may propose a run there without the switch, for code that needs a network or a package the sandbox cannot have (stage 368);
- `auto_approve`, a plugin that a user may install, which answers that question for commands it takes for harmless, or for almost all at
  the level that the user confirms. It answers for code (`hub_run_code`) only at that level, only after
  a check of the program, and only in a conversation whose code the user has put on the hub. `AGENT_PLUGINS_DISABLED=auto_approve` leaves it out.

## 11. The release's rules

What a deployment allows is one file, its profile: which plugins it has, who may do what, what a person may spend, and what code may reach (stages 153
and 365). `AGENT_PROFILE` in `.env` names it. The two for a release are in `deploy/profiles/`:

| Profile | Who uses it | Who makes tools | Sharing | Code has network |
|---|---|---|---|---|
| `production` | contributors and above, and people let in by name | admins, and people named for it | off | no |
| `beta` | admins, and people let in by name | the same | off | no |

Without `AGENT_PROFILE` nothing changes: every plugin, contributors use the agent, everyone signed in makes and shares tools.

- **`access`** takes `use`, `create`, `share` and `moderate`. Each names a platform role, which means that role and those above it, or `everyone`, or `nobody`.
- **`settings`** takes the limits and switches listed in `agent_runtime/plugins/profile.py` (`SETTINGS`). Secrets and addresses stay in `.env` and `gateway.env`.
- **To change one line without a new image**, put the JSON itself in `.env`, in single quotes:
  `AGENT_PROFILE='{"extends": "production", "settings": {"AGENT_DAILY_CREDIT_LIMIT": 5}}'`
- **A process stops at its start where `.env` says something else** than the profile about the same setting, and names both values. Take the line out of `.env`.
- **The boot log says what holds**: `Profile:`, `Who may, by role:`, `Settings from the profile:` and `Plugins left out:` in agent-api, and one line in each
  service of the gateway.
- **After a change**, recreate agent-api and the gateway's services together, so that they hold the same limits. The images carry the profiles, the egress
  proxy's too, so a changed file needs them built again.
- **With an agent per user**, each gets `AGENT_PROFILE`, `AGENT_MODE`, `AGENT_PLUGINS_DISABLED` and `AGENT_RULES_FILE`, whether or not `AGENT_POOL_ENV`
  lists them. List there whatever else `.env` sets for the agent, and mount the rules file (`AGENT_POOL_MOUNTS`).

**Letting people in.** Someone without access presses "No access" at the top of the page and writes who they are. An admin sees the request in the Admin section,
under People, and allows or declines it. There an admin also names somebody for making tools or for reviewing, sets what one person may spend in a day,
and takes them off again. The list is `access/people.json` in the file store.

**What people list for everyone** waits until a moderator approves it (stage 367): every skill, tool, subagent and workflow, and every new version of
one. Moderators are content moderators and above, and the people an admin named for reviewing. They find what waits in the Tools section, under Review,
and what people reported with it. So before a release opens sharing, name the moderators. With sharing off, only workflows can be listed, and only by moderators.

## 12. Signed-in users

A release is for people who sign in on the platform: conversations and files are their own, and the profile's rights go by their role on the platform
([section 11](#11-the-releases-rules)). That needs `AGENT_MODE=token`. Without it the mode is `dev`, which identifies nobody, and a server whose profile says who
may use the agent does not start there: it would answer whoever has the API key.

| In `.env` | Value |
|---|---|
| `AGENT_MODE` | `token` |
| `PLATFORM_TIER` | `dev` or `prod`: the platform that people sign in on. It decides the page they are sent to, where their sign-in is renewed, and who is asked about a caller |
| `JWT_ACCESS_TOKEN_NAME` | the name of that platform's cookie, `jwt-access-token-dev` or `jwt-access-token-prod`. The boot log says when it does not fit the tier |
| `AGENT_TOKEN_VERIFY` | `introspect`: the platform is asked who each caller is. Without it the caller's token is checked here, with `JWT_ACCESS_TOKEN_SECRET`. That secret can make a sign-in for anybody on the platform, so do not put production's on this host |

Behind the gateway the front signs people in, from the same settings.

**On the platform's side**, two lists have to know this deployment: the origins that its backend lets renew a sign-in, or people are signed out as soon as their token
ends, and its frontend's `redirect-whitelist.json`, or they do not come back here after signing in. The page has to be served under the platform's own domain,
or the browser does not send the cookie.

**A caller without a browser**, such as a script, sends `AGENT_CHAT_API_KEY` instead, and is nobody: it has no conversations or files of its own.

**To check it**, open `/agent/whoami` in the browser that is signed in. It says who you are, or why not.

## 13. A load test

It shows whether a server holds as many people at once as you expect, and it gives the numbers from which `AGENT_MAX_TURNS`, `AGENT_MAX_TURNS_PER_USER`,
`AGENT_DAILY_CREDIT_LIMIT` and the coin pool are set. Run it on staging, with the settings of the release. **It spends real model credits**, and on the deployment that
people use, their questions would wait behind these.

```bash
export LOAD_TEST_TOKENS_FILE=~/load-test-tokens     # one platform token on each line, readable by you alone
python -m gis_harness.load_test --base-url https://<staging> --at-once 2 --turns 4      # first a small one
python -m gis_harness.load_test --base-url https://<staging> --at-once 8 --turns 40
```

- **Accounts.** One person may have three turns at once in the `production` profile, so eight at once need three accounts. Each has its daily limit too: raise it for them
  (Tools > People, as an admin), or the test ends in refusals.
- **Tokens** are good for an hour. Take them just before, and delete the file afterwards.
- The command ends with 1 when the test did not pass. `gis_harness/runs/load-<time>/summary.md` says why, and `turns.jsonl` has each turn.
- Look at the journal of the agent for the same time: `Live kernel ended for …` says how many kernels are left, and there are the time-outs and warnings that no user sees.
