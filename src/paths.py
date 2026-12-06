"""Filesystem layout for Milestone 5."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
IS_SERVERLESS = bool(os.getenv("VERCEL") or os.getenv("VERCEL_ENV"))
WRITABLE_ROOT = Path(
    os.getenv("MILESTONE5_STATE_DIR")
    or ("/tmp/milestone5" if IS_SERVERLESS else str(PROJECT_ROOT))
)

DATA_DIR = PROJECT_ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
OUTPUT_DIR = PROJECT_ROOT / "outputs"
SECRETS_DIR = PROJECT_ROOT / "secrets"

REVIEWS_CSV = DATA_DIR / "reviews.csv"
REVIEWS_FULL_CSV = DATA_DIR / "reviews_full.csv"
INGEST_STATS = DATA_DIR / "ingest_stats.json"
INTELLIGENCE_JSON = DATA_DIR / "intelligence.json"
STATE_JSON = DATA_DIR / "state.json"
AUDIT_LOG = DATA_DIR / "audit_log.jsonl"

WEEKLY_PULSE = OUTPUT_DIR / "weekly_pulse.md"
FEE_EXPLAINER = OUTPUT_DIR / "fee_explainer.md"
NOTES_DOC_MD = OUTPUT_DIR / "notes_doc.md"
NOTES_DOC_JSON = OUTPUT_DIR / "notes_doc.json"
EMAIL_DRAFT_MD = OUTPUT_DIR / "email_draft.md"
EMAIL_DRAFT_EML = OUTPUT_DIR / "email_draft.eml"

SOURCES_CSV = PROJECT_ROOT / "sources.csv"
SOURCES_CACHE = DATA_DIR / "sources"


def _mapped_path(path: Path) -> Path:
    """Map bundled PROJECT_ROOT paths into WRITABLE_ROOT when running read-only (e.g. Vercel)."""
    if WRITABLE_ROOT == PROJECT_ROOT:
        return path
    try:
        rel = path.resolve().relative_to(PROJECT_ROOT.resolve())
    except ValueError:
        return path
    return WRITABLE_ROOT / rel


def resolve_read(path: Path) -> Path:
    """Prefer an updated copy in WRITABLE_ROOT, falling back to the bundled path."""
    mapped = _mapped_path(path)
    if mapped != path and mapped.is_file():
        return mapped
    return path


def resolve_write(path: Path, *, seed_from_bundle: bool = False) -> Path:
    """Return a writable target path, optionally seeding from the bundled copy."""
    target = _mapped_path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    if seed_from_bundle and target != path and not target.exists() and path.is_file():
        shutil.copy2(path, target)
    return target


def ensure_dirs() -> None:
    for path in (DATA_DIR, RAW_DIR, OUTPUT_DIR, SECRETS_DIR, SOURCES_CACHE):
        resolve_write(path / ".keep").parent.mkdir(parents=True, exist_ok=True)
