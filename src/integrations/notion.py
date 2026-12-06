"""Real Notion append using the official notion-client SDK."""

from __future__ import annotations

import re
from typing import Any

from notion_client import Client
from notion_client.errors import APIResponseError

from ..config import Settings


class IntegrationError(RuntimeError):
    """A real integration failed. Messages are safe to show to the operator."""


def normalize_notion_id(value: str) -> str:
    cleaned = value.strip().strip("/")
    hex_only = re.sub(r"[^0-9a-fA-F]", "", cleaned)
    if len(hex_only) < 32:
        raise IntegrationError("NOTION_PAGE_ID does not contain a 32-character page id.")
    raw = hex_only[-32:]
    return f"{raw[0:8]}-{raw[8:12]}-{raw[12:16]}-{raw[16:20]}-{raw[20:32]}"


def page_url(page_id: str) -> str:
    return f"https://www.notion.so/{page_id.replace('-', '')}"


def _text(content: str) -> list[dict[str, Any]]:
    content = content or ""
    chunks = [content[i : i + 1900] for i in range(0, len(content), 1900)] or [""]
    return [{"type": "text", "text": {"content": chunk}} for chunk in chunks]


def _block(kind: str, content: str) -> dict[str, Any]:
    if kind == "divider":
        return {"object": "block", "type": "divider", "divider": {}}
    return {"object": "block", "type": kind, kind: {"rich_text": _text(content)}}


def _link_block(content: str, url: str) -> dict[str, Any]:
    return {
        "object": "block",
        "type": "bulleted_list_item",
        "bulleted_list_item": {
            "rich_text": [
                {
                    "type": "text",
                    "text": {"content": content, "link": {"url": url}},
                }
            ]
        },
    }


def _pulse_blocks(markdown: str) -> list[dict[str, Any]]:
    """Convert the small markdown subset we emit into Notion blocks."""
    blocks: list[dict[str, Any]] = []
    for raw in markdown.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("# "):
            blocks.append(_block("heading_2", line[2:]))
        elif line.startswith("## "):
            blocks.append(_block("heading_3", line[3:]))
        elif line.startswith("**") and line.endswith("**"):
            blocks.append(_block("heading_3", line.strip("*")))
        elif line.startswith("> "):
            blocks.append(_block("quote", line[2:].strip('"')))
        elif re.match(r"^\d+\.\s", line):
            blocks.append(_block("numbered_list_item", re.sub(r"^\d+\.\s+", "", line)))
        elif line.startswith("- "):
            blocks.append(_block("bulleted_list_item", line[2:]))
        else:
            blocks.append(_block("paragraph", line.replace("**", "")))
    return blocks[:80]


def build_blocks(payload: dict[str, Any]) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = [
        _block("divider", ""),
        _block("heading_2", f"Weekly Product Pulse — {payload['date']}"),
        _block(
            "paragraph",
            f"Groww · generated {payload['date']} · source: public reviews CSV · "
            "this entry was written only after human approval.",
        ),
        _block("heading_3", "Top themes"),
    ]
    blocks.extend(_block("numbered_list_item", theme) for theme in payload["top_themes"])

    blocks.append(_block("heading_3", "Weekly pulse"))
    blocks.extend(_pulse_blocks(payload["weekly_pulse"]))

    blocks.append(_block("heading_3", "Identified fee issue"))
    blocks.append(_block("paragraph", payload["identified_fee_issue"]))

    blocks.append(_block("heading_3", "Fee explanation (facts only)"))
    blocks.extend(_block("bulleted_list_item", bullet) for bullet in payload["explanation_bullets"])

    blocks.append(_block("heading_3", "Official sources"))
    for url in payload["source_links"]:
        blocks.append(_link_block(url, url))
    blocks.append(_block("paragraph", f"Last checked: {payload['date']}"))
    return blocks


def append_entry(settings: Settings, payload: dict[str, Any]) -> dict[str, Any]:
    token, raw_page_id = settings.require_notion()
    page_id = normalize_notion_id(raw_page_id)
    blocks = build_blocks(payload)
    client = Client(auth=token)
    try:
        response = client.blocks.children.append(block_id=page_id, children=blocks)
    except APIResponseError as exc:
        raise IntegrationError(
            f"Notion rejected the append ({exc.code}). Check that the page is shared with the integration."
        ) from exc
    except Exception as exc:  # noqa: BLE001 - network/TLS errors must be operator-readable
        raise IntegrationError(f"Notion append failed: {type(exc).__name__}") from exc
    return {
        "mode": "notion",
        "page_id": page_id,
        "page_url": page_url(page_id),
        "blocks_written": len(blocks),
        "results": len(response.get("results", [])),
    }
