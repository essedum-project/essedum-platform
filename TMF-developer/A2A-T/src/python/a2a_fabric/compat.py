"""Optional agent-api compatibility shim.

Translates incoming agent-api REST calls to A2A + Fabric-T operations.
This is a transitional layer — use only during migration.

DEPRECATED: This module will be removed in a future version.
"""

from __future__ import annotations

import warnings
from typing import Any

from a2a_fabric.server import FabricServer, FABRIC_REGISTRY_URI, FABRIC_CATALOG_URI


def _deprecation_warning(endpoint: str) -> None:
    warnings.warn(
        f"agent-api endpoint '{endpoint}' is deprecated. "
        "Migrate to A2A + Fabric-T.",
        DeprecationWarning,
        stacklevel=3,
    )


class AgentAPICompat:
    """Translates agent-api REST calls to Fabric-T operations.

    This shim accepts the original agent-api request format and
    converts it to A2A + Fabric-T internally.
    """

    def __init__(self, server: FabricServer) -> None:
        self._server = server

    def put_agents(self, body: dict[str, Any]) -> dict[str, Any]:
        """Translate ``PUT /agents`` → Fabric REGISTER."""
        _deprecation_warning("PUT /agents")
        headers = {"A2A-Extensions": FABRIC_REGISTRY_URI}
        message = {
            "parts": [{
                "data": body,
                "metadata": {
                    FABRIC_REGISTRY_URI: {"operationType": "REGISTER"},
                },
            }],
        }
        return self._server.handle_message(headers, message)

    def post_agents(self, body: dict[str, Any]) -> dict[str, Any]:
        """Translate ``POST /agents`` (filter) → Fabric DISCOVER."""
        _deprecation_warning("POST /agents")
        headers = {"A2A-Extensions": FABRIC_REGISTRY_URI}
        message = {
            "parts": [{
                "data": body,
                "metadata": {
                    FABRIC_REGISTRY_URI: {"operationType": "DISCOVER"},
                },
            }],
        }
        return self._server.handle_message(headers, message)

    def delete_agents(self, agent_id: str) -> dict[str, Any]:
        """Translate ``DELETE /agents/{id}`` → Fabric DEREGISTER."""
        _deprecation_warning("DELETE /agents/{id}")
        headers = {"A2A-Extensions": FABRIC_REGISTRY_URI}
        message = {
            "parts": [{
                "data": {"agentId": agent_id},
                "metadata": {
                    FABRIC_REGISTRY_URI: {
                        "operationType": "DEREGISTER",
                        "agentId": agent_id,
                    },
                },
            }],
        }
        return self._server.handle_message(headers, message)

    def put_resources(self, body: dict[str, Any]) -> dict[str, Any]:
        """Translate ``PUT /resources`` → Fabric catalog ADD_RESOURCE."""
        _deprecation_warning("PUT /resources")
        headers = {"A2A-Extensions": FABRIC_CATALOG_URI}
        message = {
            "parts": [{
                "data": body,
                "metadata": {
                    FABRIC_CATALOG_URI: {"operationType": "ADD_RESOURCE"},
                },
            }],
        }
        return self._server.handle_message(headers, message)

    def put_tools(self, body: dict[str, Any]) -> dict[str, Any]:
        """Translate ``PUT /tools`` → Fabric catalog ADD_TOOL."""
        _deprecation_warning("PUT /tools")
        headers = {"A2A-Extensions": FABRIC_CATALOG_URI}
        message = {
            "parts": [{
                "data": body,
                "metadata": {
                    FABRIC_CATALOG_URI: {"operationType": "ADD_TOOL"},
                },
            }],
        }
        return self._server.handle_message(headers, message)
