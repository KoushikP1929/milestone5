from __future__ import annotations

from src.sources import (
    ALLOWED_URLS,
    EXPLAINER_SOURCE_IDS,
    EXPLAINER_URLS,
    FEE_FACTS,
    FACT_TEXT,
    OFFICIAL_SOURCES,
    SOURCE_BY_URL,
)


def test_exactly_two_official_explainer_links() -> None:
    assert len(EXPLAINER_SOURCE_IDS) == 2
    assert len(EXPLAINER_URLS) == 2
    assert len(set(EXPLAINER_URLS)) == 2


def test_explainer_links_are_groww_official_pages() -> None:
    assert EXPLAINER_URLS == (
        "https://groww.in/pricing",
        "https://groww.in/help/payments/payments-charges/what-are-dp-charges-depository-participant-charges-1",
    )
    for url in EXPLAINER_URLS:
        assert url.startswith("https://groww.in/")
        assert url in ALLOWED_URLS
        assert url in SOURCE_BY_URL


def test_source_list_has_four_to_six_checkable_urls() -> None:
    assert 4 <= len(OFFICIAL_SOURCES) <= 6
    assert len(ALLOWED_URLS) == len(OFFICIAL_SOURCES)
    for item in OFFICIAL_SOURCES:
        assert item["url"].startswith("https://")
        assert item["title"].strip()
        assert item["used_for"].strip()


def test_fee_facts_contain_the_numbers_used_by_the_explainer() -> None:
    assert len(FEE_FACTS) >= 6
    for token in ("₹20", "0.1%", "₹3.50", "₹16.50", "18% GST", "0.1%", "0.025%", "0.015%", "₹50"):
        assert token in FACT_TEXT
    assert "14.95%" in FACT_TEXT
    assert "₹0" in FACT_TEXT
