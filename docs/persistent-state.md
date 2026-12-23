# Where state lives

A reference for the places this agent keeps data, what each one holds, who owns it and what
reclaims it. Companion to [`agent-architecture-changes.md`](agent-architecture-changes.md), which
records *why things changed*; this one records *what is true now*.

Figures are from the deployment on 2026-09-18 and are there to give a sense of scale, not to be
kept current. The layout is the durable part.

**Re-checked on 2026-10-03.** Locations come from the running deployment. It is on
`PLATFORM_TIER=prod`, so conversations and traces live on the prod cluster, `149.165.155.195`.
Behaviour comes from `prototype`, which is ahead of the deployment: the VM still runs `5ae6d92`
(2026-09-22). Wherever a change below landed after that, the text gives its date, and it is
not live until the next deploy.

**Re-checked on 2026-10-10** for the agent's knowledge-base record (section 6) and the method
library. The VM then ran `prototype` at `23cfd02`, which includes the extraction merge (PR #83,
2026-10-08), and both were switched on there on 2026-10-08 at 18:33Z.

---

## At a glance

| Store | Where | Holds | Owner check | Reclaimed by |
| --- | --- | --- | --- | --- |
| Conversations | OpenSearch index `chat_memory` | agent memory + the client's view | `owner_id` on the document | only its owner's delete (S9.13), which leaves a tombstone (S9.14) |
| Turn traces | OpenSearch index `chat_traces` | raw events, one document per turn | `owner_id`, via the conversation | deleted with their conversation (S9.13) |
| Files | Docker volume at `/app/agent_chat_files` | uploads, outputs, QGIS jobs | `owner_id` in the record | `AGENT_FILE_RETENTION_DAYS` (**disabled**) |
| User examples | the same volume, `/app/agent_chat_files/examples/` | examples users wrote for the Workflows section: definitions, their data files, each user's "Shared with me" list | `owner_id` on the definition; share token; everyone reads the version a moderator approved (Stages 73 and 367) | only the owner's delete; capped at `AGENT_EXAMPLES_MAX_PER_USER` |
| Users' skills, tools and subagents | the files volume, `/app/agent_chat_files/skills/` | what users made or fetched, each version's files, who installed what, reports to moderators, notices to owners (Stages 115 and 367) | the same three as for examples | only the owner's delete; capped at `AGENT_SKILLS_MAX_PER_USER` |
| Code workspaces | `/tmp/iguide_codeexec`, bind-mounted | one working dir per conversation | keyed by conversation and caller (S9.15) | 72-hour TTL |
| Conversation log | the files volume, `/app/agent_chat_files/conversation_log/` | what a conversation needs to continue: each loop thread's messages, its compaction, the turns, attached file ids and the ledger. On where `AGENT_CONVERSATION_LOG=1`, which `docker-compose.yml` sets (Stage 135) | the file is named by a digest of the owner's thread key (S9.15) | its conversation's delete; `AGENT_CONVERSATION_LOG_TTL_DAYS` (30) since the last write |
| Turns' events | the files volume, `/app/agent_chat_files/turn_streams/` | what each turn told its page, numbered, so that a page can leave a turn and come back to it (Stage 361). Behind the gateway the front writes them | `owner` in the log's first line | its conversation's delete; 7 days after its last event |
| Pause for an update | the files volume, `/app/agent_chat_files/pause.json` | since when the agent takes no new question, and until when at the latest (Stage 380) | none | `deploy/update.py`, which wrote it. Left behind it does nothing: it is over after ten minutes, and holds no server that started later |
| Admin runs | the files volume, `/app/agent_chat_files/admin_runs/` | a change that an admin asked for: its record, the whole change as a patch, its timeline, pictures of the page, and the files that came with its messages (Stages 168 and 358) | `owner` in the record | that admin removing it from the list; one with a pull request stays |
| People let in by name | the files volume, `/app/agent_chat_files/access/people.json` | who an admin let in or named for a right, and who asked for one, with the note they wrote (Stage 365) | none: only an admin's requests read or change it | an admin taking the person off the list |
| Admins' GitHub accounts | the files volume, `/app/agent_chat_files/github_links/` | who each admin is on GitHub, and the tokens it issued for them, sealed with `AGENT_GITHUB_LINK_KEY` (Stage 207). Behind the gateway the front writes them and agent-api cannot open them (Stage 359) | `owner` in the record; the file is named by a digest of it | that admin disconnecting the account |
| Browser cache | IndexedDB `iguide-map-ui` | the client's own copy | `ownerId` on the record | never (per browser) |
| Operational records | host journal; `/var/log/iguide-agent/incidents/` | container logs; one evidence bundle per watchdog incident | host access only | journal capped at 3 GB; newest 60 bundles |
| Agent KB record | Postgres, compose service `agent-db`, volume `agent_db_data` | what extraction produced: elements, notebook blocks, method units, publication specs, dataset files | none: a shared corpus the agent only reads | nothing; nothing writes it either |
| Method library | a host directory bind-mounted at the same path (`AGENT_METHOD_LIBRARY_DIR`) | the importable `iguide_methods` package the sandbox mounts read-only | none | nothing |

