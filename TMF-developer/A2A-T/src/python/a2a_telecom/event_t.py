"""Event-T profile handler for telecom event subscriptions and notifications.

Provides data models and lifecycle management for the Event-T extension
profile, which enables proactive and reactive event notification between
telecom agents.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from a2a_telecom.task_t import NetworkDomain, _serialize, _find_enum, _to_camel, _to_snake, _strip_defaults


# ---------------------------------------------------------------------------
# Enumerations
# ---------------------------------------------------------------------------

class TelecomEventSubject(str, Enum):
    """Telecom event types for subscription filtering."""
    UNSPECIFIED = "TELECOM_EVENT_SUBJECT_UNSPECIFIED"
    INCIDENT = "TELECOM_EVENT_SUBJECT_INCIDENT"
    ENERGY_EFFICIENCY = "TELECOM_EVENT_SUBJECT_ENERGY_EFFICIENCY"
    PERFORMANCE = "TELECOM_EVENT_SUBJECT_PERFORMANCE"
    SECURITY = "TELECOM_EVENT_SUBJECT_SECURITY"
    CONFIGURATION = "TELECOM_EVENT_SUBJECT_CONFIGURATION"
    SERVICE_DELIVERY = "TELECOM_EVENT_SUBJECT_SERVICE_DELIVERY"
    COMPLAINT_HANDLING = "TELECOM_EVENT_SUBJECT_COMPLAINT_HANDLING"
    


class SubscriptionStatus(str, Enum):
    """Status of an event subscription."""
    UNSPECIFIED = "SUBSCRIPTION_STATUS_UNSPECIFIED"
    ACTIVE = "SUBSCRIPTION_STATUS_ACTIVE"
    FAILED = "SUBSCRIPTION_STATUS_FAILED"
    CANCELED = "SUBSCRIPTION_STATUS_CANCELED"


# ---------------------------------------------------------------------------
# Data models
# ---------------------------------------------------------------------------

@dataclass
class NotificationCondition:
    """A condition that triggers an event notification."""
    parameter: str = ""
    threshold: str = ""
    description: str = ""


@dataclass
class AssociatedObject:
    """An object associated with an event subscription's monitoring scope."""
    identifier: str = ""
    object_type: str = ""
    domain: NetworkDomain = NetworkDomain.UNSPECIFIED
    attributes: dict[str, Any] | None = None


@dataclass
class EventSubscription:
    """Event subscription request metadata for the Event-T extension."""
    subscription_instructions: str = ""
    event_subject: TelecomEventSubject = TelecomEventSubject.UNSPECIFIED
    notification_conditions: list[NotificationCondition] = field(default_factory=list)
    associated_objects: list[AssociatedObject] = field(default_factory=list)
    reporting_format: str = ""
    status: SubscriptionStatus = SubscriptionStatus.UNSPECIFIED


@dataclass
class TelecomEvent:
    """An event notification payload sent from a subscribed agent."""
    event_id: str = ""
    subject: TelecomEventSubject = TelecomEventSubject.UNSPECIFIED
    event_time: str = ""  # ISO 8601 timestamp
    summary: str = ""
    severity: str = ""
    affected_objects: list[AssociatedObject] = field(default_factory=list)
    event_data: dict[str, Any] | None = None
    subscription_id: str = ""


# ---------------------------------------------------------------------------
# Serialization
# ---------------------------------------------------------------------------

def serialize_event_subscription(sub: EventSubscription) -> dict[str, Any]:
    """Serialize an ``EventSubscription`` to ProtoJSON dict."""
    return _serialize(sub)


def serialize_telecom_event(event: TelecomEvent) -> dict[str, Any]:
    """Serialize a ``TelecomEvent`` to ProtoJSON dict."""
    return _serialize(event)


# ---------------------------------------------------------------------------
# Deserialization
# ---------------------------------------------------------------------------

def _deserialize_notification_condition(data: dict[str, Any]) -> NotificationCondition:
    return NotificationCondition(
        parameter=data.get("parameter", ""),
        threshold=data.get("threshold", ""),
        description=data.get("description", ""),
    )


def _deserialize_associated_object(data: dict[str, Any]) -> AssociatedObject:
    return AssociatedObject(
        identifier=data.get("identifier", ""),
        object_type=data.get("objectType", ""),
        domain=_find_enum(NetworkDomain, data.get("domain", "")),
        attributes=data.get("attributes"),
    )


