"""FastAPI review + approval console.

The page is read-only until the operator submits the approval form. The
`/approve` route is the only route that imports the MCP client (through
`approval.run_actions`), and a rejection performs zero tool calls.
"""

from __future__ import annotations

import hmac
import json
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Form, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from src.approval import audit, run_actions
from src.config import load_settings
from src.paths import AUDIT_LOG, IS_SERVERLESS, OUTPUT_DIR, PROJECT_ROOT, resolve_read
from src.pipeline import DOC_PAYLOAD, build

TEMPLATES_DIR = PROJECT_ROOT / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

app = FastAPI(title="Groww Review Pulse", version="1.0.0")
_CACHE: dict[str, Any] = {}


def _read(path: Path, default: str = "") -> str:
    resolved = resolve_read(path)
    return resolved.read_text(encoding="utf-8") if resolved.is_file() else default


def _check_passcode(passcode: str) -> bool:
    expected = load_settings().approval_passcode
    if not expected:
        # Fail closed on serverless hosts: a missing env var must not open writes.
        return not IS_SERVERLESS
    return hmac.compare_digest(passcode.strip(), expected)


def readiness() -> dict[str, Any]:
    settings = load_settings()
    return {
        "gemini": bool(settings.gemini_api_key),
        "notion": settings.notion_ready,
        "gmail": settings.gmail_ready,
        "notion_token": bool(settings.notion_token),
        "notion_page": bool(settings.notion_page_id),
        "gmail_token_file": settings.gmail_ready,
    }


def view(force: bool = False) -> dict[str, Any]:
    if not force and _CACHE.get("view"):
        return _CACHE["view"]

    if force or not resolve_read(DOC_PAYLOAD).is_file() or not resolve_read(OUTPUT_DIR / "weekly_pulse.md").is_file():
        result = build()
        payload = result["payload"]
        intel = result["intelligence"]
        pulse = result["pulse"]["markdown"]
        explainer = result["explainer"]["markdown"]
        subject = result["email"]["subject"]
        body = result["email"]["body"]
    else:
        payload = json.loads(_read(DOC_PAYLOAD, "{}"))
        intel = json.loads(_read(PROJECT_ROOT / "data" / "intelligence.json", "{}"))
        pulse = _read(OUTPUT_DIR / "weekly_pulse.md")
        explainer = _read(OUTPUT_DIR / "fee_explainer.md")
        subject = _read(OUTPUT_DIR / "email_subject.txt").strip()
        body = _read(OUTPUT_DIR / "email_body.md")

    stats_path = PROJECT_ROOT / "data" / "ingest_stats.json"
    stats = json.loads(_read(stats_path, "{}")) or {}
    data = {
        "payload": payload,
        "intel": intel,
        "pulse": pulse,
        "explainer": explainer,
        "subject": subject,
        "body": body,
        "stats": stats,
        "readiness": readiness(),
        "audit": audit_tail(12),
        "demo_mode": False,
        "passcode_required": bool(load_settings().approval_passcode) or IS_SERVERLESS,
    }
    _CACHE["view"] = data
    return data


def audit_tail(limit: int = 12) -> list[dict[str, Any]]:
    audit_path = resolve_read(AUDIT_LOG)
    if not audit_path.is_file():
        return []
    lines = audit_path.read_text(encoding="utf-8").splitlines()[-limit:]
    out: list[dict[str, Any]] = []
    for line in lines:
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return list(reversed(out))


@app.get("/", response_class=HTMLResponse)
async def index(request: Request) -> HTMLResponse:
    try:
        data = await run_in_threadpool(view)
    except Exception as exc:  # noqa: BLE001 - show a fixable error page, never a stack trace
        return templates.TemplateResponse(
            request, "error.html", {"message": f"{type(exc).__name__}: {exc}"}, status_code=500
        )
    return templates.TemplateResponse(request, "index.html", data)


@app.post("/run", response_model=None)
async def run(request: Request, force: bool = True, passcode: str = Form("")) -> HTMLResponse | RedirectResponse:
    if not _check_passcode(passcode):
        return templates.TemplateResponse(
            request,
            "error.html",
            {"message": "Invalid or missing approval passcode."},
            status_code=403,
        )
    _CACHE.clear()
    await run_in_threadpool(view, force)
    return RedirectResponse(url="/", status_code=303)


@app.post("/approve", response_class=HTMLResponse)
async def approve(
    request: Request,
    approver: str = Form(...),
    decision: str = Form(...),
    passcode: str = Form(""),
) -> HTMLResponse:
    if not _check_passcode(passcode):
        return templates.TemplateResponse(
            request,
            "error.html",
            {"message": "Invalid or missing approval passcode. No MCP tools were called."},
            status_code=403,
        )
    data = await run_in_threadpool(view)
    payload = data["payload"]
    approved = decision.strip().lower() == "approve"
    audit("approval_form_submitted", approver=approver, decision=decision)
    result = await run_in_threadpool(
        run_actions, payload, approver=approver, approved=approved
    )
    _CACHE.clear()
    return templates.TemplateResponse(
        request,
        "result.html",
        {
            "result": result,
            "payload": payload,
            "audit": audit_tail(20),
            "readiness": readiness(),
        },
    )


@app.get("/api/payload")
async def api_payload() -> JSONResponse:
    data = await run_in_threadpool(view)
    return JSONResponse(
        {
            "payload": data["payload"],
            "ai": {
                "review_count": data["intel"].get("review_count"),
                "top_theme_ids": data["intel"].get("top_theme_ids"),
                "quotes": data["intel"].get("quotes"),
                "fee_issue": data["intel"].get("fee_issue"),
                "llm_used": data["intel"].get("llm_used"),
            },
        }
    )


@app.get("/api/status")
async def api_status() -> JSONResponse:
    return JSONResponse({"readiness": readiness(), "mcp_tools": ["append_to_notes_doc", "create_email_draft"]})


@app.get("/api/mcp-tools")
async def api_mcp_tools() -> JSONResponse:
    """Non-writing health check: starts the MCP server and lists its tools."""
    from src.mcp_client import list_tools_async

    try:
        tools = await list_tools_async(timeout=45)
    except Exception as exc:  # noqa: BLE001 - report the transport failure, do not crash
        return JSONResponse(
            {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:300]},
            status_code=503,
        )
    return JSONResponse({"ok": True, "tools": tools})


@app.get("/health")
async def health() -> JSONResponse:
    return JSONResponse({"ok": True})
