"""Turn cleaned reviews into review intelligence.

Clustering is deterministic and auditable: every review is tagged against five
aspect vocabularies, so the theme membership can be checked by anyone. Gemini
then names the clusters, writes neutral summaries, and describes the fee issue
from the evidence. Quotes are always extracted from the stored review text, so
they stay verbatim even if the model suggests the wrong review.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from datetime import datetime, timezone
from typing import Any, Iterable

from .config import Settings
from .llm import LLMError, generate_json

MAX_THEMES = 5
TOP_N = 3
MIN_FEE_EVIDENCE = 20

THEME_DEFS: tuple[dict[str, Any], ...] = (
    {
        "id": "fees",
        "fallback_label": "Brokerage & charge transparency",
        "patterns": (
            r"brokerage", r"\bcharg(?:e|es|ed|ing)\b", r"hidden", r"\bgst\b",
            r"\bdp\b", r"dp\s*charge", r"stamp\s*duty", r"deduct", r"\bamc\b",
            r"exit\s*load", r"\binterest\b", r"penalt", r"square.?off",
        ),
    },
    {
        "id": "reliability",
        "fallback_label": "App stability & order execution",
        "patterns": (
            r"\bcrash", r"\bhang\w*", r"\blag\b", r"\bglitch\w*", r"\bslow\b", r"\berror\w*",
            r"not\s+work", r"\bfreez\w*", r"order.*(?:fail|not|reject|cancel)",
            r"stop.?loss", r"execution", r"app\s+(?:is\s+)?(?:bad|worst|poor)",
        ),
    },
    {
        "id": "support",
        "fallback_label": "Customer support responsiveness",
        "patterns": (
            r"customer\s*(?:care|support)", r"\bsupport\b", r"\bchat\b",
            r"no\s+response", r"not\s+respond", r"\bticket\b", r"executive",
            r"service\s+(?:is\s+)?(?:bad|worst|poor)",
        ),
    },
    {
        "id": "money_movement",
        "fallback_label": "Withdrawals, settlements & US-stock funding",
        "patterns": (
            r"withdraw", r"settle", r"refund", r"us\s*stock", r"us\s*invest",
            r"us\s*market", r"money.*(?:stuck|deduct)", r"not\s+credit",
            r"bank\s+account", r"fund.*(?:add|transfer)", r"deposit",
        ),
    },
    {
        "id": "experience",
        "fallback_label": "Ease of use & feature gaps",
        "patterns": (
            r"\beasy\b", r"user.?friendly", r"interface", r"beginner", r"simple",
            r"\bfeature", r"missing", r"should\s+(?:add|have|improve)",
            r"no\s+option", r"\bui\b",
        ),
    },
)

_COMPILED = {
    item["id"]: tuple(re.compile(pattern, re.I) for pattern in item["patterns"])
    for item in THEME_DEFS
}
_LABELS = {item["id"]: item["fallback_label"] for item in THEME_DEFS}
FALLBACK_SUMMARIES = {
    "fees": "Users report brokerage, DP and GST deductions that are hard to see before a trade.",
    "reliability": "Order failures, freezes and stop-loss problems during live trades dominate this theme.",
    "support": "Users say customer support replies late and does not always resolve the issue.",
    "money_movement": "Withdrawals and US-stock funding take longer than users expect.",
    "experience": "Users praise the simple interface but ask for missing trading features.",
}
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+|\n+")
_SPACE = re.compile(r"\s+")


def _normalise(text: str) -> str:
    return _SPACE.sub(" ", (text or "")).strip()


def theme_hits(text: str) -> list[str]:
    return [theme_id for theme_id, patterns in _COMPILED.items() if any(p.search(text or "") for p in patterns)]


def cluster_reviews(reviews: Iterable[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    clusters: dict[str, list[dict[str, Any]]] = {item["id"]: [] for item in THEME_DEFS}
    for row in reviews:
        text = f"{row.get('title', '')} {row.get('review_text', '')}"
        for theme_id in theme_hits(text):
            clusters[theme_id].append(row)
    return clusters


def _theme_stats(clusters: dict[str, list[dict[str, Any]]], review_count: int | None = None) -> list[dict[str, Any]]:
    total_tagged = len({row["review_id"] for rows in clusters.values() for row in rows}) or 1
    total_all = review_count or total_tagged
    stats: list[dict[str, Any]] = []
    for item in THEME_DEFS:
        rows = clusters[item["id"]]
        negative = sum(1 for row in rows if int(row["rating"]) <= 3)
        positive = sum(1 for row in rows if int(row["rating"]) >= 4)
        stats.append(
            {
                "id": item["id"],
                "label": item["fallback_label"],
                "total": len(rows),
                "negative": negative,
                "positive": positive,
                "share": round(100 * len(rows) / total_tagged, 1),
                "share_all": round(100 * len(rows) / total_all, 1),
                "neg_share": round(100 * negative / len(rows), 1) if rows else 0.0,
                "mean_rating": round(sum(int(r["rating"]) for r in rows) / len(rows), 2) if rows else 0.0,
            }
        )
    return stats


def rank_themes(stats: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Top 3 = most negative evidence first, then volume. Deterministic and explainable."""
    return sorted(stats, key=lambda item: (item["negative"], item["total"]), reverse=True)[:TOP_N]


