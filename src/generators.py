"""Generate the weekly pulse and the fee explainer, then enforce the limits.

The model writes prose; this module owns the contract. Nothing is returned
unless it passes the word cap, bullet cap, link allow-list, `Last checked` line,
and advice-word checks. A deterministic explainer is the fallback, so a bad
model response can never produce a fake or unsafe document.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any

from .config import Settings
from .llm import LLMError, generate_json
from .sources import EXPLAINER_URLS, FEE_FACTS, FACT_TEXT, SOURCE_BY_URL

PULSE_LIMIT = 250
EXPLAINER_BULLET_LIMIT = 6
SUBJECT_PREFIX = "Weekly Product Pulse + Customer Clarification — "
ALLOWED_NUMBER = re.compile(r"₹?\d+(?:\.\d+)?%?")
ADVICE_WORDS = re.compile(
    r"\b(?:recommend|advice|advisable|guarantee|guaranteed|assured|you should|we suggest|"
    r"consider buying|consider selling|sure profit|risk-free)\b",
    re.I,
)
URL_IN_TEXT = re.compile(r"https?://\S+")
SPELLED_NUMBER = re.compile(
    r"\b(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|"
    r"thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|"
    r"forty|fifty|hundred)\b[^.]{0,30}\b(?:rupees?|percent|paisa|paise)\b",
    re.I,
)

FALLBACK_BULLETS: tuple[str, ...] = (
    "Brokerage is charged per executed equity order: the lower of ₹20 or 0.1%, with a ₹5 minimum.",
    "A DP charge applies when shares are sold: ₹3.50 depository + ₹16.50 Groww when the sale value is ₹100 or more, plus GST.",
    "18% GST applies to brokerage, DP charges, exchange transaction charges, SEBI turnover charges and some other charges.",
    "Delivery STT is 0.1% on both buy and sell; intraday STT is 0.025% on sell only.",
    "Stamp duty is 0.015% on delivery buys and 0.003% on intraday buys; it is not charged on sells.",
    "Auto square-off costs ₹50 per position; MTF interest is 14.95% per annum on the funded amount.",
)

SYSTEM = (
    "You write short, neutral internal product notes and facts-only customer explanations. "
    "Never give investment advice. Never invent a fee, number or source. Return valid JSON."
)


def word_count(text: str) -> int:
    return len([token for token in re.split(r"\s+", text.strip()) if token])


def _trim_words(text: str, limit: int) -> str:
    words = text.split()
    return " ".join(words[:limit]) if len(words) > limit else text


def _trim_quote(quote: str, limit: int) -> str:
    """A prefix at a word boundary is still an exact substring of the review."""
    words = quote.split()
    if len(words) <= limit:
        return quote
    return " ".join(words[:limit]).rstrip(" ,;:-")


def _pulse_prompt(intel: dict[str, Any]) -> str:
    themes = "\n".join(
        f"- {item['label']} ({item['total']} reviews, {item['negative']} low-rated): {item['summary']}"
        for item in intel["top_themes"]
    )
    quotes = "\n".join(f'- "{item["text"]}" ({item["rating"]}★, {item["date"]})' for item in intel["quotes"])
    return (
        "Write the copy for a 250-word-max internal weekly product pulse for Groww. "
        "Use only the evidence below.\n\n"
        f"TOP THEMES\n{themes}\n\nVERBATIM QUOTES\n{quotes}\n\n"
        f"FEE ISSUE\n{intel['fee_issue']['label']}: {intel['fee_issue']['description']}\n\n"
        "Return STRICT JSON:\n"
        "{\n"
        '  "theme_lines": {"<theme_id>": "max 10 words, neutral, concrete"},\n'
        '  "key_observation": "max 32 words, one insight that connects the themes",\n'
        '  "actions": ["max 13 words", "max 13 words", "max 13 words"]\n'
        "}\n"
        "The three theme ids are: " + ", ".join(intel["top_theme_ids"]) + ". "
        "Actions must be specific product changes, not research or marketing."
    )


def _coerce_pulse_fields(payload: dict[str, Any], intel: dict[str, Any]) -> dict[str, Any]:
    raw_lines = payload.get("theme_lines") if isinstance(payload.get("theme_lines"), dict) else {}
    lines: dict[str, str] = {}
    for theme in intel["top_themes"]:
        line = _trim_words(str(raw_lines.get(theme["id"], "")).strip(), 14)
        lines[theme["id"]] = line or _trim_words(theme["summary"], 12)
    observation = _trim_words(str(payload.get("key_observation", "")).strip(), 40)
    if not observation:
        observation = (
            "Users value the simple interface, but charge clarity and support response time decide trust "
            "after a disappointing trade."
        )
    raw_actions = payload.get("actions") if isinstance(payload.get("actions"), list) else []
    actions = [_trim_words(str(item).strip(), 18) for item in raw_actions if str(item).strip()][:3]
    while len(actions) < 3:
        actions.append(FALLBACK_ACTIONS[len(actions)])
    return {"theme_lines": lines, "key_observation": observation, "actions": actions}


FALLBACK_ACTIONS: tuple[str, ...] = (
    "Show a full charge preview before order confirmation, including DP and GST.",
    "Add a post-trade breakdown that explains every deduction in plain language.",
    "Add a DP-charge note on the sell screen, before the order is placed.",
)


def _fmt(value: Any) -> str:
    try:
        return f"{int(value):,}"
    except (TypeError, ValueError):
        return str(value)


def render_pulse(intel: dict[str, Any], fields: dict[str, Any]) -> str:
    window = intel["window"]
    theme_blocks: list[str] = []
    for index, theme in enumerate(intel["top_themes"], start=1):
        line = fields["theme_lines"][theme["id"]]
        theme_blocks.append(
            f"{index}. **{theme['label']}** — {_fmt(theme['total'])} reviews, "
            f"{_fmt(theme['negative'])} low-rated. {line}"
        )
    quote_blocks = "\n".join(
        f'> "{quote["text"]}" — {quote["rating"]}★, {quote["date"]}' for quote in intel["quotes"]
    )
    action_blocks = "\n".join(
        f"{index}. {action}" for index, action in enumerate(fields["actions"], start=1)
    )
    return (
        "# Groww — Weekly Product Pulse\n\n"
        f"**Window:** {window.get('date_min')} → {window.get('date_max')} · "
        f"{_fmt(window.get('sampled'))} sampled reviews from {_fmt(window.get('recent_count'))} "
        f"in {window.get('weeks')} weeks.\n\n"
        "**Top themes**\n" + "\n".join(theme_blocks) + "\n\n"
        "**What users said**\n" + quote_blocks + "\n\n"
        "**Key observation**\n" + fields["key_observation"] + "\n\n"
        "**3 product actions**\n" + action_blocks + "\n\n"
        "_Quotes are verbatim; themes come from five-aspect clustering._"
    )


def fit_pulse(intel: dict[str, Any], fields: dict[str, Any]) -> tuple[str, int]:
    """Render, then shrink non-quote copy until the 250-word cap is met."""
    markdown = render_pulse(intel, fields)
    if word_count(markdown) <= PULSE_LIMIT:
        return markdown, word_count(markdown)

    for limit in (10, 8, 6, 4, 3):
        for theme in intel["top_themes"]:
            fields["theme_lines"][theme["id"]] = _trim_words(fields["theme_lines"][theme["id"]], limit)
        fields["key_observation"] = _trim_words(fields["key_observation"], max(12, limit * 3))
        fields["actions"] = [_trim_words(action, max(7, limit + 2)) for action in fields["actions"]]
        markdown = render_pulse(intel, fields)
        if word_count(markdown) <= PULSE_LIMIT:
            return markdown, word_count(markdown)

    # Last resort: trim quotes at word boundaries (keeps every quote verbatim).
    for quote in intel["quotes"]:
        quote["text"] = _trim_quote(quote["text"], 20)
    markdown = render_pulse(intel, fields)
    return markdown, word_count(markdown)


def build_pulse(
    intel: dict[str, Any], settings: Settings, *, use_llm: bool = True
) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    llm_error: str | None = None
    if use_llm:
        try:
            payload = generate_json(settings, _pulse_prompt(intel), SYSTEM, max_output_tokens=1200)
        except LLMError as exc:
            llm_error = str(exc)[:300]

    fields = _coerce_pulse_fields(payload, intel)
    markdown, count = fit_pulse(intel, fields)
    if count > PULSE_LIMIT:
        raise RuntimeError(f"Pulse is {count} words after fitting; limit is {PULSE_LIMIT}.")
    return {
        "markdown": markdown,
        "word_count": count,
        "fields": fields,
        "llm_used": not llm_error,
        "llm_error": llm_error,
    }


def _explainer_prompt(intel: dict[str, Any]) -> str:
    facts = "\n".join(f"- {fact}" for fact in FEE_FACTS)
    return (
        "Explain the fee confusion found in Groww reviews using ONLY these official facts.\n\n"
        f"REVIEW CONFUSION: {intel['fee_issue']['label']}. {intel['fee_issue']['description']}\n\n"
        f"OFFICIAL FACTS\n{facts}\n\n"
        "Return STRICT JSON: {\"bullets\": [\"...\"]} with 4 to 6 bullets.\n"
        "Rules: each bullet max 26 words; neutral third-person facts only; no advice; "
        "no new numbers; no links; no marketing; no imperative sentences. "
        "Copy every number in digits exactly as the official facts write it (₹20, 0.1%, ₹3.50, "
        "₹16.50, 18%, 0.025%, 0.015%, ₹50, 14.95%). Never spell a number as a word."
    )


def _numeric_values(text: str) -> set[float]:
    values: set[float] = set()
    for raw in ALLOWED_NUMBER.findall(text):
        try:
            values.add(float(raw.replace("₹", "").replace("%", "")))
        except ValueError:
            continue
    return values


_FACT_VALUES = _numeric_values(FACT_TEXT)


def _numbers_are_grounded(text: str) -> bool:
    return _numeric_values(text).issubset(_FACT_VALUES)


def _normalise_bullets(raw: list[Any]) -> list[str]:
    bullets: list[str] = []
    for item in raw:
        text = re.sub(r"^[-*•]\s*", "", str(item)).strip()
        text = re.sub(r"\s+", " ", text)
        if text:
            bullets.append(text)
    return bullets


def validate_explainer(bullets: list[str]) -> tuple[bool, str]:
    if not 3 <= len(bullets) <= EXPLAINER_BULLET_LIMIT:
        return False, f"expected 3-{EXPLAINER_BULLET_LIMIT} bullets, got {len(bullets)}"
    for bullet in bullets:
        if word_count(bullet) > 32:
            return False, f"bullet is {word_count(bullet)} words: {bullet[:60]}"
        if ADVICE_WORDS.search(bullet):
            return False, f"advice language in bullet: {bullet[:60]}"
        if URL_IN_TEXT.search(bullet):
            return False, "link inside bullet"
        if SPELLED_NUMBER.search(bullet):
            return False, f"number written as words; use digits: {bullet[:60]}"
        if not _numbers_are_grounded(bullet):
            return False, f"ungrounded number in bullet: {bullet[:60]}"
    return True, "ok"


def render_explainer(
    intel: dict[str, Any], bullets: list[str], last_checked: date
) -> str:
    bullet_lines = "\n".join(f"- {bullet}" for bullet in bullets)
    links = "\n".join(
        f"- [{SOURCE_BY_URL[url]['title']}]({url})" for url in EXPLAINER_URLS
    )
    return (
        "# Groww — Fee Explainer\n\n"
        f"_{intel['fee_issue']['label']}_\n\n"
        f"{bullet_lines}\n\n"
        "**Official sources**\n"
        f"{links}\n\n"
        f"Last checked: {last_checked.isoformat()}\n\n"
        "_This note explains published charges only. It is not investment advice._"
    )


def build_explainer(
    intel: dict[str, Any],
    settings: Settings,
    last_checked: date,
    *,
    use_llm: bool = True,
) -> dict[str, Any]:
    bullets: list[str] = []
    source = "fallback"
    llm_error: str | None = None
    if use_llm:
        try:
            payload = generate_json(settings, _explainer_prompt(intel), SYSTEM, max_output_tokens=900)
            candidate = _normalise_bullets(payload.get("bullets") or [])
            ok, reason = validate_explainer(candidate)
            if ok:
                bullets, source = candidate, "llm"
            else:
                llm_error = reason
        except LLMError as exc:
            llm_error = str(exc)[:300]

    if not bullets:
        bullets = list(FALLBACK_BULLETS)
    ok, reason = validate_explainer(bullets)
    if not ok:
        raise RuntimeError(f"Explainer failed validation: {reason}")

    markdown = render_explainer(intel, bullets, last_checked)
    for url in EXPLAINER_URLS:
        if url not in markdown:
            raise RuntimeError(f"Missing official source link: {url}")
    if markdown.count("Last checked:") != 1:
        raise RuntimeError("Explainer must contain exactly one `Last checked:` line.")
    return {
        "markdown": markdown,
        "bullets": bullets,
        "source": source,
        "llm_error": llm_error,
        "official_links": list(EXPLAINER_URLS),
        "last_checked": last_checked.isoformat(),
    }


def short_issue(label: str, limit: int = 70) -> str:
    cleaned = re.sub(r"\s+", " ", label).strip(" .")
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 1].rsplit(" ", 1)[0]


def email_subject(intel: dict[str, Any], last_checked: date) -> str:
    subject = f"{SUBJECT_PREFIX}{short_issue(intel['fee_issue']['label'])} ({last_checked.isoformat()})"
    if not subject.startswith(SUBJECT_PREFIX):
        raise RuntimeError("Email subject does not match the required pattern.")
    return subject


def email_body(pulse_markdown: str, explainer_markdown: str, intel: dict[str, Any]) -> str:
    window = intel["window"]
    return (
        f"Hi team,\n\nWeekly product pulse for Groww ({window.get('date_min')} → {window.get('date_max')}).\n\n"
        f"{pulse_markdown}\n\n"
        "---\n\n"
        "Reusable customer clarification (facts only)\n\n"
        f"{explainer_markdown}\n\n"
        "This is a draft for review. No email has been sent.\n"
    )
