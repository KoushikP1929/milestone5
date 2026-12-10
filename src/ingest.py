"""Collect public Groww reviews into a reproducible CSV.

Primary source: Google Play (com.nextbillion.groww, India, newest).
Secondary source: Apple App Store public customer-reviews RSS.

The pipeline never stores reviewer names. Free text is PII-scrubbed and the
CSV keeps the original review text for verbatim quote verification.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import random
import re
import sys
from collections import Counter
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Iterable

from .paths import DATA_DIR, INGEST_STATS, RAW_DIR, REVIEWS_CSV, REVIEWS_FULL_CSV, ensure_dirs

APP_ID = "com.nextbillion.groww"
APP_STORE_ID = "1404871703"
PLAY_URL = f"https://play.google.com/store/apps/details?id={APP_ID}"
APP_STORE_URL = f"https://apps.apple.com/in/app/id{APP_STORE_ID}"

FEE_PATTERNS: dict[str, re.Pattern[str]] = {
    "exit_load": re.compile(r"exit\s*load", re.I),
    "brokerage": re.compile(r"brokerage", re.I),
    "charge": re.compile(r"\bcharg(?:e|es|ed|ing)\b", re.I),
    "deducted": re.compile(r"deduct", re.I),
    "dp_charge": re.compile(r"\bdp\s*charge", re.I),
    "stamp_duty": re.compile(r"stamp\s*duty", re.I),
    "gst": re.compile(r"\bgst\b", re.I),
    "amc": re.compile(r"\bamc\b", re.I),
    "hidden": re.compile(r"hidden", re.I),
    "platform_fee": re.compile(r"platform\s*fee", re.I),
    "settlement": re.compile(r"settlement", re.I),
    "interest": re.compile(r"interest", re.I),
    "processing_fee": re.compile(r"processing\s*fee", re.I),
    "conversion": re.compile(r"conversion|markup", re.I),
    "penalty": re.compile(r"penalt", re.I),
    "annual_maintenance": re.compile(r"annual\s*maintenance", re.I),
}

PII_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b[A-Z]{5}[0-9]{4}[A-Z]\b"), "[REDACTED_PAN]"),
    (re.compile(r"\b\d{4}\s?\d{4}\s?\d{4}\b"), "[REDACTED_AADHAAR]"),
    (re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.]+\b"), "[REDACTED_EMAIL]"),
    (re.compile(r"(?<!\d)(?:\+91[\s-]?)?[6-9]\d{9}(?!\d)"), "[REDACTED_PHONE]"),
    (re.compile(r"\b\d{10,18}\b"), "[REDACTED_NUMBER]"),
)


def aware(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def scrub(text: str) -> str:
    text = (text or "").strip()
    for pattern, replacement in PII_PATTERNS:
        text = pattern.sub(replacement, text)
    return re.sub(r"\s+", " ", text).strip()


def fee_hits(text: str) -> list[str]:
    return [name for name, pattern in FEE_PATTERNS.items() if pattern.search(text or "")]


def _row(
    review_id: str,
    platform: str,
    when: datetime,
    rating: int,
    title: str,
    text: str,
    source_url: str,
    collected_at: str,
    thumbs_up: int,
) -> dict[str, Any]:
    cleaned = scrub(text)
    return {
        "review_id": review_id,
        "platform": platform,
        "review_date": aware(when).date().isoformat(),
        "rating": int(rating),
        "title": scrub(title),
        "review_text": cleaned,
        "source_url": source_url,
        "collected_at": collected_at,
        "thumbs_up": int(thumbs_up or 0),
        "fee_flags": ",".join(fee_hits(cleaned)),
    }


def fetch_play_store(weeks: int, max_fetch: int, batch_size: int = 200) -> list[dict[str, Any]]:
    from google_play_scraper import Sort, reviews as play_reviews

    cutoff = datetime.now(timezone.utc) - timedelta(weeks=weeks)
    collected_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    rows: list[dict[str, Any]] = []
    token = None
    while len(rows) < max_fetch:
        batch, token = play_reviews(
            APP_ID,
            lang="en",
            country="in",
            sort=Sort.NEWEST,
            count=min(batch_size, max_fetch - len(rows)),
            continuation_token=token,
        )
        if not batch:
            break
        for item in batch:
            when = aware(item["at"])
            if when < cutoff:
                continue
            rows.append(
                _row(
                    item["reviewId"],
                    "google_play",
                    when,
                    item["score"],
                    "",
                    item["content"],
                    PLAY_URL,
                    collected_at,
                    item.get("thumbsUpCount", 0),
                )
            )
        oldest = aware(batch[-1]["at"])
        print(f"  play: fetched {len(rows)} recent (oldest {oldest.date()})", file=sys.stderr)
        if not token or oldest < cutoff:
            break
    return rows


def fetch_app_store(weeks: int, max_pages: int = 10) -> list[dict[str, Any]]:
    """Apple's public RSS feed. Failures are non-fatal."""
    try:
        import requests
    except Exception:  # pragma: no cover - requests is a hard dependency
        return []

    cutoff = datetime.now(timezone.utc) - timedelta(weeks=weeks)
    collected_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    rows: list[dict[str, Any]] = []
    headers = {"User-Agent": "GrowwReviewPulse/1.0 (+public-review-research)"}
    for page in range(1, max_pages + 1):
        url = f"https://itunes.apple.com/in/rss/customerreviews/page={page}/id={APP_STORE_ID}/sortby=mostrecent/json"
        try:
            response = requests.get(url, headers=headers, timeout=20)
            response.raise_for_status()
            entries = response.json().get("feed", {}).get("entry", [])
        except Exception as exc:
            print(f"  app_store: page {page} skipped ({type(exc).__name__})", file=sys.stderr)
            break
        if isinstance(entries, dict):
            entries = [entries]
        added = 0
        for entry in entries:
            rating = entry.get("im:rating", {}).get("label")
            if not rating:
                continue  # first entry is app metadata
            try:
                when = aware(datetime.fromisoformat(entry["updated"]["label"].replace("Z", "+00:00")))
            except Exception:
                continue
            if when < cutoff:
                continue
            rows.append(
                _row(
                    str(entry.get("id", {}).get("label", hashlib.sha1(json.dumps(entry, sort_keys=True).encode()).hexdigest())),
                    "app_store",
                    when,
                    int(rating),
                    entry.get("title", {}).get("label", ""),
                    entry.get("content", {}).get("label", ""),
                    APP_STORE_URL,
                    collected_at,
                    0,
                )
            )
            added += 1
        print(f"  app_store: page {page} added {added}", file=sys.stderr)
        if not added:
            break
    return rows


