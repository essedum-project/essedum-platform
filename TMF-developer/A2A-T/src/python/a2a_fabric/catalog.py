"""Resource, tool, and LLM catalog for the Fabric.

Manages shared resources, tools, and LLM endpoints available to
agents in the Fabric.
"""

from __future__ import annotations

import uuid
from typing import Any


class FabricCatalog:
    """Manages Fabric-level resources, tools, and LLM locators."""

    def __init__(self) -> None:
        self._resources: dict[str, dict[str, Any]] = {}
        self._tools: dict[str, dict[str, Any]] = {}
        self._llms: dict[str, dict[str, Any]] = {}

    # --- Resources ---

    def add_resource(self, resource: dict[str, Any]) -> str:
        """Add a resource to the catalog. Returns resource ID."""
        rid = resource.get("resource_id") or str(uuid.uuid4())
        resource["resource_id"] = rid
        self._resources[rid] = resource
        return rid

    def list_resources(self) -> list[dict[str, Any]]:
        """List all resources."""
        return list(self._resources.values())

    def get_resource(self, resource_id: str) -> dict[str, Any] | None:
        """Get a resource by ID."""
        return self._resources.get(resource_id)

    def remove_resource(self, resource_id: str) -> None:
        """Remove a resource from the catalog."""
        if resource_id not in self._resources:
            raise KeyError(f"Resource {resource_id} not found")
        del self._resources[resource_id]

    # --- Tools ---

    def add_tool(self, tool: dict[str, Any]) -> str:
        """Add a tool to the catalog. Returns tool ID."""
        tid = tool.get("tool_id") or str(uuid.uuid4())
        tool["tool_id"] = tid
        self._tools[tid] = tool
        return tid

    def list_tools(self) -> list[dict[str, Any]]:
        """List all tools."""
        return list(self._tools.values())

    def get_tool(self, tool_id: str) -> dict[str, Any] | None:
        """Get a tool by ID."""
        return self._tools.get(tool_id)

    def remove_tool(self, tool_id: str) -> None:
        """Remove a tool from the catalog."""
        if tool_id not in self._tools:
            raise KeyError(f"Tool {tool_id} not found")
        del self._tools[tool_id]

    # --- LLMs ---

    def add_llm(self, locator: dict[str, Any]) -> str:
        """Add an LLM locator. Returns model ID."""
        mid = locator.get("model_id") or str(uuid.uuid4())
        locator["model_id"] = mid
        self._llms[mid] = locator
        return mid

    def list_llms(self) -> list[dict[str, Any]]:
        """List all LLM locators."""
        return list(self._llms.values())

    def get_llm(self, model_id: str) -> dict[str, Any] | None:
        """Get an LLM locator by ID."""
        return self._llms.get(model_id)

    def remove_llm(self, model_id: str) -> None:
        """Remove an LLM locator."""
        if model_id not in self._llms:
            raise KeyError(f"LLM {model_id} not found")
        del self._llms[model_id]
