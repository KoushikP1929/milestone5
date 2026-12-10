"""Run-state, CSV upload validation, sample snapshot/restore, and draft editing helpers."""

from __future__ import annotations

import csv
import io
import json
import shutil
import uuid
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .generators import (
    EXPLAINER_BULLET_LIMIT,
    PULSE_LIMIT,
    email_body,
    render_explainer,
    validate_explainer,
    word_count,
)
from .ingest import PLAY_URL, fee_hits, scrub
from .intelligence import cluster_reviews
from .paths import (
    DATA_DIR,
    FEE_EXPLAINER,
    INGEST_STATS,
    INTELLIGENCE_JSON,
    OUTPUT_DIR,
    PROJECT_ROOT,
    REVIEWS_CSV,
    SOURCES_CSV,
    STATE_JSON,
    WEEKLY_PULSE,
    WRITABLE_ROOT,
    resolve_read,
    resolve_write,
)
from .pipeline import DOC_PAYLOAD, build, load_reviews
from .sources import EXPLAINER_URLS

REQUIRED_CSV_COLUMNS = ("review_id", "review_date", "rating", "review_text")
SAMPLE_BACKUP_DIR = DATA_DIR / ".sample_backup"
BUNDLE_OUTPUT_FILES = (
    OUTPUT_DIR / "weekly_pulse.md",
    OUTPUT_DIR / "fee_explainer.md",
    DOC_PAYLOAD,
    OUTPUT_DIR / "email_subject.txt",
    OUTPUT_DIR / "email_body.md",
)
BUNDLE_DATA_FILES = (
    REVIEWS_CSV,
    INGEST_STATS,
    INTELLIGENCE_JSON,
    SOURCES_CSV,
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def default_state() -> dict[str, Any]:
    return {
        "run_id": "sample-4578d786",
        "source": "bundled_sample",
        "status": "PENDING_APPROVAL",
        "updated_at": _utc_now(),
        "generated_pulse": None,
        "generated_bullets": None,
        "edited_pulse": None,
        "edited_bullets": None,
        "uploaded_filename": None,
        "last_decision": None,
    }


def load_run_state() -> dict[str, Any]:
    path = resolve_read(STATE_JSON)
    if not path.is_file():
        return default_state()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return {**default_state(), **data}
    except (json.JSONDecodeError, OSError):
        pass
    return default_state()


def save_run_state(state: dict[str, Any]) -> dict[str, Any]:
    merged = {**default_state(), **state, "updated_at": _utc_now()}
    target = resolve_write(STATE_JSON)
    target.write_text(json.dumps(merged, indent=2, ensure_ascii=False), encoding="utf-8")
    return merged


def snapshot_sample_if_needed() -> None:
    """When WRITABLE_ROOT == PROJECT_ROOT, save the original bundled sample once before overwriting."""
    if WRITABLE_ROOT != PROJECT_ROOT:
        return
    if (SAMPLE_BACKUP_DIR / "reviews.csv").is_file():
        return
    SAMPLE_BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    for src in (*BUNDLE_DATA_FILES, *BUNDLE_OUTPUT_FILES):
        if src.is_file():
            shutil.copy2(src, SAMPLE_BACKUP_DIR / src.name)


def restore_sample(settings: Any = None, *, reanalyze: bool = False) -> dict[str, Any]:
    """Restore the bundled sample dataset and generated outputs cleanly."""
    if WRITABLE_ROOT != PROJECT_ROOT:
        for path in (*BUNDLE_DATA_FILES, *BUNDLE_OUTPUT_FILES):
            mapped = resolve_write(path)
            if mapped != path and mapped.is_file():
                mapped.unlink()
    elif (SAMPLE_BACKUP_DIR / "reviews.csv").is_file():
        for dst in (*BUNDLE_DATA_FILES, *BUNDLE_OUTPUT_FILES):
            backup = SAMPLE_BACKUP_DIR / dst.name
            if backup.is_file():
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(backup, dst)

    if reanalyze or not resolve_read(DOC_PAYLOAD).is_file() or not resolve_read(INTELLIGENCE_JSON).is_file():
        build(settings=settings, use_llm=bool(getattr(settings, "gemini_api_key", "")))

    return save_run_state(
        {
            "run_id": f"sample-{uuid.uuid4().hex[:8]}",
            "source": "bundled_sample",
            "status": "PENDING_APPROVAL",
            "generated_pulse": None,
            "generated_bullets": None,
            "edited_pulse": None,
            "edited_bullets": None,
            "uploaded_filename": None,
            "last_decision": None,
        }
    )


class CSVValidationError(ValueError):
    """Raised when an uploaded reviews CSV fails schema or content checks."""


def parse_uploaded_csv(raw_bytes: bytes, filename: str = "upload.csv") -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if not raw_bytes:
        raise CSVValidationError("Uploaded CSV file is empty.")
    try:
        text = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw_bytes.decode("latin-1")

    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise CSVValidationError("CSV has no header row.")

    normalized_headers = [h.strip() for h in reader.fieldnames if h is not None]
    missing = [col for col in REQUIRED_CSV_COLUMNS if col not in normalized_headers]
    if missing:
        raise CSVValidationError(
            f"Missing required column(s): {', '.join(missing)}. "
            f"Required: {', '.join(REQUIRED_CSV_COLUMNS)}."
        )

    rows: list[dict[str, Any]] = []
    rating_counts: Counter[str] = Counter()
    platform_counts: Counter[str] = Counter()
    fee_terms: Counter[str] = Counter()
    dates: list[str] = []

    for idx, raw_row in enumerate(reader, start=1):
        row = {k.strip(): (v or "").strip() for k, v in raw_row.items() if k is not None}
        review_id = row.get("review_id") or f"row-{idx}"
        review_date = row.get("review_date") or datetime.now(timezone.utc).date().isoformat()
        review_text = scrub(row.get("review_text", ""))
        if not review_text:
            continue
        try:
            rating = int(float(row.get("rating", "")))
        except (TypeError, ValueError) as exc:
            raise CSVValidationError(f"Row {idx} has invalid rating {row.get('rating')!r}; expected 1–5.") from exc
        if not 1 <= rating <= 5:
            raise CSVValidationError(f"Row {idx} has out-of-range rating {rating}; expected 1–5.")

        platform = row.get("platform") or "csv_upload"
        title = scrub(row.get("title", ""))
        source_url = row.get("source_url") or PLAY_URL
        try:
            thumbs_up = int(float(row.get("thumbs_up") or 0))
        except (TypeError, ValueError):
            thumbs_up = 0

        hits = fee_hits(f"{title} {review_text}")
        for h in hits:
            fee_terms[h] += 1
        rating_counts[str(rating)] += 1
        platform_counts[platform] += 1
        dates.append(review_date[:10])

        rows.append(
            {
                "review_id": review_id,
                "platform": platform,
                "review_date": review_date[:10],
                "rating": rating,
                "title": title,
                "review_text": review_text,
                "source_url": source_url,
                "collected_at": _utc_now(),
                "thumbs_up": thumbs_up,
                "fee_flags": ",".join(hits),
            }
        )

    if not rows:
        raise CSVValidationError("No non-empty review rows found in the uploaded CSV.")

    date_min = min(dates)
    date_max = max(dates)
    try:
        span_days = (datetime.fromisoformat(date_max) - datetime.fromisoformat(date_min)).days
        weeks = max(1, min(12, round(span_days / 7) or 1))
    except ValueError:
        weeks = 12

    stats = {
        "generated_at": _utc_now(),
        "window_weeks": weeks,
        "fetched_raw": len(rows),
        "recent_count": len(rows),
        "sampled_count": len(rows),
        "date_min": date_min,
        "date_max": date_max,
        "platform_counts": dict(platform_counts),
        "rating_counts": dict(rating_counts),
        "sampled_rating_counts": dict(rating_counts),
        "fee_keyword_counts": dict(fee_terms.most_common()),
        "sampling_rule": f"uploaded CSV ({filename})",
    }
    return rows, stats


def ingest_uploaded_csv(
    raw_bytes: bytes,
    filename: str,
    settings: Any = None,
) -> dict[str, Any]:
    rows, stats = parse_uploaded_csv(raw_bytes, filename=filename)
    snapshot_sample_if_needed()

    reviews_target = resolve_write(REVIEWS_CSV)
    fieldnames = [
        "review_id",
        "platform",
        "review_date",
        "rating",
        "title",
        "review_text",
        "source_url",
        "collected_at",
        "thumbs_up",
        "fee_flags",
    ]
    with reviews_target.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)

    stats_target = resolve_write(INGEST_STATS)
    stats_target.write_text(json.dumps(stats, indent=2, ensure_ascii=False), encoding="utf-8")

    # Small custom CSVs may have fewer than 20 negative fee reviews; allow >= 1 so upload works smoothly,
    # while still refusing if there are 0 fee-related reviews.
    min_fee = 20 if len(rows) >= 200 else 1
    use_llm = bool(getattr(settings, "gemini_api_key", ""))
    result = build(
        settings=settings,
        use_llm=use_llm,
        reviews_path=reviews_target,
        stats_path=stats_target,
        min_fee_evidence=min_fee,
    )

    state = save_run_state(
        {
            "run_id": f"upload-{uuid.uuid4().hex[:8]}",
            "source": "uploaded_csv",
            "status": "PENDING_APPROVAL",
            "generated_pulse": result["pulse"]["markdown"],
            "generated_bullets": result["explainer"]["bullets"],
            "edited_pulse": None,
            "edited_bullets": None,
            "uploaded_filename": filename,
            "last_decision": None,
        }
    )
    return {"state": state, "result": result, "stats": stats}


