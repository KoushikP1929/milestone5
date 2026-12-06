from __future__ import annotations

import pytest

from src.mcp_client import list_tools
from src.tools import append_to_notes_doc, create_email_draft

EXPECTED_TOOLS = {"append_to_notes_doc", "create_email_draft"}


def test_server_exposes_exactly_the_two_approval_gated_tools() -> None:
    tools = list_tools()
    names = {tool["name"] for tool in tools}
    assert names == EXPECTED_TOOLS


def test_tool_schemas_describe_the_required_arguments() -> None:
    tools = {tool["name"]: tool for tool in list_tools()}

    doc_schema = tools["append_to_notes_doc"]["input_schema"]
    assert set(doc_schema["properties"]) == {
        "date",
        "top_themes",
        "weekly_pulse",
        "identified_fee_issue",
        "explanation_bullets",
        "source_links",
    }
    assert set(doc_schema.get("required", [])) == set(doc_schema["properties"])

    mail_schema = tools["create_email_draft"]["input_schema"]
    assert set(mail_schema["properties"]) == {"subject", "body"}
    assert set(mail_schema.get("required", [])) == {"subject", "body"}


def test_doc_tool_rejects_bad_input_before_any_external_call() -> None:
    result = append_to_notes_doc(
        date="06/12/2026",
        top_themes=["Fees"],
        weekly_pulse="Body",
        identified_fee_issue="Issue",
        explanation_bullets=["Bullet"],
        source_links=["https://groww.in/pricing", "https://groww.in/pricing"],
    )
    assert result["ok"] is False
    assert "ISO date" in result["error"]


def test_doc_tool_rejects_links_outside_the_allow_list() -> None:
    result = append_to_notes_doc(
        date="2026-12-06",
        top_themes=["Fees"],
        weekly_pulse="Body",
        identified_fee_issue="Issue",
        explanation_bullets=["Bullet"],
        source_links=["https://groww.in/pricing", "https://example.com/charges"],
    )
    assert result["ok"] is False
    assert "allow-list" in result["error"]


def test_doc_tool_rejects_an_over_long_pulse() -> None:
    result = append_to_notes_doc(
        date="2026-12-06",
        top_themes=["Fees"],
        weekly_pulse="word " * 251,
        identified_fee_issue="Issue",
        explanation_bullets=["Bullet"],
        source_links=[
            "https://groww.in/pricing",
            "https://groww.in/help/payments/payments-charges/what-are-dp-charges-depository-participant-charges-1",
        ],
    )
    assert result["ok"] is False
    assert "limit is 250" in result["error"]


@pytest.mark.parametrize(
    "subject",
    [
        "Weekly update",
        "Weekly Product Pulse — Fees",
        "Pulse + Customer Clarification — Fees",
    ],
)
def test_email_tool_rejects_wrong_subject_before_any_external_call(subject: str) -> None:
    result = create_email_draft(subject=subject, body="Body with Last checked: 2026-12-06")
    assert result["ok"] is False
    assert "subject must start with" in result["error"]


def test_email_tool_rejects_body_without_last_checked() -> None:
    result = create_email_draft(
        subject="Weekly Product Pulse + Customer Clarification — Fees (2026-12-06)",
        body="Body without the required line",
    )
    assert result["ok"] is False
    assert "Last checked" in result["error"]
