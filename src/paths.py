"""Filesystem layout for Milestone 5."""

from __future__ import annotations

from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]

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


def ensure_dirs() -> None:
    for path in (DATA_DIR, RAW_DIR, OUTPUT_DIR, SECRETS_DIR, SOURCES_CACHE):
        path.mkdir(parents=True, exist_ok=True)
