"""Human approval gate + append-only audit log.

The gate is the only path to the MCP client. A rejection performs zero tool
calls. An approval performs exactly the two planned calls and records each
outcome in `data/audit_log.jsonl`.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from . import mcp_client
from .paths import AUDIT_LOG, OUTPUT_DIR, resolve_read, resolve_write

Caller = Callable[[str, dict[str, Any]], Any]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _sha(payload: dict[str, Any]) -> str:
    blob = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()[:16]


def audit(event: str, **fields: Any) -> None:
    target = resolve_write(AUDIT_LOG, seed_from_bundle=True)
    record = {"ts": _now(), "event": event, **fields}
    with target.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def load_email_defaults(payload: dict[str, Any]) -> tuple[str, str]:
    subject_path = resolve_read(OUTPUT_DIR / "email_subject.txt")
    body_path = resolve_read(OUTPUT_DIR / "email_body.md")
    subject = subject_path.read_text(encoding="utf-8").strip() if subject_path.is_file() else ""
    body = body_path.read_text(encoding="utf-8") if body_path.is_file() else ""
    if not subject:
        subject = f"Weekly Product Pulse + Customer Clarification — {payload['date']}"
    if not body:
        bullets = "\n".join(f"- {item}" for item in payload["explanation_bullets"])
        links = "\n".join(payload["source_links"])
        body = (
            f"{payload['weekly_pulse']}\n\n---\n\n{bullets}\n\n{links}\n\n"
            f"Last checked: {payload['date']}\n"
        )
    return subject, body


def plan_calls(payload: dict[str, Any], subject: str, body: str) -> list[tuple[str, dict[str, Any]]]:
    return [
        (
            "append_to_notes_doc",
            {
                "date": payload["date"],
                "top_themes": payload["top_themes"],
                "weekly_pulse": payload["weekly_pulse"],
                "identified_fee_issue": payload["identified_fee_issue"],
                "explanation_bullets": payload["explanation_bullets"],
                "source_links": payload["source_links"],
            },
        ),
        ("create_email_draft", {"subject": subject, "body": body}),
    ]


def _summarise_args(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    if name == "append_to_notes_doc":
        return {
            "date": arguments.get("date"),
            "top_themes": arguments.get("top_themes"),
            "pulse_words": len(str(arguments.get("weekly_pulse", "")).split()),
            "bullets": len(arguments.get("explanation_bullets") or []),
            "source_links": arguments.get("source_links"),
        }
    return {"subject": arguments.get("subject"), "body_chars": len(str(arguments.get("body", "")))}


def run_actions(
    payload: dict[str, Any],
    *,
    approver: str,
    approved: bool,
    subject: str | None = None,
    body: str | None = None,
    caller: Caller | None = None,
) -> dict[str, Any]:
    """Execute the two MCP calls only when `approved` is true."""
    caller = caller or mcp_client.call_tool
    payload_sha = _sha(payload)
    decision = {
        "approved": bool(approved),
        "approver": approver.strip() or "unknown",
        "payload_sha": payload_sha,
        "decided_at": _now(),
    }
    audit("approval_decision", **decision)

    if not approved:
        audit("actions_blocked", reason="approval rejected", payload_sha=payload_sha)
        return {"approved": False, "approver": decision["approver"], "payload_sha": payload_sha, "results": []}

    default_subject, default_body = load_email_defaults(payload)
    calls = plan_calls(payload, subject or default_subject, body or default_body)
    results: list[dict[str, Any]] = []
    for name, arguments in calls:
        audit("tool_call_started", tool=name, args=_summarise_args(name, arguments), payload_sha=payload_sha)
        try:
            raw = caller(name, arguments)
        except Exception as exc:  # noqa: BLE001 - a caller crash must be recorded, not hidden
            record = {"tool": name, "ok": False, "data": {}, "error": f"{type(exc).__name__}: {exc}"[:400]}
        else:
            record = raw.as_dict() if hasattr(raw, "as_dict") else dict(raw)
            record.setdefault("tool", name)
        results.append(record)
        audit(
            "tool_call_finished",
            tool=name,
            ok=record.get("ok"),
            error=record.get("error"),
            payload_sha=payload_sha,
        )

    return {
        "approved": True,
        "approver": decision["approver"],
        "payload_sha": payload_sha,
        "results": results,
    }
