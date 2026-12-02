"""Fabric A2A server implementation.

Routes A2A SendMessage requests with Fabric-T extension metadata to
the appropriate handler (registry, catalog, or profile).
"""

from __future__ import annotations

from typing import Any

from a2a_telecom.extension import get_active_extensions, parse_extension_metadata

from a2a_fabric.registry import AgentRegistry
from a2a_fabric.catalog import FabricCatalog
from a2a_fabric.broker import BrokerInterface, InMemoryBroker, publish_agent_event, ALL_FABRIC_TOPICS

# Fabric-T extension URIs
FABRIC_REGISTRY_URI = "https://github.com/a2a-t/extensions-telecom/fabric-t/registry/v1"
FABRIC_CATALOG_URI = "https://github.com/a2a-t/extensions-telecom/fabric-t/catalog/v1"
FABRIC_PROFILE_URI = "https://github.com/a2a-t/extensions-telecom/fabric-t/profile/v1"

FABRIC_URIS = frozenset({FABRIC_REGISTRY_URI, FABRIC_CATALOG_URI, FABRIC_PROFILE_URI})


class FabricServer:
    """Fabric A2A server that handles Fabric-T extension operations."""

    def __init__(self, broker: BrokerInterface | None = None) -> None:
        self.registry = AgentRegistry()
        self.catalog = FabricCatalog()
        self.broker = broker or InMemoryBroker()

    def handle_message(
        self,
        headers: dict[str, str],
        message: dict[str, Any],
    ) -> dict[str, Any]:
        """Handle an incoming A2A SendMessage with Fabric-T metadata.

        Routes to registry or catalog handler based on extension URI and
        operation type.
        """
        active = get_active_extensions(headers)
        # Also check for Fabric-specific URIs not in A2A-T set
        raw_header = ""
        for k, v in headers.items():
            if k.lower() == "a2a-extensions":
                raw_header = v
        fabric_active = {
            u.strip() for u in raw_header.split(",") if u.strip()
        } & FABRIC_URIS

        parts = message.get("parts", [])
        if not parts:
            return self._error("No message parts")

        part = parts[0]

        # Route by Fabric-T URI
        if FABRIC_REGISTRY_URI in fabric_active:
            return self._handle_registry(part)
        elif FABRIC_CATALOG_URI in fabric_active:
            return self._handle_catalog(part)
        else:
            return self._error("No recognized Fabric-T extension in request")

    def _handle_registry(self, part: dict[str, Any]) -> dict[str, Any]:
        """Handle registry operations (REGISTER, DISCOVER, etc.)."""
        metadata = part.get("metadata", {}).get(FABRIC_REGISTRY_URI, {})
        op_type = metadata.get("operationType", "")

        if op_type == "REGISTER":
            data = part.get("data", {})
            agent_id = self.registry.register(
                agent_card=data,
                fabric_profile=data,
            )
            # Broadcast registration event
            publish_agent_event(self.broker, "REGISTER", {
                "agentId": agent_id,
                "name": data.get("name", ""),
            })
            fabric_config = {
                "fabricId": "fabric-001",
                "brokerProtocol": "BROKER_PROTOCOL_KAFKA",
                "brokerTopics": [
                    {"label": t, "name": t.split(".")[-1].capitalize()}
                    for t in ALL_FABRIC_TOPICS
                ],
            }
            return {
                "task": {
                    "id": f"task-reg-{agent_id[:8]}",
                    "status": {"state": "TASK_STATE_COMPLETED"},
                    "artifacts": [{"parts": [{"data": {
                        "agentId": agent_id,
                        "fabricConfig": fabric_config,
                    }}]}],
                }
            }

        elif op_type == "DISCOVER":
            filters = part.get("data", {})
            results = self.registry.discover(filters)
            return {
                "task": {
                    "id": "task-discover",
                    "status": {"state": "TASK_STATE_COMPLETED"},
                    "artifacts": [{"parts": [{"data": {
                        "agents": [
                            {"agentId": a.agent_id, **a.agent_card}
                            for a in results
                        ],
                        "totalSize": len(results),
                    }}]}],
                }
            }

        elif op_type == "DEREGISTER":
            agent_id = metadata.get("agentId", "") or part.get("data", {}).get("agentId", "")
            self.registry.deregister(agent_id)
            publish_agent_event(self.broker, "DEREGISTER", {"agentId": agent_id})
            return {
                "task": {
                    "id": f"task-dereg-{agent_id[:8]}",
                    "status": {"state": "TASK_STATE_COMPLETED"},
                }
            }

        elif op_type == "STATUS_QUERY":
            agent_id = metadata.get("agentId", "")
            status = self.registry.get_status(agent_id)
            return {
                "task": {
                    "id": f"task-status-{agent_id[:8]}",
                    "status": {"state": "TASK_STATE_COMPLETED"},
                    "artifacts": [{"parts": [{"data": {
                        "agentId": agent_id,
                        "operationalState": status,
                    }}]}],
                }
            }

        return self._error(f"Unknown registry operation: {op_type}")

    def _handle_catalog(self, part: dict[str, Any]) -> dict[str, Any]:
        """Handle catalog operations."""
        metadata = part.get("metadata", {}).get(FABRIC_CATALOG_URI, {})
        op_type = metadata.get("operationType", "")
        data = part.get("data", {})

        if op_type == "ADD_RESOURCE":
            rid = self.catalog.add_resource(data)
            return self._completed({"resourceId": rid})
        elif op_type == "LIST_RESOURCES":
            return self._completed({"resources": self.catalog.list_resources()})
        elif op_type == "ADD_TOOL":
            tid = self.catalog.add_tool(data)
            return self._completed({"toolId": tid})
        elif op_type == "LIST_TOOLS":
            return self._completed({"tools": self.catalog.list_tools()})
        elif op_type == "ADD_LLM":
            mid = self.catalog.add_llm(data)
            return self._completed({"modelId": mid})
        elif op_type == "LIST_LLMS":
            return self._completed({"llms": self.catalog.list_llms()})

        return self._error(f"Unknown catalog operation: {op_type}")

    def _completed(self, data: dict[str, Any]) -> dict[str, Any]:
        return {
            "task": {
                "id": "task-catalog",
                "status": {"state": "TASK_STATE_COMPLETED"},
                "artifacts": [{"parts": [{"data": data}]}],
            }
        }

    def _error(self, message: str) -> dict[str, Any]:
        return {
            "error": {
                "code": 400,
                "status": "INVALID_ARGUMENT",
                "message": message,
            }
        }
