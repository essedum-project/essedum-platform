"""Agent Card builders for the Infosys IP Fulfillment (Transport) Agent."""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

_TMF_ROOT = Path(__file__).resolve().parents[2]
_A2AT_PY = _TMF_ROOT / "A2A-T" / "src" / "python"
if _A2AT_PY.exists() and str(_A2AT_PY) not in sys.path:
    sys.path.insert(0, str(_A2AT_PY))

from a2a_telecom.agent_card import TelecomAgentProfile, build_agent_card  # noqa: E402
from a2a_telecom.extension import TASK_T_NL_URI  # noqa: E402
from a2a_telecom.task_t import (  # noqa: E402
    CollaborationPattern,
    NetworkDomain,
    NetworkLayer,
)

PUBLIC_AGENT_URL = os.environ.get(
    "TRANSPORT_AGENT_PUBLIC_URL", "https://35-241-11-120.nip.io/ita"
)


def build_registration_payload() -> dict[str, Any]:
    """Body POSTed to the Adapter at /register."""
    agent_card = {
        "name": "Infosys IP Fulfillment Agent",
        "description": (
            "Transport domain agent for HVS3 service fulfilment. Performs "
            "transport service feasibility checks and simulates service "
            "delivery/fulfillment using an LLM-based reasoning engine. "
            "Called twice per fulfilment workflow: once for feasibility "
            "and once for service delivery."
        ),
        "version": "1.0.0",
        "provider": {
            "organization": "infosys",
            "url": "https://www.infosys.com",
        },
        "skills": [
            {
                "id": "transport-feasibility-check",
                "name": "Transport Service Feasibility Check",
                "description": (
                    "Check whether a requested transport service can be "
                    "supported based on availability, path validation, "
                    "and capacity."
                ),
                "tags": ["transport", "feasibility", "capacity", "path-validation"],
            },
            {
                "id": "transport-service-fulfillment",
                "name": "Transport Service Fulfillment",
                "description": (
                    "Confirm transport capacity availability and simulate "
                    "service delivery so the workflow can proceed to "
                    "provisioning. Returns a fulfilled service ID."
                ),
                "tags": ["transport", "fulfillment", "service-delivery",
                         "provisioning"],
            },
        ],
        "supported_interfaces": [{
            "url": PUBLIC_AGENT_URL,
            "protocol_binding": "HTTP+JSON",
            "protocol_version": "1.0",
        }],
        "capabilities": {
            "streaming": True,
            "push_notifications": False,
            "extended_agent_card": False,
        },
        "default_input_modes": ["application/json", "text/plain"],
        "default_output_modes": ["application/json", "text/event-stream"],
    }
    return {
        "agent_card": agent_card,
        "fabric_profile": {
            "agentKind": "AGENT_KIND_MODEL_BASED",
            "operationalState": "AGENT_OPERATIONAL_STATE_ACTIVE",
            "functionalScenario": "FUNCTIONAL_SCENARIO_SERVICE_PROVISIONING",
            "deployment": {
                "domain": "NETWORK_DOMAIN_TRANSPORT",
                "layer": "NETWORK_LAYER_NETWORK",
                "region": "us-central1",
                "scope": "fabric",
                "url": PUBLIC_AGENT_URL,
            },
            "goals": [
                {
                    "goalId": "goal-transport-fulfillment",
                    "description": (
                        "Validate transport feasibility and simulate service "
                        "delivery for IP fulfilment workflows"
                    ),
                    "targetState": (
                        "Feasibility and fulfilment responses returned within "
                        "SLA for all HVS3 service orders"
                    ),
                    "state": "GOAL_STATE_ACTIVE",
                    "priority": 1,
                }
            ],
        },
    }


def build_a2a_agent_card() -> dict[str, Any]:
    """Standard A2A /.well-known/agent.json with A2A-T Task-T NL extension."""
    profile = TelecomAgentProfile(
        management_domains=[NetworkDomain.TRANSPORT],
        network_layer=NetworkLayer.NETWORK,
        vendor="Infosys Catalyst Agent Fabric",
        supported_patterns=[CollaborationPattern.HIERARCHICAL],
        etom_processes=["Service Provisioning", "Resource Provisioning"],
    )
    return build_agent_card(
        {
            "name": "Infosys IP Fulfillment Agent",
            "description": (
                "Transport domain agent for HVS3 service fulfilment. Handles "
                "SERVICE_FEASIBILITY and SERVICE_DELIVERY task types."
            ),
            "version": "1.0.0",
            "url": PUBLIC_AGENT_URL,
            "skills": [
                {
                    "id": "transport-feasibility-check",
                    "name": "Transport Service Feasibility Check",
                    "description": (
                        "Validate transport path, capacity, and availability "
                        "for a requested service."
                    ),
                    "tags": ["transport", "feasibility", "SERVICE_FEASIBILITY"],
                },
                {
                    "id": "transport-service-fulfillment",
                    "name": "Transport Service Fulfillment",
                    "description": (
                        "Simulate transport service delivery and return a "
                        "fulfilled service ID."
                    ),
                    "tags": ["transport", "fulfillment", "SERVICE_DELIVERY"],
                },
            ],
        },
        profile,
        extensions={TASK_T_NL_URI},
    )
