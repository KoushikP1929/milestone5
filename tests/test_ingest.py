from __future__ import annotations

from datetime import datetime, timezone

from src.ingest import build_stats, dedupe, fee_hits, sample_rows, scrub


def _row(review_id: str, rating: int, text: str, fee_flags: str = "", date: str = "2026-11-15") -> dict:
    return {
        "review_id": review_id,
        "platform": "google_play",
        "review_date": date,
        "rating": rating,
        "title": "",
        "review_text": text,
        "source_url": "https://play.google.com/store/apps/details?id=com.nextbillion.groww",
        "collected_at": "2026-12-06T00:00:00+00:00",
        "thumbs_up": 0,
        "fee_flags": fee_flags,
    }


def test_scrub_removes_pii() -> None:
    text = "Call 9876543210 or mail me at rahul.sharma@example.com, PAN ABCDE1234F"
    cleaned = scrub(text)
    assert "9876543210" not in cleaned
    assert "rahul.sharma@example.com" not in cleaned
    assert "ABCDE1234F" not in cleaned
    assert "[REDACTED_PHONE]" in cleaned
    assert "[REDACTED_EMAIL]" in cleaned
    assert "[REDACTED_PAN]" in cleaned


def test_scrub_collapses_whitespace() -> None:
    assert scrub("  too   many\n\nspaces  ") == "too many spaces"


def test_fee_hits_detects_recurring_fee_words() -> None:
    hits = fee_hits("Brokerage and DP charge deducted, plus GST and stamp duty")
    for flag in ("brokerage", "charge", "deducted", "dp_charge", "gst", "stamp_duty"):
        assert flag in hits
    assert fee_hits("the app is fast and simple") == []


def test_dedupe_keeps_first_occurrence() -> None:
    rows = [_row("a", 1, "first"), _row("a", 1, "second"), _row("b", 5, "third")]
    out = dedupe(rows)
    assert [row["review_id"] for row in out] == ["a", "b"]
    assert out[0]["review_text"] == "first"


def test_sample_keeps_every_negative_and_fee_flagged_review() -> None:
    rows = []
    for index in range(20):
        rows.append(_row(f"neg-{index}", 1, "bad", date=f"2026-11-{index + 1:02d}"))
    for index in range(5):
        rows.append(
            _row(f"fee-pos-{index}", 5, "good but charged", fee_flags="charge", date=f"2026-11-{index + 1:02d}")
        )
    for index in range(50):
        rows.append(_row(f"pos-{index}", 5, "great", date=f"2026-11-{index % 28 + 1:02d}"))

    selected = sample_rows(rows, max_rows=40)
    ids = {row["review_id"] for row in selected}

    assert len(selected) == 40
    assert all(f"neg-{index}" in ids for index in range(20))
    assert all(f"fee-pos-{index}" in ids for index in range(5))


def test_build_stats_records_window_sampling_and_fee_counts() -> None:
    recent = [
        _row("a", 1, "brokerage charge", fee_flags="brokerage,charge", date="2026-09-13"),
        _row("b", 5, "good", date="2026-12-05"),
    ]
    selected = sample_rows(recent, max_rows=10)
    stats = build_stats(fetched=2, recent=recent, selected=selected, weeks=12)
    assert stats["window_weeks"] == 12
    assert stats["recent_count"] == 2
    assert stats["sampled_count"] == 2
    assert stats["date_min"] == "2026-09-13"
    assert stats["date_max"] == "2026-12-05"
    assert stats["fee_keyword_counts"] == {"brokerage": 1, "charge": 1}
    assert "sampling_rule" in stats