def validate_pulse_text(text: str) -> tuple[bool, str, int]:
    cleaned = (text or "").strip()
    words = word_count(cleaned)
    if not cleaned:
        return False, "pulse cannot be empty", 0
    if words > PULSE_LIMIT:
        return False, f"exceeds {PULSE_LIMIT} word limit ({words} words)", words
    return True, "validation ok", words


def _persist_outputs(
    payload: dict[str, Any],
    intel: dict[str, Any],
    pulse_text: str,
    bullets: list[str],
) -> dict[str, Any]:
    from datetime import date

    last_checked = date.fromisoformat(payload["date"])
    explainer_md = render_explainer(intel, bullets, last_checked)
    updated_payload = {
        **payload,
        "weekly_pulse": pulse_text,
        "explanation_bullets": bullets,
        "source_links": list(EXPLAINER_URLS),
    }
    body = email_body(pulse_text, explainer_md, intel)

    resolve_write(WEEKLY_PULSE).write_text(pulse_text, encoding="utf-8")
    resolve_write(FEE_EXPLAINER).write_text(explainer_md, encoding="utf-8")
    resolve_write(DOC_PAYLOAD).write_text(
        json.dumps(updated_payload, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    resolve_write(OUTPUT_DIR / "email_body.md").write_text(body, encoding="utf-8")
    return {"payload": updated_payload, "explainer_md": explainer_md, "email_body": body}


def save_pulse_edit(
    pulse_text: str,
    payload: dict[str, Any],
    intel: dict[str, Any],
) -> tuple[bool, str, int, dict[str, Any]]:
    ok, reason, words = validate_pulse_text(pulse_text)
    if not ok:
        return False, reason, words, {}
    snapshot_sample_if_needed()
    state = load_run_state()
    if not state.get("generated_pulse"):
        state["generated_pulse"] = payload.get("weekly_pulse", "")
    cleaned = pulse_text.strip()
    bullets = list(payload.get("explanation_bullets") or [])
    written = _persist_outputs(payload, intel, cleaned, bullets)
    state["edited_pulse"] = cleaned
    save_run_state(state)
    return True, "validation ok", words, written


def reset_pulse_edit(payload: dict[str, Any], intel: dict[str, Any]) -> dict[str, Any]:
    state = load_run_state()
    original = state.get("generated_pulse") or payload.get("weekly_pulse", "")
    bullets = list(payload.get("explanation_bullets") or [])
    written = _persist_outputs(payload, intel, original, bullets)
    state["edited_pulse"] = None
    save_run_state(state)
    return written


def save_explainer_edit(
    bullets: list[str],
    payload: dict[str, Any],
    intel: dict[str, Any],
) -> tuple[bool, str, dict[str, Any]]:
    cleaned = [str(b).strip() for b in bullets if str(b).strip()]
    if len(cleaned) > EXPLAINER_BULLET_LIMIT:
        return False, f"maximum {EXPLAINER_BULLET_LIMIT} bullets allowed (got {len(cleaned)})", {}
    ok, reason = validate_explainer(cleaned)
    if not ok:
        return False, reason, {}
    snapshot_sample_if_needed()
    state = load_run_state()
    if not state.get("generated_bullets"):
        state["generated_bullets"] = list(payload.get("explanation_bullets") or [])
    pulse_text = payload.get("weekly_pulse", "")
    written = _persist_outputs(payload, intel, pulse_text, cleaned)
    state["edited_bullets"] = cleaned
    save_run_state(state)
    return True, "validation ok", written


def reset_explainer_edit(payload: dict[str, Any], intel: dict[str, Any]) -> dict[str, Any]:
    state = load_run_state()
    original_bullets = state.get("generated_bullets") or list(payload.get("explanation_bullets") or [])
    pulse_text = payload.get("weekly_pulse", "")
    written = _persist_outputs(payload, intel, pulse_text, original_bullets)
    state["edited_bullets"] = None
    save_run_state(state)
    return written


def get_evidence(
    theme_id: str | None = None,
    *,
    limit: int = 50,
    offset: int = 0,
    query: str = "",
) -> dict[str, Any]:
    reviews = load_reviews(REVIEWS_CSV)
    clusters = cluster_reviews(reviews)
    if theme_id and theme_id != "all":
        pool = clusters.get(theme_id, [])
    else:
        pool = reviews

    q = query.strip().lower()
    if q:
        pool = [
            row
            for row in pool
            if q in (row.get("review_text") or "").lower() or q in (row.get("review_id") or "").lower()
        ]

    # Negative reviews first, then most recent
    ordered = sorted(
        pool,
        key=lambda row: (int(row.get("rating") or 5), -(int(row.get("thumbs_up") or 0))),
    )
    total = len(ordered)
    sliced = ordered[offset : offset + limit]
    items = [
        {
            "review_id": row.get("review_id", ""),
            "short_id": (row.get("review_id") or "")[:12],
            "rating": int(row.get("rating") or 0),
            "review_date": row.get("review_date", ""),
            "platform": row.get("platform", ""),
            "text": row.get("review_text", ""),
        }
        for row in sliced
    ]
    return {"theme_id": theme_id or "all", "total": total, "offset": offset, "limit": limit, "items": items}
