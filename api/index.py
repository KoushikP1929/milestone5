"""Read-only hosted demo of the Milestone 5 review console.

This entrypoint is what Vercel serves. It only reads the artifacts that were
generated locally, so the hosted copy can never write to Notion, create Gmail
drafts, or spend Gemini quota. The real approval-gated workflow runs from the
repository with `python -m src.cli serve`.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"
OUTPUT_DIR = ROOT / "outputs"

templates = Jinja2Templates(directory=str(ROOT / "templates"))

app = FastAPI(title="Groww Review Pulse (hosted demo)", version="1.0.0")

DEMO_NOTE = (
    "Hosted read-only demo. The review screen, intelligence and outputs are a "
    "snapshot generated locally. Approving here is disabled: the real Notion "
    "append and Gmail draft run from the repository through the MCP approval gate."
)


def _read(path: Path, default: str = "") -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return default


def _json(path: Path, default: Any) -> Any:
    try:
        return json.loads(_read(path) or "null") or default
    except json.JSONDecodeError:
        return default


def audit_tail(limit: int = 12) -> list[dict[str, Any]]:
    lines = _read(DATA_DIR / "audit_log.jsonl").splitlines()[-limit:]
    out: list[dict[str, Any]] = []
    for line in lines:
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return list(reversed(out))


def snapshot() -> dict[str, Any]:
    return {
        "payload": _json(OUTPUT_DIR / "doc_payload.json", {}),
        "intel": _json(DATA_DIR / "intelligence.json", {}),
        "stats": _json(DATA_DIR / "ingest_stats.json", {}),
        "pulse": _read(OUTPUT_DIR / "weekly_pulse.md"),
        "explainer": _read(OUTPUT_DIR / "fee_explainer.md"),
        "subject": _read(OUTPUT_DIR / "email_subject.txt").strip(),
        "body": _read(OUTPUT_DIR / "email_body.md"),
        # Secrets are intentionally absent on the hosted copy.
        "readiness": {"gemini": False, "notion": False, "gmail": False},
        "audit": audit_tail(12),
        "demo_mode": True,
        "demo_note": DEMO_NOTE,
    }


@app.get("/", response_class=HTMLResponse)
async def index(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request, "index.html", snapshot())


@app.post("/approve", response_class=HTMLResponse)
async def approve(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        request,
        "error.html",
        {
            "message": (
                "Approval is disabled in the hosted demo. Clone the repository and run "
                "`python -m src.cli serve` to exercise the real approval gate against "
                "Notion and Gmail."
            )
        },
        status_code=403,
    )


@app.post("/run")
async def run() -> RedirectResponse:
    return RedirectResponse(url="/", status_code=303)


@app.get("/api/payload")
async def api_payload() -> JSONResponse:
    data = snapshot()
    intel = data["intel"]
    return JSONResponse(
        {
            "payload": data["payload"],
            "ai": {
                "review_count": intel.get("review_count"),
                "top_theme_ids": intel.get("top_theme_ids"),
                "quotes": intel.get("quotes"),
                "fee_issue": intel.get("fee_issue"),
                "llm_used": intel.get("llm_used"),
            },
            "demo_mode": True,
        }
    )


@app.get("/api/status")
async def api_status() -> JSONResponse:
    return JSONResponse(
        {
            "demo_mode": True,
            "readiness": {"gemini": False, "notion": False, "gmail": False},
            "mcp_tools": ["append_to_notes_doc", "create_email_draft"],
        }
    )


@app.get("/health")
async def health() -> JSONResponse:
    return JSONResponse({"ok": True, "mode": "hosted-demo"})
