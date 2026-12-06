"""Real Notion and Gmail adapters behind the MCP tools."""

from .gmail import SCOPES, IntegrationError as GmailIntegrationError, create_draft
from .notion import IntegrationError as NotionIntegrationError, append_entry, build_blocks

__all__ = [
    "SCOPES",
    "create_draft",
    "append_entry",
    "build_blocks",
    "GmailIntegrationError",
    "NotionIntegrationError",
]
