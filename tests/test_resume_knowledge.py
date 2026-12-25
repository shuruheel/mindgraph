"""The lessons, risks and scope note of a ``resume_work`` response, in the server's format."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from hermes_mindgraph_plugin.render import KNOWLEDGE_UNCHECKED, KNOWLEDGE_UNREADABLE, render_resume_context
from test_memory_tool import call

LESSON = {
    "uid": "lesson-1",
    "label": "Check the date first",
    "summary": "The first draft had the wrong year.",
    "node_type": "Lesson",
    "confidence": 0.9,
}
RISK = {
    "uid": "risk-1",
    "label": "Two rooms share a name",
    "summary": "Guests may go to the wrong one.",
    "node_type": "RiskAssessment",
    "confidence": 0.7,
}
HEADING = "Relevant lessons and risks"


def resumed(**fields):
    return {"action": "resume_work", "task": {"uid": "task-1", "node_type": "Task", "label": "Ship it"}, **fields}


@pytest.mark.parametrize("knowledge", [[LESSON, RISK], {"lessons": [LESSON], "risks": [RISK]}])
def test_both_formats_are_shown(runtime, fake_client, knowledge):
    fake_client.responses["plan"] = resumed(knowledge=knowledge)
    result = call(runtime, {"action": "context", "mode": "resume"})
    assert "[lesson-1]" in result["result"] and "[risk-1]" in result["result"]
    assert result["structured"]["budget"]["returned_items"] == 3, "the task, the lesson and the risk"
    assert KNOWLEDGE_UNREADABLE not in result["result"]


@pytest.mark.parametrize(
    "knowledge",
    [
        "none",
        {"insights": [LESSON]},
        {"lessons": [], "insights": [LESSON]},
        {"lessons": {"first": LESSON}},
        ["Check the date first"],
    ],
)
@pytest.mark.parametrize("mode", ["resume", "brief"])
def test_an_unknown_format_is_reported(runtime, fake_client, knowledge, mode):
    fake_client.responses["plan"] = resumed(knowledge=knowledge)
    result = call(runtime, {"action": "context", "mode": mode})
    assert KNOWLEDGE_UNREADABLE in result["result"]
    assert "knowledge_unreadable" in [warning["code"] for warning in result["structured"]["warnings"]]


def test_the_readable_part_is_kept():
    text = render_resume_context(resumed(knowledge=[LESSON, "?"]))
    assert "[lesson-1]" in text and KNOWLEDGE_UNREADABLE in text


@pytest.mark.parametrize("fields", [{}, {"knowledge": []}, {"knowledge": {"lessons": [], "risks": []}}])
def test_no_lessons_adds_nothing(fields):
    assert HEADING not in render_resume_context(resumed(knowledge_may_be_replaced=True, **fields))


def test_unchecked_lessons_are_named_as_such():
    assert KNOWLEDGE_UNCHECKED in render_resume_context(resumed(knowledge=[LESSON], knowledge_may_be_replaced=True))
    assert KNOWLEDGE_UNCHECKED not in render_resume_context(resumed(knowledge=[LESSON]))


def test_tasks_outside_the_scope_are_counted():
    # The server sends a count, and only when it is above zero.
    none = {"action": "resume_work", "task": None, "status": "no_eligible_work", "truncated": False}
    assert "3 task(s) exist outside the requested scope." in render_resume_context({**none, "scoped_out_tasks": 3})
    assert "outside the requested scope" not in render_resume_context(none)


# A ``resume_work`` response recorded from a local test server, with made-up data. mindgraph-mcp
# tests against the same file. Record it again when the server's format changes.
RECORDED = json.loads((Path(__file__).parent / "fixtures" / "resume_work.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("mode", ["resume", "brief"])
def test_a_recorded_server_response_is_shown_in_full(runtime, fake_client, mode):
    fake_client.responses["plan"] = RECORDED
    result = call(runtime, {"action": "context", "mode": mode})
    for label in (
        "Send the invitations",
        "Host the summer dinner",
        "Check the guest list",
        "Print the cards",
        "Check the date first",
        "Two rooms share a name",
    ):
        assert label in result["result"]
    assert KNOWLEDGE_UNREADABLE not in result["result"] and KNOWLEDGE_UNCHECKED not in result["result"]
    assert "knowledge_unreadable" not in [warning["code"] for warning in result["structured"]["warnings"]]
