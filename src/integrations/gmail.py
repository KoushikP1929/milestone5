"""Real Gmail adapter. Draft creation only: this module has no send method."""

from __future__ import annotations

import base64
import json
from email.message import EmailMessage

import requests
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials

from ..config import Settings
from ..paths import resolve_read, resolve_write

SCOPES = ["https://www.googleapis.com/auth/gmail.compose"]
GMAIL_DRAFTS_URL = "https://gmail.googleapis.com/gmail/v1/users/me/drafts"
TIMEOUT = 30


class IntegrationError(RuntimeError):
    """A real integration failed. Messages are safe to show to the operator."""


def load_credentials(settings: Settings) -> Credentials:
    token_path = settings.require_gmail()
    try:
        if settings.gmail_token_json:
            cached = resolve_read(settings.gmail_token_file)
            if cached != settings.gmail_token_file and cached.is_file():
                creds = Credentials.from_authorized_user_file(str(cached), SCOPES)
            else:
                creds = Credentials.from_authorized_user_info(json.loads(settings.gmail_token_json), SCOPES)
        else:
            assert token_path is not None
            creds = Credentials.from_authorized_user_file(str(token_path), SCOPES)
    except Exception as exc:  # noqa: BLE001 - malformed local token is operator-fixable
        raise IntegrationError(f"Could not read Gmail token: {type(exc).__name__}") from exc

    if not creds.valid:
        if creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
            except Exception as exc:  # noqa: BLE001
                raise IntegrationError(
                    "Gmail token refresh failed. Re-run `python -m src.integrations.gmail_auth`."
                ) from exc
            try:
                target = resolve_write(settings.gmail_token_file)
                target.write_text(creds.to_json(), encoding="utf-8")
            except OSError:
                pass
        else:
            raise IntegrationError(
                "Gmail token is not valid. Re-run `python -m src.integrations.gmail_auth`."
            )
    return creds


def build_raw_message(subject: str, body: str, to: str = "") -> str:
    message = EmailMessage()
    message["Subject"] = subject
    if to:
        message["To"] = to
    message.set_content(body)
    return base64.urlsafe_b64encode(message.as_bytes()).decode()


def create_draft(settings: Settings, subject: str, body: str) -> dict[str, object]:
    creds = load_credentials(settings)
    raw = build_raw_message(subject, body, settings.gmail_draft_to)
    try:
        response = requests.post(
            GMAIL_DRAFTS_URL,
            headers={"Authorization": f"Bearer {creds.token}", "Content-Type": "application/json"},
            json={"message": {"raw": raw}},
            timeout=TIMEOUT,
        )
    except requests.RequestException as exc:
        raise IntegrationError(f"Gmail draft failed: {type(exc).__name__}") from exc

    if response.status_code >= 400:
        raise IntegrationError(f"Gmail rejected the draft (HTTP {response.status_code}).")

    try:
        draft = response.json()
    except ValueError as exc:
        raise IntegrationError("Gmail returned a non-JSON response.") from exc

    return {
        "mode": "gmail",
        "draft_id": draft.get("id"),
        "message_id": (draft.get("message") or {}).get("id"),
        "draft_url": "https://mail.google.com/mail/u/0/#drafts",
        "to": settings.gmail_draft_to or "(no recipient set)",
        "sent": False,
    }
