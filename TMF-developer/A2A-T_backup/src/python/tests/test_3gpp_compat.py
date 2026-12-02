"""3GPP compatibility tests for Intent mode.

Tests that 3GPP TS 28.312 intent structures can be carried in the
intent_3gpp field and that Hybrid NL + 3GPP mode works correctly.
"""

import pytest

from a2a_telecom.task_t import (
    TelecomTask, TelecomTaskType, InteractionMode,
    serialize_telecom_task, deserialize_telecom_task,
)


class TestIntentTransport:
    def test_3gpp_intent_round_trip(self):
        """TS 28.312 intent structures round-trip through google.protobuf.Struct."""
        intent = {
            "intentId": "INT-2026-001",
            "intentType": "energySaving",
            "intentExpectation": {
                "expectationId": "EXP-001",
                "expectationVerb": "ENSURE",
                "expectationObject": {
                    "objectType": "RAN_SubNetwork",
                    "objectInstance": "SubNetwork=Dublin-RAN",
                },
                "expectationTargets": [
                    {"targetName": "energyConsumption", "targetCondition": "IS_LESS_THAN", "targetValue": 500},
                ],
            },
            "intentContext": {
                "contextAttribute": "timeOfDay",
                "contextCondition": "IS_BETWEEN",
                "contextValues": ["00:00", "06:00"],
            },
        }
        task = TelecomTask(
            task_description="3GPP energy saving intent",
            interaction_mode=InteractionMode.STRUCTURED,
            intent_3gpp=intent,
        )
        data = serialize_telecom_task(task)
        assert data["intent3gpp"]["intentId"] == "INT-2026-001"
        assert data["intent3gpp"]["intentExpectation"]["expectationVerb"] == "ENSURE"

        task2 = deserialize_telecom_task(data)
        assert task2.intent_3gpp["intentId"] == "INT-2026-001"
        assert task2.intent_3gpp["intentType"] == "energySaving"
        assert task2.interaction_mode == InteractionMode.STRUCTURED


class TestHybridMode:
    def test_nl_plus_3gpp(self):
        """Hybrid mode carries both NL text and 3GPP intent."""
        task = TelecomTask(
            task_description="Optimize energy on Dublin RAN cluster",
            interaction_mode=InteractionMode.HYBRID,
            intent_3gpp={"intentId": "INT-002", "targets": ["DUB-RAN-*"]},
        )
        data = serialize_telecom_task(task)
        assert data["interactionMode"] == "INTERACTION_MODE_HYBRID"
        assert data["taskDescription"] == "Optimize energy on Dublin RAN cluster"
        assert data["intent3gpp"]["intentId"] == "INT-002"

        task2 = deserialize_telecom_task(data)
        assert task2.task_description == "Optimize energy on Dublin RAN cluster"
        assert task2.intent_3gpp["intentId"] == "INT-002"
        assert task2.interaction_mode == InteractionMode.HYBRID


class TestStructuredOnlyMode:
    def test_3gpp_only(self):
        """STRUCTURED mode with only intent_3gpp field."""
        task = TelecomTask(
            task_description="intent-based",
            interaction_mode=InteractionMode.STRUCTURED,
            intent_3gpp={"intentId": "INT-003"},
        )
        data = serialize_telecom_task(task)
        assert data["interactionMode"] == "INTERACTION_MODE_STRUCTURED"
        assert "intent3gpp" in data


class TestModeSwitching:
    def test_mode_preserved_across_round_trips(self):
        """InteractionMode correctly preserved in serialization."""
        for mode in InteractionMode:
            if mode == InteractionMode.UNSPECIFIED:
                continue
            task = TelecomTask(task_description="test", interaction_mode=mode)
            data = serialize_telecom_task(task)
            task2 = deserialize_telecom_task(data)
            assert task2.interaction_mode == mode


class TestIntentAcceptsArbitraryJson:
    def test_nested_objects(self):
        """intent_3gpp accepts arbitrary nested JSON via google.protobuf.Struct."""
        complex_intent = {
            "level1": {
                "level2": {
                    "level3": ["a", "b", "c"],
                    "number": 42,
                    "flag": True,
                },
            },
        }
        task = TelecomTask(
            task_description="test",
            intent_3gpp=complex_intent,
        )
        data = serialize_telecom_task(task)
        task2 = deserialize_telecom_task(data)
        assert task2.intent_3gpp["level1"]["level2"]["level3"] == ["a", "b", "c"]
        assert task2.intent_3gpp["level1"]["level2"]["number"] == 42
