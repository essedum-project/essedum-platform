"""Unit tests for the Event-T profile handler."""

import pytest

from a2a_telecom.task_t import NetworkDomain
from a2a_telecom.event_t import (
    EventSubscription, TelecomEventSubject, SubscriptionStatus,
    NotificationCondition, AssociatedObject, TelecomEvent,
    SubscriptionManager, match_event, build_telecom_event,
    serialize_event_subscription, deserialize_event_subscription,
    serialize_telecom_event, deserialize_telecom_event,
)
from a2a_telecom.extension import EVENT_T_NL_URI, set_extension_metadata, parse_extension_metadata


class TestEventSubscriptionRoundTrip:
    def test_full_subscription(self):
        sub = EventSubscription(
            subscription_instructions="Notify on critical RAN incidents",
            event_subject=TelecomEventSubject.INCIDENT,
            notification_conditions=[
                NotificationCondition(parameter="severity", threshold=">= critical"),
            ],
            associated_objects=[
                AssociatedObject(identifier="DUB-RAN-*", object_type="cell_site", domain=NetworkDomain.RAN),
            ],
            reporting_format="application/json",
            status=SubscriptionStatus.ACTIVE,
        )
        data = serialize_event_subscription(sub)
        sub2 = deserialize_event_subscription(data)
        assert sub2.subscription_instructions == sub.subscription_instructions
        assert sub2.event_subject == TelecomEventSubject.INCIDENT
        assert len(sub2.notification_conditions) == 1
        assert sub2.notification_conditions[0].parameter == "severity"
        assert sub2.associated_objects[0].domain == NetworkDomain.RAN
        assert sub2.status == SubscriptionStatus.ACTIVE

    def test_minimal_subscription(self):
        sub = EventSubscription(subscription_instructions="Basic sub")
        data = serialize_event_subscription(sub)
        sub2 = deserialize_event_subscription(data)
        assert sub2.subscription_instructions == "Basic sub"


class TestTelecomEventRoundTrip:
    def test_full_event(self):
        event = TelecomEvent(
            event_id="EVT-001",
            subject=TelecomEventSubject.INCIDENT,
            event_time="2026-04-02T10:30:00Z",
            summary="Critical alarm on DUB-RAN-042",
            severity="critical",
            affected_objects=[
                AssociatedObject(identifier="DUB-RAN-042", object_type="cell_site", domain=NetworkDomain.RAN),
            ],
            event_data={"alarmId": "A1234"},
            subscription_id="sub-001",
        )
        data = serialize_telecom_event(event)
        assert data["eventId"] == "EVT-001"
        assert data["subject"] == "TELECOM_EVENT_SUBJECT_INCIDENT"

        event2 = deserialize_telecom_event(data)
        assert event2.event_id == "EVT-001"
        assert event2.subject == TelecomEventSubject.INCIDENT
        assert event2.severity == "critical"
        assert event2.affected_objects[0].identifier == "DUB-RAN-042"
        assert event2.event_data == {"alarmId": "A1234"}
        assert event2.subscription_id == "sub-001"


class TestEnumSerialization:
    @pytest.mark.parametrize("subject", list(TelecomEventSubject))
    def test_event_subject_values(self, subject):
        assert subject.value.startswith("TELECOM_EVENT_SUBJECT_")

    @pytest.mark.parametrize("status", list(SubscriptionStatus))
    def test_subscription_status_values(self, status):
        assert status.value.startswith("SUBSCRIPTION_STATUS_")


class TestSubscriptionLifecycle:
    def test_create_activate_cancel(self):
        mgr = SubscriptionManager()
        sub = EventSubscription(subscription_instructions="test")
        sub_id = mgr.create_subscription(sub)
        assert mgr.get_subscription_status(sub_id) == SubscriptionStatus.ACTIVE

        mgr.cancel_subscription(sub_id)
        assert mgr.get_subscription_status(sub_id) == SubscriptionStatus.CANCELED

    def test_reactivate(self):
        mgr = SubscriptionManager()
        sub = EventSubscription(subscription_instructions="test")
        sub_id = mgr.create_subscription(sub)
        mgr.cancel_subscription(sub_id)
        mgr.activate_subscription(sub_id)
        assert mgr.get_subscription_status(sub_id) == SubscriptionStatus.ACTIVE

    def test_nonexistent_subscription_raises(self):
        mgr = SubscriptionManager()
        with pytest.raises(KeyError):
            mgr.get_subscription_status("nonexistent")
        with pytest.raises(KeyError):
            mgr.cancel_subscription("nonexistent")

    def test_get_subscription(self):
        mgr = SubscriptionManager()
        sub = EventSubscription(subscription_instructions="test sub")
        sub_id = mgr.create_subscription(sub)
        retrieved = mgr.get_subscription(sub_id)
        assert retrieved.subscription_instructions == "test sub"
        assert mgr.get_subscription("nonexistent") is None


class TestEventMatching:
    def test_match_severity_critical(self):
        event = TelecomEvent(severity="critical", summary="Alarm")
        conditions = [NotificationCondition(parameter="severity", threshold=">= critical")]
        assert match_event(event, conditions) is True

    def test_no_match_severity(self):
        event = TelecomEvent(severity="minor", summary="Minor alarm")
        conditions = [NotificationCondition(parameter="severity", threshold=">= critical")]
        assert match_event(event, conditions) is False

    def test_empty_conditions_match_all(self):
        event = TelecomEvent(severity="minor", summary="test")
        assert match_event(event, []) is True

    def test_build_telecom_event(self):
        event = build_telecom_event(
            subject=TelecomEventSubject.INCIDENT,
            summary="Test event",
            severity="major",
            subscription_id="sub-001",
        )
        assert event.subject == TelecomEventSubject.INCIDENT
        assert event.summary == "Test event"
        assert event.event_id  # Should have a UUID


class TestMetadataNamespacing:
    def test_event_t_uri_as_key(self):
        sub = EventSubscription(subscription_instructions="test")
        part = {"text": "subscribe"}
        set_extension_metadata(part, EVENT_T_NL_URI, serialize_event_subscription(sub))
        retrieved = parse_extension_metadata(part, EVENT_T_NL_URI)
        assert retrieved["subscriptionInstructions"] == "test"
