"""Example complaint handling agent using all three A2A-T profiles.

Demonstrates how to:
- Handle complaint tasks via Task-T
- Use Negotiation-T for multi-round clarification
- Subscribe to resolution events via Event-T
"""

from a2a_telecom.agent_card import TelecomAgentProfile, build_agent_card
from a2a_telecom.task_t import (
    TelecomTask, TelecomTaskType, NetworkDomain, NetworkLayer,
    CollaborationPattern, serialize_telecom_task, deserialize_telecom_task,
)
from a2a_telecom.negotiation_t import (
    Negotiation, NegotiationType, TargetNegotiation,
    InformationNegotiation, NegotiationManager,
    serialize_negotiation,
)
from a2a_telecom.extension import (
    TASK_T_NL_URI, EVENT_T_NL_URI, NEGOTIATION_T_NL_URI,
    set_extension_metadata, parse_extension_metadata,
)


def build_complaint_agent_card() -> dict:
    profile = TelecomAgentProfile(
        management_domains=[NetworkDomain.RAN, NetworkDomain.CORE],
        network_layer=NetworkLayer.SERVICE,
        vendor="A2A-T Example",
        supported_patterns=[CollaborationPattern.HIERARCHICAL, CollaborationPattern.FEDERATED],
    )
    return build_agent_card(
        {
            "name": "Complaint Handling Agent",
            "description": "Handles customer complaints with multi-round negotiation",
            "version": "1.0.0",
            "skills": [
                {"id": "complaint", "name": "Customer Complaint Resolution",
                 "tags": ["complaint", "customer", "SLA"]},
            ],
        },
        profile,
        extensions={TASK_T_NL_URI, EVENT_T_NL_URI, NEGOTIATION_T_NL_URI},
    )


def request_clarification(task: TelecomTask) -> dict:
    """Initiate target negotiation to clarify complaint scope."""
    neg = Negotiation(
        negotiation_type=NegotiationType.TARGET,
        target_negotiation=TargetNegotiation(
            objective_confirmation="Please clarify the complaint details",
            original_objective=task.task_description,
            objective_recognition="Customer complaint about service quality",
            follow_up_information="Which service is affected? VoLTE, data, or both?",
        ),
    )
    part = {"text": "Please clarify the complaint scope"}
    set_extension_metadata(part, NEGOTIATION_T_NL_URI, serialize_negotiation(neg))
    return part


def request_sla_data() -> dict:
    """Request SLA data via information negotiation."""
    neg = Negotiation(
        negotiation_type=NegotiationType.INFORMATION,
        information_negotiation=InformationNegotiation(
            information_supplement_request="Need SLA parameters for this customer",
            required_information_items=["SLA tier", "Historical compliance", "Penalty thresholds"],
        ),
    )
    part = {"text": "Requesting SLA data for complaint resolution"}
    set_extension_metadata(part, NEGOTIATION_T_NL_URI, serialize_negotiation(neg))
    return part


if __name__ == "__main__":
    import json

    card = build_complaint_agent_card()
    print("=== Agent Card ===")
    print(json.dumps(card, indent=2))

    print("\n=== Handling Complaint ===")
    task = TelecomTask(
        task_description="Customer reports poor voice quality",
        target_type=TelecomTaskType.COMPLAINT_HANDLING,
    )

    print("\n--- Step 1: Request Clarification ---")
    clarification = request_clarification(task)
    print(json.dumps(clarification, indent=2))

    print("\n--- Step 2: Request SLA Data ---")
    sla_request = request_sla_data()
    print(json.dumps(sla_request, indent=2))
