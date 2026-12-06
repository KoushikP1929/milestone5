from __future__ import annotations

from datetime import date

import pytest

from src.generators import (
    FALLBACK_BULLETS,
    PULSE_LIMIT,
    build_explainer,
    email_subject,
    fit_pulse,
    render_explainer,
    validate_explainer,
    word_count,
)
from src.sources import EXPLAINER_URLS


@pytest.fixture
def intel() -> dict:
    return {
        "window": {
            "weeks": 12,
            "date_min": "2026-09-13",
            "date_max": "2026-12-05",
            "sampled": 800,
            "recent_count": 10825,
        },
        "top_theme_ids": ["fees", "reliability", "support"],
        "top_themes": [
            {"id": "fees", "label": "High brokerage and hidden charges", "summary": "Fees are unclear.", "total": 277, "negative": 187},
            {"id": "reliability", "label": "App performance and execution delays", "summary": "Orders lag.", "total": 82, "negative": 82},
            {"id": "support", "label": "Unresponsive customer support", "summary": "Replies are slow.", "total": 80, "negative": 77},
        ],
        "quotes": [
            {"text": "Grow charges excessively high fees for F&O trading, including brokerage and other hidden costs.", "rating": 1, "date": "2026-11-09"},
            {"text": "This app is not working properly and my stoploss triggered at the wrong price.", "rating": 1, "date": "2026-11-30"},
            {"text": "Taking 25 minutes to join an agent and nobody picked the call.", "rating": 1, "date": "2026-12-03"},
        ],
        "fee_issue": {
            "label": "Confusion over hidden brokerage and DP charges",
            "description": "Users report unexpected deductions they describe as hidden charges.",
        },
    }


def test_pulse_stays_under_limit_with_hostile_fields(intel: dict) -> None:
    fields = {
        "theme_lines": {
            "fees": "word " * 40,
            "reliability": "word " * 40,
            "support": "word " * 40,
        },
        "key_observation": "word " * 80,
        "actions": ["word " * 40, "word " * 40, "word " * 40],
    }
    markdown, count = fit_pulse(intel, fields)
    assert count == word_count(markdown)
    assert count <= PULSE_LIMIT


def test_explainer_has_six_bullets_two_official_links_and_last_checked(intel: dict) -> None:
    markdown = render_explainer(intel, list(FALLBACK_BULLETS), date(2026, 12, 6))
    assert markdown.count("Last checked:") == 1
    assert "Last checked: 2026-12-06" in markdown
    assert len(EXPLAINER_URLS) == 2
    for url in EXPLAINER_URLS:
        assert url in markdown
    bullet_lines = [line for line in markdown.splitlines() if line.startswith("- ")]
    assert len(bullet_lines) == len(FALLBACK_BULLETS) + len(EXPLAINER_URLS)


def test_explainer_rejects_advice_and_ungrounded_numbers() -> None:
    ok, _ = validate_explainer(list(FALLBACK_BULLETS))
    assert ok
    ok, reason = validate_explainer(
        ["You should buy now because brokerage is low.", *FALLBACK_BULLETS[:2]]
    )
    assert not ok and "advice" in reason
    ok, reason = validate_explainer(["Brokerage is ₹999 per order.", *FALLBACK_BULLETS[:2]])
    assert not ok and "ungrounded" in reason
    ok, reason = validate_explainer(["Brokerage is twenty rupees per order.", *FALLBACK_BULLETS[:2]])
    assert not ok and "written as words" in reason
    ok, _ = validate_explainer(list(FALLBACK_BULLETS) + ["One extra bullet."])
    assert not ok


def test_email_subject_pattern(intel: dict) -> None:
    subject = email_subject(intel, date(2026, 12, 6))
    assert subject.startswith("Weekly Product Pulse + Customer Clarification — ")
    assert "2026-12-06" in subject


def test_build_explainer_renders_even_without_llm(intel: dict) -> None:
    class NoSettings:
        pass

    result = build_explainer(intel, NoSettings(), date(2026, 12, 6), use_llm=False)  # type: ignore[arg-type]
    assert result["source"] == "fallback"
    assert len(result["bullets"]) == 6
    assert result["markdown"].count("Last checked:") == 1
