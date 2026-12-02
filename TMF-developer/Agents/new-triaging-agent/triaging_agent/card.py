"""Agent Card builders for the Network Triaging Agent.

Two flavours:

  * `build_registration_payload()` produces the exact `{agent_card,
    fabric_profile}` body the dummy supervisor (proxy_flow/agent.py)
    POSTs to the Adapter at `/register`. Bytes-identical so the Adapter,
    Agent Fabric stub, and downstream services see no diff.

  * `build_a2a_agent_card()` produces an A2A `/.well-known/agent.json`
    document - the same standard card with A2A-T Task-T NL extension
    declared, kept for the standalone demo path.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

# Make the A2A-T python package (`a2a_telecom`) importable. Search order:
#   1. A2AT_PYTHON_PATH env var
#   2. ./vendor/ next to this agent (used inside the deployed Docker image)
#   3. ../../A2A-T/src/python (original in-repo dev layout)
_AGENT_ROOT = Path(__file__).resolve().parents[1]
_A2AT_CANDIDATES = [
    Path(p) for p in [os.environ.get("A2AT_PYTHON_PATH")] if p
] + [
    _AGENT_ROOT / "vendor",
    Path(__file__).resolve().parents[2] / "A2A-T" / "src" / "python",
]
for _A2AT_PY in _A2AT_CANDIDATES:
    if (_A2AT_PY / "a2a_telecom").is_dir():
        if str(_A2AT_PY) not in sys.path:
            sys.path.insert(0, str(_A2AT_PY))
        break

from a2a_telecom.agent_card import TelecomAgentProfile, build_agent_card  # noqa: E402
from a2a_telecom.extension import TASK_T_NL_URI  # noqa: E402
from a2a_telecom.task_t import (  # noqa: E402
    CollaborationPattern,
    NetworkDomain,
    NetworkLayer,
)


# Address other services use to reach this agent. Set it in .env for a real
# deployment; the default only keeps the container booting.
PUBLIC_AGENT_URL = os.environ.get("PUBLIC_AGENT_URL", "http://localhost:8080").rstrip("/")


def build_registration_payload() -> dict[str, Any]:
    """Bytes-identical to proxy_flow/agent.py:107-182 - the body POSTed to
    the Adapter at /register. Do not change without coordinating with the
    Adapter and Agent Fabric teams.
    """
    agent_card = {
        "name": "Infosys Network Triaging Agent",
        "description": (
            "Supervisor agent for IP/MPLS network triaging, root-cause "
            "analysis, and remediation. Receives A2A-T investigation "
            "requests, orchestrates internal RCA and Remediation sub-agents, "
            "and returns resolution responses with KPI recovery evidence."
        ),
        "version": "1.0.0",
        "provider": {
            "organization": "infosys",
            "url": "https://www.infosys.com",
        },
        "skills": [
            {
                "id": "ip-network-triage",
                "name": "IP Network Triage",
                "description": (
                    "Topology traversal, telemetry interrogation, and "
                    "anomaly localisation across IP/MPLS backbone"
                ),
                "tags": ["ip", "mpls", "triage", "fault-management"],
            },
            {
                "id": "rca-remediation",
                "name": "RCA and Remediation",
                "description": (
                    "Multi-stream evidence fusion (KPI anomaly + syslog + "
                    "alarms) with automated MPLS-TE reroute remediation "
                    "under pre-approved playbooks"
                ),
                "tags": ["rca", "remediation", "mpls-te", "netconf"],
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
            "agentKind": "AGENT_KIND_UTILITY_BASED",
            "operationalState": "AGENT_OPERATIONAL_STATE_ACTIVE",
            "functionalScenario": "FUNCTIONAL_SCENARIO_FAULT_MANAGEMENT",
            "deployment": {
                "domain": "NETWORK_DOMAIN_IP",
                "layer": "NETWORK_LAYER_NETWORK",
                "region": "us-central1",
                "scope": "fabric",
                "url": PUBLIC_AGENT_URL,
            },
            "goals": [
                {
                    "goalId": "goal-mttr",
                    "description": (
                        "Reduce mean time to repair on IP backbone fault "
                        "scenarios"
                    ),
                    "targetState": (
                        "MTTR <= 30 minutes for IP-congestion class faults"
                    ),
                    "state": "GOAL_STATE_ACTIVE",
                    "priority": 1,
                }
            ],
        },
    }


def build_a2a_agent_card() -> dict[str, Any]:
    """Standard A2A `/.well-known/agent.json` document with A2A-T Task-T NL
    extension declared. Used by the standalone demo path."""
    profile = TelecomAgentProfile(
        management_domains=[NetworkDomain.IP, NetworkDomain.TRANSPORT],
        network_layer=NetworkLayer.NETWORK,
        vendor="Infosys Catalyst Agent Fabric",
        supported_patterns=[CollaborationPattern.HIERARCHICAL],
        etom_processes=["Service Problem Management", "Resource Trouble Management"],
    )
    return build_agent_card(
        {
            "name": "Infosys Network Triaging Agent",
            "description": (
                "Supervisor agent for IP/MPLS service degradation incidents. "
                "Orchestrates RCA and Remediation sub-agents, traverses "
                "topology, pulls gNMI telemetry, correlates alarms, and "
                "returns an A2A-T Task-T response with root cause + "
                "remediation summary."
            ),
            "version": "1.0.0",
            "url": PUBLIC_AGENT_URL,
            "skills": [
                {"id": "investigate-service-degradation",
                 "name": "Investigate Service Degradation",
                 "description": ("Diagnose IP/MPLS-layer service degradation, "
                                  "identify root cause, dispatch remediation."),
                 "tags": ["IP", "MPLS", "congestion", "RCA", "remediation"]},
            ],
        },
        profile,
        extensions={TASK_T_NL_URI},
    )


# Backwards-compat alias used elsewhere in the codebase.
build_triaging_agent_card = build_a2a_agent_card