def _sample_for_prompt(rows: list[dict[str, Any]], limit: int = 16) -> list[dict[str, Any]]:
    ordered = sorted(
        rows,
        key=lambda row: (int(row["rating"]), -int(row.get("thumbs_up") or 0), -len(row["review_text"])),
    )
    return ordered[:limit]


def _prompt(stats: list[dict[str, Any]], top_ids: list[str], clusters: dict[str, list[dict[str, Any]]]) -> str:
    blocks: list[str] = []
    for item in stats:
        rows = clusters[item["id"]]
        examples = "\n".join(
            f"- {row['review_id']} | {row['rating']}★ | {row['review_date']} | {_normalise(row['review_text'])[:280]}"
            for row in _sample_for_prompt(rows)
        )
        blocks.append(
            f"THEME id={item['id']} | reviews={item['total']} | negative={item['negative']} | "
            f"positive={item['positive']} | mean={item['mean_rating']}\nEXAMPLES:\n{examples}"
        )
    return (
        "You are a product analyst for Groww, an Indian investing app. "
        "The reviews below are real, public, and already grouped into five aspect clusters. "
        f"The top three by negative evidence are: {', '.join(top_ids)}.\n\n"
        + "\n\n".join(blocks)
        + "\n\nReturn STRICT JSON with this shape and nothing else:\n"
        "{\n"
        '  "themes": [{"id": "fees", "label": "3-7 words", "summary": "one neutral sentence, max 30 words"}],\n'
        '  "fee_issue": {"label": "3-8 words naming the recurring fee confusion", "description": "1-2 neutral sentences, max 45 words"},\n'
        '  "quote_review_ids": {"fees": "<review_id from the fees examples>", "reliability": "<review_id>", "support": "<review_id>"}\n'
        "}\n"
        "Rules: describe only what the reviews and cluster counts support; do not invent numbers; "
        "do not give investment advice; quote_review_ids must use ids that appear in the matching theme examples."
    )


SYSTEM = (
    "You are a careful product-intelligence analyst. You summarise user feedback neutrally, "
    "never invent facts, never give investment advice, and always return valid JSON."
)


def _fallback_summary(item: dict[str, Any]) -> str:
    return FALLBACK_SUMMARIES.get(item["id"], f"{item['negative']} low-rated reviews tagged with this theme.")


def _coerce_themes(payload: dict[str, Any], stats: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], bool]:
    by_id = {item["id"]: item for item in stats}
    seen: dict[str, dict[str, Any]] = {}
    raw = payload.get("themes")
    if isinstance(raw, list):
        for entry in raw:
            if not isinstance(entry, dict):
                continue
            theme_id = str(entry.get("id", "")).strip()
            if theme_id in by_id and theme_id not in seen:
                label = _normalise(str(entry.get("label", "")))[:80]
                summary = _normalise(str(entry.get("summary", "")))[:240]
                seen[theme_id] = {
                    **by_id[theme_id],
                    "label": label or _LABELS[theme_id],
                    "summary": summary or _fallback_summary(by_id[theme_id]),
                }
    llm_used = len(seen) >= TOP_N
    themes = [
        seen.get(item["id"], {**item, "summary": _fallback_summary(item)})
        for item in stats
    ]
    return themes, llm_used


