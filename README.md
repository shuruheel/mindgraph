# mindgraph — Hermes memory provider

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

[MindGraph](https://mindgraph.cloud) typed knowledge-graph memory for [Hermes Agent](https://github.com/NousResearch/hermes-agent), as a `MemoryProvider` plugin. Version 1.4.0 exposes the 12 general tools from [`mindgraph-mcp` 0.40.0](https://github.com/shuruheel/mindgraph-mcp/releases/tag/v0.40.0) using the Python SDK.

## Install

```bash
hermes plugins install mindgraph   # from the Hermes plugin catalog; prompts for MINDGRAPH_API_KEY
hermes memory setup                # pick "mindgraph"
```

Get an API key at [mindgraph.cloud](https://mindgraph.cloud). This plugin requires Hermes 0.22.0 or later. Hermes installs `mindgraph-sdk>=0.22.0,<0.23` from the plugin's `pyproject.toml`.
The catalog installs its reviewed commit. Check the version on the catalog card before relying on 1.4.0 features. Once the catalog lists 1.4.0, use `hermes plugins update mindgraph` and start a new conversation.

Optional settings, read per profile from Hermes's secret scope (`.env`):

| Variable | Default | Effect |
|---|---|---|
| `MINDGRAPH_BASE_URL` | `https://api.mindgraph.cloud` | API endpoint (self-hosted servers) |
| `MINDGRAPH_DASHBOARD_URL` | `https://mindgraph.cloud` | Base for human review links from `get_decisions`. The plugin does not follow them. |
| `MINDGRAPH_AGENT_ID` | `hermes` | Provenance stamped on every write |
| `MINDGRAPH_ORG_ID` | — | Org header for keys with access to several orgs |
| `MINDGRAPH_GOVERNANCE` | on | `off` skips the per-call governance checkpoint |
| `MINDGRAPH_AUTO_CAPTURE` | on | `off` stops transcript and delegation capture; explicit built-in memory changes still use the durable outbox |
| `MINDGRAPH_RECALL` | on | `off` stops per-message recall and the open-work brief; the tools still work |
| `MINDGRAPH_RECALL_LIMIT` | `5` | Items injected per message (1–20) |
| `MINDGRAPH_RECALL_MAX_CHARS` | `4000` | Character budget of the injected block (512–24000) |
| `MINDGRAPH_RECALL_DEADLINE_MS` | `3000` | How long a turn waits for recall (250–6000) |
| `MINDGRAPH_RECALL_FLOOR` | on | `off` injects the server's top matches without the relevance floor |
| `MINDGRAPH_RECALL_RERANK` | server default | `on` / `off` for the server's question-aware rerank |
| `MINDGRAPH_PROJECT_UID` | — | Bound recall to one corpus Project (see [Recall scope](#recall-scope)) |

## What happens in a conversation

| Hermes hook | MindGraph behaviour |
|---|---|
| `system_prompt_block` | Static memory instructions (orient → answer → preserve), adapted from the MCP general profile, so the prompt stays cacheable. |
| `prefetch` | Recall for the current message (below), plus the open-work brief on a conversation's first turn when there is open work. |
| `queue_prefetch` | Retries a recall that failed, on its own thread. A healthy conversation makes no extra request. |
| `sync_turn` | Commits the completed turn to the profile's capture queue on disk. It never waits on the network. |
| `on_delegation` | Captures the parent's delegated task and result with the child session ID, without enabling ordinary subagent writes. |
| `on_pre_compress`, `on_session_end`, `on_session_switch`, queue over 24k characters | Seals the queue into batches and ingests them as session transcripts (`/ingest/session`) attached to the conversation's MindGraph Session. |
| `on_memory_write` | Commits built-in memory changes to an ordered outbox; delivers `/memory/remember` and `/memory/forget` in the background and retries failures. |
| `handle_tool_call` | Checks `/agent/governance`, then runs the tool. |

Subagent, cron and flush contexts never write automatically (the one exception is a [required checkpoint](#pre-compress-checkpoint)). Each Hermes profile gets its own provider instance, client, session and queue; nothing is shared at module level.

**Isolated plugin hosts:** automatic turn/delegation capture requires Hermes's default `plugins.isolation: in_process`. With `plugins.isolation: host`, each hook runs through an RPC context that cannot carry the turn generation across `/undo`; the provider disables these two capture hooks and reports the limitation in status. Recall, tools, durable built-in memory mirroring and explicit required checkpoint snapshots remain available. Full per-turn capture in that mode needs a transportable turn identity from Hermes.

### Recall

Recall runs before every model call, so it is built around three things a person notices: a turn that waits, context about the wrong thing, and the same items repeated.

- **Query.** The message is reduced to its content terms (`/retrieve/context` matches any query word, so a full sentence dilutes it). A message with no subject of its own, such as "what did we decide?", borrows the previous message's terms. Text in scripts written without word spaces is sent whole.
- **Relevance floor.** An item is injected only when it mentions at least half of the usable query terms and at least two distinct terms (one, when the query has one), comparing words by stem so "policies" matches "policy". The server always returns its best matches; for an unrelated message those are still unrelated. When terms were borrowed, a match on one of the message's own terms is enough and is listed first, so "what about Postgres?" is answered about Postgres.
- **Deadline.** The live call gets `MINDGRAPH_RECALL_DEADLINE_MS`. Past it the turn proceeds, using the conversation's last recall when that is on topic, and the late answer is kept for the next message.
- **Current assertions.** When a relevant retired item and its unique current replacement both appear in the server response with reciprocal supersession annotations, recall admits the replacement’s own assertion first. The replacement inherits relevance from that relationship; labels alone cannot supply it. Conflicting, invalid, missing and ambiguous replacements do not receive this treatment.
- **No repeats.** An item already injected in the conversation is not injected again until compression drops it or its status changes, except that a current replacement accompanies newly shown history when both fit.

Each item is one line: type, label, status (`SUPERSEDED by …`, a non-accepted truth status, outside its validity window), summary, the timestamp it was stated and its source. Server-provided later-statement references are shown as references; they do not by themselves establish that an earlier fact was superseded.

The floor is lexical, so a question in one language will not match memory written in another; set `MINDGRAPH_RECALL_FLOOR=off` for cross-language use.

#### Recall scope

By default recall searches everything the key can read. To bound it to one corpus Project, set `MINDGRAPH_PROJECT_UID`, or map workspaces to Projects in `$HERMES_HOME/mindgraph/workspaces.json`:

```json
{ "/Users/me/code/voya": "project-uid-1", "/Users/me/code": "project-uid-2" }
```

The longest path that contains the conversation's working directory wins. A bound is opt-in for a reason: a Project's boundary is its member documents, and the session transcripts this provider ingests are not members, so a bounded recall does not see past conversations.

### Capture

A completed turn is written to `$HERMES_HOME/mindgraph/capture.db` (SQLite, mode 0600) before `sync_turn` returns, and deleted from it once MindGraph has accepted it. A batch leaves the queue only on the server's acceptance, so:

- committed turns survive a crash or kill: the next start delivers what was left (turns still waiting on Hermes's own background worker have not yet been committed);
- an outage delays capture: batches are retried with backoff, oldest first, and stay in order;
- the SDK sends a stable `idempotency_key` for each batch. A server that recognizes the key can return the original transcript on retry. After an uncertain response the plugin also checks the batch tag in the jobs list and transcript Documents before resending. The batch waits if neither lookup can answer.
- a request the server refuses outright is parked with its text and tried again at each start;
- `/undo` removes every queued, undelivered turn of that conversation. A session generation carried through Hermes's background-call context rejects a delayed pre-undo turn, while a new turn is accepted immediately, even with identical text. Hermes does not say how far an undo went, so all queued turns of that session are discarded; the count is in status. Requests already sent cannot be recalled.

Delivery runs on a thread of the provider's own. `sync_turn` never waits for it, and the boundary hooks wait a few seconds at most, so a slow server delays capture and not Hermes.

Batches retain their original capture time across delayed delivery and retries. Live-turn batches supply that observation as the conversation date; recovered checkpoint text and mixed batches keep their original statement date unknown. The ingestion context carries `memory-capture/v1` metadata with capture time and a stable profile namespace. This namespace identifies the profile, not an authenticated participant; servers must establish speaker identity separately before using it for cross-session revisions.

Up to 20 million characters of undelivered text and author metadata are held. A write that would exceed that capacity is rejected atomically and counted; previously accepted evidence is never evicted. A required checkpoint raises so Hermes retains the uncompressed transcript. Once delivery frees capacity the checkpoint can be retried. `mindgraph_memory` with `action: "status"` reports capacity rejections, queue state, undo discards, delivery receipts, and extraction failures. Historical drops from 1.1.0 remain visible. The database migrates in place. The upgrade rebuilds v1 deduplication ledgers from retained queue text because copied records cannot prove that evidence survived an undo or eviction. This can replay already-delivered rows at the first required checkpoint after upgrading.

When Hermes supplies a turn author, the transcript retains the participant's ID, name and bot flag beside the user text. Delegated tasks and results have distinct labels and carry the child session ID; they are not presented as the parent's own words.

If the profile directory cannot hold the queue, turns are held in memory for the life of the process and status says so.

### Built-in memory mirroring

Successful built-in memory changes are queued in the same profile database, even with transcript capture disabled. A replacement saves the new entry before forgetting the previous entry; replacing an entry with identical content does not delete it. Operations are replayed in order, keyed by content, and a failed operation holds later operations behind it. A missing entry on forget is treated as already removed. Pending changes retry on subsequent turns, session boundaries and startup. `mindgraph_memory` status includes `memory_mirror` with durability, pending operations and the last delivery failure.

The outbox holds up to two million characters of queued operation data; overflow raises without discarding earlier operations. Hermes has already committed the native memory change before notifying the provider, so an outbox write failure cannot roll back that native change. Status retains `enqueue_failures` and `enqueue_error` so a missed change remains visible after the queue drains; that change needs to be reconciled from native memory. Network delivery is at least once; the content keys make replayed remembers upserts. Mirroring does not guarantee immediate backend consistency during an outage.

### Pre-compress checkpoint

The provider implements Hermes's checkpoint API v2 whenever its queue is on disk. With `compression.checkpoint_required: true`, Hermes hands over the user and assistant text about to be compressed; the provider commits the rows it has not already captured before returning, and raises if it cannot, so Hermes keeps the uncompressed transcript. "Committed" means on disk in the profile's queue; delivery to MindGraph follows as above. This applies in every agent context, including the subagents Hermes loads a provider into for exactly this purpose. Without the requirement, a checkpoint only flushes the queued turns, and non-primary contexts write nothing.

## Tools

| Tool | Actions |
|---|---|
| `mindgraph_memory` | `status`; `context` with mode `brief`, `topic`, `continuity` or `resume` |
| `mindgraph_capture` | entity, observation, source, snippet, concept, journal, lesson, skill |
| `mindgraph_reason` | claim, question, open_question, hypothesis, theory, paradigm, anomaly, assumption |
| `mindgraph_commit` | goal, project, milestone, open_decision, add_option, add_constraint, resolve_decision, get_open_decisions |
| `mindgraph_plan` | tasks, plans, leases, iterations, executions, procedures, risk assessments, `get_decisions` |
| `mindgraph_retrieve` | text, context, semantic, hybrid, structured lists, preferences, layer, recent, document index, foraging, graph analysis, curation |
| `mindgraph_navigate` | `search`, `open`, `around`, `follow`, `walk`, `lookup`, `context`, `more`, `check` |
| `mindgraph_remember` | remember (upsert by `custom_id`), forget (preview/confirm), restore |
| `mindgraph_series_query` | list_for_entity, latest, window, aggregate |
| `mindgraph_ingest` | chunk, document, session, job_status, `document_status` |
| `mindgraph_synthesize` | signals, run, job_status |
| `mindgraph_ontology` | schemas, query, objects, proposals, link, extract |

To follow a source, call `mindgraph_navigate` with `{"move":"search","query":"pilot budget"}`. Copy the handle from a result into `{"move":"open","handles":["n:…"]}`. Use `more` to continue a listing. For `context` moves, `new_session: true` starts a fresh working set. Navigation tokens stay in memory per provider and conversation, for up to 64 sessions. Restarting Hermes loses the saved tokens.

Use `mindgraph_retrieve` with `forage` to find evidence across topics. From a `start_uid`, use `epistemic_support` to inspect evidence chains, `atms_support` to see supporting assumptions, `pareto_paths` to compare routes, `cycles` for circular relationships or `thematic_highways` for related themes. Scores help rank evidence. Request `format: "json"` for raw data. Both `curation_counts` and `merge_candidates` are read-only.

On `mindgraph_retrieve` context reads, `include_forage` controls foraging. `known_on` asks what the graph had recorded by the given date. The result warns about later edits, and a server that ignores the date yields an error. On `mindgraph_remember`, set `async_embed: false` to wait for vector indexing, or check `searchable.vector_pending` before relying on a vector match.

Use `mindgraph_ingest` with `action: "document_status"` and `document_uid` to inspect readiness. Set `wait_seconds` (up to 50) and `until` (`lexical`, `vector` or the default `extraction`) to wait. Pass the original `attempt_id` when waiting to detect a superseded attempt. A timeout never cancels or resubmits an ingestion. On Cloud, `mindgraph_plan` with `action: "get_decisions"` and `project_uid` links to items that need a person's decision.

The MCP server's generated per-object-type ontology tools are not exposed (Hermes fixes a provider's tool list before the provider can fetch the ontology); `mindgraph_ontology` covers the same reads. Failed calls return `{"error", "code", "retriable", "status"}` from the server's typed error, never an empty result.

## Data and network disclosure

- Every tool call, recall and capture goes to the configured MindGraph API (`api.mindgraph.cloud` by default) under your `MINDGRAPH_API_KEY`.
- With automatic capture on (the default), completed-turn text and available participant ID/name/bot metadata are sent for extraction. The parent's delegation hook also sends the delegated task, result and child session ID. Other tool calls and outputs are not captured. Hermes redacts transcript and delegation text before handing it to providers.
- Until MindGraph accepts it, captured text and pending built-in memory changes rest in `$HERMES_HOME/mindgraph/capture.db`, readable only by the profile's owner. Delivered text and completed mirror operations are deleted; transcript receipts (job id, document uid, digests) are kept for 30 days.
- With `compression.checkpoint_required: true`, the user and assistant text of a transcript about to be compressed is captured too, including in subagents.
- Recall sends the content words of the current message (and of the previous one, for a follow-up without a subject) as the search query.
- Each tool call first sends its name, action and target node uids to `/agent/governance`.
- No telemetry and no credentials stored outside Hermes. One short-lived background thread per start delivers transcripts left by an earlier process.

## Upgrading from 0.x

1.0.0 replaces the five 0.x tools with the mindgraph-mcp surface. `mindgraph_remember` now means `remember`/`forget`/`restore`. Claims moved to `mindgraph_reason`, entities and notes to `mindgraph_capture`, and goals, decisions and plans to `mindgraph_commit` and `mindgraph_plan`. Live graph state is no longer baked into the system prompt; it arrives through per-message recall.

## Tool compatibility

The general tool schemas and requests track mindgraph-mcp 0.41.0 with the direct retrieval default applied. Context and topic reads reserve no slots for neighbors unless you pass a positive `graph_expansion_limit`. `mindgraph_remember` previews a forget unless `confirm: true`; `restore` accepts the returned node and edge UIDs. `mindgraph_memory` supports `mode: "brief"` for work, goals, decisions and preferences, with warnings when a section cannot be read. Ingest and synthesis `job_status` support `wait_seconds` (up to 50 seconds of polling; individual network requests retain the SDK timeout). Hermes returns the final result without MCP progress notifications. Workspace repository resolution and local repository-memory `open`/`index` handles require the MCP code adapter and are not advertised in Hermes; pass explicit `scope_uids` for work-state scope. Generated ontology tools remain unavailable. Explicit context tools leave source-text defaults to the server unless `include_chunks` is set; automatic recall still excludes chunks. Topic context uses server-rendered item IDs for its bounded-output accounting, with a local-renderer fallback for older servers. Canonical item counts cover graph nodes and articles; source-passage omissions retain the server’s separate counters. After a character cut, only unambiguous complete item headings count as returned.

## Development

```bash
python3 -m pytest                                  # needs mindgraph-sdk importable
python3 -m evals.run --offline                     # outcome-suite harness self-test (evals/README.md)
bash scripts/sync_mcp.sh ../mindgraph-mcp         # regenerate both files in the MCP sandbox
python3 scripts/check_version.py                   # plugin.yaml == pyproject.toml == __init__.py
```

The tool contract and fixtures are generated. For local regeneration, use Linux with bubblewrap. Check out the released `v*` tag of mindgraph-mcp and run `npm ci` and `npm run build` there first. The script runs both generators inside that checkout’s test sandbox. For v0.41.0 the generators advertise zero neighbor slots and request that budget explicitly from MCP while keeping the original arguments for Hermes replay. Remove those adaptations when syncing a release with a zero default.

`tests/fixtures/mcp_requests.json` records the HTTP requests the MCP server's own handlers send for a fixed set of tool calls; `tests/test_mcp_request_parity.py` replays the same calls through this plugin with a real SDK and a mock HTTP transport. It compares 54 request cases and ten rendered responses. `tests/test_contract_parity.py` fails when the contract advertises a parameter no handler reads.

The `contract-drift` workflow (weekly, on demand, and on PRs touching the contract, scripts, handlers, renderer or fixtures) regenerates both files from the latest mindgraph-mcp `v*` tag and fails when they differ from the checked-in copies. To fix it, run `scripts/sync_mcp.sh` against that tag, port the handler changes the diff shows, and commit the regenerated files. The ordinary test workflow needs no Node.

`tests/host` runs the plugin inside real Hermes: its plugin loader, its `MemoryProvider` ABC and its `MemoryManager`, against a MindGraph stand-in on a local socket. It needs a hermes-agent checkout installed from its lockfile and `HERMES_HOST_TESTS=1`; the `host` CI job does both at the commit pinned in `.github/workflows/test.yml`. When you bump that pin, a failure is an upstream contract change to port. `tests/test_wire.py` runs a subset over the same socket without Hermes.

`evals/` is the memory outcome suite: six scripted scenarios (a changed preference, a corrected fact, interrupted work, a decision recalled across conversations, an unrelated message, a deletion) that measure what the next conversation gets back. The `eval` workflow runs it against a real org on demand; see `evals/README.md`.

For a persistent remote Hermes environment, see [the private Fly test lab](deploy/hermes-lab/README.md). It pins Hermes and plugin source, retains profiles and test evidence on a volume, and provides separate credential-free checks and interactive live sessions.

## License

MIT

For live qualification, follow [the acceptance gates](evals/LIVE-ACCEPTANCE.md).
The [latest private qualification](deploy/hermes-lab/FIELD-CORRECTION-ACCEPTANCE-2026-11-18.md)
records a closed source-review failure in new probe writes. The correction was
independently supported and fresh-session recall answered correctly, but capture
attributed new assertions to a question that did not state them. Broader acceptance
remains incomplete. See the
[roadmap](ROADMAP.md) for the remaining integration and acceptance work.
`MINDGRAPH_RESUME_TASK_UID` selects an explicit active task for the automatic
open-work brief. Otherwise a configured workspace/project bounds that brief;
without either setting the backend selects from eligible open work. Automatic
recall uses direct matches within its existing three-second deadline; explicit
retrieval tools keep their graph-expansion options.

Capture provenance includes a hash of the exact UTF-8 transcript and byte spans for the actual captured roles. Role-like text inside an assistant or delegated message remains part of that message. This framing supports source checks by compatible backends; it does not authenticate speakers.

If role framing would exceed 60 KB, capture retains the complete transcript and records `turn_span_budget_exceeded`; automatic source-backed revision is unavailable for that batch.
