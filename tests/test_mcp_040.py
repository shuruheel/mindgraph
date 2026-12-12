"""MCP 0.40 behavior that a single request recording cannot establish."""

from __future__ import annotations

import json

import httpx
import pytest
from hermes_mindgraph_plugin.dispatch import handle_tool
from hermes_mindgraph_plugin.governance import tool_mutability
from hermes_mindgraph_plugin.memory_tool import MemoryRuntimeConfig
from hermes_mindgraph_plugin.results import is_error
from hermes_mindgraph_plugin.runtime import Runtime
from mindgraph import DocumentSupersededError, DocumentWaitTimeoutError, MindGraph, MindGraphError


def call(runtime, tool, **args):
    return json.loads(handle_tool(runtime, None, MemoryRuntimeConfig(), "mindgraph_" + tool, args))


def test_document_status_null_error_is_a_success():
    assert not is_error('{"contract":"document-status.v1","error":null}')
    assert is_error('{"error":"unsupported"}')
    assert is_error('{"error":{"code":"failed"}}')


def test_read_classification_is_action_aware():
    assert tool_mutability("mindgraph_navigate", None) == "read"
    assert tool_mutability("mindgraph_plan", "get_decisions") == "read"
    assert tool_mutability("mindgraph_ingest", "document_status") == "read"
    assert tool_mutability("mindgraph_ingest", "document") == "write"
    assert tool_mutability("mindgraph_remember", "remember") == "write"


@pytest.mark.parametrize("value", ["false", None, 0, 1])
def test_invalid_embedding_mode_never_writes(runtime, fake_client, value):
    result = call(runtime, "remember", action="remember", text="note", async_embed=value)
    assert result == {"error": "async_embed must be a boolean"}
    assert not fake_client.calls


def test_navigation_tokens_are_independent_opaque_and_scoped(runtime, fake_client):
    fake_client.responses["navigate"] = {"text": "Tea", "token": "page-2"}
    assert call(runtime, "navigate", move="search", query="tea") == {"result": "Tea"}
    other = Runtime("other-profile", session_id=runtime.session_id, client=fake_client)
    assert call(other, "navigate", move="more")["code"] == "nothing_to_continue"
    runtime.session_id = "different"
    assert call(runtime, "navigate", move="more")["code"] == "nothing_to_continue"
    runtime.session_id = "sess-1"
    fake_client.responses["navigate"] = {"working_set": {"token": "context-secret"}, "context_text": "Tea"}
    assert "context-secret" not in str(call(runtime, "navigate", move="context", text="tea"))
    fake_client.responses["navigate"] = {"text": "Coffee"}
    assert call(runtime, "navigate", move="more") == {"result": "Coffee"}
    assert call(runtime, "navigate", move="more")["code"] == "nothing_to_continue"
    call(runtime, "navigate", move="context", pin=["n:1"])
    call(runtime, "navigate", move="context", token="override", new_session=True, text="new")
    call(runtime, "navigate", move="context", text="again")
    assert fake_client.called("navigate") == [
        (("search",), {"query": "tea"}),
        (("context",), {"text": "tea"}),
        (("more",), {"token": "page-2"}),
        (("context",), {"pin": ["n:1"], "token": "context-secret"}),
        (("context",), {"text": "new"}),
        (("context",), {"text": "again"}),
    ]


def test_navigation_session_cache_is_bounded_and_lru(runtime):
    store = runtime.navigation
    store.get("old").more = "keep"
    store.get("evict").more = "gone"
    for i in range(62):
        store.get(str(i))
    store.get("old")
    store.get("new")
    assert store.get("evict").more is None
    assert store.get("old").more == "keep"
    store.drop("old")
    assert store.get("old").more is None


