"""Tiny async helper that opens a streamable-HTTP MCP session, lists tools,
and dispatches tool calls. Used by every agent.
"""
from __future__ import annotations

import json
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client


@asynccontextmanager
async def mcp_session(url: str) -> AsyncIterator[ClientSession]:
    """Open a streamable-HTTP MCP session against ``url``."""
    async with streamablehttp_client(url) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            yield session


async def list_tools_as_anthropic(session: ClientSession,
                                  only: set[str] | None = None
                                  ) -> list[dict[str, Any]]:
    """Convert the MCP tool catalog to Anthropic's tool-use schema.

    ``only`` optionally filters the catalog down to a named subset (useful
    when an agent should only see a slice of the OSS/BSS surface).
    """
    listed = await session.list_tools()
    tools: list[dict[str, Any]] = []
    for t in listed.tools:
        if only is not None and t.name not in only:
            continue
        tools.append({
            "name": t.name,
            "description": t.description or "",
            "input_schema": t.inputSchema or {"type": "object", "properties": {}},
        })
    return tools


async def call_tool(session: ClientSession, name: str,
                    arguments: dict[str, Any]) -> Any:
    """Invoke a tool and return its first textual content payload as JSON if
    possible, otherwise as a raw string."""
    result = await session.call_tool(name, arguments=arguments)
    if not result.content:
        return None
    block = result.content[0]
    text = getattr(block, "text", None)
    if text is None:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return text
