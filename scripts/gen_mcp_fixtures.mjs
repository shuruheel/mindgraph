// Record the HTTP requests mindgraph-mcp's own handleTool (general profile) makes
// for a fixed list of canonical tool calls, so tests/test_mcp_request_parity.py
// can assert this plugin sends the same requests for the same calls.
//
//   node scripts/gen_mcp_fixtures.mjs [path/to/mindgraph-mcp]
//
// Uses the MCP checkout's own esbuild and SDK; nothing is installed here. Both
// clients receive the same stub response (empty by default, typed for reads
// that validate the response). Governance is not exercised: it runs in the MCP's
// tools/call wrapper, outside handleTool, and the Python test passes no gate.
import { createRequire } from "node:module";
import { readFileSync, writeFileSync, mkdtempSync, mkdirSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const mcp = path.resolve(process.argv[2] ?? path.join(here, "..", "..", "mindgraph-mcp"));
const require = createRequire(path.join(mcp, "package.json"));
const esbuild = require("esbuild");
const version = JSON.parse(readFileSync(path.join(mcp, "package.json"), "utf8")).version;

const out = path.join(mkdtempSync(path.join(tmpdir(), "mg-fixtures-")), "tools.mjs");
await esbuild.build({
  stdin: {
    contents: 'export { handleTool } from "./src/tools.ts"; export { MindGraph } from "mindgraph";',
    resolveDir: mcp,
    loader: "ts",
  },
  bundle: true,
  platform: "node",
  format: "esm",
  outfile: out,
  define: { __PACKAGE_VERSION__: JSON.stringify(version) },
  banner: { js: "import { createRequire as __cr } from 'node:module'; const require = __cr(import.meta.url);" },
  logLevel: "error",
});
const { handleTool, MindGraph } = await import(pathToFileURL(out).href);

// Hermes's identity, mirrored on the Python side: agent_id is the provider
// default, and the invocation context carries the Hermes session and turn the
// plugin's Runtime scopes default idempotency keys by.
const BASE_URL = "http://mindgraph.test";
const AGENT_ID = "hermes";
const INVOCATION_CONTEXT = { harnessSessionId: "hermes-session", harnessTurnId: "1" };

const READY = {
  contract: "document-status.v1", document_uid: "doc/one", attempt_id: "a1", attempt_state: "completed",
  document_version: 1, generation_id: "g1", job_id: "j1", job_available: true, processing_status: "completed",
  content_revision: null, pipeline_digest: null, observed_at: "2026-10-10T12:00:00Z", error: null,
  readiness: { lexical: "ready", vector: "ready", extraction: "ready" },
};

// Record both the request and the model-facing text for these representative responses.
const READ_RESULTS = {
  retrieve_known_on: {
    known_on: { date: "2026-10-10", changed_since: 1, expansion: "skipped", pool_short: true },
    context_text: "Decision [n:tea]",
  },
  retrieve_merge_defaults: [{
    node_type: "Claim", similarity: 0.81, method: "semantic", node_a_summary: "", node_b_summary: "",
    edge_uid: "e1", node_a_uid: "a1", node_a_label: "Tea", node_a_truth_status: "asserted",
    node_b_uid: "b2", node_b_label: "Chai", node_b_truth_status: "superseded",
  }],
  retrieve_epistemic: {
    mode: "epistemic_support", survival_status: "partially_invalidated", has_broken_dependency: true,
    start_uid: "c1", k: 3, max_hops: 4, score_semantics: "ranking_triage_not_bayesian_posterior",
    chains: [{ node_uids: ["c1", "b"], labels: ["Claim", "Study"], derived_confidence: 0.6, support_cost: 0.510826, hop_count: 1 }],
  },
  retrieve_forage: {
    mode: "forage", query: "docs", stop_reason: "budget_reached", returned_count: 1, bridge_count: 1, inhibited_count: 2,
    items: [{ uid: "a1", node_type: "Decision", label: "Tea", score: 0.8, summary: "Green tea", facet: "tea", document_uid: null }],
  },
  retrieve_pareto: {
    mode: "pareto_paths", start_uid: "a", end_uid: "b", max_hops: 2, reference_time: 1791633600,
    frontier: [{ node_uid: "b", label: "Tea", uncertainty_tier: 0, staleness_tier: 1, hub_dilution_tier: 2 }],
  },
  retrieve_atms: {
    mode: "atms_support", start_uid: "c", target_uids: ["d"], max_hops: 3,
    targets: [{ node_uid: "d", label: "Tea", status: "supported", witness_limit_reached: true,
      minimal_witnesses: [{ assumption_uids: ["x", "y"], labels: ["Hot", "Cold"] }] }],
  },
  retrieve_cycles: {
    mode: "cycles", start_uid: "a", seed_uids: ["a", "b"], max_hops: 4,
    cycles: [{ component_id: 0, node_uids: ["a", "b"], labels: ["Tea", "Coffee"] }],
  },
  retrieve_thematic: {
    mode: "thematic_highways", start_uid: "a", k: 5, max_distance: 0.6,
    neighbors: [{ node_uid: "b", label: "Tea", layer: 1, distance: 0.17 }],
  },
  navigate_search: { text: "[n:a] Compiler", token: "page-two" },
  navigate_context: {
    context_text: "Tea", used_tokens: 80, working_set: { token: "held", turn: 1, entered: [{ uid: "a", label: "Tea" }],
      kept: [{ uid: "b" }], left: [{ uid: "c", reason: "dropped" }], changed: [{ uid: "d", standing: "withdrawn" }],
      pins_not_shown: ["e"] },
  },
};

const CASES = [
  ["ontology_schemas", "mindgraph_ontology", { action: "schemas" }],
  ["retrieve_known_on", "mindgraph_retrieve", { action: "context", query: "q", known_on: " 2026-10-10 ", include_forage: false }],
  ["retrieve_include_forage", "mindgraph_retrieve", { action: "context", query: "q", include_forage: true }],
  ["retrieve_counts", "mindgraph_retrieve", { action: "curation_counts", limit: 3 }],
  ["retrieve_merge_defaults", "mindgraph_retrieve", { action: "merge_candidates" }],
  ["retrieve_merge_page", "mindgraph_retrieve", { action: "merge_candidates", limit: 5, offset: 3, format: "json" }],
  ["retrieve_epistemic", "mindgraph_retrieve", { action: "epistemic_support", start_uid: "c1", k: 3, max_depth: 4 }],
  ["retrieve_forage", "mindgraph_retrieve", { action: "forage", query: "docs", limit: 7, as_of: " 2026-06 " }],
  ["retrieve_forage_time", "mindgraph_retrieve", { action: "forage", query: "docs", k: 2, limit: 4, as_of: "2026-06-08T06:00:00Z" }],
  ["retrieve_pareto", "mindgraph_retrieve", { action: "pareto_paths", start_uid: "a", end_uid: "b", max_depth: 2 }],
  ["retrieve_atms", "mindgraph_retrieve", { action: "atms_support", start_uid: "c", target_uids: ["d"], max_depth: 3 }],
  ["retrieve_cycles", "mindgraph_retrieve", { action: "cycles", start_uid: "a", target_uids: ["b"], edge_types: ["SUPPORTS"], max_depth: 4 }],
  ["retrieve_thematic", "mindgraph_retrieve", { action: "thematic_highways", start_uid: "a", max_distance: 0.6, limit: 5 }],
  ["decisions", "mindgraph_plan", { action: "get_decisions", project_uid: " project/one " }],
  ["remember_wait", "mindgraph_remember", { action: "remember", text: "Blue sky", async_embed: false }],
  ["remember_async", "mindgraph_remember", { action: "remember", text: "High clouds", async_embed: true }],
  ["document_status", "mindgraph_ingest", { action: "document_status", document_uid: "doc/one" }, READY],
  ["document_ready", "mindgraph_ingest", { action: "document_status", document_uid: "doc/one", until: "vector", attempt_id: "a1", wait_seconds: 3 }, READY],
  ["navigate_search", "mindgraph_navigate", { move: "search", query: "compiler", source: "both", node_types: ["Claim"], limit: 2, project_uid: "p1" }],
  ["navigate_lookup", "mindgraph_navigate", { move: "lookup", name: "Ada" }],
  ["navigate_open", "mindgraph_navigate", { move: "open", handles: ["n:a"], range: [20, 200] }],
  ["navigate_around", "mindgraph_navigate", { move: "around", handles: ["c:a"], window: 2 }],
  ["navigate_follow", "mindgraph_navigate", { move: "follow", handles: ["n:a"], relations: ["SUPPORTS"], direction: "out", depth: 2 }],
  ["navigate_walk", "mindgraph_navigate", { move: "walk", handles: ["e:a"], rounds: 2, budget_tokens: 800 }],
  ["navigate_check", "mindgraph_navigate", { move: "check", handles: ["n:c"], valid_at: "2026-10-01" }],
  ["navigate_more", "mindgraph_navigate", { move: "more", token: "next-page" }],
  ["navigate_context", "mindgraph_navigate", { move: "context", new_session: true, token: "old", text: "tea", pin: ["e:a"], focus: ["n:b"], drop: ["n:c"] }],
  ["retrieve_context_default", "mindgraph_retrieve", { action: "context", query: "Kissinger NATO" }],
  [
    "retrieve_context_as_of_exhaustive",
    "mindgraph_retrieve",
    { action: "context", query: "board members", as_of: "2024-03-01", retrieval_mode: "exhaustive", max_output_chars: 8000 },
  ],
  ["retrieve_context_json", "mindgraph_retrieve", { action: "context", query: "q", format: "json", include_documents: false }],
  ["retrieve_context_chunks", "mindgraph_retrieve", { action: "context", query: "q", include_chunks: true, limit: 4 }],
  ["retrieve_context_no_chunks", "mindgraph_retrieve", { action: "context", query: "q", include_chunks: false }],
  ["memory_topic_chunks", "mindgraph_memory", { action: "context", mode: "topic", query: "q", include_chunks: true, limit: 4 }],
  ["memory_topic_no_chunks", "mindgraph_memory", { action: "context", mode: "topic", query: "q", include_chunks: false }],
  ["retrieve_text", "mindgraph_retrieve", { action: "text", query: "NATO", limit: 3, node_types: ["Claim"] }],
  ["retrieve_hybrid", "mindgraph_retrieve", { action: "hybrid", query: "NATO", limit: 5, explain: true }],
  [
    "retrieve_neighborhood",
    "mindgraph_retrieve",
    { action: "neighborhood", start_uid: "n1", max_depth: 2, direction: "outgoing", edge_types: ["SUPPORTS"] },
  ],
  ["remember", "mindgraph_remember", { action: "remember", text: "Prefers tea", custom_id: "pref-tea", label: "Tea" }],
  ["forget", "mindgraph_remember", { action: "forget", custom_id: "pref-tea", dry_run: true, reason: "test" }],
  ["forget_preview", "mindgraph_remember", { action: "forget", uid: "n1" }],
  ["forget_confirmed", "mindgraph_remember", { action: "forget", uid: "n1", confirm: true }],
  ["restore", "mindgraph_remember", { action: "restore", uid: "n1", edge_uids: ["e1", "e2", "e1"] }],
  ["ingest_wait", "mindgraph_ingest", { action: "job_status", job_id: "j1", wait_seconds: 50 }],
  ["synthesis_wait", "mindgraph_synthesize", { action: "job_status", job_id: "j2", wait_seconds: 50 }],
  ["memory_brief", "mindgraph_memory", { action: "context", mode: "brief", project_uid: "p1" }],
  ["capture_journal", "mindgraph_capture", { action: "journal", label: "Day", content: "Shipped", mood: "good", tags: ["x"] }],
  [
    "capture_entity",
    "mindgraph_capture",
    { action: "entity", label: "Ada Lovelace", summary: "Mathematician", entity_type: "person", props: { born: 1815 } },
  ],
  [
    "reason_claim",
    "mindgraph_reason",
    {
      action: "claim",
      claim: { label: "Tea improves focus", content: "Measured", confidence: 0.7 },
      evidence: [{ label: "Study", description: "n=20" }],
      warrant: { label: "Caffeine", content: "Stimulant" },
    },
  ],
  ["commit_goal", "mindgraph_commit", { action: "goal", label: "Ship parity", summary: "Hermes = MCP", salience: 0.8 }],
  [
    "plan_create_task",
    "mindgraph_plan",
    { action: "create_task", label: "Port as_of", summary: "retrieve context", scope_uids: ["space:x"] },
  ],
  ["plan_resume_work", "mindgraph_plan", { action: "resume_work", limit: 5 }],
  [
    "ingest_session",
    "mindgraph_ingest",
    { action: "session", content: "user: hi\nassistant: hello", title: "Chat", layers: ["epistemic"] },
  ],
  ["series_latest", "mindgraph_series_query", { action: "latest", series_uid: "s1" }],
  ["memory_context_topic", "mindgraph_memory", { action: "context", mode: "topic", query: "NATO", limit: 5 }],
];

const realFetch = globalThis.fetch;
let recorded = [];
let response;
globalThis.fetch = async (url, init = {}) => {
  const target = new URL(String(url));
  recorded.push({
    method: (init.method ?? "GET").toUpperCase(),
    path: target.pathname + target.search,
    body: init.body === undefined || init.body === null ? null : JSON.parse(init.body),
  });
  return new Response(JSON.stringify(response ?? {}), { status: 200, headers: { "content-type": "application/json" } });
};

const cases = [];
try {
  for (const [id, tool, args, reply] of CASES) {
    response = READ_RESULTS[id] ?? reply;
    recorded = [];
    const client = new MindGraph({ baseUrl: BASE_URL, apiKey: "mg_test", maxRetries: 0 });
    const toolArgs = { ...args, agent_id: AGENT_ID, invocation_context: INVOCATION_CONTEXT };
    // Replay the original args in Hermes. Ask the older MCP explicitly for
    // Hermes' direct default so the fixture records the real SDK request.
    if (version === "0.41.0" && args.action === "context" &&
        (tool === "mindgraph_retrieve" || (tool === "mindgraph_memory" && args.mode === "topic"))) {
      toolArgs.graph_expansion_limit ??= 0;
    }
    const result = await handleTool(client, tool, toolArgs, { profile: "general", harness: "hermes", agentId: AGENT_ID });
    if (result.isError) throw new Error(`${id}: MCP returned an error: ${JSON.stringify(result.content)}`);
    if (!recorded.length) throw new Error(`${id}: no MCP requests were recorded`);
    const rendered = READ_RESULTS[id] ? result.content[0].text : undefined;
    cases.push({ id, tool, args, response, rendered, requests: recorded });
  }
} finally {
  globalThis.fetch = realFetch;
}

const target = path.join(here, "..", "tests", "fixtures", "mcp_requests.json");
mkdirSync(path.dirname(target), { recursive: true });
writeFileSync(
  target,
  JSON.stringify(
    { mcp_version: version, base_url: BASE_URL, agent_id: AGENT_ID, invocation_context: INVOCATION_CONTEXT, cases },
    null,
    2,
  ) + "\n",
);
console.log(`tests/fixtures/mcp_requests.json: mindgraph-mcp ${version}, ${cases.length} cases`);