def test_navigation_recovers_only_a_held_unreadable_token_with_text(runtime, fake_client):
    def context(move, **body):
        if "token" in body:
            raise MindGraphError("Expired", 400, {"code": "working_set_token_unreadable"})
        return {"working_set": {"token": "held"}, "context_text": "started"}

    fake_client.responses["navigate"] = context
    call(runtime, "navigate", move="context", text="first")
    result = call(runtime, "navigate", move="context", text="explicit", token="caller")
    assert result["code"] == "working_set_token_unreadable"
    assert len(fake_client.calls) == 2
    assert "started" in call(runtime, "navigate", move="context", text="second")["result"]
    assert fake_client.called("navigate")[-2:] == [
        (("context",), {"token": "held", "text": "second"}), (("context",), {"text": "second"}),
    ]
    assert call(runtime, "navigate", move="context")["code"] == "working_set_token_unreadable"
    assert len(fake_client.calls) == 5


def test_navigation_rejects_bad_moves_and_explains_older_servers(runtime, fake_client):
    assert call(runtime, "navigate", move="delete")["code"] == "invalid_move"
    assert not fake_client.calls
    fake_client.responses["navigate"] = MindGraphError("Unavailable", 501, {})
    result = call(runtime, "navigate", action="check", handles=["n:1"])
    assert result["code"] == "move_not_built" and result["status"] == 501
    assert "epistemic_support" in result["error"]


def test_project_decisions_are_linked_read_only_and_escaped(runtime, fake_client):
    runtime.dashboard_url = "https://dashboard.test"
    fake_client.responses["_request"] = {
        "counts": {"pending": 2},
        "items": [{"approval_id": "one&two", "card_uid": "else"}, {"card_uid": "a/b"}],
    }
    assert "error" in call(runtime, "plan", action="get_decisions", project_uid=" ")
    result = call(runtime, "plan", action="get_decisions", project_uid=" p?# ")
    assert fake_client.called("_request") == [(("GET", "/v1/projects/p%3F%23/decisions"), {})]
    assert result["project_uid"] == "p?#" and result["counts"]["pending"] == 2
    base = "https://dashboard.test/dashboard/agents?project=p%3F%23"
    assert [item["open_url"] for item in result["items"]] == [base + "&approval=one%26two", base + "&card=a%2Fb"]
    fake_client.responses["_request"] = MindGraphError("Not found", 404, {})
    assert "not found" in call(runtime, "plan", action="get_decisions", project_uid="p")["error"]


@pytest.mark.parametrize("fmt", ["text", "json"])
def test_recorded_time_refuses_current_answer_without_echo(runtime, fake_client, fmt):
    fake_client.responses["retrieve_context"] = {"context_text": "present-day answer"}
    result = call(runtime, "retrieve", action="context", query="q", known_on="2026-01-03", format=fmt)
    assert result["code"] == "known_on_ignored" and "present-day" not in str(result)


def test_known_on_note_is_included_in_the_budget(runtime, fake_client):
    fake_client.responses["retrieve_context"] = {
        "known_on": {"date": "2026-01-03", "changed_since": 2}, "context_text": "a" * 1000,
    }
    result = call(runtime, "retrieve", action="context", query="q", known_on="2026-01-03", max_output_chars=512)
    assert len(result["result"]) <= 512 and "2 returned items changed" in result["result"]


@pytest.mark.parametrize("action", ["forage", "epistemic_support", "pareto_paths", "atms_support", "cycles", "thematic_highways"])
def test_evidence_reads_require_a_query_or_start(runtime, fake_client, action):
    assert "required" in call(runtime, "retrieve", action=action)["error"]
    assert not fake_client.calls


def test_candidates_are_bounded_by_whole_pairs_with_a_raw_escape(runtime, fake_client):
    pairs = [
        {"edge_uid": f"edge-{i:02}", "node_a_uid": f"left-{i:02}", "node_b_uid": f"right-{i:02}"}
        for i in range(30)
    ]
    fake_client.responses["retrieve"] = pairs
    shown = call(runtime, "retrieve", action="merge_candidates", max_output_chars=512)["result"]
    assert "omitted" in shown and "edge-00" in shown and len(shown) <= 512
    for pair in pairs:
        assert len({uid in shown for uid in pair.values()}) == 1
    assert call(runtime, "retrieve", action="merge_candidates", format="json") == pairs