def deserialize_event_subscription(data: dict[str, Any]) -> EventSubscription:
    """Deserialize a ProtoJSON dict into an ``EventSubscription``."""
    return EventSubscription(
        subscription_instructions=data.get("subscriptionInstructions", ""),
        event_subject=_find_enum(
            TelecomEventSubject, data.get("eventSubject", "")
        ),
        notification_conditions=[
            _deserialize_notification_condition(c)
            for c in data.get("notificationConditions", [])
        ],
        associated_objects=[
            _deserialize_associated_object(o)
            for o in data.get("associatedObjects", [])
        ],
        reporting_format=data.get("reportingFormat", ""),
        status=_find_enum(
            SubscriptionStatus, data.get("status", "")
        ),
    )


def deserialize_telecom_event(data: dict[str, Any]) -> TelecomEvent:
    """Deserialize a ProtoJSON dict into a ``TelecomEvent``."""
    return TelecomEvent(
        event_id=data.get("eventId", ""),
        subject=_find_enum(
            TelecomEventSubject, data.get("subject", "")
        ),
        event_time=data.get("eventTime", ""),
        summary=data.get("summary", ""),
        severity=data.get("severity", ""),
        affected_objects=[
            _deserialize_associated_object(o)
            for o in data.get("affectedObjects", [])
        ],
        event_data=data.get("eventData"),
        subscription_id=data.get("subscriptionId", ""),
    )


# ---------------------------------------------------------------------------
# Subscription lifecycle management
# ---------------------------------------------------------------------------

class SubscriptionManager:
    """Manages event subscription lifecycle (create, activate, cancel)."""

    def __init__(self) -> None:
        self._subscriptions: dict[str, EventSubscription] = {}

    def create_subscription(
        self, subscription: EventSubscription,
    ) -> str:
        """Create a new subscription. Returns the subscription ID."""
        sub_id = str(uuid.uuid4())
        subscription.status = SubscriptionStatus.ACTIVE
        self._subscriptions[sub_id] = subscription
        return sub_id

    def activate_subscription(self, subscription_id: str) -> None:
        """Activate a subscription."""
        sub = self._subscriptions.get(subscription_id)
        if sub is None:
            raise KeyError(f"Subscription {subscription_id} not found")
        sub.status = SubscriptionStatus.ACTIVE

    def cancel_subscription(self, subscription_id: str) -> None:
        """Cancel a subscription."""
        sub = self._subscriptions.get(subscription_id)
        if sub is None:
            raise KeyError(f"Subscription {subscription_id} not found")
        sub.status = SubscriptionStatus.CANCELED

    def get_subscription_status(
        self, subscription_id: str,
    ) -> SubscriptionStatus:
        """Query the status of a subscription."""
        sub = self._subscriptions.get(subscription_id)
        if sub is None:
            raise KeyError(f"Subscription {subscription_id} not found")
        return sub.status

    def get_subscription(
        self, subscription_id: str,
    ) -> EventSubscription | None:
        """Get a subscription by ID."""
        return self._subscriptions.get(subscription_id)


# ---------------------------------------------------------------------------
# Event matching
# ---------------------------------------------------------------------------

def match_event(
    event: TelecomEvent,
    conditions: list[NotificationCondition],
) -> bool:
    """Check if an event matches the given notification conditions.

    This is a simplified matcher that checks if the event's severity
    or summary contains the condition threshold keywords. Real
    implementations would use a proper expression evaluator.

    Returns:
        True if the event matches all conditions (or if no conditions).
    """
    if not conditions:
        return True

    for condition in conditions:
        threshold = condition.threshold.lower()
        # Simple keyword-based matching
        event_text = f"{event.severity} {event.summary}".lower()
        param = condition.parameter.lower()

        if param == "severity" and threshold:
            # Check if threshold keyword appears in severity
            # Strip comparison operators for simple matching
            keyword = threshold.lstrip("><=! ").strip()
            if keyword not in event_text:
                return False
        elif param and threshold:
            if threshold.lstrip("><=! ").strip() not in event_text:
                return False

    return True


def build_telecom_event(
    subject: TelecomEventSubject,
    associated_objects: list[AssociatedObject] | None = None,
    summary: str = "",
    severity: str = "",
    event_data: dict[str, Any] | None = None,
    subscription_id: str = "",
) -> TelecomEvent:
    """Construct a ``TelecomEvent`` notification payload."""
    return TelecomEvent(
        event_id=str(uuid.uuid4()),
        subject=subject,
        event_time="",  # Caller should set actual timestamp
        summary=summary,
        severity=severity,
        affected_objects=associated_objects or [],
        event_data=event_data,
        subscription_id=subscription_id,
    )