Two of these grow without bound by design; see [Nothing reclaims](#nothing-reclaims). Under
`AGENT_MODE=local` the first two are never written at all — see [Local mode](#local-mode).

---

## 1. Conversations — OpenSearch

**Index** `chat_memory` (`OPENSEARCH_MEMORY_INDEX`), on the prod cluster `149.165.155.195` since
the deployment moved to `PLATFORM_TIER=prod` on 2026-09-22. The host comes from `OPENSEARCH_NODE`
when set, otherwise from the tier — `PLATFORM_TIER=dev` names dev's cluster, and prod names none,
so a production deployment cannot silently inherit dev's. That is why the deployment names
`149.165.155.195` in `OPENSEARCH_NODE` explicitly. One document per conversation, document id =
the `memoryId` the client and the agent share.

> **Host and credential both come from the tier**, so flipping `PLATFORM_TIER` moves them
> together. Set `OPENSEARCH_USERNAME_DEV` / `OPENSEARCH_PASSWORD_DEV` (and the `_PROD` pair);
> the bare `OPENSEARCH_USERNAME` / `OPENSEARCH_PASSWORD` remain as an un-tiered fallback and are
> flagged at boot when a tier is set, because on a host that switches tiers they are the trap:
> the cluster moves and the password does not, and the 401 reads as a network problem.
>
> Note the precedence is the **reverse** of the URL rule. For a URL the tier supplies a value and
> `PLATFORM_*_URL` overrides it; for a credential the tier supplies no value at all — secrets are
> never in this repository — so the tiered name is simply the more specific one. A tiered pair is
> selected whole or not at all, so a username for the tier and a password from the bare variable
> can never combine into two different accounts.
>
> **Which cluster, and why it is a tier fact.** Dev's OpenSearch moved from `149.165.155.195` to
> `149.165.155.135` on 2026-09-18, and `OPENSEARCH_NODE` stayed pinned to the old host. That host
> kept answering and kept accepting writes, so nothing failed — the agent simply went on reading
> and writing a cluster nobody maintained. The tier now names the cluster, and an explicit
> `OPENSEARCH_NODE` that disagrees with it is logged at boot rather than obeyed in silence.
>
> **Then it stopped accepting writes.** On 2026-09-22 the old cluster crossed the 95% flood-stage
> watermark and OpenSearch set `read_only_allow_delete` on `chat_memory`. Reads kept working, so
> nothing looked broken: turns streamed complete answers, the history list rendered, and every new
> conversation was silently lost. The only trace was one `429 cluster_block_exception` per turn,
> caught on purpose so a storage failure never costs someone their answer. **Four days of
> conversations were lost this way before anyone asked.**
>
> The 1,274 existing documents were copied to `149.165.155.135` (ids preserved — `memoryId` *is*
> the `_id`), verified for the `owner_id.keyword` subfield the list query needs, and
> `OPENSEARCH_NODE` was removed so `PLATFORM_TIER=dev` supplies the host. Copy first, switch
> second: dev's `chat_memory` was empty, so flipping first would have emptied the history UI.
>
> The lesson worth keeping is not about disk. A write path that fails silently while the read path
> succeeds is indistinguishable from a working system from the outside — no error reached a user,
> a log anyone watched, or the health check. If storage failure is survivable by design, it has to
> be *visible* by design too.
>
> **Then the deployment moved to prod** (2026-09-22). `PLATFORM_TIER=prod` with `OPENSEARCH_NODE`
> naming `149.165.155.195`, the cluster that had gone read-only. Its space was freed first, and
> the switch waited for proof rather than a status: red to yellow, no write-blocked index, a real
> write answering 201. The two clusters do **not** hold the same conversations. At the switch,
> `.135` had 1,281 and `.195` had 1,274, so the seven written to dev after the copy are visible
> only from a dev-tier deployment. The tier owns the conversation store, and moving tiers is not
> a migration.

```
chat_history        the AGENT's memory: what was asked and answered, context for the next turn
session_snapshot_json
                    the CLIENT's view, as ONE JSON string: messages, layer descriptors,
                    fileIds, region, model (since M8.77; see below)
session_snapshot    the same record as an OBJECT, where it was stored before M8.77. Read,
                    never written; null once the conversation is saved again
conversationName    title, mirrored from the snapshot so the list can sort and label without
                    opening a transcript
owner_id            the platform user id (a CILogon URL)
threadId            the agent thread this conversation continues
messageCount        counts live on the DOCUMENT so a sidebar of fifty titles does not have to
layerCount          fetch fifty transcripts to count them
fileCount
createdAt  updatedAt
```

### The two halves are written by different things

`chat_history` comes from `create_memory` / `update_memory`, during a turn. The client record
comes from `save_session_snapshot`, when the client PUTs its record at the end of a turn. **A
document can have either without the other**, and that asymmetry is load-bearing:

- `GET /agent/conversations` lists documents that have **both** an `owner_id` match and a client
  record (`exists` on `session_snapshot_json` or `session_snapshot`). Listed therefore means
  *restorable*.
- `GET /agent/conversations/<id>` serves the snapshot, and 404s without one.

### Who deletes a conversation

Only its owner, through `DELETE /agent/conversations/<id>` (S9.13), which the map UI's History ×
calls in token mode. It replaces the whole document, so both halves go: the agent's memory and the
client's record. It also removes every `chat_traces` document of the conversation, first (see
1b). Nothing else deletes from this index. No retention applies, and no age-based sweep runs.

**What is left is a tombstone (S9.14).** The document is overwritten with `{"deletedAt": <time>}`,
not removed: no owner, no content. With the slot left empty, the next write to that id re-created
the conversation. That write could come from another tab's first turn, which names it by
`threadId`, from a `memoryId` turn or the end-of-turn PUT under `AGENT_TOKEN_STRICT=0`, or from a
turn already in flight. Every path that writes a conversation reads the id first, and now refuses
a tombstone:
- `assert_owner`, so every route answers 404, including to the owner;
- `get_or_create_memory`, `update_memory` and `save_session_snapshot`, for callers with no
  identity and for a turn that passed the edge before the delete;
- `save_turn_trace`, which skips the trace rather than leave an orphan.

To a reader (`get_memory`, the list) a tombstone is not there. Tombstones are never reclaimed. Each
holds less than the deletion's own log line, and a conversation id is a random UUID that nothing
legitimately reuses.

- **Refused callers.** The route is refused (403 `identity_required`) to a caller with no
  identity: dev, demo or the service key.
- **Unowned documents.** It never deletes an unowned document, even while
  `AGENT_TOKEN_STRICT=0`.
- **Other ids.** Another user's id and an unknown id both answer 404.
- **Logging.** Each deletion is logged as id, owner and trace count.
- **Files.** It does not touch the files the conversation used (section 2). A file id is a
  download link that answers and other conversations may still hold.

The snapshot is **stored, not rebuilt**. `sessionStore.ts` was written server-shaped on purpose,
and reconstructing the client's view here would duplicate its layer-descriptor rules in a second
place where they would drift.

### Writes wait to be searchable

`save_session_snapshot` writes with `refresh="wait_for"`. OpenSearch is near-real-time — an
indexed document is not searchable until the next refresh, about a second — and the client's very
next action is to re-list. Without this the save lands and the immediate list does not see it.

### Size limit

A snapshot over `AGENT_SESSION_SNAPSHOT_MAX_BYTES` (default 5,000,000) is refused with
`SnapshotTooLarge` rather than silently truncated. The limit is read at call time, not frozen at
import, so it can be raised without a restart. Since M8.77 it counts the UTF-8 bytes of the
string actually stored.

### The record is stored as text, never as fields the index maps

**The rule: a payload whose shape a tool or a model decides never goes into a dynamically mapped
field.** `chat_memory` has no explicit mapping, so OpenSearch types each field from the first
document that carries it, and a document that disagrees is refused *whole*.

Until M8.77 the client's record went in as an object, and the record carries each answer's
`agent_result`: tool arguments and tool results, whose shape is decided per turn by the tool and
the model. On **2026-10-08 21:36:39 UTC** `overpass_search` sent `bbox` as the string
`"-87.93,41.87,…"`, where an earlier conversation had sent a float array, and the save came back

```
PUT /agent/conversations/sess-07bc717f-… 500
mapper_parsing_exception: failed to parse field [session_snapshot.messages.response.agent_result.
orchestration_result.analysis_results.tool_calls.args.bbox] of type [float] … value: '-87.93…'
```

The conversation document existed with **0** snapshot messages, so the turn never reached
History, and the client was told nothing it showed the user. Any turn whose tool payload took a
different JSON type from one already seen would have been lost the same way. The live mapping,
read that evening (`GET chat_memory/_mapping`, 1,722 documents):

- **300** leaf fields, **266** of them under `session_snapshot`, **181** under `agent_result`
  alone;
- **559** fields counted toward the index's **1,000**-field limit (`.keyword` sub-fields
  included). Every new argument name or result key added more, and past the limit *every* save
  fails, not only the odd one;
