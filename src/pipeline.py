"""Orchestrate the offline half of the workflow: CSV -> intelligence -> documents.

The pipeline never calls Notion or Gmail. Those happen only after a human
approves the payload in the FastAPI screen or the CLI gate.
"""

from __future__ import annotations

import csv
import json
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from .config import Settings, load_settings
from .generators import build_explainer, build_pulse, email_body, email_subject
from .intelligence import analyze
from .paths import (
    FEE_EXPLAINER,
    INGEST_STATS,
    INTELLIGENCE_JSON,
    OUTPUT_DIR,
    REVIEWS_CSV,
    resolve_read,
    resolve_write,
)
from .sources import write_sources_csv

DOC_PAYLOAD = OUTPUT_DIR / "doc_payload.json"


def load_reviews(path: Path = REVIEWS_CSV) -> list[dict[str, Any]]:
    resolved = resolve_read(path)
    if not resolved.is_file():
        raise SystemExit(f"Missing {resolved}. Run `python -m src.ingest --refresh` first.")
    with resolved.open(encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def load_stats(path: Path = INGEST_STATS) -> dict[str, Any]:
    resolved = resolve_read(path)
    if not resolved.is_file():
        raise SystemExit(f"Missing {resolved}. Run `python -m src.ingest --refresh` first.")
    return json.loads(resolved.read_text(encoding="utf-8"))


def build(
    settings: Settings | None = None,
    *,
    use_llm: bool = True,
    reviews_path: Path = REVIEWS_CSV,
    stats_path: Path = INGEST_STATS,
    min_fee_evidence: int = 20,
) -> dict[str, Any]:
    settings = settings or load_settings()
    reviews = load_reviews(reviews_path)
    stats = load_stats(stats_path)

    intel = analyze(reviews, stats, settings, use_llm=use_llm, min_fee_evidence=min_fee_evidence)
    last_checked = datetime.now(ZoneInfo(settings.timezone)).date()

    # The explainer first: the pulse prompt is allowed to mention the fee issue,
    # and both documents must describe the same issue.
    explainer = build_explainer(intel, settings, last_checked, use_llm=use_llm)
    pulse = build_pulse(intel, settings, use_llm=use_llm)

    subject = email_subject(intel, last_checked)
    body = email_body(pulse["markdown"], explainer["markdown"], intel)

    payload = {
        "date": last_checked.isoformat(),
        "top_themes": [theme["label"] for theme in intel["top_themes"]],
        "weekly_pulse": pulse["markdown"],
        "identified_fee_issue": f"{intel['fee_issue']['label']}. {intel['fee_issue']['description']}",
        "explanation_bullets": explainer["bullets"],
        "source_links": explainer["official_links"],
    }

    intel_out = resolve_write(INTELLIGENCE_JSON)
    pulse_out = resolve_write(OUTPUT_DIR / "weekly_pulse.md")
    explainer_out = resolve_write(OUTPUT_DIR / "fee_explainer.md")
    payload_out = resolve_write(DOC_PAYLOAD)
    subject_out = resolve_write(OUTPUT_DIR / "email_subject.txt")
    body_out = resolve_write(OUTPUT_DIR / "email_body.md")

    intel_out.write_text(json.dumps(intel, indent=2, ensure_ascii=False), encoding="utf-8")
    pulse_out.write_text(pulse["markdown"], encoding="utf-8")
    explainer_out.write_text(explainer["markdown"], encoding="utf-8")
    payload_out.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    subject_out.write_text(subject + "\n", encoding="utf-8")
    body_out.write_text(body, encoding="utf-8")
    sources_out = write_sources_csv(last_checked=last_checked.isoformat())

    return {
        "intelligence": intel,
        "pulse": pulse,
        "explainer": explainer,
        "email": {"subject": subject, "body": body},
        "payload": payload,
        "paths": {
            "intelligence": str(intel_out),
            "pulse": str(pulse_out),
            "explainer": str(explainer_out),
            "payload": str(payload_out),
            "sources": str(sources_out),
        },
        "doc_payload_path": str(payload_out),
        "pulse_path": str(pulse_out),
    }


def load_payload(path: Path = DOC_PAYLOAD) -> dict[str, Any]:
    resolved = resolve_read(path)
    if not resolved.is_file():
        raise SystemExit(f"Missing {resolved}. Run `python -m src.cli run` first.")
    return json.loads(resolved.read_text(encoding="utf-8"))
