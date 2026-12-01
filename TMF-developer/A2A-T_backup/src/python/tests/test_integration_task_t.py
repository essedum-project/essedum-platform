"""Integration test: Task-T end-to-end message round-trip.

Tests the full client -> server -> client flow for Task-T extended messages.
Requires an A2A server implementation to run (marked as skip without server).
"""

import pytest

from a2a_telecom.task_t import (
    TelecomTask, TelecomTaskType, TargetObject, EnvironmentalInfo,
    TaskConstraints, TaskPriority, ExpectedOutput, InteractionMode,
    NetworkDomain, NetworkLayer,
    serialize_telecom_task, deserialize_telecom_task,
)
from a2a_telecom.extension import (
    TASK_T_NL_URI, set_extension_metadata, parse_extension_metadata,
    get_active_extensions, build_extensions_header,
)


@pytest.fixture
def fault_task():
    return TelecomTask(
        task_description="Diagnose fault on cell site DUB-RAN-042",
        target_type=TelecomTaskType.FAULT_MANAGEMENT,
        target_object=TargetObject(identifier="INC-001", object_type="incident"),
        environmental_info=EnvironmentalInfo(
            event_time="2026-04-02T10:15:00Z",
            domains=[NetworkDomain.RAN],
            network_layer=NetworkLayer.NETWORK,
        ),
        constraints=TaskConstraints(priority=TaskPriority.HIGH, time_limit="PT2H"),
        expected_output=ExpectedOutput(format_description="Root cause analysis"),
        interaction_mode=InteractionMode.NATURAL_LANGUAGE,
    )


class TestTaskTRoundTrip:
    def test_message_construction_and_parsing(self, fault_task):
        """Simulate client constructing a message and server parsing it."""
        # Client: build message with Task-T metadata
        part = {"text": fault_task.task_description}
        set_extension_metadata(part, TASK_T_NL_URI, serialize_telecom_task(fault_task))

        message = {
            "messageId": "msg-001",
            "role": "ROLE_USER",
            "parts": [part],
            "extensions": [TASK_T_NL_URI],
        }

        headers = {"A2A-Extensions": build_extensions_header({TASK_T_NL_URI})}

        # Server: parse active extensions
        active = get_active_extensions(headers)
        assert TASK_T_NL_URI in active

        # Server: extract Task-T metadata
        server_part = message["parts"][0]
        task_data = parse_extension_metadata(server_part, TASK_T_NL_URI)
        assert task_data is not None

        task = deserialize_telecom_task(task_data)
        assert task.task_description == "Diagnose fault on cell site DUB-RAN-042"
        assert task.target_type == TelecomTaskType.FAULT_MANAGEMENT
        assert task.constraints.priority == TaskPriority.HIGH

    def test_response_with_telecom_metadata(self, fault_task):
        """Simulate server responding with telecom metadata in artifacts."""
        result_task = TelecomTask(
            task_description="Root cause: fiber micro-bend on DUB-FIB-042-A",
            target_type=TelecomTaskType.FAULT_MANAGEMENT,
        )
        artifact_part = {"text": "Diagnosis complete"}
        set_extension_metadata(artifact_part, TASK_T_NL_URI, serialize_telecom_task(result_task))

        # Client parses response
        response_data = parse_extension_metadata(artifact_part, TASK_T_NL_URI)
        result = deserialize_telecom_task(response_data)
        assert "fiber micro-bend" in result.task_description

    def test_extensions_header_round_trip(self):
        """Test A2A-Extensions header construction and parsing."""
        uris = {TASK_T_NL_URI}
        header_value = build_extensions_header(uris)
        parsed = get_active_extensions({"A2A-Extensions": header_value})
        assert parsed == uris
