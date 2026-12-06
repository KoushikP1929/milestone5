"""The two approval-gated tool implementations.

These functions are the only place that can touch Notion or Gmail. They are
exported over MCP by `mcp_server.py` and are never called by the generation
pipeline. Each successful call also writes a local evidence copy so the repo
shows exactly what was appended/drafted without exposing credentials.
"""

from __future__ import annotations

import json
import re
from datetime import date as date_cls
from datetime import datetime, timezone
from email.message import EmailMessage
from typing import Any

from .config import Settings, load_settings
from .generators import SUBJECT_PREFIX, word_count
from .integrations import append_entry, create_draft
from .paths import (
    EMAIL_DRAFT_EML,
    EMAIL_DRAFT_MD,
    NOTES_DOC_JSON,
    NOTES_DOC_MD,
    resolve_write,
)
from .sources import ALLOWED_URLS

MAX_PULSE_WORDS = 250
MAX_BULLETS = 6
SUBJECT_RE = re.compile(r"^Weekly Product Pulse \+ Customer Clarification — .+$")


def _fail(message: str) -> dict[str, Any]:
    return {"ok": False, "error": message, "written_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}


def _validate_doc_payload(payload: dict[str, Any]) -> None:
    try:
        date_cls.fromisoformat(str(payload["date"]))
    except Exception as exc:  # noqa: BLE001
        raise ValueError("date must be an ISO date (YYYY-MM-DD)") from exc
    themes = payload.get("top_themes")
    if not isinstance(themes, list) or not 1 <= len(themes) <= 5 or not all(str(t).strip() for t in themes):
        raise ValueError("top_themes must contain 1-5 non-empty themes")
    pulse = str(payload.get("weekly_pulse", "")).strip()
    if not pulse:
        raise ValueError("weekly_pulse is empty")
    if word_count(pulse) > MAX_PULSE_WORDS:
        raise ValueError(f"weekly_pulse is {word_count(pulse)} words; limit is {MAX_PULSE_WORDS}")
    if not str(payload.get("identified_fee_issue", "")).strip():
        raise ValueError("identified_fee_issue is empty")
    bullets = payload.get("explanation_bullets")
    if not isinstance(bullets, list) or not 1 <= len(bullets) <= MAX_BULLETS:
        raise ValueError(f"explanation_bullets must contain 1-{MAX_BULLETS} bullets")
    links = payload.get("source_links")
    if not isinstance(links, list) or len(links) != 2:
        raise ValueError("source_links must contain exactly 2 official links")
    for link in links:
        if link not in ALLOWED_URLS:
            raise ValueError(f"source link is not in the official allow-list: {link}")


def _notes_markdown(payload: dict[str, Any], result: dict[str, Any]) -> str:
    bullets = "\n".join(f"- {bullet}" for bullet in payload["explanation_bullets"])
    links = "\n".join(f"- {link}" for link in payload["source_links"])
    return (
        f"# {payload['date']} — Groww Weekly Pulse\n\n"
        f"**Top themes:** {', '.join(payload['top_themes'])}\n\n"
        f"**Identified fee issue:** {payload['identified_fee_issue']}\n\n"
        f"{payload['weekly_pulse']}\n\n"
        f"## Fee explanation\n\n{bullets}\n\n"
        f"## Official sources\n\n{links}\n\n"
        f"Last checked: {payload['date']}\n\n"
        f"## Delivery evidence\n\n"
        f"- Mode: {result.get('mode')}\n"
        f"- Notion page: {result.get('page_url')}\n"
        f"- Blocks written: {result.get('blocks_written')}\n"
        f"- Written at: {result.get('written_at')}\n"
    )


def append_to_notes_doc(
    date: str,
    top_themes: list[str],
    weekly_pulse: str,
    identified_fee_issue: str,
    explanation_bullets: list[str],
    source_links: list[str],
) -> dict[str, Any]:
    """Append one approved weekly entry to the configured Notion page.

    Call this only after a human has approved the exact payload. Returns the
    Notion page URL and the local evidence-copy paths.
    """
    payload = {
        "date": date,
        "top_themes": top_themes,
        "weekly_pulse": weekly_pulse,
        "identified_fee_issue": identified_fee_issue,
        "explanation_bullets": explanation_bullets,
        "source_links": source_links,
    }
    try:
        _validate_doc_payload(payload)
    except ValueError as exc:
        return _fail(str(exc))

    settings: Settings = load_settings()
    try:
        result = append_entry(settings, payload)
    except Exception as exc:  # noqa: BLE001 - always operator-readable, never a fake success
        return _fail(f"{type(exc).__name__}: {exc}")

    result["written_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    evidence = {"payload": payload, "result": result}
    notes_json = resolve_write(NOTES_DOC_JSON)
    notes_md = resolve_write(NOTES_DOC_MD)
    notes_json.write_text(json.dumps(evidence, indent=2, ensure_ascii=False), encoding="utf-8")
    notes_md.write_text(_notes_markdown(payload, result), encoding="utf-8")
    return {
        "ok": True,
        **result,
        "evidence_json": str(notes_json),
        "evidence_markdown": str(notes_md),
        "approved_payload_sha": _sha(payload),
    }


def _eml(subject: str, body: str, to: str) -> str:
    message = EmailMessage()
    message["Subject"] = subject
    if to:
        message["To"] = to
    message.set_content(body)
    return message.as_string()


def create_email_draft(subject: str, body: str) -> dict[str, Any]:
    """Create a Gmail draft (never send) using the approved pulse and fee snippet.

    The subject must match `Weekly Product Pulse + Customer Clarification — ...`.
    """
    if not SUBJECT_RE.match(subject.strip()):
        return _fail("subject must start with 'Weekly Product Pulse + Customer Clarification — '")
    if SUBJECT_PREFIX not in subject:
        return _fail("subject is missing the required prefix")
    if not body.strip():
        return _fail("body is empty")
    if "Last checked:" not in body:
        return _fail("body must include the fee snippet's `Last checked:` line")

    settings = load_settings()
    try:
        result = create_draft(settings, subject.strip(), body)
    except Exception as exc:  # noqa: BLE001
        return _fail(f"{type(exc).__name__}: {exc}")

    result["written_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    eml_path = resolve_write(EMAIL_DRAFT_EML)
    md_path = resolve_write(EMAIL_DRAFT_MD)
    eml_path.write_text(_eml(subject.strip(), body, settings.gmail_draft_to), encoding="utf-8")
    md_path.write_text(
        f"# Email draft (not sent)\n\n"
        f"**Subject:** {subject.strip()}\n\n"
        f"**To:** {settings.gmail_draft_to or '(no recipient set)'}\n\n"
        f"**Draft ID:** {result.get('draft_id')}\n\n"
        f"**Sent:** false\n\n"
        f"---\n\n{body}\n",
        encoding="utf-8",
    )
    return {
        "ok": True,
        **result,
        "evidence_eml": str(eml_path),
        "evidence_markdown": str(md_path),
    }


def _sha(payload: dict[str, Any]) -> str:
    import hashlib

    blob = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()[:16]
