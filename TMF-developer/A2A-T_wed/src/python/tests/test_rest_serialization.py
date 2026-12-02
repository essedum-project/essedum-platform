"""REST JSON serialization and interoperability tests (#83, #84, #85).

Validates that ProtoJSON conventions are followed and that standard
A2A clients work without extension awareness.
"""

import pytest
from a2a_telecom.task_t import (
    TelecomTask, TelecomTaskType, TargetObject, EnvironmentalInfo,
    TaskConstraints, TaskPriority, ExpectedOutput, InteractionMode,
    NetworkDomain, NetworkLayer,
    serialize_telecom_task, deserialize_telecom_task,
)
from a2a_telecom.event_t import (
    EventSubscription, TelecomEventSubject, NotificationCondition,
    AssociatedObject, serialize_event_subscription,
)
from a2a_telecom.negotiation_t import (
    Negotiation, NegotiationType, TargetNegotiation,
    serialize_negotiation,
)
from a2a_telecom.extension import (
    TASK_T_NL_URI, get_active_extensions, set_extension_metadata,
    parse_extension_metadata,
)


class TestProtoJsonConventions:
    """Verify wire format matches REST_IMPLEMENTATION_PLAN.md Section 5."""

    def test_field_names_are_camel_case(self):
        task = TelecomTask(
            task_description="test",
            target_type=TelecomTaskType.FAULT_MANAGEMENT,
            target_object=TargetObject(identifier="INC-001", object_type="incident"),
            environmental_info=EnvironmentalInfo(event_time="2026-04-02T10:15:00Z"),
            constraints=TaskConstraints(priority=TaskPriority.HIGH, time_limit="PT2H"),
            expected_output=ExpectedOutput(format_description="report"),
            interaction_mode=InteractionMode.NATURAL_LANGUAGE,
        )
        data = serialize_telecom_task(task)

        # All keys should be camelCase
        assert "taskDescription" in data
        assert "targetType" in data
        assert "targetObject" in data
        assert "environmentalInfo" in data
        assert "interactionMode" in data
        # No snake_case keys
        for key in data:
            assert "_" not in key, f"Found snake_case key: {key}"

    def test_enum_values_are_screaming_snake_case(self):
        task = TelecomTask(
            task_description="test",
            target_type=TelecomTaskType.FAULT_MANAGEMENT,
            constraints=TaskConstraints(priority=TaskPriority.HIGH),
            interaction_mode=InteractionMode.NATURAL_LANGUAGE,
        )
        data = serialize_telecom_task(task)
        assert data["targetType"] == "TELECOM_TASK_TYPE_FAULT_MANAGEMENT"
        assert data["constraints"]["priority"] == "TASK_PRIORITY_HIGH"
        assert data["interactionMode"] == "INTERACTION_MODE_NATURAL_LANGUAGE"

    def test_unset_optional_fields_omitted(self):
        task = TelecomTask(task_description="minimal")
        data = serialize_telecom_task(task)
        assert "targetObject" not in data
        assert "environmentalInfo" not in data
        assert "constraints" not in data

    def test_default_enum_omitted(self):
        task = TelecomTask(task_description="test")
        data = serialize_telecom_task(task)
        assert "targetType" not in data  # UNSPECIFIED is default, should be omitted

    def test_wire_format_example_section_2_2(self):
        """Validate the Task-T wire format from REST plan Section 2.2."""
        wire = {
            "taskDescription": "Diagnose fault on cell site DUB-RAN-042",
            "targetType": "TELECOM_TASK_TYPE_FAULT_MANAGEMENT",
            "targetObject": {
                "identifier": "INC-2026-001234",
                "objectType": "incident",
                "description": "Cell site DUB-RAN-042 reporting degraded signal",
            },
            "environmentalInfo": {
                "eventTime": "2026-04-02T10:15:00Z",
                "location": "Dublin, Ireland",
                "domains": ["NETWORK_DOMAIN_RAN"],
                "networkLayer": "NETWORK_LAYER_NETWORK",
            },
            "constraints": {
                "priority": "TASK_PRIORITY_HIGH",
                "timeLimit": "PT2H",
            },
            "expectedOutput": {
                "formatDescription": "Root cause analysis with repair recommendations",
            },
            "interactionMode": "INTERACTION_MODE_NATURAL_LANGUAGE",
        }
        task = deserialize_telecom_task(wire)
        assert task.task_description == "Diagnose fault on cell site DUB-RAN-042"
        assert task.target_type == TelecomTaskType.FAULT_MANAGEMENT
        assert task.target_object.identifier == "INC-2026-001234"
        assert task.environmental_info.domains == [NetworkDomain.RAN]
        assert task.constraints.priority == TaskPriority.HIGH


class TestRESTInteroperability:
    """Verify standard A2A clients work without extension awareness (#85)."""

    def test_no_extension_header_no_metadata(self):
        headers = {"Content-Type": "application/json"}
        active = get_active_extensions(headers)
        assert active == set()

    def test_part_without_metadata_works(self):
        part = {"text": "Standard A2A message without extensions"}
        result = parse_extension_metadata(part, TASK_T_NL_URI)
        assert result is None

    def test_extension_metadata_ignored_by_unaware_client(self):
        """A standard client can safely ignore metadata keys it doesn't understand."""
        part = {
            "text": "Message with extension metadata",
            "metadata": {
                TASK_T_NL_URI: {"taskDescription": "test"},
                "some-other-key": {"data": "value"},
            },
        }
        # Standard client only reads "text", ignores metadata
        assert part["text"] == "Message with extension metadata"
        # Extension-aware client reads metadata
        task_data = parse_extension_metadata(part, TASK_T_NL_URI)
        assert task_data is not None