def _sentence_candidates(text: str) -> list[str]:
    parts = [_normalise(part).strip(" -–") for part in _SENTENCE_SPLIT.split(text or "")]
    return [part for part in parts if len(part) >= 35]


_BAD_END = re.compile(
    r"\b(?:but|and|or|because|so|that|which|when|if|after|before|with|without|to|of|for|"
    r"the|a|an|is|was|are|were|has|have|had|will|would|can|could)\.?$",
    re.I,
)


def _is_clean_sentence(sentence: str) -> bool:
    if not 55 <= len(sentence) <= 210:
        return False
    if len(sentence.split()) < 7:
        return False
    if not re.search(r"[.!?]$", sentence):
        return False
    return not _BAD_END.search(sentence)


def extract_quote(row: dict[str, Any], theme_id: str) -> str:
    """Return an exact substring of review_text, preferring clean, relevant sentences."""
    text = _normalise(row.get("review_text", ""))
    raw_candidates = _sentence_candidates(text) or ([text] if text else [])
    candidates = [sentence for sentence in raw_candidates if _is_clean_sentence(sentence)]
    if not candidates:
        candidates = [sentence for sentence in raw_candidates if len(sentence) <= 240]
    if not candidates:
        candidates = [text[:240]] if text else []
    patterns = _COMPILED.get(theme_id, ())

    def score(sentence: str) -> tuple[int, int, int]:
        hits = sum(len(p.findall(sentence)) for p in patterns)
        length = len(sentence)
        return (hits, int(70 <= length <= 200), -abs(130 - length))

    best = max(candidates, key=score) if candidates else ""
    if len(best) > 240:
        best = best[:240].rsplit(" ", 1)[0]
    return best


def _row_score(row: dict[str, Any], theme_id: str) -> tuple[int, int, int, int, int]:
    text = _normalise(row["review_text"]).lower()
    hits = sum(len(pattern.findall(text)) for pattern in _COMPILED.get(theme_id, ()))
    negative = int(int(row["rating"]) <= 3)
    length = len(text)
    length_fit = int(60 <= length <= 420)
    return (negative, hits, length_fit, min(length, 300), int(row.get("thumbs_up") or 0))


def _rank_quote_rows(
    theme_id: str,
    clusters: dict[str, list[dict[str, Any]]],
    exclude_ids: set[str],
) -> list[dict[str, Any]]:
    rows = [
        row
        for row in clusters.get(theme_id) or []
        if row["review_id"] not in exclude_ids and len(_normalise(row["review_text"])) >= 35
    ]
    return sorted(rows, key=lambda row: _row_score(row, theme_id), reverse=True)


def _quote_quality(text: str, theme_id: str) -> tuple[int, int, int]:
    hits = sum(len(pattern.findall(text)) for pattern in _COMPILED.get(theme_id, ()))
    length = len(text)
    return (hits, int(70 <= length <= 200), -abs(130 - length))


def _pick_quote(
    theme_id: str,
    clusters: dict[str, list[dict[str, Any]]],
    suggested_id: str | None,
    exclude_ids: set[str],
) -> tuple[dict[str, Any] | None, str]:
    ranked = _rank_quote_rows(theme_id, clusters, exclude_ids)
    if suggested_id and suggested_id not in exclude_ids:
        for row in ranked:
            if row["review_id"] == suggested_id:
                text = extract_quote(row, theme_id)
                if _is_clean_sentence(text):
                    return row, text
                break

    best: tuple[tuple[int, int, int], dict[str, Any], str] | None = None
    for row in ranked[:80]:
        text = extract_quote(row, theme_id)
        if not _is_clean_sentence(text):
            continue
        score = _quote_quality(text, theme_id)
        if best is None or score > best[0]:
            best = (score, row, text)
    if best is not None:
        return best[1], best[2]

    for row in ranked:
        text = extract_quote(row, theme_id)
        if text:
            return row, text
    return None, ""


