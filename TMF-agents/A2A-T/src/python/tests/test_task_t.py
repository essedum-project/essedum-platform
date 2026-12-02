"""Unit tests for the Task-T profile handler."""

import pytest

from a2a_telecom.task_t import (
    TelecomTask, TelecomTaskType, TargetObject, EnvironmentalInfo,
    TaskConstraints, TaskPriority, ExpectedOutput, InteractionMode,
    NetworkDomain, NetworkLayer,
    serialize_telecom_task, deserialize_telecom_task,
    validate_telecom_task, TaskValidationError, route_by_task_type,
)
from a2a_telecom.extension import TASK_T_NL_URI, set_extension_metadata, parse_extension_metadata


# ---------------------------------------------------------------------------
# Serialization round-trip
# ---------------------------------------------------------------------------

class TestSerializationRoundTrip:
    def test_full_task_round_trip(self):
        task = TelecomTask(
            task_description="Diagnose fault on DUB-RAN-042",
            target_type=TelecomTaskType.FAULT_MANAGEMENT,
            target_object=TargetObject(
                identifier="INC-001", object_type="incident",
                description="Degraded signal",
            ),
            environmental_info=EnvironmentalInfo(
                event_time="2026-04-02T10:15:00Z",
                location="Dublin",
                domains=[NetworkDomain.RAN],
                related_agents=["agent-1"],
                network_layer=NetworkLayer.NETWORK,
            ),
            constraints=TaskConstraints(
                priority=TaskPriority.HIGH, time_limit="PT2H",
                performance_requirements=["latency < 50ms"],
            ),
            expected_output=ExpectedOutput(
                format_description="Root cause analysis",
            ),
            interaction_mode=InteractionMode.NATURAL_LANGUAGE,
        )
        data = serialize_telecom_task(task)
        task2 = deserialize_telecom_task(data)

        assert task2.task_description == task.task_description
        assert task2.target_type == TelecomTaskType.FAULT_MANAGEMENT
        assert task2.target_object.identifier == "INC-001"
        assert task2.environmental_info.location == "Dublin"
        assert task2.environmental_info.domains == [NetworkDomain.RAN]
        assert task2.environmental_info.network_layer == NetworkLayer.NETWORK
        assert task2.constraints.priority == TaskPriority.HIGH
        assert task2.constraints.time_limit == "PT2H"
        assert task2.expected_output.format_description == "Root cause analysis"
        assert task2.interaction_mode == InteractionMode.NATURAL_LANGUAGE

    def test_minimal_task_round_trip(self):
        task = TelecomTask(task_description="Simple task")
        data = serialize_telecom_task(task)
        task2 = deserialize_telecom_task(data)
        assert task2.task_description == "Simple task"
        assert task2.target_type == TelecomTaskType.UNSPECIFIED


# ---------------------------------------------------------------------------
# Required field validation
# ---------------------------------------------------------------------------

class TestValidation:
    def test_valid_task(self):
        task = TelecomTask(task_description="Valid task")
        validate_telecom_task(task)  # Should not raise

    def test_missing_description_raises(self):
        with pytest.raises(TaskValidationError, match="task_description is mandatory"):
            validate_telecom_task(TelecomTask())

    def test_empty_description_raises(self):
        with pytest.raises(TaskValidationError):
            validate_telecom_task(TelecomTask(task_description=""))


# ---------------------------------------------------------------------------
# Enum serialization (SCREAMING_SNAKE_CASE)
# ---------------------------------------------------------------------------

