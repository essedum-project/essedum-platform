"""Example energy optimization agent using A2A-T Event-T + Task-T profiles.

Demonstrates how to:
- Subscribe to fault events via Event-T
- Evaluate energy impact when faults cause traffic rerouting
- Send energy optimization tasks via Task-T
"""

from a2a_telecom.agent_card import TelecomAgentProfile, build_agent_card
from a2a_telecom.task_t import (
    TelecomTask, TelecomTaskType, NetworkDomain, NetworkLayer,
    CollaborationPattern, serialize_telecom_task,
)
from a2a_telecom.event_t import (
    EventSubscription, TelecomEventSubject, NotificationCondition,
    AssociatedObject, SubscriptionManager, TelecomEvent,
    match_event, serialize_event_subscription, deserialize_telecom_event,
)
from a2a_telecom.extension import (
    TASK_T_NL_URI, EVENT_T_NL_URI, set_extension_metadata,
)


def build_energy_agent_card() -> dict:
    profile = TelecomAgentProfile(
        management_domains=[NetworkDomain.RAN],
        network_layer=NetworkLayer.NETWORK,
        vendor="A2A-T Example",
        supported_patterns=[CollaborationPattern.EVENT_DRIVEN],
    )
    return build_agent_card(
        {
            "name": "Energy Optimization Agent",
            "description": "Optimizes energy consumption in response to network events",
            "version": "1.0.0",
            "skills": [
                {"id": "energy-opt", "name": "RAN Energy Optimization",
                 "tags": ["energy", "optimization", "RAN"]},
            ],
        },
        profile,
        extensions={TASK_T_NL_URI, EVENT_T_NL_URI},
    )


def create_fault_subscription() -> EventSubscription:
    """Create a subscription to fault events that may enable energy saving."""
    return EventSubscription(
        subscription_instructions="Notify on RAN faults causing traffic rerouting",
        event_subject=TelecomEventSubject.INCIDENT,
        notification_conditions=[
            NotificationCondition(parameter="severity", threshold=">= major"),
        ],
        associated_objects=[
            AssociatedObject(identifier="DUB-RAN-*", object_type="cell_site", domain=NetworkDomain.RAN),
        ],
    )


def handle_fault_event(event: TelecomEvent) -> dict | None:
    """Evaluate a fault event and create energy optimization task if applicable."""
    # Check if fault causes underloaded cells (simplified logic)
    if event.event_data and event.event_data.get("trafficRerouted"):
        task = TelecomTask(
            task_description=f"Enable sleep mode on affected cell during fault repair",
            target_type=TelecomTaskType.ENERGY_EFFICIENCY,
        )
        part = {"text": "Energy optimization triggered by fault event"}
        set_extension_metadata(part, TASK_T_NL_URI, serialize_telecom_task(task))
        return part
    return None


if __name__ == "__main__":
    import json

    card = build_energy_agent_card()
    print("=== Agent Card ===")
    print(json.dumps(card, indent=2))

    print("\n=== Fault Subscription ===")
    sub = create_fault_subscription()
    print(json.dumps(serialize_event_subscription(sub), indent=2))

    print("\n=== Handling Fault Event ===")
    event = TelecomEvent(
        event_id="EVT-001",
        subject=TelecomEventSubject.INCIDENT,
        summary="Major fault on DUB-RAN-042",
        severity="major",
        event_data={"trafficRerouted": True},
    )
    result = handle_fault_event(event)
    if result:
        print(json.dumps(result, indent=2))
