"""MCP server exposing exactly two approval-gated tools.

Run standalone for protocol checks:
    python -m src.mcp_server
The client (`src.mcp_client`) starts this file over stdio.
"""

from __future__ import annotations

from mcp.server.mcpserver import MCPServer

from . import __version__
from .tools import append_to_notes_doc, create_email_draft

server = MCPServer(
    name="groww-review-pulse",
    version=__version__,
    instructions=(
        "Groww review-intelligence workflow. Both tools perform real external writes and must only "
        "be invoked after explicit human approval of the exact payload."
    ),
)

server.add_tool(
    append_to_notes_doc,
    name="append_to_notes_doc",
    description=(
        "Append one approved weekly entry (date, top themes, pulse, fee issue, explanation bullets, "
        "two official source links) to the configured Notion page. Never call before approval."
    ),
)

server.add_tool(
    create_email_draft,
    name="create_email_draft",
    description=(
        "Create a Gmail draft with the approved weekly pulse and reusable fee snippet. "
        "It creates a draft only and never sends. Subject must match the required pattern."
    ),
)


def main() -> None:
    server.run("stdio")


if __name__ == "__main__":
    main()
