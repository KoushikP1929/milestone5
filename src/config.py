"""Settings and secret handling.

Secrets live in `.env` and `secrets/`; nothing in this module logs a value.
Missing Notion/Gmail credentials are tolerated at import time so the
intelligence and generation stages can run before integrations are connected.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

from .paths import PROJECT_ROOT

load_dotenv(PROJECT_ROOT / ".env", override=False)


class ConfigError(Exception):
    """A required environment field is missing."""

    def __init__(self, field: str, message: str) -> None:
        self.field = field
        super().__init__(f"{field}: {message}")


@dataclass(frozen=True)
class Settings:
    gemini_api_key: str
    gemini_model: str
    gemini_fallback_model: str
    notion_token: str
    notion_page_id: str
    gmail_credentials_file: Path
    gmail_token_file: Path
    gmail_token_json: str
    gmail_draft_to: str
    approval_passcode: str
    timezone: str

    @property
    def notion_ready(self) -> bool:
        return bool(self.notion_token and self.notion_page_id)

    @property
    def gmail_ready(self) -> bool:
        return bool(self.gmail_token_json or self.gmail_token_file.is_file())

    def require_gemini(self) -> str:
        if not self.gemini_api_key:
            raise ConfigError("GEMINI_API_KEY", "missing; add it to milestone 5/.env")
        return self.gemini_api_key

    def require_notion(self) -> tuple[str, str]:
        if not self.notion_token:
            raise ConfigError("NOTION_TOKEN", "missing; create a Notion integration and paste the token")
        if not self.notion_page_id:
            raise ConfigError("NOTION_PAGE_ID", "missing; paste the target page ID or URL")
        return self.notion_token, self.notion_page_id

    def require_gmail(self) -> Path | None:
        if self.gmail_token_json:
            return None
        if not self.gmail_token_file.is_file():
            raise ConfigError(
                "GMAIL_TOKEN_FILE",
                f"missing {self.gmail_token_file}; run `python -m src.integrations.gmail_auth` or set GMAIL_TOKEN_JSON",
            )
        return self.gmail_token_file


def _path(value: str | None, default: str) -> Path:
    path = Path((value or default).strip())
    return path if path.is_absolute() else PROJECT_ROOT / path


def load_settings() -> Settings:
    return Settings(
        gemini_api_key=(os.getenv("GEMINI_API_KEY") or "").strip(),
        gemini_model=(os.getenv("GEMINI_MODEL") or "gemini-3.5-flash-lite").strip(),
        gemini_fallback_model=(os.getenv("GEMINI_FALLBACK_MODEL") or "gemini-3.1-flash-lite").strip(),
        notion_token=(os.getenv("NOTION_TOKEN") or "").strip(),
        notion_page_id=(os.getenv("NOTION_PAGE_ID") or "").strip(),
        gmail_credentials_file=_path(os.getenv("GMAIL_CREDENTIALS_FILE"), "secrets/credentials.json"),
        gmail_token_file=_path(os.getenv("GMAIL_TOKEN_FILE"), "secrets/token.json"),
        gmail_token_json=(os.getenv("GMAIL_TOKEN_JSON") or "").strip(),
        gmail_draft_to=(os.getenv("GMAIL_DRAFT_TO") or "").strip(),
        approval_passcode=(os.getenv("APPROVAL_PASSCODE") or "").strip(),
        timezone=(os.getenv("APP_TIMEZONE") or "Asia/Kolkata").strip(),
    )


def mask_secret(value: str) -> str:
    """Safe for logs: never returns a usable secret."""
    if not value:
        return "<empty>"
    if len(value) <= 8:
        return "****"
    return f"{value[:3]}…{value[-2:]}"
