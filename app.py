"""FastAPI multi-tab Product Intelligence & approval-gated MCP console.

Routes are read-only until an explicit POST action:
- `/upload` validates a Groww reviews CSV, scrubs PII, and runs clustering + generation.
- `/pulse` and `/fee-explainer` edit drafts within strict word/bullet/grounding guards.
- `/approve` is the ONLY route that invokes the MCP client (through `approval.run_actions`);
  a rejection performs zero tool calls.
"""

from __future__ import annotations

import hmac
import json
import uuid
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, Query, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from src.approval import audit, load_email_defaults, run_actions
from src.config import load_settings
from src.generators import EXPLAINER_BULLET_LIMIT, PULSE_LIMIT, validate_explainer
from src.paths import AUDIT_LOG, IS_SERVERLESS, OUTPUT_DIR, PROJECT_ROOT, resolve_read
from src.pipeline import DOC_PAYLOAD, build
from src.sources import EXPLAINER_URLS, FACT_TEXT, SOURCE_BY_URL
from src.state import (
    CSVValidationError,
    get_evidence,
    ingest_uploaded_csv,
    load_run_state,
    reset_explainer_edit,
    reset_pulse_edit,
    restore_sample,
    save_explainer_edit,
    save_pulse_edit,
    save_run_state,
    validate_pulse_text,
)

TEMPLATES_DIR = PROJECT_ROOT / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

app = FastAPI(title="Groww Product Intelligence", version="2.0.0")
_CACHE: dict[str, Any] = {}

SAFE_REDIRECTS = frozenset({"/", "/upload", "/intelligence", "/pulse", "/fee-explainer", "/approval"})


def _safe_next(target: str | None, default: str = "/") -> str:
    return target if target in SAFE_REDIRECTS else default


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
        if force:
            save_run_state(
                {
                    "run_id": f"run-{uuid.uuid4().hex[:8]}",
                    "source": load_run_state().get("source", "bundled_sample"),
                    "status": "PENDING_APPROVAL",
                    "generated_pulse": pulse,
                    "generated_bullets": list(payload.get("explanation_bullets") or []),
                    "edited_pulse": None,
                    "edited_bullets": None,
                    "last_decision": None,
                }
            )
    else:
        payload = json.loads(_read(DOC_PAYLOAD, "{}"))
        intel = json.loads(_read(PROJECT_ROOT / "data" / "intelligence.json", "{}"))
        pulse = _read(OUTPUT_DIR / "weekly_pulse.md")
        explainer = _read(OUTPUT_DIR / "fee_explainer.md")
        subject = _read(OUTPUT_DIR / "email_subject.txt").strip()
        body = _read(OUTPUT_DIR / "email_body.md")

    stats_path = PROJECT_ROOT / "data" / "ingest_stats.json"
    stats = json.loads(_read(stats_path, "{}")) or {}
    run_state = load_run_state()
    official_sources = [
        {"url": url, "title": SOURCE_BY_URL.get(url, {}).get("title", url)}
        for url in (payload.get("source_links") or EXPLAINER_URLS)
    ]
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
        "run_state": run_state,
        "official_sources": official_sources,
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


def _render_error(request: Request, message: str, status_code: int = 500) -> HTMLResponse:
    return templates.TemplateResponse(
        request,
        "error.html",
        {"message": message, "active_tab": "", "readiness": readiness(), "run_state": load_run_state()},
        status_code=status_code,
    )


@app.get("/", response_class=HTMLResponse)
async def overview_page(request: Request) -> HTMLResponse:
    try:
        data = await run_in_threadpool(view)
    except Exception as exc:  # noqa: BLE001 - show a fixable error page, never a stack trace
        return _render_error(request, f"{type(exc).__name__}: {exc}", 500)
    return templates.TemplateResponse(request, "overview.html", {**data, "active_tab": "overview"})


@app.get("/upload", response_class=HTMLResponse)
async def upload_page(request: Request) -> HTMLResponse:
    try:
        data = await run_in_threadpool(view)
    except Exception as exc:  # noqa: BLE001
        return _render_error(request, f"{type(exc).__name__}: {exc}", 500)
    return templates.TemplateResponse(
        request,
        "upload.html",
        {**data, "active_tab": "upload", "upload_error": None, "upload_success": None},
    )


