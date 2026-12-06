"""MCP stdio client used by the approval gate and the FastAPI app.

The client spawns `src.mcp_server` in a fresh process for each tool call. That
is deliberate: the generation pipeline has no tool handle, so it physically
cannot write to Notion or Gmail before approval.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from dataclasses import dataclass, field
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from .paths import PROJECT_ROOT

DEFAULT_TIMEOUT = 180


@dataclass
class MCPResult:
    tool: str
    ok: bool
    data: dict[str, Any] = field(default_factory=dict)
    error: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {"tool": self.tool, "ok": self.ok, "data": self.data, "error": self.error}


def _server_params() -> StdioServerParameters:
    env = dict(os.environ)
    paths: list[str] = [str(PROJECT_ROOT)]
    for entry in sys.path:
        if entry and entry not in paths:
            paths.append(entry)
    if existing := env.get("PYTHONPATH"):
        for entry in existing.split(os.pathsep):
            if entry and entry not in paths:
                paths.append(entry)
    env["PYTHONPATH"] = os.pathsep.join(paths)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    return StdioServerParameters(
        command=sys.executable,
        args=["-m", "src.mcp_server"],
        cwd=str(PROJECT_ROOT),
        env=env,
    )


def _payload(result: Any) -> dict[str, Any]:
    structured = getattr(result, "structuredContent", None)
    if isinstance(structured, dict) and structured:
        # FastMCP may wrap a dict return under a single key.
        if set(structured) == {"result"} and isinstance(structured["result"], dict):
            return structured["result"]
        return structured
    texts = [getattr(item, "text", "") for item in (getattr(result, "content", None) or [])]
    joined = "".join(texts).strip()
    if not joined:
        return {}
    try:
        parsed = json.loads(joined)
        return parsed if isinstance(parsed, dict) else {"value": parsed}
    except json.JSONDecodeError:
        return {"text": joined}


async def list_tools_async(timeout: int = 60) -> list[dict[str, Any]]:
    async with asyncio.timeout(timeout):
        async with stdio_client(_server_params()) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                listing = await session.list_tools()
                return [
                    {
                        "name": tool.name,
                        "description": tool.description or "",
                        "input_schema": getattr(tool, "input_schema", {}) or {},
                    }
                    for tool in listing.tools
                ]


async def call_tool_async(
    name: str, arguments: dict[str, Any], timeout: int = DEFAULT_TIMEOUT
) -> MCPResult:
    try:
        async with asyncio.timeout(timeout):
            async with stdio_client(_server_params()) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    result = await session.call_tool(name, arguments)
    except TimeoutError:
        return MCPResult(tool=name, ok=False, error=f"tool call timed out after {timeout}s")
    except Exception as exc:  # noqa: BLE001 - transport errors become operator-visible
        return MCPResult(tool=name, ok=False, error=f"{type(exc).__name__}: {exc}"[:400])

    data = _payload(result)
    if getattr(result, "isError", False):
        message = data.get("text") or data.get("error") or "tool returned an error"
        return MCPResult(tool=name, ok=False, data=data, error=str(message)[:400])
    if data.get("ok") is False:
        return MCPResult(tool=name, ok=False, data=data, error=str(data.get("error"))[:400])
    return MCPResult(tool=name, ok=True, data=data)


def call_tool(name: str, arguments: dict[str, Any], timeout: int = DEFAULT_TIMEOUT) -> MCPResult:
    """Synchronous wrapper for CLI use."""
    return asyncio.run(call_tool_async(name, arguments, timeout))


def list_tools(timeout: int = 60) -> list[dict[str, Any]]:
    return asyncio.run(list_tools_async(timeout))
