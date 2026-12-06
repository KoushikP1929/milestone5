"""Command-line entry points.

    python -m src.cli run        # build intelligence + pulse + explainer
    python -m src.cli approve    # show the gate, then call the two MCP tools
    python -m src.cli serve      # FastAPI approval UI
    python -m src.cli status     # readiness, no secrets printed
    python -m src.cli tools      # MCP tool list + schemas
"""

from __future__ import annotations

import argparse
import json
import sys

from . import mcp_client
from .approval import run_actions
from .config import load_settings
from .paths import AUDIT_LOG, OUTPUT_DIR
from .pipeline import DOC_PAYLOAD, build, load_payload


def cmd_run(args: argparse.Namespace) -> int:
    result = build(use_llm=not args.no_llm)
    payload = result["payload"]
    print(json.dumps(
        {
            "date": payload["date"],
            "top_themes": payload["top_themes"],
            "pulse_words": result["pulse"]["word_count"],
            "pulse_llm": result["pulse"]["llm_used"],
            "explainer_bullets": len(payload["explanation_bullets"]),
            "explainer_source": result["explainer"]["source"],
            "source_links": payload["source_links"],
            "email_subject": result["email"]["subject"],
            "outputs": result["paths"],
        },
        indent=2,
        ensure_ascii=False,
    ))
    return 0


def cmd_approve(args: argparse.Namespace) -> int:
    payload = load_payload()
    print("\n=== Approval gate ===")
    print(f"date: {payload['date']}")
    print("top themes:")
    for theme in payload["top_themes"]:
        print(f"  - {theme}")
    print(f"fee issue: {payload['identified_fee_issue'][:160]}")
    print(f"bullets: {len(payload['explanation_bullets'])} · links: {payload['source_links']}")
    print(f"pulse words: {len(payload['weekly_pulse'].split())}")
    print("\nApproving calls append_to_notes_doc and create_email_draft over MCP stdio.")
    print("The email is created as a draft and is never sent.\n")

    if args.yes:
        approved = True
    else:
        answer = input("Type 'approve' to proceed, anything else rejects: ").strip().lower()
        approved = answer in {"approve", "y", "yes"}
    approver = args.approver or input("Approver name: ").strip() or "cli-operator"

    result = run_actions(payload, approver=approver, approved=approved)
    print(json.dumps(result, indent=2, ensure_ascii=False, default=str))
    print(f"\nAudit log: {AUDIT_LOG}")
    if approved:
        failures = [item for item in result["results"] if not item.get("ok")]
        return 1 if failures else 0
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    uvicorn.run("app:app", host=args.host, port=args.port, reload=args.reload)
    return 0


def cmd_status(_: argparse.Namespace) -> int:
    settings = load_settings()
    outputs = {
        path.name: path.is_file()
        for path in (
            OUTPUT_DIR / "weekly_pulse.md",
            OUTPUT_DIR / "fee_explainer.md",
            DOC_PAYLOAD,
            OUTPUT_DIR / "notes_doc.json",
            OUTPUT_DIR / "email_draft.eml",
        )
    }
    print(json.dumps(
        {
            "gemini_key": bool(settings.gemini_api_key),
            "gemini_model": settings.gemini_model,
            "gemini_fallback": settings.gemini_fallback_model,
            "notion_token": bool(settings.notion_token),
            "notion_page_id": bool(settings.notion_page_id),
            "gmail_credentials_file": settings.gmail_credentials_file.is_file(),
            "gmail_token_file": settings.gmail_token_file.is_file(),
            "gmail_draft_to_set": bool(settings.gmail_draft_to),
            "timezone": settings.timezone,
            "outputs": outputs,
            "audit_log": AUDIT_LOG.is_file(),
        },
        indent=2,
    ))
    return 0


def cmd_tools(_: argparse.Namespace) -> int:
    print(json.dumps(mcp_client.list_tools(), indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Groww Review Pulse — approval-gated MCP workflow")
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="build intelligence, pulse and fee explainer")
    run.add_argument("--no-llm", action="store_true", help="use deterministic fallbacks only")
    run.set_defaults(func=cmd_run)

    approve = sub.add_parser("approve", help="approval gate, then write via MCP")
    approve.add_argument("--approver", default="")
    approve.add_argument("--yes", action="store_true", help="skip the interactive prompt")
    approve.set_defaults(func=cmd_approve)

    serve = sub.add_parser("serve", help="run the FastAPI approval UI")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument("--reload", action="store_true")
    serve.set_defaults(func=cmd_serve)

    status = sub.add_parser("status", help="show integration readiness")
    status.set_defaults(func=cmd_status)

    tools = sub.add_parser("tools", help="list MCP tools and input schemas")
    tools.set_defaults(func=cmd_tools)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except KeyboardInterrupt:
        print("Cancelled.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
