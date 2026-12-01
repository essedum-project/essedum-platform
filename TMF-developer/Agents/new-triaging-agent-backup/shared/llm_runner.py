"""Anthropic Claude ReAct loop with MCP tool dispatch.

Each agent supplies a system prompt + an initial user message. The runner then
spins the Claude messages.create loop, invoking MCP tools via ``mcp_client``
until Claude returns its final text. The full transcript (REASON / ACT /
OBSERVE narration produced by the model, plus every tool call + result) is
captured for the caller.
"""
from __future__ import annotations

import asyncio
import inspect
import json
import os
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

import httpx
from anthropic import Anthropic
from mcp import ClientSession

from .mcp_client import call_tool, list_tools_as_anthropic


OnEventCallback = Callable[[dict[str, Any]], Awaitable[None] | None]


# Corporate SSL inspection breaks certifi's trust chain. For this demo we
# disable verification on the Anthropic SDK's outbound httpx client. Do NOT
# do this in production.
_INSECURE_HTTP_CLIENT = httpx.Client(verify=False, timeout=120)


DEFAULT_MODEL = os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-4-6")
MAX_TURNS = int(os.environ.get("AGENT_MAX_TURNS", "16"))


@dataclass
class TraceStep:
    kind: str  # "text" | "tool_use" | "tool_result"
    name: str = ""
    payload: Any = None


@dataclass
class ReactResult:
    final_text: str
    trace: list[TraceStep] = field(default_factory=list)


async def _fire_event(on_event: OnEventCallback | None,
                       payload: dict[str, Any]) -> None:
    """Invoke an optional event callback that may be sync or async."""
    if on_event is None:
        return
    try:
        maybe_awaitable = on_event(payload)
        if inspect.isawaitable(maybe_awaitable):
            await maybe_awaitable
    except Exception as exc:  # never let the hook break the ReAct loop
        print(f"[llm_runner] on_event hook raised: {exc!r}", flush=True)


async def summarize(
    *,
    system: str,
    user_message: str,
    model: str = DEFAULT_MODEL,
    max_tokens: int = 1024,
) -> str:
    """One-shot Claude completion (no tools / no MCP) for summarisation.

    Runs the blocking Anthropic call in a worker thread so it doesn't stall the
    caller's event loop (e.g. an SSE generator)."""
    client = Anthropic(http_client=_INSECURE_HTTP_CLIENT)

    def _call():
        return client.messages.create(
            model=model,
            max_tokens=max_tokens,
            system=system,
            messages=[{"role": "user", "content": user_message}],
        )

    response = await asyncio.to_thread(_call)
    return "".join(
        b.text for b in response.content if getattr(b, "type", None) == "text"
    ).strip()


async def run_react_loop(
    session: ClientSession,
    *,
    system: str,
    user_message: str,
    only_tools: set[str] | None = None,
    model: str = DEFAULT_MODEL,
    max_turns: int = MAX_TURNS,
    print_trace: bool = True,
    on_event: OnEventCallback | None = None,
) -> ReactResult:
    """Drive a Claude messages.create loop with MCP-backed tool use.

    If ``on_event`` is provided it is invoked after every ReAct event with one
    of these payload shapes:

      {"kind": "text",        "text": "<assistant narration block>"}
      {"kind": "tool_use",    "name": "<tool>", "input": {...}}
      {"kind": "tool_result", "name": "<tool>", "result": {...}}

    The hook may be sync or async. Exceptions raised by the hook are caught and
    logged - they never abort the ReAct loop.
    """
    client = Anthropic(http_client=_INSECURE_HTTP_CLIENT)
    tools = await list_tools_as_anthropic(session, only=only_tools)

    messages: list[dict[str, Any]] = [
        {"role": "user", "content": user_message},
    ]
    trace: list[TraceStep] = []
    final_text = ""

    for _ in range(max_turns):
        response = client.messages.create(
            model=model,
            max_tokens=4096,
            system=system,
            tools=tools,
            messages=messages,
        )

        assistant_blocks: list[dict[str, Any]] = []
        tool_uses: list[tuple[str, str, dict[str, Any]]] = []

        for block in response.content:
            if block.type == "text":
                assistant_blocks.append({"type": "text", "text": block.text})
                trace.append(TraceStep("text", payload=block.text))
                final_text = block.text
                if print_trace:
                    print(block.text, flush=True)
                await _fire_event(on_event,
                                   {"kind": "text", "text": block.text})
            elif block.type == "tool_use":
                assistant_blocks.append({
                    "type": "tool_use",
                    "id": block.id,
                    "name": block.name,
                    "input": block.input or {},
                })
                tool_uses.append((block.id, block.name, dict(block.input or {})))

        messages.append({"role": "assistant", "content": assistant_blocks})

        if response.stop_reason != "tool_use" or not tool_uses:
            break

        tool_results: list[dict[str, Any]] = []
        for tu_id, tu_name, tu_input in tool_uses:
            if print_trace:
                print(f"  -> TOOL CALL  {tu_name}({json.dumps(tu_input)})",
                      flush=True)
            trace.append(TraceStep("tool_use", name=tu_name, payload=tu_input))
            await _fire_event(on_event,
                               {"kind": "tool_use", "name": tu_name,
                                "input": tu_input})
            try:
                result = await call_tool(session, tu_name, tu_input)
            except Exception as exc:  # surface MCP errors back to the model
                result = {"error": str(exc)}
            trace.append(TraceStep("tool_result", name=tu_name, payload=result))
            if print_trace:
                preview = json.dumps(result, default=str)
                if len(preview) > 320:
                    preview = preview[:320] + "..."
                print(f"  <- TOOL RESULT {tu_name}: {preview}", flush=True)
            await _fire_event(on_event,
                               {"kind": "tool_result", "name": tu_name,
                                "result": result})
            tool_results.append({
                "type": "tool_result",
                "tool_use_id": tu_id,
                "content": json.dumps(result, default=str),
            })

        messages.append({"role": "user", "content": tool_results})

    return ReactResult(final_text=final_text, trace=trace)
