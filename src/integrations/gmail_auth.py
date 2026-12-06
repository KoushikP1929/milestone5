"""One-time Gmail OAuth for the local prototype.

Usage:
    python -m src.integrations.gmail_auth

Requires `secrets/credentials.json` from a Google Cloud OAuth *Desktop app*
client. Writes `secrets/token.json`. The token is git-ignored.
"""

from __future__ import annotations

import sys

from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

from ..config import load_settings
from .gmail import SCOPES


def main() -> int:
    settings = load_settings()
    credentials_file = settings.gmail_credentials_file
    if not credentials_file.is_file():
        print(
            f"Missing {credentials_file}.\n"
            "Create an OAuth client of type 'Desktop app' in Google Cloud, enable the Gmail API, "
            "download the JSON, and save it at that path.",
            file=sys.stderr,
        )
        return 2

    flow = InstalledAppFlow.from_client_secrets_file(str(credentials_file), SCOPES)
    print("Opening the Google consent screen in your browser...", file=sys.stderr)
    creds = flow.run_local_server(port=0, prompt="consent")
    settings.gmail_token_file.parent.mkdir(parents=True, exist_ok=True)
    settings.gmail_token_file.write_text(creds.to_json(), encoding="utf-8")

    service = build("gmail", "v1", credentials=creds, cache_discovery=False)
    profile = service.users().getProfile(userId="me").execute()
    print(f"Connected Gmail: {profile.get('emailAddress')}")
    print(f"Token saved to: {settings.gmail_token_file}")
    print("Scope: gmail.compose only. The workflow creates drafts and never sends.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
