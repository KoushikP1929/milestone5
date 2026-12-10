from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

import app as main_app
from src import paths
from src.generators import FALLBACK_BULLETS


def _setup_client(monkeypatch, tmp_path: Path, passcode: str = "pin-123") -> TestClient:
    monkeypatch.setattr(paths, "WRITABLE_ROOT", tmp_path)
    monkeypatch.setenv("APPROVAL_PASSCODE", passcode)
    monkeypatch.setenv("GEMINI_API_KEY", "")
    main_app._CACHE.clear()
    return TestClient(main_app.app)


def test_all_six_tabs_render(monkeypatch, tmp_path: Path) -> None:
    client = _setup_client(monkeypatch, tmp_path)
    for route, heading in (
        ("/", "Overview"),
        ("/upload", "Upload Reviews"),
        ("/intelligence", "Review Intelligence"),
        ("/pulse", "Product Pulse"),
        ("/fee-explainer", "Fee Explainer"),
        ("/approval", "Approval Centre"),
    ):
        resp = client.get(route)
        assert resp.status_code == 200, f"{route} failed"
        assert heading in resp.text


def test_evidence_api_filters_by_theme_and_query(monkeypatch, tmp_path: Path) -> None:
    client = _setup_client(monkeypatch, tmp_path)
    resp = client.get("/api/evidence?theme=fees&limit=10")
    assert resp.status_code == 200
    data = resp.json()
    assert data["theme_id"] == "fees"
    assert data["total"] > 0
    assert 0 < len(data["items"]) <= 10

    search_resp = client.get("/api/evidence?theme=fees&q=brokerage&limit=5")
    assert search_resp.status_code == 200
    for item in search_resp.json()["items"]:
        assert "brokerage" in item["text"].lower() or "brokerage" in item["review_id"].lower()


def test_upload_csv_validates_scrubs_and_reloads_sample(monkeypatch, tmp_path: Path) -> None:
    client = _setup_client(monkeypatch, tmp_path)

    # Missing required columns -> 400
    bad_csv = b"id,text\n1,hello\n"
    bad_resp = client.post("/upload", files={"file": ("bad.csv", bad_csv, "text/csv")})
    assert bad_resp.status_code == 400
    assert "Missing required column(s)" in bad_resp.text

    # Valid CSV with PII + fee + reliability + support reviews
    csv_lines = [
        "review_id,review_date,rating,review_text",
        'u-1,2026-12-01,1,"Hidden brokerage and DP charge deducted! My email is user@example.com and PAN ABCDE1234F."',
        'u-2,2026-12-02,1,"App crashed during live order execution and froze on stop loss."',
        'u-3,2026-12-03,2,"Customer support did not respond to my ticket for three days."',
        'u-4,2026-12-04,5,"Easy interface for beginners and fast portfolio view."',
    ]
    good_resp = client.post(
        "/upload",
        files={"file": ("custom.csv", "\n".join(csv_lines).encode("utf-8"), "text/csv")},
        follow_redirects=False,
    )
    assert good_resp.status_code == 303
    assert good_resp.headers["location"] == "/intelligence"

    ev_resp = client.get("/api/evidence?theme=fees")
    assert ev_resp.status_code == 200
    ev_items = ev_resp.json()["items"]
    assert any(item["review_id"] == "u-1" for item in ev_items)
    assert "[REDACTED_EMAIL]" in ev_items[0]["text"]
    assert "[REDACTED_PAN]" in ev_items[0]["text"]

    # Reload sample restores bundled_sample
    reload_resp = client.post("/reload-sample", data={"next": "/"}, follow_redirects=False)
    assert reload_resp.status_code == 303
    status_resp = client.get("/api/status")
    assert status_resp.json()["run_state"]["source"] == "bundled_sample"


def test_pulse_and_explainer_edit_guards_and_approval_override(monkeypatch, tmp_path: Path) -> None:
    client = _setup_client(monkeypatch, tmp_path, passcode="pin-123")

    # Pulse > 250 words rejected
    too_long = "word " * 255
    bad_pulse = client.post("/api/pulse", json={"weekly_pulse": too_long})
    assert bad_pulse.status_code == 400

    # Valid pulse saved
    valid_pulse = "# Groww — Weekly Product Pulse\n\nUpdated pulse draft for approval."
    ok_pulse = client.post("/api/pulse", json={"weekly_pulse": valid_pulse})
    assert ok_pulse.status_code == 200
    assert ok_pulse.json()["ok"] is True

    # Fee explainer advice language rejected
    bad_exp = client.post(
        "/api/fee-explainer",
        json={"bullets": ["You should buy today.", *list(FALLBACK_BULLETS[:2])]},
    )
    assert bad_exp.status_code == 400

    # Valid grounded bullets saved
    edited_bullets = list(FALLBACK_BULLETS[:4])
    ok_exp = client.post("/api/fee-explainer", json={"bullets": edited_bullets})
    assert ok_exp.status_code == 200

    # Reject via /approve with overrides performs 0 MCP calls and validates overrides
    reject_resp = client.post(
        "/approve",
        data={
            "approver": "QA",
            "decision": "reject",
            "passcode": "pin-123",
            "weekly_pulse_override": valid_pulse,
            "explanation_bullets_override": json.dumps(edited_bullets),
        },
    )
    assert reject_resp.status_code == 200
    assert "No actions were taken" in reject_resp.text

    # Invalid pulse override on /approve is blocked with 400
    bad_override = client.post(
        "/approve",
        data={
            "approver": "QA",
            "decision": "reject",
            "passcode": "pin-123",
            "weekly_pulse_override": too_long,
        },
    )
    assert bad_override.status_code == 400