@app.post("/upload", response_model=None)
async def upload_submit(
    request: Request,
    file: UploadFile = File(...),
) -> HTMLResponse | RedirectResponse:
    raw_bytes = await file.read()
    filename = file.filename or "upload.csv"
    try:
        await run_in_threadpool(ingest_uploaded_csv, raw_bytes, filename, load_settings())
    except (CSVValidationError, RuntimeError) as exc:
        data = await run_in_threadpool(view)
        return templates.TemplateResponse(
            request,
            "upload.html",
            {**data, "active_tab": "upload", "upload_error": str(exc), "upload_success": None},
            status_code=400,
        )
    except Exception as exc:  # noqa: BLE001
        data = await run_in_threadpool(view)
        return templates.TemplateResponse(
            request,
            "upload.html",
            {**data, "active_tab": "upload", "upload_error": f"{type(exc).__name__}: {exc}", "upload_success": None},
            status_code=500,
        )
    _CACHE.clear()
    return RedirectResponse(url="/intelligence", status_code=303)


@app.post("/reload-sample", response_model=None)
async def reload_sample(next: str = Form("/")) -> RedirectResponse:
    await run_in_threadpool(restore_sample, load_settings())
    _CACHE.clear()
    return RedirectResponse(url=_safe_next(next), status_code=303)


@app.get("/intelligence", response_class=HTMLResponse)
async def intelligence_page(request: Request, theme: str = Query("")) -> HTMLResponse:
    try:
        data = await run_in_threadpool(view)
        intel = data["intel"]
        default_theme = theme or (intel.get("top_theme_ids") or ["fees"])[0]
        evidence = await run_in_threadpool(get_evidence, default_theme, limit=40, offset=0, query="")
    except Exception as exc:  # noqa: BLE001
        return _render_error(request, f"{type(exc).__name__}: {exc}", 500)
    return templates.TemplateResponse(
        request,
        "intelligence.html",
        {**data, "active_tab": "intelligence", "selected_theme": default_theme, "evidence": evidence},
    )


@app.get("/api/evidence")
async def api_evidence(
    theme: str = Query("fees"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    q: str = Query(""),
) -> JSONResponse:
    result = await run_in_threadpool(get_evidence, theme, limit=limit, offset=offset, query=q)
    return JSONResponse(result)


@app.get("/pulse", response_class=HTMLResponse)
async def pulse_page(request: Request) -> HTMLResponse:
    try:
        data = await run_in_threadpool(view)
    except Exception as exc:  # noqa: BLE001
        return _render_error(request, f"{type(exc).__name__}: {exc}", 500)
    ok, reason, words = validate_pulse_text(data["pulse"])
    return templates.TemplateResponse(
        request,
        "pulse.html",
        {
            **data,
            "active_tab": "pulse",
            "pulse_ok": ok,
            "pulse_reason": reason,
            "pulse_words": words,
            "pulse_limit": PULSE_LIMIT,
        },
    )


@app.post("/api/pulse")
async def api_save_pulse(request: Request) -> JSONResponse:
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"ok": False, "error": "Invalid JSON body."}, status_code=400)
    text = str((body or {}).get("weekly_pulse", ""))
    data = await run_in_threadpool(view)
    ok, reason, words, _ = await run_in_threadpool(save_pulse_edit, text, data["payload"], data["intel"])
    if not ok:
        return JSONResponse({"ok": False, "error": reason, "words": words}, status_code=400)
    _CACHE.clear()
    return JSONResponse({"ok": True, "status": reason, "words": words})


@app.post("/pulse/reset", response_model=None)
async def pulse_reset() -> RedirectResponse:
    data = await run_in_threadpool(view)
    await run_in_threadpool(reset_pulse_edit, data["payload"], data["intel"])
    _CACHE.clear()
    return RedirectResponse(url="/pulse", status_code=303)


@app.get("/fee-explainer", response_class=HTMLResponse)
async def fee_explainer_page(request: Request) -> HTMLResponse:
    try:
        data = await run_in_threadpool(view)
    except Exception as exc:  # noqa: BLE001
        return _render_error(request, f"{type(exc).__name__}: {exc}", 500)
    bullets = list(data["payload"].get("explanation_bullets") or [])
    ok, reason = validate_explainer(bullets)
    return templates.TemplateResponse(
        request,
        "fee_explainer.html",
        {
            **data,
            "active_tab": "fee-explainer",
            "bullets": bullets,
            "bullet_limit": EXPLAINER_BULLET_LIMIT,
            "explainer_ok": ok,
            "explainer_reason": reason,
            "fact_text": FACT_TEXT,
        },
    )


@app.post("/api/fee-explainer")
async def api_save_fee_explainer(request: Request) -> JSONResponse:
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"ok": False, "error": "Invalid JSON body."}, status_code=400)
    raw_bullets = (body or {}).get("bullets")
    if not isinstance(raw_bullets, list):
        return JSONResponse({"ok": False, "error": "bullets must be a list."}, status_code=400)
    data = await run_in_threadpool(view)
    ok, reason, _ = await run_in_threadpool(save_explainer_edit, raw_bullets, data["payload"], data["intel"])
    if not ok:
        return JSONResponse({"ok": False, "error": reason}, status_code=400)
    _CACHE.clear()
    return JSONResponse({"ok": True, "status": reason, "count": len([b for b in raw_bullets if str(b).strip()])})


