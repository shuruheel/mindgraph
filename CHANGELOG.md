# Changelog

## Unreleased

### Fixed

- Resuming work shows the task's lessons and risks, in the first-turn brief and in `mindgraph_memory` `resume` and `continuity`. They were dropped because the plugin expected another format than the server sends. A format it does not know is now reported (`knowledge_unreadable`) instead of being shown as none.
- When no work matches the requested scope, the answer says how many tasks exist outside it.

### Changed

- The brief says when MindGraph could not check a task's lessons for replacements. This needs a server that reports it.

## 1.4.0 (2026-12-12)

This release brings the 12 general tools in MCP 0.40.0 to Hermes. Update the plugin with its dependencies to install `mindgraph-sdk>=0.22.0,<0.23`. Hermes 0.22.0 remains the minimum host version.

### Added

- `mindgraph_navigate` searches, opens and follows graph handles. Each conversation keeps its own continuation and working-set tokens in memory.
- `mindgraph_retrieve` adds foraging, epistemic support, Pareto paths, supporting assumptions, cycles, thematic neighbors, curation counts and possible duplicate pairs. Context reads support `include_forage` and `known_on`. A server that ignores the recorded date cannot supply a historical answer.
- `mindgraph_plan get_decisions` links to project decisions for human review. `mindgraph_ingest document_status` checks lexical, vector or extraction readiness and can wait up to 50 seconds for a specific attempt.
- `mindgraph_remember` accepts `async_embed: false` to wait for vector indexing. With the server default, check `searchable.vector_pending` before depending on vector search.

### Changed

- Recall favors the current assertion when an older name matches. When both records agree on a single replacement, history uses the verified replacement's label and date. Explicit context reads follow the server's source-text default unless you set `include_chunks`.
- Transcript delivery uses the SDK's idempotency key and retains recovery by transcript tag. Tests cover capture, job delivery and built-in memory mirroring. The earlier live source-attribution qualification remains unresolved.

## 1.3.0 (2026-11-17)

- A governance check the server rejects now reports the server's error code and reason (one line, at most 200 characters) instead of the bare HTTP status, so a refused tool call says why.
- Captured transcripts now carry `memory-capture/v1` metadata: hash-bound UTF-8 role spans for each turn, a per-profile actor scope, the capture time, and a statement date only for live turns (never for recovered checkpoint text). The server uses the role spans to review a user's corrections against their own turns; role metadata over 60,000 bytes is marked unavailable instead of truncated.

## 1.2.0 (2026-11-13)

- Required checkpoints reject queue overflow atomically instead of evicting accepted evidence. Migrates the capture schema and repairs stale deduplication records from previously dropped batches.
- Replace the two-second undo heuristic with session generations propagated through Hermes's background context; immediate new turns survive, including identical corrections.
- Persist built-in memory changes in an ordered outbox with restart recovery, retries, cross-instance leases and visible delivery status. Save replacements before forgetting old entries; identical replacements never delete themselves.
- Capture parent-side delegation tasks/results with child session IDs, and preserve supplied participant ID, name and bot attribution on ordinary turns.
- Add queue, provider and real-Hermes regression coverage for capacity failures, undo ordering, outages, restart recovery, delegation and author attribution.
- Report and disable ordinary turn/delegation capture in isolated plugin-host mode, whose RPC contract lacks the turn identity needed for correct undo. Recall, tools, mirroring and required checkpoint snapshots remain available.

- Sync the general tool contract with released mindgraph-mcp 0.27.0: preview/confirm forget, restore with partial edge-failure reporting, bounded job waiting, and conversation-start briefs with partial-read warnings. Hermes omits the MCP workspace resolver and progress notifications.
- Fix instruction extraction stopping at an escaped inline backtick, restoring the missing comprehensive-read, write and tool-tip guidance in the static system prompt.

## 1.1.0 (2026-11-11)

### Added

