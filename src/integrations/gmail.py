"""Real Gmail adapter. Draft creation only: this module has no send method."""

from __future__ import annotations

import base64
from email.message import EmailMessage

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from ..config import ConfigError, Settings

SCOPES = ["https://www.googleapis.com/auth/gmail.compose"]


class IntegrationError(RuntimeError):
    """A real integration failed. Messages are safe to show to the operator."""


def load_credentials(settings: Settings) -> Credentials:
    token_path = settings.require_gmail()
    try:
        creds = Credentials.from_authorized_user_file(str(token_path), SCOPES)
    except Exception as exc:  # noqa: BLE001 - malformed local token is operator-fixable
        raise IntegrationError(f"Could not read {token_path.name}: {type(exc).__name__}") from exc
    if not creds.valid:
        if creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
            except Exception as exc:  # noqa: BLE001
                raise IntegrationError(
                    "Gmail token refresh failed. Re-run `python -m src.integrations.gmail_auth`."
                ) from exc
            token_path.write_text(creds.to_json(), encoding="utf-8")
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
    service = build("gmail", "v1", credentials=creds, cache_discovery=False)
    raw = build_raw_message(subject, body, settings.gmail_draft_to)
    try:
        draft = (
            service.users()
            .drafts()
            .create(userId="me", body={"message": {"raw": raw}})
            .execute()
        )
    except HttpError as exc:
        raise IntegrationError(f"Gmail rejected the draft (HTTP {exc.resp.status}).") from exc
    except Exception as exc:  # noqa: BLE001
        raise IntegrationError(f"Gmail draft failed: {type(exc).__name__}") from exc

    return {
        "mode": "gmail",
        "draft_id": draft.get("id"),
        "message_id": (draft.get("message") or {}).get("id"),
        "draft_url": "https://mail.google.com/mail/u/0/#drafts",
        "to": settings.gmail_draft_to or "(no recipient set)",
        "sent": False,
    }
