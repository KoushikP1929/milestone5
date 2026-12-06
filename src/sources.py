"""Official, checkable fee sources and the fact sheet they support.

Only URLs in this module may appear in the fee explainer. The generator is
allowed to phrase these facts; it is not allowed to invent new numbers.
"""

from __future__ import annotations

import csv
from pathlib import Path

from .paths import SOURCES_CSV, resolve_write

# Facts are copied from the official Groww pricing page and Groww help pages.
# Keep them as short, neutral statements: the explainer reuses only these.
FEE_FACTS: tuple[str, ...] = (
    "Equity brokerage is the lower of ₹20 or 0.1% of the executed order value, with a minimum of ₹5 per order.",
    "DP charges apply when shares are sold: a depository charge of ₹3.50 for male investors or ₹3.25 for female investors, plus a Groww fee of ₹16.50 when the sale value is ₹100 or more (Groww waives its fee below ₹100).",
    "DP charges are applied per sell order; selling the same stock in separate orders can attract the charge more than once.",
    "18% GST applies to brokerage, DP charges, exchange transaction charges, SEBI turnover charges, IPFT charges, delayed payment charges and auto square-off charges.",
    "Delivery STT is 0.1% on both buy and sell; intraday STT is 0.025% on sell only.",
    "Stamp duty is 0.015% on delivery buys and 0.003% on intraday buys; it is not charged on sells.",
    "Auto square-off of an open intraday position costs ₹50 per position.",
    "MTF interest is 14.95% per annum on the funded amount, and MTF brokerage is 0.1% per order.",
    "Account opening and annual maintenance charges (AMC) are ₹0 on Groww.",
)

FACT_TEXT = " ".join(FEE_FACTS)

OFFICIAL_SOURCES: tuple[dict[str, str], ...] = (
    {
        "id": "groww-pricing",
        "title": "Brokerage Charges & Pricing — Groww",
        "kind": "broker_pricing",
        "url": "https://groww.in/pricing",
        "used_for": "Brokerage, DP charge, STT, stamp duty, GST, auto square-off and MTF rates",
    },
    {
        "id": "groww-dp-charges",
        "title": "What are DP charges (depository participant charges)? — Groww Help",
        "kind": "help_center",
        "url": "https://groww.in/help/payments/payments-charges/what-are-dp-charges-depository-participant-charges-1",
        "used_for": "Why a DP charge appears when shares are sold, and how it is split",
    },
    {
        "id": "groww-charge-report",
        "title": "What are the different charges mentioned in the report? — Groww Help",
        "kind": "help_center",
        "url": "https://groww.in/help/stocks,-f&o,-ipo-&-mtf/discoverable/what-are-the-different-charges-mentioned-in-the-report",
        "used_for": "Delivery vs intraday charge breakdown: brokerage, DP, STT, stamp duty, GST",
    },
    {
        "id": "groww-stock-charges",
        "title": "How much does Groww charge for stocks? — Groww Help",
        "kind": "help_center",
        "url": "https://groww.in/help/stocks,-f&o,-ipo-&-mtf/sx-demat-account/how-much-does-groww-charge-for-stocks-1",
        "used_for": "Plain-language brokerage and DP charge summary",
    },
    {
        "id": "sebi-mf-faq",
        "title": "SEBI — FAQs for Mutual Fund Investors",
        "kind": "regulator",
        "url": "https://www.sebi.gov.in/sebi_data/faqfiles/sep-2024/1727242783639.pdf",
        "used_for": "Regulator definition of exit load and entry load",
    },
    {
        "id": "amfi-mf-booklet",
        "title": "AMFI — Understanding Mutual Funds (Investor Awareness Booklet)",
        "kind": "industry_body",
        "url": "https://www.amfiindia.com/uploads/AMFI_Understanding_Mutual_Funds_IAP_Booklet_Final_Website_version_860a5b77aa.pdf",
        "used_for": "Industry definition of exit load and expense ratio",
    },
)

# Exactly two links are allowed in the short explainer.
EXPLAINER_SOURCE_IDS: tuple[str, ...] = ("groww-pricing", "groww-dp-charges")

ALLOWED_URLS: frozenset[str] = frozenset(item["url"] for item in OFFICIAL_SOURCES)
EXPLAINER_URLS: tuple[str, ...] = tuple(
    item["url"] for item in OFFICIAL_SOURCES if item["id"] in EXPLAINER_SOURCE_IDS
)
SOURCE_BY_URL: dict[str, dict[str, str]] = {item["url"]: item for item in OFFICIAL_SOURCES}


def write_sources_csv(path: Path = SOURCES_CSV, last_checked: str = "") -> Path:
    target = resolve_write(path)
    with target.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=["id", "title", "kind", "url", "used_for", "last_checked", "status"],
        )
        writer.writeheader()
        for item in OFFICIAL_SOURCES:
            writer.writerow({**item, "last_checked": last_checked, "status": "verified"})
    return target