@app.post("/fee-explainer/reset", response_model=None)
async def fee_explainer_reset() -> RedirectResponse:
    data = await run_in_threadpool(view)
    await run_in_threadpool(reset_explainer_edit, data["payload"], data["intel"])
    _CACHE.clear()
    return RedirectResponse(url="/fee-explainer", status_code=303)


@app.get("/approval", response_class=HTMLResponse)
async def approval_page(request: Request) -> HTMLResponse:
    try:
        data = await run_in_threadpool(view)
    except Exception as exc:  # noqa: BLE001
        return _render_error(request, f"{type(exc).__name__}: {exc}", 500)
    return templates.TemplateResponse(request, "approval.html", {**data, "active_tab": "approval"})


@app.post("/run", response_model=None)
async def run(
    request: Request,
    force: bool = True,
    passcode: str = Form(""),
    next: str = Form("/"),
) -> HTMLResponse | RedirectResponse:
    if not _check_passcode(passcode):
        return _render_error(request, "Invalid or missing approval passcode.", 403)
    _CACHE.clear()
    await run_in_threadpool(view, force)
    return RedirectResponse(url=_safe_next(next), status_code=303)


@app.post("/approve", response_class=HTMLResponse)
async def approve(
    request: Request,
    approver: str = Form(...),
    decision: str = Form(...),
    passcode: str = Form(""),
    weekly_pulse_override: str = Form(""),
    explanation_bullets_override: str = Form(""),
) -> HTMLResponse:
    if not _check_passcode(passcode):
        return _render_error(request, "Invalid or missing approval passcode. No MCP tools were called.", 403)
    data = await run_in_threadpool(view)
    payload = dict(data["payload"])
    intel = data["intel"]

    # Apply browser-edited Pulse or Fee Explainer overrides before executing MCP tools.
    if weekly_pulse_override.strip() and weekly_pulse_override.strip() != payload.get("weekly_pulse", "").strip():
        ok, reason, _, written = await run_in_threadpool(save_pulse_edit, weekly_pulse_override, payload, intel)
        if not ok:
            return _render_error(request, f"Edited Product Pulse failed validation: {reason}. No MCP tools were called.", 400)
        payload = written["payload"]

    if explanation_bullets_override.strip():
        try:
            parsed_bullets = json.loads(explanation_bullets_override)
        except json.JSONDecodeError:
            return _render_error(request, "Invalid explanation_bullets_override JSON. No MCP tools were called.", 400)
        if not isinstance(parsed_bullets, list):
            return _render_error(request, "explanation_bullets_override must be a list. No MCP tools were called.", 400)
        cleaned_bullets = [str(b).strip() for b in parsed_bullets if str(b).strip()]
        if cleaned_bullets != list(payload.get("explanation_bullets") or []):
            ok, reason, written = await run_in_threadpool(save_explainer_edit, cleaned_bullets, payload, intel)
            if not ok:
                return _render_error(request, f"Edited Fee Explainer failed validation: {reason}. No MCP tools were called.", 400)
            payload = written["payload"]

    approved = decision.strip().lower() == "approve"
    audit("approval_form_submitted", approver=approver, decision=decision)
    subject, body = load_email_defaults(payload)
    result = await run_in_threadpool(
        run_actions, payload, approver=approver, approved=approved, subject=subject, body=body
    )

    state = load_run_state()
    if approved:
        all_ok = all(item.get("ok") for item in result.get("results", []))
        state["status"] = "APPROVED" if all_ok else "APPROVAL_FAILED"
    else:
        state["status"] = "REJECTED"
    state["last_decision"] = {"approved": approved, "approver": approver, "payload_sha": result["payload_sha"]}
    save_run_state(state)

    _CACHE.clear()
    return templates.TemplateResponse(
        request,
        "result.html",
        {
            "result": result,
            "payload": payload,
            "audit": audit_tail(20),
            "readiness": readiness(),
            "run_state": state,
            "active_tab": "approval",
        },
    )


@app.get("/api/payload")
async def api_payload() -> JSONResponse:
    data = await run_in_threadpool(view)
    return JSONResponse(
        {
            "payload": data["payload"],
            "run_state": data["run_state"],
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
    return JSONResponse(
        {
            "readiness": readiness(),
            "mcp_tools": ["append_to_notes_doc", "create_email_draft"],
            "run_state": load_run_state(),
        }
    )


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