@pytest.mark.parametrize("bad", [{"attempt_id": ""}, {"attempt_id": 1}, {"until": "all"}, {"document_uid": ""}])
def test_invalid_status_reads_never_reach_the_client(runtime, fake_client, bad):
    args = {"document_uid": "d", **bad}
    assert "error" in call(runtime, "ingest", action="document_status", **args)
    assert not fake_client.calls


def test_document_wait_is_bounded_and_never_resubmits(runtime, fake_client):
    status = {"attempt_id": "a1", "attempt_state": "running", "document_uid": "doc"}
    fake_client.responses["wait_for_document"] = DocumentWaitTimeoutError("doc", "a1", status)
    result = call(runtime, "ingest", action="document_status", document_uid="doc", wait_seconds=120)
    assert result["still_running"] is True and result["attempt_id"] == "a1"
    assert fake_client.calls == [
        ("wait_for_document", ("doc",), {"attempt_id": None, "until": "extraction", "timeout_ms": 50_000}),
    ]
    fake_client.responses["wait_for_document"] = DocumentWaitTimeoutError("doc", None, None)
    assert call(runtime, "ingest", action="document_status", document_uid="doc", wait_seconds=1)["code"] == "document_wait_timeout"


@pytest.mark.parametrize("kind", ["immediate", "ready", "timeout", "superseded"])
def test_document_status_never_reports_another_document(runtime, fake_client, kind):
    status = {"document_uid": "other-document", "attempt_id": "private-attempt"}
    reply = status
    if kind == "timeout":
        reply = DocumentWaitTimeoutError("doc", None, status)
    if kind == "superseded":
        reply = DocumentSupersededError("doc", "wanted", "private-attempt", status)
    fake_client.responses["get_document_status" if kind == "immediate" else "wait_for_document"] = reply
    result = call(runtime, "ingest", action="document_status", document_uid="doc", wait_seconds=0 if kind == "immediate" else 1)
    assert result["code"] == "incompatible_response"
    assert "private-attempt" not in str(result) and "other-document" not in str(result)


@pytest.mark.parametrize(("observed", "state", "code"), [
    ("other", "ready", "document_superseded"),
    ("a1", "not_requested", "readiness_not_requested"),
    ("a1", "not_ready", "document_incomplete"),
    ("a1", "unknown", "readiness_unknown"),
    (None, "ready", "readiness_unknown"),
])
def test_document_wait_preserves_sdk_terminal_evidence(observed, state, code):
    status = {
        "contract": "document-status.v1", "document_uid": "d", "attempt_id": observed, "attempt_state": "partial",
        "readiness": {"lexical": "ready", "vector": state, "extraction": "ready"},
    }
    requests = []

    def respond(request):
        requests.append((request.method, request.url.path))
        return httpx.Response(200, json=status)

    client = MindGraph("https://mindgraph.test", api_key="mg_test", max_retries=0)
    client._client.close()
    client._client = httpx.Client(base_url="https://mindgraph.test", transport=httpx.MockTransport(respond))
    runtime = Runtime("mg_test", client=client)
    try:
        result = call(runtime, "ingest", action="document_status", document_uid="d",
                      attempt_id="a1", until="vector", wait_seconds=1)
    finally:
        runtime.close()
    assert result["code"] == code and result["last_status"] == status and result["retriable"] is False
    assert requests == [("GET", "/ingest/document/d/status")]
    if code == "document_superseded":
        assert result["expected_attempt_id"] == "a1" and result["observed_attempt_id"] == "other"
    if code in ("readiness_not_requested", "document_incomplete"):
        assert result["dimension"] == "vector"
