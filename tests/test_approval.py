from __future__ import annotations

import json

import pytest

from src import approval


@pytest.fixture
def payload() -> dict:
    return {
        "date": "2026-12-06",
        "top_themes": ["Fees", "Reliability", "Support"],
        "weekly_pulse": "# Pulse\n\nShort weekly pulse body.",
        "identified_fee_issue": "Brokerage and DP charges feel hidden.",
        "explanation_bullets": ["Brokerage is 0.1% or ₹20.", "DP charges apply on sells."],
        "source_links": [
            "https://groww.in/pricing",
            "https://groww.in/help/payments/payments-charges/what-are-dp-charges-depository-participant-charges-1",
        ],
    }


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    audit_log = tmp_path / "audit_log.jsonl"
    out_dir = tmp_path / "outputs"
    monkeypatch.setattr(approval, "AUDIT_LOG", audit_log)
    monkeypatch.setattr(approval, "OUTPUT_DIR", out_dir)
    return {"audit": audit_log, "outputs": out_dir}


def _events(path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def test_rejection_performs_zero_tool_calls(payload: dict, isolated) -> None:
    calls: list[tuple[str, dict]] = []

    def caller(name: str, arguments: dict) -> dict:
        calls.append((name, arguments))
        return {"ok": True}

    result = approval.run_actions(payload, approver="reviewer", approved=False, caller=caller)

    assert calls == []
    assert result["approved"] is False
    assert result["results"] == []
    assert result["approver"] == "reviewer"

    events = [record["event"] for record in _events(isolated["audit"])]
    assert events == ["approval_decision", "actions_blocked"]


def test_approval_calls_both_tools_in_order(payload: dict, isolated) -> None:
    calls: list[str] = []

    def caller(name: str, arguments: dict) -> dict:
        calls.append(name)
        if name == "append_to_notes_doc":
            return {"ok": True, "mode": "notion", "page_url": "https://www.notion.so/x"}
        return {"ok": True, "mode": "gmail", "draft_id": "draft-1", "sent": False}

    result = approval.run_actions(payload, approver="reviewer", approved=True, caller=caller)

    assert calls == ["append_to_notes_doc", "create_email_draft"]
    assert [item["tool"] for item in result["results"]] == calls
    assert all(item["ok"] for item in result["results"])
    assert result["payload_sha"]

    events = [record["event"] for record in _events(isolated["audit"])]
    assert events == [
        "approval_decision",
        "tool_call_started",
        "tool_call_finished",
        "tool_call_started",
        "tool_call_finished",
    ]


def test_approval_records_a_tool_crash_instead_of_faking_success(payload: dict, isolated) -> None:
    def caller(name: str, arguments: dict) -> dict:
        raise RuntimeError("network down")

    result = approval.run_actions(payload, approver="reviewer", approved=True, caller=caller)

    assert len(result["results"]) == 2
    for record in result["results"]:
        assert record["ok"] is False
        assert "network down" in record["error"]
    events = _events(isolated["audit"])
    finished = [record for record in events if record["event"] == "tool_call_finished"]
    assert len(finished) == 2
    assert all(record["ok"] is False for record in finished)


def test_doc_payload_uses_the_required_six_fields(payload: dict) -> None:
    required = {
        "date",
        "top_themes",
        "weekly_pulse",
        "identified_fee_issue",
        "explanation_bullets",
        "source_links",
    }
    assert required.issubset(payload)
    assert len(payload["source_links"]) == 2
    assert len(payload["top_themes"]) == 3