- typed traps already in place beside `bbox`: `layers.style.fill` is `long` (a hex colour is
  refused), `opengeodata_results.datetime` is `date`, `region.coordinates` is `float`, and the
  properties of inline GeoJSON features are mapped by name.

Since M8.77 `save_session_snapshot` stores the record as **one JSON string in
`session_snapshot_json`**. A string has one type whatever it holds, so no record can conflict
with another and none adds a field. Nothing searches inside the record: the list filters and
sorts on the document's own fields (`owner_id`, `updatedAt`, the counts), which keep their fixed
types. The same write sets the old `session_snapshot` object to null, so a conversation holds one
copy of its record. Reading prefers the string and falls back to the object, so a conversation
not saved since still opens and lists, and `GET /agent/conversations/<id>` returns exactly the
shape it did before. The client (`agentClient.ts`, `restoreSession`) is unchanged.

Measured on a disposable OpenSearch 2.14.0 (prod's version) created with the exact live mapping:
the old object shape of the 21:36 record is refused with the same `…tool_calls.args.bbox` error;
the new writer stores the float-array record, the string record, and the string record over the
float-array one, and each reads back identical when compared as JSON. A legacy object document opens and
lists, re-saves to `session_snapshot: null` plus the string, and an untouched one still lists. A
4.8 MB record stores. Thirty saves with thirty different argument shapes added no field beyond
`session_snapshot_json` (`text` + `.keyword`). `test_snapshot_mapping.py` runs the same checks
against a fake that keeps each field's first type, from the live mapping and from an empty index.

**Not fixed by this, and why.** The 266 old fields stay in the mapping until the index is
rebuilt, because a field cannot be removed in place; the 1,000-field limit now has about 440 to spare
and no writer that grows it. `session_snapshot_json` is analysed as text, which indexes words
nobody searches. The better long-term shape is a new index with an explicit mapping
(`dynamic: strict` at the top level; the record under a field with `"index": false`, or an object
with `"enabled": false`), copied with `_reindex` and swapped in behind an alias. That changes the
prod cluster, so it is the user's call; the proposal is in the M8.77 PR.

### The other writers to this cluster

Audited 2026-10-08 for the same pattern:

| writer | field | shape decided by | state |
| --- | --- | --- | --- |
| `save_session_snapshot` | the client record | tools and models | fixed here (M8.77) |
| `save_turn_trace` | `chat_traces.events` | tools and models | fitted to the mapping since M8.74 |
| `update_memory` | `chat_history[].elements` | search results | latent: every live caller passes `[]`; the 14 mapped `elements.*` fields come from older writers |
| `update_rating` | `chat_history[].ratings` | the caller | latent: no caller left in the server; `ratings.*` are `long`, so a word would be refused |
| `create_memory`, `get_or_create_memory` | document fields | this code | fixed shape |
| `extractors/emitters/opensearch_emitter.py` | KB index `extracted.*` | the extraction analyzers | explicit mapping above `extracted`, dynamic below it by design; a separate writer, not changed here |

The file metadata store is not on this cluster: it is one JSON file per record on the Docker
volume (§2), and does not have a mapping to conflict with.

### What the numbers looked like

**1,264 documents, 5.27 MB — of which 6 have an `owner_id` and 3 have a client snapshot.**

The other ~1,258 predate identity: agent memories written before ownership existed, with no
client snapshot. They are invisible to the history list twice over, and correctly so — there is
no transcript in them for the UI to restore. If they are ever wanted, they hold `chat_history`
and would need both an owner backfilled and a snapshot synthesised.

### What a stored snapshot actually contains

Worth knowing precisely, because it decides what a past session can be used for:

```
title  id  memoryId  threadId  ownerId
messages[]     role, text, html — and per agent message:
                 trace[]      {kind: node|llm|tool|result, text}  the RENDERED trace
                 artifacts[]  {filename, file_id, download_url}
layers[]       full descriptors: kind, url/sourceUrl, bounds, style, fitBounds
fileIds[]      everything attached across the conversation
region         the drawn AOI, if any
model provider the model that answered
```

The trace here survives at **display fidelity**: tool names with their arguments *truncated at
the render cap*, and results as headlines — `1 feature · 0.4s`, `1 layer on the map · 2.67s` —
rather than payloads. LLM steps record only `Asking <model>`. It is what a person reads, not what
a turn is reproduced from; the raw events live in their own index, below.

---

## 1b. Raw turn traces — OpenSearch index `chat_traces`

**Index** `chat_traces` (`OPENSEARCH_TRACE_INDEX`). One document per **turn**, not per
conversation — a conversation has many, and they are large.

```
memory_id  thread_id  owner_id      the conversation this turn belongs to
query  answer  model  provider      what was asked, what came back, by what
events[]                            the events AS EMITTED: full tool arguments, full outcomes
event_count  dropped_count          how many were kept, and how many the cap removed
createdAt
```

### Recorded unfiltered, on purpose

`agent_dev` decides what the *client* sees: without it, detail-tier events — tool I/O, LLM steps,
routing detail — are never streamed. The recorder sits **before** that filter, so the record is
the same whether or not anyone was watching closely. The alternative inverts the value: the turns
most worth studying are the ones nobody had dev mode on for.

The two sinks are independent in both directions. A client that disconnects cannot cost the
record, and a recorder that throws cannot break the stream.

### It cannot fail a turn

`save_turn_trace` swallows its own errors and reports them in its return value. Diagnostics are
the least important thing happening during a turn, and losing an answer because the trace could
not be written would invert that.

### It must fit the index's mapping, or the whole turn is refused

`chat_traces` has **no explicit mapping**. OpenSearch typed each field from the first document
that carried it, and a document that disagrees with a field's type is rejected *whole*: one bad
field costs every event of the turn. `save_turn_trace` can only log the 400, so the loss is
silent. Until M8.74 this lost **30 turns between 10-01 and 10-08**, every one on
`events.data.args`:

- LangChain hands `on_tool_start` a Python repr of the arguments, `"{'query': 'x'}"`. That is not
  JSON, so `args` stayed a string, and the field was mapped `text`.
- A tool called with **no** arguments arrives as `"{}"`. That *is* JSON, so it parsed to a dict,
  and a dict cannot go in a `text` field. `list_conversation_files` and `list_available_skills`
  take no arguments, so turns that listed files or skills were the ones not recorded.
- Emitters that send real dicts (`{query=…, limit=6}` in the error) were refused the same way.

The fix is on the writer (`rag_pipeline/trace_mapping.py`). The index is on the shared prod
cluster, and a field's type cannot be changed in place. Every document is fitted before it is
sent:

| value | stored as |
|---|---|
| a tool's arguments (`args`, `arguments`, `tool_args`), anywhere | JSON text, always |
| a structure in a mapped `text` field | JSON text, same field |
| anything a mapped numeric, boolean or object field cannot hold | JSON text in a sibling `<field>_text` |
| an unmapped field: strings | as they are |
| an unmapped field: anything else, or a date-like string | JSON text |

Arguments are text rather than an object because no single object mapping could hold them: each
tool has its own argument names and types (`limit: 6` here, `limit: "all"` there), and as an
object they would collide, and grow the mapping by one field for every argument name ever used.

New fields go in as text because dynamic typing is the bug itself, not just the dict case.
Measured on a disposable OpenSearch 2.14.0 (the prod version) loaded with the live mapping:

- a new field first seen as `6` maps `long`, then refuses `"all"`;
- a new field seen as text and as a number in the *same* document is refused at once
  (`cannot be changed from type [text] to [long]`);
- a new string field first seen as `"2026-10-08"` maps `date`, then refuses `"yesterday"`.

The cost is that a new numeric or date field is searchable only as text until someone maps it
deliberately. Doing that needs a new index, which is a change to the prod cluster and the user's
call. `TRACE_MAPPING` in that module is a snapshot of the live mapping, read 2026-10-08. It is a
Python module and not a `.json` file because `.dockerignore` excludes `*.json`, so a JSON snapshot
would not reach the image. When the live mapping gains a field, add it there.

Already-stored traces are untouched. Turns refused before M8.74 are gone; the journal holds only
the warning.

### Two ceilings

`AGENT_TRACE_MAX_EVENTS` (default 4,000) bounds the list *in memory* during a turn — a runaway
loop is a memory problem long before it is a storage one. `AGENT_TRACE_MAX_BYTES` (default 2 MB)
bounds the stored document, and trims **from the middle**: the head holds the question and the
tail holds the outcome, while a turn that blew the limit did so in between, usually a retry loop
repeating itself. `dropped_count` records how much went, so a trimmed trace never reads as
complete.

### Reading them back

`GET /agent/conversations/<memory_id>/traces` lists a summary per turn **without** the events —
choosing which turn to open should not mean downloading all of them. `?traceId=<id>` returns one
turn with its full event list. Ownership is asserted on the *conversation*, so a trace can never
be reachable by an id its conversation would refuse.

### Deleted with their conversation

Deleting a conversation (section 1) first runs a `delete_by_query` on `memory_id.keyword` here.
It runs first because a trace inherits its conversation's access. With the conversation gone,
no owner is found, and under `AGENT_TOKEN_STRICT=0` the route above would serve the
traces to anyone holding the id. Otherwise nothing deletes a trace. A turn still running when its
conversation is deleted stores no trace at its end (S9.14): `save_turn_trace` checks the parent
for a tombstone first.

---

## 1c. Which tier, and the two switches

`PLATFORM_TIER=dev|prod` selects the things that must agree about **identity and this agent's own
state**: the backend that mints tokens, the frontend a visitor signs in at, the check-tokens
endpoint, the OpenSearch cluster holding `chat_memory`, and — via `OPENSEARCH_USERNAME_<TIER>` /
`OPENSEARCH_PASSWORD_<TIER>` — the credential for it.

`SEARCH_TIER=dev|prod` selects **which knowledge base to search**, and falls back to
`PLATFORM_TIER` when unset. They are separate because they answer different questions: running
the dev platform against the prod knowledge base is an ordinary thing to want, and before this it
meant editing index names by hand and remembering to put them back. A split is logged at boot, so
it is never something to deduce from surprising results.

The deployment runs `PLATFORM_TIER=prod` and `SEARCH_TIER=prod` (checked 2026-10-03). Beyond
hosts and credential, the tier also owns this agent's redirect id (`redirect_domain_id`: dev `006`,
prod `003`). The access-cookie name is **not** in `_TIERS`. `JWT_ACCESS_TOKEN_NAME` is set per
deployment, and `consistency_warning()` requires it to end in the tier's own suffix, `-dev` or
`-prod`. Since 2026-10-03 the knowledge-base search client takes the tier's credential as well;
before that it took the untiered one.

