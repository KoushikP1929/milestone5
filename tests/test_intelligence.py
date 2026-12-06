from __future__ import annotations

import re

import pytest

from src.intelligence import (
    MIN_FEE_EVIDENCE,
    THEME_DEFS,
    analyze,
    cluster_reviews,
    extract_quote,
    rank_themes,
    theme_hits,
)


def _row(
    review_id: str,
    rating: int,
    text: str,
    *,
    date: str = "2026-11-15",
    fee_flags: str = "",
    thumbs_up: int = 0,
) -> dict:
    return {
        "review_id": review_id,
        "platform": "google_play",
        "review_date": date,
        "rating": rating,
        "title": "",
        "review_text": text,
        "source_url": "https://play.google.com/store/apps/details?id=com.nextbillion.groww",
        "collected_at": "2026-12-06T00:00:00+00:00",
        "thumbs_up": thumbs_up,
        "fee_flags": fee_flags,
    }


def _normalise(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


@pytest.fixture
def reviews() -> list[dict]:
    rows: list[dict] = []
    for index in range(MIN_FEE_EVIDENCE + 10):
        rows.append(
            _row(
                f"fee-{index:03d}",
                1 if index % 2 == 0 else 2,
                "I was charged brokerage and hidden charges on my order which reduced my returns.",
                date=f"2026-11-{index % 28 + 1:02d}",
                fee_flags="brokerage,charge,hidden",
            )
        )
    for index in range(12):
        rows.append(
            _row(
                f"rel-{index:03d}",
                1,
                "The app crashed during a live trade and my stop loss order failed at the worst time.",
                date=f"2026-11-{index + 1:02d}",
            )
        )
    for index in range(10):
        rows.append(
            _row(
                f"sup-{index:03d}",
                1 if index % 3 else 3,
                "Customer support did not respond for two days and the ticket is still open.",
                date=f"2026-11-{index + 1:02d}",
            )
        )
    rows.append(
        _row(
            "pos-001",
            5,
            "The interface is easy to use for a beginner and the app is simple.",
            date="2026-11-20",
        )
    )
    return rows


def _stats(rows: list[dict]) -> dict:
    return {
        "window_weeks": 12,
        "date_min": "2026-09-13",
        "date_max": "2026-12-05",
        "sampled_count": len(rows),
        "recent_count": 10825,
    }


def test_five_themes_are_defined() -> None:
    assert len(THEME_DEFS) == 5
    assert {item["id"] for item in THEME_DEFS} == {
        "fees",
        "reliability",
        "support",
        "money_movement",
        "experience",
    }


def test_theme_tagging_is_aspect_based() -> None:
    assert theme_hits("brokerage and DP charge were deducted") == ["fees"]
    assert "reliability" in theme_hits("the app crashed and the order failed")
    assert "support" in theme_hits("customer support did not respond to my ticket")
    assert theme_hits("totally unrelated sentence about weather") == []


def test_clustering_assigns_each_review_to_matching_aspects(reviews: list[dict]) -> None:
    clusters = cluster_reviews(reviews)
    assert set(clusters) == {item["id"] for item in THEME_DEFS}
    assert len(clusters["fees"]) >= MIN_FEE_EVIDENCE
    assert len(clusters["reliability"]) == 12
    assert len(clusters["support"]) == 10
    # A review can belong to more than one aspect; the union stays deduplicated by id.
    union = {row["review_id"] for rows in clusters.values() for row in rows}
    assert len(union) == len(reviews)


def test_top_three_are_ranked_by_negative_evidence_then_volume() -> None:
    stats = [
        {"id": "a", "negative": 5, "total": 10},
        {"id": "b", "negative": 5, "total": 12},
        {"id": "c", "negative": 9, "total": 9},
        {"id": "d", "negative": 1, "total": 50},
    ]
    ranked = [item["id"] for item in rank_themes(stats)]
    assert ranked == ["c", "b", "a"]


def test_analyze_reports_three_themes_and_three_verbatim_quotes(reviews: list[dict]) -> None:
    result = analyze(reviews, _stats(reviews), use_llm=False)

    assert len(result["themes"]) == 5
    assert len(result["top_themes"]) == 3
    assert result["top_theme_ids"][0] == "fees"
    assert result["fee_issue"]["negative_count"] >= MIN_FEE_EVIDENCE
    assert result["fee_issue"]["theme_id"] == "fees"

    quotes = result["quotes"]
    assert len(quotes) == 3
    assert len({quote["review_id"] for quote in quotes}) == 3

    by_id = {row["review_id"]: row for row in reviews}
    for quote in quotes:
        assert quote["theme_id"] in result["top_theme_ids"]
        assert len(quote["text"]) >= 40
        # Verbatim: the quote is an exact substring of the stored review text.
        assert quote["text"] in _normalise(by_id[quote["review_id"]]["review_text"])


def test_extract_quote_returns_exact_sentence_substring() -> None:
    text = (
        "I have been using this app for two years. "
        "Groww deducted brokerage and DP charges without showing the full amount before the order. "
        "Support never explained it clearly."
    )
    quote = extract_quote(_row("x", 1, text), "fees")
    assert quote in _normalise(text)
    assert "brokerage" in quote.lower() or "charge" in quote.lower()


def test_analyze_refuses_when_fee_signal_is_too_weak(reviews: list[dict]) -> None:
    thin = [row for row in reviews if not row["review_id"].startswith("fee-")]
    with pytest.raises(RuntimeError, match="Fee signal too weak"):
        analyze(thin, _stats(thin), use_llm=False)