- **Durable capture.** Completed turns are committed to a per-profile queue on
  disk (`$HERMES_HOME/mindgraph/capture.db`) before `sync_turn` returns and are
  delivered at least once, in order. A crash, a kill or an outage delays
  capture instead of losing it; the next start delivers what was left.
- **Retries without duplicates.** The deployed `/ingest/session` does not act on an idempotency key, so
  each batch carries a tag in its transcript title. A batch is marked as
  possibly sent before its request goes out, and an attempt of unknown outcome
  (a timeout, a 5xx, a process killed mid-send) is looked up among the
  server's jobs and transcript Documents before it is resent.
- **Idempotency key, when available.** Each batch is also sent with an
  `idempotency_key` once the installed `mindgraph-sdk` has that argument on
  `ingest_session`. No published SDK has it yet (0.17.0 does not) and
  api.mindgraph.cloud does not act on it yet, so today the tag lookup is what
  prevents duplicates. When both ship, a resend returns the first transcript
  with no plugin update.
- **Delivery off Hermes's worker.** Transcripts are sent on the provider's own
  thread; `sync_turn` never waits on the network.
- **Capture status.** `mindgraph_memory` `status` reports the queue (buffered,
  pending, parked, dropped, last delivery) and what became of delivered
  extraction jobs.
- **Pre-compress checkpoint (Hermes checkpoint API v2).** With
  `compression.checkpoint_required: true`, the transcript rows about to be
  compressed are committed before the call returns, and a failed commit raises.
- **Recall relevance floor.** An item is injected only when it mentions two
  distinct query terms (one when the query has one), compared by stem.
- **Recall deadline** (`MINDGRAPH_RECALL_DEADLINE_MS`, 3 s default), with the
  conversation's last recall as the fallback and a background retry.
- **Conversational recall.** A message without a subject of its own borrows
  the previous message's terms. Queries are Unicode-aware.
- **No repeated recall.** An item already injected in the conversation is not
  injected again until compression or a status change.
- **Recall settings**: `MINDGRAPH_RECALL`, `MINDGRAPH_RECALL_LIMIT`,
  `MINDGRAPH_RECALL_MAX_CHARS`, `MINDGRAPH_RECALL_FLOOR`,
  `MINDGRAPH_RECALL_RERANK`, `MINDGRAPH_PROJECT_UID`, and a workspace→Project
  map in `$HERMES_HOME/mindgraph/workspaces.json`.
- `mindgraph_retrieve` `context`: `as_of` and `retrieval_mode`, and the
  server's own text rendering (dated items, supersession and conflict markers)
  unless `format: "json"` is asked for. Matches mindgraph-mcp 0.25.0.
- Real-host tests (`tests/host`, the `host` CI job), cross-door request parity
  tests, a contract-drift workflow, and the memory outcome suite (`evals/`).

### Changed

- Requires `mindgraph-sdk` 0.17.
- Transcript titles end in ` · <tag>`.
- Recalled items are one line each with type, status, stated date and source,
  under "Related memory (most relevant first)".
- The open-work brief is looked up beside the recall, not before it.
- Messages shorter than twelve characters are recalled on when they carry a
  content term ("k8s?"); the previous fixed cutoff is gone.
- Undelivered transcript text now rests on disk in the profile directory until
  MindGraph accepts it.

### Fixed

- Superseded items were never marked. `/retrieve/context` sends `superseded`
  as an object naming the head of the chain; the renderer only recognized
  `true`. Recall, `mindgraph_memory` and `mindgraph_retrieve` now show
  `SUPERSEDED by <what replaced it>`, and unresolved conflicts are marked.
- After compression a conversation was briefed on open work a second time.
- The server-rendered context merged in 1.0.0's follow-up could never appear:
  no request asked for it and SDK 0.16 could not.
- A failing server no longer makes the provider drop its oldest buffered turns
  past 200,000 characters without a trace.

## 1.0.0 (2026-10-28)

The mindgraph-mcp general tool surface on Hermes's current `MemoryProvider`
contract. See the README's "Upgrading from 0.x".