Any setting can be tiered by adding `_DEV` / `_PROD` to its name — `tiered_env()` is the general
rule, and every search read goes through it. In practice that is the index names:

```
OPENSEARCH_INDEX          iguide-feb12                      (untiered fallback)
OPENSEARCH_INDEX_PROD     iguide-feb12                      (prod's knowledge base)
OPENSEARCH_INDEX_DEV      iguide-platform-embeddings-dev    (dev's knowledge base)
```

**The prod knowledge base is `iguide-feb12` since 2026-10-07**, the index the platform's own
search reads. Before that the deployment searched `new-opensearch-index`, an index created
2025-10-27 that has fallen behind. It had 619 elements against feb12's 763, so the 148
elements the platform added since could not be found. A user saw it as a dataset the platform's search
listed by its exact title while the agent said no such data existed. The two indices have the
same mapping, and the 615 elements in both carry identical vectors, so the agent's embedding
service still matches. Two gaps remain in feb12 itself:

- 108 of its 763 elements have no `contents-embedding`, mostly ones added after the copy.
  Semantic search cannot return them. Keyword and spatial search can, and so can Neo4j
  search, since the graph is current.
- Keyword search matches `contents` only. An element whose description does not repeat its
  title's words, such as "Chicago Crime data 2026", is found only by words from its
  description.

