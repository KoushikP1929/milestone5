from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from src import paths
from src.config import Settings
from src.integrations import gmail


def test_resolve_read_and_write_overlay_on_writable_root(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(paths, "WRITABLE_ROOT", tmp_path)
    bundle_file = paths.PROJECT_ROOT / "outputs" / "weekly_pulse.md"

    # Before any write, resolve_read points to the bundled file.
    assert paths.resolve_read(bundle_file) == bundle_file

    # resolve_write redirects into tmp_path and resolve_read picks up the new copy.
    target = paths.resolve_write(bundle_file)
    assert target == tmp_path / "outputs" / "weekly_pulse.md"
    target.write_text("updated pulse", encoding="utf-8")
    assert paths.resolve_read(bundle_file) == target

    # seed_from_bundle copies existing bundle content before appending.
    audit_target = paths.resolve_write(paths.AUDIT_LOG, seed_from_bundle=True)
    assert audit_target == tmp_path / "data" / "audit_log.jsonl"
    assert audit_target.is_file()


def test_gmail_loads_from_env_json_and_creates_draft_via_requests(monkeypatch) -> None:
    token_info = {
        "token": "ya29.fake-access-token",
        "refresh_token": "1//fake-refresh",
        "token_uri": "https://oauth2.googleapis.com/token",
        "client_id": "client-123",
        "client_secret": "secret-123",
        "scopes": gmail.SCOPES,
        "expiry": "2099-01-01T00:00:00Z",
    }
    settings = Settings(
        gemini_api_key="",
        gemini_model="gemini-3.5-flash-lite",
        gemini_fallback_model="gemini-3.1-flash-lite",
        notion_token="",
        notion_page_id="",
        gmail_credentials_file=Path("secrets/credentials.json"),
        gmail_token_file=Path("secrets/nonexistent_token.json"),
        gmail_token_json=json.dumps(token_info),
        gmail_draft_to="team@example.com",
        approval_passcode="",
        timezone="Asia/Kolkata",
    )

    assert settings.gmail_ready is True

    captured: dict = {}

    def fake_post(url: str, headers: dict, json: dict, timeout: int):
        captured["url"] = url
        captured["headers"] = headers
        captured["json"] = json
        return SimpleNamespace(
            status_code=200,
            json=lambda: {"id": "draft-xyz", "message": {"id": "msg-123"}},
        )

    monkeypatch.setattr(gmail.requests, "post", fake_post)
    result = gmail.create_draft(settings, "Weekly Product Pulse + Customer Clarification — Test", "Body")

    assert captured["url"] == gmail.GMAIL_DRAFTS_URL
    assert captured["headers"]["Authorization"] == "Bearer ya29.fake-access-token"
    assert result["mode"] == "gmail"
    assert result["draft_id"] == "draft-xyz"
    assert result["sent"] is False


def test_api_index_serves_full_app_and_enforces_optional_passcode(monkeypatch, tmp_path: Path) -> None:
    import api.index as vercel_entry
    import app as main_app

    monkeypatch.setattr(paths, "WRITABLE_ROOT", tmp_path)
    monkeypatch.setenv("APPROVAL_PASSCODE", "secret-pin")
    main_app._CACHE.clear()

    client = TestClient(vercel_entry.app)

    status_resp = client.get("/api/status")
    assert status_resp.status_code == 200
    assert "demo_mode" not in status_resp.json()

    home_resp = client.get("/")
    assert home_resp.status_code == 200
    assert "Reload sample run" in home_resp.text

    approval_resp = client.get("/approval")
    assert approval_resp.status_code == 200
    assert "Approve &amp; write to Notion + Gmail draft" in approval_resp.text
    assert 'name="passcode"' in approval_resp.text

    bad_resp = client.post(
        "/approve",
        data={"approver": "Tester", "decision": "reject", "passcode": "wrong"},
    )
    assert bad_resp.status_code == 403

    ok_resp = client.post(
        "/approve",
        data={"approver": "Tester", "decision": "reject", "passcode": "secret-pin"},
    )
    assert ok_resp.status_code == 200
    assert "No actions were taken" in ok_resp.text


def test_mcp_server_params_forwards_sys_path(monkeypatch) -> None:
    import os
    import sys

    from src import mcp_client

    fake_vendor = "/var/task/_vendor_site_packages"
    monkeypatch.setattr(sys, "path", [fake_vendor, *sys.path])
    params = mcp_client._server_params()
    assert fake_vendor in params.env["PYTHONPATH"].split(os.pathsep)

def test_passcode_fails_closed_on_serverless_without_env(monkeypatch) -> None:
    import app as main_app

    monkeypatch.setattr(
        main_app, "load_settings", lambda: SimpleNamespace(approval_passcode="")
    )
    monkeypatch.setattr(main_app, "IS_SERVERLESS", True)
    assert main_app._check_passcode("") is False

    monkeypatch.setattr(main_app, "IS_SERVERLESS", False)
    assert main_app._check_passcode("") is True
