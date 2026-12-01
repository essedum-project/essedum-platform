"""Integration test: Event-T subscription lifecycle and notification.

Tests the full subscribe -> detect -> notify flow for Event-T.
"""

import pytest

from a2a_telecom.task_t import NetworkDomain
from a2a_telecom.event_t import (
    EventSubscription, TelecomEventSubject, SubscriptionStatus,
    NotificationCondition, AssociatedObject, TelecomEvent,
    SubscriptionManager, match_event, build_telecom_event,
    serialize_event_subscription, deserialize_event_subscription,
    serialize_telecom_event, deserialize_telecom_event,
)
from a2a_telecom.extension import (
    EVENT_T_NL_URI, set_extension_metadata, parse_extension_metadata,
    build_extensions_header, get_active_extensions,
)


class TestEventTLifecycle:
    def test_subscribe_detect_notify(self):
        """Full lifecycle: subscribe -> detect event -> match -> notify."""
        # Step 1: Client creates subscription
        subscription = EventSubscription(
            subscription_instructions="Notify on critical RAN incidents",
            event_subject=TelecomEventSubject.INCIDENT,
            notification_conditions=[
                NotificationCondition(parameter="severity", threshold=">= critical"),
            ],
            associated_objects=[
                AssociatedObject(identifier="DUB-RAN-*", object_type="cell_site", domain=NetworkDomain.RAN),
            ],
        )

        # Client sends subscription in A2A message
        part = {"text": "Subscribe to incidents"}
        set_extension_metadata(part, EVENT_T_NL_URI, serialize_event_subscription(subscription))

        # Step 2: Server registers subscription
        mgr = SubscriptionManager()
        sub_data = parse_extension_metadata(part, EVENT_T_NL_URI)
        server_sub = deserialize_event_subscription(sub_data)
        sub_id = mgr.create_subscription(server_sub)
        assert mgr.get_subscription_status(sub_id) == SubscriptionStatus.ACTIVE

        # Step 3: Server detects an event
        event = build_telecom_event(
            subject=TelecomEventSubject.INCIDENT,
            summary="Critical alarm on DUB-RAN-042",
            severity="critical",
            associated_objects=[
                AssociatedObject(identifier="DUB-RAN-042", object_type="cell_site"),
            ],
            subscription_id=sub_id,
        )

        # Step 4: Server checks if event matches subscription
        assert match_event(event, server_sub.notification_conditions) is True

        # Step 5: Server sends notification
        notify_part = {"data": serialize_telecom_event(event)}
        set_extension_metadata(notify_part, EVENT_T_NL_URI, {"notificationType": "event"})

        # Client receives and deserializes event
        evt_data = notify_part["data"]
        received_event = deserialize_telecom_event(evt_data)
        assert received_event.subject == TelecomEventSubject.INCIDENT
        assert received_event.subscription_id == sub_id

    def test_subscription_cancellation(self):
        """Test that cancelled subscriptions stop matching."""
        mgr = SubscriptionManager()
        sub = EventSubscription(subscription_instructions="test")
        sub_id = mgr.create_subscription(sub)

        assert mgr.get_subscription_status(sub_id) == SubscriptionStatus.ACTIVE
        mgr.cancel_subscription(sub_id)
        assert mgr.get_subscription_status(sub_id) == SubscriptionStatus.CANCELED

    def test_non_matching_event_filtered(self):
        """Events that don't match conditions should be filtered out."""
        conditions = [NotificationCondition(parameter="severity", threshold=">= critical")]
        minor_event = TelecomEvent(severity="minor", summary="Minor issue")
        assert match_event(minor_event, conditions) is False