An **empty** tiered value counts as unset, so a half-written `FOO_PROD=` cannot blank out a
working `FOO`. An **unrecognised** tier raises rather than falling back, in both switches: a
wrong cluster fails loudly, but a wrong *index* fails silently — the query succeeds and simply
returns nothing, and the agent answers confidently from the wrong corpus.

---

## 2. Files — a Docker volume

**`/app/agent_chat_files`** (`AGENT_FILE_STORAGE_ROOT`), backed by
`/media/volume/i-guide-agent-volume/docker/volumes/…_agent_chat_files/_data`, so it survives an
image rebuild.

```
outputs/     what tools produced: rasters, GeoJSON, PNGs — by far the largest
uploads/     what people attached
qgis_jobs/   left over from before stage 370: QGIS now works outside the store, and what it writes goes to outputs/
metadata/    one record per file, including owner_id
element_cache/  platform element lookups
agent_kb/
generated_notebook_workflows/
```

Every record carries `owner_id`, stamped at creation, and `may_read(record, allow_unowned=True)`
enforces it. Until 2026-10-03 only the download endpoint, `GET /agent/files/<id>/download`, made
that check. Since [Stage 30](agent-architecture-changes.md#stage-30), `get_file_record` makes it,
so every lookup by id does, from any tool. Another user's file answers like an id that was never
minted: **404, not 403**, because a 403 would confirm the id exists and make the endpoint an
enumeration oracle. A path into the store's `uploads/` or `outputs/` is checked as the record it
names, and `metadata/` cannot be reached by path at all.

A record also carries `session`, the conversation that made it. Outputs have been stamped since
2026-09-09. Uploads were not until 2026-10-03: the upload route bound the caller but never the
thread, so every upload landed in the unstamped pool. Two rules read the stamp:

- **A bare filename** resolves among this conversation's files plus the unstamped legacy pool
  (`find_files`, `resolve_file_ref`), never among another conversation's. Records written before
  stamping began carry no `session` and stay visible to every conversation, still subject to the
  owner check. That is deliberate: they are the reuse pool, saved embedding packages included.
- **An `overwrite=True` write** reuses only an output this conversation wrote for this owner
  (`_output_to_replace`, 2026-10-03). Before that it took any output with the same name.
  `qgis_metric_buffer` overwrote under the default name `buffer.geojson`, so one person's buffer
  took over another's file id, and the first person's link served the second person's bytes.
  The QGIS buffer and map render no longer overwrite at all. Each run is a new file, because an
  earlier answer still links to the old one. A write by path follows the same rule
  (`may_replace`, Stage 30).

An output may also carry `content_key`, a digest of the inputs that produced it (2026-10-03).
Map layers are keyed on that rather than on the file id, so a repeated step replaces its layer
instead of stacking a byte-identical copy.

`AGENT_FILE_RETENTION_DAYS` drives the sweep. **It is `0` on the deployment, which disables it
entirely** — nothing here is ever deleted. ~7.3 GB, of which `outputs/` is 6.6 GB.

### The conversation log (since 2026-12-01, Stage 135)

`conversation_log/<digest>.jsonl`, one append-only file per conversation, written only when
`AGENT_CONVERSATION_LOG=1` (`agent_runtime/conversation_log.py`). The code's default is off.
**`docker-compose.yml` sets it to 1 for `agent-api`** (the maintainer's decision, 2026-12-01), so
a deployment built from that file stores it from its next recreate; `AGENT_CONVERSATION_LOG=0`
in `.env` turns it off.

- **What it holds.** Everything the agent kept in process memory to continue a conversation: each
  loop thread's messages in full (tool results included), its compaction, the pointers to long
  results saved as files, the turns (question and answer), the attached file ids, and the ledger
  of what tools did. With it, a turn after a restart sends the model the request it would have
  sent without one, and any worker can serve any turn.
- **How sensitive.** As a turn trace is: the whole question, every tool result and the answer.
- **Who can reach it.** No route serves it. The file is named by a digest of the conversation's
  thread key, which is scoped to its signed-in owner (S9.15), so two users who send the same
  thread id have two logs. The files are mode 0600.
- **Who deletes it.** Deleting the conversation deletes its log, when the conversation's stored
  view names its thread (`DELETE /agent/conversations/<id>`). A log not written to for
  `AGENT_CONVERSATION_LOG_TTL_DAYS` (default 30; 0 keeps it) is swept, at most hourly, by the
  process that next writes one. A local-mode or anonymous conversation has no delete route, so
  only the sweep removes its log.
- **Size.** Two turns, one of which drew a county boundary, wrote 30 KB. A long result is stored
  whole, so a conversation of large tool results is megabytes.
- **Where the delete runs matters under the gateway.** With `AGENT_GATEWAY_STORAGE=1` the front
  answers the delete route. It removes the log only if it shares this volume with the agent.
  Where it does not, the sweep is what removes it.

### Turns' events (since 2026-12-22, Stage 361)

`turn_streams/<key>.sse`, one file for each turn that the map UI asks for (`gateway/turn_jobs.py`). The key is an id
that the page made and that the browser and the conversation's record keep until the reply is there.

- **What it holds.** The events that the turn's response carried, each with its number: the trace, the layers'
  descriptors, the answer. A first line says whose turn it is and of which conversation.
- **Who can reach it.** The turn's own user, through `GET /agent/chat/turns/<key>/events`. Anyone else gets the 404 that an
  unknown key gets.
- **Who deletes it.** Deleting the conversation does, where the process that answers the delete may: behind a
  gateway without `AGENT_GATEWAY_STORAGE` it is the agent, which cannot delete the front's files. A log that
  was not written to for 7 days is swept, at most hourly, when the next turn begins.
- **It is not the conversation.** The page saves the reply with its own record (section 1) once it has read
  it, and the agent's memory never depended on it. Losing a log costs the page a reply that it has not read yet.

### User examples (since 2026-10-16, Stage 73)

`examples/` on the same volume holds the examples users author for the map UI's Workflows
section (`agent_runtime/user_examples.py`). These are not file-store records:

```
examples/defs/<ex_id>.json                  definition: owner_id, title, steps, files, share_token, and its listing
examples/files/<ex_id>/<name>               its data files
examples/versions/<ex_id>/<n>/about.json    an earlier version that is listed or waits, with files/ beside it
examples/shared/<digest>.json               one user's "Shared with me" list (sha256 of the user id)
```

The retention sweep does not touch it: it walks `uploads/` and `outputs/` only. Running an
example uploads copies of its files into the runner's own conversation, as ordinary `uploads/`
records owned by the runner. Deleting an example removes its definition, files and versions. Copies already
uploaded into conversations stay, like any upload.

### Users' skills, tools and subagents (since 2026-11-30, Stage 115)

`skills/` on the same volume (`agent_runtime/user_skills.py`). Who sees an item, of these and of the examples
above, is one rule (`agent_runtime/catalogue.py`, Stage 367).

```
skills/defs/<sk_id>.json                      the record: owner_id, share_token, its listing, its latest version's fields
skills/versions/<sk_id>/<version>/<name>/     each version's files
skills/versions/<sk_id>/<version>/about.json  an earlier version's own fields (Stage 367)
skills/installs/<digest>.json                 what one user installed, and at which version
skills/shared/<digest>.json                   one user's "shared with me" list
skills/reports/<id>.json                      why people reported an item, an example too, each with a digest of who did
skills/notices/<digest>.json                  what one user was told of their own items, the last 50
```

- **Which versions stay:** the latest, the one that is listed, the one that waits for a moderator, and every one that
  somebody installed.
- **Records from before Stage 367 are read as they are.** A listed item stays listed, and waits in the moderators' queue as
  one that nobody has read. What an admin had published as an example counts as approved.
- **Going back to a release from before Stage 367:** it shows a listed skill at its latest version, approved or not. An
  example whose latest version is not the approved one is not listed there.

---

## 3. Code workspaces — a bind mount

**`/tmp/iguide_codeexec`** (`AGENT_CODE_EXEC_WORK_ROOT`), bind-mounted into the container at the
same absolute path. That sameness is required, not cosmetic: the agent shells out to the *host's*
Docker daemon, so `docker run -v <work>:/work` has to name a path the host can actually resolve.

One directory per conversation, `agentws_<slug>_<sha256-prefix>`. The slug alone would be
many-to-one — it maps every unsafe character to `_` and truncates — so `sess:42` and `sess_42`,
both raw client input, would share a directory and its files. The digest is what keeps them apart.

The key is not the client's `threadId` alone. In token mode it is `<threadId>@u-<16 hex of
sha256(user id)>::codeexec` (`agent_runtime/thread_scope.py`, S9.15), so two users who send the
same `threadId` get two directories. Before, a signed-in user who sent another user's
`threadId` with their own `memoryId` ran code in the other user's workspace. Unsigned callers
(dev, demo, the service key) keep the bare `threadId`, as before.

The container is ephemeral (`--rm`, that is the sandbox); the **workspace is not**, so a follow-up
turn can build on what the last one wrote instead of re-uploading it. `.deps/` inside holds the
conversation's dependency cache, bind-mounted read-only into runs.

A notebook's live kernel works in a copy of its conversation's folder, `agentws_kernel_<random>`, which
goes with the kernel (stage 360). At most `AGENT_NOTEBOOK_KERNELS_MAX` (6) of them exist for one agent, and each
holds at most `AGENT_CODE_EXEC_DISK_MB` (4,000) and what its kernel writes in the two seconds between looks ([Stage 396](agent-architecture-changes.md#stage-396)).
One whose agent ended without shutting it down stays until the sweep takes it.

A notebook in a workspace also has a copy among the conversation's files, replaced with each change ([Stage 398](agent-architecture-changes.md#stage-398)).
Its record's `workspace_path` says where it belongs. It outlives the sweep, and the next look at the notebook brings it back.

Swept on `AGENT_CODE_EXEC_WS_TTL_HOURS` (default **72**), throttled to one walk per
`SWEEP_INTERVAL_S` = 600 s because every `execute_code` resolves a workspace and globbing the root
each time is pure waste. ~24 workspaces, 5.3 GB.

---

## 4. Browser — IndexedDB

**Database `iguide-map-ui`, object store `sessions`**, keyed by the client's own session id (not
the `memoryId`), each record stamped with `ownerId`.

In dev and demo this is the only copy, and History's × deletes from it alone. **In token mode it
is a cache**: the server owns history so conversations follow the account to another browser.
There, the × deletes on the server first, and only then removes this browser's copies. It finds
them by their `memoryId` field, because the store is keyed by the client's session id. A failed
server delete leaves both copies and shows why. IndexedDB is per-*origin*, not per-user, and
signing out of the platform does not touch it — hence `visibleTo(record, viewer)`: an owned record
is its owner's alone, an unowned one is shared. Another person's records are hidden, never
deleted; it is their data and this is their browser too.

---

## 5. Operational records — the host

Not agent data, but persistent state that outlives a container, kept so a failure leaves evidence.

**Container logs** go through compose's `journald` driver to the host journal (`/var/log/journal`,
persistent). A recreate, which every deploy performs, no longer deletes them, as the old
`json-file` driver did. Read them with `journalctl CONTAINER_NAME=agent-api --since "2 days ago"`.
Capped by size (`SystemMaxUse=3G`, `SystemKeepFree=5G`), with the per-unit rate limit off for
docker, since a failing service is exactly when logging bursts.

**Incident bundles.** `deploy/agent-watchdog.sh` runs every minute from a systemd timer and
watches `agent-api`, `mcp-server` and `embedding-server`. It restarts a container that has been
unhealthy for ten minutes, but first writes
`/var/log/iguide-agent/incidents/<utc>-<container>-<reason>/`. Each bundle holds `inspect`, the
health log, the last 20,000 lines of output, the container's process table, `docker stats`, the
host's disk, memory and recent kernel messages, six hours of journal, and `py-spy` stacks for
every process in the container. The stacks are the part that says *where* it was stuck. The
newest 60 bundles are kept; the restart budget (three an hour) lives in
`/var/lib/iguide-agent-watchdog/`.

On 2026-10-03 there were three. The first records the container found exited on 2026-09-22,
from an image that predated `py-spy`, so it has no stacks. The other two are real hangs, on
2026-09-27 and 2026-09-29. Each was restarted after ten minutes unhealthy and was healthy again
within 30 seconds, and both have stacks.

---

## 6. The agent's knowledge-base record — Postgres

The extraction work (merged 2026-10-08, PR #83; its history is DEVLOG M8.1–M8.71) added a store
the agent owns, instead of the `iguide_agent_*` indices it had been writing into on the website's
OpenSearch cluster. Why it exists is DEVLOG M8.32–M8.34: the indices belong to the website, so
re-indexing the agent's own knowledge base needed write access to production website
infrastructure, and nothing durable held what extraction had found.

**Where.** Compose service `agent-db` (container `iguide-agent-db`, image `pgvector/pgvector:pg17`)
behind the compose profile `extraction`, published on `127.0.0.1:5544` only. Its data is the
named volume `agent_db_data`, under the same Docker data root as the file store
(`/media/volume/i-guide-agent-volume/docker/volumes/…_agent_db_data/_data`), so it survives a
container recreate and an image rebuild. Schema: `extractors/kb_db.py` (`SCHEMA_SQL`).

**What it holds.** Counted on the VM on 2026-10-10. The database is 28 MB, and the volume 83 MB.

| table | rows |
| --- | ---: |
| `element` (188 publication, 174 notebook, 145 dataset, 36 code) | 543 |
| `block` (notebook cells) | 3,830 |
| `unit` (method units, each with its library slice) | 989 |
| `publication` (63 with extracted steps) | 203 |
| `dataset_outcome` | 130 |
| `dataset_file` | 43 |
| `spec_link` | 7 |
| `ingest_run` | **0** |

**Who writes it: nothing, at present.** The rows are a static copy. `scripts/backfill_kb_db.py`
loaded them on a development machine from the built method library and the JSON exports, with no
re-extraction and no LLM calls (DEVLOG M8.32). On 2026-10-08 a `pg_dump` of that copy was
restored into the VM's `agent-db`. The newest `element.updated_at` is 2026-08-29, and `ingest_run`
is empty, so no ingest has written to it since. Starting the ingestion service would not change
that. `metadata-extraction-server` writes through the OpenSearch emitter (to the local store, or to
the `iguide_agent_*` indices under `AGENT_KB_BACKEND=opensearch`) and to the library files.
The Postgres emitter that M8.32 planned was never built. That service is not running anyway; see
[system-components.md](system-components.md).

**What reads it.** All of these readers are gated by `AGENT_KB_DB=1` (`kb_db.enabled()`), which is
set on the VM:

- `agent_kb_search` (`rag_pipeline/search/agent_kb.py`). It checks Postgres **first**, before
  `AGENT_KB_BACKEND`, whenever the flag is on and no client is injected. On the VM it reports
  `backend: postgres` and returns `PublicationMethodSpec`, `NotebookBlock` and `MethodUnit` hits
  (three queries, 2026-10-10). The VM also sets `AGENT_KB_BACKEND=opensearch`, but search
  ignores it unless the flag is turned off.
- `kb_method_search` and `get_method_contract`, through `agent_runtime/method_library.py`. If the
  database cannot be reached, they fall back to the library's `_registry.json` and report which
  store answered (`backend_name()`).

- `get_kb_block` and `kb_for_elements` (same file), by the same precedence as search
  ([Stage 51](agent-architecture-changes.md#stage-51)). `get_kb_block` resolves all three id
  kinds that search returns: a block (`<el>::block::<n>`), a unit (`<el>::unit::<symbol>::<sha>`)
  and a method spec (`<el>::methodspec`). It also bundles a bare element id's blocks.
  `kb_for_elements` reads blocks, current units, the dataset's primary file and the publication's
  spec. **Not deployed yet.** The VM still runs the earlier code, where these two follow
  `AGENT_KB_BACKEND` alone. There, on 2026-10-10, `get_kb_block` found 6 of 6 `NotebookBlock` ids
  from Postgres results, 0 of 6 `MethodUnit` ids and 0 of 5 `PublicationMethodSpec` ids. The
  blocks matched only because the cluster holds the same 3,830.

**Backup and rollback.** No dump exists on the VM (checked 2026-10-10). The copy it was restored
from is on a development machine. `deploy/backup.py` takes one with everything else ([Backups](#backups)). The rows can be
rebuilt without any LLM calls: run `scripts/backfill_kb_db.py` against the same method library
and exports. To turn the record off, remove `AGENT_KB_DB` and recreate agent-api with
`--no-deps`. Search then falls back to the `AGENT_KB_BACKEND` path, and the method tools fall back
to the registry. Then run `docker compose --profile extraction stop agent-db`. Never stop the
database while the flag is still set. The method tools would fall back to the registry, which
holds the same units. The three KB readers do not fall back on a database error, on purpose
(Stage 51): unit and spec ids exist only in the record, so a fallback would answer "not found"
for exactly those ids. Search returns no hits and `get_kb_block` returns `found: false`. Both
carry `backend: postgres` and a note starting `agent KB database failed`. `kb_for_elements`
returns nothing and logs the same text. The VM's current code labels the search note
`agent_kb_search error:` instead. Either way, the agent can read it as a corpus with nothing on
the topic.

The database credentials are `AGENT_DB_USER`, `AGENT_DB_NAME`, `AGENT_DB_PASSWORD` and
`AGENT_KB_DSN`, all in `.env`. Every service that loads `.env` through `env_file` receives them.

### The method library

`iguide_methods/` is the importable package that `kb_method_search` lists and the sandbox mounts
read-only. It lives in the directory named by `AGENT_METHOD_LIBRARY_DIR`. Because sandboxes start
through the host's Docker daemon, `docker-compose.extraction.yml` bind-mounts that directory at
the **identical** path in agent-api. On the VM it holds 98 element packages and 944 `.py` files
(2026-10-10). It was copied there from the same development machine on 2026-10-08, not rebuilt,
because the units in Postgres point at its exact slices (840 of 840 byte-identical, DEVLOG M8.32).
Nothing on the VM regenerates it. `scripts/build_method_library.py` is how to rebuild it.

---

## Local mode

`AGENT_MODE=local` ([Stage 24](agent-architecture-changes.md#stage-24), 2026-10-03) is for one
developer's machine, and it changes which of the stores above are written.
`_get_opensearch_client()` in `rag_pipeline/memory_module.py` raises `PersistentMemoryDisabled`
**before** returning even a cached client, and every read and write of `chat_memory` and
`chat_traces` goes through it. So a local run writes neither, whatever its requests ask for.
Download links stay host-relative, so they resolve on the machine serving them. The file store
and code workspaces still work, on that machine's own disk, and so does the conversation log
when it is switched on: it is a file in the file store, not a document in the cluster. Knowledge-base search is unaffected:
it uses its own clients, and it only reads.

It exists because the override recipe it replaced failed twice. The main checkout's `.env` points
at shared infrastructure, and on 2026-10-01 a local verification run wrote seven conversations into
prod with nothing erroring.

---

## Backups

`deploy/backup.py` ([Stage 395](agent-architecture-changes.md#stage-395), [how to use it](DEPLOYMENT.md#5-single-worker-deliberately)) copies the files volume, so
every row above that names it, and the agent's KB record. It leaves out `element_cache/`, which is fetched again, and `pause.json`. Not covered: the
conversations and traces in OpenSearch, the code workspaces, the method library, the browser's cache and the host's records. A conversation that its
owner deletes stays in the backups until they are too old.

## Nothing reclaims

| | size | reclaimed |
| --- | ---: | --- |
| `agent_chat_files` | 7.3 GB | no — `AGENT_FILE_RETENTION_DAYS=0`. A user can delete a conversation together with its files (Stage 391) |
| `iguide_codeexec` | 5.3 GB | yes — 72-hour TTL |
| `chat_memory` | 5.27 MB | only when its owner deletes a conversation |
| `agent_db_data` | 83 MB (2026-10-10) | no, and nothing writes it, so it does not grow |

About **12.6 GB on one volume**, with only the workspaces expiring. The file store's retention is
off by configuration rather than by omission, so turning it on is one variable — but note that
every answer publishes file ids as download links, and `outputs/` is where those point. What one
signed-in user may keep has a limit since Stage 391 (`AGENT_FILES_MAX_MB_PER_USER`, 2,000 in the
`production` profile, none otherwise).

---

## Reproducing a session

A stored conversation is close to self-contained, because the pieces cross-reference each other:
the record's `fileIds` and each `artifacts[].file_id` point into the file store, which deletes
only when its owner asks; `layers[].sourceUrl` are those same files; `threadId` identifies the agent thread and,
through `sha256(f"{threadId}::codeexec")`, the code workspace directory. In token mode the
`threadId` there carries the owner's scope, `@u-<16 hex of sha256(owner id)>` (S9.15), so the
record's `ownerId` is needed to find the directory.

**Available for any past session:** the question, the final answer, every file it produced, the
layer descriptors, the tool sequence with truncated arguments, and the model that answered.

**Not available, and each for its own reason:**

| Missing | Why |
| --- | --- |
| Prompts and LLM responses | never persisted; `chat_history` holds turn text, not system prompts |
| Token usage / cost | emitted through `turn_instrumentation` to logs, not into either store |
| Reasoning effort, code peer, orchestration | `model` and `provider` are stored; the rest of `AgentCfg` is not |
| The code the sandbox ran | lives in the workspace, gone after 72 hours |

Full tool arguments and outcomes *were* on this list. They are now in `chat_traces`, which is
what that index exists for. Turns the index refused before M8.74 are not there (see 1b).

That makes past sessions a good basis for **building benchmark cases** — a real question, the
files it produced and an expected answer is exactly the shape an EarthVerse-style task takes —
and, with the raw events, a workable basis for **reproducing a failure** for as long as the
workspace survives. Past 72 hours the arguments are still there but the code that ran is not, so
the remaining gap is the workspace: either a longer TTL or copying it into the file store at the
end of a turn.

Note the corpus is young: **3 of 1,264 documents carry a snapshot** and trace recording began on
2026-09-18, so the traces start from zero. That is an argument for deciding what to capture
before a few hundred sessions accumulate without it.

---

## Not used

**Conversations, traces and files are not in Postgres, and nothing of the agent's is in Neo4j.**
The one Postgres store is the KB record in section 6, configured through `AGENT_KB_DB` and
`AGENT_KB_DSN`. The generic `POSTGRES_HOST`, `POSTGRES_DB` and `DATABASE_URL` are unset on the VM
(checked 2026-10-10), and no code path uses them for agent state.
Until 2026-10-08 this section said `AGENT_KB_DB` existed only on unmerged branches. That stopped
being true when PR #83 merged.
`NEO4J_CONNECTION_STRING` points at the *platform's* graph and is read for related-elements; the
agent writes nothing to it. OpenSearch's other indices belong to the
website — `chat_memory` is the agent's own.

---

## Keeping this current

Change what a store holds, where it lives, or what reclaims it, and change this file in the same
commit — the standing rule in `AGENTS.md`. The figures are illustrative and do not need chasing;
the structure does.
