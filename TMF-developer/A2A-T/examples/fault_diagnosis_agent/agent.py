"""Example fault diagnosis agent using A2A-T Task-T profile.

Demonstrates how to:
- Configure an Agent Card with A2A-T extensions
- Parse incoming Task-T metadata
- Route tasks by telecom task type
- Return diagnosis results with telecom metadata
"""

from a2a_telecom.agent_card import TelecomAgentProfile, build_agent_card
from a2a_telecom.task_t import (
    TelecomTask, TelecomTaskType, NetworkDomain, NetworkLayer,
    CollaborationPattern, InteractionMode,
    serialize_telecom_task, deserialize_telecom_task,
    validate_telecom_task, route_by_task_type,
)
from a2a_telecom.extension import (
    TASK_T_NL_URI, set_extension_metadata, parse_extension_metadata,
    get_active_extensions,
)
from a2a_telecom.prompt import load_template, resolve_variables, render_to_markdown


def build_fault_agent_card() -> dict:
    """Build the Agent Card for this fault diagnosis agent."""
    profile = TelecomAgentProfile(
        management_domains=[NetworkDomain.RAN],
        network_layer=NetworkLayer.NETWORK,
        vendor="A2A-T Example",
        supported_patterns=[CollaborationPattern.HIERARCHICAL],
    )
    return build_agent_card(
        {
            "name": "Fault Diagnosis Agent",
            "description": "Diagnoses faults in the RAN domain",
            "version": "1.0.0",
            "skills": [
                {
                    "id": "fault-diagnosis",
                    "name": "RAN Fault Diagnosis",
                    "description": "Root cause analysis for RAN faults",
                    "tags": ["fault", "diagnosis", "RAN"],
                },
            ],
        },
        profile,
        extensions={TASK_T_NL_URI},
    )


def handle_task(message_part: dict) -> dict:
    """Handle an incoming A2A message part with Task-T metadata."""
    task_data = parse_extension_metadata(message_part, TASK_T_NL_URI)
    if not task_data:
        return {"text": "No Task-T metadata found"}

    task = deserialize_telecom_task(task_data)
    validate_telecom_task(task)

    handler = route_by_task_type(task)
    if handler == "fault_management":
        return diagnose_fault(task)
    return {"text": f"Unsupported task type: {task.target_type}"}


def diagnose_fault(task: TelecomTask) -> dict:
    """Perform fault diagnosis (simplified example)."""
    # In a real agent, this would invoke ML models, query network data, etc.
    target_id = task.target_object.identifier if task.target_object else "unknown"

    result = TelecomTask(
        task_description=f"Diagnosis complete for {target_id}: simulated root cause identified",
        target_type=TelecomTaskType.FAULT_MANAGEMENT,
        interaction_mode=InteractionMode.NATURAL_LANGUAGE,
    )

    part = {"text": f"Root cause analysis for {target_id}: hardware fault detected"}
    set_extension_metadata(part, TASK_T_NL_URI, serialize_telecom_task(result))
    return part


if __name__ == "__main__":
    import json

    # Print Agent Card
    card = build_fault_agent_card()
    print("=== Agent Card ===")
    print(json.dumps(card, indent=2))

    # Simulate handling a task
    print("\n=== Handling Task ===")
    incoming = {"text": "Diagnose fault on DUB-RAN-042"}
    task = TelecomTask(
        task_description="Diagnose fault on cell site DUB-RAN-042",
        target_type=TelecomTaskType.FAULT_MANAGEMENT,
        target_object={"identifier": "INC-001", "objectType": "incident"},
    )
    set_extension_metadata(incoming, TASK_T_NL_URI, serialize_telecom_task(task))

    response = handle_task(incoming)
    print(json.dumps(response, indent=2))