class TestEnumSerialization:
    def test_task_type_values(self):
        for tt in TelecomTaskType:
            assert tt.value.startswith("TELECOM_TASK_TYPE_")

    def test_priority_values(self):
        for p in TaskPriority:
            assert p.value.startswith("TASK_PRIORITY_")

    def test_domain_values(self):
        for d in NetworkDomain:
            assert d.value.startswith("NETWORK_DOMAIN_")

    def test_layer_values(self):
        for l in NetworkLayer:
            assert l.value.startswith("NETWORK_LAYER_")

    def test_mode_values(self):
        for m in InteractionMode:
            assert m.value.startswith("INTERACTION_MODE_")

    def test_enum_in_json_output(self):
        task = TelecomTask(
            task_description="test",
            target_type=TelecomTaskType.FAULT_MANAGEMENT,
            constraints=TaskConstraints(priority=TaskPriority.HIGH),
        )
        data = serialize_telecom_task(task)
        assert data["targetType"] == "TELECOM_TASK_TYPE_FAULT_MANAGEMENT"
        assert data["constraints"]["priority"] == "TASK_PRIORITY_HIGH"


# ---------------------------------------------------------------------------
# All task types
# ---------------------------------------------------------------------------

class TestAllTaskTypes:
    @pytest.mark.parametrize("task_type", list(TelecomTaskType))
    def test_each_task_type_serializes(self, task_type):
        task = TelecomTask(
            task_description="test", target_type=task_type,
        )
        data = serialize_telecom_task(task)
        if task_type != TelecomTaskType.UNSPECIFIED:
            assert data["targetType"] == task_type.value


# ---------------------------------------------------------------------------
# Metadata namespacing
# ---------------------------------------------------------------------------

class TestMetadataNamespacing:
    def test_extension_uri_as_metadata_key(self):
        task = TelecomTask(task_description="test")
        part = {"text": "test"}
        set_extension_metadata(part, TASK_T_NL_URI, serialize_telecom_task(task))

        assert TASK_T_NL_URI in part["metadata"]
        retrieved = parse_extension_metadata(part, TASK_T_NL_URI)
        assert retrieved["taskDescription"] == "test"


# ---------------------------------------------------------------------------
# Interaction modes
# ---------------------------------------------------------------------------

class TestInteractionModes:
    def test_nl_mode(self):
        task = TelecomTask(
            task_description="NL task",
            interaction_mode=InteractionMode.NATURAL_LANGUAGE,
        )
        data = serialize_telecom_task(task)
        assert data["interactionMode"] == "INTERACTION_MODE_NATURAL_LANGUAGE"

    def test_structured_mode_with_3gpp(self):
        task = TelecomTask(
            task_description="intent",
            interaction_mode=InteractionMode.STRUCTURED,
            intent_3gpp={"intentId": "INT-001"},
        )
        data = serialize_telecom_task(task)
        assert data["interactionMode"] == "INTERACTION_MODE_STRUCTURED"
        assert data["intent3gpp"] == {"intentId": "INT-001"}

    def test_hybrid_mode(self):
        task = TelecomTask(
            task_description="Hybrid task",
            interaction_mode=InteractionMode.HYBRID,
            intent_3gpp={"targets": ["cell-1"]},
        )
        data = serialize_telecom_task(task)
        assert data["interactionMode"] == "INTERACTION_MODE_HYBRID"


# ---------------------------------------------------------------------------
# Routing
# ---------------------------------------------------------------------------

class TestRouting:
    @pytest.mark.parametrize("task_type,expected", [
        (TelecomTaskType.FAULT_MANAGEMENT, "fault_management"),
        (TelecomTaskType.FAULT_REPAIR, "fault_repair"),
        (TelecomTaskType.COMPLAINT_HANDLING, "complaint_handling"),
        (TelecomTaskType.PERFORMANCE_OPTIMIZATION, "performance_optimization"),
        (TelecomTaskType.ENERGY_EFFICIENCY, "energy_efficiency"),
        (TelecomTaskType.SERVICE_DELIVERY, "service_delivery"),
        (TelecomTaskType.CONFIGURATION_MANAGEMENT, "configuration_management"),
        (TelecomTaskType.UNSPECIFIED, "generic"),
    ])
    def test_route_by_type(self, task_type, expected):
        task = TelecomTask(task_description="test", target_type=task_type)
        assert route_by_task_type(task) == expected
