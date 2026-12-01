"""Fabric-aware A2A client library.

Provides high-level methods for agent registration, discovery,
and Fabric-T communication patterns (escalation, debate, report).
"""

from __future__ import annotations

from typing import Any

from a2a_telecom.extension import (
    TASK_T_NL_URI, EVENT_T_NL_URI, NEGOTIATION_T_NL_URI,
    set_extension_metadata, build_extensions_header,
)
from a2a_telecom.task_t import TelecomTask, serialize_telecom_task
from a2a_telecom.event_t import EventSubscription, serialize_event_subscription
from a2a_telecom.negotiation_t import Negotiation, serialize_negotiation

from a2a_fabric.server import FABRIC_REGISTRY_URI, FABRIC_CATALOG_URI


class FabricClient:
    """Client for interacting with a Fabric A2A server."""

    def __init__(self, fabric_url: str = "") -> None:
        self._fabric_url = fabric_url
        self._fabric_config: dict[str, Any] | None = None

    # --- Registration ---

    def build_register_message(
        self, agent_data: dict[str, Any],
    ) -> tuple[dict[str, str], dict[str, Any]]:
        """Build a REGISTER operation message.

        Returns (headers, message) tuple ready to send.
        """
        headers = {
            "A2A-Extensions": FABRIC_REGISTRY_URI,
            "Content-Type": "application/json",
        }
        message = {
            "messageId": "msg-register",
            "role": "ROLE_USER",
            "parts": [{
                "data": agent_data,
                "metadata": {
                    FABRIC_REGISTRY_URI: {"operationType": "REGISTER"},
                },
            }],
            "extensions": [FABRIC_REGISTRY_URI],
        }
        return headers, message

    def build_deregister_message(
        self, agent_id: str,
    ) -> tuple[dict[str, str], dict[str, Any]]:
        """Build a DEREGISTER operation message."""
        headers = {"A2A-Extensions": FABRIC_REGISTRY_URI}
        message = {
            "messageId": "msg-deregister",
            "role": "ROLE_USER",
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
        return headers, message

    def build_discover_message(
        self, filters: dict[str, Any],
    ) -> tuple[dict[str, str], dict[str, Any]]:
        """Build a DISCOVER operation message."""
        headers = {"A2A-Extensions": FABRIC_REGISTRY_URI}
        message = {
            "messageId": "msg-discover",
            "role": "ROLE_USER",
            "parts": [{
                "data": filters,
                "metadata": {
                    FABRIC_REGISTRY_URI: {"operationType": "DISCOVER"},
                },
            }],
        }
        return headers, message

    # --- A2A-T Communication Helpers ---

    def build_task_message(
        self, task: TelecomTask,
    ) -> tuple[dict[str, str], dict[str, Any]]:
        """Build a Task-T extended SendMessage."""
        headers = {
            "A2A-Extensions": build_extensions_header({TASK_T_NL_URI}),
        }
        part = {"text": task.task_description}
        set_extension_metadata(part, TASK_T_NL_URI, serialize_telecom_task(task))
        message = {
            "messageId": "msg-task",
            "role": "ROLE_USER",
            "parts": [part],
            "extensions": [TASK_T_NL_URI],
        }
        return headers, message

    def build_negotiation_message(
        self, negotiation: Negotiation,
    ) -> tuple[dict[str, str], dict[str, Any]]:
        """Build a Negotiation-T extended SendMessage."""
        headers = {
            "A2A-Extensions": build_extensions_header({NEGOTIATION_T_NL_URI}),
        }
        part = {"text": "Negotiation request"}
        set_extension_metadata(part, NEGOTIATION_T_NL_URI, serialize_negotiation(negotiation))
        message = {
            "messageId": "msg-negotiation",
            "role": "ROLE_USER",
            "parts": [part],
            "extensions": [NEGOTIATION_T_NL_URI],
        }
        return headers, message

    def build_event_subscription_message(
        self, subscription: EventSubscription,
    ) -> tuple[dict[str, str], dict[str, Any]]:
        """Build an Event-T subscription SendMessage."""
        headers = {
            "A2A-Extensions": build_extensions_header({EVENT_T_NL_URI}),
        }
        part = {"text": subscription.subscription_instructions}
        set_extension_metadata(part, EVENT_T_NL_URI, serialize_event_subscription(subscription))
        message = {
            "messageId": "msg-subscribe",
            "role": "ROLE_USER",
            "parts": [part],
            "extensions": [EVENT_T_NL_URI],
        }
        return headers, message


# --- Communication Pattern Helpers (#58) ---

def build_escalation_message(
    reason: str,
    severity: str,
    target_level: str,
    original_task_id: str = "",
) -> dict[str, Any]:
    """Build an escalation metadata payload."""
    return {
        "reason": reason,
        "severity": severity,
        "targetLevel": target_level,
        "originalTaskId": original_task_id,
    }


def build_debate_message(
    topic: str,
    participant_agents: list[str],
    rules: str = "",
    max_rounds: int = 3,
) -> dict[str, Any]:
    """Build a debate metadata payload."""
    return {
        "topic": topic,
        "participantAgents": participant_agents,
        "rules": rules,
        "currentRound": 1,
        "maxRounds": max_rounds,
    }


def build_report_message(
    report_type: str,
    summary: str,
    callback_task_id: str = "",
    completion_status: str = "completed",
) -> dict[str, Any]:
    """Build a report/callback metadata payload."""
    return {
        "reportType": report_type,
        "summary": summary,
        "callbackTaskId": callback_task_id,
        "completionStatus": completion_status,
    }