def analyze(
    reviews: list[dict[str, Any]],
    stats: dict[str, Any],
    settings: Settings | None = None,
    *,
    use_llm: bool = True,
    min_fee_evidence: int = MIN_FEE_EVIDENCE,
) -> dict[str, Any]:
    clusters = cluster_reviews(reviews)
    theme_stats = _theme_stats(clusters, review_count=len(reviews))
    ranked = rank_themes(theme_stats)
    top_ids = [item["id"] for item in ranked]

    payload: dict[str, Any] = {}
    llm_used = False
    llm_error: str | None = None
    if use_llm and settings is not None:
        try:
            payload = generate_json(settings, _prompt(theme_stats, top_ids, clusters), SYSTEM)
            llm_used = True
        except (LLMError, Exception) as exc:  # noqa: BLE001 - degrade, never fake success
            llm_error = f"{type(exc).__name__}: {exc}"[:300]

    themes, labels_used = _coerce_themes(payload, theme_stats)
    theme_by_id = {item["id"]: item for item in themes}

    fee_rows = clusters["fees"]
    fee_negative = sum(1 for row in fee_rows if int(row["rating"]) <= 3)
    fee_flag_rows = [row for row in reviews if row.get("fee_flags")]
    fee_terms = Counter(
        flag for row in fee_flag_rows for flag in str(row.get("fee_flags", "")).split(",") if flag
    )
    if fee_negative < min_fee_evidence:
        raise RuntimeError(
            f"Fee signal too weak to report: only {fee_negative} negative fee-theme reviews "
            f"(minimum {min_fee_evidence}). Refusing to invent a fee issue."
        )

    fee_payload = payload.get("fee_issue") if isinstance(payload.get("fee_issue"), dict) else {}
    fee_label = _normalise(str(fee_payload.get("label", "")))[:90]
    fee_description = _normalise(str(fee_payload.get("description", "")))[:420]
    if not fee_label:
        fee_label = "Brokerage, DP and statutory charges feel hidden"
    if not fee_description:
        fee_description = (
            "Many users say money is deducted as brokerage, DP or statutory charges without a clear "
            "up-front explanation, so a profitable trade can still end with a lower balance."
        )

    suggestions = payload.get("quote_review_ids") if isinstance(payload.get("quote_review_ids"), dict) else {}
    quotes: list[dict[str, Any]] = []
    used_ids: set[str] = set()
    for theme_id in top_ids:
        row, text = _pick_quote(theme_id, clusters, str(suggestions.get(theme_id, "")) or None, used_ids)
        if row is None or not text:
            continue
        used_ids.add(row["review_id"])
        quotes.append(
            {
                "theme_id": theme_id,
                "theme_label": theme_by_id[theme_id]["label"],
                "review_id": row["review_id"],
                "text": text,
                "rating": int(row["rating"]),
                "date": row["review_date"],
                "platform": row.get("platform") or "csv",
                "source_url": row.get("source_url") or "",
            }
        )
        if len(quotes) == 3:
            break

    top_themes = [theme_by_id[theme_id] for theme_id in top_ids]
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "method": "deterministic 5-aspect clustering + Gemini labelling; quotes extracted verbatim from stored review text",
        "review_count": len(reviews),
        "window": {
            "weeks": stats.get("window_weeks"),
            "date_min": stats.get("date_min"),
            "date_max": stats.get("date_max"),
            "sampled": stats.get("sampled_count"),
            "recent_count": stats.get("recent_count"),
        },
        "themes": themes,
        "top_themes": top_themes,
        "top_theme_ids": top_ids,
        "quotes": quotes,
        "fee_issue": {
            "label": fee_label,
            "description": fee_description,
            "theme_id": "fees",
            "negative_count": fee_negative,
            "theme_total": len(fee_rows),
            "flagged_count": len(fee_flag_rows),
            "keyword_counts": dict(fee_terms.most_common()),
        },
        "llm_used": bool(llm_used and labels_used),
        "llm_error": llm_error,
    }