def dedupe(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for row in rows:
        key = row["review_id"] or hashlib.sha1(row["review_text"].encode()).hexdigest()
        if key in seen:
            continue
        seen.add(key)
        out.append(row)
    return out


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = [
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
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({field: row.get(field, "") for field in fields})


def sample_rows(rows: list[dict[str, Any]], max_rows: int, seed: int = 42) -> list[dict[str, Any]]:
    """Keep every negative and every fee-flagged review, then fill with positives.

    This is intentional: a pure newest-first sample of a 4.9-star app hides the
    support signal we are asked to find. The sampling rule is recorded in stats.
    """
    negatives = [r for r in rows if r["rating"] <= 3]
    fee_flagged = [r for r in rows if r["fee_flags"]]
    selected: list[dict[str, Any]] = []
    seen: set[str] = set()

    for bucket in (fee_flagged, negatives):
        for row in sorted(bucket, key=lambda r: (r["review_date"], r["rating"]), reverse=True):
            if row["review_id"] not in seen and len(selected) < max_rows:
                seen.add(row["review_id"])
                selected.append(row)

    positives = [r for r in rows if r["rating"] >= 4 and r["review_id"] not in seen]
    random.Random(seed).shuffle(positives)
    for row in positives:
        if len(selected) >= max_rows:
            break
        seen.add(row["review_id"])
        selected.append(row)

    selected.sort(key=lambda r: (r["review_date"], r["review_id"]), reverse=True)
    return selected


def build_stats(fetched: int, recent: list[dict[str, Any]], selected: list[dict[str, Any]], weeks: int) -> dict[str, Any]:
    fee_counts = Counter()
    for row in recent:
        for flag in (row.get("fee_flags") or "").split(","):
            if flag:
                fee_counts[flag] += 1
    dates = sorted(row["review_date"] for row in recent)
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "window_weeks": weeks,
        "fetched_raw": fetched,
        "recent_count": len(recent),
        "sampled_count": len(selected),
        "date_min": dates[0] if dates else None,
        "date_max": dates[-1] if dates else None,
        "platform_counts": dict(Counter(row["platform"] for row in recent)),
        "rating_counts": {str(k): v for k, v in sorted(Counter(row["rating"] for row in recent).items())},
        "sampled_rating_counts": {str(k): v for k, v in sorted(Counter(row["rating"] for row in selected).items())},
        "fee_keyword_counts": dict(fee_counts.most_common()),
        "sampling_rule": "all fee-flagged + all 1-3 star + random 4-5 star fill; cap max_rows",
    }


def run(weeks: int, max_fetch: int, max_rows: int, refresh: bool, include_app_store: bool) -> dict[str, Any]:
    ensure_dirs()
    cache = RAW_DIR / "reviews_raw.json"
    if cache.is_file() and not refresh:
        payload = json.loads(cache.read_text(encoding="utf-8"))
        rows = payload["rows"]
        fetched = payload.get("fetched", len(rows))
        print(f"Loaded {len(rows)} cached reviews from {cache}", file=sys.stderr)
    else:
        print(f"Fetching Play Store reviews (up to {max_fetch})...", file=sys.stderr)
        rows = fetch_play_store(weeks, max_fetch)
        fetched = len(rows)
        if include_app_store:
            print("Fetching App Store RSS reviews...", file=sys.stderr)
            app_rows = fetch_app_store(weeks)
            rows.extend(app_rows)
            fetched += len(app_rows)
        rows = dedupe(rows)
        cache.write_text(
            json.dumps({"fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "fetched": fetched, "rows": rows}, ensure_ascii=False),
            encoding="utf-8",
        )

    cutoff = datetime.now(timezone.utc).date() - timedelta(weeks=weeks)
    recent = [r for r in rows if datetime.fromisoformat(r["review_date"]).date() >= cutoff]
    if not recent:
        raise SystemExit("No reviews in the requested window. Increase --weeks or refresh the cache.")

    selected = sample_rows(recent, max_rows)
    write_csv(REVIEWS_FULL_CSV, sorted(recent, key=lambda r: (r["review_date"], r["review_id"]), reverse=True))
    write_csv(REVIEWS_CSV, selected)
    stats = build_stats(fetched, recent, selected, weeks)
    INGEST_STATS.write_text(json.dumps(stats, indent=2), encoding="utf-8")
    print(json.dumps({k: stats[k] for k in ("window_weeks", "recent_count", "sampled_count", "date_min", "date_max", "fee_keyword_counts")}, indent=2))
    return stats


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Collect public Groww reviews")
    parser.add_argument("--weeks", type=int, default=12)
    parser.add_argument("--max-fetch", type=int, default=15000)
    parser.add_argument("--max-rows", type=int, default=800)
    parser.add_argument("--refresh", action="store_true", help="ignore the raw cache and re-fetch")
    parser.add_argument("--no-app-store", action="store_true")
    args = parser.parse_args(argv)
    run(args.weeks, args.max_fetch, args.max_rows, args.refresh, not args.no_app_store)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
