"""Task-T profile handler for telecom task metadata.

Provides data models and helpers for the Task-T extension profile, which
structures A2A tasks with telecom-domain metadata (task type, target,
environment, constraints, expected output).
"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Any


# ---------------------------------------------------------------------------
# Enumerations (matching a2a_telecom.proto)
# ---------------------------------------------------------------------------

class TelecomTaskType(str, Enum):
    """eTOM-aligned telecom task domain categories."""
    UNSPECIFIED = "TELECOM_TASK_TYPE_UNSPECIFIED"
    FAULT_MANAGEMENT = "TELECOM_TASK_TYPE_FAULT_MANAGEMENT"
    FAULT_REPAIR = "TELECOM_TASK_TYPE_FAULT_REPAIR"
    COMPLAINT_HANDLING = "TELECOM_TASK_TYPE_COMPLAINT_HANDLING"
    PERFORMANCE_OPTIMIZATION = "TELECOM_TASK_TYPE_PERFORMANCE_OPTIMIZATION"
    ENERGY_EFFICIENCY = "TELECOM_TASK_TYPE_ENERGY_EFFICIENCY"
    SERVICE_DELIVERY = "TELECOM_TASK_TYPE_SERVICE_DELIVERY"
    CONFIGURATION_MANAGEMENT = "TELECOM_TASK_TYPE_CONFIGURATION_MANAGEMENT"


class TaskPriority(str, Enum):
    """Priority levels for telecom task conflict resolution."""
    UNSPECIFIED = "TASK_PRIORITY_UNSPECIFIED"
    LOW = "TASK_PRIORITY_LOW"
    MEDIUM = "TASK_PRIORITY_MEDIUM"
    HIGH = "TASK_PRIORITY_HIGH"


class NetworkDomain(str, Enum):
    """Network domain types for cross-domain operations."""
    UNSPECIFIED = "NETWORK_DOMAIN_UNSPECIFIED"
    RAN = "NETWORK_DOMAIN_RAN"
    TRANSPORT = "NETWORK_DOMAIN_TRANSPORT"
    CORE = "NETWORK_DOMAIN_CORE"
    IP = "NETWORK_DOMAIN_IP"


class NetworkLayer(str, Enum):
    """Network layer in the telecom architecture hierarchy."""
    UNSPECIFIED = "NETWORK_LAYER_UNSPECIFIED"
    BUSINESS = "NETWORK_LAYER_BUSINESS"
    SERVICE = "NETWORK_LAYER_SERVICE"
    NETWORK = "NETWORK_LAYER_NETWORK"


class CollaborationPattern(str, Enum):
    """Collaboration patterns for multi-agent telecom operations (IG1251E)."""
    UNSPECIFIED = "COLLABORATION_PATTERN_UNSPECIFIED"
    HIERARCHICAL = "COLLABORATION_PATTERN_HIERARCHICAL"
    FEDERATED = "COLLABORATION_PATTERN_FEDERATED"
    PEER_TO_PEER = "COLLABORATION_PATTERN_PEER_TO_PEER"
    EVENT_DRIVEN = "COLLABORATION_PATTERN_EVENT_DRIVEN"
    AUCTION = "COLLABORATION_PATTERN_AUCTION"


class InteractionMode(str, Enum):
    """Interaction mode for task content."""
    UNSPECIFIED = "INTERACTION_MODE_UNSPECIFIED"
    NATURAL_LANGUAGE = "INTERACTION_MODE_NATURAL_LANGUAGE"
    STRUCTURED = "INTERACTION_MODE_STRUCTURED"
    HYBRID = "INTERACTION_MODE_HYBRID"


# ---------------------------------------------------------------------------
# Data models (matching a2a_telecom.proto messages)
# ---------------------------------------------------------------------------

@dataclass
class TargetObject:
    """Identifies the target object of a telecom task."""
    identifier: str = ""
    object_type: str = ""
    description: str = ""
    attributes: dict[str, Any] | None = None


@dataclass
class EnvironmentalInfo:
    """Environmental context for a telecom task."""
    event_time: str = ""  # ISO 8601 timestamp
    location: str = ""
    domains: list[NetworkDomain] = field(default_factory=list)
    related_agents: list[str] = field(default_factory=list)
    network_layer: NetworkLayer = NetworkLayer.UNSPECIFIED
    additional_context: dict[str, Any] | None = None


@dataclass
class TaskConstraints:
    """Constraints on telecom task execution."""
    priority: TaskPriority = TaskPriority.UNSPECIFIED
    time_limit: str = ""  # ISO 8601 duration (e.g. "PT2H")
    performance_requirements: list[str] = field(default_factory=list)
    resource_constraints: dict[str, Any] | None = None


@dataclass
class ExpectedOutput:
    """Specification of expected task output."""
    format_description: str = ""
    output_schema: dict[str, Any] | None = None


@dataclass
class TelecomTask:
    """Main Task-T metadata attached to A2A message parts.

    ``task_description`` is the only mandatory field.
    """
    task_description: str = ""
    target_type: TelecomTaskType = TelecomTaskType.UNSPECIFIED
    target_object: TargetObject | None = None
    environmental_info: EnvironmentalInfo | None = None
    constraints: TaskConstraints | None = None
    expected_output: ExpectedOutput | None = None
    interaction_mode: InteractionMode = InteractionMode.UNSPECIFIED
    intent_3gpp: dict[str, Any] | None = None


# ---------------------------------------------------------------------------
# Serialization (Python model -> ProtoJSON dict)
# ---------------------------------------------------------------------------

def _strip_defaults(d: dict[str, Any]) -> dict[str, Any]:
    """Remove keys with default/empty values for ProtoJSON omission."""
    return {
        k: v for k, v in d.items()
        if v and v != 0 and v not in (
            "TELECOM_TASK_TYPE_UNSPECIFIED",
            "TASK_PRIORITY_UNSPECIFIED",
            "NETWORK_DOMAIN_UNSPECIFIED",
            "NETWORK_LAYER_UNSPECIFIED",
            "INTERACTION_MODE_UNSPECIFIED",
        )
    }


def _to_camel(name: str) -> str:
    """Convert snake_case to lowerCamelCase."""
    parts = name.split("_")
    return parts[0] + "".join(p.capitalize() for p in parts[1:])


def _serialize(obj: Any) -> Any:
    """Recursively serialize a dataclass/enum to ProtoJSON-compatible dict."""
    if isinstance(obj, Enum):
        return obj.value
    if isinstance(obj, (list, tuple)):
        return [_serialize(v) for v in obj]
    if isinstance(obj, dict):
        return {k: _serialize(v) for k, v in obj.items()}
    if hasattr(obj, "__dataclass_fields__"):
        result = {}
        for fld in obj.__dataclass_fields__:
            val = getattr(obj, fld)
            serialized = _serialize(val)
            result[_to_camel(fld)] = serialized
        return _strip_defaults(result)
    return obj


def serialize_telecom_task(task: TelecomTask) -> dict[str, Any]:
    """Serialize a ``TelecomTask`` to a ProtoJSON-compatible dict.

    Uses lowerCamelCase field names and SCREAMING_SNAKE_CASE enum values.
    Omits fields with default/unspecified values.
    """
    return _serialize(task)


# ---------------------------------------------------------------------------
# Deserialization (ProtoJSON dict -> Python model)
# ---------------------------------------------------------------------------

def _to_snake(name: str) -> str:
    """Convert lowerCamelCase to snake_case."""
    result = []
    for i, ch in enumerate(name):
        if ch.isupper() and i > 0:
            result.append("_")
        result.append(ch.lower())
    return "".join(result)


def _find_enum(enum_cls: type[Enum], value: str) -> Enum:
    """Find enum member by its string value."""
    for member in enum_cls:
        if member.value == value:
            return member
    return list(enum_cls)[0]  # Return UNSPECIFIED


def deserialize_telecom_task(data: dict[str, Any]) -> TelecomTask:
    """Deserialize a ProtoJSON dict into a ``TelecomTask`` instance."""
    return TelecomTask(
        task_description=data.get("taskDescription", ""),
        target_type=_find_enum(
            TelecomTaskType, data.get("targetType", "")
        ),
        target_object=_deserialize_target_object(
            data.get("targetObject")
        ),
        environmental_info=_deserialize_environmental_info(
            data.get("environmentalInfo")
        ),
        constraints=_deserialize_constraints(data.get("constraints")),
        expected_output=_deserialize_expected_output(
            data.get("expectedOutput")
        ),
        interaction_mode=_find_enum(
            InteractionMode, data.get("interactionMode", "")
        ),
        intent_3gpp=data.get("intent3gpp"),
    )


def _deserialize_target_object(
    data: dict[str, Any] | None,
) -> TargetObject | None:
    if not data:
        return None
    return TargetObject(
        identifier=data.get("identifier", ""),
        object_type=data.get("objectType", ""),
        description=data.get("description", ""),
        attributes=data.get("attributes"),
    )


def _deserialize_environmental_info(
    data: dict[str, Any] | None,
) -> EnvironmentalInfo | None:
    if not data:
        return None
    return EnvironmentalInfo(
        event_time=data.get("eventTime", ""),
        location=data.get("location", ""),
        domains=[
            _find_enum(NetworkDomain, d) for d in data.get("domains", [])
        ],
        related_agents=data.get("relatedAgents", []),
        network_layer=_find_enum(
            NetworkLayer, data.get("networkLayer", "")
        ),
        additional_context=data.get("additionalContext"),
    )


def _deserialize_constraints(
    data: dict[str, Any] | None,
) -> TaskConstraints | None:
    if not data:
        return None
    return TaskConstraints(
        priority=_find_enum(TaskPriority, data.get("priority", "")),
        time_limit=data.get("timeLimit", ""),
        performance_requirements=data.get("performanceRequirements", []),
        resource_constraints=data.get("resourceConstraints"),
    )


def _deserialize_expected_output(
    data: dict[str, Any] | None,
) -> ExpectedOutput | None:
    if not data:
        return None
    return ExpectedOutput(
        format_description=data.get("formatDescription", ""),
        output_schema=data.get("outputSchema"),
    )


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

class TaskValidationError(ValueError):
    """Raised when a TelecomTask fails validation."""


def validate_telecom_task(task: TelecomTask) -> None:
    """Validate a ``TelecomTask``, ensuring required fields are present.

    Raises:
        TaskValidationError: If ``task_description`` is empty.
    """
    if not task.task_description:
        raise TaskValidationError(
            "task_description is mandatory for TelecomTask"
        )


# ---------------------------------------------------------------------------
# Routing
# ---------------------------------------------------------------------------

def route_by_task_type(task: TelecomTask) -> str:
    """Determine the domain handler name based on ``target_type``.

    Returns:
        A handler identifier string (e.g. ``"fault_management"``).
    """
    routing = {
        TelecomTaskType.FAULT_MANAGEMENT: "fault_management",
        TelecomTaskType.FAULT_REPAIR: "fault_repair",
        TelecomTaskType.COMPLAINT_HANDLING: "complaint_handling",
        TelecomTaskType.PERFORMANCE_OPTIMIZATION: "performance_optimization",
        TelecomTaskType.ENERGY_EFFICIENCY: "energy_efficiency",
        TelecomTaskType.SERVICE_DELIVERY: "service_delivery",
        TelecomTaskType.CONFIGURATION_MANAGEMENT: "configuration_management",
    }
    return routing.get(task.target_type, "generic")
